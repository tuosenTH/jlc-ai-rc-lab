"""Exact piecewise-constant thermal RC with an optional case capacitance."""
from math import exp, expm1, log, sqrt

from .inventory import digest
from .scenario_timeline import label, number, require
from .static_power import dissipation, static_dissipation
from .trace_validation import compare_trace


def steady_state(power_W, theta_JA_C_per_W, ambient_C):
    return (number(ambient_C, 'ambient_C', -273.15) +
            number(power_W, 'power_W', 0)*number(theta_JA_C_per_W, 'Rtheta_JA', positive=True))


def _segment(j, c, power, r, a, cj, cc):
    """Temperatures above ambient. Each tuple holds DC, slow and fast coefficients."""
    b = r-a
    if not cc:
        slow, fast = -1/(r*cj), 0.
        junction = (power*r, j-power*r, 0.)
        case = tuple(t*b/r for t in junction)
    else:
        # det and trace of the two-node conductance/capacitance matrix.
        trace = 1/(a*cj)+(1/a+1/b)/cc
        det = 1/(a*b*cj*cc)
        fast = -.5*(trace+sqrt(max(0, trace*trace-4*det)))
        slow = det/fast

        def coefficients(initial, steady, derivative):
            delta = initial-steady
            u = (derivative-fast*delta)/(slow-fast)
            return steady, u, delta-u

        junction = coefficients(j, power*r, (power-(j-c)/a)/cj)
        case = coefficients(c, power*b, ((j-c)/a-c/b)/cc)

    def at(coeff, t):
        dc, u, v = coeff
        return dc + u*exp(slow*t) + v*exp(fast*t)

    def ambient_heat(t):
        dc, u, v = case
        return (dc*t+u*expm1(slow*t)/slow+(v*expm1(fast*t)/fast if fast else 0.))/b

    extrema = []
    for dc, u, v in (junction, case):
        if (u*slow)*(v*fast) < 0:
            extrema.append(log(-(v*fast)/(u*slow))/(slow-fast))
    return lambda t: (at(junction,t), at(case,t)), ambient_heat, extrema, -1/slow


