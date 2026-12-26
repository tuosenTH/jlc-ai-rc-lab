"""Bounded startup experiments. Circuit identifiers are internal, never graph text."""
from copy import deepcopy

from .power import startup_stage
from .scenario_timeline import expand, number, prepare, report, require
from .static_supply import initial_point
from .transient import crossings, integral, pwl, solve


def _ramps(changes, rise, fall, stop, initial=0.):
    """Interrupt unfinished ramps at the old interpolated value."""
    pts = [[0., initial]]
    last = initial
    for t, value in changes:
        if value == last:
            continue
        if t >= stop:
            raise ValueError('控制变化后无有效时间窗')
        if pts[-1][0] > t:
            end, v = pts.pop()
            start, u = pts[-1]
            if t > start:
                pts.append([t, u+(v-u)*(t-start)/(end-start)])
        elif t > pts[-1][0]:
            pts.append([t, pts[-1][1]])
        duration = rise if value > pts[-1][1] else fall
        delta = min(stop-t, duration)
        pts.append([t+delta, pts[-1][1]+(value-pts[-1][1])*delta/duration])
        last = value
    return pwl(pts, stop)


def _command(row, events, stop):
    on = []
    for e in events:
        en = e['values'].get('enable', {}).get(row['net'], row['en_V'])
        state = float(en >= row['en_threshold_V'])
        if not on or state != on[-1][1]:
            on.append((e['time_s'], state))
    edge = (number(row.get('disable_s'), 'disable_s', positive=True)
            if any(not state for t, state in on[1:]) else row['soft_start_s'])
    command = _ramps([(t, row['target_V']*v) for t, v in on], row['soft_start_s'], edge, stop)
    enabled = _ramps(on, row['soft_start_s'], edge, stop)
    return command, enabled, next((t for t, v in on if v), None)


def build_case(graph, scenario):
    sc = prepare(graph, scenario)
    require(sc, 'rails', 'stop_s', 'step_s')
    stop = number(sc['stop_s'], 'stop_s', 1e-9, 100)
    step = number(sc['step_s'], 'step_s', stop/180000, stop/50)
    if not isinstance(sc['rails'], list) or not 1 <= len(sc['rails']) <= 12 or len(sc['sources']) != 1:
        raise ValueError('台架支持一条输入、1 至 12 条输出，禁止未建模的并联电源')
    origin = sc['sources'][0]
    require(origin, 'battery_ohm', 'wire_ohm', 'rise_s')
    rb = number(origin['battery_ohm'], 'battery_ohm', positive=True)
    rw = number(origin['wire_ohm'], 'wire_ohm', positive=True)
    rise = number(origin['rise_s'], 'rise_s', positive=True)
    events = expand(sc)
    source = origin['net']
    vin = [(e['time_s'], number(e['values']['source'][source], 'VIN', 0, 200)) for e in events]
    supply = _ramps(vin, rise, rise, stop)
    deck = [f'Vbat ideal 0 {supply}', f'Rbat ideal src {rb}', f'Rwire src vin {rw}', 'Vmon vin supply 0']
    probes = dict(ideal='battery_V', supply='VIN_V', **{'vmon#branch': 'input_A'})
    loads = {r['net']: r for r in sc['loads']}
    ins = {source: 'supply'}
    for i, rail in enumerate(sc['rails']):
        require(rail, 'net', 'input', 'kind')
        if rail['net'] in ins:
            raise ValueError('同一电源轨存在两个驱动')
        ins[rail['net']] = f'r{i}'
    outputs = set(ins)-{source}
    if set(loads) != outputs:
        raise ValueError('每条输出轨都需要唯一、显式的负载')
    requested = sc.get('required_order', [])
    if not isinstance(requested, list) or len(requested)!=len(set(requested)) or not set(requested)<=outputs:
        raise ValueError('上电顺序中存在未知或重复的电源轨')
    for event in events:
        for change in event.get('changes', []):
            if change['kind'] not in ('enable', 'source', 'load') or (
                    change['kind']=='enable' and change['target'] not in outputs):
                raise ValueError('上电场景仅支持已知电源、EN 和负载事件')
    dc = initial_point(graph, sc['static_scenario'], sc['ground']) if 'static_scenario' in sc else None
    parents = {r['net']: r['input'] for r in sc['rails']}
    rails = deepcopy(sc['rails'])
    starts = {}
    for i, row in enumerate(rails):
        net = row['net']
        parent, seen = net, set()
        while parent != source:
            if parent in seen or parent not in parents:
                raise ValueError('供电存在环路或缺少上游电源')
            seen.add(parent)
            parent = parents[parent]
        if row['kind'] not in ('rc', 'ldo', 'buck'):
            raise ValueError('仅支持 RC、LDO、平均降压模型')
        require(row, 'initial_V', 'esl_H', 'dropout_V', 'iq_A', 'en_V', 'reset_delay_s',
                'target_V', 'cap_F', 'esr_ohm', 'output_ohm', 'soft_start_s', 'limit_A',
                'en_threshold_V', 'brownout_V')
        if row['initial_V'] == 'static':
            if dc is None or net not in dc['volts']:
                raise ValueError('缺少可复算的直流初压 '+net)
            row['initial_V'] = dc['volts'][net]
        for k in ('initial_V', 'esl_H', 'dropout_V', 'iq_A', 'en_V', 'reset_delay_s'):
            row[k] = number(row.get(k), k, 0)
        for k in ('target_V', 'cap_F', 'esr_ohm', 'output_ohm', 'soft_start_s', 'limit_A',
                  'en_threshold_V', 'brownout_V'):
            row[k] = number(row.get(k), k, positive=True)
        if row['brownout_V'] >= row['target_V']:
            raise ValueError('欠压门限必须小于目标电压')
        if row['kind'] == 'buck':
            row['efficiency'] = number(row.get('efficiency'), 'efficiency', high=1, positive=True)
        row['floor_V'] = number(loads[net].get('floor_V'), 'floor_V', positive=True, high=row['target_V'])
        row['pin_F'] = number(loads[net].get('pin_F', None if row['esl_H'] else 0), 'pin_F',
                              0, positive=bool(row['esl_H']))
        command, enabled, starts[net] = _command(row, events, stop)
        values = [(e['time_s'], e['values']['load'][net]) for e in events]
        if len({v for t, v in values}) > 1:
            slew = number(loads[net].get('slew_s'), 'slew_s', positive=True)
            demand = _ramps(values, slew, slew, stop, initial=values[0][1])
        else:
            demand = str(values[0][1])
        deck.extend(startup_stage(i, ins[row['input']], row, command, demand, enabled))
        probes[f'r{i}'] = net+'_V'
        probes[f'vsense{i}#branch'] = net+'_A'
    if len(probes) != len(set(probes.values())):
        raise ValueError('电源轨名与输入探针重复')
    return dict(scenario=sc, deck=deck, probes=probes, rails=rails, starts=starts, static_point=dc)


