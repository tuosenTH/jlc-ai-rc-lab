"""Independent, revision-locked DC reviews with a single reusable counterfactual."""
from collections import Counter
from copy import deepcopy
import json

from .inventory import digest
from .static_dc import number
from .static_fixes import apply_trial
from .static_plan import plan
from .static_profiles import MAX_CASES, original, profiles
from .static_review import Review

SCOPE = ('各工况为独立的简化直流计算。电源电流保留方向，仅合计所选外部电源的有符号功率。'
         '缺少负载时数值仅覆盖已接入支路。未验证固件、启动浪涌、时序或温升。')
METRICS = {
    'node_V': ('net', '节点电压', 'V'),
    'rail_mA': ('net', '电源或信号电流', 'mA'),
    'clamp_mA': ('net', '最大单结钳位电流', 'mA'),
    'margin_mA': ('net', '电流余量', 'mA'),
    'input_mW': ('', '外部供电功率', 'mW'),
    'load_V': ('id', '负载端电压', 'V'),
    'part_mW': ('id', '支路净吸收功率', 'mW'),
    'branch_mA': ('id', '单支路电流幅值', 'mA'),
    'gpio_mA': ('pin', '主动驱动电流幅值', 'mA'),
}
MAX_TARGETS = 12


def checked_targets(data, items):
    if not isinstance(items, list) or len(items) > MAX_TARGETS:
        raise ValueError(f'最多设置 {MAX_TARGETS} 项读数要求。')
    parts = {r['id']: r['ref'] for r in data['items']}
    pins = {p['key']: p['ref'] + ' / ' + p['role'] for p in data['gpio_pins']}
    result = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('metric'), str) or item['metric'] not in METRICS:
            raise ValueError('未知的读数类型。')
        metric = item['metric']
        attr, title, unit = METRICS[metric]
        if item.keys() - ({'metric', 'min', 'max'} | ({attr} if attr else set())):
            raise ValueError('读数要求字段与类型不符。')
        value = item.get(attr)
        if metric == 'clamp_mA' and isinstance(value, str) and value not in {
                p['mid'] for r in data['items'] if r['kind'] == 'D_ARRAY' for p in r['array']['paths']
        }:
            raise ValueError('请为钳位电流选择有手册脚序依据的阵列中点。')
        if attr:
            eligible = {'net': data['nets'], 'id': parts, 'pin': pins}[attr]
            if not isinstance(value, str) or value not in eligible:
                raise ValueError('读数要求中的网络、器件或 GPIO 无效。')
            title = (value if attr == 'net' else eligible[value]) + ' · ' + title
        low, high = item.get('min'), item.get('max')
        for bound in (low, high):
            if bound is not None:
                number(bound, -1e12, 1e12)
        if low is None and high is None or low is not None and high is not None and low > high:
            raise ValueError('请填写至少一项读数限制，并核对上下限。')
        result.append(dict(spec=deepcopy(item), label=title, unit=unit))
    return result


def reading(result, spec):
    if not result:
        return None
    metric, net = spec['metric'], spec.get('net')
    if metric == 'node_V':
        return result['volts'].get(net)
    if metric == 'clamp_mA':
        contacts = [d for part in result['arrays'] for d in part['junctions'] if d['mid'] == net]
        if contacts and all(d['mA'] is not None for d in contacts):
            return max(abs(d['mA']) for d in contacts)
        return None
    if metric == 'input_mW':
        return result['power_tree']['input_mW']
    if metric in ('rail_mA', 'margin_mA'):
        key = 'mA' if metric == 'rail_mA' else 'margin_mA'
        return next((s[key] for s in result['power_tree']['stages'] if s['net'] == net), None)
    if metric == 'load_V':
        return next((l['volts'] for l in result['loads'] if l['id'] == spec['id']), None)
    if metric == 'gpio_mA':
        return next((abs(p['mA']) for p in result['gpio'] if p['key'] == spec['pin'] and p['active']), None)
    array = next((r for r in result['arrays'] if r['id'] == spec['id']), None)
    if array:
        return array['mW'] if metric == 'part_mW' and array['known'] == 4 else None
    flows = [f for f in result['flows'] if f['id'] == spec['id'] and f['label'] != '上游回算']
    if metric == 'part_mW':
        return sum(f['mW'] for f in flows) if flows else None
    return abs(flows[0]['mA']) if len(flows) == 1 else None


