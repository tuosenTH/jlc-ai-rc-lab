"""Switchable attenuator -> buffer -> inverting level shifter -> hysteretic comparator."""
import math
from copy import deepcopy
import re

from chip_sections import inspect,divider_bias,rail
from chip_models import positive
from circuit import magnitude
from .measurements import wave,cycles,edges,sample
from .inventory import digest
from .templates import measure

HGSEMI='https://www.hgsemi.com.cn/upload/pdf/LM393_LM293%28%E4%B8%AD%E6%96%87%29%20202309.pdf#page=4'
SOURCE='https://wiki.lceda.cn/zh-hans/course-projects/microcontroller/32-simple-oscilloscope/'
REFERENCE=dict(source=SOURCE+'circuit-principle-analysis.html',section='输入信号衰减电路、信号调理、滞回比较器',
               upper_V=2.214,lower_V=2.172,divider=1/50,offset_V=2.5,slope=-.5)
GOAL=SOURCE+'synthesis-project.html'


def switch_ports(p):
    pins=dict(zip(p.get('pin_numbers',[]),p['nets']))
    if not {'1','2','3'}<=pins.keys() or len({pins[k] for k in ('1','2','3')})<3:
        return None
    if not (re.search('SW|SPDT|SK-12|单刀双掷|拨动开关',str(p.get('value',''))+' '+str(
            (p.get('sourceMetadata') or {}).get('description','')),re.I) or
            set(p.get('pin_roles',[]))>={'COM','NO','NC'}):
        return None
    return pins


def find_front(g,in_net,ground):
    switches=[(p,switch_ports(p)) for p in g['parts'] if switch_ports(p)]
    resistors=[];capacitors=[]
    for p in g['parts']:
        if p['kind'] not in ('R','C') or p.get('unresolved') or len(set(p['nets']))!=2:
            continue
        x=dict(id=p['id'],ref=p['ref'],nets=p['nets'],value=magnitude(p['value'],p['kind']))
        (resistors if p['kind']=='R' else capacitors).append(x)
    matches=[]
    for scale,b in switches:
        if b['2']!=in_net:
            continue
        for coupling,a in switches:
            if scale is coupling:
                continue
            direct=set([b['1'],b['3']])&set([a['1'],a['3']])
            if len(direct)!=1:
                continue
            bus=next(iter(direct))
            tap=next(n for n in (b['1'],b['3']) if n!=bus)
            isolated=next(n for n in (a['1'],a['3']) if n!=bus)
            caps=[c for c in capacitors if set(c['nets'])=={bus,isolated}]
            lower=[r for r in resistors if set(r['nets'])=={ground,tap}]
            if len(caps)!=1 or len(lower)!=1:
                continue
            paths=[]
            def walk(node,path,visited):
                if node==tap:
                    paths.append(path)
                    return
                if len(path)>=4 or len(paths)>1:
                    return
                for r in resistors:
                    if node not in r['nets']:
                        continue
                    other=next(n for n in r['nets'] if n!=node)
                    if other in visited or other==ground:
                        continue
                    walk(other,path+[r],visited|{other})
            walk(bus,[],{bus})
            if len(paths)!=1:
                continue
            source=[dict(ref=p['ref'],id=p['id'],number=str(n)) for p in g['parts'] if p is not coupling
                    for n,k in zip(p.get('pin_numbers',[]),p['nets']) if k==a['2']]
            if not source:
                continue
            state=lambda ports,node:'2-'+next(k for k in ('1','3') if ports[k]==node)
            matches.append(dict(coupling=coupling['ref'],scale=scale['ref'],dc=state(a,bus),ac=state(a,isolated),
                direct=state(b,bus),attenuated=state(b,tap),input=a['2'],bus=bus,tap=tap,output=in_net,
                source=source,upper=paths[0],lower=lower[0],cap=caps[0],ground=ground))
    return matches[0] if len(matches)==1 else None


