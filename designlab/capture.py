"""External input waveforms -> GPIO_IN -> Cortex-M0+ -> SRAM -> host decode."""
from collections import defaultdict
from pathlib import Path
import json
import math
import subprocess

from chip_models import positive
from chip_sections import inspect
from .measurements import wave,sample

ROOT=Path(__file__).resolve().parents[1]
AUTHOR='https://github.com/physicsexpert/Exlink_Tool/tree/88a6e710e0d1a12d1f56185e48b6f1435d02341b'


def inputs(g):
    by_port=defaultdict(list)
    for m in inspect(g)['modules']:
        if m['mode']!='gpio':
            continue
        for p in g['parts']:
            if p['kind']!='TERMINAL' or m['output'] not in p['nets']:
                continue
            nums=[str(n) for n,net in zip(p['pin_numbers'],p['nets']) if net==m['output']]
            if len(nums)!=1:
                continue
            protection=[q['ref']+' '+q.get('value','') for q in g['parts'] if m['network'] in q['nets']
                        and q['ref'] not in (m['ref'],m['resistor']['ref'])]
            by_port[(m['ref'],p['ref'])].append(dict(cpu=m['ref'],gpio=m['pin'],network=m['network'],
                     header=p['ref'],pad=nums[0],outside=m['output'],series=m['resistor']['value'],
                     resistor=m['resistor']['ref'],loads=protection))
    groups=[]
    for (cpu,header),channels in by_port.items():
        channels.sort(key=lambda c:c['gpio'])
        if len(channels)!=8 or not all(x['pad'].isdigit() for x in channels):
            continue
        if len({x['network'] for x in channels})<8 or len({x['outside'] for x in channels})<8:
            continue
        base=channels[0]['gpio']
        if [m['gpio'] for m in channels]!=list(range(base,base+8)):
            continue
        physical=sorted(channels,key=lambda c:int(c['pad']))
        if len({x['pad'] for x in channels})!=8:
            continue
        for i,x in enumerate(physical):
            x['bit']=i
        groups.append(dict(id='BUS'+str(len(groups)+1),base=base,cpu=cpu,header=header,channels=channels))
    return groups


def simulate(g,settings,*,factor=1):
    hz=positive(settings.get('hz',100000),1000,5000000)
    phase=positive(settings.get('phase',.5),.001,.98)
    cp=positive(settings.get('c_pF',12),1,10000)
    source=positive(settings.get('source_ohm',50),.1,5000)
    words=[0,1,2,4,8,16,32,64,128,255,0x55,0xaa,0x81,0x7e,0xc3,0x3c,0xf0,0x0f,0,255]*2
    period=1/hz
    rise=min(4e-9,period*.02)
    lines=[];probes={}
    for i,ch in enumerate(g['channels']):
        bit=ch['bit']
        pts=['0 0']
        last=0
        for j,w in enumerate(words):
            level=3.3 if (w>>bit)&1 else 0
            if level!=last:
                pts.extend([f'{j*period:.14g} {last}',f'{j*period+rise:.14g} {level}'])
                last=level
        lines.extend([f"V{i} drive{i} 0 PWL("+' '.join(pts)+')',f'Rsrc{i} drive{i} pin{i} {source}',
                      f"Rser{i} pin{i} gpio{i} {ch['series']}",f'Cload{i} gpio{i} 0 {cp}p',f'Rin{i} gpio{i} 0 1meg'])
        probes[f'gpio{i}']='GPIO'+str(ch['gpio'])+'_V'
    end=period*len(words)
    case=wave(lines,probes,end,period/(52*factor),name='输入码型与 GPIO'+(' · 半步长' if factor==2 else ''))
    rows=case['waveform']['rows']
    observed=[];uncertain=[]
    for j,w in enumerate(words):
        t=(j+phase)*period
        vs=[sample(rows,t,i+1) for i in range(8)]
        val=sum(1<<i for i,v in enumerate(vs) if v>=1.65)
        observed.append(dict(ns=round(t*1e9,6),word=val))
        for i,v in enumerate(vs):
            if .8<v<2.0:
                uncertain.append(dict(index=j,channel=i,voltage=v))
    mismatches=[dict(index=i,expected=w,observed=observed[i]['word']) for i,w in enumerate(words) if w!=observed[i]['word']]
    case['metrics'].update(samples=len(observed),undetermined=len(uncertain),mismatches=len(mismatches),
                            bit_errors=sum((x['expected']^x['observed']).bit_count() for x in mismatches))
    return case,words,observed,uncertain,mismatches


