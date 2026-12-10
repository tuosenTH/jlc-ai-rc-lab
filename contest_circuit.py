"""Project-bound measurements for the contest assistant. No user text is executed as SPICE.
Each simulator call uses a fresh ngspice process. The .eprj3 sources, generated decks,
original simulator logs, numeric vectors and independently evaluated limits are replayable.
"""
from __future__ import annotations
import hashlib, json, math, os, subprocess, sys
from pathlib import Path
from circuit import magnitude

ROOT=Path(__file__).resolve().parent
FIX=ROOT/'verification'/'contest-circuit'/'fixtures'
SCHEMA='rc-lab.measured-circuit.v1'
REFS={'ngspice':'https://ngspice.sourceforge.io/docs.html',
      'i2c':'https://www.nxp.com/docs/en/user-guide/UM10204.pdf'}
MODES={'standard':1000.,'fast':300.,'fast_plus':120.}
class Incomplete(ValueError):pass
def digest(v):
    raw=v if isinstance(v,bytes) else json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()
def checknum(x,title,lo,hi):
    if isinstance(x,bool) or not isinstance(x,(float,int)) or not math.isfinite(x) or not lo<=x<=hi:raise ValueError(f'{title}: 需要 {lo:g} 至 {hi:g} 范围内的有限数值。')
    return float(x)
def values(x,title,lo,hi):
    if not isinstance(x,list) or not 0<len(x)<=8:raise ValueError(title+' 需提供 1–8 个候选值。')
    return list(dict.fromkeys(checknum(v,title,lo,hi) for v in x))
def required(t,k):
    if k not in t or t[k] is None or t[k]=='':raise Incomplete(k+'：请补充此项及其来源。')
    return t[k]
def load_fixture(name):
    if name not in ('rc100','rc200','i2c'):raise ValueError('未知原生样例')
    from import_eprj3 import import_eprj3
    from editor_topology import compile_document
    path=FIX/name
    files={p.relative_to(path).as_posix():p.read_bytes() for p in sorted(path.rglob('*')) if p.is_file() and p.suffix in ('.eprj3','.esch2')}
    doc=import_eprj3(files);g=compile_document(doc)
    return {'name':name,'graph':g,'source_files':{n:digest(raw) for n,raw in files.items()}}
def select_nets(t,g,k):
    n=required(t,k)
    if not isinstance(n,str) or n not in g['nets']:raise Incomplete(k+'：网络不属于当前原理图；请重新选择。')
    return n
def select_part(t,g,k,kind):
    r=required(t,k)
    found=[p for p in g['parts'] if p.get('ref')==r]
    if len(found)!=1 or found[0].get('kind')!=kind or len(found[0].get('nets',[]))!=2:
        raise Incomplete(k+'：需要唯一且有两个已知引脚的'+kind+'元件。')
    raw=found[0]
    if raw.get('sim_params'):raise Incomplete(r+'：有自定义参数，专项未映射，请确认等效模型。')
    try: v=magnitude(raw['value'],kind)
    except (ValueError,KeyError) as e: raise Incomplete(r+'：工程参数缺失或单位不明确。') from e
    return raw,checknum(v,r,1e-15,1e13)
def cross(xs,ys,v,up,after=None,logx=False):
    for i in range(1,len(xs)):
        x0,x1=xs[i-1:i+1];y0,y1=ys[i-1:i+1]
        if after is not None and x1<after:continue
        if (y0<v<=y1 if up else y0>v>=y1):
            a=(v-y0)/(y1-y0)
            return math.exp(math.log(x0)+a*math.log(x1/x0)) if logx else x0+a*(x1-x0)
    raise RuntimeError('实际数据没有跨越测量阈值，拒绝给出结果。')
def spice(lines,keys):
    p=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),'--spice-worker'],
        input=json.dumps([lines,keys]),text=True,encoding='utf-8',capture_output=True,
        env={**os.environ,'PYTHONIOENCODING':'utf-8'},cwd=ROOT,timeout=25)
    if p.returncode:raise RuntimeError('ngspice 未完成，没有使用理论值代替求解。 '+(p.stderr or p.stdout)[-350:])
    data=json.loads(p.stdout);v=data['vectors']
    if len(set(map(len,v.values())))!=1 or len(v[keys[0]])<3 or not all(math.isfinite(x) for a in v.values() for x in a):raise RuntimeError('ngspice 返回空波形或非有限数值。')
    return [v[k] for k in keys],data['log']