def paths(graph):
    modules=inspect(graph)['modules']
    result=[]
    for amp in (m for m in modules if m['mode']=='cascade'):
        for comp in (m for m in modules if m['mode']=='collector' and m['negative']==amp['output']):
            if not (len(comp['feedback'])==len(comp['series'])==1 and divider_bias(comp) is not None
                    and divider_bias(amp) is not None and comp['low_V']==0):
                continue
            ground=comp['minus_rail']
            if ground not in {d['to'] for d in amp['divider']}:
                continue
            front=find_front(graph,amp['upstream']['positive'],ground)
            if not front:
                continue
            aliases=[a for a in graph.get('board_evidence',{}).get('aliases',[]) if comp['output'] in a['labels']]
            destinations=[]
            for p in graph['parts']:
                if p['ref']==comp['ref'] or len(p['nets'])<6:
                    continue
                for no,role,net in zip(p.get('pin_numbers',[]),p.get('pin_roles',[]),p['nets']):
                    if net.casefold()!=comp['output'].casefold():
                        continue
                    path=next((a['path'] for a in aliases if a.get('path') and net in a['labels'] and
                               [p['ref'],str(no)] in (a['path']['first'],a['path']['last']) and
                               any(k[0]==comp['ref'] for k in (a['path']['first'],a['path']['last']))),None)
                    destinations.append(dict(ref=p['ref'],pin=str(no),role=role,net=net,
                            basis='schematic' if net==comp['output'] else 'pcb' if path else 'unconfirmed',path=path))
            result.append(dict(id='CHAIN'+str(len(result)+1),front=front,amplifier=amp,comparator=comp,
                destinations=destinations,ground=ground,probes=dict(source=front['input'],coupled=front['bus'],
                selected=front['output'],buffer=amp['upstream']['output'],adc=amp['output'],
                threshold=comp['positive'],frequency=comp['output'])))
    return result


def theoretical(chain,ron=20):
    amp=chain['amplifier'];comp=chain['comparator'];front=chain['front']
    ratio=amp['feedback']['value']/amp['leg']['value']
    offset=divider_bias(amp)*(1+ratio)
    low=front['lower']['value']
    atten=low/(low+sum(r['value'] for r in front['upper']))
    center=divider_bias(comp)
    r0=1/sum(1/d['value'] for d in comp['divider'])+comp['series'][0]['value']
    rf=comp['feedback'][0]['value']
    pull=comp['pull']['value'];high=comp['high_V']
    def threshold(re):
        # Substitute the Thevenin equivalent of the reference divider and loaded pull-up.
        v=high if re is None else high*re/(pull+re)
        rs=pull if re is None else pull*re/(pull+re)
        return center+(v-center)*r0/(r0+rf+rs)
    upper=threshold(None);lower=threshold(ron)
    return dict(attenuation=atten,slope=-ratio,offset_V=offset,reference_V=center,
                reference_ohm=r0,feedback_ohm=rf,upper_V=upper,lower_V=lower,width_V=upper-lower,
                input_crossings_V=sorted([(offset-upper)/ratio,(offset-lower)/ratio]))


def deck(chain,source,*,coupling='dc',scale='direct',cp=20,approved=None):
    a=chain['amplifier'];c=chain['comparator'];f=chain['front']
    if coupling not in ('dc','ac') or scale not in ('direct','attenuated'):
        raise ValueError('请选择明确的耦合和衰减档')
    lines=['Vsig vin 0 '+source,f"Vpa vp 0 {a['high_V']}",f"Vna vn 0 {a['low_V']}",
           f"Vlogic high 0 {c['high_V']}"]
    if coupling=='dc':
        lines.append('Rcoupling vin bus 0.01')
    else:
        lines.extend(['Rcoupling vin cap 0.01',f"Cac cap bus {f['cap']['value']}"])
    node='bus'
    for i,r in enumerate(f['upper']):
        nxt='tap' if i==len(f['upper'])-1 else 'att'+str(i)
        lines.append(f"Rat{i} {node} {nxt} {r['value']}")
        node=nxt
    lines.extend([f"Rlower tap 0 {f['lower']['value']}",
                  'Rselect '+('bus' if scale=='direct' else 'tap')+' selected 0.01',
                  f"Rin buffer inv {a['leg']['value']}",f"Rfeedback inv adc {a['feedback']['value']}"])
    for i,cap in enumerate(a['caps']):
        lines.append(f"Cfb{i} inv adc {cap['value']}")
    for prefix,point,div in [('bias','bias',a['divider']),('ref','ref',c['divider'])]:
        for i,d in enumerate(div):
            value=rail(d['to'])
            lines.extend([f'V{prefix}{i} {prefix}{i} 0 {value}',f"R{prefix}{i} {prefix}{i} {point} {d['value']}"])
    lines.extend([f"Rseries ref threshold {c['series'][0]['value']}",
                  f"Rpositive threshold freq {c['feedback'][0]['value']}",
                  f"Rpull high freq {c['pull']['value']}",'Rload adc 0 100meg'])
    if cp:
        lines.append(f'Csense freq 0 {cp:.12g}p')
    if approved:
        used=set()
        for role,nodes in [('pre','selected buffer vp vn buffer'),('inv','bias inv vp vn adc'),('cmp','threshold adc high 0 freq')]:
            m=approved[role]
            lines.append(f"X{role} {nodes} {m['name']}")
            if m['name'] not in used:
                used.add(m['name']);lines+=m['lib']
    else:
        lines.extend(['Ebuffer buffer 0 selected 0 1','Eamp adc 0 bias inv 1e6',
            'Bcollector freq 0 I=v(freq)*(1e-12+0.025*(1-tanh(v(threshold,adc)/0.0001)))'])
    return lines