def capture(group,settings):
    first=simulate(group,settings)
    second=simulate(group,settings,factor=2)
    case,expected,events,uncertain,wrong=second
    stable=events==first[2] and [(v['index'],v['channel']) for v in uncertain]==[(v['index'],v['channel']) for v in first[3]]
    task=dict(base=group['base'],events=events)
    process=subprocess.run(['node',str(ROOT/'firmware/sample.cjs')],cwd=ROOT,
                    input=json.dumps(task).encode(),capture_output=True,timeout=18)
    if not process.stdout:
        raise ValueError('未启动模拟内核。请安装 Node.js 及 firmware 的依赖。')
    digital=json.loads(process.stdout)
    if process.returncode or digital.get('error'):
        raise ValueError(digital.get('error','采样固件异常'))
    host=list(bytes.fromhex(digital['host_bytes']))
    buffer_ok=host==digital['buffer']==[e['word'] for e in events]
    okay=stable and buffer_ok and host==expected and not uncertain and not digital['warnings']
    checks=[dict(id='E01',name='逐通道与同时输入',status='fail' if wrong else 'insufficient' if uncertain else 'pass',
                 detail=f"{len(expected)} 个并行字节，{case['metrics']['bit_errors']} 个偏差位，{len(uncertain)} 个不确定采样点。",cases=[0,1]),
            dict(id='T07',name='GPIO、采集缓存与主机字节',status='pass' if okay else 'blocked' if not stable else 'fail',
                 detail=f"{digital['instructions']} 条模拟指令，{len(host)} 个缓存字节。主机通过模拟器读取 SRAM。",cases=[1]),
            dict(id='E02',name='作者原始高速捕获',status='insufficient',detail='未完成原程序的 PIO、DMA、USB 和上位机联合解码。',cases=[])]
    return dict(title='八路输入采集与固件缓存',status='pass' if okay else 'blocked' if not stable else 'fail',
                task=group,conditions=settings,reference=AUTHOR,checks=checks,cases=[first[0],case],firmware=digital,
                expected=expected,decoded=host,indeterminate=uncertain,differences=wrong,
                diagnosis=f"外部输入 → {group['header']} → 串阻 → GPIO → 测试固件 → SRAM → 主机。"
                          +('指定码型与采样结果一致。' if okay else '出现偏差或不确定电平，请核对采样相位、输入方向和电容。'),
                scope=['执行独立 RP2040 采集程序。固件从 SIO 读取八位输入，按主机握手写入 SRAM。未用 GPIO 输出回路代替采集。',
                    '端口源阻抗、输入电容、1 MΩ 输入阻抗和 0.8–2.0 V 待确认区间均为测试假设。外部保护器件不参与钳位计算。',
                    '只验证指定低速码型与缓存。没有模拟 USB 吞吐、PIO 最高采样率或原版上位机。'])


def usb_traffic(result, endpoint, max_packet):
    from .firmware import verified_payload
    from .evidence import fingerprint
    if result.get('status') != 'pass' or type(max_packet) is not int or not 1<=max_packet<=512:
        raise ValueError('只接受已核对的固定采样与明确包长')
    fw = result['firmware']
    payload = verified_payload(fw)
    sizes = [len(payload[k:k+max_packet]) for k in range(0, len(payload), max_packet)]
    return dict(state='periodic', endpoint=endpoint, frames=len(sizes), packet_bytes=sizes,
                capture=dict(firmware_sha256=fw['image']['sha256'], payload_sha256=fingerprint(payload),
                             sample_rate_Hz=fw['capture']['actual_rate_Hz'],
                             conditions='仅复用编码字节数。按指定包长重新分帧，不代表原始 USB 包时刻。'))