def pack(name,params,metrics,wv,cols,lines,log,verdict):
    return dict(name=name,parameters=params,metrics=metrics,verdict=verdict,
                waveform={'columns':cols,'rows':list(map(list,zip(*wv)))},netlist='\n'.join(lines)+'\n',
                log=log,netlist_sha256=digest(('\n'.join(lines)+'\n').encode()))
def validate_graph(g):
    if not isinstance(g,dict) or not isinstance(g.get('parts'),list) or not isinstance(g.get('nets'),(dict,list)):raise Incomplete('project：缺少已导入的原理图连接图。')
    if any(e.get('severity')=='error' for e in g.get('erc',[]) if isinstance(e,dict)):raise Incomplete('当前原理图有 ERC 错误，请先处理冲突的网络和引脚。')
def edges(g,used,touched,exceptions):
    extras=[]
    for p in g['parts']:
        if p.get('ref') in used or not (set(p.get('nets',[]))&touched):continue
        if p.get('kind')=='TERMINAL':continue
        if p.get('kind') in exceptions and not p.get('sim_params'):extras.append(p)
        else:raise Incomplete(f"{p.get('ref','?')} 连接到测量节点，尚不能证明其负载或边界；未忽略该器件。")
    return extras
def do_rc(t,g):
    i=select_nets(t,g,'input');o=select_nets(t,g,'output');z=select_nets(t,g,'ground')
    r,rv=select_part(t,g,'resistor_ref','R');c,cv=select_part(t,g,'capacitor_ref','C')
    if len({i,o,z})!=3 or set(r['nets'])!={i,o} or set(c['nets'])!={o,z}:raise Incomplete('拓扑不是选中 R 串联、C 对参考地下拉的一阶低通。')
    for k,want in [('resistance_ohm',rv),('capacitance_nF',cv*1e9)]:
        if k in t and not math.isclose(checknum(t[k],k,1e-15,1e19),want,rel_tol=1e-6):raise Incomplete(k+' 与原理图基线不一致，请选择对应版本或将更改明确列为候选。')
    loads=[];notes=['输入为理想小信号源（AC=1 V，输出阻抗为零），相对于低频增益测量半功率点（−3.0103 dB）。不代表实际元件容差或实测。']
    for p in edges(g,{r['ref'],c['ref']},{o},{'R'}):
        if set(p['nets'])!={o,z}:raise Incomplete(p['ref']+' 形成额外支路，专项不把它当作对地负载。')
        loads.append((p['ref'],checknum(magnitude(p['value'],'R'),p['ref'],1e-9,1e15)))
    if 'load_ohm' in t:loads.append(('external',checknum(t['load_ohm'],'load_ohm',1e-6,1e14)))
    rs=rv if not loads else 1/(1/rv+sum(1/x[1] for x in loads))
    cs=values(t['capacitance_candidates_F'],'capacitance_candidates_F',1e-15,1.) if 'capacitance_candidates_F' in t else []
    cases=[]
    for idx,cap in enumerate(dict.fromkeys([cv,*cs])):
        theory=1/(2*math.pi*rs*cap)
        decade=math.floor(math.log10(theory));lo=10.**(decade-4);hi=10.**(decade+4)
        d=['Contest RC small-signal transfer','Vdrive in 0 DC 0 AC 1',f'Rseries in out {rv:.15g}',f'Cshunt out 0 {cap:.15g}',*[f'Rload{j} out 0 {l:.15g}' for j,(_,l) in enumerate(loads)],f'.ac dec 100 {lo:.15g} {hi:.15g}', '.end']
        (f,amp),log=spice(d,['frequency','v(out)'])
        db=[20*math.log10(v) for v in amp];target=db[0]-10*math.log10(2)
        measured=cross(f,db,target,False,logx=True);err=abs(measured/theory-1)*100
        cases.append(pack(('baseline' if not idx else f'alternative-{idx}'),{'resistance_ohm':rv,'capacitance_F':cap,'loads_ohm':dict(loads)},
          {'cutoff_Hz':measured,'theory_Hz':theory,'error_pct':err,'tolerance_pct':2.,'low_frequency_gain_dB':db[0],'threshold_dB':target,'point_count':len(f)},
          [f,db],['frequency_Hz','gain_dB'],d,log,'pass' if err<=2 else 'fail'))
    return cases,notes,{'input':i,'output':o,'ground':z,'resistor_ref':r['ref'],'capacitor_ref':c['ref'],'loads':dict(loads)}
