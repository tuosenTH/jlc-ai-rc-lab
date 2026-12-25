"""Joint DC power-tree analysis. All selected regulators share a single circuit solve."""
from collections import Counter

from .static_matrix import point
from .static_profiles import scenario_digest
from .static_regulation import (LABELS, conditions, coupled_values, preflight,
                                selected, terminal_values)
from .static_review import Review

FORMAT = 'rc-lab-power-network-v1'
SCOPE = ('所选稳压器在同一份直流网表内联立求解，沿用各工况接入的负载与静态电流。'
         '其他稳压输出保留原边界。压差只在 25 °C 手册点之间线性插值，最大值列插值没有全范围保证。'
         '任一所选模型不适用时整组停算，原边界读数只供排查。'
         '外部供电功率只合计外部电源的有符号端口功率，信号单列。电流余量仅覆盖已建模支路。'
         '未验证启动、温升、限流、控制时序和实际整机工作范围。')


def resolve(data, models):
    """Resolve only catalog IDs, before running any of the selected cases."""
    if not isinstance(models, list) or len(models) > 8:
        raise ValueError('请显式指定 0 至 8 颗稳压器，空清单仅核对原边界。')
    choices = {}
    for model in models:
        device, curve = selected(data, model)
        if curve.part in choices:
            raise ValueError('同一稳压器只能选一条压差曲线。')
        choices[curve.part] = (device, curve)
    # Order is a display and source identity detail, not a numerical input.
    return [choices[d['id']] for d in data['ldos'] if d['id'] in choices]


def reference(review, targets):
    """A compact diagnostic baseline. Never substitute its values for a blocked run."""
    original = point(review, targets)
    return {k:original[k] for k in ('solved', 'blocked', 'input_mW', 'signal_mW', 'stages', 'checks')}


def check_path(review, item):
    tree = review.result['power_tree']
    stage = next((s for s in tree['stages'] if s['id'] == item['id']), None)
    if not stage or stage['path'][0] not in tree['roots'] or set(stage['path']) & set(tree['unresolved']):
        return '上游路径未能完整回算到唯一外部供电。'
    by_net = {s['net']: s for s in tree['stages']}
    if any(by_net[n]['mW'] < -1e-6 for n in stage['path']):
        return '供电路径存在反灌，正向压差模型不适用。'
    return ''


def prerequisites(review, selection):
    issues = []
    for device, curve in selection:
        issue = preflight(review, device)
        if not issue:
            issue = check_path(review, device)
        if not issue:
            values = terminal_values(review, device)
            errors = conditions(values, device, final=False)
            if errors:
                # Help diagnose missing CE and a simultaneous current-range mismatch.
                # A current outside the table at the ideal point alone is not a veto.
                try:
                    curve.lookup(values['output_mA']/1000)
                except ValueError as exc:
                    errors.append('原边界下'+str(exc))
                issue = ' '.join(errors)
        if issue:
            issues.append(device['ref']+' · '+issue)
    return issues


def solved_devices(review, selection):
    devices, issues = {}, []
    for item, curve in selection:
        values = terminal_values(review, item)
        errors = conditions(values, item, final=True)
        path_issue = check_path(review, item)
        if path_issue:
            errors.append(path_issue)
        if errors:
            issues.append(item['ref']+' · '+' '.join(errors))
        else:
            devices[item['id']] = dict(coupled_values(review, item, values),
                                       column=curve.column, ref=item['ref'])
    return devices, issues


def ledger(review, solved, devices):
    """Distinguish external, signal and converted power; count conversion loss once."""
    by_net = {s['net']:s for s in solved['stages']}
    regulators = [s for s in by_net.values() if s['id']]
    for stage in solved['stages']:
        pid = stage['id']
        curve = devices.get(pid)
        stage['basis'] = (curve['column'] if curve else 'ideal' if pid else
                          'signal' if stage['role'] == 'signal' else 'external')
        stage['state'] = LABELS[curve['state']] if curve else ''
        stage['missing_refs'] = [review.rows[x]['ref'] for x in stage['missing_ids']]
        stage['path_mV'] = None
        if stage['parent'] and stage['input_V'] is not None:
            stage['path_mV'] = 1000*(by_net[stage['parent']]['volts']-stage['input_V'])
        stage['modules'] = next(r['modules'] for r in solved['rails'] if r['net'] == stage['net'])
    # Account at the schematic terminals. Series loss internal to a signal source
    # sits outside those terminals and is not part of the schematic power balance.
    loads = sum(f['mW'] for f in solved['flows'] if f['label'] != '上游回算')
    accounted = (solved['input_mW'] is not None and not solved['unresolved']
                 and all(s['loss_mW'] is not None for s in regulators))
    losses = sum(s['loss_mW'] for s in regulators) if accounted else None
    residual = None
    if accounted:
        residual = solved['input_mW'] + solved['signal_mW'] - loads - losses
    return dict(branch_mW=loads, conversion_mW=losses, residual_mW=residual,
                unresolved=solved['unresolved'],
                ideal=[s['net'] for s in regulators if s['basis']=='ideal'],
                over=[s['net'] for s in by_net.values()
                      if s['margin_mA'] is not None and s['margin_mA'] < -1e-6],
                reverse=[s['net'] for s in by_net.values() if s['role']=='power' and s['mW'] < -1e-6],
                dropout=[d['ref'] for d in devices.values() if d['state']=='dropout'])


