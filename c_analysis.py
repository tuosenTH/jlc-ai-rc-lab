"""C analysis bench: whitelisted analyses of validated RC-Lab circuit graphs; native ngspice."""
import ast, bisect, cmath, ctypes as ct, itertools, math, os, random, re, statistics
from pathlib import Path

BASIC = ('op','dc','ac','single','tran')
KINDS = BASIC + ('interactive','fourier','distortion','noise','nf','param','temperature','nested','monte','worst','sensitivity','batch','pz','tf','width','custom','diagnostic')
def val(o,k,d,lo,hi):
    v=o.get(k,d)
    if isinstance(v,bool): raise ValueError(k+' 不是有效数值')
    try: x=float(v)
    except (TypeError,ValueError,OverflowError): raise ValueError(k+' 不是有效数值')
    if not math.isfinite(x) or not lo<=x<=hi: raise ValueError(f'{k} 须在 {lo:g} 至 {hi:g} 之间')
    return x
def integer(o,k,d,lo,hi):
    x=val(o,k,d,lo,hi)
    if x!=int(x):raise ValueError(k+' 须为整数')
    return int(x)
def fmt(v):return format(v,'.15g')
def db(z):return 20*math.log10(max(abs(z),1e-18))
def report(kind,cols,rows,metrics=None,note='',net=None):
    for row in rows:
        if any(isinstance(v,(float,complex)) and not math.isfinite(v) for v in row): raise ValueError('求解结果不是有限数，检查偏置和模型')
    r=dict(analysis='bench_analysis',kind=kind,columns=cols,samples=rows,metrics=metrics or {},note=note)
    if net:r['netlist']='\n'.join(net)
    return r

class Native:
    """Process-local synchronous SharedSpice. Retain callbacks until the isolated worker exits."""
    def __init__(self):
        from solver import Vector
        path=Path(os.environ.get('NGSPICE_DLL',r'E:\KiCad\bin\ngspice.dll')).resolve()
        if not path.is_file():raise ValueError('未找到 NGSPICE_DLL')
        with os.add_dll_directory(str(path.parent)):self.lib=ct.CDLL(str(path))
        l=self.lib;self.log=[]
        @ct.CFUNCTYPE(ct.c_int,ct.c_char_p,ct.c_int,ct.c_void_p)
        def msg(raw,*_):
            if len(self.log)<400:self.log.append(raw.decode(errors='replace'))
            return 0
        self.cb=msg;l.ngSpice_Init.argtypes=[type(msg)]+[ct.c_void_p]*6
        l.ngSpice_Circ.argtypes=[ct.POINTER(ct.c_char_p)];l.ngSpice_Command.argtypes=[ct.c_char_p]
        for key,args in (('ngSpice_AllPlots',[]),('ngSpice_AllVecs',[ct.c_char_p])):
            fn=getattr(l,key);fn.argtypes=args;fn.restype=ct.POINTER(ct.c_char_p)
        l.ngGet_Vec_Info.argtypes=[ct.c_char_p];l.ngGet_Vec_Info.restype=ct.POINTER(Vector)
        if l.ngSpice_Init(msg,None,None,None,None,None,None):raise ValueError('ngspice 初始化失败')
    def run(self,deck,prefix,select=None):
        l=self.lib;l.ngSpice_Command(b'destroy all');self.log.clear()
        lines=(ct.c_char_p*(len(deck)+1))(*[x.encode('ascii') for x in deck],None)
        if l.ngSpice_Circ(lines) or l.ngSpice_Command(b'run') or any(re.search(r'run simulation\(s\) aborted|stderr (?:fatal|error)|timestep too small',s,re.I) for s in self.log):
            raise ValueError('ngspice 未能完成：'+' / '.join(self.log[-7:])[:800])
        def strings(ptr):
            return [] if not ptr else list(itertools.takewhile(bool,(ptr[i] for i in range(4000))))
        res={}
        try:
            for p in strings(l.ngSpice_AllPlots()):
                if not p.decode().startswith(prefix):continue
                for v in strings(l.ngSpice_AllVecs(p)):
                    name=v.decode().lower()
                    if select is not None and name not in select:continue
                    ptr=l.ngGet_Vec_Info(p+b'.'+v)
                    if not ptr:continue
                    q=ptr.contents
                    if q.length>100000:raise ValueError('数据量过大，请缩短仿真')
                    res[name]=([complex(q.complex[i].real,q.complex[i].imag) for i in range(q.length)] if q.complex else [complex(q.real[i]) for i in range(q.length)])
        finally:l.ngSpice_Command(b'remcirc')
        if not res:raise ValueError('分析没有返回数据；检查该电路/模型是否支持此类型。'+' '.join(self.log[-3:])[:300])
        return res
