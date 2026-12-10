"""Closed-loop capacitor selection for a validated unloaded first-order low-pass."""
from __future__ import annotations
import json, math
from contest_circuit import FIX, Incomplete, checknum, cross, digest, pack, required, spice, validate_graph
from contest_i2c_closure import E24
from circuit import magnitude
DB3=-10*math.log10(2)

def project_copy(value_nf,g,targets):
    from import_eprj3 import import_eprj3
    from editor_topology import compile_document
    root=FIX/'rc100'
    before={p.relative_to(root).as_posix():p.read_bytes().decode('utf8') for p in sorted(root.rglob('*')) if p.is_file() and p.suffix in ('.eprj3','.esch2')}
    key='sch/main/p1.esch2'
    after=dict(before)
    lines=after[key].splitlines(keepends=True);hits=0
    for i,line in enumerate(lines):
        parsed=line.rstrip('\r\n');head,sep,body=parsed.partition('||')
        if not sep or not body.endswith('|'):continue
        meta,rec=json.loads(head),json.loads(body[:-1])
        if meta.get('type')=='ATTR' and meta.get('id')=='C1v' and rec=={'parentId':'C1','key':'Value','value':'100nF'}:
            rec['value']=format(value_nf,'.12g')+'nF'
            lines[i]=head+'||'+json.dumps(rec,ensure_ascii=False)+'|'+line[len(parsed):]
            hits+=1
    if hits!=1 or targets.get('capacitor_ref')!='C1' or targets.get('resistor_ref')!='R1':
        raise Incomplete('原生样例版本或指定元件不匹配，拒绝自动交付改版。')
    after[key]=''.join(lines)
    def compile(files):
        graph=compile_document(import_eprj3({k:v.encode('utf8') for k,v in files.items()}))
        validate_graph(graph)
        return graph
    orig,revised=compile(before),compile(after)
    def inventory(graph):return {p['ref']:(p['kind'],p['value'],tuple(p['nets'])) for p in graph['parts']}
    aa,bb=inventory(orig),inventory(revised)
    if aa!=inventory(g) or aa.keys()!=bb.keys() or [k for k in aa if aa[k]!=bb[k]]!=['C1'] or aa['C1'][2]!=bb['C1'][2]:
        raise Incomplete('前后原生工程不是只替换 C1 阻容值的同一拓扑。')
    c=next(p for p in revised['parts'] if p['ref']=='C1')
    if not math.isclose(magnitude(c['value'],'C'),value_nf*1e-9,rel_tol=1e-10):
        raise Incomplete('改版重读后的电容值不匹配。')
    return c,dict(original=before,revised=after,source_sha256={k:digest(v.encode('utf8')) for k,v in before.items()},
                  revised_sha256={k:digest(v.encode('utf8')) for k,v in after.items()},independently_reimported=True)

