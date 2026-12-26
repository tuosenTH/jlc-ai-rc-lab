"""Static scenarios are independent of reviewed device models and the source graph."""
from collections import Counter,defaultdict
import re

from chip_sections import rail,polarity
from circuit import magnitude
from .inventory import identity,infer,norm,digest,source_revision
from .operating_limits import profile
from .dc_layout import partition

TITLES={'R':'电阻','C':'电容 · 直流开路','L':'电感 · 直流短路','D':'二极管','LED':'发光二极管',
        'D_ARRAY':'双串保护二极管','ZENER':'稳压管','Q':'NPN 三极管','PNP':'PNP 三极管','M':'N 沟道开关','PMOS':'P 沟道开关',
        'SW':'开关','LDO':'理想稳压输出','BUCK':'降压输出','OP':'运放','COMP':'开集电极比较器',
        'load':'芯片耗流','open':'明确开路','unknown':'功能待核','MONITOR':'电流监测','MCU':'主控供电',
        'SENSOR':'传感器供电','INTERFACE':'接口 / 存储供电','REF':'分流基准','INV':'施密特反相器',
        'TIMER':'定时器','DRIVER':'低端驱动','ADJ':'可调稳压'}
ROLES={'a':('A','ANODE','+'),'k':('K','C','CATHODE','-'),'base':('B','BASE'),'c':('C','COLLECTOR'),
 'e':('E','EMITTER'),'gate':('G','GATE'),'d':('D','DRAIN'),'s':('S','SOURCE'),
 'supply':('VIN','IN','VDD','VP','VCC','VS','VDD33','VCC+','VDDA','AVDD','DVDD','PVDD','VDD3P3_CPU','IOVDD','USB_VDD','VREG_IN','ADC_AVDD'),
 'return':('GND','VSS','VN','VCC-','DGND','AGND','V-'),'out':('VOUT','OUT','VO','OUTPUT'),
 'enable':('EN','CE','ENA','ENABLE'),'adj':('ADJ','ADJUST'),'fb':('FB','VSENSE'),'sw':('LX','SW','PH'),
 'ref':('REF','REFERENCE'),'bus':('VBUS',),'pos':('IN+','POS','VIN+'),'neg':('IN-','NEG','VIN-')}
LOADS={'load','MCU','MONITOR','SENSOR','INTERFACE'}
REGS={'LDO','BUCK','ADJ'}
PARAMS={'Q':dict(beta=100,vbe=.7,sat=.2),'PNP':dict(beta=100,vbe=.7,sat=.2),
 'LED':dict(vf=2.),'D':dict(vf=.7),'ZENER':dict(vf=.7,vz=None,minimum_mA=None),
 'SW':dict(state='unknown',ron=.01),'M':dict(state='unknown',ron=.05),'PMOS':dict(state='unknown',ron=.05),
 'L':dict(dcr=0.),'OP':dict(gain=100000.,headroom=0.),'COMP':dict(ron=1.),
 'REF':dict(reference=2.495),'INV':dict(state='unknown'),'TIMER':dict(state='unknown'),'DRIVER':dict(state='unknown',sat=1.)}
OPTIONS={'state':['unknown','on','off'],'enable':['on','off','unknown']}
LABELS={'ohm':'场景阻值 / Ω','beta':'β','vbe':'VBE / V','sat':'饱和压降 / V','vf':'正向压降 / V','vz':'稳压值 / V',
 'minimum_mA':'最低稳压电流 / mA','state':'导通或输出状态','ron':'导通电阻 / Ω','dcr':'直流电阻 / Ω',
 'gain':'开环增益','headroom':'摆幅余量 / V','target':'输出 / V','reference':'参考 / V','iq_mA':'静态电流 / mA',
 'efficiency':'效率 / %','load_mA':'模式耗流 / mA','enable':'假设使能','drop':'压差 / V','limit_mA':'负载上限 / mA'}

