"""Numeric independent source generators. Client CSV/file data is passed as numeric pairs, never a path."""
import math,random,re
from dataclasses import dataclass
TAU=2*math.pi
MAX_POINTS=4096
MAX_TOTAL=12000

@dataclass
class Source:
    id:str
    name:str
    type:str
    plus:str
    minus:str
    kind:str
    dc:float
    ac:float
    phase:float
    waveform:str|tuple[str,str]
    points:int=0

    def deck(self,nodes):
        tail=f' DC {fmt(self.dc)}'
        if self.ac:tail+=f' AC {fmt(self.ac)} {fmt(self.phase)}'
        plus,minus=nodes[self.plus],nodes[self.minus]
        if isinstance(self.waveform,tuple):
            first,second=self.waveform
            alternate=self.name+'tone2'
            if self.type=='voltage':
                middle=self.name.lower()+'tone_mid'
                return f'{self.name} {plus} {middle}'+tail+' '+first+'\n'+f'{alternate} {middle} {minus} DC 0 '+second
            return f'{self.name} {plus} {minus}'+tail+' '+first+'\n'+f'{alternate} {plus} {minus} DC 0 '+second
        if self.waveform:tail+=' '+self.waveform
        return f'{self.name} {plus} {minus}'+tail

def fmt(x):return format(x,'.17g')

def number(item,key,default,low,high):
    value=item.get(key,default)
    if isinstance(value,bool) or not isinstance(value,(float,int,str)) or isinstance(value,str) and len(value)>36:
        raise ValueError(key+' 必须为数字')
    try:value=float(value)
    except (TypeError,ValueError,OverflowError) as exc:raise ValueError(key+' 必须为数字') from exc
    if not math.isfinite(value) or not low<=value<=high:raise ValueError(key+' 超出允许范围')
    return value

def command(name,values):
    return name+'('+' '.join(map(fmt,values))+')'

def pwl(points):
    # Continue lines rather than emitting one oversized SPICE input card.
    chunks=[]
    for i in range(0,len(points),24):
        chunks.append(' '.join(f'{fmt(t)} {fmt(v)}' for t,v in points[i:i+24]))
    return 'PWL('+'\n+ '.join(chunks)+')'

def parsed_points(raw):
    if not isinstance(raw,list) or not 2<=len(raw)<=MAX_POINTS:
        raise ValueError('波形文件需要 2–4096 个时间/数值点')
    points=[]
    for row in raw:
        if not isinstance(row,list) or len(row)!=2:raise ValueError('每一行应是 [时间, 数值]')
        t=number({},'points.time',row[0],0,1e6)
        value=number({},'points.value',row[1],-1000,1000)
        if points and t<=points[-1][0]:raise ValueError('时间点必须严格递增')
        points.append((t,value))
    return points

def bounded_points(points):
    if len(points)>MAX_POINTS:raise ValueError('波形点超过 4096；请降低频率/更新率，或缩短仿真时长')
    return points

def sample(duration,hz,f):
    steps=max(2,math.ceil(duration*hz))
    if steps+1>MAX_POINTS:
        raise ValueError('波形点超过 4096；请降低频率/更新率，或缩短仿真时长')
    return [(i*duration/steps,f(i*duration/steps)) for i in range(steps+1)]

def add_ends_for_triangle(duration,frequency,phase,level):
    # Exact slopes and peaks for piecewise-linear triangle, without gratuitous points.
    q=phase/360
    steps=2*frequency
    first=math.floor(2*q-.5)+1
    last=math.ceil(steps*duration+2*q-.5)-1
    if last-first+3>MAX_POINTS:raise ValueError('三角波周期太多，请降低频率或缩短仿真')
    turns=[(j+.5-2*q)/steps for j in range(first,last+1)]
    result=[(0.,level(0.))]+[(t,level(t)) for t in turns if 0<t<duration]
    return bounded_points(result+[(duration,level(duration))])

