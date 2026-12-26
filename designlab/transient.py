"""Bounded ngspice fixtures and piecewise-linear waveform measurements in SI."""
import math
import re

from dynamic_models import solve_case
from .scenario_timeline import expand, number, require


def check_rows(rows, stop_s=None):
    if len(rows) < 2 or len(rows[0]) < 2:
        raise ValueError('波形样本不足')
    prev = -math.inf
    for r in rows:
        if (len(r) != len(rows[0]) or not all(math.isfinite(x) for x in r)
                or r[0] <= prev):
            raise ValueError('采样时间须递增，波形须等宽且有限')
        prev = r[0]
    if stop_s is not None and not math.isclose(prev, stop_s, rel_tol=1e-7):
        raise ValueError('求解未到指定停止时间')


def _cross(rows, i, level, direction):
    for a, b in zip(rows, rows[1:]):
        up = a[i] < level <= b[i]
        down = a[i] > level >= b[i]
        if (up and direction != 'falling') or (down and direction != 'rising'):
            yield dict(time_s=a[0] + (b[0]-a[0]) * (level-a[i]) / (b[i]-a[i]),
                       direction='rising' if up else 'falling', level=level)


def crossings(rows, signal, level, direction='both'):
    """signal is the column index, or a key for row dictionaries."""
    if isinstance(signal, str):
        rows = [[r['time_s'], r[signal]] for r in rows]
        signal = 1
    check_rows(rows)
    if direction not in ('rising', 'falling', 'both') or not 1 <= signal < len(rows[0]):
        raise ValueError('交越方向或通道无效')
    return list(_cross(rows, signal, number(level, 'level'), direction))


def integral(rows, i, j=None):
    """Exact signed integral of a linear signal or product of two linear signals."""
    if j is None:
        return math.fsum((b[0]-a[0])*(a[i]+b[i])/2 for a, b in zip(rows, rows[1:]))
    return math.fsum((b[0]-a[0])*(a[i]*(2*a[j]+b[j])+b[i]*(a[j]+2*b[j]))/6
                     for a, b in zip(rows, rows[1:]))


def _duration(rows, i, low, high, direction):
    if high <= low:
        return None
    if direction == 'falling':
        low, high = high, low
    start = next(_cross(rows, i, low, direction), None)
    if start:
        for end in _cross(rows, i, high, direction):
            if end['time_s'] >= start['time_s']:
                return end['time_s'] - start['time_s']


def _settled(rows, i, target, tolerance):
    for k in range(len(rows)-1, -1, -1):
        a = rows[k]
        if abs(a[i]-target) > tolerance:
            if k == len(rows)-1:
                return None
            b = rows[k+1]
            bound = target + math.copysign(tolerance, a[i]-target)
            return a[0] + (b[0]-a[0])*(bound-a[i])/(b[i]-a[i])
    return rows[0][0]


def metrics(rows, probes, limits=None):
    """Labels exclude time. A declared target is required to claim settling."""
    labels = list(probes.values()) if isinstance(probes, dict) else list(probes)
    if rows and isinstance(rows[0], dict):
        rows = [[r['time_s'], *(r[n] for n in labels)] for r in rows]
    check_rows(rows)
    if len(set(labels)) != len(labels) or len(labels) != len(rows[0])-1:
        raise ValueError('波形列与探针不匹配')
    out = {}
    for i, name in enumerate(labels, 1):
        cfg = (limits or {}).get(name, {})
        peak = max(rows, key=lambda r: r[i])
        x = out[name] = dict(peak=peak[i], peak_time_s=peak[0], minimum=min(r[i] for r in rows),
                             last=rows[-1][i], mean=integral(rows, i)/(rows[-1][0]-rows[0][0]))
        if 'target' in cfg:
            target = number(cfg['target'], 'target')
            base = number(cfg.get('baseline', 0), 'baseline')
            tol = number(cfg.get('tolerance', .02*abs(target-base)), 'tolerance', 0)
            lo, hi = sorted((target, base))
            a, b = lo+.1*(hi-lo), lo+.9*(hi-lo)
            x.update(overshoot=max(0, peak[i]-target if target >= base else target-x['minimum']),
                     rise_time_s=_duration(rows, i, a, b, 'rising'),
                     fall_time_s=_duration(rows, i, a, b, 'falling'),
                     settling_time_s=_settled(rows, i, target, tol))
        if name.endswith('_A'):
            x['charge_C'] = integral(rows, i)
            if cfg.get('voltage'):
                x['energy_J'] = integral(rows, i, 1+labels.index(cfg['voltage']))
        if name.endswith('_W'):
            x['energy_J'] = integral(rows, i)
    return out


