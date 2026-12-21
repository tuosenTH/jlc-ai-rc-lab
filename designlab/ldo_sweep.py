"""Sweep one external supply on private schematic copies. Every point is re-solved."""
from collections import Counter, deque
from copy import deepcopy

from .static_dc import number
from .static_profiles import scenario_digest
from .static_regulation import SCOPE, evaluate, selected

MAX_GRID = 1024
MAX_EXTRA = 48
RESOLUTION_V = .0001
GATES = ('nominal', 'percent98', 'minimum')
BOUNDARY = ('横轴为所选外部电源对参考地的电压。每个点独立求直流工作点，负载沿用相应工况的模型。'
            '区间两端是实际复算点，只在相邻有效点之间细分。可能漏掉采样点间的短暂变化。'
            '98% 取标称输出的 98%，所填下限只用于本次对照。')


def settings(scan, data):
    fields = {'source', 'low_V', 'high_V', 'minimum_V', 'points'}
    if not isinstance(scan, dict) or set(scan) != fields:
        raise ValueError('请指定扫描电源、起止电压、采样点数和输出下限。')
    net = scan['source']
    if not isinstance(net, str) or not net or net not in data['nets']:
        raise ValueError('请选择原图中实际存在的外部供电网络。')
    low, high = (number(scan[k], 1e-6, 1000) for k in ('low_V', 'high_V'))
    if high-low < .001-1e-12:
        raise ValueError('终点电压须比起点电压至少高 1 mV。')
    count = scan['points']
    if type(count) is not int or not 3 <= count <= 101:
        raise ValueError('每条曲线的等距采样点数须是 3 至 101 的整数。')
    return dict(source=net, low_V=low, high_V=high, minimum_V=number(scan['minimum_V'], 0, 1000), points=count)


def group_cases(cases, net):
    """Only merge scenarios that differ solely in the voltage being replaced."""
    groups = {}
    usable = 0
    for i, case in enumerate(cases):
        q = deepcopy(case['scenario'])
        hits = [s for s in q['sources'] if s['net'] == net]
        issue = ''
        if (len(hits) != 1 or net == q['ground'] or hits[0].get('owner')
                or hits[0].get('role', 'power') != 'power'):
            issue = '所选网络在该工况中不是唯一的外部供电，未改动该工况。'
        else:
            number(hits[0].get('volts'))
            del hits[0]['volts']
            usable += 1
        key = scenario_digest(q)
        groups.setdefault(key, dict(indices=[], names=[], issue=issue))
        groups[key]['indices'].append(i)
        groups[key]['names'].append(case['name'])
    if not usable:
        raise ValueError('只能扫描工况中唯一的外部电源，不能改变信号、参考地或稳压器输出。')
    return list(groups.values())


def at_voltage(scenario, source, value):
    return dict(scenario, sources=[dict(s, volts=value) if s['net'] == source else dict(s)
                                   for s in scenario['sources']])


def sample(graph, data, case, targets, device, curve, store, engine, cfg, voltage):
    """Keep compact numerical evidence, never use the ideal point as a fallback."""
    net = cfg['source']
    edited = dict(case, scenario=at_voltage(case['scenario'], net, voltage))
    unavailable = dict(source_V=voltage, solved=False, state='blocked')
    try:
        row = evaluate(graph, data, edited, targets, device, curve, store, engine=engine)
    except ValueError as exc:
        return dict(unavailable, blocked=str(exc)[:500])
    if not row['solved']:
        return dict(unavailable, blocked=row['blocked'])
    value, after = row['coupled'], row['after']
    if row['ideal']['upstream'] != net or value['upstream'] != net:
        return dict(unavailable, blocked='所选外部电源不是该稳压器直接且唯一的上游边界。请核对中间稳压级或其他供电。')
    root = next(s for s in after['stages'] if s['net'] == net)
    if root['mW'] < -1e-6:
        return dict(unavailable, blocked='所选外部电源吸收功率，不能据此判断正向供电余量。')
    fields = ('vin_V', 'out_V', 'enable_V', 'output_mA', 'input_mA', 'iq_mA', 'loss_mW', 'drop_mV',
              'margin_mV', 'residual_V', 'residual_A', 'missing_refs', 'cautions', 'bracket_mA', 'source')
    point = {k:value[k] for k in fields}
    point.update(source_V=voltage, solved=True, state=row['state'], blocked='',
                 path_mV=(voltage-value['vin_V'])*1000, source_mA=root['mA'],
                 source_margin_mA=root['margin_mA'], kcl_A=after['kcl_A'], checks=after['checks'],
                 risk=after['counts']['risk'], missing=after['counts']['missing'],
                 alerts=[dict(ref=f['ref'], reason=f['reason']) for f in after['findings']
                         if f['severity'] in ('high','critical')][:5],
                 meets=dict(nominal=row['state'] != 'dropout', percent98=not value['below_98'],
                            minimum=value['out_V'] >= cfg['minimum_V']-1e-9))
    return point


