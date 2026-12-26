"""Reusable waveform, timebase, probe loading, convergence and fault checks."""
from bisect import bisect_left
import math

from chip_models import positive
from .templates import measure
from .inventory import digest


def wave(deck,channels,end,step,*,initial=False,axis='time',name='',extra=()):
    if end<=0 or step<=0 or end/step>180000:
        raise ValueError('时间窗或采样数量超出当前台架范围')
    args=f'.tran {step:.15g} {end:.15g} 0 {step:.15g}'+(' uic' if initial else '')
    lines=['RC Lab measurement',*deck,*extra,args,'.end']
    raw=measure(lines,list(channels),end=end,axis=axis)
    rows=raw.pop('rows')
    if len(rows)<3 or rows[-1][0]-rows[0][0]<.98*end:
        raise ValueError('有效时窗太短，无法形成判据。')
    return dict(name=name,**raw,waveform=dict(columns=['time_s',*channels.values()],rows=rows),
                settings=dict(end_s=end,max_step_s=step,initial='指定初值 / UIC' if initial else '直流工作点'),
                metrics={},fingerprint=digest(lines))


def sample(rows,t,j=1):
    if not rows or t<rows[0][0]-1e-15 or t>rows[-1][0]+1e-15:
        raise ValueError('测量点落在有效数据区间外')
    k=bisect_left(rows,t,key=lambda r:r[0])
    if not k:
        return rows[0][j]
    if k>=len(rows):
        return rows[-1][j]
    a,b=rows[k-1],rows[k]
    if b[0]==a[0]:
        return b[j]
    return a[j]+(t-a[0])/(b[0]-a[0])*(b[j]-a[j])


def resample_current(trace, times, *, bandwidth_Hz=None, interpolation='linear'):
    """Resample a prediction onto observations. Optional causal single-pole probe."""
    from .scenario_timeline import number
    from .transient import check_rows
    rows = [[number(x.get('time_s'),'time_s'), number(x.get('current_A'),'current_A')] for x in trace]
    check_rows(rows)
    if interpolation not in ('linear', 'hold'):
        raise ValueError('未声明的采样插值方式')
    rate = 2*math.pi*number(bandwidth_Hz, 'bandwidth_Hz', positive=True) if bandwidth_Hz is not None else None
    out = []
    index, last, filtered = 0, rows[0][0], rows[0][1]

    def step(t, y, t0, k):
        a, b = rows[k:k+2]
        slope = (b[1]-a[1])/(b[0]-a[0]) if interpolation=='linear' else 0.
        x = a[1]+slope*(t0-a[0])
        dt = t-t0
        if rate is None:
            return x+slope*dt
        return y+slope*dt+(x-y-slope/rate)*(-math.expm1(-rate*dt))

    for t in times:
        number(t,'time_s')
        if t < last-1e-14 or t > rows[-1][0]+1e-14:
            raise ValueError('采样时刻逆序或超出仿真时间范围')
        t = max(last, min(t, rows[-1][0]))
        while index+1 < len(rows) and rows[index+1][0] <= t:
            end = rows[index+1][0]
            filtered = step(end, filtered, last, index)
            index += 1
            last = end
            if rate is None:
                filtered = rows[index][1]
        if t > last:
            filtered = step(t, filtered, last, index)
            last = t
        out.append(filtered)
    return out


def edges(rows,j,level,*,after=0,before=math.inf):
    out=[]
    for a,b in zip(rows,rows[1:]):
        if (a[j]<level<=b[j]) or (a[j]>=level>b[j]):
            t=a[0]+(b[0]-a[0])*(level-a[j])/(b[j]-a[j])
            if after<=t<before:
                out.append((t,1 if b[j]>a[j] else -1))
    return out


