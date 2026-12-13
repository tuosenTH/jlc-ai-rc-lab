"""Stable model identities, physical pin maps and independent artifact fingerprints."""
import hashlib
import json
import re
from collections import Counter,defaultdict

from chip_sections import ALIASES,MAPS,polarity
from chip_models import LIB
from .templates import TYPES,VIRTUAL


def digest(v):
    payload=json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def norm(x):
    return re.sub(r'\s+',' ',str(x or '').strip()).upper()


def identity(part):
    meta=part.get('sourceMetadata') or {}
    displayed=norm(part.get('value'))
    nominal=str(part.get('value') or '').strip() if part.get('kind') in ('R','C','L') or re.fullmatch(r'[0-9.]+[ GMKUNPFΜ]*[ΩFHR]|[0-9.]+[ MKG]*HZ',displayed) else ''
    return dict(nominal=nominal,mpn=norm(meta.get('mpn') or part.get('model_label') or part.get('value')),
                manufacturer=norm(meta.get('manufacturer')),package=norm(meta.get('package')),
                sku=norm(part.get('sku') or meta.get('sku')),revision=norm(meta.get('revision')),
                pins=[[str(n),norm(r)] for n,r in zip(part.get('pin_numbers',[]),part.get('pin_roles',[]))])


def source_revision(graph):
    return digest([graph.get('source_sha256'),graph.get('sheet'),(graph.get('board_evidence') or {}).get('sha256'),
                   graph.get('review_bindings',{}),graph.get('simulation_sha256'),
                   [[p.get('id'),p['ref'],p.get('value'),identity(p),p['nets']] for p in graph['parts']]])


def family_name(name):
    name=norm(name)
    return ALIASES.get(name,name)


def infer(part):
    ident=identity(part)
    mpn=ident['mpn']
    family=family_name(mpn)
    pins={norm(x) for x in part.get('pin_roles',[])}
    if {'G1','S1','D1','G2','S2','D2'}<=pins:
        return 'DUAL_NMOS' if 'N沟道' in norm((part.get('sourceMetadata') or {}).get('description')) else 'MODULE'
    if len(part.get('nets',[]))==2 and (re.match(r'^(?:BZX|BZT52|MMSZ|MMBZ52|1N47\d{2})',mpn)
            or re.search(r'稳压二极管|ZENER',norm((part.get('sourceMetadata') or {}).get('description')))):
        return 'ZENER'
    if mpn=='BAV99S' and len(part.get('nets',[]))==6:
        return 'DIODE_ARRAY'
    if {'VOP','VON','CTRL','BYPASS','INP','INN','VP','GND'}<=pins:
        return 'AUDIO_BTL'
    if len(part.get('nets',[]))==1 and re.fullmatch('TP[0-9]+',part['ref'],re.I):
        return 'TESTPOINT'
    if family in LIB:
        if LIB[family]['kind']=='ldo' and {norm(r) for r in part.get('pin_roles',[])}&{'EN','CE','ENABLE'}:
            return 'LDO_EN'
        return {'op':'OP','comparator':'COMP','ldo':'LDO','buck':'BUCK',
                'rheostat':'POT','monitor':'MONITOR'}.get(LIB[family]['kind'],'MODULE')
    if re.search(r'\bLED|发光二极管|普绿|黄绿|红色发光',mpn+' '+norm((part.get('sourceMetadata') or {}).get('description'))) and len(part.get('nets',[]))==2:
        return 'LED'
    if part['kind'] in TYPES:
        return part['kind']
    text=mpn+' '+norm((part.get('sourceMetadata') or {}).get('description'))
    for expr,kind in [(r'^LED|发光二极管','LED'),(r'^(1N|BAV|BAS|SS[0-9]|BAT[0-9])|二极管','D'),
                      (r'^(RP2040|STM32|ESP32|GD32)|微控制器','MCU'),(r'^(ME62|AMS1117)|线性稳压','LDO'),
                      (r'运算放大|OP AMP','OP'),(r'比较器','COMP'),(r'三极管|^S[89]0[15]0','Q'),
                      (r'MOSFET|2N7002','M'),(r'MLX|SHT[0-9]|传感器','SENSOR')]:
        if re.search(expr,text):
            return kind
    roles=[norm(r) for r in part.get('pin_roles',[])]
    values=set(roles)
    value=str(part.get('value','')).strip()
    desc=norm((part.get('sourceMetadata') or {}).get('description'))
    # Rotary encoders also expose A/B/C/D/E. Their switch pins are not a transistor.
    if {'A','B','C','D','E'}<=values and ('编码器' in desc or mpn.startswith('EC11') or 'EH' in values):
        return 'SW'
    if {'LX','IN','FB','GND'}<=values and ('降压' in desc or 'BUCK' in desc):
        return 'BUCK'
    if {'SW','VIN','BAT','VOUT'}<=values:
        return 'PMIC'
    if re.match(r'^(?:USB|CARD|CN|FPC)',part['ref'],re.I) or re.search(r'FPC连接器|天线座|卡座|连接器',text):
        return 'CONN'
    if {'D','G','S'}<=values:
        return 'PMOS' if 'P沟道' in desc or 'P-CHANNEL' in desc or mpn in ('AON7403','AO3401','AO3401A','CJ3401') else 'M'
    if {'B','C','E'}<=values:
        return 'PNP' if 'PNP' in desc else 'Q'
    if {'CAP+','CAP-','VOUT'}<=values:
        return 'PUMP'
    if 'VOUT' in values and 'VIN' in values and values&{'CE','EN'}:
        return 'LDO_EN'
    if {'CHRG','BAT','PROG'}<=values:
        return 'CHARGE'
    if {'SW1','SW2','IN','OUT'}<=values:
        return 'PMIC'
    if re.match(r'^L\d+',part['ref'],re.I) and re.fullmatch(r'\d+(?:\.\d+)?\s*[RΩ]',value,re.I):
        return 'BEAD'
    if re.fullmatch(r'\d+(?:\.\d+)?\s*[munpμ]?[hH]',value) and len(roles)==2:
        return 'L'
    if re.search(r'\d+\s*(?:M|K)?HZ',value,re.I):
        if len(roles)==2 and '100MHZ' in value.upper() and 'K' in value.upper():
            return 'BEAD'
        return 'XTAL' if 'GND' in values or len(roles)==2 else 'OSC'
    if '喇叭' in text or '扬声器' in text:
        return 'SPEAKER'
    if mpn=='SHORT-SYMBOL' or re.fullmatch(r'0+(?:\.0+)?\s*[RrΩ]?',value):
        return 'JUMPER'
    if ptype:=next((v for exp,v in ((r'^TC-S|轻触开关','SW'),(r'^W25Q|^CH34|^CH55','INTERFACE'),
             (r'^(?:PTC|JK-|FUSE)','PTC'),(r'电池接口','CONN'),(r'^(?:AON|AO34)','M')) if re.search(exp,text)),None):
        return ptype
    if len(roles)==2 and set(roles) in ({'A','K'},{'A','C'}):
        return 'D'
    ref=re.match('[A-Za-z]+',part['ref'])
    return {'C':'C','R':'R','L':'L','Q':'Q','D':'D','LED':'LED','SW':'SW','KEY':'SW',
            'TP':'CONN','H':'CONN','J':'CONN','USB':'CONN','RF':'CONN','Y':'XTAL','F':'PTC'}.get(
                ref[0].upper() if ref else '','MODULE')


