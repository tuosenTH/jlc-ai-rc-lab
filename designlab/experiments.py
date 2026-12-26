"""One registry for the browser, CLI and read-only MCP. Results are evidence, not approvals."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import gzip
import json
import re
import secrets

from chip_sections import inspect,stage
from passive_sections import discover
from . import scope_chain
from .audit import audit,TITLES
from .inventory import digest,source_revision
from .measurements import probe_bench,fault_bench

PASSIVE={'input_V','probe_ohm','probe_pF','initial_V','load_ohm'}
WAVE={'wave','amplitude_V','bias_V','hz','probe_pF','coupling','scale'}
DYNAMIC = {'timeline', 'transient', 'firmware_timing', 'startup', 'thermal', 'usb', 'rf', 'current_calibration'}


def tasks(g):
    out=[]
    def add(mode,title,module='',fields=None,description='',category='design',**extra):
        out.append(dict(key=mode+('/'+module if module else ''),mode=mode,title=title,module=module,fields=fields or {},
                        description=description,category=category,**extra))
    for chain in scope_chain.paths(g):
        add('chain','示波器 · 输入到比较器',chain['id'],dict(models=['ideal','approved']),
            '保留输入耦合、衰减、两级运放、正反馈与上拉。运行 20 周期正反例。',probes=chain['probes'])
        if any(d['basis'] in ('pcb','schematic') and d['role'].upper() in ('A06','PA6','PA06') for d in chain['destinations']):
            add('gd32','示波器 · 原程序输入捕获与显示',chain['id'],dict(models=['ideal','approved']),
                '需要作者 Oscilloscope-V2.0 的 Oscilloscope.axf，核对原始 TIMER2 计数、暂停、步进与显示接口。')
        add('trigger','逐次改变输入再测',chain['id'],dict(models=['ideal','approved'],wave=['sin','square'],
            amplitude_V=.1,bias_V=0,hz=1000,probe_pF=20,coupling=['dc','ac'],scale=['direct','attenuated']),
            '输入从接口进入。正弦按峰值，方波从偏置跳到偏置加幅度。',probes=chain['probes'])
    for m in discover(g):
        add('probe',m['id']+' · '+m['output']+' 探头对照',m['id'],
            dict(input_V=1,probe_ohm=1e6,probe_pF=15,initial_V=.25),
            '、'.join(m['refs'])+'。对比理想探头、实际输入阻抗、电容和初始状态。',probes={
                'input':m['input'],'output':m['output'],'ground':m['ground']})
    from .consistency import compare
    if compare(g):
        add('consistency','原图与关联型号的取值差异',fields=dict(supply_V=3.3,c_pF=12,source_ohm=50),
            description='对照原图标称、器件描述和 PCB 引用值。相同参数对只做一次独立试验。')
    from .power import audio_paths
    from .modules import trace_ports
    for branch in trace_ports(g):
        mode=branch['task']
        if mode in ('bus','led','isolation','reset'):
            fields={'reset':dict(threshold_fraction=.7),'bus':dict(supply_V=3.3,c_pF=100,ron_ohm=40,rise_ns=1000,sink_mA=3),
                    'led':dict(input_V=3.3,vf=1.9,drive_ohm=25),
                    'isolation':dict(input_V=3.3,ron_ohm=.04,load_ohm=10)}[mode]
            add(mode,'、'.join(branch['refs'][:3])+' · '+branch['title'],branch['id'],fields,branch['purpose'])
    for a in audio_paths(g):
        add('audio','音频 · 受控输入与静音',a['id'],dict(hz=1000,amplitude_V=.1,supply_V=3.3,load_ohm=8,
          source_ohm=10,headroom_V=.2),'保留编解码器输出到功放的阻容连接，计算电阻负载功率。')
    for channel in g.get('board_evidence',{}).get('channels',[]):
        add('copper',channel['channel']['network']+' · 原理图与实际铜段',channel['id'],
            dict(source_ohm=50,c_pF=10,pad_pF=2,rise_ns=2,return_model=['unconfirmed','ideal_plane']),
            '从板文件读取路径、铜厚和介质。请先明确参考面假设。')
    for m in inspect(g)['modules']:
        if m['mode']=='regulated_rc' and m.get('power_load'):
            add('supply',m['ref']+' · 供电负载阶跃',m['id'],dict(vin_V=4.2,work_mA=8,peak_mA=18,output_ohm=.05),
                '空载、静态负载、动态负载共用滤波和稳压条件。')
        if m['mode']=='buck_program':
            add('buck',m['ref']+' · 数控电源码值扫描',m['id'],dict(vin_V=12,load_ohm=100),
                '检查全部数字电位器码值，区分可用范围和裕量不足。')
            add('switching',m['ref']+' · 行为、平均与开关模型',m['id'],dict(vin_V=12,code=64,load_A=.5,
                after_A=.8,dcr_ohm=.12,esr_ohm=.05),'原图滤波器、同一负载跃变与按周期复核。')
        if m['mode']=='gpio':
            continue
        add('stage',m['ref']+' · '+TITLES[m['mode']],m['id'],{},'使用现有系列行为台架。保留原图可核对的外围。')
    add('cut','自选支路 · 按批准版本求解',fields={},category='custom',
        description='选择要放入同一仿真网表的原图实例，核对开路边界、外部输入、供电和参考地。')
    from .capture import inputs
    for item in inputs(g):
        for mode,title in [('capture','八路 GPIO 采集 · 测试程序'),('original','八路 GPIO 采集 · 原始 UF2')]:
            add(mode,title,item['id'],dict(hz=100000,phase=.5,source_ohm=50,c_pF=12),
                '外部输入经 '+item['header']+' 的串阻到 '+item['cpu']+'。按采样相位读回缓存并对比码型。')
    add('firmware','外部 RP2040 固件调试',fields=dict(steps=200000,trace_steps=16,clock_Hz=125000000,pin=-1,pc_break=0),
        category='fixture',description='支持带地址与复位信息的 UF2、ELF 或 BIN。按指令预算执行，可选择 GPIO 或地址断点。−1 表示不指定 GPIO。')
    add('continuous','RC 暂停与原状态续跑',fields=dict(input_V=1,initial_V=0,r_ohm=1000,c_F=1e-6,
        switch_s=.001,end_s=.003,step_s=1e-6,after_V=0),category='fixture',
        description='可逐次暂停、改源和继续，也可一键对照连续积分、事件重放及一次性网表。')
    add('protocol','通信接口 · 电平与帧核对',fields=dict(protocol=['I2C','UART','SPI'],rate=100000,address=80,
        data=165,r_ohm=3300,c_pF=50,fault=['none','negative','timeout','timing']),category='fixture',
        description='根据求解后的端口电压解码。UART 8N1、SPI 模式 0、I²C 七位写。输入值使用十进制。')
    add('statistics','I²C 上拉 · 统计与选型',fields=dict(distribution=['uniform','normal','corners'],seed=20261213,
        samples=128,replay_index=-1,correlation=0,r_ohm=3300,c_pF=100,supply_V=3.3,ron_ohm=40,temp_C=25,
        r_pct=5,c_pct=20,r_ppm=100,c_ppm=300,rise_ns=300,sink_mA=3,low_V=.4),category='fixture',
        description='固定随机种子，逐个保留超限与阻断样本，按最差上升时间、灌电流和低电平选阻值。样本编号从 0 开始，−1 自动重放首个超限样本。')
    add('calibrate','实测 CSV · RC 放电拟合与留出验证',fields=dict(r_ohm=220,rmse_V=.05,align_s=0),category='calibration',
        description='拟合与验收须提供不同的测量记录。保留原始采样和未经对齐的误差。支持另读逻辑事件。')
    add('fault','反接、漏装与过载对照',fields=dict(input_V=3.3,load_ohm=1000),category='fixture',
        description='独立二极管与 RC 台架，检测最早超过 50 mV 的偏差。')
    from .operating_bench import defaults
    for kind,(label,conditions,meaning) in defaults().items():
        add('operating',label,kind,fields=conditions,description=meaning,category='fixture')
    add('vendor','TL072 三种模型对照',category='fixture',description='首次运行从 TI 下载原厂模型至本机。±15 V 跟随器共用直流、交流台架。')
    return out


def select(seq,key):
    hits=[x for x in seq if x['id']==key]
    if len(hits)!=1:
        raise ValueError('未找到唯一可用的模块。请刷新图纸或检查缺失连接。')
    return hits[0]


def run(g,key,params=None,*,current=None,store=None):
    current=current or g
    mode,_,item=key.partition('/')
    params=dict(params or {})
    if key in DYNAMIC:
        from .scenario_timeline import prepare, report
        sc = prepare(current, params.get('scenario'))
        if key == 'timeline':
            return report(sc, key, '动态场景时间线', dict(status='ready', diagnosis='已核验时间线，尚未执行电路求解。'))
        if key == 'transient':
            from .transient import rc_experiment
            return report(sc, key, 'RC 瞬态', rc_experiment(sc))
        if key == 'firmware_timing':
            from .firmware_timing import experiment
            return report(sc, key, 'RP2040 功能级时序', experiment(sc, store))
        if key == 'startup':
            from .startup import run as startup
            return startup(current, sc)
        if key == 'thermal':
            from .thermal import experiment
            return report(sc, key, '集中参数热 RC', experiment(current, sc))
        if key == 'usb':
            from .usb_model import experiment
            return report(sc, key, 'USB 工作负载与取电', experiment(sc))
        if key == 'rf':
            from .rf_lab import ac_sweep
            return ac_sweep(current, sc)
        if key == 'current_calibration':
            from .current_calibration import experiment
            return report(sc, key, '电流拟合与独立留出对照', experiment(sc, current))
    if mode in ('chain','trigger','gd32'):
        chain=select(scope_chain.paths(g),item)
        choice=params.pop('models','ideal')
        if choice not in ('ideal','approved') or set(params)-(WAVE if mode=='trigger' else set()):
            raise ValueError('未支持的测试条件或模型类型')
        approved=scope_chain.fixed_model_set(current,chain) if choice=='approved' else None
        if mode=='gd32':
            from .gd32 import AXF,exercise
            from .firmware import image_data
            if store is None:
                raise ValueError('此试验需要用户核对固件版本。')
            return exercise(chain,image_data(store,AXF,'axf'),approved=approved)
        if mode=='chain':
            return scope_chain.test_chain(chain,params,approved)
        return scope_chain.intervention(chain,params,approved)
    if mode=='consistency':
        from .consistency import compare_cases
        return compare_cases(g,params)
    if mode in ('bus','led','isolation','reset'):
        from .modules import trace_ports,i2c_bench,led,isolation,reset
        branch=select(trace_ports(g),item)
        if branch['task']!=mode:
            raise ValueError('请在当前图纸中选择已确认的支路。')
        return {'bus':i2c_bench,'led':led,'isolation':isolation,'reset':reset}[mode](branch,params)
    if mode in ('supply','buck','switching','audio'):
        from .power import radio_power,buck_scan,buck_transient,audio,audio_paths
        if mode=='audio':
            return audio(select(audio_paths(g),item),params)
        m=select(inspect(g)['modules'],item)
        if mode=='supply' and m['mode']=='regulated_rc':
            from chip_models import LIB
            result=radio_power(m,params)
            from .operating import identify,evaluate,check_loads,ORDER
            device=next((p for p in g['parts'] if p['ref']==m['ref'] and m['input'] in p['nets']),None)
            if device:
                spec=identify(device)
                if spec:
                    v=float(params.get('vin_V',4.2))
                    spec['params'].update(target=LIB[m['model']]['target_V'],drop=LIB[m['model']]['drop_V'])
                    rows=result['cases'][-1]['waveform']['rows']
                    signals=dict(voltage=[v]*len(rows),output=[x[1] for x in rows],current=[x[3] for x in rows])
                    result['operating']=evaluate(spec,[x[0] for x in rows],signals,scope='稳压后支路 · 输入固定且假设已使能')
                    result['load_rails'],extra=check_loads(g,m,rows)
                    result['operating'].extend(extra)
                    result['operating'].sort(key=lambda x:ORDER[x['severity']])
                    if any(x['severity'] in ('critical','high','review') for x in result['operating']) and result['status']=='measured':
                        result['status']='review'
            return result
        if m['mode']=='buck_program' and mode in ('buck','switching'):
            return buck_scan(m,params) if mode=='buck' else buck_transient(g,m,params)
        raise ValueError('所选电路与试验台架不符。')
    if mode=='copper':
        from .interconnect import interconnect
        return interconnect(select(g.get('board_evidence',{}).get('channels',[]),item),params)
    if mode=='probe' and not set(params)-PASSIVE:
        return probe_bench(select(discover(g),item),params)
    if mode=='stage' and not params:
        return stage(select(inspect(g)['modules'],item),params)
    if mode in ('capture','original'):
        from .capture import capture,inputs,original
        item=select(inputs(g),item)
        if mode=='original':
            from .firmware import image_data,EXLINK_SHA
            if not store:
                raise ValueError('原始固件需要用户提供并确认映像。')
            return original(item,params,image_data(store,EXLINK_SHA,'uf2'))
        return capture(item,params)
    if mode=='firmware' and store:
        from .firmware import image_bench
        return image_bench(store,params)
    if mode=='protocol':
        from .protocol import frame
        return frame(params)
    if mode=='calibrate' and store:
        from .calibration import calibrate
        a=store.get('measurement',params.get('fit'))
        b=store.get('measurement',params.get('validation'))
        extra=store.get('measurement',params['extra']) if params.get('extra') else None
        return calibrate(a,b,params,extra)
    if mode=='cut':
        from .local import run as run_cut
        return run_cut(current,params)
    if mode=='statistics':
        from .statistics import analyze
        return analyze(params)
    if mode=='replay':
        from .continuous import replay
        case=replay(params['settings'],params['events'])
        return dict(title='连续 RC 事件重放',status='measured',cases=[case],task=params,
                    scope=['以固定事件序列重新积分。'],diagnosis='已按保存的时间和电压重放。')
    if mode=='continuous':
        from .continuous import continuity
        return continuity(params)
    if mode=='fault' and not set(params)-{'input_V','load_ohm'}:
        return fault_bench(params)
    if mode=='operating':
        from .operating_bench import run as operating_bench
        return operating_bench(item,params)
    if mode=='vendor' and not params:
        from .vendor import comparison,fetch
        result=comparison(fetch('TL072'))
        return result|dict(title='同一台架三种模型',status='measured',scope=[result['scope']],
                           diagnosis='比较直流误差及小信号带宽。原厂文件仅在本机缓存。')
    raise ValueError('此图纸没有对应任务，或给出了未声明的参数。')


def run_folder(store,base):
    root=store.folder/'runs'/base
    root.mkdir(parents=True,exist_ok=True)
    return root


def record(store,base,g,key,params,result):
    folder=run_folder(store,base)
    name=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+secrets.token_hex(5)
    meta=dict(id=name,design=base,source=g.get('source_sha256'),revision=source_revision(g),
              bindings=g.get('review_bindings',{}),key=key,params=params,title=result['title'],status=result['status'],
              time=datetime.now(timezone.utc).isoformat(timespec='seconds'),
              solver=sorted({s for c in result.get('cases',[]) for s in c.get('log',[]) if 'ngspice-' in s}))
    result['record']=meta.copy()
    payload=json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    meta['sha256']=sha256(payload).hexdigest()
    tmp=folder/(name+'.tmp')
    with gzip.open(tmp,'wb',compresslevel=3) as f:
        f.write(payload)
    tmp.replace(folder/(name+'.json.gz'))
    (folder/(name+'.meta')).write_text(json.dumps(meta,ensure_ascii=False),'utf8')
    return meta


def records(store,base):
    folder=run_folder(store,base)
    return [json.loads(p.read_text('utf8')) for p in sorted(folder.glob('*.meta'),reverse=True)[:60]]


def read_record(store,base,run_id):
    if not isinstance(run_id,str) or not re.fullmatch(r'\d{8}T\d{6}Z-[0-9a-f]{10}',run_id):
        raise ValueError('无效运行编号')
    root=run_folder(store,base)
    meta=json.loads((root/(run_id+'.meta')).read_text('utf8'))
    with gzip.open(root/(run_id+'.json.gz'),'rb') as f:
        raw=f.read()
    if sha256(raw).hexdigest()!=meta['sha256']:
        raise ValueError('报告已变化，无法给出可复核的结论。')
    return json.loads(raw)


def summary(result):
    out={k:v for k,v in result.items() if k!='cases'}
    out['cases']=[dict(name=c.get('name'),metrics=c.get('metrics',{}),settings=c.get('settings',{}),
                       columns=(c.get('waveform') or {}).get('columns',[]),samples=len((c.get('waveform') or {}).get('rows',[])))
                  for c in result.get('cases',[])]
    return out


def diagnosis(result,question,ai=False):
    evidence=[row.get('detail') or row.get('name') for row in result.get('checks',[]) if isinstance(row,dict)]
    warnings=[f"{'、'.join(w['refs'])} {w['reason']} {w['fix']}" for w in result.get('operating',[])]
    evidence=[x for x in [*warnings,*evidence] if x][:18]
    case=result.get('cases',[])
    controls=[f"{c.get('name')} {str({k:c['metrics'][k] for k in ('min_adc_V','max_adc_V','rising','falling','last_V') if k in c.get('metrics',{})})}"
              for c in case if c.get('metrics') and any(k in c['metrics'] for k in ('min_adc_V','last_V'))]
    options=list(dict.fromkeys([result['diagnosis'],*evidence,*controls]))[:25]
    receipt=None
    if ai:
        from astra_reader import choose
        receipt=choose('选择与这个问题最相关且可由采样复查的一条证据。'+question[:350],options)
    return dict(question=question,diagnosis=receipt.get('selected') if receipt and receipt.get('selected') else options[0],
                evidence=options,receipt=receipt,restrictions=result.get('scope',[]))


def operate(action,g,req,store):
    original,base=store.snapshot(g)
    if action=='audit':
        result=audit(original)
        result['board']=original.get('board_evidence',{}).get('totals')
        result['quarantine']=original.get('quarantine')
        if g.get('review_bindings'):
            current=audit(g)
            # Preserve original limits and add findings introduced by the reviewed work copy.
            keys={digest(x) for x in result['findings']}
            result['after_review']=[f for f in current['findings'] if digest(f) not in keys]
            result['current_operating']=current['operating']
        return result
    if action=='experiments':
        return dict(tasks=tasks(original),runs=records(store,base),current=source_revision(g))
    if action=='run':
        key=req['key']
        params=req.get('params',{})
        if not isinstance(params,dict) or (key not in DYNAMIC and key not in {t['key'] for t in tasks(original)}|{'replay'}):
            raise ValueError('没有识别到所选的可运行任务')
        result=run(original,key,params,current=g,store=store)
        if key.startswith(('probe/','trigger/','chain/')):
            result['stress_findings']=stress_from_cases(original,result)
            if any(f['severity']=='critical' for f in result['stress_findings']):
                result['status']='blocked'
        record(store,base,g,key,params,result)
        return summary(result)
    if action in ('result','diagnosis'):
        result=read_record(store,base,req['run'])
        if 'scenario_revision' in result:
            from .scenario_timeline import verify_report
            verify_report(result, source_revision(g), req.get('scenario_revision'))
        if action=='diagnosis':
            return diagnosis(result,str(req.get('question','')),req.get('ai') is True)
        if 'case' in req:
            index=req['case']
            if type(index)!=int or not 0<=index<len(result.get('cases',[])):
                raise ValueError('试验索引超出范围。')
            return result['cases'][index]
        return result if req.get('full') is True else summary(result)
    raise ValueError('操作尚不可用')

def stress_from_cases(graph,result):
    from .audit import stresses
    task=result.get('task',{})
    mappings={'source_V':'source','coupled_V':'coupled','selected_V':'selected','buffer_V':'buffer',
              'ADC_V':'adc','threshold_V':'threshold','frequency_pin_V':'frequency'}
    task_nodes=task.get('probes',{})
    ground=task.get('ground')
    if not ground:
        return []
    findings=[]
    for i,c in enumerate(result.get('cases',[])):
        w=c.get('waveform',{})
        cols=w.get('columns',[])
        if not cols or cols[0]!='time_s':
            continue
        rows=w['rows']
        nets={ground:[0]*len(rows)}
        for j,column in enumerate(cols):
            n=task_nodes.get(mappings.get(column)) if task_nodes else task.get({'input_V':'input','output_V':'output'}.get(column))
            if n:
                nets[n]=[r[j] for r in rows]
        traces=dict(time=[r[0] for r in rows],nets=nets,reference=ground)
        for p in graph['parts']:
            if len(p['nets'])!=2 or not set(p['nets'])<=nets.keys():
                continue
            for f in stresses(p,traces):
                if f['code'] in ('over_limit','low_margin','reversed_polarity'):
                    f.update(case=i)
                    findings.append(f)
    return findings