CHANNELS={'vin':'source_V','bus':'coupled_V','selected':'selected_V','buffer':'buffer_V',
          'adc':'ADC_V','threshold':'threshold_V','freq':'frequency_pin_V'}


def fixed_model_set(graph,chain):
    """The normal design route consumes only explicitly approved channel models."""
    result={}
    for key,m in [('pre',chain['amplifier']['upstream']),('inv',chain['amplifier']),('cmp',chain['comparator'])]:
        matches=[p for p in graph['parts'] if p['ref']==m['ref'] and p.get('review') and
                 dict(zip(p['pin_roles'],p['nets'])).get('OUT')==m['output']]
        if len(matches)!=1:
            raise ValueError(m['channel']+' 缺少对应单元的已审核版本。可先独立运行理想路径。')
        p=matches[0]
        if p['review']['kind']!=('COMP' if key=='cmp' else 'OP'):
            raise ValueError('批准模型与信号路径角色不一致。')
        result[key]=dict(name=p['generated']['name'],lib=p['generated']['subckt'],revision=p['review']['version'])
    return result


def transient(chain,settings,*,factor=1,approved=None):
    freq=positive(settings.get('hz',1000),10,1e5)
    amp=positive(settings.get('amplitude_V',.1),.001,5)
    bias=positive(settings.get('bias_V',0),-3.3,3.3)
    kind=settings.get('wave','sin')
    cp=positive(settings.get('probe_pF',20),.1,5000)
    if kind=='square':
        rise=.002/freq
        signal=f'PULSE({bias} {bias+amp} {0.2/freq} {rise} {rise} {0.5/freq-rise} {1/freq})'
    elif kind=='sin':
        signal=f'SIN({bias} {amp} {freq})'
    else:
        raise ValueError('仅支持正弦或方波输入')
    end=23/freq
    step=1/(freq*180*factor)
    lines=deck(chain,signal,scale=settings.get('scale','direct'),coupling=settings.get('coupling','dc'),cp=cp,approved=approved)
    case=wave(lines,CHANNELS,end,step,name=f'{freq:g} Hz · {amp:g} V'+(' 方波' if kind=='square' else ' 正弦')+(' · 半步长' if factor==2 else ''),
              extra=['.options method=gear reltol=0.0001'])
    rows=case['waveform']['rows']
    stats=cycles(rows,7,chain['comparator']['high_V']/2,freq,skip=2,count=20,offset=.03)
    measured=[r for r in rows if stats['window_s'][0]<=r[0]<stats['window_s'][1]]
    vals=[r[5] for r in measured]
    case['metrics'].update(stats,min_adc_V=min(vals),max_adc_V=max(vals),
              min_pin_V=min(r[7] for r in measured),max_pin_V=max(r[7] for r in measured),
              common_mode_warning=max(max(r[5],r[6]) for r in measured)>chain['comparator']['high_V']-1.5)
    case['settings'].update(settings,probe_pF=cp,hz=freq,amplitude_V=amp,bias_V=bias,wave=kind)
    return case


