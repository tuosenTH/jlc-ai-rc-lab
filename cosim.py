"""Causal, sampled co-simulation: RP2040 firmware -> GPIO -> ngspice -> ADC0."""
import json
import math
from pathlib import Path
import shutil
import subprocess

from chip_models import positive,opamp
from dynamic_models import solve_case

ROOT=Path(__file__).resolve().parent
DEFAULT={'samples':32,'lower':1240,'upper':2855,'wait':50,'pin':2,
         'r_ohm':1000,'c_nf':22,'load_ohm':100000,'buffer':'MCP6002'}
BUFFERS=('none','MCP6002','TLV9002','MCP6001','TLV9001')
SOURCE='https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf'


def plant(t,edges,end_ns,series,refine=1):
    # Replay the causal prefix from t=0, preserving all analog state including
    # the amplifier pole without resetting internal nodes between samples.
    points=['0 0']
    prev=0
    for when,level in edges:
        if when<prev or when+5>=end_ns:raise ValueError('GPIO 时序与采样窗口不一致')
        points.extend([f'{when}n {3.3*(1-level):.4g}',f'{when+5}n {3.3*level:.4g}'])
        prev=when+5
    deck=['Vdd vdd 0 3.3','Vgpio gpio 0 PWL('+' '.join(points)+')','Rdriver gpio pin 25',
          f'Rseries pin tip {series:.15g}',f'Rfilter tip filt {t["r_ohm"]:.15g}',
          f'Cfilter filt 0 {t["c_nf"]:.15g}n',f'Rload filt 0 {t["load_ohm"]:.15g}']
    if t['buffer']=='none':
        deck+=['Eadc adc 0 filt 0 1']
    else:
        deck+=['Xbuffer filt adc vdd 0 adc amp',*opamp(t['buffer']),'Rprobe adc 0 1meg']
    return solve_case('GPIO 到 ADC0 的模拟响应',deck,
                      {'gpio':'GPIO_V','tip':'port_V','filt':'RC_V','adc':'ADC0_V'},
                      end_ns*1e-9,min(100,end_ns/100)*1e-9/refine)


def run(settings=None,firmware_ref=None,port_map=None,timeline=None,*,standalone=False,port=None):
    from designlab.firmware_timing import configure, external, timings
    # Preserve run(settings, port) for the existing mixed-signal workbench.
    if isinstance(firmware_ref,dict) and firmware_ref.get('mode')=='gpio' and 'raw' not in firmware_ref:
        port,firmware_ref=firmware_ref,None
    settings,options=configure(settings,port_map,timeline,port)
    if firmware_ref is not None:
        return external(firmware_ref,settings,options,plant)
    result=_control(settings,port,standalone,options)
    return timings(result,options)