def _windows(rows, index, level, delay):
    """Interpolate voltage crossings, then merge held resets including short recrossings."""
    stop = rows[-1][0]
    spans = []
    start = 0. if rows[0][index] < level else None
    for x in crossings(rows, index, level):
        if x['direction']=='falling' and start is None:
            start = x['time_s']
        elif x['direction']=='rising' and start is not None:
            spans.append(dict(start_s=start, end_s=x['time_s'], open=False))
            start = None
    if start is not None:
        spans.append(dict(start_s=start, end_s=stop, open=True))
    resets = []
    if not spans or spans[0]['start_s'] > 0:
        resets.append(dict(start_s=0., end_s=min(stop, delay), open=delay>=stop))
    for w in spans:
        end = w['end_s']+delay
        a = w['start_s']
        if resets and a <= resets[-1]['end_s']:
            a = resets.pop()['start_s']
        resets.append(dict(start_s=a, end_s=min(end, stop), open=w['open'] or end>=stop))
    return spans, resets


def _charge_to(rows, index, stop):
    if stop is None:
        return None
    segment = []
    for r in rows:
        if r[0] > stop:
            if segment:
                a, v = segment[-1]
                segment.append([stop, v+(r[index]-v)*(stop-a)/(r[0]-a)])
            break
        segment.append([r[0], r[index]])
    return integral(segment, 1)


