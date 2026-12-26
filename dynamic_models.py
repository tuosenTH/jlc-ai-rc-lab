"""Opt-in dynamic parameters shared by the schematic solver and measurement fixtures."""
import math

# (description, unit, lower, upper, default) in device_params format.
FIELDS={
 'D':{'tt':('TT 电荷存储时间项','s',0,1e-4,0),'cjo':('CJO 零偏结电容','F',0,1e-6,0)},
 'Q':{'rb':('RB 基极电阻','Ω',0,1e5,0),'rc':('RC 集电极电阻','Ω',0,1e4,0),
      're':('RE 发射极电阻','Ω',0,1e4,0),'tr':('TR 反向渡越时间','s',0,.001,0),
      'tf':('TF 正向渡越时间','s',0,.001,0),'ikf':('IKF 大电流增益滚降','A',1e-8,1e4,None)},
 'M':{'ciss':('Ciss 输入电容','pF',0,1e6,0),'coss':('Coss 输出电容','pF',0,1e6,0),
      'crss':('Crss 反向传输电容','pF',0,1e6,0)},
 'U':{'sr':('SR 压摆率','V/μs',.001,1000,None)}
}


def enhanced(model, name, params, pins=None):
    """Return a unique model definition and optional pin capacitances. Inputs validated by caller."""
    from solver import TEACHING_DECKS
    from device_params import amend_card
    original,template=TEACHING_DECKS[model]
    lines=[s.replace(original,name) for s in template]
    extra=[]
    if model=='GENERIC-OPAMP-1':
        if 'sr' in params:
            # Cdom * dV/dt = gm * Vdiff, limit both polarities before the dominant pole.
            imax=15.915494e-9*params['sr']*1e6
            index=lines.index('Gdiff vn dom pos neg 0.1')
            lines[index]=f'Bdiff vn dom I={{min(max(0.1*V(pos,neg),-{imax:.14g}),{imax:.14g})}}'
        return lines,extra
    native=params.copy()
    if 'MOS' in model:
        ci,co,cr=(native.pop(k,0) for k in ('ciss','coss','crss'))
        if cr>min(ci,co):
            raise ValueError('Crss 不得超过 Ciss 或 Coss，请在同一偏置条件下填写三项电容')
        d,g,s,_=pins
        for suffix,a,b,c in [('gs',g,s,ci-cr),('gd',g,d,cr),('ds',d,s,co-cr)]:
            if c and a!=b:
                extra.append(f'C{name}{suffix} {a} {b} {c:.14g}p')
    # Only whitelisted teaching-card fields may be added. Existing native fields are replaced.
    new={k:native.pop(k) for k in list(native) if k in FIELDS['D'] or k in FIELDS['Q']}
    lines=amend_card(lines,native)
    if new:
        lines[0]=lines[0].rstrip(')')+' '+' '.join(f'{k.upper()}={v:.14g}' for k,v in new.items())+')'
    return lines,extra


def solve_case(title,deck,names,stop,step,*,initial=False):
    from solver import solve_deck
    if not (math.isfinite(stop) and math.isfinite(step) and 0 < step <= stop and stop/step <= 180000):
        raise ValueError('瞬态步长、时窗或样本预算无效')
    deck=['RC Lab transient fixture','.options reltol=1e-5 method=gear maxord=2',*deck,
          '.save '+ ' '.join(n if '#' in n else 'v('+n+')' for n in names),
          f'.tran {step:.14g} {stop:.14g} 0 {step:.14g}'+(' uic' if initial else ''), '.end']
    keys=['time',*names]
    raw,log=solve_deck(deck,keys)
    if (len({len(raw[k]) for k in keys})!=1 or len(raw['time'])<8
            or not math.isclose(raw['time'][-1].real,stop,rel_tol=1e-7)
            or any('timestep too small' in s.lower() for s in log)):
        raise ValueError('仿真未到达终止时间')
    rows=[[v.real for v in values] for values in zip(*(raw[k] for k in keys))]
    if not all(math.isfinite(x) for r in rows for x in r):
        raise ValueError('仿真产生非有限数值')
    return dict(name=title,netlist='\n'.join(deck)+'\n',log=log,
                waveform=dict(columns=['time_s',*names.values()],rows=rows),metrics={})


def crossing(rows,i,target,after=0,up=True):
    for a,b in zip(rows,rows[1:]):
        if (a[i]<target<=b[i] if up else a[i]>target>=b[i]):
            t=a[0]+(b[0]-a[0])*(target-a[i])/(b[i]-a[i])
            if t>=after:return t
    raise ValueError('在指定时间窗内未检测到阈值交点')


