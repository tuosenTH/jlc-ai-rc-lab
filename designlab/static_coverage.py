"""Account for every schematic instance. Distinguish model availability from DC participation."""
from collections import Counter, defaultdict
import re

from .current_models import binding, condition_gaps, ti_sheet, ORIGINS
from .inventory import digest, norm
from .static_loads import MODES, catalog, suggest
from .static_plan import LOADS, REGS, ROLES, plan
from .static_profiles import original, scenario_digest
from .static_review import Review
from .static_supply import feed_reason, trace

FORMAT = 'rc-coverage-v1'
SCOPE = ('按图纸实例计数，同位号多单元分别列出。模型覆盖指已有可用的简化直流表达，含电容的直流开路、'
         '指定的等效负载和理想输出。用户指定开路、图纸端子不计入分母。参与求解另计。'
         '控制脚名仅作线索，路径不证明使能。缺项和未供电支路不能按零耗流处理。')
CONTROL = re.compile(r'(?:N?EN(?:ABLE|A)?\d*|CE\d*|SHDN|SHUTDOWN|SD|ON|ON/OFF|OE\d*|CHIP_PU|PWR_EN|PDN)(?:_N|_B)?')
POWER = re.compile(r'(?:[A-Z]*V(?:CC|DD|IO|BAT|BUS|SS)[A-Z0-9_]*|VIN\d*|[135]V[038]?|V[35]|[A-Z]*GND\d*)')


def pin_list(part):
    result = []
    for index,(role,net) in enumerate(zip(part.get('pin_roles',[]),part['nets'])):
        role = norm(role)
        code = role.strip('/~#! ')
        if CONTROL.fullmatch(code):
            kind = 'control'
        elif code in ROLES['return'] or 'GND' in code or 'VSS' in code:
            kind = 'return'
        elif code in ROLES['supply'] or POWER.fullmatch(code):
            kind = 'power'
        else:
            continue
        numbers = part.get('pin_numbers',[])
        result.append(dict(pin=str(numbers[index]) if index < len(numbers) else '?',role=role,net=net,kind=kind))
    return result


def levels(part,ldo,pin):
    ti = ti_sheet(part)
    if ti and pin['pin'] in [str(x) for x in ti['controls']]:
        return dict(low=ti['levels'][0],high=ti['levels'][1],supply=ti['supply_V'],active_low=ti['active_low'],
                    exclusive_min=ti['code']=='tps61023', control_max=ti['control_max_V'],
                    page=ti['page'],url=ti['url'],sha256=ti['sha256'])
    if ldo and 'enable_high_V' in ldo and ldo['pins'].get(pin['pin'])=='enable':
        return dict(low=ldo['enable_low_V'],high=ldo['enable_high_V'],active_low=False,
                    supply=[ldo['vin_min_V'],ldo['vin_max_V']],url=ldo['url'],page=ldo['table'],sha256=ldo['sha256'])


def control(review,row,part,pin,ldo,aliases,peers,gpio):
    net = pin['net']
    invalid = set(row['nets']) & review.uncertain or part.get('pending_roles')
    refs = [v for v in peers[net] if v['id'] != row['id']][:48]
    stop = set(review.drives) | {review.ground} | {p['net'] for p in review.pins.values() if p['mode'] not in ('z','release')}
    paths = [] if invalid else trace(net,stop,review.adj,review.raw,review.uncertain)
    spec = levels(part,ldo,pin)
    status,why = 'unknown','缺少已核对的控制极性或门限。'
    volts = (review.result or {}).get('volts',{})
    q = row['ports']
    def relative(n):
        if not invalid and n in volts and q.get('return') in volts:
            return volts[n]-volts[q['return']]
    value,supply = relative(net),relative(q.get('supply'))
    if row['kind']=='open':
        why = '场景已指定开路，不推断使能。'
    elif invalid:
        why = '引脚或连线待核。'
    elif not review.result:
        why = '场景停算，不能推断控制电压。'
    elif value is None:
        why = '控制脚或参考端电压未知，请核对驱动、上拉或下拉及 GPIO 状态。'
    elif spec:
        lo,hi = spec['supply']
        if (supply is None or not lo-1e-8 <= supply <= hi+1e-8
                or spec.get('exclusive_min') and supply<=lo+1e-8):
            why = '供电未知或超出门限适用范围。'
        elif value < -1e-8 or value > spec.get('control_max',supply)+1e-8:
            why = '控制电压超出核对范围。'
        elif value <= spec['low']+1e-8 or value >= spec['high']-1e-8:
            high = value >= spec['high']-1e-8
            status = 'on' if high != spec['active_low'] else 'off'
            why = ('高电平' if high else '低电平')+'，按门限推断'+('有效' if status=='on' else '无效')+'。'
            if pin['role'].startswith('OE'):
                why += '只判别该输出允许脚，不能推断整片关断。'
        else:
            why = '位于低、高门限之间，逻辑状态不确定。'
    aliases_found = sorted(aliases[net.split(':')[-1]]-{net})
    return dict(**pin,volts=value,supply_V=supply,status=status,reason=why,thresholds=spec,
                paths=paths,peers=refs,gpio=gpio.get(net,[]),other_nets=aliases_found)