def cycles(rows,j,level,frequency,*,skip=2,count=20,offset=0):
    start=(skip+offset)/frequency
    stop=(skip+count+offset)/frequency
    if rows[-1][0]<stop-1e-13:
        raise ValueError('运行未覆盖全部完整周期，请延长采样窗口')
    found=edges(rows,j,level,after=start,before=stop)
    bins=[[0,0] for _ in range(count)]
    for t,d in found:
        index=min(count-1,max(0,int((t-start)*frequency)))
        bins[index][0 if d>0 else 1]+=1
    rises=[t for t,d in found if d==1]
    falls=[t for t,d in found if d==-1]
    hz=(len(rises)-1)/(rises[-1]-rises[0]) if len(rises)>=2 else None
    error=abs(hz/frequency-1) if hz is not None else None
    return dict(window_s=[start,stop],rising=len(rises),falling=len(falls),count=count,
                frequency_Hz=hz,relative_error=error,per_cycle=bins,edges=found,
                continuous=all(x==[1,1] for x in bins) and error is not None and error<=.01)


def integral(rows,j=1):
    return sum((b[0]-a[0])*(a[j]+b[j])/2 for a,b in zip(rows,rows[1:]))


def stats(rows,j):
    duration=rows[-1][0]-rows[0][0]
    if duration<=0:
        raise ValueError('测量窗口为空')
    values=[r[j] for r in rows]
    return dict(min=min(values),max=max(values),mean=integral(rows,j)/duration,
                rms=math.sqrt(integral([[r[0],r[j]**2] for r in rows])/duration))


def probe_bench(module,settings):
    """RC or resistive divider. One ramp drives original R and all original grounded legs."""
    r=module['feed'][2]
    if not (r>0 and module['ground'] and len({module['input'],module['output'],module['ground']})==3):
        raise ValueError('驱动、输出和参考端必须明确且互相独立。')
    vin=positive(settings.get('input_V',1),.001,100)
    probe=positive(settings.get('probe_ohm',1e6),.1,1e15)
    pf=positive(settings.get('probe_pF',15),0,1e6)
    initial=positive(settings.get('initial_V',.25),-100,100)
    caps=sum(v for _,k,v,_ in module['legs'] if k=='C')
    conductance=sum(1/v for _,k,v,_ in module['legs'] if k=='R')
    if any(n!=module['ground'] for _,_,_,n in module['legs']):
        raise ValueError('检测到多个参考端，请逐一确认回流。')
    load=settings.get('load_ohm')
    if load is not None:
        conductance+=1/positive(load,.01,1e13)
    tau=r*(caps+pf*1e-12)/(1+r*conductance)
    end=max(12*tau,1e-9)
    if not 1e-10<=end<1e4:
        raise ValueError('支路时间常数超出台架范围')
    base=['Vdrive src 0 '+str(vin),'Rfeed src out '+str(r)]
    base.extend(f'{k}leg{i} out 0 {v:.14g}' for i,(_,k,v,_) in enumerate(module['legs']))
    if load is not None:
        base.append(f'Ruser out 0 {load}')
    cases=[]
    for label,connected,ic in [('理想探头',False,0),('带负载探头',True,0),('指定初值',True,initial)]:
        if not caps and ic:
            if not pf:
                continue
        c=caps+(pf*1e-12 if connected else 0)
        g=conductance+(1/probe if connected else 0)
        target=vin/(1+r*g)
        theory_tau=r*c/(1+r*g)
        deck=list(base)
        if connected:
            deck.append(f'Rprobe out 0 {probe}')
            if pf:
                deck.append(f'Cprobe out 0 {pf:.15g}p')
        if c:
            deck.append(f'.ic v(out)={ic}')
        for scale in (1,2):
            current=wave(deck,{'src':'input_V','out':'output_V','vdrive#branch':'source_A'},end,end/(1200*scale),
                         initial=bool(c),name=label+(' · 半步长' if scale==2 else ''))
            data=current['waveform']
            data['columns']+=['feed_drop_V','feed_power_W']
            for row in data['rows']:
                drop=row[1]-row[2]
                row.extend([drop,drop*drop/r])
            rows=data['rows']
            error=max(abs(v[2]-(target+(ic-target)*math.exp(-v[0]/theory_tau) if c else target)) for v in rows)
            last=rows[-1][2]
            current['metrics']=dict(start_V=rows[0][2],last_V=last,expected_V=target,initial_V=ic,
                tau_s=theory_tau,absolute_error_V=error,energy_J=integral(rows,5),samples=len(rows),
                steady=abs(last-target)<=max(1e-7,abs(vin-ic)*.0003,abs(target)*.0003))
            current['settings'].update(probe_ohm=probe if connected else None,probe_pF=pf if connected else 0)
            cases.append(current)
    checks=[]
    for a,b in zip(cases[::2],cases[1::2]):
        r1,r2=a['waveform']['rows'],b['waveform']['rows']
        residual=max(abs(p[2]-sample(r2,p[0],2)) for p in r1 if r2[0][0]<=p[0]<=r2[-1][0])
        limit=max(abs(vin),abs(initial),1)*.001
        checks.append(dict(name=a['name'],max_difference_V=residual,allowed_V=limit,
            stable=residual<limit and all(c['metrics']['absolute_error_V']<limit and c['metrics']['steady'] for c in (a,b))))
    stable=all(c['stable'] for c in checks)
    delta=cases[3]['metrics']['last_V']-cases[1]['metrics']['last_V']
    return dict(title='探头负载与初值复核',status='pass' if stable else 'blocked',cases=cases,
                diagnosis=f'探头接入后稳态变化 {delta:.6g} V。'+('两组步长与解析公式一致。' if stable else '步长或稳态复核未通过。'),
                task=module,checks=checks,scope=['仅验证选中支路和列出的边界，其他负载均断开。电流正方向为流入驱动源正端。',
                    'V∞ = Vin / (1 + R × G)，τ = R × C / (1 + R × G)。G 包含原负载及探头电导。'],
                probe_delta_V=delta)


