"""Recompute each DC reference on the server before accepting a measurement sheet."""
from math import isfinite

from .static_profiles import original, scenario_digest
from .static_matrix import analyze, point as review_point
from .static_plan import plan
from .static_review import Review
from .static_readings import evaluate
from . import static_contacts

MAX_PROBES = 16
SCOPE = ('差值为录入值减仿真值。绝对偏差不超过“绝对容差 + |仿真值| × 相对容差%”时记为偏差在限内。'
         '未设容差只列差值。零基准不计算相对偏差。浮空、未接入和停算保留为空。'
         '仅对照指定的简化直流工作点，不能据此判定整机通过。实物来源由录入者标注，软件不校准仪表。')
SIDES = {'single': '单个场景', 'before': '原工况', 'after': '试算副本', 'ldo': '压差模型', 'network': '多路供电'}


def contexts(graph, data, request, store):
    """Never use a posted voltage, result, formula or topology patch as a reference."""
    single = 'scenario' in request
    if single == ('matrix' in request):
        raise ValueError('请选择一个场景或一份工况清单。')
    side = request.get('side', 'single' if single else 'before')
    if 'models' in request or side == 'network':
        if side != 'network' or 'models' not in request or {'regulation','focus_resistor'} & request.keys():
            raise ValueError('多路供电测点须确认模型清单，不能叠加其他试算。')
        from .static_regulation import run
        item = 'scenario' if single else 'matrix'
        params = {item:request[item], 'mode':'network', 'models':request['models']}
        if 'scan' in request:
            params['scan'] = request['scan']
        result = run(graph, params, store)
        rows = [dict(scenario=request[item])] if single else result['request']['matrix']['cases']
        if 'scan' in request:
            from .network_scan import expand
            rows, _ = expand(data, rows, request['scan'])
        cases = [dict(name=c['name'], scenario=r['scenario'],
                      point=c['point'] or dict(solved=False, blocked=c['blocked']))
                 for c, r in zip(result['cases'], rows)]
        return side, cases, result['targets'], result['change']
    if 'regulation' in request or side == 'ldo':
        if side != 'ldo' or 'regulation' not in request or 'focus_resistor' in request:
            raise ValueError('压差模型测点须指定位号和压差列，不能混合其他试算。')
        from .static_regulation import run
        item = 'scenario' if single else 'matrix'
        result = run(graph, {item:request[item], 'model':request['regulation']}, store)
        cases = [dict(name=c['name'], scenario=c['before']['scenario'], point=c['after'] or
                      dict(solved=False, blocked=c['blocked'])) for c in result['cases']]
        return side, cases, result['targets'], result['change']
    if single:
        if side != 'single':
            raise ValueError('单个场景不区分原工况和试算副本。')
        scenario = original(data, request['scenario'])
        review = Review(graph, scenario, store, template=data)
        point = review_point(review, [])
        return side, [dict(name='当前场景', scenario=scenario, point=point)], [], None
    packet = request['matrix']
    if not isinstance(packet, dict) or packet.keys() - {'revision', 'cases', 'targets', 'trial', 'selection'}:
        raise ValueError('测点清单只接收原始工况、要求及可复验的试算标识。')
    if side not in ('before', 'after'):
        raise ValueError('请选择原工况或试算副本。')
    if side == 'before':
        packet = {k: v for k, v in packet.items() if k not in ('trial', 'selection')}
    result = analyze(graph, packet, store)
    change = result['change']
    if side == 'after' and not change:
        raise ValueError('还没有可复核的试算改动。')
    cases = []
    for item in result['cases']:
        point = item.get(side) or dict(solved=False, blocked=item.get('trial_blocked') or '试算未取得工作点。')
        cases.append(dict(name=item['name'], scenario=item['before']['scenario'], point=point))
    return side, cases, result['targets'], change


