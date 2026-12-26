"""Original feedback components, selectable equivalent loads and bounded switching tests."""
import math
from circuit import magnitude
from chip_models import LIB,positive,rheostat
from .measurements import wave,stats,sample
from .evidence import numeric
from .statistics import integer

TPS='https://www.ti.com/lit/ds/symlink/tps5450-q1.pdf'
MCP='https://www.microchip.com/en-us/product/MCP4017'
EXLINK='https://github.com/physicsexpert/Exlink_Tool/tree/88a6e710e0d1a12d1f56185e48b6f1435d02341b'
RADIO='https://gitee.com/Lichengjiez/ESP32-Ink-Screen-MP3/tree/78d6fbc052f9bfb00c27741a5748bb8769ab4614'
AMP='https://atta.szlcsc.com/upload/public/pdf/source/20240709/1354AC44A684F9BAD0ED349C852936B6.pdf#page=7'
ES='https://gitee.com/Lichengjiez/ESP32-Ink-Screen-MP3/blob/78d6fbc052f9bfb00c27741a5748bb8769ab4614/参考资料/ES8311.PDF'


def startup_stage(i, src, row, command, demand, enabled):
    """One-way, current-limited series regulator or averaged buck, internal node IDs only."""
    out = f'r{i}'
    drive = f'd{i}'
    sense = f'vsense{i}'
    path = '0' if row['kind']=='buck' else src
    ceiling = f"min(v(cmd{i}),max(0,v({src})-{row['dropout_V']}))"
    control = f"min({row['limit_A']},max(0,({ceiling}-v({out}))/{row['output_ohm']}))"
    lines = [f'Vcmd{i} cmd{i} 0 {command}', f'Vload{i} load{i} 0 {demand}',
             f'Ven{i} en{i} 0 {enabled}', f'Bpass{i} {path} {drive} I={control}',
             f'{sense} {drive} {out} 0',
             f"Biq{i} {src} 0 I=v(en{i})*{row['iq_A']}*min(1,max(0,v({src})/0.01))",
             f"Bload{i} {out} 0 I=v(load{i})*min(1,max(0,v({out})/{row['floor_V']}))"]
    if row['kind']=='buck':
        lines.append(f"Bref{i} {src} 0 I=max(0,v({out}))*i({sense})/({row['efficiency']}*max(0.01,v({src})))")
    cap = f'c{i}'
    mid = f'j{i}' if row['esl_H'] else cap
    lines.append(f"Resr{i} {out} {mid} {row['esr_ohm']}")
    if row['esl_H']:
        lines.append(f"Lesl{i} {mid} {cap} {row['esl_H']} IC=0")
    if row['pin_F']:
        lines.append(f"Cpin{i} {out} 0 {row['pin_F']} IC={row['initial_V']}")
    lines += [f"Cout{i} {cap} 0 {row['cap_F']} IC={row['initial_V']}", f'Rleak{i} {out} 0 1e12']
    return lines


def step_metrics(rows,j,when,steady,/,*,band=.01):
    before=[r[j] for r in rows if .75*when<=r[0]<when]
    post=[r for r in rows if when<=r[0]]
    if len(before)<4 or len(post)<4:
        raise ValueError('没有覆盖负载阶跃前后的有效窗口。')
    minimum=min(post,key=lambda r:r[j])
    tolerance=max(1e-6,abs(steady)*band)
    last=next((i for i in range(len(post)-1,-1,-1) if abs(post[i][j]-steady)>tolerance),-1)
    settle=None if last==len(post)-1 else post[last+1][0]-when
    if settle is not None and post[-1][0]-(when+settle)<.05*(post[-1][0]-when):
        settle=None
    return dict(pre_V=sum(before)/len(before),min_V=minimum[j],time_min_s=minimum[0],last_V=post[-1][j],
                maximum_V=max(r[j] for r in post),recovery_s=settle,band_fraction=band,expected_V=steady)