def do_i2c(t,g):
    s=select_nets(t,g,'signal');z=select_nets(t,g,'ground')
    rr={**t,'pullup_ref':t.get('pullup_ref') or t.get('resistor_ref')}
    r,rv=select_part(rr,g,'pullup_ref','R')
    others=set(r['nets'])-{s}
    if s==z or len(others)!=1 or z in others or s not in r['nets']:raise Incomplete('上拉必须连接指定信号与独立电源网络。')
    rail=next(iter(others))
    if t.get('supply_net') and t['supply_net']!=rail:raise Incomplete('上拉电阻另一端与指定电源网不符。')
    notes=['判定仅针对选定线的上升时间上限，不含下限；不代表整条总线合规。100% 表示给定上拉电源；t_r 是实算波形在 30% 和 70% 处线性插值的时间差。低电平由理想开关产生，不是芯片的 VOL。','总线电容是整条线的总值（器件、走线、探头等之和）；单值/范围工况替换等效总容，不与原理图中的标称电容重复相加。']
    caps_from_graph={}
    for p in edges(g,{r['ref']},{s},{'C'}):
        if set(p['nets'])!={s,z}:raise Incomplete('信号上存在非对地电容，不能视为已知总线负载。')
        caps_from_graph[p['ref']]=checknum(magnitude(p['value'],'C')*1e12,p['ref'],1e-3,1e9)
    supply=checknum(required(t,'supply_V'),'supply_V',0.05,100.)
    if 'bus_capacitance_range_pF' in t:
        caps=values(t['bus_capacitance_range_pF'],'bus_capacitance_range_pF',.001,1e7)
        if 'bus_capacitance_pF' in t or len(caps)!=2 or caps[0]>=caps[1]:raise ValueError('电容范围要求两个升序端点，不能同时指定单值。')
    else:caps=[checknum(required(t,'bus_capacitance_pF'),'bus_capacitance_pF',.001,1e7)]
    if 'limit_ns' in t:limit=checknum(t['limit_ns'],'limit_ns',1.e-3,1e9)
    else:
        mode=required(t,'mode')
        if mode not in MODES:raise Incomplete('明确上升时间上限，或指定 Standard / Fast / Fast-mode Plus。')
        limit=MODES[mode]
    if 'mode' in t and (t['mode'] not in MODES or MODES[t['mode']]!=limit):raise ValueError('自定义阈值与指定 I²C 模式不匹配。')
    ps=values(t.get('pullup_candidates_ohm',[rv]) if t.get('auto_close') is True else required(t,'pullup_candidates_ohm'),'pullup_candidates_ohm',1.,1e8)
    sink=t.get('sink_mA');vol=t.get('vol_max_V')
    if sink is not None:sink=checknum(sink,'sink_mA',1e-9,1e4)
    if vol is not None:vol=checknum(vol,'vol_max_V',0.,supply)
    if vol is not None and vol>=supply:raise ValueError('VOL(max) 必须低于上拉电压。')
    notes+=['未验证协议时序、噪声余量、双线交互或整机合规。'+('缺少器件对应工况下的 IOL/VOL 保证值，低电平灌电流能力未知。' if sink is None or vol is None else '按提供的 IOL/VOL 保证点另做静态负载线校核，不将其当作实测 VOL。')]
    cases=[]
    for idx,rp in enumerate(dict.fromkeys([rv,*ps])):
        for pf in caps:
            cap=pf*1e-12;tau=rp*cap;release=1.5*tau
            # Switch time/RC ratio fixed; higher bounded grid density keeps interpolation
            # well below the acceptance tolerance without replacing SPICE with a formula.
            rise=tau/500;step=tau/120;ron=min(1.e-3,rp*1.e-5)
            d=['Contest I2C ideal open-drain release',f'Vrail vdd 0 DC {supply:.15g}',f'Rpu vdd sda {rp:.15g}',f'Cbus sda 0 {cap:.15g}',
               f'Vgate gate 0 PULSE(1 0 {release:.15g} {rise:.15g} {rise:.15g} {15*tau:.15g} {30*tau:.15g})','Sod sda 0 gate 0 OD',
               f'.model OD SW(Ron={ron:.15g} Roff=1e15 Vt=0.5 Vh=0)', '.options reltol=1e-6',f'.tran {step:.15g} {10*tau:.15g} 0 {step:.15g}', '.end']
            (tm,vs),log=spice(d,['time','v(sda)'])
            t30=cross(tm,vs,.3*supply,True,after=release);t70=cross(tm,vs,.7*supply,True,after=release)
            ns=(t70-t30)*1e9;theory=math.log(7/3)*tau*1e9;err=abs(ns/theory-1)*100
            met={'rise_ns':ns,'rise_time_ns':ns,'t30_ns':t30*1e9,'t70_ns':t70*1e9,'low_threshold_V':.3*supply,
              'high_threshold_V':.7*supply,'limit_ns':limit,'theory_ns':theory,'error_pct':err,'tolerance_pct':2.,
              'rise_time_pass':ns<=limit,'rise_margin_ns':limit-ns,'verdict_scope':'rise_time_upper_limit_only','sink_check':'unknown','point_count':len(tm)}
            if sink is not None and vol is not None:
                need=(supply-vol)*1000/rp
                met.update(required_sink_at_vol_mA=need,guaranteed_sink_mA=sink,vol_limit_V=vol,sink_check='pass' if need<=sink else 'fail')
            cases.append(pack(('baseline' if not idx else f'alternative-{idx}')+f' @ {pf:g} pF',
              {'pullup_ohm':rp,'bus_capacitance_pF':pf,'supply_V':supply},
              met,[tm,vs],['time_s','SDA_V'],d,log,'fail' if err>2 or ns>limit else 'pass'))
    return cases,notes,{'signal':s,'ground':z,'supply_net':rail,'pullup_ref':r['ref'],'schematic_shunt_pF':caps_from_graph}