def bench(kind,params,refine=1):
    from device_params import validate_model
    model={'D':'GENERIC-SI-DIODE','M':'GENERIC-NMOS-1','U':'GENERIC-OPAMP-1','Q':'GENERIC-NPN-1'}[kind]
    values=validate_model(dict(kind=kind,value=model),params)
    lines,extra=enhanced(model,'BENCH',values,['out','gate','0','0'])
    title='动态参数' if values else '基础模型'
    if kind=='D':
        case=solve_case(title+' · 反向恢复电流',
          ['Vstep in 0 PWL(0 1.7 100n 1.7 101n -1)','R1 in d 100','Vsense d an 0',
           'D1 an 0 BENCH',*lines],{'vsense#branch':'I_D_A'},350e-9,.15e-9/refine)
        rows=case['waveform']['rows']
        index=min(range(len(rows)),key=lambda j:rows[j][1])
        peak=-rows[index][1]
        if peak<1e-8:
            case['metrics']=dict(peak_reverse_mA=peak*1e3,trr25_ns=None,q25_nC=None)
            return case
        zero=crossing(rows,1,0,99e-9,False)
        end=crossing(rows,1,-peak*.25,rows[index][0])
        # Integrate only the negative lobe up to the selected end threshold.
        samples=[[zero,0]]+[r for r in rows if zero<r[0]<end]+[[end,-peak*.25]]
        charge=sum((b[0]-a[0])*(-b[1]-a[1])/2 for a,b in zip(samples,samples[1:]))
        case['metrics']=dict(peak_reverse_mA=peak*1e3,trr25_ns=(end-zero)*1e9,q25_nC=charge*1e9)
    elif kind=='M':
        case=solve_case(title+' · 漏极电压',
          ['Vdd vdd 0 5','Vg in 0 PWL(0 0 100n 0 101n 5)','Rg in gate 100','Rd vdd out 1k',
           'M1 out gate 0 0 BENCH W=10u L=10u',*extra,*lines],
          {'out':'V_D_V','gate':'V_G_V'},2e-6,.5e-9/refine)
        rows=case['waveform']['rows']
        case['metrics']=dict(gate_rise_ns=(crossing(rows,2,4.5)-crossing(rows,2,.5))*1e9,
              drain_fall_ns=(crossing(rows,1,1,1e-7,False)-crossing(rows,1,4,1e-7,False))*1e9)
    elif kind=='U':
        case=solve_case(title+' · 跟随器输出',
          ['Vdd vdd 0 5','Vin in 0 PWL(0 1 1u 1 1.001u 4)','X1 in out vdd 0 out BENCH',*lines],
          {'out':'V_OUT_V','in':'V_IN_V'},12e-6,5e-9/refine)
        rows=case['waveform']['rows']
        duration=crossing(rows,1,3.7)-crossing(rows,1,1.3)
        case['metrics']=dict(rise_us=duration*1e6,slope_V_per_us=2.4/(duration*1e6))
    else:
        case=solve_case(title+' · 饱和与关断',
          ['Vdd vdd 0 5','Vin in 0 PWL(0 3.3 1u 3.3 1.001u 0)','Rb in b 2.4k','Rc vdd out 470',
           'Q1 out b 0 BENCH',*lines],{'out':'V_CE_V','b':'V_BE_V'},6e-6,1e-9/refine)
        rows=case['waveform']['rows']
        vce,vbe=rows[0][1:]
        if not 0<vce<vbe:raise ValueError('基集结未正偏，不能报告饱和压降')
        ic=(5-vce)/470
        case['metrics']=dict(vce_sat_V=vce,ic_mA=ic*1000,forced_beta=ic*2400/(3.3-vbe),
                turnoff_50_ns=(crossing(rows,1,2.5,1e-6)-1e-6)*1e9)
    return case


CONFIG={
 'D':('二极管反向恢复',dict(tt=12e-9,cjo=3e-12),'trr25_ns','恢复时间','ns',
      '正向驱动 1.7 V 经 100 Ω 在 1 ns 内切到 −1 V。从电流过零计至恢复到反峰值的 25%，积分同一段负电流。TT 是模型参数，不能直接用手册 trr 代替。'),
 'M':('MOS 管开关动态',dict(ciss=450,coss=180,crss=45),'drain_fall_ns','漏极 4 V 到 1 V 下降时间','ns',
      '5 V、1 kΩ 漏极负载、100 Ω 栅极电阻。用同偏置下的固定端间电容近似，未拟合非线性 Qg 曲线。'),
 'U':('运放压摆率',dict(sr=.5),'slope_V_per_us','10% 至 90% 平均斜率','V/μs',
      '5 V 供电跟随器，阶跃 1 到 4 V，主极点充放电限流。未覆盖输出电流极限和过载恢复。'),
 'Q':('三极管饱和与关断',dict(rb=12,rc=2,re=.4,ikf=.05,tr=80e-9,tf=.5e-9),
      'vce_sat_V','饱和压降','V','5 V 电源、470 Ω 集电极负载、2.4 kΩ 基极电阻，输入从 3.3 V 切到 0 V。关断时间量到集电极 2.5 V。')
}