def radio_power(m,params):
    p=LIB[m['model']]
    voltage=positive(params.get('vin_V',4.2),2,5.5)
    i1=positive(params.get('work_mA',8),.01,50)*.001
    i2=positive(params.get('peak_mA',18),.01,80)*.001
    r=m['resistor']['value']
    c=sum(v['value'] for v in m['caps'])
    if not (1e-4<=r<=10000 and 1e-12<=c<=1):
        raise ValueError('供电滤波网络不在当前验证范围。')
    ro=positive(params.get('output_ohm',.05),.0001,10)
    rail=max(0,min(p['target_V'],voltage-p['drop_V']))
    if rail-max(i1,i2)*(r+ro)<=0:
        raise ValueError('恒流负载会使等效电源跌至零以下，请降低电流或采用有欠压关断的负载。')
    tau=(r+ro)*c
    start=6*tau;end=18*tau
    cases=[]
    for label,a,b in [('空载',0,0),('静态工作负载',i1,i1),('动态负载',i1,i2)]:
        lines=[f'Vin vin 0 {voltage}',f"Breg vset 0 V=max(0,min({p['target_V']},v(vin)-{p['drop_V']}))",
               f'Rout vset out {ro}',f'Rpost out codec {r}',
               f'Iload codec 0 PWL(0 {a} {start} {a} {start+.02*tau} {b} {end} {b})']
        lines.extend(f"C{i} codec 0 {cap['value']}" for i,cap in enumerate(m['caps']))
        case=wave(lines,{'out':'LDO_V','codec':'load_V'},end,tau/120,name=label)
        rows=case['waveform']['rows']
        for row in rows:
            i=(row[1]-row[2])/r
            row.extend([i,i*i*r])
        case['waveform']['columns']+=['series_A','R_power_W']
        case['metrics'].update(step_metrics(rows,2,start,rail-(r+ro)*b,band=.001),r_ohm=r,c_F=c,
                             initial_mA=a*1000,final_mA=b*1000,tau_s=tau,post_power_W=r*b*b)
        cases.append(case)
    dynamic=cases[-1]['metrics']
    good=all(abs(a['metrics']['last_V']-a['metrics']['expected_V'])<.001 for a in cases)
    return dict(title='稳压后支路 · 空载、工作与负载阶跃',status='measured' if good else 'blocked',
                task=m,conditions=params,cases=cases,reference=[p['source'],ES,RADIO],diagnosis=(
                   f"{m['resistor']['ref']} 为 {r:g} Ω，滤波电容合计 {c*1e6:g} μF。{i1*1000:g} → {i2*1000:g} mA 时最低 {dynamic['min_V']:.5g} V。"),
                checks=[dict(id='R01',name='支路稳态与一阶公式',status='pass' if good else 'blocked',
                     detail='比较每个负载的末值与 Vset − I × (R串 + Rout)，允许偏差 1 mV。',cases=[0,1,2]),
                     dict(id='R01-device',name='实际供电与音频功能',status='insufficient',
                     detail='ES8311 手册第 9 页的 8 mA 测试采用 1.8 V 数字电源和 3.3 V 模拟电源，不能代表图中三路同压工作点。',cases=[2])],
                scope=['使能有效，LDO 按固定压差与输出电阻近似。负载电流为显式假设。没有用整机电流代替编解码器支路。',
                    '按负载最终值的 ±0.1% 定义恢复时间。未验证电池切换、LDO 控制环、软启动、反灌或热保护。'])


