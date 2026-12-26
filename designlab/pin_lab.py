"""Local fixtures, schematic extraction and isolated pin workbench actions."""
from .pin_solver import check,solve,validate
from .inventory import identity, source_revision
from .current_models import ti_sheet, TI, pins_confirmed

PARTS={'buffer':'SN74AHCT1G125DBVR','bus':'SN74LVC541APWR','switch':'TPS22918DBVR'}


def preset(which):
    mpn=PARTS[which]
    _,_,roles,_,bounds,levels,version,page,fingerprint=TI[mpn]
    pins={str(i):name for i,name in enumerate(roles.split(),1)}
    ref='U1'
    rails={'GND':0}
    rs=[]
    drive=25
    if which=='switch':
        vcc,gnd='1','2'
        bounds=[5,5]
        outputs={'6':dict(kind='switch',inputs=['3'],active='H',ron_ohm=.052)}
        note='仅 5 V，25 °C，导通电阻采用 −200 mA 测试点的 52 mΩ 典型值近似。未建模 CT、QOD 与关断放电。'
        evidence=[[3,'DBV 引脚和 ON 极性'],[4,'ON 低 / 高门限 0.5 / 1 V'],[5,'5 V · RON 52 mΩ typ']]
        rails.update(VIN=5,ON=3.3)
        rs=[['VOUT','GND',25]]
        drive=.052
    elif which=='bus':
        vcc,gnd='20','10'
        outputs={str(18-i):dict(kind='table',inputs=['1','19',str(i+2)],
            rows=[['*','LLL','L'],['*','LLH','H'],['*','HXX','Z'],['*','XHX','Z']]) for i in range(8)}
        note='仅 2.7–3.6 V 输入门限区间，单脚按 12 mA 保守限值，未核算封装总电流。'
        evidence=[[4,'PW 引脚表'],[6,'推荐工作条件'],[11,'表 7-1 双低使能']]
        rails.update({'VP':3.3,'OE1#':0,'OE2#':0})
        for i in range(1,9):
            rails['A'+str(i)]=3.3*(i%2)
            rs.append(['Y'+str(i),'GND',10000])
    else:
        vcc,gnd='5','3'
        outputs={'4':dict(kind='table',inputs=['1','2'],rows=[['*','LH','H'],['*','LL','L'],['*','HX','Z']])}
        note='4.5–5.5 V，OE 低有效。高阻时释放总线，输出内阻由试算指定。'
        evidence=[[3,'DBV 引脚表'],[4,'推荐工作条件'],[8,'表 7-1 低使能缓冲']]
        rails.update({'VP':5,'OE#':0,'A':3.3})
        rs=[['Y','VP',10000],['Y','GND',10000]]
    model=dict(mpn=mpn,pins=pins,vcc=vcc,gnd=gnd,supply=list(bounds),levels=list(levels),
               outputs=outputs,notes=note,evidence=evidence,input_max=5.5,
               limit_mA={'buffer':8,'bus':12,'switch':200}[which])
    code=mpn.removesuffix('DBVR').removesuffix('PWR').lower()
    src=dict(sha256=fingerprint,version=version,url='https://www.ti.com/lit/ds/symlink/'+code+'.pdf')
    return dict(chips=[dict(ref=ref,mode='normal',model=model,nets=pins.copy(),drive_ohm=drive,source=src)],
                sources=rails,resistors=rs)


def example(which):
    if which=='open':
        scene=preset('buffer')
        c=scene['chips'][0]
        c['source']={'version':'教学假设'}
        c['model']=dict(mpn='DEMO-CMP',pins={'1':'+','2':'−','3':'GND','4':'OUT','5':'VCC'},
            vcc='5',gnd='3',supply=[5,5],outputs={'4':dict(kind='compare',inputs=['1','2'],high='Z')},
            notes='开集比较器教学模型，假设导通电阻 20 Ω，忽略失调和迟滞。',evidence=[[1,'教学假设']])
        c.update(nets=c['model']['pins'].copy(),drive_ohm=20)
        scene.update(sources={'+':1,'−':1.2,'GND':0,'VCC':5},resistors=[['OUT','VCC',4700]])
        return scene
    if which=='gpio':
        scene=preset('buffer')
        c=scene['chips'][0]
        c['source']={'version':'教学假设'}
        c['model']=dict(mpn='DEMO-GPIO',pins={'1':'VCC','2':'GND','3':'P22'},vcc='1',gnd='2',
            supply=[3.3,3.3],outputs={'3':dict(kind='table',inputs=[],
            rows=[['推挽高','','H'],['推挽低','','L'],['开漏释放','','Z'],['开漏拉低','','L']])},
            notes='以模式指定 GPIO 驱动，不推断固件。',evidence=[[1,'教学假设']])
        c.update(nets=c['model']['pins'].copy(),mode='推挽高',drive_ohm=10)
        scene.update(sources={'VCC':3.3,'GND':0},resistors=[['P22','GND',10000]])
        return scene
    return preset(which)