def defaults(data, cases, targets, pads, focus=None):
    """Select a few relevant points. A user may override them, including an unsolved net."""
    proposed = []
    ground = cases[0]['scenario']['ground']
    nets = set(data['nets'])
    sources = {s['net'] for c in cases for s in c['scenario']['sources'] if s['net'] in nets}
    by_id = {r['id']: r for r in data['items']}
    observed = set().union(*(set(c['point'].get('volts', {})) for c in cases))
    def add(item):
        if item not in proposed and len(proposed) < 10:
            proposed.append(item)
    def volts(net, ref=ground):
        if net in nets and ref in nets and net != ref:
            add(dict(kind='voltage', a=net, b=ref))
    if focus is not None:
        row = by_id.get(focus) if isinstance(focus, str) else None
        if not row or row['kind'] != 'R' or len(set(row['nets'])) != 2:
            raise ValueError('请指定原图上两端网络不同的电阻。')
        volts(*row['nets'])
        add(dict(kind='resistor', id=focus))
    for target in targets:
        spec = target['spec']
        kind, pid = spec['metric'], spec.get('id')
        if kind in ('node_V', 'clamp_mA'):
            volts(spec['net'])
        elif kind in ('rail_mA', 'margin_mA') and spec['net'] in sources:
            add(dict(kind='rail', net=spec['net']))
        elif kind in ('part_mW', 'branch_mA') and by_id[pid]['kind'] == 'R':
            pair = by_id[pid]['nets']
            if len(set(pair)) == 2:
                volts(*pair)
                add(dict(kind='resistor', id=pid))
        elif kind == 'load_V':
            for c in cases:
                f = next((x for x in c['point'].get('flows', []) if x['id'] == pid and x['label'] == '工作负载'), None)
                if f:
                    volts(f['a'], f['b'])
        elif kind == 'gpio_mA':
            for pin in data['gpio_pins']:
                if pin['key'] == spec['pin']:
                    volts(pin['net'])
    for c in cases:
        for p in c['point'].get('gpio', []):
            volts(p['net'])
    for net in sorted(observed.intersection(pads))[:3]:
        volts(net)
    for c in cases:
        for v in c['point'].get('loads', []):
            f = next((f for f in c['point']['flows'] if f['id'] == v['id'] and f['label'] == '工作负载'), None)
            if f:
                volts(f['a'], f['b'])
    for net in sorted(sources):
        volts(net)
        add(dict(kind='rail', net=net))
    return proposed


def network_probes(parts, cases, models, proposed):
    """Prioritize rail voltages and CE even when the requested model is blocked."""
    ground = cases[0]['scenario']['ground']
    sources = [s for c in cases for s in c['scenario']['sources'] if s.get('role') != 'signal']
    nets = {s['net'] for s in sources}
    owners = list(dict.fromkeys([m['part'] for m in models] +
                                 [s['owner'] for s in sources if s.get('owner') in parts]))
    probes = []
    def add(probe):
        if probe not in probes:
            probes.append(probe)
    def voltage(a, b):
        if a and b and a != b:
            add(dict(kind='voltage', a=a, b=b))
    for owner in owners:
        q = parts[owner]['ports']
        voltage(q.get('out'), q.get('return'))
        voltage(q.get('enable'), q.get('return'))
    for s in sources:
        if not s.get('owner'):
            voltage(s['net'], ground)
    for owner in owners:
        q = parts[owner]['ports']
        voltage(q.get('supply'), q.get('return'))
        voltage(q.get('supply'), q.get('out'))
    for net in sorted(nets):
        add(dict(kind='rail', net=net))
    for probe in proposed:
        add(probe)
    return probes[:MAX_PROBES]