def fault_bench(settings):
    supply=positive(settings.get('input_V',3.3),2,12)
    load=positive(settings.get('load_ohm',1000),300,1e6)
    cases=[];events=[]
    for fault,label in [('baseline','原连接'),('reverse','二极管反接'),('absent','漏装串阻'),('overload','负载过重')]:
        deck=[f'Vdrive src 0 PWL(0 0 1u 0 11u {supply} 100u {supply})',
              'D1 '+('mid src' if fault=='reverse' else 'src mid')+' md','.model md D(IS=1e-12 N=1.4 RS=.1)',
              'Rbias mid 0 1meg',f"Rload out 0 {10 if fault=='overload' else load}",'Cload out 0 10n']
        if fault!='absent':
            deck.append('Rfeed mid out 100')
        case=wave(deck,{'src':'input_V','mid':'after_diode_V','out':'load_V','vdrive#branch':'source_A'},100e-6,5e-8,name=label)
        rows=case['waveform']['rows']
        case['metrics'].update(output_V=rows[-1][3],current_A=-rows[-1][4])
        if not cases:
            reference=rows
        else:
            detected=None
            for t,src,mid,out,current in rows:
                if t<reference[0][0] or t>reference[-1][0]:
                    continue
                for j,value,net in ((2,mid,'mid'),(3,out,'out')):
                    diff=value-sample(reference,t,j)
                    if abs(diff)>.05:
                        detected=dict(fault=fault,name=label,net=net,time_s=t,delta_V=diff,limit_V=.05)
                        break
                if detected:
                    break
            if not detected:
                raise ValueError(label+' 未产生可辨识的差异，当前测量不足以定位。')
            detected['followup']=dict(reverse='移除负载后检查二极管两端方向和导通电流。',absent='对比串阻前后电压与支路电流，核查装配选项。',
                                      overload='提高负载阻值，检查电压能否恢复并记录源电流。')[fault]
            events.append(detected)
        cases.append(case)
    return dict(title='反接、漏装与过载',status='pass',cases=cases,events=events,
                diagnosis='三个故障均出现超出 50 mV 的差异。首个异常测点仅定位现象，仍需区分根因。',
                scope=['独立的二极管和 RC 故障台架，不代表原工程存在相同故障。'])