def check_target(result, target):
    spec = target['spec']
    value = reading(result, spec)
    if value is None:
        return dict(value=None, margin=None, status='unknown')
    bounds = []
    if spec.get('min') is not None:
        bounds.append(value - spec['min'])
    if spec.get('max') is not None:
        bounds.append(spec['max'] - value)
    margin = min(bounds)
    return dict(value=value, margin=margin, status='outside' if margin < -1e-9 else 'inside')


def validate_cases(data, cases):
    if not isinstance(cases, list) or not 2 <= len(cases) <= MAX_CASES:
        raise ValueError(f'请提供 2 至 {MAX_CASES} 个工况。')
    names = set()
    rows = []
    for case in cases:
        if not isinstance(case, dict) or case.keys() - {'name', 'scenario', 'notes'}:
            raise ValueError('工况仅接受名称、场景和备注。')
        name, notes = case.get('name'), case.get('notes', [])
        if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 64
                or any(ord(c) < 32 for c in name) or name.strip().casefold() in names):
            raise ValueError('工况名需唯一，长度为 1 至 64 个字符。')
        names.add(name.strip().casefold())
        if not isinstance(notes, list) or len(notes) > 512 or not all(isinstance(n, str) and len(n) <= 500 for n in notes):
            raise ValueError('请核对工况备注。')
        q = original(data, case.get('scenario'))
        if rows and q['ground'] != rows[0]['scenario']['ground']:
            raise ValueError('同组工况需要使用相同的参考地。')
        rows.append(dict(name=name.strip(), scenario=q, notes=notes[:]))
    return rows


def point(review, targets, geometry=None):
    r = review.result
    report = review.report()
    checks = [check_target(r, t) for t in targets]
    # A missing value, including a floating node, stays unknown in both UI and exports.
    report.update(checks=checks, stages=[], roles=[], loads=[], netlist='', node_map={},
                  input_mW=None, signal_mW=None, iterations=None, partial=True, open_ids=[],
                  included=[], roots=[], unresolved=[], kcl_A=None, volts={}, flows=[], history=[], log=[])
    if r:
        if geometry is not None:
            from .dc_drawing import drawing
            layout = drawing(review.graph, r)
            report['annotations'] = {p['id']: p.pop('dc') for p in layout['parts']}
            if not geometry:
                geometry.update(layout)
            # The geometry is invariant. Only the electrical annotations change per point.
            report['applied'] = [{k: item[k] for k in ('id', 'function', 'kind', 'params', 'value',
                'source', 'edited', 'current_evidence', 'datasheet') if k in item} for item in r['applied']]
            report['alerts'] = r['alerts']
        tree = r['power_tree']
        for key in ('input_mW', 'signal_mW', 'roots', 'stages', 'unresolved', 'partial'):
            report[key] = tree[key]
        for key in ('netlist', 'node_map', 'iterations', 'loads', 'included', 'volts', 'flows', 'history', 'log'):
            report[key] = r[key]
        report['roles'] = [{key: p.get(key) for key in (
            'id', 'ref', 'kind', 'title', 'role', 'goal', 'expect', 'status', 'actual', 'reason', 'values',
            'source', 'fix', 'evidence')}
            for p in r['purposes']]
        report['open_ids'] = [pid for pid, row in review.rows.items() if row['kind'] == 'open']
        report['kcl_A'] = max((s['kcl_A'] for s in r['rails']), default=None)
    c = report['counts']
    c['outside'] = sum(v['status'] == 'outside' for v in checks)
    c['unread'] = sum(v['status'] == 'unknown' for v in checks)
    report['outcome'] = ('blocked' if not r else 'risk' if c['risk'] or c['outside']
                         else 'partial' if c['unknown'] or c['unread'] or c['missing'] or c['review']
                         or report['warnings'] or report['partial'] or report['open_ids'] else 'checked')
    return report


def trial_copy(before, change, kinds, store):
    """Apply exactly the selected change, not a fresh recommendation per operating point."""
    ids = [change[k] for k in ('resistor', 'part') if k in change]
    for pid in ids:
        row = before.rows[pid]
        if row['kind'] != kinds[pid] or row['kind'] in ('open', 'unknown'):
            raise ValueError(row['ref'] + ' 在该工况已被替代或设为开路，无法套用这项改动。')
        if before.raw[pid].get('pending_roles') or before.uncertain.intersection(row['nets']):
            raise ValueError(row['ref'] + ' 引脚或网络尚未确认。')
    if change['kind'] == 'resize' and before.rows[change['resistor']]['value'] != change['old_ohm']:
        raise ValueError('该工况对同一电阻另有改值，不能覆盖原工况。')
    if change['kind'] == 'pullup' and change['rail'] not in before.power:
        raise ValueError('该工况没有接入候选上拉所需的电源。')
    graph, scenario = deepcopy(before.graph), deepcopy(before.req)
    apply_trial(graph, scenario, change)
    scenario['revision'] = plan(graph)['revision']
    return Review(graph, scenario, store)