def settings(cfg,nodes):
    o=cfg.get('options',{})
    if not isinstance(o,dict):raise ValueError('求解设置格式有误')
    rel=val(o,'reltol',.001,1e-8,.1);ab=val(o,'abstol',1e-12,1e-18,1e-3);vt=val(o,'vntol',1e-6,1e-12,.1)
    mit=integer(o,'iterations',100,10,1000);method=o.get('method','trap')
    if method not in ('trap','gear'):raise ValueError('积分法：trap / gear')
    lines=[f'.options reltol={rel:g} abstol={ab:g} vntol={vt:g} itl1={mit} itl4={mit} method={method}']
    for k,card in [('initial','.ic'),('guess','.nodeset')]:
        m=o.get(k,{})
        if not isinstance(m,dict) or len(m)>24:raise ValueError('初值最多设置 24 个节点')
        if any(n not in nodes or nodes[n]=='0' for n in m):raise ValueError('初始条件请选择非地有效节点')
        if m:lines.append(card+' '+' '.join('v('+nodes[n]+')='+fmt(val(m,n,0,-1000,1000)) for n in m))
    return lines
def base_deck(task,graph,cfg,transient=False,duration=.01):
    from solver import run
    t={k:v for k,v in task.items() if k not in ('bench_analysis','bench_lab','bench_results')}
    t.update(graph=graph,analysis='ac',start=10,stop=100,meters=[])
    # Validation requires an AC source even when only obtaining the topology. For OP/TRAN
    # a zero AC magnitude is valid. Patch only the deck-builder input; restore actual cards below.
    src=t.get('sources',[])
    hack= t.get('source_mode')=='replace' and src and not any(s.get('ac',{}).get('magnitude',0) for s in src)
    if hack:t['sources']=[dict(s,ac={'magnitude':1,'phase':0}) if i==0 else s for i,s in enumerate(src)]
    built=run(t,build_ac_only=True);lines=built['netlist'].splitlines()[:-2];nodes=built['nodes']
    if src and (transient or hack):
        from instrument_sources import build_sources
        pairs=set();drive=t.get('source_mode','add')=='add'
        if drive:pairs.add(frozenset((t['input'],t['ground'])))
        if t.get('supply'):pairs.add(frozenset((t['supply'],t['ground'])))
        placed=build_sources(src,nodes,'tran' if transient else 'ac',duration,pairs)
        for s in placed:
            pos=next(i for i,l in enumerate(lines) if l.split()[:1]==[s.name])
            lines[pos:pos+1]=s.deck(nodes).splitlines()
    return lines,nodes
def waveform(lines,task,cfg,f,end,kind):
    if not any(s.startswith('Vtest ') for s in lines):
        if kind in ('distortion','interactive') or cfg.get('imt'):raise ValueError('双音/交互需启用内置信号源；独立源仍可用于常规瞬态和傅里叶')
        return
    i=next(i for i,l in enumerate(lines) if l.startswith('Vtest '));_,pin,ref,*_=lines[i].split()
    amp=val(cfg,'amplitude',task.get('amplitude',1),0,1000);bias=val(cfg,'bias',task.get('bias',0),-1000,1000)
    if kind=='interactive':
        ev=cfg.get('events',[]);last=-1;pts=[]
        if not isinstance(ev,list) or len(ev)>40:raise ValueError('单次会话最多 40 个开关/幅值事件')
        old=amp;gate=True
        for item in ev:
            if not isinstance(item,dict):raise ValueError('事件格式错误')
            t=val(item,'time',0,0,end);lev=val(item,'amplitude',old,0,1000)
            if t<=last:raise ValueError('事件时间需严格递增')
            on=item.get('on',gate)
            if type(on)!=bool:raise ValueError('开关应为布尔值')
            pts.append((t,lev,on));old=lev;gate=on;last=t
        # Generated behavioral source supports continuous amplitude/phase at change boundaries;
        # the voltage-controlled switch is an actual circuit element in series with the source.
        def ctl(name,first,which):
            pp=[(0.,float(first))];prev=float(first)
            for row in pts:
                t=row[0];v=float(row[which]);edge=min(1e-9,1/f/1e5,(t-pp[-1][0])/2)
                if t<=0:pp=[(0.,v)]
                elif edge>0:pp.extend([(t-edge,prev),(t,v)])
                prev=v
            if len(pp)==1:return f'V{name} {name} 0 DC {pp[0][1]:g}'
            return f'V{name} {name} 0 PWL('+' '.join(fmt(t)+' '+fmt(v) for t,v in pp)+')'
        lines[i:i+1]=[ctl('camp',amp,1),ctl('cgate',1,2),f'Btest cdrive 0 V={{{bias:g}+V(camp)*sin({2*math.pi*f:.15g}*time)}}',
                         f'Scbench cdrive {pin} cgate 0 CSW','.model CSW SW(Ron=1m Roff=1e12 Vt=0.5 Vh=0.01)']
    elif kind=='distortion' and cfg.get('imt'):
        f2=val(cfg,'f2',1.1*f,.01,1e9)
        lines[i:i+1]=[f'Vtest {pin} ctone DC {bias:g} SIN({bias:g} {amp:g} {f:g})',f'Vtone ctone 0 SIN(0 {amp:g} {f2:g})']
    elif task.get('wave')=='pulse' and kind=='tran':
        t=1/f;lines[i]=f'Vtest {pin} 0 PULSE({bias-amp:g} {bias+amp:g} 0 {t/1000:g} {t/1000:g} {t*.499:g} {t:g})'
    else:lines[i]=f'Vtest {pin} 0 DC {bias:g} SIN({bias:g} {amp:g} {f:g})'