def report(graph,request,store=None):
    replay = request.get('replay')
    if 'replay' in request:
        if (not isinstance(replay,dict) or replay.get('format')!=FORMAT or 'mode' not in replay
                or not isinstance(replay.get('scenario'),dict)
                or replay.get('revision')!=replay['scenario'].get('revision')
                or replay.get('scenario_key')!=scenario_digest(replay['scenario'])):
            raise ValueError('请选择完整的模型补全 JSON，输入或图纸版本已经变化。')
        # Only carry inputs across clients. Recompute every row, limit and current locally.
        request = dict(scenario=replay['scenario'],mode=replay['mode'])
    mode = request.get('mode','active')
    if not isinstance(mode,str) or mode not in MODES:
        raise ValueError('请选择工作、待机或低功耗。')
    data = plan(graph)
    scenario = original(data,request.get('scenario'),allow_empty_sources=True)
    review = Review(graph,scenario,store,template=data)
    result = review.result or {}
    used = set(result.get('included',[]))
    owners = {x['owner']:x['net'] for x in scenario['sources'] if x.get('owner')}
    rails = {x['net']:x['mA'] for x in result.get('rails',[])}
    missing = {x['id']:x['reason'] for x in result.get('missing',[])}
    warnings = defaultdict(list)
    for a in result.get('alerts',[]):
        if a.get('id') and a['severity'] != 'info':
            warnings[a['id']].append(a['reason'])
    ldos = {x['id']:x for x in data['ldos']}
    aliases,peers,gpio = defaultdict(set),defaultdict(list),defaultdict(list)
    for net in data['nets']:
        aliases[net.split(':')[-1]].add(net)
    for part in graph['parts']:
        for role,net in zip(part.get('pin_roles',[]),part['nets']):
            peers[net].append(dict(id=part['id'],ref=part['ref'],role=role))
    for pin in data['gpio_pins']:
        gpio[pin['net']].append(dict(ref=pin['ref'],role=pin['role'],key=pin['key'],
                                    mode=review.pins.get(pin['key'],{}).get('mode')))
    rows = []
    for base in data['items']:
        pid = base['id']
        part,row = review.raw[pid],review.rows[pid]
        p,q,k = row['params'],row['ports'],row['kind']
        pinmap = pin_list(part)
        sheet = ldos.get(pid,{}).get('sheet')
        controls = [control(review,row,part,pin,sheet,aliases,peers,gpio) for pin in pinmap if pin['kind']=='control']
        reasons = []
        ignored = k=='open' or part['kind']=='TERMINAL'
        chip = k in LOADS | REGS or bool(re.match(r'^(U|IC)\d',row['ref'],re.I))
        included = bool(result) and (pid in used or pid in owners or row.get('id') in result.get('upstream_A',{}))
        proof = row.get('current_evidence')
        options = []
        checks = {}
        ready = None
        origin = '未知'
        bound = None
        modeled = not ignored
        ambiguous = bool(set(row['nets']) & review.uncertain or part.get('pending_roles'))
        if ignored:
            origin = '端子' if part['kind']=='TERMINAL' else '指定开路'
        elif ambiguous:
            modeled = False
            reasons.append('先核对原图连线与脚序。')
        elif k == 'unknown':
            modeled = False
            if row['mpn']=='TPS61023DRLR':
                reasons.append('升压转换器，不能按线性稳压器回算。VIN 和 VOUT 的静态电流分列，不能合并为单路耗流。')
            else:
                reasons.append('缺少直流模型，请核对器件功能和脚序。'+('可在器件编辑区明确指定等效供电对。' if chip else ''))
        elif k in LOADS:
            manual = 'load' in scenario.get('edits',{}).get(pid,{})
            bound = binding(part,row)
            options = [] if manual else catalog(part)
            if q.get('supply') and q.get('return') and not bound:
                reasons.append('请核对型号、脚序、未连接标记及供电对，再绑定个人参数。')
            if review.result:
                checks = {v['key']:condition_gaps(part,row,v,result['volts'],review.rows) for v in options}
            modeled = (p.get('load_mA') is not None and bool(q.get('supply')) and bool(q.get('return'))
                       and q['supply']!=q['return'])
            if not modeled:
                key = suggest(options,mode)
                item = next((v for v in options if v['key']==key),None)
                reason = feed_reason(q,scenario,item,review.drives)
                if reason:
                    reasons.append(reason)
                if not item:
                    chosen = [v for v in options if v['mode']==mode]
                    if not options:
                        reasons.append('缺少模式耗流，请导入手册或录入个人参数。')
                    elif not chosen:
                        reasons.append('手册候选中没有当前建议模式，请切换模式或另补依据。')
                    else:
                        reasons.append('手册候选需逐项确认，详见各行测试条件。')
                        if checks and all(checks[v['key']] for v in chosen):
                            nearest=min(chosen,key=lambda v:len(checks[v['key']]))
                            reasons.extend(checks[nearest['key']])
                elif controls:
                    reasons.append('有控制脚，请先核对工作模式。')
                elif review.result and not reason and not item.get('binding') and bound and not checks.get(item['key']):
                    ready = item
            elif proof:
                personal = proof.get('personal')
                origin = '个人 · '+ORIGINS[personal['origin']] if personal else '手册候选' if proof['key'].startswith('web-') else '手册'
                if proof['mode']!=mode:
                    reasons.append('已采用的模式与当前筛选模式不同，原值保留。')
            else:
                origin = '估算 · 手填'
            if modeled and not included:
                reasons.append('已填写，当前场景未计入。')
            if q.get('sw') or q.get('out') and any(norm(n) in ('VO','VOUT','OUT','OUTPUT') for n in part.get('pin_roles',[])):
                reasons.append('只允许估算自身耗流，输出和功率通路需另建模型。')
        elif k in REGS:
            origin = '理想输出'
            modeled = p.get('target') is not None and all(q.get(v) for v in ('supply','return','out')) and p['enable']!='unknown'
            if not modeled:
                reasons.append('需确认输入、地、输出、电压及使能。')
            if p.get('iq_mA') is None:
                reasons.append('缺少静态电流。')
            if not sheet:
                reasons.append(ldos.get(pid,{}).get('reason') or '需核对功率转换模型。')
            elif pid in owners and owners[pid] in rails:
                current = rails[owners[pid]]
                low,high = sheet['points'][0]['mA'],sheet['points'][-1]['mA']
                if not low-1e-7 <= current <= high+1e-7:
                    reasons.append(f'已计负载 {current:g} mA 超出压差表 {low:g}–{high:g} mA，禁止外推。')
            if q.get('sw') and k=='LDO':
                modeled = False
                reasons.append('存在 SW 脚，请核对开关变换拓扑，不可直接套用线性稳压模型。')
        else:
            origin = '图纸标称' if k in ('C','R') and not row.get('edited') else '估算 · 简化模型'
            if p.get('state')=='unknown' or k=='ZENER' and p.get('vz') is None:
                modeled = False
                reasons.append('需填写状态或关键模型参数。')
            if k in ('OP','COMP','INV','TIMER','DRIVER'):
                reasons.append('内部耗流未回算。')
        for x in controls:
            if x['status']=='unknown':
                reasons.append(x['role']+' · '+x['reason'])
            elif k in REGS and p.get('enable') in ('on','off') and x['status']!=p['enable']:
                reasons.append('控制脚与假设使能状态矛盾。')
            if x['other_nets']:
                reasons.append('另有同名但不同网络的控制信号，未跨页合并。')
        if pid in missing:
            reasons.append(missing[pid])
        reasons.extend(warnings[pid])
        rows.append(dict(id=pid,ref=row['ref'],mpn=row['mpn'],page=row['page'],module=row['group_name'],
            kind=k,function=base['function'] if k==base['kind'] else row['source'],chip=chip,ignored=ignored,
            modeled=modeled,included=included,omitted=pid in missing,origin=origin,controls=controls,
            pins=pinmap,supply=q.get('supply'),return_net=q.get('return'),binding=bound,
            options=options,option_checks=checks,ready=ready,evidence=proof,configured_mA=p.get('load_mA'),
            actual_mA=p.get('load_mA') if included else None,output_mA=rails.get(owners.get(pid)),
            reasons=list(dict.fromkeys(reasons))))
    groups = defaultdict(list)
    for row in rows:
        groups[row['page']].append(row)
    def stats(items):
        valid = [r for r in items if not r['ignored']]
        return dict(total=len(items),eligible=len(valid),modeled=sum(r['modeled'] for r in valid),
                    included=sum(r['included'] for r in valid),chips=sum(r['chip'] for r in valid),
                    loads=sum(r['kind'] in LOADS for r in valid),applied=sum(r['actual_mA'] is not None for r in valid),
                    ready=sum(bool(r['ready']) for r in valid),omitted=sum(r['omitted'] for r in items),
                    controls=sum(len(r['controls']) for r in items),
                    unresolved=sum(x['status']=='unknown' for r in items for x in r['controls']))
    return dict(status='review',format=FORMAT,sheet=graph.get('sheet','原图'),scenario=scenario,
                scope=SCOPE,mode=mode,revision=data['revision'],scenario_key=scenario_digest(scenario),
                solved=bool(result),blocked=review.blocked,warnings=data['warnings'],counts=stats(rows),
                pages={k:stats(v) for k,v in groups.items()},origins=dict(Counter(r['origin'] for r in rows)),
                rows=rows,rails=result.get('rails',[]))


