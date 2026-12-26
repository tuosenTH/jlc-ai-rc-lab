"""One static operating point over a schematic graph. Unspecified nodes are never tied to zero."""
from collections import defaultdict
from copy import deepcopy
from math import isfinite

from circuit import magnitude
from .pin_solver import linear,check,number,resistance,decide
from .board_library import inventory, digest, resolve

DEFAULTS=dict(sources={},ground='GND',gpio={},closed=[],hub='one_fs_mA',module_mA=80,
              uart_mA=3,uart_vio_mA=0,uart_tx='H',efficiency=.90,pixel=0,loads_mA={},
              drive_ohm=25,gpio_ohm=10,contact_ohm=.05,ptc='rmin',modes={})
MODES=('H','L','Z')



def demo():
    """Synthetic load switch with a resistive load and a second switchable branch."""
    parts = [
        dict(id='switch', ref='U1', kind='UNSUPPORTED', value='TPS22918DBVR',
             sourceMetadata={'manufacturer': 'TI(德州仪器)'},
             pin_numbers=list('123456'), pin_roles='VIN GND ON CT QOD VOUT'.split(),
             nets=['VIN', 'GND', 'EN', 'CT', 'QOD', 'OUT']),
        dict(id='main', ref='R1', kind='R', value='100', nets=['OUT', 'GND']),
        dict(id='extra', ref='R2', kind='R', value='50', nets=['OUT', 'RETURN']),
        dict(id='contact', ref='SW1', kind='SW', value='SPST', nets=['RETURN', 'GND']),
    ]
    return dict(board_demo=True, sheet='负载开关教学电路', parts=parts,
                nets=sorted({n for p in parts for n in p['nets']}))


def demo_presets():
    def case(label, enable, closed):
        config = deepcopy(DEFAULTS)
        config.update(sources={'VIN': 5, 'EN': enable}, closed=closed)
        return dict(label=label, config=config)
    return dict(idle=case('关断', 0, []), active=case('导通', 3.3, []),
                loaded=case('接入第二负载', 3.3, ['SW1']))


def validate_case(cfg,nets):
    check(isinstance(cfg,dict) and cfg.keys()<=DEFAULTS.keys(),'未知工况字段')
    c=deepcopy(DEFAULTS|cfg)
    check(all(isinstance(c[k],dict) for k in ('sources','gpio','loads_mA','modes')) and isinstance(c['closed'],list),'网络与开关工况格式有误')
    check(isinstance(c['ground'],str) and c['ground'] in nets and c['ground'] not in c['sources'],'请设置独立参考地')
    check(c['sources'] and c['sources'].keys()<=nets and c['loads_mA'].keys()<=nets,'供电或负载网络不存在')
    for v in c['sources'].values():number(v,0,60)
    for v in c['loads_mA'].values():number(v,0,5000)
    for key in ['module_mA','uart_mA','uart_vio_mA']:number(c[key],0,3000)
    for key in ['drive_ohm','gpio_ohm','contact_ohm']:resistance(c[key])
    number(c['efficiency'],.05,1)
    number(c['pixel'],0,1)
    check(c['hub'] in ('no_device_mA','one_fs_mA','one_hs_mA','four_hs_mA'),'未知集线器模式')
    check(c['ptc'] in ('rmin','r1max'),'保险丝电阻列不匹配')
    check(c['uart_tx'] in MODES and all(x in MODES for x in c['gpio'].values()),'驱动限 H / L / Z')
    return c