def ports(p):
    pins=defaultdict(set)
    for role,net in zip(p.get('pin_roles',[]),p['nets']):
        pins[norm(role).replace('–','-').replace('−','-')].add(net)
    def find(names):
        ns=set().union(*(pins.get(v,set()) for v in names))
        return next(iter(ns)) if len(ns)==1 else None
    q={key:find(opts) for key,opts in ROLES.items()}
    for role in ('plus','minus','out'):
        if not q.get(role):
            q[role]=find([v for v in pins if polarity(re.sub(r'\d','',v))==role])
    return {k:v for k,v in q.items() if v}


def describe(p):
    mpn=identity(p)['mpn']
    k=infer(p);q=ports(p);n=p['nets'];spec=profile(p)
    if k=='Q' and (norm(p.get('model_type'))=='PNP' or mpn.startswith('GENERIC-PNP-')):k='PNP'
    zener_voltage=None
    if p['kind']=='Z' or p.get('generated') or p.get('review'):
        from .operating_limits import semantics
        family,model_params,roles=semantics(p)
        if family=='ZENER' and len(n)==2:
            k='ZENER'
            zener_voltage=model_params.get('bv')
            if not q.get('a') and not q.get('k') and roles and not p.get('pin_roles'):
                q=ports(dict(p,pin_roles=roles))
    if k=='LDO_EN':k='LDO'
    jumper=k=='JUMPER' and len(n)==2
    if jumper:k='L'
    for prefix,tag in [('LM317','ADJ'),('LM2596','BUCK'),('LM1117','LDO'),('TL431','REF'),('ULN2003','DRIVER'),
                       ('NE555','TIMER'),('SN74HC14','INV'),('74HC14','INV'),('INA226','MONITOR')]:
        if mpn.startswith(prefix):k=tag;break
    if k=='BUCK':
        q['supply']=next((a for r,a in zip(p['pin_roles'],n) if norm(r) in ('IN','VIN')),None)
    if k in ('OP','COMP','INV','TIMER','DRIVER'):
        for key,choices in [('supply',('VP','VCC','VCC+','VDD','V+')),('return',ROLES['return'])]:
            v={a for r,a in zip(p['pin_roles'],n) if norm(r) in choices}
            if len(v)==1:q[key]=v.pop()
        if k=='INV':q['in']=next((a for r,a in zip(p['pin_roles'],n) if norm(r) in ('A','IN','INPUT')),None)
        if k=='INV' and 'out' not in q:q['out']=next((a for r,a in zip(p['pin_roles'],n) if norm(r)=='Y'),None)
    if k in ('CONN','TERMINAL','TESTPOINT') or p.get('kind')=='TERMINAL':k='unknown'
    if k not in TITLES:k='load' if 'supply' in q and 'return' in q else 'unknown'
    # This boost converter exposes both VIN and VOUT. A generic linear stage would
    # create a fictitious rail and incorrectly reflect the output current upstream.
    boost = mpn == 'TPS61023DRLR'
    if boost:k='unknown'
    if k in ('R','C','L','SW','D','LED','ZENER') and len(n)!=2:k='unknown'
    value=None
    if k=='R':
        try:value=magnitude(p['value'],'R')
        except ValueError:k='unknown'
    if k in ('D','LED','ZENER') and not {'a','k'}<=q.keys():k='unknown'
    if k in ('Q','PNP') and not {'base','e','c'}<=q.keys():k='unknown'
    if k in ('M','PMOS') and not {'d','s','gate'}<=q.keys():k='unknown'
    params=dict(PARAMS.get(k,{}));source='简化模板假设'
    if boost:source='升压转换器，需核对开关节点、反馈、效率和输入条件。'
    array=None
    if mpn=='BAV99S':
        from .static_clamps import recognize,ASSUMPTIONS
        array=recognize(p)
        if array:
            k='D_ARRAY';params=dict(ASSUMPTIONS);q={}
            source='手册第 1 页脚序 1→6→2、4→3→5，导通压降和电阻为可编辑假设'
        else:
            k='unknown';params={};q={};source='阵列的厂商、料号、封装、脚序或未连接标记待核'
    if k=='R':params=dict(ohm=value)
    if k in LOADS:params=dict(load_mA=None);source='待指定工作模式耗流'
    if k in REGS:
        target=spec.get('target_V')
        source='型号资料' if target else '待确认目标电压'
        if not target and k=='LDO':
            match=re.match(r'^(?:AMS|LM)1117\w*[-/](1\.8|2\.5|3\.3|5(?:\.0)?)\b',mpn)
            if match:target=float(match[1]);source='型号后缀'
        params=dict(target=target,enable='on',iq_mA=None,limit_mA=spec.get('max_load_A',0)*1000 or None)
        if k=='BUCK':params['efficiency']=None
        else:params['drop']=None
        if k=='ADJ':params['reference']=1.25
        if mpn.startswith('LM2596') and 'ADJ' in mpn:params['reference']=1.23
    if k=='ZENER' and spec.get('vz_min_V'):params['vz']=(spec['vz_min_V']+spec['vz_max_V'])/2
    if k=='ZENER' and type(zener_voltage) in (int,float) and 0<zener_voltage<=1000:
        params['vz']=zener_voltage
        source='已有稳压管模型的反向电压，测试电流不作为最低工作电流'
    if k in ('R','C','L'):source='原图标称' if k!='L' else '直流内阻假设'
    return dict(id=p['id'],ref=p['ref'],mpn=mpn,kind=k,function='升压转换器 · 待建模' if boost else '零欧跳线' if jumper else TITLES[k],nets=n,ports=q,params=params,
                value=value,source=source,page_id=p.get('pageId',''),datasheet=array['sheet']['url'] if array else spec.get('url',''),
                **({'array':array} if array else {}))