def bind(graph,req):
    from circuit import magnitude
    parts=graph['parts']
    p=next((p for p in parts if p['id']==req['id']),None)
    check(p is not None,'请重新选择图纸中的器件')
    ident=identity(p)
    name=ident['mpn']
    template=next((k for k,v in PARTS.items() if v==name and ti_sheet(p)),None)
    if req.get('draft'):
        draft=req['draft']
        model=validate(draft['model'])
        chip=dict(source={k:draft[k] for k in ('sha256','provider','pages','edited') if k in draft},
                  model=model,mode='normal',drive_ohm=req.get('drive_ohm',25))
        alias=name.removesuffix('DBVR').removesuffix('PWR') if template else name
        check(model['mpn'].upper() in (alias,name),'型号与图纸不一致，请检查封装后再绑定')
    else:
        check(template,'没有匹配的内置模型，请提供手册并核对型号、脚位及版本')
        chip=preset(template)['chips'][0]
    m=chip['model']
    numbers=[n for n,r in ident['pins']]
    needed={m['gnd'],m['vcc'],*m['outputs']}
    for rule in m['outputs'].values():
        needed.update(rule['inputs'])
    check(set(numbers)==m['pins'].keys() and len(set(numbers))==len(numbers)==len(p['nets'])
          and pins_confirmed(p,needed,check_names=True),'原图脚号缺失、重复、未确认或与手册不符')
    for n,role in ident['pins']:
        manual=m['pins'][n].upper()
        check(role==manual or (template and (role,manual) in
              {('OE#','OE'),('OE1#','OE1'),('OE2#','OE2'),('VP','VCC')}),
              f'{n} 脚名不符，图纸 {role}，模型 {manual}')
    nets=dict(zip(numbers,p['nets']))
    check(all(isinstance(v,str) and v for v in nets.values()),'引脚网络不完整')
    chip.update(nets=nets,ref=p['ref'])
    ground=nets[m['gnd']]
    supply=nets[m['vcc']]
    check(supply!=ground,'图纸供电与地同网')
    # Stop at power boundaries. Other devices always remain explicit scope exclusions.
    boundary={ground,supply}
    touched=set(nets.values())-boundary
    used=set()
    lines=[]
    refs=[]
    for _ in range(24):
        before=len(used)
        for part in parts:
            if part['id'] in used or part['kind']!='R' or len(part['nets'])!=2 or not touched.intersection(part['nets']):
                continue
            if part.get('unresolved') or part.get('pending_roles') or part.get('dnp'):
                continue
            try:
                val=magnitude(part['value'],'R')
            except ValueError:
                continue
            used.add(part['id'])
            lines.append([*part['nets'],val])
            refs.append(part['ref'])
            touched.update(set(part['nets'])-boundary)
            check(len(lines)<=240,'电阻支路跨越过多网络，请先隔离供电边界')
        if len(used)==before:
            break
    other=sorted({part['ref'] for part in parts if part['id']!=p['id'] and part['id'] not in used
                  and part['kind']!='C' and touched.intersection(part['nets'])})
    sources={ground:0}
    scope='原图电阻按标称装配，电容直流开路。'
    sc=req.get('static')
    if sc:
        from .static_plan import plan
        from .static_power import drivers
        data=plan(graph)
        check(data['revision']==sc['revision'] and sc['ground']==ground,'静态场景图纸或参考地不同，请取消沿用')
        available={s['net']:s['volts'] for s in sc['sources']}
        check(len(available)==len(sc['sources']),'静态场景存在重复电压源')
        outputs={nets[n] for n in m['outputs']}
        for n,v in available.items():
            if n in (touched|boundary)-outputs-{ground}:
                sources[n]=v
        picks=drivers(data,{x['id']:x for x in data['items']},sc,available,ground)
        for pin in picks:
            if pin['net'] not in touched or not pin['active']:
                continue
            check(pin['net'] not in outputs,'GPIO 与模型输出同网，请单独核对驱动冲突')
            target=pin['supply'] if pin['mode']=='high' else ground
            if target!=ground:
                check(target not in outputs,'GPIO 电源依赖模型输出，需手工联合建模')
                sources[target]=available[target]
            refs.append(pin['ref']+'.'+pin['role']+' '+pin['mode'])
            lines.append([pin['net'],target,pin['ohm']])
        scope+='已沿用当前静态页的相关电压源和 GPIO 等效电阻，排除输出网上的理想源。未沿用试改元件、限流和其他负载。'
    else:
        scope+='请指定供电和外部驱动。'
    return dict(chips=[chip],sources=sources,resistors=lines,
                context=dict(sheet=graph.get('sheet'),revision=source_revision(graph),resistors=refs,
                             omitted=other,supply=supply,scope=scope))


def action(action,g,req):
    if action=='pin_example':
        return example(req.get('example','buffer'))
    if action=='pin_solve':
        return solve(req['scene'])
    if action=='pin_pages':
        from .pin_reader_ai import pages
        return pages(req)
    if action=='pin_ai':
        from .pin_reader_ai import generate
        return generate(req)
    check(g and 'parts' in g and not g.get('pcb'),'原图已失效，请重新打开设计验证')
    if action=='pin_parts':
        return dict(sheet=g.get('sheet'),parts=[dict(id=p['id'],ref=p['ref'],mpn=identity(p)['mpn'],
            ready=bool(identity(p)['mpn'] in PARTS.values() and ti_sheet(p))) for p in g['parts']
            if len(p['nets'])>=3])
    if action=='pin_bind':
        return bind(g,req)
    raise ValueError('未知的引脚分析操作')
