"""Static per-pin behavior. All voltages are relative to a common reference, currents positive out."""
import math
from collections import defaultdict


def check(ok,message):
    if not ok:
        raise ValueError(message)


def label(s):
    check(isinstance(s,str) and s.strip() and len(s)<=160 and s.isprintable(),'名称或引脚编号无效')
    return s


def number(x,lo=0,hi=1000):
    check(type(x) in (int,float) and math.isfinite(x) and lo<=x<=hi,
          f'参数须在 {lo:g} 至 {hi:g} 之间')
    return x


def resistance(x):
    return number(x,1e-5,1e10)


def keys(item,required,optional=''):
    check(isinstance(item,dict) and set(required.split())<=item.keys()<=set((required+' '+optional).split()),
          '模型字段缺少或未知，要求 '+required+'，可选 '+optional)


def validate(m):
    keys(m,'mpn pins vcc gnd supply outputs evidence notes','levels limit_mA input_max')
    label(m['mpn'])
    pins=m['pins']
    check(isinstance(pins,dict) and 3<=len(pins)<=300,'引脚表无效')
    for k,v in pins.items():
        label(k)
        label(v)
    power={m['vcc'],m['gnd']}
    check(len(power)==2 and power<=pins.keys(),'电源与地引脚不匹配')
    lo,hi=m['supply']
    number(hi,number(lo,1e-5))
    if 'levels' in m:
        a,b=m['levels']
        check(number(a)<number(b) and b<=hi,'逻辑门限不合理')
    if 'limit_mA' in m:
        number(m['limit_mA'],1e-6,1e6)
    if 'input_max' in m:
        number(m['input_max'],1e-6)
    check(isinstance(m['notes'],str) and len(m['notes'])<=3000,'需要说明模型条件')
    check(isinstance(m['evidence'],list) and 1<=len(m['evidence'])<=80,'缺少手册页码和依据')
    for page,s in m['evidence']:
        check(type(page)==int and page>0 and isinstance(s,str) and 1<=len(s.strip())<=550,'页码或引文无效')
    outs=m['outputs']
    check(isinstance(outs,dict) and outs and outs.keys()<=pins.keys()-power,'缺少有效输出或输出脚与供电冲突')
    for no,r in outs.items():
        kind=r['kind']
        extra={'table':' rows','ldo':' target_V drop_V','compare':' high','switch':''}
        check(kind in extra,'仅支持真值表、比较器、稳压器和开关')
        ins=r['inputs']
        check(isinstance(ins,list) and len(ins)<=32 and set(ins)<=pins.keys()-outs.keys()-power
              and len(ins)==len(set(ins)),'输入脚缺失或方向冲突')
        enable=kind=='switch' or (kind=='ldo' and ins)
        keys(r,'kind inputs'+extra[kind]+(' active' if enable else ''),'ron_ohm' if kind=='switch' else '')
        if kind=='table' or enable:
            check('levels' in m or not ins,'缺少输入门限')
        if enable:
            check(len(ins)==1 and r['active'] in ('H','L'),'需要使能脚及极性')
        if kind=='table':
            check(isinstance(r['rows'],list) and 1<=len(r['rows'])<=256,'真值表无效')
            for mode,pattern,state in r['rows']:
                label(mode)
                check(isinstance(pattern,str) and len(pattern)==len(ins) and set(pattern)<=set('HLX')
                      and state in ('H','L','Z'),'请核对真值表输入顺序和驱动状态')
        elif kind=='ldo':
            number(r['target_V'],1e-5,hi)
            number(r['drop_V'],0,hi)
        elif kind=='compare':
            check(len(ins)==2 and r['high'] in ('H','Z'),'比较器需要正负输入和高态类型')
        elif 'ron_ohm' in r:
            resistance(r['ron_ohm'])
    return m



