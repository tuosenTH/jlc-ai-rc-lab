"""Compare sets of DC operating conditions on a shared, adaptively sampled supply axis."""
from collections import Counter
from json import dumps

from .network_scan import classify, expand
from .power_network import SCOPE, evaluate, resolve
from .static_profiles import scenario_digest

FORMAT = 'rc-lab-network-window-v1'
MAX_RUNS = 768
MAX_TRACKS = 16
RESOLUTION_V = .0001
STATES = ('blocked', 'unknown', 'outside', 'inside')
BOUNDARY = ('共同满足仅表示在同一输入电压下，全部所选工况和模型组合均满足已设读数、已知电流上限'
            '及勾选的稳压要求。点间可能存在未发现的变化。对相邻有效点的状态变化或两端越界原因完全不同的区间补算，'
            '停算或待核处不推断边界。未计入负载和其他风险须另行核实。')


def prepare(data, cases, request):
    scan = request.get('scan')
    keys = {'case_indices', 'source', 'low_V', 'high_V', 'points', 'regulated'}
    if not isinstance(scan, dict) or set(scan) != keys or type(scan['regulated']) is not bool:
        raise ValueError('请指定参与对照的工况、外部电源、采样范围、点数及是否要求稳压。')
    ids = scan['case_indices']
    if (not isinstance(ids, list) or not 1 <= len(ids) <= len(cases)
            or any(type(i) is not int or not 0 <= i < len(cases) for i in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('请选择至少一个有效工况，工况不能重复。')
    ids = sorted(ids)
    groups = [resolve(data, request.get('models'))]
    if scan['regulated'] and not groups[0]:
        raise ValueError('要求维持稳压时请至少选择一颗带压差模型的稳压器。')
    if 'alternate' in request:
        groups.append(resolve(data, request['alternate']))
        if [c.part for _, c in groups[0]] != [c.part for _, c in groups[1]]:
            raise ValueError('两组方案须使用相同稳压器，只改变手册列。')
        if [c.column for _, c in groups[0]] == [c.column for _, c in groups[1]]:
            raise ValueError('对照方案至少需要一个不同的手册列。')
    if len(ids)*len(groups) > MAX_TRACKS:
        raise ValueError('工况与模型方案组合不能超过 16 条，请减少工况或仅算一组方案。')
    axis = {k:scan[k] for k in ('source', 'low_V', 'high_V', 'points')}
    for index in ids:
        try:
            grid, _ = expand(data, cases, dict(axis, case_index=index))
        except ValueError as exc:
            raise ValueError(cases[index]['name']+' · '+str(exc)) from exc
    return dict(scan, case_indices=ids), groups, [c['source_V'] for c in grid]


def violations(row, targets, regulated):
    """Give the direction of each failure so opposite sides of a narrow band differ."""
    items = []
    for i, (target, reading) in enumerate(zip(targets, row['point']['checks'])):
        if reading['status'] != 'outside':
            continue
        value = reading['value']
        lower = target['spec'].get('min')
        side = 'min' if lower is not None and value < lower else 'max'
        items.append(dict(key=f'target:{i}:{side}', label=target['label'], side=side,
                          unit=target['unit'], gap=-reading['margin']))
    for s in row['point']['stages']:
        net = s['net']
        if net in row['budget']['over'] and not any(
                t['spec']['metric'] == 'margin_mA' and t['spec'].get('net') == net and
                x['status'] == 'outside' and t['spec'].get('min') == 0
                for t, x in zip(targets, row['point']['checks'])):
            items.append(dict(key='current:'+net, label=net+' · 电流', side='max',
                              unit='mA', gap=-s['margin_mA']))
        device = row['devices'].get(s['id'])
        if regulated and device and device['state'] == 'dropout':
            items.append(dict(key='reg:'+s['id'], label=device['ref']+' · 稳压余量',
                              side='min', unit='mV', gap=-device['margin_mV']))
    return items


def compact(row, targets, regulated):
    flags = classify(row, targets, regulated)
    if not row['solved']:
        return dict(flags, violations=[], checks=[], stages=[], missing=[], dropout=[], netlist=None, input_mW=None)
    p, budget = row['point'], row['budget']
    stages = []
    for stage in p['stages']:
        model = row['devices'].get(stage['id'], {})
        fields = ('net', 'ref', 'basis', 'volts', 'mA', 'limit_mA', 'margin_mA', 'input_V',
                  'state', 'path_mV', 'loss_mW')
        stages.append(dict({k:stage[k] for k in fields}, margin_mV=model.get('margin_mV')))
        flags['cautions'].extend(model['ref']+' · '+item for item in model.get('cautions', []))
    return dict(flags, violations=violations(row, targets, regulated), checks=p['checks'], stages=stages, input_mW=p['input_mW'],
                missing=[m['ref'] for m in p['missing']], dropout=budget['dropout'],
                netlist=p['netlist'], node_map=p['node_map'])


def transition(a, b):
    return (not a['unknown'] and not b['unknown']
            and {a['status'], b['status']} == {'inside', 'outside'})


def needs_midpoint(a, b):
    if transition(a, b):
        return True
    if a['unknown'] or b['unknown'] or a['status'] != 'outside' or b['status'] != 'outside':
        return False
    left, right = ({x['key'] for x in p.get('violations', [])} for p in (a, b))
    return bool(left and right and left.isdisjoint(right))


def join(samples):
    # A missing solution must be visible even if a different track already failed.
    status = min((p['status'] for p in samples), key=STATES.index)
    return dict(status=status, unknown=any(p['unknown'] for p in samples),
                affected=[i for i, p in enumerate(samples) if p['status'] != 'inside'])


def summarize(axis, samples):
    spans, edges = [], []
    for i, p in enumerate(samples):
        if p['status'] == 'inside':
            if not spans or spans[-1]['end'] != i-1:
                spans.append(dict(start=i, low_V=axis[i]))
            spans[-1].update(end=i, high_V=axis[i])
        if i and transition(samples[i-1], p):
            width = axis[i]-axis[i-1]
            edges.append(dict(left=i-1, right=i, low_V=axis[i-1], high_V=axis[i],
                              entering=p['status']=='inside', resolved=width <= RESOLUTION_V+1e-12))
    stats = Counter(p['status'] for p in samples)
    return dict(counts={s:stats[s] for s in STATES}, spans=spans, edges=edges)


def sample_all(coarse, count, solve):
    """Share every midpoint. Refine individual transitions even with no coarse overlap."""
    results = {v:solve(v) for v in coarse}
    pending = list(zip(coarse, coarse[1:]))
    while pending:
        new = []
        for low, high in pending:
            if high-low <= RESOLUTION_V+1e-12:
                continue
            if not any(needs_midpoint(a, b) for a, b in zip(results[low], results[high])):
                continue
            if (len(results)+1)*count > MAX_RUNS:
                return results, True
            mid = (low+high)/2
            results[mid] = solve(mid)
            new.extend(((low, mid), (mid, high)))
        pending = new
    return results, False


def analyze(graph, data, cases, targets, context, request, store):
    scan, groups, coarse = prepare(data, cases, request)
    models = [[dict(part=c.part, column=c.column) for _, c in group] for group in groups]
    devices = [item for item, _ in groups[0]]
    params = dict(context, mode='window', models=models[0], scan=scan)
    if len(groups) > 1:
        params['alternate'] = models[1]
    tracks = [dict(case_index=i, name=cases[i]['name'], group=j)
              for i in scan['case_indices'] for j in range(len(groups))]
    size = 0

    def at(volts):
        nonlocal size
        samples = []
        for i in scan['case_indices']:
            single = dict(case_index=i, source=scan['source'], at_V=volts, points=1)
            current, _ = expand(data, cases, single)
            for group in groups:
                row = evaluate(graph, data, current[0], targets, group, store)
                samples.append(compact(row, targets, scan['regulated']))
        size += len(dumps(samples, ensure_ascii=False, allow_nan=False).encode())
        if size > 24*1024*1024:
            raise ValueError('对照记录超过 24 MiB，请减少工况或分段扫描。')
        return samples

    results, limited = sample_all(coarse, len(tracks), at)
    axis = sorted(results)
    for j, track in enumerate(tracks):
        samples = [results[v][j] for v in axis]
        track.update(samples=samples, **summarize(axis, samples))
    together = [join(results[v]) for v in axis]
    common = dict(samples=together, **summarize(axis, together))
    totals = Counter(p['status'] for rows in results.values() for p in rows)
    count = len(axis)*len(tracks)
    counts = dict(total=count, solved=count-totals['blocked'], blocked=totals['blocked'],
                  voltages=len(axis), extra=len(axis)-len(coarse), tracks=len(tracks),
                  common=common['counts']['inside'])
    return dict(format=FORMAT, revision=data['revision'], request=params,
                fingerprint=scenario_digest([FORMAT, params, devices, RESOLUTION_V, MAX_RUNS]),
                scope=BOUNDARY+SCOPE, counts=counts, devices=devices, targets=targets, tracks=tracks,
                axis=axis, coarse=[axis.index(v) for v in coarse], common=common, limited=limited,
                resolution_V=RESOLUTION_V, max_runs=MAX_RUNS)


def preview(result, offset):
    """Compact MCP summary, with one voltage step per row and at most four rows."""
    rows = []
    for i in range(offset, min(offset+4, len(result['axis']))):
        rows.append(dict(source_V=result['axis'][i], **result['common']['samples'][i],
                         statuses=[t['samples'][i]['status'] for t in result['tracks']]))
    return dict(scan=result['request']['scan'], limited=result['limited'],
                tracks=[{k:t[k] for k in ('name', 'case_index', 'group')} for t in result['tracks']],
                models=result['request']['models'], alternate=result['request'].get('alternate'),
                edges=result['common']['edges'][:16], edge_count=len(result['common']['edges']),
                spans=result['common']['spans'][:16], span_count=len(result['common']['spans']),
                total=len(result['axis']), rows=rows)