def validate_probes(data, cases, items):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_PROBES:
        raise ValueError(f'请指定 1 至 {MAX_PROBES} 个不同的测点。')
    nets = set(data['nets'])
    parts = {r['id']: r for r in data['items']}
    sources = {s['net'] for c in cases for s in c['scenario']['sources']}
    valid = []
    for item in items:
        if not isinstance(item, dict) or not all(isinstance(v, str) and v for v in item.values()):
            raise ValueError('测点需要明确的类型、端点或器件编号。')
        kind = item.get('kind')
        if kind == 'voltage':
            if set(item) != {'kind', 'a', 'b'} or item['a'] == item['b'] or not {item['a'], item['b']} <= nets:
                raise ValueError('电压测点需要原图上的两个不同网络。')
        elif kind == 'rail':
            if set(item) != {'kind', 'net'} or item['net'] not in sources or item['net'] not in nets:
                raise ValueError('边界电流只能选择该清单中实际设置的边界源。')
        elif kind == 'resistor':
            row = parts.get(item.get('id'))
            if set(item) != {'kind', 'id'} or not row or row['kind'] != 'R' or len(set(row['nets'])) != 2:
                raise ValueError('支路电流需要一个两端不同网的已识别电阻。')
        else:
            raise ValueError('仅支持两点间电压、边界电流和电阻支路电流。')
        if item in valid:
            raise ValueError('测点重复，请移除相同项目。')
        valid.append(item)
    return valid


def model_value(x):
    if x is None or not isfinite(x):
        return None
    # Match the decimal reference used for comparison and for the CSV.
    return float(f'{x:.12g}')


def reference(probe, case, parts, pads):
    point = case['point']
    kind = probe['kind']
    value = None
    missing = []
    if kind == 'voltage':
        a, b = probe['a'], probe['b']
        unit, label = 'V', '端间电压'
        volts = point.get('volts', {})
        if a in volts and b in volts:
            value = volts[a] - volts[b]
        reason = '端点浮空、未接入或没有可靠的电位。'
    elif kind == 'rail':
        net = probe['net']
        a, b, unit = '边界源', net, 'mA'
        label = '边界电流'
        source = next((s for s in case['scenario']['sources'] if s['net'] == net), None)
        stage = next((r for r in point.get('stages', []) if r['net'] == net), None)
        reason = '此工况未设置该边界源，或未取得电源电流。'
        if source:
            a = ('外部信号' if source.get('role') == 'signal' else
                 parts[source['owner']]['ref']+' 输出' if source.get('owner') in parts else '外部电源')
        if source and stage:
            missing = [parts[k]['ref'] for k in stage['missing_ids'] if k in parts]
            if stage['mA'] == 0 and stage['missing_ids']:
                reason = '已计支路电流为零，但此边界有未建模支路，不能作为总电流基准。'
            else:
                value = stage['mA']
    else:
        row = parts[probe['id']]
        a, b = row['nets']
        unit, label = 'mA', row['ref']+' 支路电流'
        flows = [f for f in point.get('flows', []) if f['id'] == probe['id'] and f['label'] == '']
        if len(flows) == 1 and {flows[0]['a'], flows[0]['b']} == {a, b}:
            value = flows[0]['mA'] * (1. if flows[0]['a'] == a else -1.)
        reason = '电阻未接入、已改为其他功能或没有唯一支路电流。'
    value = model_value(value)
    if not point['solved']:
        value = None
        reason = point.get('blocked') or '此工况未求解。'
    partial = point.get('outcome') != 'checked'
    if value is not None:
        reason = ('简化工作点有缺项、风险或待核条件。' if partial else '')
        if kind == 'rail' and partial:
            reason = '电源电流仅含已建模支路。整机读数可能包含额外负载。'
    if missing:
        reason += ' 未计入 ' + '、'.join(missing[:8]) + (f' 等 {len(missing)} 项。' if len(missing) > 8 else '。')
    return dict(a=a, b=b, label=label, unit=unit, model=value, reason=reason, partial=partial, missing=missing,
                pads_a=pads.get(a, []) if kind != 'rail' else [], pads_b=pads.get(b, []))