def waveform(item,is_transient,duration):
    # Hard caps are input/resource bounds, not hardware operating specs.
    kind=item.get('kind','dc')
    n=lambda key,d,lo,hi:number(item,key,d,lo,hi)
    lev=lambda key,d=0:n(key,d,-1000,1000)
    hz=lambda key,d=1000:n(key,d,.001,1e9)
    delay=lambda key,d=0:n(key,d,0,1e6)
    offset=lev('offset',0);amp=n('amplitude',1,0,1000);phase=n('phase',0,-36000,36000)
    phi=math.radians(phase)
    time=delay('delay')
    if kind=='dc':value=lev('value',0);return value,'',0
    elif kind in ('pwl','csv','arbitrary'):
        points=parsed_points(item.get('points'))
        if 'repeat_from' in item:
            marker=number(item,'repeat_from',0,0,1e6)
            start=next((i for i,(t,_) in enumerate(points) if t==marker),None)
            if start is None or start==len(points)-1:
                raise ValueError('循环起点必须是一个现有时间点，且早于末点')
            if not math.isclose(points[start][1],points[-1][1],rel_tol=1e-12,abs_tol=1e-12):
                raise ValueError('循环起点和末点的数值应相同（避免重复边界突变）')
            if is_transient and duration>points[-1][0]:
                tail=points[start+1:]
                period=points[-1][0]-marker
                repeats=math.ceil((duration-points[-1][0])/period)
                if len(points)+repeats*len(tail)>MAX_POINTS:
                    raise ValueError('循环波形超过 4096 点；请缩短仿真时长')
                points=points+[(t+k*period,value) for k in range(1,repeats+1) for t,value in tail]
        return points[0][1],pwl(points) if is_transient else '',len(points) if is_transient else 0
    elif kind in ('pulse','clock'):
        freq=hz('frequency');period=1/freq
        low=lev('low',0);high=lev('high',1)
        if high<=low:raise ValueError('脉冲高电平应高于低电平')
        duty=n('duty',.5,.001,.999)
        rise=n('rise',min(1e-6,.001*period),1e-12,1e6)
        fall=n('fall',min(1e-6,.001*period),1e-12,1e6)
        width=period*duty-(rise+fall)/2
        if width<=0 or width+rise+fall>=period:raise ValueError('脉冲边沿与占空比超出一个周期')
        return low,command('PULSE',[low,high,time,rise,fall,width,period]) if is_transient else '',0
    elif kind=='sine':
        freq=hz('frequency');value=offset+amp*math.sin(phi)
        if abs(offset)+amp>1000:raise ValueError('信号幅值与偏置叠加超出范围')
        return value,command('SIN',[offset,amp,freq,time,0,phase]) if is_transient else '',0
    elif kind=='two_tone':
        f1=hz('frequency');f2=hz('frequency2',1100)
        a2=n('amplitude2',.5,0,1000);p2=n('phase2',0,-36000,36000)
        if abs(offset)+amp+a2>1000:raise ValueError('双音峰值与偏置叠加超出范围')
        value=offset+amp*math.sin(phi)+a2*math.sin(math.radians(p2))
        native=(command('SIN',[offset,amp,f1,time,0,phase]),
                command('SIN',[0,a2,f2,time,0,p2])) if is_transient else ''
        return value,native,0
    elif kind in ('step','exponential'):
        a=lev('initial',0);b=lev('final',1)
        if kind=='step':
            rise=n('rise',1e-6,1e-12,1e6)
            points=[(0,a)]+([(time,a)] if time>0 else [])+[(time+rise,b)]
            return a,pwl(points) if is_transient else '',len(points) if is_transient else 0
        tau=n('tau',1e-3,1e-12,1e6)
        far=max(duration,time+tau)+1+tau
        return a,command('EXP',[a,b,time,tau,far,tau]) if is_transient else '',0
    elif kind=='triangle':
        f=hz('frequency')
        if abs(offset)+amp>1000:raise ValueError('信号幅值与偏置叠加超出范围')
        def level(t):return offset+amp*(2/math.pi)*math.asin(math.sin(TAU*f*t+phi))
        points=add_ends_for_triangle(duration,f,phase,level) if is_transient else []
        return level(0),pwl(points) if points else '',len(points)
    elif kind=='chirp':
        f0=hz('frequency');f1=hz('stop_frequency',2000)
        sweep=n('duration',duration if duration else .01,1e-9,1e6)
        if abs(offset)+amp>1000:raise ValueError('信号幅值与偏置叠加超出范围')
        def level(t):
            at=min(t,sweep);cycles=f0*at+(f1-f0)*at*at/(2*sweep)+f1*max(0,t-sweep)
            return offset+amp*math.sin(TAU*cycles+phi)
        points=sample(duration,32*max(f0,f1),level) if is_transient else []
        return level(0),pwl(points) if points else '',len(points)
    elif kind in ('am','fm'):
        fc=hz('frequency');fm=hz('mod_frequency',100)
        if kind=='am':
            index=n('mod_index',.5,0,1)
            if abs(offset)+amp*(1+index)>1000:raise ValueError('AM 峰值与偏置叠加超出范围')
            def level(t):return offset+amp*(1+index*math.sin(TAU*fm*t))*math.sin(TAU*fc*t+phi)
            rate=32*(fc+fm)
        else:
            dev=n('deviation',100,0,1e9)
            if abs(offset)+amp>1000:raise ValueError('信号幅值与偏置叠加超出范围')
            def level(t):return offset+amp*math.sin(TAU*fc*t+(dev/fm)*math.sin(TAU*fm*t)+phi)
            rate=32*(fc+dev+fm)
        points=sample(duration,rate,level) if is_transient else []
        return level(0),pwl(points) if points else '',len(points)
    elif kind=='noise':
        rate=hz('sample_rate',10000)
        seed=n('seed',1,0,4294967295)
        if seed!=int(seed):raise ValueError('噪声种子应为整数')
        randomizer=random.Random(int(seed))
        def level(t):return max(-1000,min(1000,offset+randomizer.gauss(0,amp)))
        points=sample(duration,rate,level) if is_transient else []
        return offset,pwl(points) if points else '',len(points)
    raise ValueError('不支持的波形类型')