def target(graph,pid):
    parts=[p for p in graph['parts'] if p.get('id')==pid]
    if len(parts)!=1 or not pid:
        raise ValueError('位号实例不存在或重复，请重新打开工程')
    return parts[0]


def selectable(p):
    return p['kind']!='TERMINAL' and bool(p.get('unresolved') or p.get('pending_roles') or p['kind']=='UNSUPPORTED')


def inventory(graph):
    by_key=defaultdict(list)
    counters=Counter()
    instances=[]
    for p in graph['parts']:
        ident=identity(p)
        known=ident['mpn'] and ident['package'] and ident['manufacturer']
        key=digest(ident if known else [ident,p.get('id')])
        state=('terminal' if p['kind']=='TERMINAL' else 'pending_pins' if p.get('pending_roles') else
               'missing' if selectable(p) else 'reviewed' if p.get('review') else 'bound')
        if state=='missing' and not ident['mpn']:
            state='unknown'
        if re.search(r'(?:/|\s)(?:NC|DNP|DNI)$',norm(p.get('value'))):
            state='assembly'
        counters[state]+=1
        row=dict(id=p['id'],ref=p['ref'],state=state,key=key,identity=ident,nets=p['nets'],kind=infer(p),
                 page=p.get('pageId'),position=[p.get('x'),p.get('y')],value=p.get('value'),
                 gaps=p.get('unresolved',[]),review=p.get('review'),origin=p.get('kind'))
        instances.append(row)
        if state in ('missing','unknown','pending_pins'):
            by_key[key].append(p['id'])
    return dict(design=source_revision(graph),source=graph.get('source_sha256'),instances=instances,
                counts=dict(counters),groups=list(by_key.values()),missing=sum(map(len,by_key.values())),
                unresolved_erc=[e for e in graph.get('erc',[]) if e.get('severity')=='error'
                                and e.get('code')!='unsupported-model'])