def run(graph, scenario):
    model = build_case(graph, scenario)
    sc, rails = model['scenario'], model['rails']
    limits = {r['net']+'_V': dict(target=r['target_V']) for r in rails}
    limits['input_A'] = dict(voltage='VIN_V')
    case = solve(model['deck'], sc['stop_s'], sc['step_s'], model['probes'], limits=limits, initial=True)
    wf, m = case['waveform'], case['metrics']
    rows, labels = wf['rows'], wf['columns']
    brown, reset, release, rise, settle, ready, init = {}, {}, {}, {}, {}, {}, {}
    issues = []
    for rail in rails:
        net = rail['net']
        v = net+'_V'
        j = labels.index(v)
        init[net] = rail['initial_V']
        brown[net], reset[net] = _windows(rows, j, rail['brownout_V'], rail['reset_delay_s'])
        release[net] = None if reset[net][0]['open'] else reset[net][0]['end_s']
        rise[net] = m[v]['rise_time_s']
        settle[net] = m[v]['settling_time_s']
        threshold = rail['target_V']*.9
        points = crossings(rows, j, threshold, 'rising')
        ready[net] = 0 if rows[0][j] >= threshold else (points[0]['time_s'] if points else None)
        if model['starts'][net] is None or release[net] is None or ready[net] is None:
            issues.append(net+' 未完成使能、升压或复位释放')
        if any(w['start_s'] > 0 for w in brown[net]):
            issues.append(net+' 运行中欠压')
        if settle[net] is None:
            issues.append(net+' 在时窗内未稳定至目标 ±2%')
        labels.append(net+'_RESET_logic')
        for r in rows:
            r.append(int(not any(w['start_s'] <= r[0] < w['end_s'] or (w['open'] and r[0] >= w['end_s'])
                                 for w in reset[net])))
    order = sc.get('required_order', [])
    errors = [f'{a} 应先于 {b} 达到 90%' for a, b in zip(order, order[1:])
              if ready[a] is None or ready[b] is None or ready[a] >= ready[b]]
    t90 = max(ready.values()) if None not in ready.values() else None
    current = m['input_A']
    order_by = lambda d: sorted((k for k in d if d[k] is not None), key=d.get)
    diag = issues+errors
    result = dict(cases=[case], status='blocked' if diag else 'simulated',
                  diagnosis='、'.join(diag) or '给定负载和限流条件下，各轨完成上电。',
                  rail_rise_time=rise, peak_input_current=current['peak'], peak_time_s=current['peak_time_s'],
                  inrush_charge=_charge_to(rows, labels.index('input_A'), t90), charge_until_s=t90,
                  final_input_current_A=current['last'], brownout_window=brown, reset_windows=reset,
                  reset_time=release, enable_order=order_by(model['starts']), enable_time_s=model['starts'],
                  ready_order=order_by(ready), ready_time_s=ready, order_errors=errors, settling_time=settle,
                  static_point=model['static_point'], initial_V=init, violations=diag, measurement=None,
                  assumptions=['显式电池和线阻，单向限流，电容串联 ESR/ESL，降压按平均效率折算。',
                               '引脚电容并联在负载处，负载低于 floor_V 后按电压成比例衰减，EN 比较后线性软启动，复位为低有效逻辑。'],
                  unresolved=['未拟合芯片内部保护、反向通路及真实复位控制器。', '缺少独立示波器 VIN、各电源轨与 RESET 波形。'],
                  scope=['峰值单位 A，浪涌电荷为实算样本起点到全部输出首次达 90% 的输入电荷（C），含负载。'])
    if model['static_point'] and model['static_point']['missing']:
        result['unresolved'].append('直流初态仍有缺失模型，不能替代完整负载。')
    return report(sc, 'startup', '启动浪涌与复位', result)


def corners(graph, scenario, bounds):
    """Each supplied corner is an independently revisioned run, never a guessed tolerance."""
    results = {}
    for name, field in (('min_initial_V', 'initial_V'), ('max_load_A', 'current_A'), ('max_cap_F', 'cap_F')):
        require(bounds, name)
        sc = deepcopy(scenario)
        sc.pop('scenario_revision', None)
        changes = bounds[name]
        if set(changes) != {r['net'] for r in sc['rails']}:
            raise ValueError('角点需要覆盖所有输出轨')
        for row in sc['loads' if field=='current_A' else 'rails']:
            row[field] = changes[row['net']]
        if field=='current_A':
            for e in sc['events']:
                for c in e.get('changes', []):
                    if c['kind']=='load':
                        c['value'] = changes[c['target']]
        results[name] = run(graph, sc)
    return results


def compare_holdout(result, raw, metadata, training_ids=()):
    from .trace_validation import compare_trace
    columns = {'VIN_V': 'VIN_V'}
    for net in result['initial_V']:
        columns[net+'_V'] = net+'_V'
        columns[net+'_RESET_logic'] = net+'_RESET_V'
    return compare_trace(result, raw, metadata, columns, training_ids)