def triangle(chain,factor=1,approved=None):
    frequency=chain['comparator']['high_V']/2
    theoretical_values=theoretical(chain)
    top=max(1.2,1.3*max(theoretical_values['input_crossings_V']))
    if not 0<top<=5:
        raise ValueError('输入所需扫幅超出此低压测试台，请另选工况。')
    source=f'PWL(0 0 0.2m 0 2.2m {top} 2.4m {top} 4.4m 0 4.6m 0)'
    case=wave(deck(chain,source,approved=approved),CHANNELS,.0046,1e-6/factor,
              name='S03 · 双向慢扫'+(' · 半步长' if factor==2 else ''),extra=['.options method=gear reltol=0.0001'])
    rows=case['waveform']['rows']
    cross=edges(rows,7,frequency,after=.0001)
    if len(cross)!=2 or [d for t,d in cross]!=[1,-1]:
        raise ValueError('双向慢扫未得到唯一的两次切换，需检查初始状态、共模范围与正反馈。')
    lower,upper=[sample(rows,t,5) for t,d in cross]
    case['metrics']=dict(lower_V=lower,upper_V=upper,width_V=upper-lower,
             lower_error_V=lower-theoretical_values['lower_V'],upper_error_V=upper-theoretical_values['upper_V'],
             author_width_V=REFERENCE['upper_V']-REFERENCE['lower_V'],edge_times_s=[t for t,d in cross])
    return case


def frontend_tests(chain,approved=None):
    front=chain['front']
    tau=front['cap']['value']*(front['lower']['value']+sum(r['value'] for r in front['upper']))
    if not 1e-8<tau<5:
        raise ValueError('耦合时间常数超出实验范围，请调整测量窗口。')
    cases=[]
    for mode,scale,title in [('dc','direct','S01 · 直流直通'),('dc','attenuated','S01 · 直流衰减'),
                             ('ac','direct','S01 · 电容隔直')]:
        signal=f'PWL(0 0 {tau*.001} 0 {tau*.002} 1 {10*tau} 1)'
        case=wave(deck(chain,signal,coupling=mode,scale=scale,approved=approved),CHANNELS,10*tau,tau/130,
                  name=title,extra=['.options method=gear reltol=0.0001'])
        rows=case['waveform']['rows']
        case['metrics']=dict(final_V=rows[-1][3],peak_V=max(r[3] for r in rows),coupling_tau_s=tau,mode=mode,scale=scale)
        cases.append(case)
    for mode in ('dc','ac'):
        case=wave(deck(chain,'SIN(1 0.25 1000)',coupling=mode,approved=approved),CHANNELS,.004,3e-6,
            name='S01 · 带偏置正弦 / '+mode.upper(),extra=['.options method=gear reltol=0.0001'])
        rows=case['waveform']['rows']
        last=[sample(rows,.002+i*1e-5,3) for i in range(200)]
        case['metrics']=dict(mean_V=sum(last)/len(last),pp_V=max(last)-min(last),mode=mode)
        cases.append(case)
    return cases


def linearity(chain,approved=None):
    lines=deck(chain,'0',approved=approved)
    raw=measure(['RC Lab closed loop DC',*lines,'.dc Vsig 0 3.3 0.025','.end'],
                ['selected','buffer','adc'],axis='v-sweep',end=3.3)
    rows=raw.pop('rows')
    xbar=sum(r[0] for r in rows)/len(rows)
    ybar=sum(r[3] for r in rows)/len(rows)
    slope=sum((r[0]-xbar)*(r[3]-ybar) for r in rows)/sum((r[0]-xbar)**2 for r in rows)
    offset=ybar-slope*xbar
    expected=theoretical(chain)
    residual=max(abs(r[3]-expected['offset_V']-expected['slope']*r[0]) for r in rows)
    return dict(name='S02 · 全程直流扫描',waveform=dict(columns=['input_V','selected_V','buffer_V','ADC_V'],rows=rows),
                metrics=dict(slope=slope,offset_V=offset,max_residual_V=residual,min_adc_V=min(r[3] for r in rows),
                             max_adc_V=max(r[3] for r in rows)),**raw)