def audio_paths(g):
    def parts(net,kind):
        return [p for p in g['parts'] if p['kind']==kind and len(set(p['nets']))==2 and net in p['nets'] and not p.get('unresolved')]
    def other(p,net):
        return next(n for n in p['nets'] if n!=net)
    found=[]
    for p in g['parts']:
        mpn=(p.get('sourceMetadata') or {}).get('mpn') or p.get('value')
        if str(mpn).upper()!='NS4150C':
            continue
        ports=dict(zip(p['pin_roles'],p['nets']))
        wanted={'INP','INN','GND','VP','VOP','VON','CTRL'}
        if not wanted<=ports.keys() or len(set(ports[k] for k in wanted))!=len(wanted):
            continue
        legs=[]
        for label in ('INP','INN'):
            resistors=parts(ports[label],'R')
            if len(resistors)!=1:
                break
            res=resistors[0]
            mid=other(res,ports[label])
            caps=parts(mid,'C')
            if len(caps)!=1:
                break
            cap=caps[0]
            origin=other(cap,mid)
            pins=[(item['ref'],role) for item in g['parts'] for role,net in zip(item.get('pin_roles',[]),item['nets'])
                  if net==origin and role in ('OUTP','OUTN','DACOUTP','DACOUTN')]
            if len(pins)!=1:
                break
            legs.append(dict(port=label,from_ref=pins[0][0],from_role=pins[0][1],input=origin,
                             cap=cap['ref'],c_F=magnitude(cap['value'],'C'),res=res['ref'],r_ohm=magnitude(res['value'],'R')))
        speaker=[q for q in g['parts'] if len(q['nets'])==2 and set(q['nets'])=={ports['VOP'],ports['VON']}]
        if len(legs)!=2 or len(speaker)!=1 or legs[0]['from_ref']!=legs[1]['from_ref'] or legs[0]['from_role']==legs[1]['from_role']:
            continue
        if set(ports.values())&set(g.get('quarantine',{}).get('nets',[])):
            continue
        found.append(dict(id='AUDIO'+str(len(found)+1),ref=p['ref'],model=mpn,legs=legs,ports=ports,
                     speaker=speaker[0]['ref'],codec=legs[0]['from_ref'],refs=[p['ref'],speaker[0]['ref'],legs[0]['from_ref']]+
                          [q[k] for k in ('res','cap') for q in legs]))
    return found


def audio(module,params):
    hz=positive(params.get('hz',1000),20,20000)
    amp=positive(params.get('amplitude_V',.1),.001,2)
    supply=positive(params.get('supply_V',3.3),2.5,5.5)
    load=positive(params.get('load_ohm',8),4,32)
    headroom=positive(params.get('headroom_V',.2),0,.9)
    source=positive(params.get('source_ohm',10),0,10000)
    legs=module['legs']
    feedback=240000
    span=supply-headroom
    settle=max(leg['c_F']*(leg['r_ohm']+source) for leg in legs)*7
    cycles=max(8,math.ceil(settle*hz)+3)
    if cycles>800:
        raise ValueError('当前频率对应的稳定窗过长，请缩小频率范围。')
    cases=[]
    for enabled in [1,0]:
        deck=[]
        for i,leg in enumerate(legs):
            polarity=1 if leg['from_role'].endswith('P') else -1
            deck.extend([f'Vsig{i} src{i} 0 SIN(0 {amp*.5*polarity} {hz})',
                     f"Rsrc{i} src{i} s{i} {max(source,1e-6)}",f"C{i} s{i} ac{i} {leg['c_F']}",
                     f"Rin{i} ac{i} 0 {leg['r_ohm']}"])
        deck.extend([f"Bdiff in 0 V=v(src0,src1)",
                     f"Bamp ideal 0 V={enabled}*{feedback}*(v(ac0)/{legs[0]['r_ohm']}-v(ac1)/{legs[1]['r_ohm']})",
                     f'Bclip out 0 V=min({span},max(-{span},v(ideal)))',f'Rload out 0 {load}'])
        case=wave(deck,{'in':'diff_in_V','out':'speaker_V','ideal':'linear_V'},cycles/hz,1/(hz*175),
                  name=f'使能 · {load:g} Ω 等效音频' if enabled else '静音 · 同一负载')
        target=[r for r in case['waveform']['rows'] if r[0]>=(cycles-3)/hz]
        m=stats(target,2)
        case['metrics'].update(peak_V=max(abs(m['min']),abs(m['max'])),rms_V=m['rms'],power_W=m['rms']**2/load,
            gain_pp=(m['max']-m['min'])/(2*amp),clip=any(abs(r[3])>=span for r in target),enabled=bool(enabled))
        cases.append(case)
    m=cases[0]['metrics']
    cutoffs=[1/(2*math.pi*(leg['r_ohm']+source)*leg['c_F']) for leg in legs]
    return dict(title='差分音频、静音与扬声器负载',status='review' if m['clip'] else 'measured',
            reference=[AMP,ES,RADIO],task=module,conditions=params,cases=cases,cutoffs_Hz=cutoffs,
            diagnosis=f"{hz:g} Hz 差分输入 {amp:g} V 峰值，输出 {m['rms_V']:.5g} V RMS，{load:g} Ω 上约 {1000*m['power_W']:.4g} mW。"+
                     ('理想输出超过所设摆幅，已出现削顶。' if m['clip'] else '未触及假设摆幅。'),
            checks=[dict(id='R02',name='开关静音与负载',status='pass' if not m['clip'] and cases[1]['metrics']['power_W']<1e-10 else 'fail',
                    detail='用受控差分源代替编解码器，通过原图隔直电容与输入电阻，按负载电压计算有功功率。',cases=[0,1]),
                    dict(id='R03',name='完整播放、收音、显示及休眠',status='insufficient',
                    detail='需确认固件和屏幕版本、I²S 数据、音量、FM 模块与天线。项目资料中的 13 μA 和 15 μA 休眠值保留为不同记录。',cases=[])],
            scope=['NS4150C 以 240 kΩ 内部反馈和外部输入电阻建立差分平均增益，按设定供电与余量限幅。使能为指定状态。',
                   '未模拟 D 类开关、音质、声压、供电回注、射频或原始 ESP32 程序。电阻负载的功率只代表电气端。'])


