"""I²C pull-up design investigation, ideal open-drain single-net domain."""
from __future__ import annotations
import copy, csv, io, json, math, zipfile
from pathlib import Path
from contest_circuit import FIX, Incomplete, checknum, digest, do_i2c, validate_graph
from circuit import magnitude

E24=(10,11,12,13,15,16,18,20,22,24,27,30,33,36,39,43,47,51,56,62,68,75,82,91)
K=math.log(7/3)

def demo_files(value=None):
    """The bundled source fixture only: revise one value, reimport, never write originals."""
    from import_eprj3 import import_eprj3
    from editor_topology import compile_document
    path=FIX/'i2c'
    files={p.relative_to(path).as_posix():p.read_bytes() for p in sorted(path.rglob('*')) if p.is_file() and p.suffix in ('.eprj3','.esch2')}
    before={key:digest(v) for key,v in files.items()}
    if value is not None:
        key='sch/main/p1.esch2'
        lines=files[key].decode('utf8').splitlines(keepends=True);hits=0
        for i,raw in enumerate(lines):
            head,sep,data=raw.rstrip('\r\n').partition('||')
            if not sep or not data.endswith('|'):continue
            meta, rec=json.loads(head),json.loads(data[:-1])
            if meta.get('type')=='ATTR' and meta.get('id')=='R1v' and rec=={'parentId':'R1','key':'Value','value':'4.7k'}:
                rec['value']=format(value,'.12g')
                lines[i]=head+'||'+json.dumps(rec,ensure_ascii=False)+'|'+raw[len(raw.rstrip('\r\n')):]
                hits+=1
        if hits!=1:raise Incomplete('样例来源或 R1 原值改变，拒绝自动写入。')
        files[key]=''.join(lines).encode('utf8')
    g=compile_document(import_eprj3(files));validate_graph(g)
    if value is not None:
        r=next((p for p in g['parts'] if p['ref']=='R1'),{})
        if magnitude(r.get('value'),'R')!=value or set(r.get('nets',[]))!={'VDD','SDA'}:
            raise Incomplete('原生修订样例重读后与预期 R1 及连接不符。')
    return g,{key:v.decode('utf8') for key,v in files.items()},before