def original(group,settings,raw):
    """Precompute the analog GPIO levels; the real PIO clock then samples their repeating pattern."""
    from .firmware import EXLINK_SHA,execute
    from hashlib import sha256
    if sha256(raw).hexdigest()!=EXLINK_SHA:
        raise ValueError('该协议适配器仅限核对过的 Exlink 逻辑分析固件。其他固件可在外部装载器单步执行。')
    if group['base']!=2:
        raise ValueError('此固件仅核对过从 GPIO2 开始的八通道输入。')
    first=simulate(group,settings)
    second=simulate(group,settings,factor=2)
    if first[2]!=second[2]:
        raise ValueError('模拟步长减半后数字输入发生变化，须降低速率或调整采样相位。')
    rate=settings.get('hz',100000)
    if rate!=int(rate):
        raise ValueError('原程序需要整数采样速率')
    # Repeat a 16-byte pattern. Each controlled sample was digitized from the analog run, not the test oracle.
    words=[t['word'] for t in second[2][:16]]
    info=execute(raw,'uf2',dict(target='RP2040',steps=7000000,clock_Hz=120000000,bootrom=True,
                 capture=True,words=words,limit=64,rate=int(rate)))
    result=info['capture']
    expected=second[1][:16]*4
    host=result.get('host',[])
    errors=sum((a^b).bit_count() for a,b in zip(host,expected)) if len(host)==len(expected) else None
    stable=not any(e['index']<16 for e in second[3])
    status='blocked' if result['status']=='blocked' else 'insufficient' if not stable else (
           'pass' if result['status']=='pass' and not errors else 'fail')
    cases=[first[0],second[0]]
    if host:
        rows=[[t*1e-9,e,b,h] for t,e,b,h in zip(result['sample_times_ns'],expected,result['buffer'],host)]
        if rows:
            cases.append(dict(name='PIO 采样、DMA 缓存与 USB 解码',waveform=dict(
                columns=['simulation_time_s','stimulus_word','SRAM_word','USB_word'],rows=rows),
                metrics=dict(samples=len(rows),bit_errors=errors,actual_rate_Hz=result['actual_rate_Hz']),
                log=[info['uart_text']],netlist='固件 SHA-256 '+info['image']['sha256']))
    msg=(f"固件返回 {result['identifier']}，按 {result['actual_rate_Hz']:.6g} S/s 采集 {len(host)} 字节。"
         f"相对外部码型有 {errors} 个差异位。" if host and result.get('actual_rate_Hz') else result.get('reason','未形成可用采样。'))
    return dict(title='原始 UF2 · PIO、DMA 和 USB 采集',status=status,diagnosis=msg,cases=cases,
                task=group,conditions=settings,reference=AUTHOR,firmware=info,
                checks=[dict(id='E01',name='输入方向和八通道映射',status='pass' if not second[4] and stable else 'fail',
                             detail='从接口经过原串阻，按假设负载在 ngspice 中求得采样电平。',cases=[0,1]),
                        dict(id='T07',name='原固件采集数据区',status=result['status'],detail=msg,
                             cases=[2] if len(cases)>2 else []),
                        dict(id='E02',name='指定速率端到端数据',status=status,detail=msg,cases=[2] if len(cases)>2 else [])],
                scope=['原始 UF2 文件未经修改。按应用向量启动，CPU 核心和双核 FIFO 在模拟器执行，第二核启动握手等效。',
                  '按已知相位把模拟波形离散成 16 字节周期码型，重复四次。PIO 接收离散电平。未包含外部时钟抖动和保护器件钳位。',
                  'USB 主机为模拟 CDC 适配器。保留未实现的外设访问和程序计数器记录。该结果不验证最高采样率或实际 USB 带宽。'])