def transitions(points, gate):
    """Report observed transitions in both directions. Never infer across an invalid sample."""
    edges = []
    valid = [p['meets'][gate] for p in points if p['solved']]
    for i, (a, b) in enumerate(zip(points, points[1:])):
        if not a['solved'] or not b['solved'] or a['meets'][gate] == b['meets'][gate]:
            continue
        lo, hi = a['source_V'], b['source_V']
        edges.append(dict(left=i, right=i+1, low_V=lo, high_V=hi, rising=b['meets'][gate],
                          refined=hi-lo <= RESOLUTION_V+1e-12))
    gaps = len(valid) != len(points)
    status = ('unknown' if not valid else 'multiple' if len(edges)>1 else 'crossing' if edges
              else 'gaps' if gaps else 'above' if all(valid) else 'below')
    return dict(status=status, gaps=gaps, edges=edges)


def trace(grid, read, limit=MAX_EXTRA):
    """Breadth-first subdivision gives each observed change a share of the point budget."""
    samples = {}
    def take(x, kind):
        point = dict(read(x), kind=kind)
        samples[x] = point
        return point
    def split(a, b):
        return (a['solved'] and b['solved'] and a['meets'] != b['meets']
                and b['source_V']-a['source_V'] > RESOLUTION_V+1e-12)
    first = [take(x, 'grid') for x in grid]
    todo = deque((a,b) for a,b in zip(first, first[1:]) if split(a,b))
    while todo and len(samples)-len(grid) < limit:
        a,b = todo.popleft()
        mid = take((a['source_V']+b['source_V'])/2, 'refine')
        for left,right in ((a,mid),(mid,b)):
            if split(left,right):
                todo.append((left,right))
    points = [samples[x] for x in sorted(samples)]
    reasons = Counter(p['blocked'] for p in points if not p['solved'])
    return dict(points=points, solved=len(points)-sum(reasons.values()), blocked=sum(reasons.values()),
                reasons=[dict(reason=k,count=v) for k,v in reasons.items()], limited=bool(todo),
                gates={k:transitions(points,k) for k in GATES})


def common_boundaries(series, read):
    """Only report a joint bracket after checking each curve at both common voltages."""
    known = [{p['source_V']:p for p in s['points']} for s in series]
    extra = 0
    def check(i, v):
        nonlocal extra
        if v not in known[i]:
            known[i][v] = read(i,v)
            extra += 1
        return known[i][v]

    def gate(key):
        conditions = [s['gates'][key] for s in series]
        if any(t['gaps'] for t in conditions):
            return dict(status='gaps', reason='存在停算点，未合并各曲线的门限。')
        edges = [e for t in conditions for e in t['edges']]
        if any(not e['rising'] or not e['refined'] for e in edges):
            return dict(status='irregular', reason='存在反向变化、多次变化或粗区间，未确定共同门限。')
        if any(t['status']=='below' for t in conditions):
            return dict(status='below', reason='至少一条曲线在采样范围内始终未达到要求。')
        if not edges:
            return dict(status='above', reason='起点和其余采样点均达到要求。未向起点以下推算。')
        lo = max(e['low_V'] for e in edges)
        hi = max(e['high_V'] for e in edges)
        rows = []
        for i in range(len(series)):
            left,right = check(i,lo),check(i,hi)
            if not left['solved'] or not right['solved']:
                return dict(status='gaps', reason='共同端点复核停算。'+(left['blocked'] or right['blocked']))
            left_ok,right_ok = left['meets'][key],right['meets'][key]
            rows.append(dict(series=i, low_out_V=left['out_V'], high_out_V=right['out_V'],
                             low_met=left_ok, high_met=right_ok, low_risk=left['risk'], high_risk=right['risk']))
        limiting = [row['series'] for row in rows if not row['low_met']]
        if not limiting or not all(row['high_met'] for row in rows):
            return dict(status='conflict', reason='共同端点未能复现各曲线的变化，请缩小扫描范围后复核。')
        return dict(status='crossing', low_V=lo, high_V=hi, limiting=limiting, checks=rows)

    result = {k:gate(k) for k in GATES}
    if extra and any(not p['solved'] for group in known for p in group.values()):
        result = {k:dict(status='gaps', reason='共同端点复核存在停算点，未合并各曲线的门限。') for k in GATES}
    return result,extra


