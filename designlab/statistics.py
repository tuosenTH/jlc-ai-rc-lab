"""Reproducible component distributions, explicit loss samples and pull-up optimization."""
import math
import random
from chip_models import positive
from .measurements import edges,wave


def wilson(success,total):
    if not total:
        return None
    z=1.959963984540054
    f=success/total
    denom=1+z*z/total
    middle=(f+z*z/(2*total))/denom
    width=z*math.sqrt(f*(1-f)/total+z*z/(4*total*total))/denom
    return [max(0,middle-width),min(1,middle+width)]


def integer(v,low,high):
    if type(v) not in (int,float) or not math.isfinite(v) or int(v)!=v or not low<=v<=high:
        raise ValueError(f'需要 {low} 至 {high} 的整数')
    return int(v)


def draw(seed,index,distribution,rho):
    generator=random.Random(f'rc-v3:{seed}:{index}')
    x=generator.gauss(0,1)
    y=rho*x+math.sqrt(max(0,1-rho**2))*generator.gauss(0,1)
    if distribution=='normal':
        return x/3,y/3
    if distribution=='uniform':
        return math.erf(x/math.sqrt(2)),math.erf(y/math.sqrt(2))
    raise ValueError('需要选择明确分布。未提供分布时只做角点分析。')


def bus_metrics(r,c,v,ron):
    low=v*ron/(ron+r)
    current=v/(ron+r)
    rise=math.log(7/3)*r*c if low<.3*v else None
    return dict(r_ohm=r,c_pF=c*1e12,supply_V=v,rise_s=rise,sink_A=current,low_V=low)


def bus_bench(r,c,v,ron):
    tau=r*c
    start=tau/2
    deck=[f'Vdd vdd 0 {v}',f'Rpull vdd scl {r}',f'Cbus scl 0 {c}',
          f'Vctrl drive 0 PWL(0 1 {start} 1 {start+tau*1e-5} 0 {tau*7} 0)',
          'Sopen scl 0 drive 0 sw','.model sw SW(Ron='+str(ron)+' Roff=1e14 Vt=0.5 Vh=0.01)']
    case=wave(deck,{'scl':'bus_V','drive':'sink_enable','vdd#branch':'source_A'},7*tau,tau/300,name='开漏释放与上拉')
    rows=case['waveform']['rows']
    cross=[edges(rows,1,v*x) for x in (.3,.7)]
    rise=cross[1][0][0]-cross[0][0][0] if all(cross) else None
    case['metrics']=dict(low_V=rows[0][1],sink_A=-rows[0][3],rise_s=rise)
    return case