def decide(chip,no,volts):
    m=chip['model']
    rule=m['outputs'][no]
    net=chip['nets']
    v=volts.get(net[m['vcc']])
    if v is None or not m['supply'][0]-1e-10<=v<=m['supply'][1]+1e-10:
        return '?','供电未知或超出建模区间'
    values=[volts.get(net[i]) for i in rule['inputs']]
    if any(x is not None and not -1e-9<=x<=m.get('input_max',v)+1e-9 for x in values):
        return '?','输入超出建模范围'
    if rule['kind']=='compare':
        a,b=values
        if None in values or abs(a-b)<1e-9:
            return '?','比较器输入缺失或相等'
        return (rule['high'] if a>b else 'L'),'比较结果'
    lo,hi=m.get('levels',(0,v))
    bits=''.join('?' if x is None else 'L' if x<=lo+1e-10 else 'H' if x>=hi-1e-10 else '?' for x in values)
    if rule['kind']=='table':
        states=set()
        for mode,pattern,state in rule['rows']:
            if mode not in ('*',chip['mode']):
                continue
            if all(y=='X' or y==x for x,y in zip(bits,pattern)):
                states.add(state)
        if len(states)!=1:
            return '?','输入或模式未确定 / 规则冲突 '+bits
        return states.pop(),'真值表 '+bits
    if bits=='?':
        return '?','使能脚悬空或介于门限之间'
    if bits and bits!=rule['active']:
        return 'Z','已关断，忽略漏电和放电电路'
    if rule['kind']=='ldo':
        return max(0,min(rule['target_V'],v-rule['drop_V'])),'稳压或压差受限'
    return 'H','导通'


def linear(fixed,edges,blocked,injections=None):
    """Stamp conductance equations only for anchored islands. Never add a fictitious leakage path."""
    import numpy as np
    adj=defaultdict(list)
    for a,b,r in edges:
        if a!=b:
            adj[a].append((b,1/r))
            adj[b].append((a,1/r))
    solved=dict(fixed)
    visited=set(fixed)
    for root in adj:
        if root in visited:
            continue
        todo=[root]
        island={}
        anchor=False
        while todo:
            a=todo.pop()
            if a in visited:
                continue
            island[a]=len(island)
            visited.add(a)
            for b,_ in adj[a]:
                if b in fixed:
                    anchor=True
                elif b not in visited:
                    todo.append(b)
        if not anchor or blocked.intersection(island):
            continue
        size=len(island)
        check(size<=384,'单个电阻网络过大，请缩小范围')
        matrix=np.zeros((size,size))
        rhs=np.array([(injections or {}).get(n,0.) for n in island],dtype=float)
        for a,i in island.items():
            for b,g in adj[a]:
                matrix[i,i]+=g
                if b in fixed:
                    rhs[i]+=fixed[b]*g
                else:
                    matrix[i,island[b]]-=g
        try:
            x=np.linalg.solve(matrix,rhs)
        except np.linalg.LinAlgError:
            raise ValueError('电阻网络奇异') from None
        check(np.all(np.isfinite(x)) and np.max(abs(matrix@x-rhs))<1e-7,'电阻网络电流残差过大')
        solved.update(zip(island,map(float,x)))
    return solved