def harmonic(time,z,f,start,span,n=1024):
    # Rectangular, coherent window; interpolate nonuniform SPICE time steps before projection.
    re=im=0.
    for j in range(n):
        t=start+j*span/n;i=max(1,min(len(time)-1,bisect.bisect_left(time,t)))
        if time[i]==time[i-1]:y=z[i]
        else:y=z[i-1]+(z[i]-z[i-1])*(t-time[i-1])/(time[i]-time[i-1])
        a=2*math.pi*f*t;re+=y*math.cos(a);im-=y*math.sin(a)
    return complex(re,im)*(2/n)
def idx(n,limit=1200):
    return range(n) if n<=limit else [round(i*(n-1)/(limit-1)) for i in range(limit)]
def compute(task,graph,cfg,native):
    k=cfg.get('kind')
    if k not in KINDS:raise ValueError('未知分析类型')
    if k=='width':
        source=cfg.get('currentSource','manual');rmsnote='电流由用户输入。'
        if source=='branch':
            from solver import run
            t={key:v for key,v in task.items() if key not in ('bench_analysis','bench_lab','bench_results')}
            ident=cfg.get('branch');pin=integer(cfg,'pin',1,1,64)-1
            p=next((p for p in graph['parts'] if p['id']==ident),None)
            if not p or not 0<=pin<len(p['nets']):raise ValueError('请选择有效的支路和引脚')
            t.update(graph=graph,analysis='tran',meters=[dict(id='Cwidth',type='current',part=ident,pin=pin)])
            f=val(cfg,'frequency',task.get('hz',1000),.01,1e9)
            t.update(hz=f,cycles=10,tran_stop=10/f,tran_step=1/(200*f))
            ans=run(t);out=next((r for r in ans.get('meters',[]) if r.get('id')=='Cwidth'),None)
            if not out or not out['series']:raise ValueError('没有可用的支路瞬态电流')
            pts=out['series'];start=pts[-1][0]-1/f;tot=0.
            for a,b in zip(pts,pts[1:]):
                x,i=a;y,j=b
                if y<=start or y<=x:continue
                u=max(start,x);ii=i+(j-i)*(u-x)/(y-x);tot+=(y-u)*(ii*ii+ii*j+j*j)/3
            I=math.sqrt(max(0,tot*f))
            if not 1e-5<=I<=100:raise ValueError('该支路 RMS 电流不在经验估算范围 10 µA–100 A')
            rmsnote=f'实际支路 {p["ref"]} 引脚 {pin+1}；10 个参考周期末周期时间加权 RMS，前提为该时窗已稳定。'
        elif source=='manual':I=val(cfg,'amps',1,1e-5,100)
        else:raise ValueError('未知线宽参考电流')
        dt=val(cfg,'rise',10,1,100);um=val(cfg,'copper',35,5,210)
        layer=cfg.get('layer','external')
        if layer not in ('external','internal'):raise ValueError('选择内层或外层')
        # Classic IPC-2221 fit, I=k ΔT^0.44 A^0.725; A in mil². Estimate only.
        a=(I/((.048 if layer=='external' else .024)*dt**.44))**(1/.725);w=a/(um/25.4)*.0254
        return report(k,['电流 A','温升 °C','铜厚 µm','估算线宽 mm'],[[I,dt,um,w]],{'线宽 mm':w},rmsnote+'IPC-2221 经验估算。未计覆铜、环境散热、过孔或压降；应按板厂最小可制造线宽向上取值，并另做温升验证。')
    if k=='batch':
        jobs=cfg.get('jobs',['op','single','tf'])
        if not isinstance(jobs,list) or not 1<=len(jobs)<=8 or any(x not in BASIC+('tf','pz','noise','fourier','width') for x in jobs):raise ValueError('批次可选 1–8 个基础/信号分析')
        rows=[];details=[]
        for j in jobs:
            try:
                r=compute(task,graph,{**cfg,'kind':j},native);details.append(r);rows.append([j,'完成',len(r['samples']),r['samples'][0] if r['samples'] else None])
            except ValueError as e:rows.append([j,'失败',0,str(e)])
        r=report(k,['分析','状态','点数','首点 / 错误'],rows,{},'各项独立执行，失败项不当成零。');r['results']=details;return r
    if k=='diagnostic':
        rows=[['图纸连通性',str(x)] for x in graph.get('issues',[])]
        try:
            trial=compute(task,graph,{**cfg,'kind':'op'},native)
            rows.append(['直流工作点','收敛；返回 '+str(len(trial['samples']))+' 个节点/支路读数'])
        except ValueError as e:
            rows.append(['直流工作点',str(e)])
            rows.append(['建议','确认参考地、浮空支路、理想电压源并联、半导体引脚/偏置；先修拓扑，再调整容差。'])
        if any(p.get('kind') in ('U','M') for p in graph['parts']):rows.append(['模型适用性','教学模型不代表供应商的噪声、极限或温度特性。'])
        return report(k,['检查','观测 / 建议'],rows)
    f=val(cfg,'frequency',task.get('hz',1000),.01,1e9)
    temp=val(cfg.get('options',{}),'temp',27,-100,200)
    low=val(cfg,'start',task.get('start',10),1e-6,1e12);high=val(cfg,'stop',task.get('stop',100000),1e-6,1e12)
    transient=k in ('tran','interactive','fourier','distortion')
    end=val(cfg,'duration',min(2000,5/f),1e-12,2000) if transient else .01
    harm=integer(cfg,'harmonics',8,2,30) if k in ('distortion','fourier') else 2
    window=1/f;fast=f*harm
    if k in ('fourier','distortion'):
        if k=='distortion' and cfg.get('imt'):
            from fractions import Fraction
            f2=val(cfg,'f2',1.1*f,.01,1e9);ratio=Fraction(f2/f).limit_denominator(30)
            if not math.isclose(float(ratio),f2/f,rel_tol=1e-8) or f2<=f or f2>=2*f or ratio.numerator>60:
                raise ValueError('互调需相干双音：f1 < f2 < 2f1，频率比可化为分母≤30、分子≤60 的整数比，例如 1000 / 1100 Hz')
            window=ratio.denominator/f;fast=max(2*f2-f,f2)
            if any(math.isclose(abs(a),b,rel_tol=1e-8) for a in (2*f-f2,2*f2-f) for b in (f,f2)):raise ValueError('互调频率发生重叠')
        end=window*(integer(cfg,'settle',8,1,40)+1)
        if end>2000:raise ValueError('时窗超出 2000 秒')
    lines,nodes=base_deck(task,graph,cfg,transient,end)
    nin,nout=nodes[task['input']],nodes[task['output']]
    opt=settings(cfg,nodes)
    logic=k=='interactive' and cfg.get('gate','off')!='off'
    if logic:
        gate=cfg.get('gate');a=cfg.get('gateA',task['input']);b=cfg.get('gateB',task['output']);q=cfg.get('gateOut','')
        if gate not in ('NOT','AND','OR','XOR') or a not in nodes or b not in nodes or q and (q not in nodes or nodes[q]=='0'):
            raise ValueError('请选择有效逻辑门和接口节点')
        thr=val(cfg,'threshold',1.65,-1000,1000)
        w=lambda n:'0' if nodes[n]=='0' else 'V('+nodes[n]+')'
        # Real analog-to-logic-to-analog bridge solved in the same native transient.
        level=lambda n:f'(0.5+0.5*tanh(({w(n)}-{fmt(thr)})/0.001))'
        aa,bb=level(a),level(b)
        expr={'NOT':'1-'+aa,'AND':aa+'*'+bb,'OR':'max('+aa+','+bb+')','XOR':'abs('+aa+'-'+bb+')'}[gate]
        lines.append('Bcgateout cq 0 V={3.3*('+expr+')}')
        if q:lines.append(f'Rcgateout cq {nodes[q]} 1000')
    if transient:waveform(lines,task,cfg,f,end,k)
    def sim(cmd,prefix,sel=None,deck=None,tt=None):
        net=[*(lines if deck is None else deck),*opt,'.temp '+fmt(temp if tt is None else tt),cmd,'.end']
        return native.run(net,prefix,sel),net
    def signal(vec):return [z.real for z in vec]
    def need_src():
        if not any(l.startswith('Vtest ') for l in lines):raise ValueError('此分析以 Vtest 为参考；请切回“保留内置输入激励”')
        # Transfer gain and NF must be from one independent AC excitation, not a sum.
        if k in ('single','ac','param','nested','monte','worst','sensitivity','temperature','custom') and any(re.search(r'\bAC\s+[^0 ]',l,re.I) for l in lines if re.match(r'^[VI]inst\d+\s',l,re.I)):
            raise ValueError('计算传递增益只允许一个 AC 激励；把其它源 AC 幅值设为 0')
    if k=='op':
        qs=[(p['ref']+'.'+name.upper(),f'@q{i+1}[{name}]') for i,p in enumerate(graph['parts']) if p['kind']=='Q' for name in ('ic','ib')]
        ms=[(p['ref']+'.ID',f'@m{i+1}[id]') for i,p in enumerate(graph['parts']) if p['kind']=='M']
        extras=qs+ms
        alt=lines+(['.save all '+' '.join(v for _,v in extras)] if extras else [])
        vv,net=sim('.op','op',deck=alt)
        rows=[[name,0 if sid=='0' else vv[sid][0].real,'V'] for name,sid in nodes.items()]
        rows += [[name,v[0].real,'A'] for name,v in vv.items() if name.endswith('#branch') and '.' not in name]
        rows += [[name,vv[key][0].real,'A'] for name,key in extras if key in vv]
        return report(k,['节点 / 支路','直流值','单位'],rows,{},'节点相对参考地；源支路电流按流入正端为正。',net)
    if k=='dc':
        need_src();a=val(cfg,'dc_start',task.get('dc_start',0),-1000,1000);b=val(cfg,'dc_stop',task.get('dc_stop',5),-1000,1000)
        if a==b:raise ValueError('扫描端点不能相等')
        n=integer(cfg,'points',101,2,1001);vv,net=sim(f'.dc Vtest {a:g} {b:g} {fmt((b-a)/(n-1))}','dc',{'v-sweep',nout})
        return report(k,['输入 V','输出 V'],[[x.real,z.real] for x,z in zip(vv['v-sweep'],vv[nout])],net=net)
    if k in ('ac','single','custom'):
        if k=='single':cmd=f'.ac lin 1 {fmt(f)} {fmt(f)}'
        else:
            if high<=low:raise ValueError('终止频率必须高于起始频率')
            nd=integer(cfg,'points',40,2,100);cmd=f'.ac dec {nd} {fmt(low)} {fmt(high)}'
        # Use measured Vout/Vin including multiple sources; label it a total voltage ratio.
        vv,net=sim(cmd,'ac',{'frequency',nin,nout});rows=[]
        expr=expression(cfg.get('expression','db(gain)')) if k=='custom' else None
        for x,i,o in zip(vv['frequency'],vv[nin],vv[nout]):
            if abs(i)<1e-18:raise ValueError('输入节点小信号电压为零，幅相比值未定义。请检查 AC 激励/接地。')
            z=o/i;phase=math.degrees(cmath.phase(z))
            rows.append([x.real,expr(dict(f=x.real,gain=abs(z),vin=abs(i),vout=abs(o),phase=phase))] if expr else [x.real,abs(z),db(z),phase])
        return report(k,['频率 Hz','计算值'] if expr else ['频率 Hz','|Vout/Vin|','增益 dB','相位 °'],rows,{},'总节点电压比 Vout/Vin（多激励同时打开时不等同于单源传函）。',net)
    if transient:
        userstep=cfg.get('options',{}).get('step')
        step=val({'x':userstep},'x',0,1e-15,end) if userstep is not None else min(end/400,1/(max(fast,1)*40))
        if k in ('fourier','distortion'):step=min(step,1/(max(fast,1)*40))
        if end/step>30000:raise ValueError('超过 30000 个瞬态步长，请缩短时窗或减少谐波/稳定周期')
        uic=' uic' if cfg.get('options',{}).get('uic') is True else ''
        vv,net=sim(f'.tran {fmt(step)} {fmt(end)} 0 {fmt(step)}'+uic,'tran',{'time',nin,nout}|({'cq'} if logic else set()))
        t=signal(vv['time']);y=signal(vv[nout]);inp=signal(vv[nin])
        if not t or t[-1]<end*.999999:raise ValueError('瞬态未算至设定终点')
        if k in ('tran','interactive'):
            out=[[t[j],inp[j],y[j]]+([vv['cq'][j].real] if logic else []) for j in idx(len(t))]
            return report(k,['时间 s','输入 V','输出 V']+(['逻辑门 Q / V'] if logic else []),out,{'终点 s':t[-1],'末点输出 V':y[-1],'求解点':len(t)},'有界原生瞬态；交互时从零重放开关/幅值历史以保留储能。逻辑桥为同一步求解的阈值行为门（标称 0/3.3 V，阈值附近 1 mV 平滑，可经 1 kΩ 回驱），不是含竞争、时延的数字事件引擎。',net)
        at=lambda freq:harmonic(t,y,freq,end-window,window,2048)
        if k=='distortion' and cfg.get('imt'):
            fs=[f,f2,2*f-f2,2*f2-f];v=[abs(at(h)) for h in fs]
            if min(v[:2])<1e-12:raise ValueError('双音输出低于可归一化门限')
            return report(k,['分量','频率 Hz','峰值 V','对相邻基音 dBc'],[[l,h,a,db(a/v[j%2])] for j,(l,h,a) in enumerate(zip(['f1','f2','2f1−f2','2f2−f1'],fs,v))],{},'每音同峰值；最后一个公周期相干测量 IM3。纯线性电路的小残量可能是数值误差。',net)
        zz=[at(n*f) for n in range(1,harm+1)];fund=abs(zz[0])
        if fund<1e-12:raise ValueError('基波太小，THD 无法归一化')
        thd=100*math.sqrt(sum(abs(v)**2 for v in zz[1:]))/fund
        return report(k,['阶次','频率 Hz','峰值 V','相位 °','相对基波 dBc'],[[j,j*f,abs(v),math.degrees(cmath.phase(v)),db(abs(v)/fund)] for j,v in enumerate(zz,1)],{'THD %':thd},'原生瞬态末整周期重采样/傅里叶投影；THD 不含噪声。非周期波形及未稳定状态不能当作稳态失真。',net)
    if k in ('noise','nf'):
        need_src()
        if high<=low:raise ValueError('终止频率必须高于起始频率')
        alt=list(lines);refR=val(cfg,'rs',50,.001,1e9)
        if k=='nf':
            i=next(i for i,l in enumerate(alt) if l.startswith('Vtest '));v=alt[i].split();pin=v[1];v[1]='csrc';alt[i]=' '.join(v);alt.insert(i+1,f'Rcref csrc {pin} {fmt(refR)} dtemp={fmt(16.85-temp)}')
        vv,net=sim(f'.noise v({nout}) Vtest dec 24 {fmt(low)} {fmt(high)}','noise',{'frequency','onoise_spectrum','inoise_spectrum','onoise_total','inoise_total'},alt)
        a=vv.get('onoise_spectrum',[]);b=vv.get('inoise_spectrum',[]);freq=vv.get('frequency',[])
        if len(freq)!=len(a) or len(a)!=len(b) or not len(a):raise ValueError('未取得完整噪声谱')
        if k=='nf':
            rows=[[x.real,10*math.log10(abs(i)**2/(4*1.380649e-23*290*refR)) if abs(i)>0 else None] for x,i in zip(freq,b)]
            return report(k,['频率 Hz','噪声系数 NF dB'],rows,{'源阻 Ω':refR,'参考温度 K':290},'在内置理想电压源与输入间串入 290 K 有噪声源阻；F=输入等效总噪声功率谱 / (4kT₀Rs)。非完整噪声模型可能低估。',net)
        return report(k,['频率 Hz','输出 V/√Hz','输入等效 V/√Hz'],[[x.real,abs(o),abs(i)] for x,o,i in zip(freq,a,b)],{n:vv[v][0].real for n,v in [('输出积分噪声 Vrms','onoise_total'),('输入积分噪声 Vrms','inoise_total')] if v in vv},'ngspice 器件小信号噪声；无噪声模型的行为器件不会凭空贡献噪声。',net)
    if k in ('pz','tf'):
        need_src()
        if k=='tf':
            vv,net=sim(f'.tf v({nout}) Vtest','tf');return report(k,['量','值','单位'],[[n,z[0].real,'V/V' if 'transfer' in n else 'Ω'] for n,z in vv.items()],{},'偏置点线性化的直流小信号增益、输入电阻和输出电阻。',net)
        if nin==nout:raise ValueError('极点零点需不同输入、输出端口')
        # Preserve DC bias, including input loading, while exposing an independent AC
        # PZ port. Vtest supplies the original DC bias; E adds the ideal test voltage.
        alt=list(lines);i=next(i for i,l in enumerate(alt) if l.startswith('Vtest '))
        card=alt[i].split();card=card[:card.index('AC')] if 'AC' in card else card;card[1]='cbias'
        alt[i:i+1]=[' '.join(card),f'Ecpz {nin} cbias cpzin 0 1','Rcpz cpzin 0 1e12']
        vv,net=sim(f'.pz cpzin 0 {nout} 0 vol pz','pz',deck=alt)
        rows=[[key,v.real,v.imag,abs(v)/(2*math.pi)] for key,z in vv.items() if re.match(r'(pole|zero)',key) for v in z]
        return report(k,['根','实部 rad/s','虚部 rad/s','|s| / 2π Hz'],rows,{},'有限小信号极点/零点。数值法不保证找到全部根；不将缺失结果解释为稳定性证明。',net)
    return ensemble(k,task,graph,cfg,lines,nodes,nin,nout,f,temp,sim)