def prepare(graph,inv,c):
    ground=c['ground']
    members={d['ref'] for d in inv['devices']}
    edges=[]
    omitted=[]
    passive=[]
    contacts=set()
    for p in graph['parts']:
        ref=p['ref']
        if ref in members:continue
        nets=list(dict.fromkeys(p['nets']))
        if p.get('dnp') or (p.get('sourceMetadata') or {}).get('dnp'):
            omitted.append(ref+' 未装配')
        elif p['kind']=='R' and len(nets)==2 and not p.get('unresolved'):
            try:
                r=resistance(magnitude(p['value'],'R'))
                edges.append((ref,*nets,r))
            except ValueError:
                omitted.append(ref+' 无法确认阻值')
        elif ref.startswith('SW') and len(nets)==2:
            contacts.add(ref)
            if ref in c['closed']:edges.append((ref,*nets,c['contact_ohm']))
            else:passive.append(ref+' 断开')
        elif p['kind']=='C':passive.append(ref+' 直流开路')
        elif ref.startswith('L') and len(nets)==2:passive.append(ref+' 待核对降压支路')
        else:omitted.append(ref+' '+str(p['value']))
    check(all(isinstance(ref,str) for ref in c['closed']) and set(c['closed'])<=contacts,'开关不在可模拟列表中')
    devices=[]
    owned=set()
    for d in inv['devices']:
        ref=d['ref']
        check(not d['errors'],ref+' '+'，'.join(d['errors']))
        model=inv['models'][d['key']]
        kind=model['kind']
        n=d['nets']
        spec=model.get('ai') or model
        params=spec.get('params',{})
        if kind=='unknown':
            omitted.append(ref+' 缺少模型，未计入负载和输出')
            continue
        if kind=='generic':
            block=model['model']
            returns=[block['gnd']]
            outputs=list(block['outputs'])
            required=[*returns,block['vcc'],*outputs,*[i for r in block['outputs'].values() for i in r['inputs']]]
            check(not set(required).intersection(d['nc']),ref+' 模型引用未连接引脚')
        else:
            returns=[k for k,r in d['pins'].items() if r=='GND' or kind=='uart' and r=='EP']
            outputs=dict(switch=['6'],buck=['3'],buffer=['4'],uart=['4','6'],pixel=['1']).get(kind,[])
            required=dict(switch=['1','2','3','6'],buck=['1','2','3','4','5'],buffer=list(n),
                          hub=['15','16','17'],uart=['1','2','3','4','6','9'],module=['1','2'],
                          nmos=list(n),ptc=list(n),pixel=['2','3','4']).get(kind,[])
            check(not set(required).intersection(d['nc']),ref+' 关键引脚标记 NC')
        check(all(n[k]==ground for k in returns),ref+' 引脚参考地不一致')
        check(not {n[k] for k in outputs}.intersection({ground,*c['sources']}),ref+' 不能给模型输出强加电压')
        dev=dict(d,kind=kind,params=params,model=model)
        if kind=='ptc':
            edges.append((ref,n['1'],n['2'],params[c['ptc']]))
        if kind=='buck':
            coils=[p for p in graph['parts'] if p['ref'].startswith('L') and n['3'] in p['nets'] and len(set(p['nets']))==2]
            check(len(coils)==1 and sum(n['3'] in p['nets'] for p in graph['parts'])==2 and n['3'] not in c['loads_mA'],ref+' 无法唯一定位 SW 后的电感')
            coil=coils[0]
            out=next(net for net in coil['nets'] if net!=n['3'])
            check(out not in owned|{ground,*c['sources']},ref+' 稳压输出重复驱动')
            owned.add(out)
            passive.remove(coil['ref']+' 待核对降压支路')
            passive.append(coil['ref']+' 降压平均模型，忽略直流电阻')
            top=[r for _,a,b,r in edges if {a,b}=={out,n['5']}]
            bottom=[r for _,a,b,r in edges if {a,b}=={ground,n['5']}]
            check(len(top)==len(bottom)==1 and sum(n['5'] in (a,b) for _,a,b,_ in edges)==2,
                  ref+' 反馈分压支路不唯一')
            dev.update(out=out,target=params['vfb_typ_V']*(1+top[0]/bottom[0]))
        if kind=='uart':
            check(all(p['ref']==ref or p['kind']=='C' for p in graph['parts'] if n['6'] in p['nets']) and n['6'] not in c['loads_mA'],ref+' 当前 V3 模型仅支持外接电容')
        if kind=='hub':
            check(n['15']==n['16'],ref+' 当前集线器模型仅支持外接 3.3 V 共轨')
        if kind=='switch':
            check('5' in d['nc'] or sum(n['5'] in p['nets'] for p in graph['parts'])==1,ref+' QOD 外接放电未建模')
        devices.append(dev)
    for part in passive[:]:
        if '待核对' in part:
            passive.remove(part)
            omitted.append(part)
    available={r for d in devices if d['kind']=='module' for pin,r in d['pins'].items() if pin not in d['nc']}
    check(c['gpio'].keys()<=available,'GPIO 已标记 NC 或不在模组上')
    check(c['modes'].keys()<={d['ref'] for d in devices if d['kind']=='generic'},'模式指定了未知器件')
    return devices,edges,passive,omitted