def differences(a, b):
    """Track persistent issues by evidence and location; changing digits alone is not a new defect."""
    import re
    def signature(f):
        wording = re.sub(r'(?<![a-zA-Z0-9_.])[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?', '#', f['reason'])
        return (f['code'], f['id'], f['ref'], f['net'], f['severity'], wording)

    def new(first, last):
        known = Counter(signature(f) for f in first['findings'])
        found = []
        for f in last['findings']:
            key = signature(f)
            if known[key]:
                known[key] -= 1
            elif f['severity'] in ('critical', 'high', 'review'):
                found.append(f['key'])
        return found

    return dict(added=new(a, b), removed=new(b, a),
                new_limits=[i for i, (x, y) in enumerate(zip(a['checks'], b['checks']))
                            if x['status'] != 'outside' and y['status'] == 'outside'],
                lost_readings=[i for i, (x, y) in enumerate(zip(a['checks'], b['checks']))
                               if x['value'] is not None and y['value'] is None],
                lost_ids=sorted(set(a['included']) - set(b['included'])))


def summarize(rows, field, targets):
    solved = [(row['name'], row[field]) for row in rows if row.get(field, {}).get('solved')]
    rails = {}
    inputs = {}
    target_ranges = [[] for _ in targets]
    for name, value in solved:
        if value['input_mW'] is not None:
            inputs.setdefault(tuple(sorted(value['roots'])), []).append((name, value['input_mW']))
        for s in value['stages']:
            key = (s['net'], s['role'], s['id'])
            rails.setdefault(key, []).append((name, s))
        for points, check in zip(target_ranges, value['checks']):
            if check['value'] is not None:
                points.append((name, check))
    def extreme(points, which=max):
        if not points:
            return None
        name, v = which(points, key=lambda item: item[1])
        return dict(name=name, value=v)

    def limits(points):
        return dict(low=extreme(points, min), high=extreme(points), samples=len(points))

    stages = []
    for (net, role, pid), points in rails.items():
        margins = [(name, s['margin_mA']) for name, s in points if s['margin_mA'] is not None]
        currents = [(name, s['mA']) for name, s in points]
        stages.append(dict(net=net, role=role, id=pid, **limits(currents), margin=extreme(margins, min),
                           margin_samples=len(margins), reverse=[n for n, s in points if s['mW'] < -1e-6],
                           gaps=[n for n, s in points if s['missing_ids']]))
    groups = [dict(roots=list(roots), **limits(points)) for roots, points in inputs.items()]
    checks = [dict(**limits([(n, x['value']) for n, x in points]),
                   worst=extreme([(n, x['margin']) for n, x in points], min),
                   outside=[n for n, x in points if x['status'] == 'outside']) for points in target_ranges]
    def count(key):
        return sum(bool(x['counts'][key]) for _, x in solved)
    return dict(total=len(rows), solved=len(solved), blocked=len(rows) - len(solved),
                risk=sum(bool(row.get(field, {}).get('counts', {}).get('risk')) for row in rows),
                outside=count('outside'), unknown=sum(
                    not row.get(field, {}).get('solved') or bool(row[field]['counts']['unread']) for row in rows),
                partial=sum(x['outcome'] == 'partial' for _, x in solved),
                missing=count('missing'), stages=stages, inputs=groups, targets=checks,
                max_kcl_A=max((x['kcl_A'] for _, x in solved if x['kcl_A'] is not None), default=None))


def validated(g, req):
    data = plan(g)
    if req.get('revision') != data['revision']:
        raise ValueError('原图或模型发生变化，请重新建立工况。')
    cases = validate_cases(data, req.get('cases'))
    targets = checked_targets(data, req.get('targets', []))
    packet = dict(revision=data['revision'], cases=cases, targets=[t['spec'] for t in targets])
    try:
        if len(json.dumps(packet, ensure_ascii=False, allow_nan=False).encode()) > 1_500_000:
            raise ValueError('工况清单过大，请减少工况或备注。')
    except (TypeError, OverflowError) as exc:
        raise ValueError('工况不能包含无效数值。') from exc
    return data, cases, targets, packet, digest(packet)[:24]