def expression(source):
    if not isinstance(source,str) or len(source)>160:raise ValueError('表达式最长 160 字符')
    try:tree=ast.parse(source,mode='eval')
    except (SyntaxError,RecursionError):raise ValueError('表达式语法有误')
    if len(list(ast.walk(tree)))>60:raise ValueError('表达式过于复杂')
    ops={ast.Add:lambda x,y:x+y,ast.Sub:lambda x,y:x-y,ast.Mult:lambda x,y:x*y,ast.Div:lambda x,y:x/y}
    funcs={'abs':abs,'db':db,'sqrt':math.sqrt,'log10':math.log10}
    def calc(n,d):
        if isinstance(n,ast.Name) and n.id in d:return d[n.id]
        if isinstance(n,ast.Constant) and type(n.value) in (float,int) and abs(n.value)<=1e12:return float(n.value)
        if isinstance(n,ast.BinOp) and type(n.op) in ops:return ops[type(n.op)](calc(n.left,d),calc(n.right,d))
        if isinstance(n,ast.UnaryOp) and type(n.op) in (ast.UAdd,ast.USub):return (1 if isinstance(n.op,ast.UAdd) else -1)*calc(n.operand,d)
        if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id in funcs and len(n.args)==1 and not n.keywords:return funcs[n.func.id](calc(n.args[0],d))
        raise ValueError('只接受 f、gain、phase、vin、vout 和四则运算、abs/db/sqrt/log10')
    def result(d):
        try:
            x=calc(tree.body,d)
            if not math.isfinite(x):raise ValueError('结果不是有限数')
            return x
        except (ZeroDivisionError,OverflowError):raise ValueError('表达式在此频率处无定义')
    return result
