"""Expand one original case into a short, auditable, multi-rail DC test series."""
from copy import deepcopy

from .static_dc import number
from .static_profiles import MAX_CASES, original


def expand(data, cases, scan):
    fields = {'case_index', 'source', 'low_V', 'high_V', 'points'}
    single = isinstance(scan, dict) and set(scan) == {'case_index', 'source', 'points', 'at_V'}
    if not single and (not isinstance(scan, dict) or set(scan) != fields):
        raise ValueError('多路扫描需要基准工况、外部电源、起止电压与点数。')
    index, net, count = scan['case_index'], scan['source'], scan['points']
    if type(index) is not int or not 0 <= index < len(cases):
        raise ValueError('请在当前工况中选定扫描基准。')
    if single and (type(count) is not int or count != 1):
        raise ValueError('单点复算须明确指定一个电压，点数为 1。')
    if not single and (type(count) is not int or not 3 <= count <= MAX_CASES):
        raise ValueError(f'多路扫描点数应为 3 至 {MAX_CASES} 的整数。')
    if single:
        lo = hi = number(scan['at_V'], .000001, 1000)
    else:
        lo, hi = (number(scan[k], .000001, 1000) for k in ('low_V','high_V'))
    if not single and hi-lo < .001-1e-12:
        raise ValueError('扫描终点应比起点至少高 1 mV。')
    case = cases[index]
    q = case['scenario']
    hits = [s for s in q['sources'] if s['net']==net]
    if (not isinstance(net, str) or not net or net not in data['nets'] or len(hits)!=1 or
            net==q['ground'] or hits[0].get('owner') or hits[0].get('role','power')!='power'):
        raise ValueError('扫描轴仅允许原工况中真实存在的唯一外部电源。')
    number(hits[0].get('volts'))
    expanded = []
    for i in range(count):
        v = lo+(hi-lo)*i/(count-1) if i<count-1 else hi
        scenario = original(data, q)
        next(s for s in scenario['sources'] if s['net']==net)['volts'] = v
        notes = deepcopy(case.get('notes', []))
        if notes:
            notes.insert(0, f'以下是基准工况的原始说明。本点的 {net} 电压已替换为 {v:.10g} V。')
        expanded.append(dict(name=f'{i+1:02d} · {v:.10g} V', scenario=scenario,
                             notes=notes, source_V=v))
    if single:
        expanded[0]['name'] = f"{case.get('name', '当前场景')} · {lo:.12g} V"
        return expanded, dict(case_index=index, source=net, at_V=lo, points=1)
    return expanded, dict(case_index=index, source=net, low_V=lo, high_V=hi, points=count)


def classify(row, targets, regulated=False):
    p, b = row['point'], row['budget']
    failures, unknown, cautions = [], [], []
    if not row['solved']:
        state = 'blocked'
        unknown.append(row['blocked'])
    else:
        for target, reading in zip(targets,p['checks']):
            if reading['status']=='outside':
                failures.append(target['label'])
            elif reading['status']=='unknown':
                unknown.append(target['label'])
        for name in b['over']:
            if not any(t['spec']['metric']=='margin_mA' and t['spec'].get('net')==name
                       and x['status']=='outside' for t,x in zip(targets,p['checks'])):
                failures.append(name+' · 超过电流上限')
        for name in b['reverse']:
            unknown.append(name+' · 反灌，余量不适用')
        for name in b['unresolved']:
            unknown.append(name+' · 上游未确认')
        if regulated:
            failures.extend(ref+' · 退出稳压' for ref in b['dropout'])
        if not regulated and not targets and not any(s['limit_mA'] is not None for s in p['stages']):
            unknown.append('没有设置读数要求或可用的电流上限。')
        if p['missing']:
            cautions.append('存在未计入支路')
        if b['ideal']:
            cautions.append('有保留原边界的稳压级')
        if p['counts']['risk']:
            cautions.append('另有审查风险')
        if p['counts']['unknown'] or p['counts']['unread'] or p['warnings']:
            cautions.append('仍有待核条件')
        state = 'outside' if failures else 'unknown' if unknown else 'inside'
    return dict(status=state, failures=failures, unknown=unknown, cautions=cautions)


def inspect(rows, targets, scan, base_name):
    """Group consecutive samples only. Never interpolate across missing or rejected points."""
    samples, spans = [], []
    for i, row in enumerate(rows):
        sample = dict(index=i, source_V=row['source_V'], **classify(row, targets))
        samples.append(sample)
        if sample['status']=='inside':
            if not spans or spans[-1]['end'] != i-1:
                spans.append(dict(start=i, end=i, low_V=row['source_V'], high_V=row['source_V']))
            spans[-1].update(end=i, high_V=row['source_V'])
    return dict(source=scan['source'], base=base_name, samples=samples, spans=spans,
                counts={s:sum(x['status']==s for x in samples)
                        for s in ('inside','outside','unknown','blocked')},
                scope='仅核对原工况的读数要求与已知电流上限。标记仅代表采样点，未对点间或范围外作推断。'
                      '未设上限、未计入负载、保留的理想边界与其他审查提示另行核实。')