def check_pair(chain,settings,approved=None):
    cases=[transient(chain,settings,factor=i,approved=approved) for i in (1,2)]
    a,b=[c['metrics'] for c in cases]
    same=all(a[k]==b[k] for k in ('rising','falling','per_cycle','continuous'))
    for k in ('min_adc_V','max_adc_V'):
        same=same and abs(a[k]-b[k])<.005
    return cases,same


def test_chain(chain,settings=None,approved=None):
    """Independent ideal feasibility, device applicability and original firmware are separate."""
    settings=settings or {}
    tests=[]
    cases=[]
    theory=theoretical(chain)
    def add(key,title,ok,note,indices,**extra):
        tests.append(dict(id=key,name=title,status=('pass' if ok else 'fail') if ok is not None else 'insufficient',
                          detail=note,cases=indices,**extra))
    front=frontend_tests(chain,approved)
    cases.extend(front)
    vals=[c['metrics'] for c in front]
    ratio=vals[1]['final_V']/vals[0]['final_V'] if vals[0]['final_V'] else None
    valid=(ratio is not None and abs(ratio-REFERENCE['divider'])<.001 and abs(vals[0]['final_V']-1)<.001
           and abs(vals[2]['final_V'])<.001 and abs(vals[3]['mean_V']-1)<.01 and abs(vals[4]['mean_V'])<.01
           and all(abs(v['pp_V']-.5)<.01 for v in vals[3:]))
    add('S01','耦合与衰减',valid,f"1 V 阶跃的直通端 {vals[0]['final_V']:.5g} V，衰减端 {vals[1]['final_V']:.5g} V。隔直后 {vals[2]['final_V']:.5g} V。",
        list(range(5)),attenuation=ratio)
    linear=linearity(chain,approved)
    cases.append(linear)
    metrics=linear['metrics']
    add('S02','调理增益与偏置',abs(metrics['slope']/REFERENCE['slope']-1)<.01 and abs(metrics['offset_V']-2.5)<.01 and metrics['max_residual_V']<.01,
        f"拟合 Vout = {metrics['offset_V']:.6g} V + ({metrics['slope']:.6g}) × Vin。",[len(cases)-1])
    t1,t2=[triangle(chain,f,approved) for f in (1,2)]
    cases.extend([t1,t2])
    tri=t2['metrics']
    stable=max(abs(tri[k]-t1['metrics'][k]) for k in ('upper_V','lower_V'))<.002
    agrees=max(abs(tri['upper_error_V']),abs(tri['lower_error_V']))<.003
    matches=abs(tri['width_V']-tri['author_width_V'])<.005
    add('S03','实连滞回与教程核对',stable and agrees and matches,
        f"慢扫上阈值 {tri['upper_V']:.5f} V，下阈值 {tri['lower_V']:.5f} V，宽度 {tri['width_V']*1000:.3f} mV。"
        f"教程标称约 {tri['author_width_V']*1000:.0f} mV。参考支路等效电阻为 {theory['reference_ohm']:.4g} Ω，需计入正反馈负载。",
        [len(cases)-2,len(cases)-1],circuit_agreement=agrees,author_agreement=matches,stable=stable,
        comparison='按原分压、串阻、上拉和导通电阻独立核对。差异不直接证明实物故障。')
    counterfactual=None
    if not matches and len(chain['comparator']['series'])==1:
        alt=deepcopy(chain)
        series=alt['comparator']['series'][0]
        before=series['value']
        series['value']=.001
        alternative=theoretical(alt)
        pair=[triangle(alt,i,approved) for i in (1,2)]
        for tmp in pair:
            tmp['name']=tmp['name'].replace('双向慢扫',series['ref']+' 近零对照')
        begin=len(cases);cases.extend(pair)
        measured=pair[-1]['metrics']['width_V']
        stable=abs(measured-pair[0]['metrics']['width_V'])<.002
        close=abs(measured-tri['author_width_V'])<.005
        counterfactual=dict(ref=series['ref'],nominal_ohm=before,hypothetical_ohm=.001,
                           original=theory,alternative=alternative,measured=pair[-1]['metrics'])
        add('S03-control','只改变参考串阻的对照',stable and close,
            f"将 {series['ref']} 从 {before:g} Ω 改成近零的 1 mΩ，解析 {alternative['width_V']*1000:.3f} mV，"
            f"慢扫 {measured*1000:.3f} mV。"+('该项足以解释差异。' if close else '仍不能解释与目标的差异。')+
            '仅作辨别试验，原图和正式判定不变。',[begin,begin+1],stable=stable,diagnostic_only=True)
    for f in (1000,2000,4000):
        pair,same=check_pair(chain,dict(wave='square',hz=f,amplitude_V=3.3),approved)
        i=len(cases);cases.extend(pair)
        m=pair[-1]['metrics']
        add('S04-'+str(f),'方波 '+str(f)+' Hz',m['continuous'] and same,
            f"20 个完整周期内上升 {m['rising']} 次、下降 {m['falling']} 次。"
            + (f"同向沿频率 {m['frequency_Hz']:.5g} Hz。" if m['frequency_Hz'] is not None else '无持续测频边沿。'),
            [i,i+1],stable=same)
    for a in (.1,.6,.8):
        pair,same=check_pair(chain,dict(wave='sin',hz=1000,amplitude_V=a),approved)
        i=len(cases);cases.extend(pair)
        m=pair[-1]['metrics']
        expected=(m['rising']==m['falling']==0) if a<=.6 else m['continuous']
        add('S05-'+str(a),'正弦峰值 '+str(a)+' V',same and expected,
            f"ADC {m['min_adc_V']:.4f}–{m['max_adc_V']:.4f} V，稳态上升 {m['rising']} 次、下降 {m['falling']} 次。",
            [i,i+1],stable=same,negative_control=a<=.6)
    add('S06','原固件计时与显示',None,'此模拟链路仅检查比较器输出。定时器和显示须单独运行 GD32 原程序任务。',[])
    if any(t.get('stable') is False for t in tests):
        for t in tests:
            if t.get('stable') is False:
                t['status']='blocked'
    c=chain['comparator']
    hg='HGSEMI' in str(c.get('manufacturer','')).upper() and c['model']=='LM393'
    evidence=('华冠 LM393 第 4 页共模规格的供电条件为 5–30 V。' if hg else '需核准比较器厂商与供电版本。')
    if hg and not 5<=c['high_V']-c['low_V']<=30:
        evidence+=f"当前供电 {c['high_V']-c['low_V']:g} V 超出该表测试条件，不能据 V+ − 1.5 V 直接认定合格或超限。"
    warns=[evidence,
           '理想输入源、独立供电轨、开关导通电阻 10 mΩ、比较器输出负载 20 pF。未接入的外围负载不计入。']
    if not approved:
        warns.append('运放使用理想跟随和高增益受控源，比较器使用开集电极近似。这是独立可行性试验，没有自动绑定缺失器件。')
    return dict(title='从输入端到比较器的连续链路',status='review' if any(t['status']=='fail' for t in tests) else 'insufficient',
        task=chain,reference=REFERENCE,goal=GOAL,theory=theory,counterfactual=counterfactual,cases=cases,checks=tests,scope=warns,
        device_review=dict(status='insufficient',source=HGSEMI if hg else None,evidence=evidence),
        versions={k:v['revision'] for k,v in (approved or {}).items()},
        diagnosis='小信号仍产生模拟波形。若信号未同时越过上下阈值，比较器不能持续触发。测频还需确认输入捕获及原程序。')


def intervention(chain,settings,approved=None):
    pairs,same=check_pair(chain,settings,approved)
    m=pairs[-1]['metrics']
    answer='稳态每周期有一对边沿。' if m['continuous'] else '未形成每周期一对稳定边沿。'
    if m['max_adc_V']<theoretical(chain)['upper_V'] or m['min_adc_V']>theoretical(chain)['lower_V']:
        answer+='ADC 信号没有跨过两个切换阈值，建议只调整输入幅度，保持其余条件不变。'
    return dict(title='自定义输入复验',cases=pairs,task=chain,theory=theoretical(chain),
                status='pass' if same and m['continuous'] else 'fail' if same else 'blocked',
                diagnosis=answer,scope=['局部理想通路检查。更换幅度只改变测试信号，不修改原始设计。',
                '共模条件与原固件另行验收。'],checks=[dict(name='步长减半后判定一致',stable=same)])