class Iteration:
    def __init__(self,config,edges,last,buck):
        self.c=config
        self.gnd=config['ground']
        self.anchors=dict(config['sources'])|{self.gnd:0.}
        self.v=last
        self.edges=list(edges)
        self.loads=[]
        self.buck=buck
        self.sinks=defaultdict(float)
        self.blocked=set()
        self.states={}
        self.warnings=[]
        self.active={}
        self.controllers={}
        self.ldos={}
        self.messages={}

    def load(self,name,n,ma):
        check(n!=self.gnd or ma==0,name+' 负载接地短接')
        self.sinks[n]-=ma/1000
        self.loads.append((name,n,ma))

    def stamp(self,d):
        ref,n,k,p=d['ref'],d['nets'],d['kind'],d['params']
        v=self.v.get
        c=self.c
        gn=self.gnd
        self.messages[ref]=''
        def state(pin,s):
            self.states[ref,pin]=s
        def note(text):
            self.messages[ref]=text
        def warn(text):
            self.warnings.append(ref+' '+text)
        def fixed(node,val):
            check(node not in self.anchors,ref+' 重复驱动 '+node)
            self.anchors[node]=val
        def drive(pin,level,hi,r):
            node=n[pin]
            state(pin,level)
            if level=='?':
                self.blocked.add(node)
            elif level!='Z':
                check(node not in self.anchors,ref+' 输出冲突 '+node)
                src=hi if level=='H' else gn
                check(node not in self.active or self.active[node]==src,ref+' 输出争用 '+node)
                self.active[node]=src
                self.edges.append((ref+'.'+pin,src,node,r))
        def logic(pin,low,high):
            u=v(n[pin])
            return '?' if u is None else 'L' if u<=low+1e-9 else 'H' if u>=high-1e-9 else '?'
        def power(pin,lo,hi):
            val=v(n[pin])
            good=val is not None and lo-1e-8<=val<=hi+1e-8
            if not good:warn(d['pins'][pin]+' 电压未知或超出模型区间')
            return good
        if k=='switch':
            ena=logic('3',p['vil'],p['vih'])
            if power('1',1,5.5):
                if v(n['1'])<4.2:warn('导通阻值使用 4.2–5 V 近似，已超出区间')
                drive('6',{'H':'H','L':'Z','?':'?'}[ena],n['1'],p['ron_mohm_at_5V']/1000)
                if ena=='H':self.load(ref,n['1'],p['iq_uA_at_5V']/1000)
                if ena=='?':warn('使能未确定')
                note({'H':'导通','L':'关断 · 高阻','?':'使能待定'}[ena])
            else:drive('6','?',n['1'],1)
        elif k=='buck':
            target=d['target']
            if power('4',p['vin_min_V'],p['vin_max_V']) and logic('1',.4,1.2)=='H' and v(n['4'])>target:
                fixed(d['out'],target)
                self.controllers[ref]=d
                self.load(ref,n['4'],self.buck.get(ref,0))
                state('3','周期平均')
                note('反馈分压设定 %.5g V'%target)
            else:
                warn('输入或余量不足，未推算退出稳压后的电压')
                self.blocked.add(d['out'])
        elif k=='hub':
            if power('16',3.2,3.4):
                ma=p[c['hub']]
                self.load(ref,n['16'],ma)
                note('USB 工况典型耗流 %g mA'%ma)
        elif k=='uart':
            if power('3',4,5.5) and power('1',1.7,5.5) and power('9',1.7,5.8):
                self.load(ref,n['3'],c['uart_mA'])
                self.load(ref+' VIO',n['1'],c['uart_vio_mA'])
                drive('4',c['uart_tx'],n['1'],c['drive_ohm'])
                if 3.2<=v(n['1'])<=3.4:
                    state('5',logic('5',p['vil_max_3v3'],p['vih_min_3v3']))
                if n['6'] not in self.anchors:
                    fixed(n['6'],3.3)
                    state('6','内部稳压假设')
                note('TXD 按设定电平，USB 未仿真')
        elif k=='module':
            if power('2',3,3.6):
                self.load(ref,n['2'],c['module_mA'])
                for pin,role in d['pins'].items():
                    if role in c['gpio']:
                        check(role.startswith('P') and role[1:].split('/')[0].isdigit(),ref+' 仅允许指定 GPIO')
                        drive(pin,c['gpio'][role],n['2'],c['gpio_ohm'])
                note('假设复位已释放，模组耗流 %g mA'%c['module_mA'])
                if v(n['3']) is not None and v(n['3'])<.3:
                    check(not c['gpio'],ref+' 复位拉低时不能假定固件输出')
        elif k=='nmos':
            check(n['2']==gn,ref+' 只能近似低侧 NMOS')
            gate=logic('1',.05,2.5)
            if gate=='?':warn('栅压未知或未充分增强')
            drive('3',{'H':'L','L':'Z','?':'?'}[gate],gn,p['ron_typ_mohm_at_2_5V']/1000)
            note('低侧开关 '+gate)
        elif k=='buffer':
            if power('5',p['vcc_min_V'],p['vcc_max_V']):
                oe,data=(logic(x,p['vil'],p['vih']) for x in ['1','2'])
                level='Z' if oe=='H' else data if oe=='L' else '?'
                if level=='?':warn('使能或数据不确定')
                if any(v(n[x]) is not None and not 0<=v(n[x])<=5.5 for x in ['1','2']):
                    level='?'
                    warn('输入超出范围')
                drive('4',level,n['5'],c['drive_ohm'])
                note('OE '+oe+' · A '+data+' · Y '+level)
            else:drive('4','?',n['5'],1)
        elif k=='pixel':
            rail=v(n['4'])
            if rail is not None and 3.3<=rail<=5.3:
                ma=3*p['per_channel_mA']*c['pixel']
                self.load(ref,n['4'],ma)
                if (v(n['3']) or 0)>rail+.7:warn('DI 高于供电 + 0.7 V')
                state('3',logic('3',p['vil_max_V'],p['vih_ratio']*rail))
                note('锁存平均负载 %.4g mA，DO 需数据帧'%ma)
            else:
                note('未确认上电，不计点亮电流')
                if (v(n['3']) or 0)>.7:warn('供电未确定时 DI 被驱动，需核对反灌')
                if c['pixel'] or rail is not None and rail>0.1:warn('灯珠供电不足或不确定')
        elif k=='generic':
            model=d['model']['model']
            chip=dict(nets=n,model=model,mode=c['modes'].get(ref,'normal'))
            for pin,rule in model['outputs'].items():
                s,msg=decide(chip,pin,self.v)
                supply=n[model['vcc']]
                if not isinstance(s,str):
                    tag=ref+'.'+pin
                    self.ldos[tag]=(supply,(ref,pin))
                    self.load(tag,supply,self.buck.get(tag,0))
                    supply=(ref,pin)
                    fixed(supply,s)
                    s='H'
                drive(pin,s,supply,rule.get('ron_ohm',c['drive_ohm']))
                if s=='?':warn(pin+' '+msg)
            note('AI 静态候选，需核对驱动能力与耗流')


    def step(self,warmup):
        for net,ma in self.c['loads_mA'].items():
            self.load('外接 '+net,net,ma)
        check(not self.blocked.intersection(self.anchors),'未知输出与电压源冲突')
        # Bootstrap through unpowered devices, then require an unchanged solution with
        # every indeterminate driver blocking the associated resistive subnetwork.
        volts=linear(self.anchors,[(a,b,r) for _,a,b,r in self.edges],
                     set() if warmup else self.blocked,self.sinks)
        flow=defaultdict(float,{key:-i*1000 for key,i in self.sinks.items()})
        self.branches=[]
        for ref,a,b,r in self.edges:
            ma=None
            if a in volts and b in volts:
                ma=(volts[a]-volts[b])*1000/r
                flow[a]+=ma
                flow[b]-=ma
            self.branches.append(dict(ref=ref,a=a if isinstance(a,str) else ref+' 内部',b=b,ohm=r,mA=ma))
        inputs={}
        self.power=[]
        for ref,d in self.controllers.items():
            vin=volts.get(d['nets']['4'])
            if vin is None or vin<=0:
                continue
            io=flow[d['out']]
            vo=d['target']
            volts[d['nets']['3']]=vo
            inputs[ref]=io*vo/(self.c['efficiency']*vin)
            self.power.append(dict(ref=ref,net=d['out'],in_mA=inputs[ref],out_mA=io,
                                   loss_mW=inputs[ref]*vin-io*vo))
        for tag,(rail,src) in self.ldos.items():
            inputs[tag]=flow[src]
        self.currents={n:flow[n] for n in self.c['sources']}
        self.volts=volts
        return volts,inputs

    def finish(self,devices):
        byref={d['ref']:d for d in devices}
        currents={b['ref']:b['mA'] for b in self.branches}
        for b in self.branches:
            ref=b['ref']
            if b['mA'] is None:
                continue
            ma=abs(b['mA'])
            dev=byref.get(ref.split('.')[0])
            if not dev:continue
            params=dev['params']
            k=dev['kind']
            if k=='ptc' and ma>1000*params['hold_A']:
                self.warnings.append(ref+' 超过保持电流，线性电阻近似不能预测动作')
            if k=='switch' and ma>200:
                self.warnings.append(ref+' 电流超过导通电阻的 200 mA 测试点，压降为外推值')
            if k=='switch' and b['mA']<-.00001:
                self.warnings.append(ref+' 出现反向电流，超出开关模型范围')
            limit=params.get('drive_mA') if k!='generic' else dev['model']['model'].get('limit_mA')
            if limit and ma>limit:
                self.warnings.append(ref+' 超过模型驱动测试范围')
        for rec in self.power:
            d=byref[rec['ref']]
            check(-1e-6<=rec['out_mA']<=1000*d['params']['iout_max_A'],rec['ref']+' 降压输出电流超出建模范围')
            fb=self.volts.get(d['nets']['5'])
            check(fb is not None and abs(fb-d['params']['vfb_typ_V'])<1e-7,rec['ref']+' 反馈网络受额外负载影响')
            check(self.volts[d['nets']['4']]>d['target']+.0001*rec['out_mA'],rec['ref']+' 降压余量不足')
        for tag,(_,node) in self.ldos.items():
            check(self.buck[tag]>=-1e-6,tag+' 稳压器反灌未建模')
        for name,n,ma in self.loads:
            check(not ma or self.volts.get(n,0)>0,name+' 缺少有效供电路径')
        for n,v in self.volts.items():
            check(isfinite(v) and v>=-1e-7,'负载导致负电压，超出直流模型范围')
        return currents