def solve(scene):
    keys(scene,'chips sources resistors','context')
    sources=scene['sources']
    chips=scene['chips']
    resistors=scene['resistors']
    check(isinstance(chips,list) and 1<=len(chips)<=24 and isinstance(sources,dict)
          and len(sources)<=500 and isinstance(resistors,list) and len(resistors)<=1500,'场景规模或格式不支持')
    fixed={label(n):number(x,-1000) for n,x in sources.items()}
    edges=[(label(a),label(b),resistance(r)) for a,b,r in resistors]
    outs={}
    refs=set()
    for c in chips:
        keys(c,'ref model nets mode drive_ohm','source')
        ref=label(c['ref'])
        check(ref not in refs,'重复的元件位号')
        refs.add(ref)
        label(c['mode'])
        resistance(c['drive_ohm'])
        m=validate(c['model'])
        if 'source' in c:
            check(isinstance(c['source'],dict),'模型来源格式无效')
        net=c['nets']
        check(isinstance(net,dict) and net.keys()==m['pins'].keys(),'网络与脚号必须逐一对应')
        for n in net.values():
            label(n)
        check(fixed.get(net[m['gnd']])==0,'请将每个参考地设为 0 V')
        for no in m['outputs']:
            check(net[no] not in fixed,'请勿给输出脚直接接理想源，请通过电阻驱动 '+net[no])
            outs[ref,no]=c
    check(len(outs)<=256,'输出脚过多')
    volts=linear(fixed,edges,{c['nets'][no] for (_,no),c in outs.items()})
    for step in range(64):
        states={k:decide(c,k[1],volts) for k,c in outs.items()}
        stamps=list(edges)
        anchors=dict(fixed)
        drives={}
        unknown=set()
        for k,c in outs.items():
            no=k[1]
            n=c['nets'][no]
            state=states[k][0]
            if state=='?':
                unknown.add(n)
            elif state!='Z':
                m=c['model']
                r=m['outputs'][no].get('ron_ohm',c['drive_ohm'])
                if state in ('H','L'):
                    src=c['nets'][m['vcc' if state=='H' else 'gnd']]
                else:
                    src=k
                    anchors[src]=state
                drives[k]=(n,src,r)
                stamps.append(drives[k])
        new=linear(anchors,stamps,unknown)
        if volts.keys()==new.keys() and all(abs(new[n]-v)<1e-9 for n,v in volts.items()):
            volts=new
            break
        volts=new
    else:
        raise ValueError('输出未收敛，可能有反馈振荡或模式循环，未给出工作点')
    warnings=[]
    if 'context' in scene:
        keys(scene['context'],'sheet revision resistors omitted supply scope')
        check(all(isinstance(scene['context'][key],list) for key in ('omitted','resistors')),'支路记录格式无效')
        if scene['context']['omitted']:
            warnings.append('局部计算，实际外接器件可能改变电压。')
    rows=[]
    driven=defaultdict(list)
    for k,(n,src,r) in drives.items():
        if src in volts:
            driven[n].append(volts[src])
    for n,values in driven.items():
        if max(values)-min(values)>1e-6:
            raise ValueError('多个输出争用 '+n+'，请检查模式与使能脚')
    for c in chips:
        m=c['model']
        if 'limit_mA' not in m:
            warnings.append(c['ref']+' 未校验引脚电流能力')
        inputs={i for rule in m['outputs'].values() for i in rule['inputs']}
        for no,name in m['pins'].items():
            k=c['ref'],no
            n=c['nets'][no]
            v=volts.get(n)
            role='输出' if k in outs else '地' if no==m['gnd'] else '电源' if no==m['vcc'] else '输入' if no in inputs else '未建模'
            state,note=states.get(k,('—',''))
            current=None
            if k in drives and v is not None:
                _,src,r=drives[k]
                current=1000*(volts[src]-v)/r
                check(abs(current)<=m.get('limit_mA',math.inf)+1e-7,
                      f'{k[0]}.{name} 估算 {current:.5g} mA，超出模型电流限制，无法确认输出')
                if m['outputs'][no]['kind'] in ('ldo','switch'):
                    check(current>=-1e-6,'不支持电源输出反灌')
            if k in outs and v is not None and volts.get(c['nets'][m['vcc']]) is not None:
                if v < -1e-7 or v > volts[c['nets'][m['vcc']]]+1e-7:
                    warnings.append(f'{k[0]}.{name} 超出电源轨，请复核耐压与钳位条件')
            if state=='Z':
                current=0
                note+=' · 悬空' if v is None else ' · 电压由外部网络确定'
            if state=='?' or role=='未建模' or v is None:
                warnings.append(f'{k[0]}.{name} '+(note or ('无行为规则' if role=='未建模' else '电压未知')))
            rows.append(dict(ref=k[0],pin=no,name=name,role=role,net=n,volts=v,mA=current,
                             state=state if isinstance(state,str) else '稳压源',note=note))
    branches=[dict(a=a,b=b,ohm=r,va=volts.get(a),vb=volts.get(b),
                   mA=1000*(volts[a]-volts[b])/r if a in volts and b in volts else None) for a,b,r in edges]
    return dict(rows=rows,branches=branches,iterations=step+1,warnings=warnings,status='partial' if warnings else 'estimated',
                scope='局部直流估算，电流正值表示引脚向外供电。输入视为高阻，未计静态耗流、漏电、时序和未接入支路。')