def sweep(graph, data, cases, targets, context, model, scan, store):
    cfg = settings(scan, data)
    if not isinstance(model, dict):
        raise ValueError('请指定稳压器与手册压差列。')
    both = model.get('column') == 'both'
    device, first = selected(data, dict(model, column='typ') if both else model)
    curves = [first]
    if both:
        curves.append(selected(data, dict(model, column='max'))[1])
    groups = group_cases(cases, cfg['source'])
    size = cfg['points']*len(groups)*len(curves)
    if size > MAX_GRID:
        raise ValueError(f'需要 {size} 个等距点，超过 {MAX_GRID} 个。请减少工况、压差列或采样点数。')
    lo, hi = cfg['low_V'], cfg['high_V']
    grid = [lo+(hi-lo)*i/(cfg['points']-1) for i in range(cfg['points'])]
    grid[-1] = hi
    from solver import StaticBatch
    engine = None
    def solve(lines, names):
        nonlocal engine
        if engine is None or engine.closed:
            engine = StaticBatch()
        return engine(lines, names)
    tasks = [(index,curve) for index in range(len(groups)) for curve in curves]
    def read(i,v):
        index,curve = tasks[i]
        group = groups[index]
        if group['issue']:
            return dict(source_V=v, solved=False, state='blocked', blocked=group['issue'])
        case = cases[group['indices'][0]]
        return sample(graph, data, case, targets, device, curve, store, solve, cfg, v)
    series = [dict(group=index,column=curve.column,**trace(grid,lambda v,i=i: read(i,v)))
              for i,(index,curve) in enumerate(tasks)]
    common, confirmations = common_boundaries(series,read)
    total = sum(len(s['points']) for s in series)
    solved = sum(s['solved'] for s in series)
    counts = dict(cases=len(cases), groups=len(groups), curves=len(series), grid=size, extra=total-size,
                  total=total, solved=solved, blocked=total-solved, limited=sum(s['limited'] for s in series),
                  risk=sum(bool(p.get('risk')) for s in series for p in s['points']), confirmations=confirmations)
    request = dict(context, mode='sweep', scan=cfg, model=dict(model))
    return dict(format='rc-lab-ldo-sweep-v1', revision=data['revision'], request=request,
                fingerprint=scenario_digest(['rc-lab-ldo-sweep-v1',request,device['sheet']]),
                scope=BOUNDARY+SCOPE, device=device, targets=targets, groups=groups, series=series, common=common,
                resolution_V=RESOLUTION_V, counts=counts)


def preview(data, offset):
    """Paginate by curve. Full point arrays stay in the local result."""
    rows = []
    for s in data['series'][offset:offset+4]:
        rows.append(dict(names=data['groups'][s['group']]['names'], column=s['column'], solved=s['solved'],
                         blocked=s['blocked'], reasons=s['reasons'][:2], limited=s['limited'], gates=s['gates']))
    common = {k:{f:v for f,v in gate.items() if f!='checks'} for k,gate in data['common'].items()}
    return dict(scan=data['request']['scan'], source=data['device']['sheet']['url'], curves=rows, common=common,
                total=len(data['series']), resolution_V=data['resolution_V'])