def analyze(params):
    p=dict(params)
    seed=integer(p.get('seed',20261213),0,2**31-1)
    count=integer(p.get('samples',128),2,2048)
    distribution=p.get('distribution','uniform')
    correlation=positive(p.get('correlation',0),-1,1)
    temp=positive(p.get('temp_C',25),-55,175)
    r0=positive(p.get('r_ohm',3300),10,1e7)
    c0=positive(p.get('c_pF',100),1,1e6)*1e-12
    v=positive(p.get('supply_V',3.3),.5,15)
    ron=positive(p.get('ron_ohm',40),.01,10000)
    rt=positive(p.get('r_pct',5),0,50)/100
    ct=positive(p.get('c_pct',20),0,70)/100
    ra=positive(p.get('r_ppm',100),-5000,5000)*1e-6
    ca=positive(p.get('c_ppm',300),-5000,5000)*1e-6
    limits=dict(rise_s=positive(p.get('rise_ns',300),1,1e6)*1e-9,
                sink_A=positive(p.get('sink_mA',3),.01,1000)*1e-3,low_V=positive(p.get('low_V',.4),0,v))
    def evaluate(r,c,vs):
        if r<=0 or c<=0:
            return dict(status='blocked',reason='抽样超出有效物理范围')
        m=bus_metrics(r,c,vs,ron)
        margins={k:1-m[k]/limit if limit and m[k] is not None else -1 for k,limit in limits.items()}
        missing=[k for k,vv in margins.items() if vv<0]
        return m|dict(status='fail' if missing else 'pass',violations=missing,margin=min(margins.values()))
    def actual(r,x,y,t):
        return r*(1+x*rt)*(1+ra*(t-25)),c0*(1+y*ct)*(1+ca*(t-25))
    samples=[]
    if distribution!='corners':
        for index in range(count):
            x,y=draw(seed,index,distribution,correlation)
            r,c=actual(r0,x,y,temp)
            samples.append(dict(index=index,normalized=[x,y],temp_C=temp,**evaluate(r,c,v)))
    corners=[]
    for x in (-1,0,1):
        for y in (-1,0,1):
            for t in sorted({25,temp}):
                for vs in (v*.95,v,v*1.05):
                    r,c=actual(r0,x,y,t)
                    corners.append(dict(x=x,y=y,temperature=t,vs=vs,**evaluate(r,c,vs)))
    designs=[]
    series=[1,1.1,1.2,1.3,1.5,1.6,1.8,2,2.2,2.4,2.7,3,3.3,3.6,3.9,4.3,4.7,5.1,5.6,6.2,6.8,7.5,8.2,9.1]
    for r in sorted({r0}|{round(q*10**d,5) for q in series for d in range(1,7)}):
        spread=[evaluate(*actual(r,x,y,t),vs) for x in (-1,0,1) for y in (-1,0,1)
                for t in sorted({25,temp}) for vs in (v*.95,v,v*1.05)]
        if any(item['status']!='pass' for item in spread):
            continue
        designs.append(dict(r_ohm=r,worst_rise_ns=1e9*max(q['rise_s'] for q in spread),
                worst_sink_mA=1e3*max(q['sink_A'] for q in spread),worst_low_V=max(q['low_V'] for q in spread),
                worst_margin=min(q['margin'] for q in spread),nominal_low_power_mW=v*v/(r+ron)*1000))
    designs.sort(key=lambda d:-d['worst_margin'])
    counts={s:sum(row['status']==s for row in samples) for s in ('pass','fail','blocked')}
    lo=wilson(counts['pass'],counts['pass']+counts['fail'])
    failed=next((x for x in samples if x['status']=='fail'),None)
    index=p.get('replay_index',-1)
    if index!=-1:
        index=integer(index,0,len(samples)-1)
        failed=samples[index]
    cases=[]
    for label,row in [('标称值',evaluate(*actual(r0,0,0,temp),v)),('选中样本',failed),
                      ('最大最差裕量方案',evaluate(*actual(designs[0]['r_ohm'],0,0,temp),v) if designs else None)]:
        if not row or row.get('status')=='blocked':
            continue
        try:
            case=bus_bench(row['r_ohm'],row['c_pF']*1e-12,v,ron)
            m=case['metrics']
            exact=all(abs(m[key]-row[key])<max(1e-12,abs(row[key])*.003) if row[key] is not None and m[key] is not None
                      else row[key] is m[key] for key in limits)
            case.update(name=label)
            case['metrics'].update(stage=row['status'],agrees=exact,r_ohm=row['r_ohm'],c_pF=row['c_pF'])
            cases.append(case)
        except ValueError as e:
            cases.append(dict(name=label,metrics=dict(stage='blocked',agrees=False),log=[str(e)]))
    consistent=bool(cases) and all(c['metrics']['agrees'] for c in cases)
    status='blocked' if not consistent or counts['blocked'] else 'pass' if all(x['status']=='pass' for x in corners+samples) else 'fail'
    desc=f"保留 {counts['fail']} 个超限样本和 {counts['blocked']} 个无效样本。"
    desc+=f" 最差综合裕量最大的可选阻值为 {designs[0]['r_ohm']:g} Ω。" if designs else ' 约束无交集，优先减少总线电容或复核接口灌电流能力。'
    return dict(title='I²C 上拉 · 容差、温度与多约束选型',status=status,diagnosis=desc,
        task=dict(seed=seed,samples=len(samples),distribution=distribution,correlation=correlation,
            temperature_C=temp,limits=limits,r_ohm=r0,c_pF=c0*1e12,ron_ohm=ron,settings=p),
        counts=counts,confidence_95=lo,samples=samples,corners=corners,selected=failed,alternatives=designs,cases=cases,
        scope=['独立开漏 RC 台架。30% 至 70% 上升时间为 ln(7/3) × R × C。接通电阻按用户假设，未验证协议与 PCB。',
               '正态容差按 ±3σ 输入，均匀分布使用高斯 Copula。相关系数为潜在正态变量的相关系数。角点包含标称点及电源 ±5%。',
               '置信区间为指定抽样模型下的 Wilson 区间，分母只包括有明确判定的样本，不能解释为生产良率。'])