def evaluate(graph, data, case, targets, selection, store):
    row = dict(name=case['name'], notes=case.get('notes', []), solved=False, blocked='',
               baseline=None, point=None, devices={}, budget=None)
    try:
        first = Review(graph, case['scenario'], store, template=data)
        row['baseline'] = reference(first, targets)
        if not first.result:
            return dict(row, blocked=first.blocked or '原边界未取得工作点。')
        changed = first
        if selection:
            issues = prerequisites(first, selection)
            if issues:
                return dict(row, blocked=' '.join(issues))
            curves = tuple(c for _, c in selection)
            changed = Review(graph, case['scenario'], store, template=data, regulation=curves)
            if not changed.result:
                reason = changed.blocked or '未取得可用工作点。'
                if len(selection) == 1:
                    reason = selection[0][0]['ref']+' · '+reason
                return dict(row, blocked=reason)
        devices, issues = solved_devices(changed, selection)
        if issues:
            return dict(row, blocked=' '.join(issues))
        solved = point(changed, targets)
        if selection:
            solved['partial'] = True
            if solved['outcome'] == 'checked':
                solved['outcome'] = 'partial'
        budget = ledger(changed, solved, devices)
        # Preserve evidence for independent replay and the server-side meter.
        keep = ('solved', 'blocked', 'volts', 'stages', 'loads', 'gpio', 'flows', 'counts',
                'checks', 'outcome', 'findings', 'missing', 'warnings', 'input_mW', 'signal_mW',
                'roots', 'kcl_A', 'netlist', 'node_map', 'iterations', 'partial', 'open_ids')
        compact = {k:solved[k] for k in keep}
        compact['opened'] = [changed.rows[i]['ref'] for i in solved['open_ids']]
        compact['findings'] = [{k:f[k] for k in ('severity','code','ref','reason','fix')}
                               for f in solved['findings']]
        return dict(row, solved=True, point=compact, devices=devices, budget=budget)
    except ValueError as exc:
        return dict(row, blocked=str(exc)[:750])


def summarize(rows):
    """Minima always identify the operating point and the rail, never mix units."""
    stats = Counter()
    worst, gaps = {}, {}
    def consider(key, value, name, net, direction=1):
        if value is not None and (key not in worst or direction*(value-worst[key]['value']) < 0):
            worst[key] = dict(value=value, case=name, net=net)
    for row in rows:
        if not row['solved']:
            continue
        p, budget, name = row['point'], row['budget'], row['name']
        stats['solved'] += 1
        stats['dropout'] += bool(budget['dropout'])
        stats['over'] += bool(budget['over'])
        stats['risk'] += bool(p['counts']['risk'] or p['counts']['outside'])
        stats['missing'] += bool(p['missing'])
        stats['outside'] += bool(p['counts']['outside'])
        stats['unread'] += bool(p['counts']['unread'])
        stats['unresolved'] += bool(budget['unresolved'] or p['input_mW'] is None)
        consider('peak_mW', p['input_mW'], name, '', -1)
        for s in p['stages']:
            if s['role'] != 'power':
                continue
            consider('current_mA', s['margin_mA'], name, s['net'])
            if s['id'] in row['devices']:
                consider('headroom_mV', row['devices'][s['id']]['margin_mV'], name, s['net'])
        for gap in p['missing']:
            key = (gap['id'], gap['reason'])
            item = gaps.setdefault(key, dict(gap, cases=[], nets=[]))
            item['cases'].append(name)
            for s in p['stages']:
                if gap['id'] in s['missing_ids'] and s['net'] not in item['nets']:
                    item['nets'].append(s['net'])
    counts = {key:stats[key] for key in ('solved','dropout','risk','over','missing','outside','unread','unresolved')}
    counts.update(total=len(rows), blocked=len(rows)-stats['solved'])
    return counts, worst, sorted(gaps.values(), key=lambda t:(-len(t['cases']), t['ref']))


def network(graph, data, cases, targets, context, models, store, scan=None):
    selection = resolve(data, models)
    choices = [dict(part=c.part, column=c.column) for _, c in selection]
    sheets = [item for item, _ in selection]
    request = dict(context, mode='network', models=choices)
    change = dict(kind='network', models=choices, label='多路供电联算' if choices else '原边界供电核对',
                  fingerprint=scenario_digest([FORMAT, choices, sheets]))
    original_cases = cases
    if scan is not None:
        from .network_scan import expand
        cases, scan = expand(data, cases, scan)
        request['scan'] = scan
        change['scan'] = scan
        change['source_case'] = scenario_digest(original_cases[scan['case_index']])
        change['label'] = '多路供电扫描'
    rows = [evaluate(graph, data, case, targets, selection, store) for case in cases]
    grid = None
    if scan is not None:
        from .network_scan import inspect
        for row, case in zip(rows,cases):
            row['source_V'] = case['source_V']
        grid = inspect(rows, targets, scan, original_cases[scan['case_index']]['name'])
    counts, worst, gaps = summarize(rows)
    return dict(format=FORMAT, scope=SCOPE, revision=data['revision'], request=request,
                fingerprint=scenario_digest([FORMAT, request, sheets]), change=change, devices=sheets,
                targets=targets, cases=rows, counts=counts, worst=worst, gaps=gaps, grid=grid)


def preview(result, offset):
    cases = []
    for row in result['cases'][offset:offset+4]:
        summary = dict(name=row['name'], solved=row['solved'], blocked=row['blocked'])
        if row['solved']:
            p = row['point']
            fields = ('ref','net','parent','volts','mA','margin_mA','basis','state','missing_refs')
            summary.update(input_mW=p['input_mW'], counts=p['counts'], budget=row['budget'],
                           stages=[{k:s[k] for k in fields} for s in p['stages']])
        cases.append(summary)
    grid = result['grid']
    summary = None if not grid else {k:grid[k] for k in ('source','base','spans','counts','scope')}
    return dict(models=result['request']['models'], cases=cases, grid=summary,
                worst=result['worst'], total=len(result['cases']),
                gaps=result['gaps'][:8], gap_count=len(result['gaps']))