def build_sources(raw,nodes,mode,duration,legacy_pairs):
    if not isinstance(raw,list) or len(raw)>8:raise ValueError('最多允许 8 个独立信号源')
    out=[];seen=set();voltage_pairs=set(legacy_pairs);total=0
    for index,item in enumerate(raw,1):
        if not isinstance(item,dict):raise ValueError('无效的信号源设置')
        key=item.get('id');kind=item.get('type')
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,23}',key) or key in seen:
            raise ValueError('信号源编号应唯一，使用字母开头和最多 24 个有效字符')
        seen.add(key)
        if kind not in ('voltage','current'):raise ValueError(key+'：信号源类型需为电压或电流')
        a,b=item.get('plus'),item.get('minus')
        if not isinstance(a,str) or not isinstance(b,str) or a not in nodes or b not in nodes or a==b:
            raise ValueError(key+'：请选择不同且有效的正、负节点')
        pair=frozenset((a,b))
        if kind=='voltage' and pair in voltage_pairs:
            raise ValueError(key+'：同一对节点上已有理想电压源；请换节点或关闭内置输入激励')
        if kind=='voltage':voltage_pairs.add(pair)
        ac=item.get('ac',{})
        if not isinstance(ac,dict):raise ValueError(key+'：AC 参数格式不正确')
        amp=number(ac,'magnitude',0,0,1000)
        phase=number(ac,'phase',0,-36000,36000)
        try:dc,signal,points=waveform(item,mode=='tran',duration)
        except ValueError as exc:raise ValueError(key+'：'+str(exc)) from exc
        override=item.get('dc_bias')
        if override is not None:dc=number(item,'dc_bias',0,-1000,1000)
        total+=points
        if total>MAX_TOTAL:raise ValueError('所有信号源合计波形点超过 12000')
        out.append(Source(key,('V' if kind=='voltage' else 'I')+'inst'+str(index),kind,a,b,item.get('kind','dc'),dc,amp,phase,signal,points))
    return out