def close_map(old,new,tol):
    return old.keys()==new.keys() and all(abs(x-old[k])<=tol for k,x in new.items())


def solve(graph,config,inv=None):
    inv=inv or inventory(graph)
    nets={n for p in graph['parts'] for n in p['nets']}
    c=validate_case(config,nets)
    devices,edges,passive,omitted=prepare(graph,inv,c)
    previous={}
    power={}
    for step in range(1,65):
        it=Iteration(c,edges,previous,power)
        for d in devices:
            it.stamp(d)
        volts,inputs=it.step(step<=6)
        if step>=8 and close_map(previous,volts,1e-9) and close_map(power,inputs,1e-7):
            break
        previous,power=volts,inputs
    else:
        raise ValueError('64 次联合迭代未收敛，请检查电源余量、负载与反馈状态')
    currents=it.finish(devices)
    nodes={n:volts.get(n) for n in sorted(nets)}
    pins=[]
    for d in inv['devices']:
        ref=d['ref']
        for pin,role in d['pins'].items():
            net=d['nets'][pin]
            nc=pin in d['nc']
            v=None if nc else nodes[net]
            status=it.states.get((ref,pin),'网络电位' if v is not None else '未知')
            pins.append(dict(ref=ref,pin=pin,role=role,net=net,V=v,
                             state='NC' if nc else status,mA=currents.get(ref+'.'+pin)))
    if any(d['kind']=='generic' for d in devices):
        it.warnings.append('包含 AI 候选模型，请复核封装、逻辑和负载后再使用')
    if omitted:it.warnings.append('存在未建模的器件或接口，输入电流只含已计入负载')
    if any(d['kind']=='module' for d in devices):
        it.warnings.append('模组耗流、复位释放、GPIO 供电与驱动由工况假设，未指定的 GPIO 不主动驱动')
    if any(d['kind']=='pixel' for d in devices):
        it.warnings.append('灯珠按 5 V 光学测试电流估算平均耗流，忽略静态电流与串行时序')
    return dict(config=c,steps=step,nodes=nodes,pins=pins,branches=it.branches,loads=it.loads,
                source_mA=it.currents,converters=it.power,states=it.messages,warnings=it.warnings,
                passive=passive,omitted=omitted,revision=inv['revision'],models=model_revision(inv),
                coverage='partial',unknown=[n for n,v in nodes.items() if v is None])