def analyze(g, req, store=None):
    data, cases, targets, _, key = validated(g, req)
    selected = req.get('trial')
    selection = req.get('selection')
    if selected is not None and selection is not None:
        raise ValueError('一次只能复算一项改动。')
    if selected is not None and (not isinstance(selected, dict) or set(selected) != {'batch', 'name', 'finding'}
                                 or selected['batch'] != key):
        raise ValueError('工况或读数要求已变化，请重新对比，再选择一项试算。')
    rows, reviews, choices = [], [], []
    geometry = {} if req.get('drawings') is True else None
    kinds = {p['id']: p['kind'] for p in data['items']}
    seen = set()
    for case in cases:
        review = Review(g, case['scenario'], store, template=data)
        reviews.append(review)
        row = dict(name=case['name'], notes=case['notes'], before=point(review, targets, geometry))
        rows.append(row)
        for finding in review.entries:
            change = finding.get('trial')
            if not change:
                continue
            identity = digest({k: v for k, v in change.items() if k not in ('basis', 'label')})
            if identity not in seen:
                seen.add(identity)
                choices.append(dict(batch=key, name=case['name'], finding=finding['key'],
                                    label=change['label'], basis=change['basis']))
    summary = dict(before=summarize(rows, 'before', targets))
    change = None
    if selection is not None:
        from .static_select import replay
        change = replay(g, data, cases, reviews, key, selection)
    elif selected is not None:
        source = next((x for x in choices if x['name'] == selected['name'] and x['finding'] == selected['finding']), None)
        if not source:
            raise ValueError('未找到该工况的可复算建议，不能直接传入改动。')
        index = next(i for i, row in enumerate(rows) if row['name'] == selected['name'])
        change = next(x['trial'] for x in reviews[index].entries if x['key'] == selected['finding'])
    if change is not None:
        for row, before in zip(rows, reviews):
            try:
                after = trial_copy(before, change, kinds, store)
            except ValueError as exc:
                row['trial_blocked'] = str(exc)[:750]
                continue
            row['after'] = point(after, targets, geometry if change['kind'] == 'resize' else None)
            row['changes'] = differences(row['before'], row['after'])
        summary['after'] = summarize(rows, 'after', targets)
        summary['new_risks'] = [r['name'] for r in rows if r.get('changes', {}).get('added')
                                or r.get('changes', {}).get('new_limits')]
        summary['lost'] = [r['name'] for r in rows if 'after' not in r or not r['after']['solved']
                           or r['changes']['lost_readings'] or r['changes']['lost_ids']]
    return dict(format='rc-lab-static-matrix-v1', batch=key, revision=data['revision'],
                status='review' if summary['before']['solved'] or summary.get('after', {}).get('solved') else 'blocked',
                scope=SCOPE, targets=targets, cases=rows, summary=summary, choices=choices,
                trial=selected, selection=selection, change=change, geometry=geometry or None)


def preview(data, offset=0):
    """Keep the chat response compact. Full per-case decks remain in the local record."""
    cases = []
    for row in data['cases'][offset:offset+4]:
        summary = dict(name=row['name'], trial_blocked=row.get('trial_blocked'))
        for kind in ('before', 'after'):
            if kind in row:
                r = row[kind]
                summary[kind] = {k: r[k] for k in ('solved', 'blocked', 'counts', 'outcome', 'checks', 'input_mW')}
                summary[kind]['stages'] = [{k: s[k] for k in ('net', 'mA', 'margin_mA')} for s in r['stages'][:8]]
                summary[kind]['findings'] = [f['reason'] for f in r['findings'][:3]]
        cases.append(summary)
    keys = ('total', 'solved', 'blocked', 'risk', 'outside', 'unknown', 'missing', 'max_kcl_A')
    metrics = {k: {s: v[s] for s in keys} for k, v in data['summary'].items() if k in ('before', 'after')}
    return dict(metrics=metrics, task=dict(cases=cases, choices=data['choices'][offset:offset+4],
        choice_count=len(data['choices']), batch=data['batch'], targets=data['targets'],
        new_risks=data['summary'].get('new_risks', []), lost=data['summary'].get('lost', [])))


def operate(action, graph, req, store=None):
    if action == 'static_profiles':
        return profiles(graph, req, store)
    return analyze(graph, req, store)