def solve(power_trace, model, ambient_C):
    require(model, 'Rtheta_JA', 'Rtheta_JC', 'Ctheta', 'copper_mm2', 'pcb_factor',
            'limit_C', 'source', 'conditions', 'package')
    for k in ('source', 'conditions', 'package'):
        label(model[k], k)
    ambient = number(ambient_C, 'ambient_C', -273.15, 1000)
    limit = number(model['limit_C'], 'limit_C', -273.15)
    a = number(model['Rtheta_JC'], 'Rtheta_JC', positive=True)
    r = number(model['Rtheta_JA'], 'Rtheta_JA', positive=True)*number(model['pcb_factor'], 'pcb_factor', positive=True)
    number(model['copper_mm2'], 'copper_mm2', positive=True)
    if r <= a:
        raise ValueError('修正后的 Rtheta_JA 必须大于 Rtheta_JC')
    cj = number(model['Ctheta'], 'Ctheta', positive=True)
    cc = number(model.get('Ccase', 0.), 'Ccase', 0)
    if not isinstance(power_trace, list) or not 2 <= len(power_trace) <= 20001:
        raise ValueError('功率表需要 2 至 20001 个时间点')
    data = []
    for row in power_trace:
        t, w = (row['time_s'], row['power_W']) if isinstance(row, dict) else row
        t = number(t, 'time_s', 0)
        if (not data and t!=0) or (data and t<=data[-1][0]):
            raise ValueError('热功率从零秒开始，时间须严格递增')
        data.append([t, number(w, 'power_W', 0)])
    j = c = heat = released = 0.
    hit = 0. if ambient >= limit else None
    rows = [[0., data[0][1], ambient, ambient]]
    for (start, w), (stop, nxt) in zip(data, data[1:]):
        duration = stop-start
        heat += w*duration
        at, loss, extrema, tau = _segment(j, c, w, r, a, cj, cc)
        released += loss(duration)
        # Analytic extrema can fall between power transitions. The uniform grid is display only.
        knots = sorted({0., duration, *(x for x in extrema if 0 < x < duration)})
        if hit is None:
            for left, right in zip(knots, knots[1:]):
                if ambient+at(right)[0] >= limit:
                    for _ in range(60):
                        mid = (left+right)/2
                        if ambient+at(mid)[0] >= limit:
                            right = mid
                        else:
                            left = mid
                    hit = start+right
                    break
        n = max(1, min(128, 12000//len(data)))
        display = set(knots[1:])
        display.update(min(duration, 12*tau)*k/n for k in range(1, n+1))
        for dt in sorted(display):
            j, c = at(dt)
            t = stop if dt == duration else start+dt
            if t <= rows[-1][0]:
                continue
            rows.append([t, nxt if dt==duration else w, ambient+j, ambient+c])
    stored = cj*j+cc*c
    peak = max(rows, key=lambda x: x[2])
    case_peak = max(rows, key=lambda x: x[3])
    receipt = dict(source=model['source'], conditions=model['conditions'], sha256=digest(model))
    metrics = dict(Tj_peak=peak[2], Tj_peak_s=peak[0], Tcase_peak=case_peak[3], Tcase_peak_s=case_peak[0],
                   thermal_margin_C=limit-peak[2], time_to_limit=hit, limit_reached=hit is not None,
                   steady_state_C=steady_state(data[-1][1], r, ambient))
    return dict(**metrics, status='blocked' if hit is not None else 'simulated',
                model_evidence=receipt, model=dict(model), ambient_C=ambient, effective_Rtheta_JA=r,
                power_trace=data, energy=dict(input_J=heat, stored_J=stored, ambient_J=released,
                                             residual_J=heat-released-stored),
                cases=[dict(name='功耗与温度', metrics=metrics, waveform=dict(
                    columns=['time_s','power_W','Tj_C','Tcase_C'], rows=rows))],
                assumptions=['初始温度等于环境温度。功率按左端值保持，稳态指末值无限持续。',
                             '热阻按指定 PCB 因子修正，铜面积只说明适用条件。',
                             '结、壳各有热容。' if cc else '无壳热容，壳温按热阻分压估算。'],
                scope=['单器件集中参数模型，未计算整板流场、相邻器件热耦合或温度反馈。'],
                unresolved=['缺少独立热电偶或热像记录。'])


def experiment(graph, sc):
    opt = sc.get('thermal')
    require(opt, 'ambient_C', 'model', 'ref')
    ref = label(opt['ref'], '热源')
    stop = number(sc.get('stop_s'), 'stop_s', positive=True)
    count = opt.get('cycles', 1)
    if type(count) is not int or not 1 <= count <= 10000 or count*len(sc['events'])>20000:
        raise ValueError('热循环次数越界')
    period = stop/count
    choices = [k for k in ('power_W', 'device', 'static_id') if k in opt]
    if len(choices) != 1:
        raise ValueError('需指定唯一功率来源')
    if 'static_id' in opt:
        require(sc, 'static_scenario')
        if sc['static_scenario'].get('ground') != sc['ground'] or opt['static_id']!=ref:
            raise ValueError('热源或参考地与直流场景不匹配')
        power = static_dissipation(graph, sc['static_scenario'], ref)
    elif 'device' in opt:
        power = dissipation(opt['device']['kind'], opt['device'])
    else:
        power = number(opt['power_W'], 'power_W', 0)
    trace = []
    for k in range(count):
        p = power
        for e in sc['events']:
            if e['time_s'] >= period:
                raise ValueError('周期内事件必须早于周期末端')
            for ch in e.get('changes', []):
                if ch['kind'] == 'power' and ch['target'] == ref:
                    p = ch['value']
                else:
                    raise ValueError('热场景只接收该器件的热功率事件，须先把电气状态换算成热功率')
            trace.append([k*period+e['time_s'], p])
    trace.append([stop, trace[-1][1]])
    out = solve(trace, opt['model'], opt['ambient_C'])
    if 'worst_ambient_C' in opt:
        worst = number(opt['worst_ambient_C'], 'worst_ambient_C', opt['ambient_C'])
        r = solve(trace, opt['model'], worst)
        out['worst'] = r['cases'][0]['metrics'] | dict(ambient_C=worst)
        out['cases'].append(r['cases'][0] | dict(name='最高环境温度'))
        if r['limit_reached']:
            out['status'] = 'blocked'
    return out


def compare_holdout(result, raw, metadata, training_ids=()):
    return compare_trace(result, raw, metadata, {'Tcase_C': 'Tcase_C'}, training_ids)