def buck_components(g,m):
    anchors=[p for p in g['parts'] if p['ref']==m['inductor'] and m['output'] in p['nets']]
    if len(anchors)!=1:
        raise ValueError('缺少唯一输出电感')
    coil=anchors[0]
    inductance=numeric(coil['value'],'H')
    caps=[x for x in g['parts'] if x['kind']=='C' and set(x['nets'])=={m['output'],m['pins']['6'][1]} and not x.get('unresolved')]
    if not caps or not .1e-6<=inductance<=1e-3:
        raise ValueError('没有可确认的并联电容或电感值超出范围')
    nodes=set(coil['nets'])
    if nodes&set(g.get('quarantine',{}).get('nets',[])):
        raise ValueError('开关节点或输出有未确认的导线。')
    cap=sum(magnitude(p['value'],'C') for p in caps)
    return dict(capacitance_F=cap,inductance_H=inductance,capacitors=[x['ref'] for x in caps],
                inductor=coil['ref'],switch_node=next(x for x in nodes if x!=m['output']))


def buck_scan(m,settings):
    vin=positive(settings.get('vin_V',12),5.5,36)
    load=positive(settings.get('load_ohm',100),2,10000)
    vref=LIB[m['model']]['reference_V']
    top=m['upper']['value']
    table=[]
    for code in range(128):
        lower=rheostat(code)
        target=vref*(1+top/lower)
        total=1/(1/load+1/(top+lower))
        output=target*total/(total+.05)
        reason=[]
        if target>vin-.5:
            reason.append('输入裕量不足')
        if output/load>5:
            reason.append('超过本台架 5 A 电流范围')
        table.append(dict(code=code,lower_ohm=lower,requested_V=target,
            output_V=None if reason else output,feedback_V=None if reason else output*lower/(lower+top),
            status='blocked' if reason else 'measured',reason=reason))
    valid=[v for v in table if v['status']=='measured']
    if not valid:
        raise ValueError('该输入和负载没有可比较的有效码值。')
    monotone=all(a['output_V']>b['output_V'] for a,b in zip(valid,valid[1:]))
    case=dict(name='码值到设定电压',metrics=dict(valid_codes=len(valid),blocked_codes=len(table)-len(valid),
              min_V=valid[-1]['output_V'],max_V=valid[0]['output_V'],monotone=monotone),
              waveform=dict(columns=['wiper_code','target_V','output_V','feedback_V'],
                  rows=[[d['code'],d['requested_V'],d['output_V'],d['feedback_V']] for d in valid]),
              netlist='Vset=Vref*(1+Rtop/Rwiper) ; Vout=Vset*(Rload || (Rtop+Rwiper))/(0.05+Rload || (Rtop+Rwiper))',
              log=['解析稳态扫描，越界点记录在完整报告的 codes 字段。'])
    return dict(title='数控电源 · 反馈码值与负载',task=m,conditions=settings,codes=table,cases=[case],
                status='measured' if monotone else 'fail',reference=[TPS,MCP,EXLINK],
                diagnosis=f"按 {vin:g} V 输入，{load:g} Ω 负载。{len(valid)} 个设定点可试算，"
                  f"{128-len(valid)} 个设定点触及输入或电流边界。有效码值 {valid[0]['code']}–{valid[-1]['code']}。",
                checks=[dict(id='E03',name='电位器与稳态设定',status='pass' if monotone else 'fail',
                             detail='全部有效码值按输出电压单调下降核对，另列越界点。',cases=[0]),
                        dict(id='E03-fw',name='原控制程序与读回',status='insufficient',
                             detail='未取得 ESP32S3 主控实际码值表和背靠背开关控制序列，无法认证用户界面读数。',cases=[])],
                scope=['扫描 MCP4017 全部 7 位码值，仅用于边界试算。上臂取图纸，假定 0 Ω 跳线已装，滑臂电阻 100 Ω。',
                       '降压器预留 0.5 V 输入裕量并假设 50 mΩ 输出内阻。该近似不能预测效率、纹波和环路。'])