def model_revision(inv):
    # A fresh quote for the same locked parameters must not invalidate a saved case.
    return digest({k:{f:m.get(f) for f in ('kind','sha256','params','model')} for k,m in inv['models'].items()})


def action(name,graph,req):
    inv=inventory(graph)
    rev=model_revision(inv)
    if name=='board_scan':
        defaults=deepcopy(DEFAULTS)
        defaults['sources']={}
        defaults['ground']=next((net for net in ('GND','0','AGND','DGND') if net in graph['nets']),'')
        presets = demo_presets() if graph.get('board_demo') else {}
        return dict(**inv,presets=presets,defaults=defaults,modelRevision=rev,nets=sorted(graph['nets']))
    check(req.get('revision')==inv['revision'],'图纸已变更，请重新扫描')
    if name=='board_extract':
        check(not graph.get('board_demo') and not str(req.get('project','')).startswith('study:') and req.get('consent') is True and
              req.get('online') is True and req.get('ai') is True,'仅允许在导入原图后确认公开资料查询')
        target=next((d for d in inv['devices'] if d['key']==req.get('key')),None)
        check(target and not target['errors'],'器件身份或脚序不匹配')
        return dict(result=resolve(target,True))
    check(name=='board_run' and req.get('models')==rev,'模型已变更，请重新扫描并核对工况')
    return solve(graph,req['config'],inv)