def build(graph, request, store=None):
    allowed = {'project', 'matrix', 'scenario', 'side', 'probes', 'origin', 'source', 'csv', 'records', 'sheet', 'focus_resistor', 'locate', 'regulation', 'models', 'loop_tolerance', 'scan'}
    if not isinstance(request, dict) or request.keys() - allowed:
        raise ValueError('测点表存在未知字段，不能上传预设的仿真读数或求解结果。')
    if 'scan' in request and request.get('side') != 'network':
        raise ValueError('本测点表仅接受多路供电扫描。')
    if 'loop_tolerance' in request and request.get('side') != 'network':
        raise ValueError('三项电压互校只用于多路供电测点。')
    if type(request.get('locate', False)) is not bool:
        raise ValueError('请明确是否需要图纸定位。')
    data = plan(graph)
    side, cases, targets, change = contexts(graph, data, request, store)
    contacts, pads = static_contacts.index(graph, change)
    parts = {r['id']: r for r in data['items']}
    focus = request.get('focus_resistor')
    proposed = request['probes'] if 'probes' in request else defaults(data, cases, targets, pads, focus)
    if side == 'ldo' and 'probes' not in request:
        q = parts[change['part']]['ports']
        pairs = [('supply','return'), ('out','return'), ('supply','out'), ('enable','return')]
        head = []
        for a, b in pairs:
            if q.get(a) and q[a] != q[b]:
                probe = dict(kind='voltage', a=q[a], b=q[b])
                if probe not in head:
                    head.append(probe)
        if any(s['net']==q['out'] for c in cases for s in c['scenario']['sources']):
            head.append(dict(kind='rail',net=q['out']))
        proposed = (head+[p for p in proposed if p not in head])[:10]
    if side == 'network' and 'probes' not in request:
        proposed = network_probes(parts, cases, change['models'], proposed)
    probes = validate_probes(data, cases, proposed)
    identity = dict(version=1, revision=data['revision'], side=side, change=change, probes=probes,
                    cases=[dict(name=c['name'], scenario=c['scenario']) for c in cases], targets=targets)
    key = 'DC-' + scenario_digest(identity)[:32]
    if 'sheet' in request and request['sheet'] != key:
        raise ValueError('图纸、工况或测点清单已改变，请核对后重新导出。')
    preferred = [p['id'] for p in probes if p['kind'] == 'resistor']
    if side == 'ldo':
        preferred.insert(0, change['part'])
    if side == 'network':
        preferred = [m['part'] for m in change['models']] + preferred
    records, states, nets = [], [], set()
    for i, case in enumerate(cases):
        point = case['point']
        states.append(dict(name=case['name'], solved=point['solved'], blocked=point.get('blocked', ''),
                           counts=point.get('counts', {}), ground=case['scenario']['ground'],
                           sources=case['scenario']['sources'], scenario_key=scenario_digest(case['scenario'])))
        for j, probe in enumerate(probes):
            details = reference(probe, case, parts, pads)
            first, last = static_contacts.pair(contacts, probe, details, parts, preferred, case)
            details.update(contact_a=first, contact_b=last)
            if probe['kind'] != 'rail':
                nets.add(details['a'])
            nets.add(details['b'])
            tag = 'P-' + scenario_digest([key, i, j, details['a'], details['b'], details['unit']])[:24]
            records.append(dict(sheet=key, id=tag, case=case['name'], side_label=change['label'] if side in ('ldo','network') else SIDES[side],
                                case_index=i, probe_index=j, **details))
    actual = evaluate(records, request)
    if side == 'network':
        from . import voltage_checks
        loops = voltage_checks.check(actual['rows'], data['ldos'], cases, change['models'],
                                     request.get('loop_tolerance', ''))
        actual['loops'] = loops
        actual['loop_csv'] = voltage_checks.report(loops, key, actual['origin_label'], actual['source'])
    if request.get('locate'):
        actual['drawing'] = static_contacts.drawing(graph, contacts, nets)
    context = 'scenario' if 'scenario' in request else 'matrix'
    provenance = {context:request[context]}
    if side == 'ldo':
        provenance['regulation'] = request['regulation']
    if side == 'network':
        provenance['models'] = change['models']
        if 'scan' in change:
            provenance['scan'] = change['scan']
    return dict(format='rc-lab-dc-readings-v1', sheet=key, revision=data['revision'], side=side,
                context=provenance, source_sha256=graph.get('source_sha256'),
                side_label=change['label'] if side in ('ldo','network') else SIDES[side], change=change, probes=probes, cases=states, status='review',
                scope=SCOPE, **actual)