def periodic(rows,t0,period,cycles=5):
    # Compare full-cycle means, capacitor voltage and inductor current at repeatable phases.
    stats_by_cycle=[]
    for i in range(cycles):
        start=t0-(cycles-i)*period
        points=[[sample(rows,start+period*j/64,k) for k in (1,2,3)] for j in range(64)]
        voltages=[x[0] for x in points];currents=[x[1] for x in points]
        stats_by_cycle.append(dict(start_s=start,mean_V=sum(voltages)/64,ripple_V=max(voltages)-min(voltages),
                                start_V=points[0][2],start_A=currents[0],minimum_A=min(currents),peak_A=max(currents)))
    variation={k:max(row[k] for row in stats_by_cycle)-min(row[k] for row in stats_by_cycle)
               for k in ('mean_V','start_V','start_A')}
    stable=variation['mean_V']<.002 and variation['start_V']<.002 and variation['start_A']<.003
    return dict(stable=stable,cycles=stats_by_cycle,variation=variation)


def buck_transient(g,m,params):
    parts=buck_components(g,m)
    cap=parts['capacitance_F'];ind=parts['inductance_H']
    code=integer(params.get('code',64),0,127)
    v=positive(params.get('vin_V',12),5.5,36)
    p=LIB[m['model']]
    f=p['frequency_kHz']*1000;period=1/f
    target=p['reference_V']*(1+m['upper']['value']/rheostat(code))
    if target>v-.5 or target<.5:
        raise ValueError('该码值超出输入裕量，不能按稳压状态计算。')
    before=positive(params.get('load_A',.5),.05,4.5)
    after=positive(params.get('after_A',.8),.05,4.5)
    esr=positive(params.get('esr_ohm',.05),.0001,1)
    dcr=positive(params.get('dcr_ohm',.12),.001,1)
    ron=.08
    vf=.4
    duty=(target+vf+before*dcr)/(v+vf-before*ron)
    if not .03<=duty<.94:
        raise ValueError('占空比超出了当前开关试验的范围。')
    # Shared starting conditions and load. The buck uses explicit PWM and a freewheel diode.
    change=400*period;end=1100*period
    if change<3*math.sqrt(ind*cap):
        raise ValueError('输出滤波时间常数过长，当前周期窗口不足。')
    cases=[]
    for mode,factor in [('regulated',1),('averaged',1),('switch',1),('switch',2)]:
        common=[f'Iload out 0 PWL(0 {before} {change} {before} {change+.2*period} {after} {end} {after})',
                f'Resr out cap {esr}',f'Cout cap 0 {cap} IC={target}',f'.ic v(cap)={target}',
                'Rbleed out 0 10meg']
        if mode=='regulated':
            deck=[f'Vset set 0 {target}','Rset set x .05','Vsense x out 0']
            signals={'out':'output_V','vsense#branch':'output_A','cap':'capacitor_V'}
        else:
            signals={'out':'output_V','l1#branch':'inductor_A','cap':'capacitor_V','sw':'phase_V'}
            deck=[f'L1 sw xl {ind} IC={before}',f'Rdcr xl out {dcr}']
            if mode=='averaged':
                deck.extend([f'Vavg avg 0 {duty*v-(1-duty)*vf}',f'Ravg avg sw {ron*duty}'])
            else:
                tr=period*.003
                deck.extend([f'Vin input 0 {v}',f'Vctrl ctrl 0 PULSE(0 5 0 {tr} {tr} {duty*period-tr} {period})',
                    'S1 input sw ctrl 0 gate',f'.model gate SW(Ron={ron} Roff=1e8 Vt=2.5 Vh=.01)',
                    'Dfree 0 sw free','.model free D(IS=1e-6 N=1.1 RS=.025)', 'Csnub sw 0 100p'])
        title={'regulated':'稳压行为源','averaged':'固定占空比平均模型','switch':'PWM 与续流二极管'}[mode]
        c=wave([*deck,*common],signals,end,period/(35*factor) if mode=='switch' else period/3,
               initial=True,name=title+(' · 半步长' if factor==2 else ''),extra=['.options method=gear reltol=0.0003'])
        rows=c['waveform']['rows']
        tail=periodic(rows,end-period*.05,period)
        before_cycle=periodic(rows,change-period*.05,period)
        last=tail['cycles'][-1]
        c['metrics'].update(step_metrics(rows,1,change,target,band=.02),periodic=tail,baseline=before_cycle,
                             mean_V=last['mean_V'],steady=tail['stable'] and before_cycle['stable'])
        if mode=='switch':
            c['metrics']['ripple_V']=last['ripple_V'] if tail['stable'] else None
            c['metrics']['peak_current_A']=last['peak_A']
            c['metrics']['inductor_DCR_W']=stats([s for s in rows if s[0]>end-5*period],2)['rms']**2*dcr
        cases.append(c)
    a,b=[c['metrics'] for c in cases[-2:]]
    stable=a['steady'] and b['steady'] and abs(a['mean_V']-b['mean_V'])<.01
    diff=abs(a['ripple_V']-b['ripple_V']) if a.get('ripple_V') is not None and b.get('ripple_V') is not None else None
    stable=stable and diff is not None and diff<.002
    return dict(title='降压器三种模型 · 负载跃变',task=m,components=parts,conditions=params,duty=duty,reference=[TPS,MCP],
        status='measured' if stable else 'blocked',cases=cases,
        checks=[dict(id='T08',name='相邻周期和半步长',status='pass' if stable else 'blocked',
            detail='比较五周期平均输出、相同相位的电容电压和电感电流。纹波只在开关模型进入周期稳态后报告。',cases=[2,3])],
        diagnosis=f"原图 {ind*1e6:g} μH、{cap*1e6:g} μF。{before:g} → {after:g} A。"+
            (f"开关等效在指定占空比下末周期平均 {b['mean_V']:.5g} V，纹波 {b['ripple_V']*1000:.5g} mV。" if stable else '未通过周期或数值复核，暂停纹波判定。'),
        scope=['固定占空比开环 PWM 模型，保留原输出电感和电容合计值。开关导通电阻、二极管、电容 ESR、电感 DCR 与缓冲电容均为假设。',
               '平均模型与开关模型按同一计算占空比驱动。稳压行为源仅作目标对照。未模拟 TPS5450 专有控制器、限流、补偿或热保护。'])
