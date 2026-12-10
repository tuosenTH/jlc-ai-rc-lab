"""Bounded, project-bound DC divider diagnosis and E24 redesign."""
from __future__ import annotations
import json, math
from contest_circuit import Incomplete, checknum, digest, edges, pack, required, select_nets, select_part, spice, validate_graph
from contest_i2c_closure import E24
from circuit import magnitude

PARAMS=('supply_V','divider_supply_tol_pct','divider_r_tol_pct','divider_load_range_ohm','divider_output_band_V','divider_idle_limit_mA')
TARGETS={'supply_net':'nets','output_net':'nets','ground_net':'nets','top_ref':'refs','bottom_ref':'refs'}
QUESTION='检查直流分压带载：供电 5 V，电源容差 2%，电阻容差 1%，负载范围 10 到 100 kΩ，目标输出 2.25 到 2.60 V，空载电流上限 2 mA。'

def demo_files(values=None):
    from contest_circuit import FIX
    src=FIX/'rc100'
    manifest=json.loads((src/'rc100.eprj3').read_text('utf8'));manifest['name']='divider_load'
    source=(src/'sch/main/p1.esch2').read_bytes().decode('utf8')
    changes={'"title": "rc100"':'"title": "直流分压带载"','"id": "C1':'"id": "R2','"parentId": "C1"':'"parentId": "R2"',
             '"value": "C1"':'"value": "R2"','"value": "sc"':'"value": "sr"','"value": "1k"':'"value": "10k"',
             '"value": "100nF"':'"value": "10k"','"value": "IN"':'"value": "VDD"'}
    for a,b in changes.items():
        if a not in source:raise Incomplete('内置分压样例原生模板已变动。')
        source=source.replace(a,b)
    if values is not None:
        for ref,v in zip(('R1','R2'),values):
            old=f'"parentId": "{ref}", "key": "Value", "value": "10k"'
            if source.count(old)!=1:raise Incomplete('内置分压样例修改位号不唯一。')
            source=source.replace(old,old.replace('10k',format(v,'.12g')))
    return {'divider_load.eprj3':json.dumps(manifest,ensure_ascii=False,indent=2)+'\n','sch/main/p1.esch2':source}

def graph(files):
    from import_eprj3 import import_eprj3
    from editor_topology import compile_document
    return compile_document(import_eprj3({key:f.encode('utf8') for key,f in files.items()}))

def lim(x,name,lo,hi):
    if not isinstance(x,list) or len(x)!=2:raise Incomplete(name+' 必须有两个端点。')
    a,b=(checknum(v,name,lo,hi) for v in x)
    if a>=b:raise Incomplete(name+' 必须从小到大。')
    return a,b
def ratio(a,b,l):
    parallel=b if l is None else b*l/(b+l)
    return parallel/(a+parallel)
def envelope(vals,conditions):
    a,b=vals;v,t,r,s,l=conditions
    return [v*(1-t)*ratio(a*(1+r),b*(1-r),l[0]),v*(1+t)*ratio(a*(1-r),b*(1+r),l[1])]
def threshold(top,lower,supply,limit):
    """Resistance where VOUT crosses limit, using stable conductance algebra."""
    if limit>=supply*ratio(top,lower,None):return None
    u=top*limit/(supply-limit)
    return u/(1-u/lower)
def window(vals,c):
    a,b=vals;v,t,r,s,_=c
    lo=threshold(a*(1+r),b*(1-r),v*(1-t),s[0]);hi=threshold(a*(1-r),b*(1+r),v*(1+t),s[1])
    return {'min_ohm':lo,'max_ohm':hi,'no_finite_load_meets_min':lo is None,'the_light_load_endpoint_is_unbounded':hi is None,
            'no_overlap':lo is None or (hi is not None and lo>hi)}

def deck(a,b,v,lo,hi,label):
    """Sweep a voltage representing resistance in ohms; finite passive load only."""
    step=(hi-lo)/80
    return [label,f'Vrail vdd 0 {v:.16g}',f'Rupper vdd out {a:.16g}',f'Rlower out 0 {b:.16g}',
            f'Vscan scan 0 {lo:.16g}','Bload out 0 I={v(out)/v(scan)}','.options reltol=1e-10 abstol=1e-14 vntol=1e-11',
            f'.dc Vscan {lo:.16g} {hi+step*.001:.16g} {step:.16g}', '.end']