def axis(lo,hi,n):return [lo+(hi-lo)*i/(n-1) for i in range(n)]
def ensemble(k,task,graph,cfg,lines,nodes,nin,nout,f,temp,sim):
    parts={};names={}
    for i,p in enumerate(graph['parts']):
        if p['kind'] not in ('R','C','L'):continue
        key=p['id'];dev=p['kind']+str(i+1)
        row=next((j for j,l in enumerate(lines) if l.split()[:1]==[dev]),None)
        if row is not None:
            sp=lines[row].split();parts[key]=(row,float(sp[3]));names[key]=p['ref']
    # The explicit model override is limited to a whitelisted numeric scalar on a
    # validated existing device card. Shared model edits apply to every instance.
    modelref=cfg.get('model_part','') if k=='param' else ''
    model_target=None
    if modelref:
        part=next(((ii,p) for ii,p in enumerate(graph['parts'],1) if p['id']==modelref and p['kind'] in ('D','Q','M')),None)
        if not part:raise ValueError('请选择带数值模型卡的二极管、BJT 或 MOS')
        ii,p=part;value=str(cfg.get('model_param','')).upper()
        allow={'D':('IS','N','RS','CJO','TT','BV'),'Q':('IS','BF','BR','VAF','CJE','CJC','TF'),'M':('VTO','KP','LAMBDA','GAMMA','PHI','IS')}
        if value not in allow[p['kind']]:raise ValueError(p['ref']+' 可选模型参数：'+', '.join(allow[p['kind']]))
        device=next((x.split() for x in lines if x.split()[:1]==[p['kind']+str(ii)]),[])
        model=device[{'D':3,'Q':4,'M':5}[p['kind']]]
        pos=next((j for j,line in enumerate(lines) if line.lower().split()[:2]==['.model',model.lower()]),None)
        if pos is None:raise ValueError('该器件没有可修改的原生模型卡')
        pattern=r'(?<![a-z0-9_])('+value+r'\s*=\s*)([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)(meg|mil|[tgkmunpf])?(?![\w.])'
        matches=[]
        for j in range(pos,len(lines)):
            if j>pos and not lines[j].lstrip().startswith('+'):break
            m=re.search(pattern,lines[j],re.I)
            if m:matches.append((j,m))
        if len(matches)!=1:raise ValueError('模型卡未明确给出单个数值 '+value+'，不能假设默认值')
        j,m=matches[0];scale={'t':1e12,'g':1e9,'meg':1e6,'k':1e3,'mil':25.4e-6,'m':1e-3,'u':1e-6,'n':1e-9,'p':1e-12,'f':1e-15,'':1}[(m.group(3) or '').lower()]
        nom=float(m.group(2))*scale
        if nom==0:raise ValueError('零标称模型参数不能用倍率扫')
        key='active-model';parts[key]=(j,nom);names[key]=p['value']+'.'+value;model_target=(key,m.start(2),m.end())
    def metric(items=(),tt=temp):
        new=list(lines)
        for key,mult in items:
            row,nom=parts[key]
            if model_target and key==model_target[0]:
                _,start,stop=model_target;new[row]=new[row][:start]+fmt(nom*mult)+new[row][stop:]
            else:
                split=new[row].split();split[3]=fmt(nom*mult);new[row]=' '.join(split)
        vv,_=sim(f'.ac lin 1 {fmt(f)} {fmt(f)}','ac',{nin,nout},new,tt)
        if abs(vv[nin][0])<1e-18:raise ValueError('输入 AC 电压为 0，不能归一化')
        return abs(vv[nout][0]/vv[nin][0])
    if k=='temperature':
        low=val(cfg,'temp_start',0,-100,200);high=val(cfg,'temp_stop',85,-100,200)
        if low==high:raise ValueError('请选择不同的温度端点')
        rows=[[tt,metric(tt=tt)] for tt in axis(low,high,integer(cfg,'points',7,2,24))]
        return report(k,['温度 °C','|Vout/Vin|'],rows,{'测试频率 Hz':f},'原生 .temp；无温度系数的理想 R/C 可能完全不变，未人为加入漂移。')
    selected=['active-model'] if model_target else cfg.get('parts')
    if selected is None:selected=list(parts)[:2 if k=='nested' else 4 if k in ('monte','worst','sensitivity') else 1]
    if not isinstance(selected,list) or not 1<=len(selected)<=6 or any(not isinstance(x,str) or x not in parts for x in selected) or len(set(selected))!=len(selected):
        raise ValueError('请选 1–6 个不同的可调 R/C/L 元件')
    tolerance=val(cfg,'tolerance',5,.001,90)/100;rows=[];cols=[];note=''
    if k in ('param','nested'):
        count=1 if k=='param' else 2
        if len(selected)!=count:raise ValueError('本分析需恰好选择 '+str(count)+' 个元件')
        lo=val(cfg,'factor_start',.8,.001,1000);hi=val(cfg,'factor_stop',1.2,.001,1000)
        if lo==hi:raise ValueError('倍率起止值不能相等')
        n=integer(cfg,'points',4 if k=='nested' else 7,2,6 if k=='nested' else 32)
        vals=axis(lo,hi,n);second=axis(val(cfg,'factor2_start',lo,.001,1000),val(cfg,'factor2_stop',hi,.001,1000),n) if count==2 else None
        for tup in itertools.product(vals,*([second] if second else [])):
            rows.append([*[parts[key][1]*x for key,x in zip(selected,tup)],metric(zip(selected,tup))])
        cols=[names[x]+' (SI)' for x in selected]+['|Vout/Vin|'];note='元件值列使用 Ω / F / H；扫描范围以当前元件值的倍率定义。'
    elif k in ('monte','worst'):
        seed=integer(cfg,'seed',42,0,4294967295);rng=random.Random(seed)
        if k=='monte':runs=([rng.uniform(1-tolerance,1+tolerance) for _ in selected] for _ in range(integer(cfg,'samples',16,2,64)))
        else:runs=itertools.product([1-tolerance,1+tolerance],repeat=len(selected))
        for j,tup in enumerate(runs,1):
            rows.append([j,*[parts[key][1]*x for key,x in zip(selected,tup)],metric(zip(selected,tup))])
        cols=['序号']+[names[x]+' (SI)' for x in selected]+['|Vout/Vin|']
        note='以固定种子从每个元件独立、均匀分布抽样。' if k=='monte' else '穷举所选元件全部容差角，非单调响应的内部极值可能不在角点。'
    elif k=='sensitivity':
        nom=metric();step=val(cfg,'delta',.1,.001,10)/100
        for x in selected:
            a=metric([(x,1-step)]);b=metric([(x,1+step)]);grad=(b-a)/(2*step*parts[x][1])
            rows.append([names[x],parts[x][1],grad,grad*parts[x][1]/nom if nom else None])
        rows.sort(key=lambda r:-abs(r[-1] or 0));cols=['元件','标称值 (SI)','d|H|/dx','归一化灵敏度'];note='中心差分估计，按归一化灵敏度绝对值排序。'
    else:raise ValueError('未知参数分析')
    if model_target:note='扫描 '+names['active-model']+' 的原生模型参数；所有引用该模型的元件一起变化，单位沿用 SPICE 模型卡。'
    stats={'测试频率 Hz':f}
    if k!='sensitivity':
        vs=[r[-1] for r in rows];stats.update({'最小值':min(vs),'最大值':max(vs),'均值':statistics.fmean(vs)})
    return report(k,cols,rows,stats,note)