def plan(g):
    if not g.get('parts') or g.get('pcb'):raise ValueError('请选择原理图。')
    items=[describe(p) for p in g['parts']]
    coils=defaultdict(list);resistors=defaultdict(list)
    for row in items:
        row['page']=g.get('editorPageNames',{}).get(row['page_id']) or row['page_id'] or '原图'
        for n in row['nets']:
            if row['kind']=='L':coils[n].append(row)
            if row['kind']=='R':resistors[n].append(row)
    # Resolve shared power pins only within the same physical package.
    for row in items:
        if row['kind'] not in ('OP','COMP'):continue
        for key in ('supply','return'):
            peers={r['ports'][key] for r in items if r['ref']==row['ref'] and r['kind']==row['kind']
                   and r['page_id']==row['page_id'] and key in r['ports']}
            if len(peers)==1:row['ports'].setdefault(key,peers.pop())
    partition(g,items)
    ground=next((n for n in ('GND','0','VSS','AGND','DGND') if n in g['nets']),None)
    suggestions=[]
    for row in items:
        q=row['ports'];k=row['kind'];params=row['params']
        if k in LOADS and not {'supply','return'}<=q.keys():
            row['source']='多路电源或脚序不明确，请选择指定等效负载并核对供电对'
        if k=='BUCK' and q.get('sw') and len(coils[q['sw']])==1:
            coil=coils[q['sw']][0]
            q['out']=next((n for n in coil['nets'] if n!=q['sw']),None)
            row['coil']=coil['id']
        if k=='ADJ' and not q.get('return') and q.get('adj') and ground:
            if any(ground in r['nets'] for r in resistors[q['adj']]):q['return']=ground
        if k in ('BUCK','ADJ') and 'reference' in params and q.get('out') and q.get('return'):
            mid=q.get('adj' if k=='ADJ' else 'fb')
            rr=resistors[mid]
            up=[r for r in rr if q['out'] in r['nets']]
            down=[r for r in rr if q['return'] in r['nets']]
            if len(rr)==2 and len(up)==len(down)==1 and up[0]!=down[0]:
                ratio=down[0]['value']/up[0]['value']
                params['target']=params['reference']*(1+(ratio if k=='ADJ' else 1/ratio))
                row['source']='分压假设 · '+up[0]['ref']+' / '+down[0]['ref']
                row['divider']=[up[0]['id'],down[0]['id']]
        if k in REGS and q.get('out') and q.get('return'):
            v=params.get('target')
            if v is None and rail(q['out']) and rail(q['out'])>0:
                v=rail(q['out']);row['source']='网络名推测，需确认';params['target']=v
            if q['return']==ground:
                suggestions.append(dict(net=q['out'],volts=v,owner=row['id'],source=row['source']))
    for n in g['nets']:
        v=rail(n)
        if v and not any(a['net']==n for a in suggestions):
            suggestions.append(dict(net=n,volts=v,owner='',source='网络名推测，需确认'))
    suggestions.sort(key=lambda s:(s['volts'] is None,not s['owner'], -sum(s['net'] in r['nets'] for r in items) if not s['owner'] else 0))
    from .static_power import boundary_plan
    from .static_purpose import infer_all
    boundary=boundary_plan(g,items)
    from .static_clamps import probes
    boundary['probes']=probes(items,boundary['gpio_pins'],ground,g.get('quarantine',{}).get('nets',()))
    boundary['protection_demo']=bool(g.get('protection_demo'))
    boundary['regulation_demo']=bool(g.get('regulation_demo'))
    boundary['network_demo']=bool(g.get('network_demo'))
    purposes=infer_all(items,ground,boundary['gpio_pins'])
    from .ldo_curves import catalog
    return dict(**boundary,ldos=catalog(g,items),purposes=purposes,demo=bool(g.get('static_demo')),items=items,ground=ground,nets=g['nets'],sources=suggestions,labels=LABELS,options=OPTIONS,
        revision=digest([source_revision(g),items]),origins=dict(Counter(r['origin'] for r in items)),
        warnings=[e.get('message','') for e in g.get('erc',[]) if e.get('severity')=='error' and e.get('code')!='unsupported-model'])