def _control(settings,port,standalone,options):
    if settings is None:settings={}
    if not isinstance(settings,dict) or set(settings)-DEFAULT.keys():raise ValueError('不支持的固件设置')
    t=DEFAULT|settings
    if port:
        if 'pin' in settings and settings['pin']!=port['pin']:
            raise ValueError('指定 GPIO 与原理图端口不一致')
        if port.get('mode')!='gpio' or port.get('model')!='RP2040':raise ValueError('必须使用已核对的 RP2040 输出网络')
        t['pin']=port['pin']
    for k,lo,hi in [('samples',4,80),('pin',0,25),('lower',1,4093),('upper',2,4094),('wait',5,200)]:
        if type(t[k])!=int or not lo<=t[k]<=hi:raise ValueError(f'{k} 需为 {lo} 至 {hi} 的整数')
    if t['lower']>=t['upper']:raise ValueError('低阈值必须小于高阈值')
    positive(t['r_ohm'],10,1e6)
    positive(t['c_nf'],.1,10000)
    positive(t['load_ohm'],100,1e8)
    if t['buffer'] not in BUFFERS:raise ValueError('该跟随器未在 3.3 V 台架中启用')
    series=positive(port['resistor']['value'],1e-6,1000) if port else 33.
    node=shutil.which('node')
    if not node or not (ROOT/'firmware/node_modules/rp2040js/package.json').is_file():
        raise ValueError('需要 Node.js 18+ 和 rp2040js，请在仓库执行 npm ci --prefix firmware --ignore-scripts')
    events=[];conversions=[];snapshots=[]
    with subprocess.Popen([node,str(ROOT/'firmware/cpu.cjs')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,cwd=ROOT/'firmware',
                          creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as proc:
        def exchange(entry):
            proc.stdin.write((json.dumps(entry)+'\n').encode());proc.stdin.flush()
            line=proc.stdout.readline()
            if not line:raise ValueError('RP2040 进程终止，请检查固件哈希及 Node 依赖。')
            answer=json.loads(line)
            if answer.get('error'):raise ValueError('固件执行失败：'+answer['error'])
            events.extend(answer['edges'])
            return answer
        try:
            state=exchange({k:t[k] for k in ('pin','lower','upper','wait')} |
                           dict(clock_Hz=options['clock_Hz'],irq_ns=options['irq_ns']))
            for i in range(t['samples']):
                when=state['sample_ns']
                before=state['level']
                if standalone:
                    seq=[0,512,2048,3500,4095,3100,2048,1024]
                    v=seq[i%len(seq)]*3.3/4095
                else:
                    case=plant(t,events,when,series)
                    v=case['waveform']['rows'][-1][-1]
                if not -.001<=v<=3.301:raise ValueError('ADC 输入超出 0–3.3 V 量程')
                code=min(4095,max(0,round(v*4095/3.3)))
                if i in options['breakpoints']:
                    snapshot=exchange(dict(checkpoint=True))
                    if any(snapshot[k]!=state[k] for k in ('time_ns','pc','level','instructions')):
                        raise ValueError('断点改变了处理器状态')
                    snapshots.append(dict(index=i,adc=code,analog_V=v,**snapshot))
                state=exchange(dict(adc=code,finish=i+1==t['samples']))
                expected=0 if code>=t['upper'] else 1 if code<=t['lower'] else before
                if (state['conversions']!=i+1 or state['readback']!=code or state['level']!=expected):
                    raise ValueError('固件 ADC 回读或 GPIO 决策与阈值不符')
                conversions.append(dict(time_ns=when,complete_ns=state['complete_ns'],voltage_V=v,adc=code,readback=state['readback'],
                                        gpio_before=before,gpio_after=state['level'],pc=state['pc']))
        finally:
            proc.stdin.close()
            try:proc.wait(timeout=2)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
    if proc.returncode:raise ValueError('固件执行进程未正常退出')
    data=dict(pin=t['pin'],firmware_sha256=state['sha256'],instructions=state['instructions'],
              conversions=len(conversions),gpio_transitions=len(events)-1,
              below=sum(s['adc']<=t['lower'] for s in conversions),above=sum(s['adc']>=t['upper'] for s in conversions))
    cases=[]
    if not standalone:
        stop=state['time_ns']+500
        case=plant(t,events,stop,series,2)
        # Independent half-step replay of all observed edges at once.
        rows=case['waveform']['rows']
        delta=0.;j=0
        for s in conversions:
            x=s['time_ns']*1e-9
            while j+1<len(rows)-1 and rows[j+1][0]<x:j+=1
            a,b=rows[j:j+2]
            value=a[-1]+(x-a[0])/(b[0]-a[0])*(b[-1]-a[-1])
            delta=max(delta,abs(s['voltage_V']-value))
            replay=round(value*4095/3.3)
            check=0 if replay>=t['upper'] else 1 if replay<=t['lower'] else s['gpio_before']
            if s['gpio_after']!=check:raise ValueError('减半步长复算改变了固件的阈值判决，结果不稳定')
        if delta>.002:raise ValueError('复算偏差超过 2 mV，停止发布联合读数')
        data['max_replay_error_mV']=delta*1000
        case['metrics']=data
        cases.append(case)
        data['series_ohm']=series
    cases.append(dict(name='ADC 采样与固件决策',metrics=data,waveform=dict(
        columns=['time_s','ADC0_V','sample_code','GPIO_before','GPIO_after'],
        rows=[[r['time_ns']*1e-9,r['voltage_V'],r['adc'],r['gpio_before'],r['gpio_after']] for r in conversions])))
    label='RP2040 固件独立执行' if standalone else 'RP2040 与模拟电路闭环'
    text=f"GPIO{t['pin']}，执行 {state['instructions']} 条指令，ADC0 回读 {len(conversions)} 次，输出翻转 {len(events)-1} 次。"
    scope=[f"运行随附 C 固件的 ARM Thumb 机器码。单核、{options['clock_Hz']/1e6:g} MHz 仿真时钟，时序为模拟器估算。未启动目标工程的原始固件，未仿真板载时钟、USB 或第二内核。"]
    if standalone:
        scope.append('ADC0 输入来自预设码序列，用于复核 ADC 寄存器和 GPIO 行为。')
    else:
        text+=f" 减半步长复算最大偏差 {delta*1000:.4g} mV。"
        scope.append('ADC0 每次转换开始时采样。假设 3.3 V、25 Ω 引脚驱动、5 ns 边沿、理想参考地和 12 位量化。RC 与可选运放跟随器为外接试验回路。')
        if port:
            text+=f" 提取 {port['network']} 经 {port['resistor']['ref']} 到 {port['output']}。"
            scope.append('原图只取核对后的 GPIO、串联电阻与端口。外接 ADC0 回路为虚拟跳线，已断开其他驱动和保护器件。')
    if not data['above'] or not data['below']:
        text+=' 当前窗口未覆盖上下两个阈值，'+('请核对输入码和阈值。' if standalone else '请检查时间常数和负载。')
    return dict(kind='mcu' if standalone else 'joint',title=label,status='measured' if data['above'] and data['below'] else 'attention',
        diagnosis=text,scope=scope,changes=[],cases=cases,breakpoints=snapshots,
        irq_trace=state['interrupts'],elapsed_ns=state['time_ns'],task=dict(settings=t,port=port,events_ns=events,adc=conversions,
        metrics=data,source=SOURCE,emulator='rp2040js 1.4.3',firmware='firmware/control.c'))