def characterize():
    checks=[]
    for kind,(name,params,key,label,unit,scope) in CONFIG.items():
        a=bench(kind,{})
        b=bench(kind,params)
        fine=bench(kind,params,2)
        delta={k:abs(v-fine['metrics'][k])/max(abs(fine['metrics'][k]),1e-15)
               for k,v in b['metrics'].items()}
        if max(delta.values())>.02:
            raise ValueError(name+' 的步长减半复验偏差超过 2%')
        baseline=a["metrics"][key]
        old='未检出可测反向峰值' if baseline is None else f'{baseline:.5g} {unit}'
        text=f"{label}，基础模型 {old}，加入参数后 {b['metrics'][key]:.5g} {unit}。"
        if kind=='Q':
            text+=f"关断至半电源耗时 {b['metrics']['turnoff_50_ns']:.3g} ns。"
        if kind=='D':
            text+=f"反向峰值 {b['metrics']['peak_reverse_mA']:.3g} mA，区间电荷 {b['metrics']['q25_nC']:.3g} nC。"
        checks.append(dict(kind=kind,title=name,status='measured',changes=[],cases=[a,b],
            diagnosis=text+f' 步长减半后各指标最大变化 {max(delta.values()):.3%}。',
            task=dict(parameters=params,half_step_metrics=fine['metrics'],relative_changes=delta),
            scope=[scope,'教学假设参数，仅验证模型响应和数值稳定性。没有对应实物误差数据。']))
    return checks

def lujing_recovery():
    """Fit a limit-case TT and check the other printed condition without retuning."""
    # Page 1, DO-35 Rev. 1.2 Oct-23. The table provides no switching-edge specification.
    # The first fixture limits reverse drive to 10 mA, then clamps reverse voltage at 6 V.
    n=1.3
    vt=8.617333262e-5*298.15
    saturation=.2/math.expm1(1/(n*vt))
    forward=n*vt*math.log1p(.01/saturation)
    def test(tt,first):
        card=f'.model LJ D (IS={saturation:.15g} N=1.3 TNOM=25 TT={tt:.12g}n CJO=4p)'
        if first:
            # Positive current into the diode, current-limited commutation, 6 V compliance.
            drive=['Vcmd cmd 0 PWL(0 10m 100n 10m 100.2n -10m)',
                   'Bforce 0 x I={max(V(cmd),(-6-V(x))/1)}']
        else:
            drive=[f'Vin in 0 PWL(0 {1+forward:.15g} 100n {1+forward:.15g} 100.2n -6)','RL in x 100']
        case=solve_case('条件一 · 10 mA 换向' if first else '条件二 · 6 V、100 Ω',
                        ['.temp 25',*drive,'Vmeter x d 0','D1 d 0 LJ',card],
                        {'vmeter#branch':'I_D_A','d':'V_D_V'},140e-9,20e-12)
        rows=case['waveform']['rows']
        zero=crossing(rows,1,0,99e-9,False)
        peak=-min(r[1] for r in rows)
        threshold=.001 if first else .1*peak
        end=crossing(rows,1,-threshold,zero)
        case['metrics']=dict(IF_mA=rows[0][1]*1000,IR_mA=peak*1000,
                             threshold_mA=threshold*1000,trr_ns=(end-zero)*1e9,reference_ns=8 if first else 4)
        case['waveform']['rows']=[r for r in rows if r[0]>=98e-9]
        return case
    lo,hi=0,30
    if not test(lo,True)['metrics']['trr_ns']<=8<=test(hi,True)['metrics']['trr_ns']:
        raise ValueError('无法夹逼手册恢复时间')
    for _ in range(12):
        mid=(lo+hi)/2
        if test(mid,True)['metrics']['trr_ns']<=8:lo=mid
        else:hi=mid
    fit=test(lo,True)
    holdout=test(lo,False)
    t1=fit['metrics']['trr_ns']
    t2=holdout['metrics']['trr_ns']
    return dict(kind='D4148',status='attention' if t2>4 else 'measured',title='1N4148 · 手册两工况交叉检查',
        diagnosis=f'条件一按 8 ns 拟合，TT = {lo:.3f} ns，复算 {t1:.3f} ns。沿用该模型，条件二为 {t2:.3f} ns，手册列值 4 ns。'+
                  ('第二工况超出列值，禁止作为已验证模型。' if t2>4 else '第二工况未超过列值，仍需实测。'),
        cases=[fit,holdout],changes=[],
        task=dict(source='鲁晶 1N4148 DO-35 Rev. 1.2 Oct-23 p.1 / C49318123',
                  pdf_sha256='b6751c07a5813309be2b6bf04671a86432938e8c8bbd4b064c895b70a8720d98',
                  temperature_C=25,assumed_n=n,TT_ns=lo,CJO_pF=4,edge_ns=.2),
        scope=['IF=10 mA。条件一以反向 10 mA 换向，恢复至 1 mA。条件二为 VR=6 V、RL=100 Ω，恢复至反峰的 10%。',
               '按 VF=1 V @ 200 mA 和 4 pF 列值构造边界模型，假定 0.2 ns 边沿、条件一反向限压 6 V。波形显示 98 ns 后的换向区间。',
               '手册不同列值未必来自同一颗样品。候选仅供比较，不自动绑定或改写已保存的器件模型。'])