def close(t,g,initial,topology,*,fixture=False):
    """Estimate an analytical monotone boundary, bracket via SPICE and retest E24 proposal."""
    initial=initial[0]
    r=initial['parameters']['pullup_ohm']
    supply=initial['parameters']['supply_V']
    high=max(t['bus_capacitance_range_pF']) if 'bus_capacitance_range_pF' in t else t['bus_capacitance_pF']
    limit=initial['metrics']['limit_ns']
    rt=checknum(t.get('pullup_tol_pct',0), '电阻容差(%)',0,50)/100
    ct=checknum(t.get('bus_cap_tol_pct',0),'等效总线电容额外裕量(%)',0,100)/100
    cmax=high*(1+ct);rhigh=r*(1+rt)
    sink=t.get('sink_mA');vol=t.get('vol_max_V')
    sink_known=sink is not None and vol is not None
    lower=(supply-vol)*1000/sink/(1-rt) if sink_known else 0.
    upper=limit/(K*cmax*.001*(1+rt))
    target=upper*.90
    def wave(res,pf,name,*,corner=False,source_graph=None):
        gg=copy.deepcopy(g if source_graph is None else source_graph)
        # Only temporary work graph; source bytes and live editor remain untouched.
        selected=[p for p in gg['parts'] if p.get('ref')==topology['pullup_ref']]
        if len(selected)!=1:raise Incomplete('上拉电阻位号不唯一。')
        selected[0]['value']=format(res,'.15g')
        args={k:v for k,v in t.items() if k not in ('bus_capacitance_range_pF','pullup_candidates_ohm')}
        args.update(bus_capacitance_pF=pf,pullup_candidates_ohm=[res])
        if corner:args.pop('sink_mA',None);args.pop('vol_max_V',None)
        case,_,_=do_i2c(args,gg);case=case[0];case['name']=name
        if case['metrics']['error_pct']>.2:raise RuntimeError('解析对照与 SPICE 测量偏差过大，未生成修订结论。')
        return case
    boundary=limit/(K*rhigh*.001)
    below,above=[wave(rhigh,boundary*f,n,corner=True) for f,n in ((.997,'边界验证 · 未超标侧'),(1.003,'边界验证 · 超标侧'))]
    if not below['metrics']['rise_time_pass'] or above['metrics']['rise_time_pass']:
        raise RuntimeError('SPICE 复核未能夹住边界，拒绝给出自动建议。')
    original=wave(rhigh,cmax,'改前 · 同一最大负载和正容差',corner=True)
    orig_i=(supply-vol)*1000/(r*(1-rt)) if sink_known else None
    def i_check(res):
        return None if not sink_known else (supply-vol)*1000/(res*(1-rt))
    result={'status':'within_limits','basis':'ideal_open_drain_rc','pullup':{
               'ref':topology['pullup_ref'],'signal_net':topology['signal'],'rail_net':topology['supply_net'],
               'original_ohm':r,'diagnosis':'所选导线的上拉电阻与总线总电容共同决定释放后的上升时间。'},
            'input':{'maximum_nominal_pf':high,'maximum_effective_pf':cmax,'fixed_supply_V':supply,
                     'pullup_tol_pct':rt*100,'bus_cap_tol_pct':ct*100,'timing_limit_ns':limit,'sink_mA':sink,'vol_max_V':vol},
            'boundary':{'original_nominal_limit_pf':limit/(K*r*.001),'original_effective_limit_pf_at_r_plus':boundary,
                        'original_nominal_load_limit_with_tolerances_pf':boundary/(1+ct),
                        'spice_pass_sample_pf':below['parameters']['bus_capacitance_pF'],
                        'spice_fail_sample_pf':above['parameters']['bus_capacitance_pF'],
                        'spice_pass_ns':below['metrics']['rise_ns'],'spice_fail_ns':above['metrics']['rise_ns']},
            'before':{'max_rise_ns':original['metrics']['rise_ns'],'static_sink_mA_at_low_r':orig_i},
            'candidate':None,
            'limitations':['只验证所选单根线的上升时间上限和给定 IOL/VOL 的静态电流预算。',
                 '未验证温漂、器件真实 VOL 波形、上升时间下限、其他协议参数或实物。',
                 '若输入容差为零或未填，则对应参数按标称量，不表示器件无实际误差。']}
    cases=[original,below,above]
    if original['verdict']=='pass' and (orig_i is None or orig_i<=sink):
        if not sink_known:result['status']='timing_only'
        return result,cases
    if not sink_known:
        result['status']='needs_sink_evidence'
        return result,cases
    # Prefer largest E24 under a 10% timing reserve; consider values with less
    # reserve only if the guaranteed sink budget leaves no reserved candidate.
    choices=sorted({float(n)*10.**i for n in E24 for i in range(-1,8) if lower<=n*10.**i<=upper*.998},reverse=True)
    choices=[x for x in choices if x<=target]+[x for x in choices if x>target]
    if not choices:
        result.update(status='no_safe_candidate',allowed_nominal_ohm=[lower,upper])
        return result,cases
    new=choices[0]
    revised=None;git=None
    if fixture:
        base,base_files,hashes=demo_files()
        revised,new_files,_=demo_files(new)
        fp=lambda graph:{p['ref']:(p['kind'],tuple(p['nets']),p['value']) for p in graph['parts']}
        aa,bb=fp(base),fp(revised)
        if set(aa)!=set(bb) or [x for x in aa if aa[x]!=bb[x]]!=['R1'] or aa['R1'][:2]!=bb['R1'][:2]:
            raise Incomplete('修订后不仅改变 R1 阻值，自动交付已拒绝。')
        old_graph=fp(g)
        if old_graph!=aa:raise Incomplete('当前图与可自动修订的原生样例不一致。')
        git={'original':base_files,'revised':new_files,'source_sha256':hashes,
             'revised_sha256':{key:digest(v.encode('utf8')) for key,v in new_files.items()},
             'independently_reimported':True}
    nominal=wave(new,high,'改后 · 原生修订重导的标称' if fixture else '改后 · 临时网表标称',source_graph=revised)
    after=wave(new*(1+rt),cmax,'改后 · 同一最大负载和正容差',corner=True,source_graph=revised)
    after_i=i_check(new)
    if after['verdict']!='pass' or after_i>sink:raise RuntimeError('建议未通过改后复验，不发布为通过。')
    result.update(status='adjusted_and_verified',allowed_nominal_ohm=[lower,upper],
        candidate={'new_ohm':new,'series':'E24','max_rise_ns':after['metrics']['rise_ns'],'rise_margin_ns':limit-after['metrics']['rise_ns'],
                   'static_sink_mA_at_low_r':after_i,'static_sink_margin_mA':sink-after_i,
                   'native_project_reimported':bool(git)},revised_project=git)
    return result,[original,after,nominal,below,above]

def make_bundle(report):
    result=report.get('result',{});closure=result.get('closure')
    if not closure:return None
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w',compression=zipfile.ZIP_DEFLATED) as z:
        def js(name,v):
            z.writestr(name,json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False).encode('utf8'))
        js('report.json',report)
        js('replay-task.json',{'kind':'rc-lab-task','demo':report.get('demo'),'task':report.get('task'),'receipt':None})
        for n,c in enumerate(result.get('cases',[]),1):
            root=f'waveforms/{n:02d}'
            z.writestr(root+'.cir',c['netlist'])
            f=io.StringIO();w=csv.writer(f);w.writerow(c['waveform']['columns']);w.writerows(c['waveform']['rows'])
            z.writestr(root+'.csv',f.getvalue())
        project=closure.get('revised_project')
        if project:
            for label in ('original','revised'):
                for file,source in project[label].items():z.writestr(f'{label}/{file}',source)
        z.writestr('README.md','''# 电路自动边界与修订复验
- report.json 含原始输入、元件与网络、边界两侧求解结果、改前改后比较与保留条件。
- replay-task.json 可在 RC Lab「目标仿真」加载。若不是内置样例，先导入同版本原工程。
- waveforms 中每组有独立 ngspice 网表和 CSV；序号对应 report.json 的 result.cases。
- 只有已核对的内置样例附原生工程副本：original / revised 各为一套完整的测试工程目录。原件没有被写入。改版由 RC Lab 的原生导入器重读后复跑，未声称已在官方桌面 EDA 中复验。
- I²C 只验证单线等效开漏、上升时间与指定 IOL/VOL 静态预算，不代表总线协议合规。
- RC 只验证无额外负载的一阶低通，温度系数、温度范围和制造容差以任务或报告为准。
- 直流分压只验证纯电阻负载、独立容差和空载电流约束：导出曲线是直流负载扫描，不是瞬态波形。
- 上述仿真均不替代厂商保证或实物测量。
''')
    return b.getvalue()