def execute(task,project=None):
    """Return JSON-safe data; no persistent mutation. Only presets use preset assumptions."""
    a=task.get('analysis') if isinstance(task,dict) else None
    result={'schema':SCHEMA,'analysis':a,'status':'invalid','cases':[],'missing':[],'references':REFS}
    try:
        if a not in ('rc_cutoff','i2c_rise'):raise ValueError('该专项仅支持 rc_cutoff / i2c_rise。')
        t=dict(task)
        if project is None:
            fixture='rc100' if a=='rc_cutoff' else 'i2c'
            project=load_fixture(fixture)
            if a=='rc_cutoff':
                defaults=dict(input='IN',output='OUT',ground='GND',resistor_ref='R1',capacitor_ref='C1',capacitance_candidates_F=[2e-7])
            else:
                defaults=dict(signal='SDA',ground='GND',pullup_ref='R1',supply_V=3.3,pullup_candidates_ohm=[2200.])
                if 'bus_capacitance_range_pF' not in t:defaults['bus_capacitance_pF']=100.
                if 'limit_ns' not in t and 'mode' not in t:defaults['mode']='fast'
            t={**defaults,**t}
            result['fixture']=fixture
        if not isinstance(project,dict):raise Incomplete('project：须选择原理图或明确选择样例。')
        g=project.get('graph',project);validate_graph(g)
        if a=='i2c_rise' and 'signal' not in t and 'output' in t:t['signal']=t['output']
        graph_data=[{k:p.get(k) for k in ('id','ref','kind','value','nets','pin_numbers','sim_params')} for p in g['parts']]
        result.update(project={'name':project.get('name',g.get('name','当前原理图')),'graph_sha256':digest(graph_data),'source_files':project.get('source_files',{}),'parts':graph_data},task=t)
        rc_auto=a=='rc_cutoff' and t.get('auto_close') is True
        args={k:v for k,v in t.items() if k!='capacitance_candidates_F'} if rc_auto else t
        cases,notes,boundary=(do_rc if a=='rc_cutoff' else do_i2c)(args,g)
        if rc_auto:
            from contest_rc_closure import close
            result['closure'],cases=close(t,g,cases,boundary,fixture=result.get('fixture')=='rc100')
            notes=result['closure']['limitations']
        if a=='i2c_rise' and t.get('auto_close') is True:
            from contest_i2c_closure import close
            result['closure'],cases=close(t,g,cases,boundary,fixture=result.get('fixture')=='i2c')
            notes=result['closure']['limitations']
        if result.get('fixture')=='rc100' and not rc_auto:
            for case in cases:
                cap=case['parameters']['capacitance_F']
                # Baseline and the bundled 200nF ECO are independent imports.
                # Re-measure the second project's baseline; never merely stamp a hash onto a synthetic change.
                label='rc100' if case['name']=='baseline' else ('rc200' if math.isclose(cap,2e-7,rel_tol=1e-10) else '')
                if not label:continue
                feat=load_fixture(label) if label=='rc200' else project
                if label=='rc200':
                    args={k:v for k,v in t.items() if k not in ('capacitance_candidates_F','capacitance_nF')}
                    physical,_,_=do_rc(args,feat['graph']);observed=physical[0]
                    if not math.isclose(observed['parameters']['capacitance_F'],cap,rel_tol=1e-10) or not math.isclose(case['metrics']['cutoff_Hz'],observed['metrics']['cutoff_Hz'],rel_tol=1e-6):
                        raise RuntimeError('独立改版工程与候选不匹配，拒绝附加验证结果。')
                    observed['name']=case['name'];case.update(observed)
                case['input_revision']={'name':label,'source_files':feat['source_files'],'independently_imported':True}
        result.update(status='completed',solver='ngspice shared-library (isolated local process)',scope='AC first-order transfer' if a=='rc_cutoff' else 'Ideal open-drain release; rise-time verdict only',
           cases=cases,notes=notes,boundary=boundary,all_numerically_verified=all(c['metrics']['error_pct']<=2 for c in cases))
    except Incomplete as e:result.update(status='needs_input',missing=[str(e)],error=str(e))
    except (ValueError,TypeError,KeyError,ArithmeticError) as e:result.update(status='invalid',error=str(e))
    except (OSError,RuntimeError,subprocess.TimeoutExpired) as e:result.update(status='solver_failed',error=str(e))
    return result