def close(t,g,base_cases,targets,*,fixture=False):
    if targets['loads']:raise Incomplete('RC 容差与温度闭环目前要求无额外并联负载的一阶低通。普通 RC 对比仍可单独运行。')
    low,high=required(t,'cutoff_band_Hz')
    low=checknum(low,'目标截止频率下限 (Hz)',1,1e8);high=checknum(high,'目标截止频率上限 (Hz)',1,1e8)
    if low>=high:raise Incomplete('截止频率上下限必须升序。')
    lo,hi=required(t,'rc_temp_range_C')
    lo=checknum(lo,'最低温度 (°C)',-100,250);hi=checknum(hi,'最高温度 (°C)',-100,250)
    if lo>=hi:raise Incomplete('温度范围必须为两个升序端点。')
    ref=checknum(required(t,'rc_temp_ref_C'),'标称值参考温度 (°C)',-100,250)
    ar=checknum(required(t,'r_tc_ppm_C'),'电阻温度系数 (ppm/°C)',-10000,10000)*1e-6
    ac=checknum(required(t,'c_tc_ppm_C'),'电容温度系数 (ppm/°C)',-10000,10000)*1e-6
    rp=checknum(required(t,'rc_r_tol_pct'),'电阻初始容差 (%)',0,50)*.01
    cp=checknum(required(t,'rc_c_tol_pct'),'电容初始容差 (%)',0,50)*.01
    r0=base_cases[0]['parameters']['resistance_ohm'];c0=base_cases[0]['parameters']['capacitance_F']
    critical=[lo,hi]
    if ar*ac:
        vertex=ref-(ar+ac)/(2*ar*ac)
        if lo<vertex<hi:critical.append(vertex)
    def factors(T):
        rr,cc=1+ar*(T-ref),1+ac*(T-ref)
        if min(rr,cc)<=0:raise Incomplete('给定线性温度系数在区间内产生了非正阻容值；不能外推。')
        return rr,cc
    # Positive multiplicative linear +/- production tolerances. The absolute
    # extrema of the R*C product occur at both endpoints or the interior vertex.
    minT=min(critical,key=lambda T:math.prod(factors(T)))
    maxT=max(critical,key=lambda T:math.prod(factors(T)))
    rf,cf=factors(minT);tau_min=r0*rf*cf*(1-rp)*(1-cp)
    rf,cf=factors(maxT);tau_max=r0*rf*cf*(1+rp)*(1+cp)
    c_floor=1/(2*math.pi*tau_min*high);c_ceil=1/(2*math.pi*tau_max*low)
    def run(c_nom,which,title):
        is_high=which=='upper';T=minT if is_high else maxT;sign=-1 if is_high else 1
        rr,cc=factors(T);r=r0*rr*(1+sign*rp);c=c_nom*cc*(1+sign*cp)
        expected=1/(2*math.pi*r*c)
        if not math.isfinite(expected) or not 1e-3<expected<1e11:raise Incomplete('角点频率超出验证范围。')
        d=['RC low-pass linear coefficient and tolerance corner',f'.temp {T:.15g}','Vdrive in 0 DC 0 AC 1',
           f'Rseries in out {r:.15g}',f'Cshunt out 0 {c:.15g}',
           f'.ac dec 120 {expected/1e3:.15g} {expected*1e3:.15g}', '.end']
        (f,amp),log=spice(d,['frequency','v(out)'])
        db=[20*math.log10(v) for v in amp];measured=cross(f,db,db[0]+DB3,False,logx=True)
        error=abs(measured/expected-1)*100
        if error>.05:raise RuntimeError('SPICE 截止频率未通过独立的一阶解析核对；未生成修订结论。')
        return pack(title,{'R_nominal_ohm':r0,'C_nominal_nF':c_nom*1e9,'temperature_C':T,'R_effective_ohm':r,'C_effective_nF':c*1e9},
            {'cutoff_Hz':measured,'theory_Hz':expected,'error_pct':error,'target_min_Hz':low,'target_max_Hz':high,
             'temperature_C':T,'target_metric':'relative_to_passband_minus_3dB'},[f,db],['frequency_Hz','gain_dB'],d,log,
            'pass' if low<=measured<=high else 'fail')
    def temperature_windows(cap):
        # Each tolerance envelope is monotone between stationary points.
        # Bracket every threshold crossing on those intervals; never extrapolate
        # outside the explicitly specified model temperature range.
        def f(T,edge):
            rr,cc=factors(T);sgn=-1 if edge=='upper' else 1
            return 1/(2*math.pi*r0*rr*(1+sgn*rp)*cap*cc*(1+sgn*cp))
        ordered=sorted(critical);roots=[]
        for edge,limit in (('lower',low),('upper',high)):
            for l,h in zip(ordered,ordered[1:]):
                u,v=f(l,edge)-limit,f(h,edge)-limit
                if abs(u)<1e-9:roots.append((l,edge,limit))
                if abs(v)<1e-9:roots.append((h,edge,limit))
                if u*v>=0:continue
                for _ in range(48):
                    m=(l+h)/2;mid=f(m,edge)-limit
                    if u*mid>0:l=m;u=mid
                    else:h=m
                roots.append(((l+h)/2,edge,limit))
        roots=sorted(set((round(T,9),edge,limit) for T,edge,limit in roots))
        cuts=sorted({lo,hi,*[T for T,_,_ in roots if lo<T<hi]})
        windows=[]
        for l,h in zip(cuts,cuts[1:]):
            m=(l+h)/2
            if low<=f(m,'lower') and f(m,'upper')<=high:
                if windows and abs(windows[-1][1]-l)<1e-8:windows[-1][1]=h
                else:windows.append([l,h])
        return {'pass_windows_C':windows,'crossings':[dict(temperature_C=T,limit_Hz=limit,tolerance_envelope=edge) for T,edge,limit in roots],
                'source':'monotone-split analytical thresholds within declared range; ngspice verifies worst corners separately'}
    before=[run(c0,'lower','改前 · 最低截止频率'),run(c0,'upper','改前 · 最高截止频率')]
    c={ 'kind':'rc_thermal_cutoff','status':'original_passes',
        'target':{'band_Hz':[low,high],'temperature_C':[lo,hi],'reference_C':ref,'r_tol_pct':rp*100,'c_tol_pct':cp*100,
                  'r_tc_ppm_C':ar*1e6,'c_tc_ppm_C':ac*1e6,'coefficient_source':'declared_linear_temperature_coefficients'},
        'root':{'resistor_ref':targets['resistor_ref'],'capacitor_ref':targets['capacitor_ref'],'output':targets['output'],
                'ground':targets['ground'],'original_nF':c0*1e9},
        'extrema_temperatures_C':{'lowest_Fc':maxT,'highest_Fc':minT},
        'boundary':{'C_nominal_nF':[c_floor*1e9,c_ceil*1e9]},
        'before_Hz':[v['metrics']['cutoff_Hz'] for v in before],'candidate':None,
        'temperature_feasibility':{'before':temperature_windows(c0)},
        'limitations':['范围只适用于无外加并联负载的一阶 RC；输入源为理想零内阻，截止点相对各角点通带测量。',
                       '温度系数和生产容差是明确填入的线性模型，不替代厂商温漂曲线、老化、直流偏压或实测。']}
    if all(x['verdict']=='pass' for x in before):return c,before
    if c_floor>c_ceil:
        c['status']='no_feasible_interval';return c,before
    # Leave room for interpolation, and choose an available nominal closest to
    # unchanged capacitor when possible, not simply the geometric center.
    choices=sorted({n*10.**i for n in E24 for i in range(-22,1) if c_floor*1.001<=n*10.**i<=c_ceil*.999},
                   key=lambda x:(abs(math.log(x/c0)),x))
    if not choices:
        c['status']='no_e24_candidate';return c,before
    if c0<c_floor:
        near=[run(c_floor*.997,'upper','电容量下边界 · 超限侧'),run(c_floor*1.003,'upper','电容量下边界 · 限值内侧')]
        check_axis=[near[0]['metrics']['cutoff_Hz']>high,near[1]['metrics']['cutoff_Hz']<high]
        around=c_floor
    else:
        near=[run(c_ceil*1.003,'lower','电容量上边界 · 超限侧'),run(c_ceil*.997,'lower','电容量上边界 · 限值内侧')]
        check_axis=[near[0]['metrics']['cutoff_Hz']<low,near[1]['metrics']['cutoff_Hz']>low]
        around=c_ceil
    if not all(check_axis):raise RuntimeError('SPICE 复测未夹住解析边界；未发布修改建议。')
    c['boundary'].update(confirmed_edge_nF=around*1e9,spice=[dict(C_nF=x['parameters']['C_nominal_nF'],fc_Hz=x['metrics']['cutoff_Hz']) for x in near])
    ch=choices[0];artifact=None
    if fixture:
        part,artifact=project_copy(ch*1e9,g,targets)
        ch=magnitude(part['value'],'C')
    after=[run(ch,'lower','改后 · 最低截止频率'),run(ch,'upper','改后 · 最高截止频率')]
    if any(a['verdict']!='pass' for a in after):raise RuntimeError('电容改版后未通过同工况复验。')
    c['temperature_feasibility']['after']=temperature_windows(ch)
    c.update(status='adjusted_and_verified',candidate={'new_nF':ch*1e9,'series':'E24','range_Hz':[a['metrics']['cutoff_Hz'] for a in after],
             'native_project_reimported':artifact is not None},revised_project=artifact)
    return c,before+after+near