def pwl(points, stop):
    previous = -1
    parts = []
    for t, v in points:
        t = number(t, 'time_s', 0, stop)
        v = number(v, 'PWL')
        if (not parts and t != 0) or t <= previous:
            raise ValueError('PWL 必须从零开始并严格递增')
        parts.append(f'{t:.16g} {v:.16g}')
        previous = t
    if not parts:
        raise ValueError('缺少 PWL 数据')
    if len(parts) == 1:
        return parts[0].split()[1]
    return 'PWL(' + ' '.join(parts) + ')'


def levels(events, kind, net, stop, step):
    """Step at the event with a short explicit finite ramp, never beyond stop."""
    points = []
    for i, e in enumerate(events):
        v, t = e['values'][kind][net], e['time_s']
        if not points:
            points.append([0, v])
        elif points[-1][1] != v:
            until = events[i+1]['time_s'] if i+1 < len(events) else stop
            if t >= stop:
                raise ValueError('改变电平后须保留仿真时间')
            points.extend([[t, points[-1][1]], [t+min(step/1000, (until-t)/10), v]])
    return points


def solve(deck, stop_s, step_s, probes, events=None, *, limits=None, initial=False):
    """Trusted, internally constructed decks only. Never expose raw decks over HTTP."""
    stop = number(stop_s, 'stop_s', positive=True)
    step = number(step_s, 'step_s', high=stop, positive=True)
    lines = list(deck)
    for name, spec in (events or {}).items():
        if (not re.fullmatch('[vViI][a-zA-Z0-9_]+', name)
                or not re.fullmatch('[a-zA-Z0-9_]+', spec['node'])):
            raise ValueError('非法 PWL 源名或网络')
        lines.append(f"{name} {spec['node']} 0 {pwl(spec['points'], stop)}")
    case = solve_case('ngspice 瞬态', lines, probes, stop, step, initial=initial)
    rows = case['waveform']['rows']
    check_rows(rows, stop)
    case.update(metrics=metrics(rows, probes, limits),
                settings=dict(stop_s=stop, max_step_s=step, initial='UIC' if initial else 'DC'))
    return case


def rc_experiment(sc):
    require(sc, 'rc', 'stop_s', 'step_s')
    if len(sc['sources']) != 1 or len(sc['loads']) != 1:
        raise ValueError('RC 台架需要一条电源和一条负载')
    if any(c['kind'] not in ('source','load') for e in sc['events'] for c in e.get('changes',[])):
        raise ValueError('RC 台架仅接收电源与负载变化')
    p = sc['rc']
    require(p, 'r_ohm', 'c_F', 'initial_V')
    r = number(p['r_ohm'], 'R', positive=True)
    c = number(p['c_F'], 'C', positive=True)
    ic = number(p['initial_V'], 'initial_V')
    stop, step = sc['stop_s'], number(sc['step_s'], 'step_s', positive=True)
    events = expand(sc)
    src = levels(events, 'source', sc['sources'][0]['net'], stop, step)
    load = levels(events, 'load', sc['loads'][0]['net'], stop, step)
    case = solve([f'R1 src out {r}', f'C1 out 0 {c} IC={ic}'], stop, step,
                 {'src': 'input_V', 'out': 'output_V', 'vin#branch': 'source_A'},
                 {'Vin': dict(node='src', points=src), 'Iload': dict(node='out', points=load)},
                 limits={'output_V': dict(target=src[-1][1]-r*load[-1][1], baseline=ic)}, initial=True)
    return dict(cases=[case], assumptions=['单支路 RC、恒流负载、给定电容初压。电源支路电流正方向为流入电源。'],
                scope=['仅使用电源与负载事件，电平切换采用不超过最大步长千分之一的斜坡。'])