def sweep(vals,c,side,label,limits=None):
    a,b=vals;v,t,r,band,L=c
    s=-1 if side=='lower' else 1
    v*=1+s*t;a*=1-s*r;b*=1+s*r
    lo,hi=limits or L
    d=deck(a,b,v,lo,hi,'RC Lab divider load Sweep')
    (x,y),log=spice(d,['v-sweep','v(out)'])
    if abs(x[0]-lo)>1e-6*lo or abs(x[-1]-hi)>1e-6*hi:
        raise RuntimeError('ngspice 未覆盖扫描端点，停止发布结论。')
    errs=[abs(v*ratio(a,b,w)-got) for w,got in zip(x,y)]
    if max(errs)>1e-6*max(v,1.):raise RuntimeError('未通过独立的分压方程复核。')
    return pack(label,{'rail_V':v,'top_corner_ohm':a,'bottom_corner_ohm':b},
                {'first_load_ohm':x[0],'first_V':y[0],'last_load_ohm':x[-1],'last_V':y[-1],'max_vs_formula_error_V':max(errs)},
                [x,y],['load_ohm','output_V'],d,log,'pass' if min(y)>=band[0] and max(y)<=band[1] else 'fail')
def idle(vals,c,cap,label):
    v,t,r,_,_=c;a,b=[x*(1-r) for x in vals];v*=1+t
    d=['RC Lab divider no-load supply sweep',f'Vrail vdd 0 {v:.16g}','Vsense vdd rail 0',f'Rupper rail out {a:.16g}',f'Rlower out 0 {b:.16g}',
       f'.dc Vrail {v*.8:.16g} {v:.16g} {v/100:.16g}', '.end']
    (sv,ov,ia),log=spice(d,['v-sweep','v(out)','vsense#branch'])
    calc=v/(a+b)
    if abs(sv[-1]-v)>1e-7*v or abs(calc-ia[-1])>1e-7*calc:raise RuntimeError('空载电流未通过独立方程复核。')
    return pack(label,{'rail_worst_V':v,'top_corner_ohm':a,'bottom_corner_ohm':b},
                {'worst_idle_mA':ia[-1]*1000,'budget_mA':cap,'worst_idle_mW':v*ia[-1]*1000},
                [sv,ia],['supply_V','idle_current_A'],d,log,'pass' if ia[-1]*1000<=cap else 'fail')