def _main():
    if sys.argv[1:]==['--spice-worker']:
        from solver import solve_deck
        d,keys=json.load(sys.stdin);v,log=solve_deck(d,keys)
        vs={k:[abs(y) if k=='v(out)' else y.real for y in x] for k,x in v.items()}
        print(json.dumps({'vectors':vs,'log':log},ensure_ascii=True,allow_nan=False));return
    import argparse
    ap=argparse.ArgumentParser(description='Replay measured circuit contest tasks')
    ap.add_argument('analysis',choices=['rc_cutoff','i2c_rise']);ap.add_argument('--out',type=Path);ap.add_argument('--task',type=Path)
    ns=ap.parse_args();t=json.loads(ns.task.read_text(encoding='utf-8-sig')) if ns.task else {}
    if 'analysis' in t and t['analysis']!=ns.analysis:ap.error('analysis 不匹配')
    result=execute({**t,'analysis':ns.analysis})
    if ns.out: 
        ns.out.mkdir(parents=True,exist_ok=True)
        (ns.out/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        import csv
        for j,c in enumerate(result['cases']):
            base=ns.out/f'case-{j+1:02}'
            base.with_suffix('.cir').write_text(c['netlist'],encoding='ascii')
            base.with_suffix('.log').write_text('\n'.join(c['log']),encoding='utf-8')
            with base.with_suffix('.csv').open('w',newline='',encoding='utf-8') as f:
                w=csv.writer(f);w.writerow(c['waveform']['columns']);w.writerows(c['waveform']['rows'])
    print(json.dumps({'status':result['status'],'error':result.get('error'),'cases':[(x['name'],x['metrics'],x['verdict']) for x in result['cases']]},ensure_ascii=False))
    if result['status']!='completed' or not result.get('all_numerically_verified'):sys.exit(1)
if __name__=='__main__':_main()
