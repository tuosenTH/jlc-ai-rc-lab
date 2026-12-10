"""D workbench: transient copy faults/rating checks and fixed-topology SPICE design tools."""
import copy
import math
from bisect import bisect_left

def bounded(obj, key, default, lo, hi):
    v=float(obj.get(key,default))
    if not math.isfinite(v) or not lo<=v<=hi: raise ValueError(f'{key} 超出范围 [{lo:g}, {hi:g}]')
    return v

def fmt(x): return format(x,'.12g')

def simulated_fault(task, options):
    import solver
    graph=copy.deepcopy(task['graph'])
    clean={k:v for k,v in task.items() if k!='bench_d'}
    clean['graph']=graph
    if graph.get('issues'):raise ValueError('请先处理电路的导入问题')
    part=next((p for p in graph['parts'] if p['id']==options.get('part')),None)
    if not part or part['kind'] not in ('R','C','D','Q','M','U'):raise ValueError('请选择受支持的 R/C/D/Q/M/U 元件')
    pins=part['nets'];a=options.get('a',0);b=options.get('b',1)
    if type(a)!=int or type(b)!=int or not 0<=a<len(pins) or not 0<=b<len(pins) or a==b or pins[a]==pins[b]:
        raise ValueError('请选择两个不同且不在同一网络的引脚')
    net_a,net_b=pins[a],pins[b]; fault=options.get('fault','normal')
    if fault not in ('normal','open','short','leak'):raise ValueError('不支持的故障类型')
    if fault=='open' and part['kind']=='U' and a in (2,3):raise ValueError('教学运放的供电引脚不能开路；其宏模型需要明确电源')
    def unique(base, occupied):
        while base in occupied: base+='_'
        return base
    ref=unique('DTEST_R',set(x['id'] for x in graph['parts'])|set(clean.get('values',{})))
    if fault!='normal':
        if fault=='open':
            new=unique('__D_OPEN__',set(graph['nets']))
            graph['nets'].append(new);pins[a]=new;left,right,res=net_a,new,1e12
        else:
            left,right=net_a,net_b
            res=1e-3 if fault=='short' else bounded(options,'leak_ohm',10000,1,1e12)
        graph['parts'].append(dict(id=ref,ref=ref,kind='R',value=fmt(res),nets=[left,right]))
    # Pin-pair V is across the physical device after injection; I flows INTO its pin A.
    clean['meters']=[dict(id='DVM',type='voltage',plus=pins[a],minus=pins[b]),dict(id='DAM',type='current',part=part['id'],pin=a)]
    if fault in ('short','leak'):clean['meters'].append(dict(id='DBRIDGE',type='current',part=ref,pin=0))
    r=solver.run(clean)
    vs,amps=(m['series'] for m in r['meters'][:2])
    peak=lambda seq:max(abs(v) for v in seq)
    peaks={'V':peak([p[1] for p in vs]),'A':peak([p[1] for p in amps])}
    axis=r['meters'][0]['axis']
    if part['kind'] in ('R','C','D') and axis in ('drive_V','time_s'):
        peaks['W']=peak([x[1]*y[1] for x,y in zip(vs,amps)])
    checks=[]
    for unit,key in [('V','max_v'),('A','max_a'),('W','max_w')]:
        if options.get(key) in (None,''):continue
        lim=bounded(options,key,1,1e-15,1e15)
        val=peaks.get(unit)
        checks.append(dict(unit=unit,limit=lim,peak=val,status='无法判定' if val is None or axis=='frequency_Hz' else '超限' if val>lim else '本次采样未超限'))
    r['d_report']=dict(fault=fault,part=part['ref'],pins=[a,b],axis=axis,peaks=peaks,checks=checks,
        note='电压是故障后元件引脚 A−B；电流流入 A，短路/漏电支路另计。额定值由用户输入，仅比较采样峰值；不是热、脉冲或安全工作区认证。交流小信号不推断实际应力。')
    return r