def advise(g,request):
    from astra_reader import choose
    data=plan(g)
    row=next((x for x in data['items'] if x['id']==request.get('id')),None)
    if not row or request.get('ai') is not True:raise ValueError('请选择元件并明确请求 AI 功能建议。')
    part=next(p for p in g['parts'] if p['id']==row['id'])
    question='选择最合适的直流等效功能。只根据型号和引脚判断，不确定请放弃。'+str({
        '型号':row['mpn'][:90],'角色':[str(r)[:24] for r in part.get('pin_roles',[])[:50]]})
    choices={v:k for k,v in TITLES.items() if k not in ('open','unknown','D_ARRAY')}
    result=choose(question,list(choices))
    return dict(kind=choices.get(result['selected']),title=result['selected'],receipt=result['codex'])


def demo():
    parts=[]
    def add(ref,kind,value,roles,nets,group):
        parts.append(dict(id=ref,ref=ref,kind=kind,value=value,pin_roles=roles.split(),nets=nets.split(),
              pin_numbers=[str(i+1) for i in range(len(nets.split()))],unresolved=[],pending_roles=[],
              dc_region=dict(source='frame',title=group,key=group)))
    add('U1','UNSUPPORTED','LM1117-3.3','IN GND OUT','VIN GND 3V3','稳压电源')
    add('R1','R','10R','P N','3V3 VLOAD','负载与滤波')
    add('C1','C','1u','P N','VLOAD GND','负载与滤波')
    add('U2','UNSUPPORTED','负载示例','VCC GND','VLOAD GND','负载与滤波')
    add('R2','R','10k','P N','3V3 GND','偏置支路')
    add('R3','R','130k','P N','3V3 BASE','偏置支路')
    add('R4','R','1k','P N','3V3 OUT','偏置支路')
    add('Q1','Q','NPN','B C E','BASE OUT GND','偏置支路')
    return dict(sheet='3.3 V 电源与三极管 · 独立演示',parts=parts,nets=sorted({n for p in parts for n in p['nets']}),
                issues=[],erc=[],wires=[],source_sha256=digest(parts),static_demo=True)