def execute(t,project=None):
    result=dict(analysis='divider_dc',status='invalid',cases=[],scope='Passive two-resistor divider under resistive load, DC only')
    try:
        if project is None:
            files=demo_files();g=graph(files)
        else:g=project.get('graph',project);files=None
        validate_graph(g)
        if g.get('issues'):raise Incomplete('原理图有未确认元件：'+str(g['issues'][0]))
        s,o,z=[select_nets(t,g,k) for k in ('supply_net','output','ground')]
        if len({s,o,z})!=3:raise Incomplete('供电、输出和参考地必须是三个不同网络。')
        a,av=select_part(t,g,'top_ref','R');b,bv=select_part(t,g,'bottom_ref','R')
        if set(a['nets'])!={s,o} or set(b['nets'])!={o,z}:raise Incomplete('不是已指定上臂与下臂组成的纯电阻分压。')
        extra=edges(g,{a['ref'],b['ref']},{s,o,z},set())
        if extra:raise Incomplete('含附加支路，超出模型范围。')
        v=checknum(required(t,'supply_V'),'供电 (V)',.05,100.)
        vt=checknum(required(t,'divider_supply_tol_pct'),'供电容差 (%)',0,40)*.01
        rt=checknum(required(t,'divider_r_tol_pct'),'双电阻独立容差 (%)',0,30)*.01
        l=lim(required(t,'divider_load_range_ohm'),'负载范围 Ω',.1,1e10)
        band=lim(required(t,'divider_output_band_V'),'输出范围 V',.001,100.)
        cap=checknum(required(t,'divider_idle_limit_mA'),'空载电流上限 (mA)',1e-5,10000)
        c=(v,vt,rt,band,l)
        if min(av,bv)<1 or max(av,bv)>1e8:raise Incomplete('电阻值不在本专项允许范围内。')
        orig=(av,bv);nom=bv/(av+bv)
        before=[sweep(orig,c,'lower','改前 · 最低输出角点'),sweep(orig,c,'upper','改前 · 最高输出角点'),idle(orig,c,cap,'改前 · 空载电流角点')]
        boundary=window(orig,c)
        d=dict(kind='divider_load',status='original_passes',
            root={'top_ref':a['ref'],'bottom_ref':b['ref'],'supply':s,'output':o,'ground':z,'original_ohm':list(orig),
                  'thevenin_Rout_nominal_ohm':av*bv/(av+bv)},
            input={'band_V':list(band),'load_range_ohm':list(l),'supply_V':v,'supply_tol_pct':vt*100,'resistor_tol_pct':rt*100,'idle_limit_mA':cap},
            before_V=[before[0]['metrics']['first_V'],before[1]['metrics']['last_V']],
            before_idle_mA=before[2]['metrics']['worst_idle_mA'],before_load_window=boundary,candidate=None,
            limitations=['仅验证两电阻分压、纯电阻负载、理想直流供电及声明的独立容差。',
                         '空载电流约束不是满载耗电约束；不验证元件功率额定、温漂、电源启动或真实板表现。'])
        def edge_proof(values,bounds,label):
            proof=[]
            for field,side,ix in (('min_ohm','lower',0),('max_ohm','upper',1)):
                crossing=bounds[field]
                if crossing is None or not .11<crossing<1e10:continue
                point=sweep(values,c,side,label+' · '+('重载边界' if ix==0 else '轻载边界')+'夹逼',(crossing*.995,crossing*1.005))
                m=point['metrics']
                if not m['first_V']<band[ix]<m['last_V']:
                    raise RuntimeError('未能在 SPICE 中复核'+label+'的负载边界两侧。')
                bounds['verified_min_edge' if ix==0 else 'verified_max_edge']={k:m[k] for k in ('first_load_ohm','first_V','last_load_ohm','last_V')}
                proof.append(point)
            return proof
        proof=edge_proof(orig,boundary,'改前')
        all_cases=before+proof
        if not all(x['verdict']=='pass' for x in before):
            series=sorted({n*10.**i for n in E24 for i in range(-1,6) if 1<=n*10.**i<=1e7})
            pairs=[]
            for x in series:
                for y in series:
                    worst_idle=1000*v*(1+vt)/((x+y)*(1-rt))
                    if worst_idle>cap:continue
                    lower,upper=envelope((x,y),c)
                    if lower<band[0]+1e-5 or upper>band[1]-1e-5:continue
                    pairs.append((abs(y/(x+y)-nom),worst_idle,x,y))
            if not pairs:d['status']='no_e24_candidate'
            else:
                _,_,x,y=min(pairs)
                if files is not None:
                    revised=demo_files((x,y));approved=graph(revised);validate_graph(approved)
                    inv=lambda G:{p['ref']:(p['kind'],p['value'],p['nets']) for p in G['parts']}
                    aa,bb=inv(g),inv(approved)
                    if set(aa)!=set(bb) or any(aa[ref][::2]!=bb[ref][::2] for ref in aa) or any(k not in (a['ref'],b['ref']) and aa[k]!=bb[k] for k in aa):
                        raise Incomplete('改版工程的元件或连接变动超出了分压电阻。')
                    x=magnitude(bb[a['ref']][1],'R');y=magnitude(bb[b['ref']][1],'R')
                    d['revised_project']={'original':files,'revised':revised,'independently_reimported':True,
                        'source_sha256':{k:digest(x.encode('utf8')) for k,x in files.items()},
                        'revised_sha256':{k:digest(x.encode('utf8')) for k,x in revised.items()}}
                chosen=(x,y)
                after=[sweep(chosen,c,'lower','改后 · 最低输出角点'),sweep(chosen,c,'upper','改后 · 最高输出角点'),idle(chosen,c,cap,'改后 · 空载电流角点')]
                if not all(p['verdict']=='pass' for p in after):raise RuntimeError('改版未通过 ngspice 同工况复验。')
                after_bounds=window(chosen,c)
                proof+=edge_proof(chosen,after_bounds,'改后')
                d.update(status='adjusted_and_verified',candidate=dict(ohm=[x,y],series='E24',voltage_range_V=[after[0]['metrics']['first_V'],after[1]['metrics']['last_V']],
                         worst_idle_mA=after[2]['metrics']['worst_idle_mA'],load_window=after_bounds,
                         thevenin_Rout_nominal_ohm=x*y/(x+y),native_project_reimported=files is not None))
                all_cases=before+after+proof
        result.update(status='completed',cases=all_cases,closure=d,notes=d['limitations'])
    except Incomplete as e:result.update(status='needs_input',missing=[str(e)],error=str(e))
    except (ValueError,TypeError,KeyError,ArithmeticError) as e:result.update(status='invalid',error=str(e))
    except (OSError,RuntimeError) as e:result.update(status='solver_failed',error=str(e))
    return result