def wizard(opts):
    from solver import solve_deck
    family=opts.get('family');pg=opts.get('params',{})
    if not isinstance(pg,dict): raise ValueError('参数格式无效')
    n=lambda key,val,lo,hi:bounded(pg,key,val,lo,hi)
    theory={};notes='';top=[];measure=[];axis='frequency_Hz';unit='dB';ac=True;target=None
    if family=='opamp':
        gain=n('gain',5,1.01,100);gbw=n('gbw',1e6,1e3,1e8)
        rg=10000;rf=rg*(gain-1)
        # Voltage feedback, A0 1e5, single dominant pole, no output limiting.
        top=['Vin in 0 AC 1','Eol raw 0 in fb 100000','Rdom raw dom 1000',f'Cdom dom 0 {fmt(1/(2*math.pi*1000*gbw/1e5))}','Ebuf out 0 dom 0 1',f'Rf out fb {fmt(rf)}',f'Rg fb 0 {fmt(rg)}']
        target=gbw/gain;theory={'闭环低频增益 V/V':gain,'Rf Ω':rf,'Rg Ω':rg,'近似带宽 Hz':target};notes='有限开环增益、单主极点；未包含电源轨、压摆率、噪声或输出限流。'
        measure=[('out','输出增益')]
    elif family=='filter':
        fc=n('freq',1000,1,1e7);cap=n('cap',1e-8,1e-12,1e-3);r=1/(2*math.pi*fc*cap);k=3-math.sqrt(2)
        top=['Vin in 0 AC 1',f'R1 in mid {fmt(r)}',f'R2 mid vp {fmt(r)}',f'C1 mid out {fmt(cap)}',f'C2 vp 0 {fmt(cap)}',f'Ebuf out 0 vp 0 {fmt(k)}']
        theory={'截止频率 Hz':fc,'R1 = R2 Ω':r,'C1 = C2 F':cap,'理想有源级增益 V/V':k,'Q':1/math.sqrt(2)}
        notes='二阶 Sallen–Key 巴特沃斯低通；理想增益单元，无容差、压摆率及 GBW 限制。';target=fc;measure=[('out','滤波器增益')]
    elif family=='555':
        f=n('freq',1000,1,100000);d=n('duty',60,52,90)/100;cap=n('cap',1e-8,1e-12,1e-3)
        total=1/(math.log(2)*f*cap);ra=total*(2*d-1);rb=total*(1-d)
        if min(ra,rb)<100 or max(ra,rb)>1e8:raise ValueError('该电容与目标频率组合使电阻超出教学模型范围 100 Ω–100 MΩ，请改电容')
        v=5;top=['Vcc vcc 0 5',f'RA vcc dis {fmt(ra)}',f'RB dis timing {fmt(rb)}',f'Ct timing 0 {fmt(cap)} IC=0','Sdis dis 0 timing 0 timer','Sout out 0 timing 0 timer','Rpull vcc out 1000','.model timer SW(Ron=1 Roff=1e12 Vt=2.5 Vh=0.833333333333)']
        theory={'振荡频率 Hz':f,'高电平占空比 %':d*100,'RA Ω':ra,'RB Ω':rb,'C F':cap}
        notes='555 无稳态：用 1/3、2/3 VCC 阈值和滞回开关模拟充放电；非 NE555 厂商宏模型。忽略传播延时和饱和压降。'
        ac=False;axis='time_s';unit='V';measure=[('out','方波输出'),('timing','定时电容')];analysis=f'.tran {fmt(1/(400*f))} {fmt(6/f)} 0 {fmt(1/(400*f))} uic'
    elif family=='ce':
        v=n('vcc',12,5,30);ic=n('ic',.001,.00005,.02);beta=n('beta',150,50,500)
        ve=v*.12;vc=v*.55;rc=(v-vc)/ic;re=ve/(ic*(1+1/beta));vb=ve+.67;ib=ic/beta;r2=vb/(10*ib);r1=(v-vb)/(11*ib)
        top=[f'Vcc vcc 0 {fmt(v)}','Vin in 0 AC 1','Cin in base 1u',f'R1 vcc base {fmt(r1)}',f'R2 base 0 {fmt(r2)}',f'Rc vcc out {fmt(rc)}',f'Re emit 0 {fmt(re)}','Q1 out base emit gen',f'.model gen NPN(IS=1e-14 BF={fmt(beta)} VAF=100 CJE=15p CJC=4p TF=0.4n)']
        theory={'Rc Ω':rc,'Re Ω':re,'偏置 R1 Ω':r1,'偏置 R2 Ω':r2,'目标 Ic A':ic,'中频增益估算 V/V':-rc/(re+.02585/ic)};target=1000
        notes='通用 NPN，假设 VBE≈0.67 V；Re 未旁路，无外接负载。中频算式不含 Early 效应。';measure=[('out','集电极增益')]
    elif family=='buck':
        vin=n('vin',12,3,48);vout=n('vout',5,.2,40);f=n('freq',100000,1000,1e6);load=n('load',10,1,500)
        if not .08<=vout/vin<=.9:raise ValueError('目标输出需为输入的 8%–90%')
        d=vout/vin;i=vout/load;l=(vin-vout)*d/(.3*i*f);cap=.3*i/(8*f*.01*vout);T=1/f
        # Forced complementary switches with delayed nonoverlap; diode permits dead-time current.
        top=[f'Vsrc vcc 0 {fmt(vin)}',f'Vgate g 0 PULSE(0 5 0 {fmt(T*.001)} {fmt(T*.001)} {fmt(T*d-T*.001)} {fmt(T)})','Shi vcc sw g 0 power','Dfree 0 sw body','.model power SW(Ron=0.03 Roff=1e9 Vt=2.5 Vh=0.1)','.model body D(Is=10u N=1 Rs=0.03)',f'L1 sw out {fmt(l)} IC={fmt(i)}',f'Cout out 0 {fmt(cap)} IC={fmt(vout)}',f'Rload out 0 {fmt(load)}']
        theory={'理想 D %':d*100,'L H':l,'C F':cap,'理想输出 V':vout,'目标负载电流 A':i}
        notes='开环异步 Buck，带续流二极管；使用理想初态缩短运行，末周期不等于已达到稳态。没有反馈补偿、器件热、EMI 或 PCB 寄生建模。';ac=False;axis='time_s';unit='V';measure=[('out','输出'),('sw','开关节点')];analysis=f'.tran {fmt(T/100)} {fmt(40*T)} 0 {fmt(T/100)} uic'
    elif family=='rf':
        rs=n('rs',50,1,1000);rl=n('rl',200,2,10000);f=n('freq',10e6,1000,3e9)
        if rl<=rs:raise ValueError('此低通 L 匹配拓扑要求 RL > RS')
        q=math.sqrt(rl/rs-1);L=q*rs/(2*math.pi*f);C=q/(2*math.pi*f*rl)
        top=['Vin src 0 AC 1',f'Rs src port {fmt(rs)}',f'L1 port out {fmt(L)}',f'C1 out 0 {fmt(C)}',f'Rl out 0 {fmt(rl)}'];target=f
        theory={'匹配频率 Hz':f,'串联 L H':L,'并联 C F':C,'加载 Q':q};notes='集总、实数阻抗的窄带 L 匹配；不是电磁场、天线或传输线求解。';measure=[('port','输入端传输'),('out','负载端传输')]
    elif family=='diode':
        iss=n('isat',1e-9,1e-16,1e-4);ideality=n('n',1.5,1,2.5);rs=n('rs',1,0,100)
        top=['Vin in 0 0','D1 in 0 fitted',f'.model fitted D(Is={fmt(iss)} N={fmt(ideality)} Rs={fmt(rs)})'];theory={'Is A':iss,'N':ideality,'Rs Ω':rs};notes='二极管参数建模桥：给定 Is/N/Rs，计算静态正向 I–V，不代表供应商认证、反向击穿或温漂实测。';ac=False;axis='drive_V';unit='A';measure=[('vin#branch','二极管电流')];analysis='.dc Vin 0 0.8 0.002'
    else:raise ValueError('未知向导')
    if ac:
        analysis=f'.ac dec 60 {fmt(target/1000)} {fmt(target*1000)}'
    lines=['RC Lab fixed template '+family,*top,analysis,'.end']
    xvar={'frequency_Hz':'frequency','time_s':'time','drive_V':'v-sweep'}[axis]
    vec,_=solve_deck(lines,{xvar,*[v for v,_ in measure]});xs=[v.real for v in vec[xvar]]
    ys=[[20*math.log10(max(abs(y),1e-30)) if ac else -y.real if family=='diode' else y.real for y in vec[var]] for var,_ in measure]
    if len(xs)<2 or any(len(col)!=len(xs) for col in ys) or not all(math.isfinite(v) for col in [xs,*ys] for v in col):
        raise ValueError('模板未得到完整的有限数值')
    actual={}
    if ac:
        i=min(range(len(xs)),key=lambda j:abs(math.log(xs[j]/target)))
        actual={'实算标记频率 Hz':xs[i], '该频点输出 dB':ys[-1][i]}
        if family=='rf':
            vp=vec['port'][i];gamma=2*vp-1;actual['标记频点 |Γ|']=abs(gamma)
    elif family=='555':
        crossings=[xs[j] for j in range(1,len(xs)) if ys[0][j-1]<2.5<=ys[0][j]]
        falls=[xs[j] for j in range(1,len(xs)) if ys[0][j-1]>=2.5>ys[0][j]]
        if len(crossings)>=2:
            t0,t1=crossings[-2:];fall=next((x for x in falls if t0<x<t1),None)
            actual['实算末完整周期频率 Hz']=1/(t1-t0)
            if fall is not None:actual['实算高电平占空比 %']=100*(fall-t0)/(t1-t0)
    elif family=='buck':
        i=bisect_left(xs,xs[-1]-T);t=xs[i:];y=ys[0][i:]
        actual={'末完整采样区间均值 V':sum((b-a)*(u+w)/2 for a,b,u,w in zip(t,t[1:],y,y[1:]))/(t[-1]-t[0]),'末周期采样峰峰值 V':max(y)-min(y)}
    else:actual={'0.8 V 正向电流 A':ys[0][-1]}
    rows=[[x,*[v[i] for v in ys]] for i,x in enumerate(xs)];names=[name for _,name in measure]
    return dict(analysis='d_wizard',samples=rows,columns=[axis,*names],channels=[dict(name=name,unit=unit) for name in names],netlist='\n'.join(lines),d_wizard=dict(family=family,theory=theory,measured=actual,notes=notes,axis=axis,template=True))

def run_d(task,graph=None):
    opt=task.get('bench_d')
    if not isinstance(opt,dict):raise ValueError('D 工作台请求格式不正确')
    if opt.get('kind')=='fault':return simulated_fault(task,opt)
    if opt.get('kind')=='wizard':return wizard(opt)
    raise ValueError('未知 D 分析任务')