def run_analysis(task,graph):
    cfg=task.get('bench_analysis')
    if not isinstance(cfg,dict):raise ValueError('分析设置应为对象')
    opts=cfg.get('options',{})
    if not isinstance(opts,dict):raise ValueError('求解设置应为对象')
    if cfg.get('kind')=='width':return compute(task,graph,cfg,None)
    result=compute(task,graph,cfg,Native())
    add_traces(result)
    return result
def add_traces(r):
    """Stable hand-off to D grapher; mixed-unit tables and distributions stay labeled."""
    k=r['kind'];rows=r['samples'];cols=r['columns']
    spec={'ac':('frequency_Hz',[(1,'V/V'),(2,'dB'),(3,'°')]),'single':('frequency_Hz',[(1,'V/V'),(2,'dB'),(3,'°')]),
      'dc':('drive_V',[(1,'V')]),'tran':('time_s',[(1,'V'),(2,'V')]),'interactive':('time_s',[(i,'V') for i in range(1,len(cols))]),
      'noise':('frequency_Hz',[(1,'V/√Hz'),(2,'V/√Hz')]),'nf':('frequency_Hz',[(1,'dB')]),
      'custom':('frequency_Hz',[(1,'表达式')]),'temperature':('temperature_C',[(1,'V/V')]),
      'param':('parameter',[(1,'V/V')]),'monte':('run',[(len(cols)-1,'V/V')]),'worst':('run',[(len(cols)-1,'V/V')])}
    if k in ('fourier','distortion') and cols[0]=='阶次':spec[k]=('harmonic',[(2,'V'),(4,'dBc')])
    traces=[]
    if k in spec:
        ax,yy=spec[k]
        for j,u in yy:traces.append(dict(name=cols[j],unit=u,axis=ax,points=[[v[0],v[j]] for v in rows if isinstance(v[j],(int,float))]))
    if k=='nested':
        for x in sorted(set(v[0] for v in rows)):
            traces.append(dict(name=cols[0]+'='+fmt(x),unit='V/V',axis='parameter',points=[[v[1],v[2]] for v in rows if v[0]==x]))
    if k=='distortion' and cols[0]=='分量':
        traces=[dict(name='IM3 频谱',unit='V',axis='frequency_Hz',points=sorted([[v[1],v[2]] for v in rows]))]
    if traces:r['d_traces']=traces
    for child in r.get('results',[]):add_traces(child)