def demo():
    """A small, explicit test fixture, independent of customer schematics."""
    parts = []
    def add(ref,mpn,roles,nets,maker='',kind='UNSUPPORTED'):
        parts.append(dict(id=ref,ref=ref,kind=kind,value=mpn,pin_roles=roles.split(),nets=nets.split(),
            pin_numbers=[str(i+1) for i in range(len(nets.split()))],pending_roles=[],unresolved=[],
            sourceMetadata=dict(mpn=mpn,manufacturer=maker),dc_region=dict(source='frame',title='静态负载',key='supply')))
    add('U1','INA226AIDGST','VS GND IN+ IN- VBUS','3V3 GND 12V 12V 12V','TI')
    add('U2','TPS22918DBVR','VIN GND ON CT QOD VOUT','5V GND EN CT QOD AUX','TI')
    add('U3','DEMO-LOAD','VCC GND SHDN','3V3 GND CTRL')
    add('R1','10k','P N','5V EN',kind='R')
    add('C1','1u','P N','3V3 GND',kind='C')
    anchors = {
        'U1':((200,168),[(130,126),(130,210),(270,126),(270,168),(270,210)]),
        'U2':((630,168),[(550,126),(550,210),(550,168),(710,168),(710,210),(710,126)]),
        'U3':((200,430),[(130,388),(130,472),(270,430)]),
        'R1':((465,128),[(465,88),(465,168)]),
        'C1':((66,168),[(66,126),(66,210)])}
    wires=[]
    for part in parts:
        center,pins=anchors[part['ref']]
        part.update(x=center[0],y=-center[1],pins=[[x,-y] for x,y in pins])
    for net,points in [
        ('3V3',[(30,126),(66,126),(130,126)]), ('GND',[(30,210),(66,210),(130,210)]),
        ('12V',[(270,126),(340,126),(340,168),(340,210),(270,210)]), ('12V',[(270,168),(340,168)]),
        ('5V',[(465,88),(465,54),(510,54),(510,126),(550,126)]), ('EN',[(465,168),(550,168)]),
        ('GND',[(550,210),(490,210)]),('AUX',[(710,126),(795,126)]),('CT',[(710,168),(795,168)]),
        ('QOD',[(710,210),(795,210)]),('3V3',[(66,388),(130,388)]),('GND',[(66,472),(130,472)]),
        ('CTRL',[(270,430),(340,430)])]:
        for (x,y),(u,v) in zip(points,points[1:]):
            wires.append(dict(net=net,a=[x,-y],b=[u,-v]))
    return dict(sheet='静态模型补全 · 教学电路',parts=parts,wires=wires,issues=[],erc=[],teaching_fixture=True,
                nets=sorted({n for p in parts for n in p['nets']}),source_sha256=digest(parts))