def canon(role,kind):
    x=norm(role)
    if kind in ('OP','COMP'):
        return {'plus':'PLUS','minus':'MINUS','vp':'VP','vn':'VN','out':'OUT'}.get(polarity(x))
    if kind=='DIODE_ARRAY':
        return None
    if kind in ('D','SCHOTTKY','ZENER','TVS','LED'):
        return {'+':'A','-':'K','ANODE':'A','C':'K','CATHODE':'K','A':'A','K':'K'}.get(x)
    if kind in ('LDO','LDO_EN','BUCK','REF','CHARGE','PMIC'):
        return {'VIN':'IN','VOUT':'OUT','CE':'EN','VN':'GND','VSS':'GND','G':'GND'}.get(x,x if x in ('IN','OUT','GND','EN') else None)
    return x if x in TYPES[kind]['ports'] else None


def pin_plan(graph,pid,kind,mapping=None,*,replacement=None,proof=None):
    """An op-amp channel may reuse supply pins of its own physical package only."""
    from .pin_reader import pin_audit
    from .assembly import SCHEMES,port_for
    p=target(graph,pid)
    ident=identity(p)
    roles=TYPES[kind]['ports']
    family=family_name(ident['mpn'])
    peers=[p]
    channel=None
    problems=[]
    warnings=[]
    if kind in ('OP','COMP') and family in MAPS:
        banks,vp,vn=MAPS[family]
        local=set(p.get('pin_numbers',[]))
        channels=[bank for bank in banks if {str(n) for n in bank}<=local]
        if len(channels)!=1:
            problems.append('通道无法唯一定位。请拆分多通道实例并核对正负输入。')
        else:
            a,b,y=channels[0]
            channel=dict(zip(roles,map(str,(a,b,vp,vn,y))))
            if replacement and family_name(replacement)!=family:
                alt=MAPS.get(family_name(replacement))
                if not alt or alt!=MAPS[family]:
                    problems.append('替代件的通道或供电脚序不能确认与原封装一致。请先核对脚表。')
            siblings=[x for x in graph['parts'] if x['ref']==p['ref'] and x.get('id')!=pid]
            for other in siblings:
                oid=identity(other)
                if (not ident['sku'] or oid['sku']!=ident['sku'] or
                        oid['package']!=ident['package'] or oid['manufacturer']!=ident['manufacturer'] or
                        family_name(oid['mpn'])!=family):
                    problems.append('同一位号的封装、料号或供电归属冲突，不能共用电源脚。')
                    continue
                if oid['mpn']!=ident['mpn']:
                    warnings.append('同封装单元的型号后缀有差异，确认实物完整型号后方可采用。')
                peers.append(other)
    physical={}
    for item in peers:
        nums=item.get('pin_numbers',[])
        meta=(item.get('sourceMetadata') or {}).get('pins',[])
        if not nums or len(nums)!=len(item['nets']) or len(nums)!=len(item.get('pin_roles',[])):
            problems.append('物理脚号、网络或功能脚不完整。')
        for j,(number,role,net) in enumerate(zip(nums,item.get('pin_roles',[]),item['nets'])):
            number=str(number)
            if number in physical or not number or not net:
                problems.append('脚号重复、缺号或断网，请核查符号和封装。')
            pad=meta[j] if j<len(meta) else {}
            if pad.get('number') and str(pad['number'])!=number:
                problems.append('符号脚与来源脚号冲突，请核对封装。')
            board_pins=graph.get('board_evidence',{}).get('pins',{}).get(item['id'],[])
            board_pin=next((v for v in board_pins if v['number']==number),None)
            confirmed_pad=board_pin['number'] if board_pin else None
            if board_pin and not board_pin['agrees'] and board_pin['net'] and not net.startswith('N_auto_'):
                warnings.append(f"{number} 脚原图网络 {net} 与 PCB {board_pin['net']} 不同，请核查装配。")
            symbol=pad.get('name') or role
            no_wire=bool(pad.get('nc'))
            unused=norm(symbol) in ('NC','N/C','NO_CONNECT','DNC','N.C.')
            if no_wire and not unused:
                connected=any(net in q['nets'] and q['id']!=item['id'] for q in graph['parts']) or any(
                          w.get('net')==net for w in graph.get('wires',[]))
                if connected or board_pin and board_pin.get('net'):
                    problems.append(f'{number} 脚有不接线标记但仍存在原图或板上连接。')
                else:
                    warnings.append(f'{number} 脚 {symbol} 在图中留空，保留实际端口，不作为器件内部 NC。')
            physical[number]=dict(number=number,role=role,symbol=symbol,no_wire=no_wire,net=net,id=item['id'],index=j,board=board_pin,
                                  position=(item.get('pins') or [None]*len(nums))[j],
                                  pad=confirmed_pad or pad.get('pad') or pad.get('padNumber'),nc=unused)
    suggested={}
    trace=pin_audit(dict(physical=physical),proof)
    if proof or kind in SCHEMES:
        for issue in trace['issues']:
            if 'PCB 网络' in issue and kind not in SCHEMES:
                warnings.append(issue)
            else:
                problems.append(issue)
        warnings.extend(trace['warnings'])
    functions={}
    for n,d in physical.items():
        if kind in SCHEMES:
            functions[n]=port_for(kind,d['symbol'],n)
            if not functions[n] and norm(d['symbol']) in ('',n,'PIN'+n) and proof:
                pin=proof.get('pins',{}).get(n)
                if pin and pin['state']=='row':
                    functions[n]=port_for(kind,pin['name'],n)
        else:
            functions[n]=canon(d['role'],kind) or canon(d['symbol'],kind)
        if d.get('no_wire') and not d['nc'] and functions[n] in (
                'IN','GND','VP','VDD','VN','BAT','PLUS','MINUS','FB','PROG','VIN'):
            problems.append(n+' 脚为必需供电或输入端，图中却标为不接线。请先核对设计。')
    for role in roles:
        match=[n for n,d in physical.items() if functions[n]==role]
        if len(match)==1:
            suggested[role]=match[0]
    if kind=='DIODE_ARRAY' and ident['mpn']=='BAV99S' and len(physical)==6:
        channel=dict(zip(roles,('1','2','3','4','5','6')))
        warnings.append('按 BAV99S 双路串联参考脚序提出候选。请查当前厂商版本的内部连接图。')
    if channel:
        suggested=channel
    elif len(physical)==len(roles) and kind in ('R','C','L','BEAD','SW','LOAD','CONN','SPEAKER','NTC','PTC','JUMPER'):
        suggested=dict(zip(roles,physical))
    mapping=suggested if mapping is None else mapping
    if not isinstance(mapping,dict) or any(not isinstance(v,str) for v in mapping.values()):
        raise ValueError('脚序必须为端口到物理脚号的映射')
    if set(mapping)!=set(roles) or len(set(mapping.values()))!=len(roles):
        problems.append('每个端口均需选择唯一物理脚号。')
    ignored=[]
    for n,d in physical.items():
        if not d['nc'] or n in mapping.values() or norm(d['role']) not in ('NC','N/C','NO_CONNECT'):
            continue
        if any(d['net'] in q['nets'] and q['id']!=d['id'] for q in graph['parts']) or any(w['net']==d['net'] for w in graph.get('wires',[])):
            problems.append('标注为 NC 的 '+n+' 脚仍与其他端口或线段连接。')
        else:
            ignored.append(n)
            warnings.append(n+' 脚明确为独立 NC，不加入电气端口。')
    if not channel and len(physical)-len(ignored)!=len(roles):
        problems.append('模型没有完整覆盖物理封装，请另选匹配模型或保留独立台架。')
    for role,num in mapping.items():
        pin=physical.get(num)
        if not pin or pin['nc']:
            problems.append(role+' 缺少可用物理脚或该脚为 NC。')
            continue
        actual=functions[num]
        if actual and actual!=role or channel and channel.get(role)!=num:
            problems.append(f"{role} 与 {num} 脚 {pin['role']} 的功能或极性相反。")
        if kind in SCHEMES and not actual:
            problems.append(f'{num} 脚未能独立确定功能，不能据此接入组合模型。')
        if pin['pad'] and str(pin['pad'])!=num:
            problems.append(f'{num} 脚对应的焊盘编号有冲突。')
    if not all(d.get('pad') for d in physical.values()):
        warnings.append('暂无独立 PCB 焊盘证据，只能用于原理图试算。')
    if kind=='CRYSTAL4':
        shells=[physical.get(mapping.get(k),{}).get('net') for k in ('CASE2','CASE4')]
        if not shells[0] or shells[0]!=shells[1] or norm(shells[0].split(':')[-1]) not in ('GND','DGND','AGND','0'):
            problems.append('晶体外壳脚必须同接已知参考地。')
    if kind=='MOS_P9':
        for terminal in ('S','D'):
            joined=[physical.get(mapping.get(role),{}).get('net') for role in roles if role.startswith(terminal)]
            if None in joined or len(set(joined))!=1:
                problems.append(terminal+' 组焊盘不在同一个原图网络，禁止自动并联。')
    if kind in VIRTUAL:
        problems.append('此类台架含虚拟端口，不能直接绑定实际芯片。')
    return dict(mapping=mapping,suggested=suggested,physical=physical,ignored=ignored,audit=trace,problems=list(dict.fromkeys(problems)),
                warnings=list(dict.fromkeys(warnings)),shared=bool(channel),ports=roles)


def matches(graph,part):
    ident=identity(part)
    if not all(ident[k] for k in ('mpn','manufacturer','package','pins')):
        return [part]
    return [x for x in graph['parts'] if identity(x)==ident and x['kind']==part['kind']
            and selectable(x)==selectable(part)]
