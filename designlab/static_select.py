"""Read-only preferred resistor search across independent, revision-locked DC cases."""
from collections import Counter
from copy import deepcopy

from .inventory import digest
from .static_dc import number
from .static_fixes import E24, resistance
from .static_matrix import check_target, validated
from .static_review import Review

SERIES = {'E12': E24[::2], 'E24': E24}
ORDERS = {'nearest': '改动最小', 'largest': '阻值最大', 'smallest': '阻值最小', 'coolest': '该电阻最大功耗最低'}
CORNERS = {'nominal': '标称', 'low': '负偏差', 'high': '正偏差'}
INTENT_ROLES = ('feedback', 'buffer', 'regulate', 'amplifier', 'emitter_follower')
MAX_VALUES = 64
MAX_POINTS = 1536
SCOPE = ('仅对同一只电阻的离散标准值、给定工况与所列容差点求解。只有已设置的读数和可判定的审查项参与筛选。'
         '未验证容差区间内所有值、其他器件偏差、启动、温升、交流特性及实物。所有改动限于副本。')


def preferred(series, low, high):
    """Use decimal preferred values, including sub-10-ohm members, without log rounding."""
    if not isinstance(series, str) or series not in SERIES:
        raise ValueError('请选择 E12 或 E24。')
    low = number(low, .1, 1e9)
    high = number(high, .1, 1e9)
    if high < low:
        raise ValueError('阻值上限不能小于下限。')
    values = [round(m * 10.**power, 10) for power in range(-2, 9) for m in SERIES[series]]
    values = [v for v in values if low <= v <= high]
    if not values:
        raise ValueError('范围内没有所选系列的标准阻值。')
    if len(values) > MAX_VALUES:
        raise ValueError(f'候选超过 {MAX_VALUES} 个，请缩小范围或改用 E12。')
    return values


def config(g, data, cases, spec):
    fields = {'id','series','min_ohm','max_ohm','tolerance_pct','order'}
    if not isinstance(spec, dict) or spec.keys() - fields or not isinstance(spec.get('id'), str):
        raise ValueError('请提供一只电阻的选值设置。')
    row = next((r for r in data['items'] if r['id'] == spec['id']), None)
    if not row or row['kind'] != 'R' or len(set(row['nets'])) != 2 or not row['value'] or row['value'] < 0:
        raise ValueError('请选择原图中连接两个不同网络的非零电阻。')
    raw = next(p for p in g['parts'] if p['id'] == row['id'])
    if (raw.get('pending_roles') or set(row['nets']).intersection(g.get('quarantine', {}).get('nets', []))
            or any(p.get('nc') for p in (raw.get('sourceMetadata') or {}).get('pins', []) if isinstance(p, dict))):
        raise ValueError('该电阻的引脚或网络待核，暂不能自动选值。')
    cfg = dict(id=row['id'], series=spec.get('series', 'E24'),
               min_ohm=number(spec.get('min_ohm'), .1, 1e9),
               max_ohm=number(spec.get('max_ohm'), .1, 1e9),
               tolerance_pct=number(spec.get('tolerance_pct', 0), 0, 50),
               order=spec.get('order','nearest'))
    if not isinstance(cfg['order'], str) or cfg['order'] not in ORDERS:
        raise ValueError('候选排序方式无效。')
    values = preferred(cfg['series'], cfg['min_ohm'], cfg['max_ohm'])
    offsets = {'nominal': 0.}
    if cfg['tolerance_pct']:
        offsets.update(low=-cfg['tolerance_pct'], high=cfg['tolerance_pct'])
    size = len(values)*len(cases)*len(offsets)
    if size > MAX_POINTS:
        raise ValueError(f'本次需要 {size} 个工作点，超过 {MAX_POINTS} 个，请缩小选值范围或减少工况。')
    return cfg, row, values, offsets


def common_value(reviews, row):
    values = set()
    for rev in reviews:
        actual = rev.rows[row['id']]
        if actual['kind'] != 'R' or not actual['value']:
            raise ValueError(row['ref']+' 在部分工况已开路或被替代，不能统一选值。')
        values.add(actual['value'])
    if len(values) != 1:
        raise ValueError(row['ref']+' 在不同工况已设为不同阻值，请先选定统一的起始值。')
    return values.pop()


def changed(scenario, pid, ohm):
    q = deepcopy(scenario)
    q.setdefault('edits', {}).setdefault(pid, {}).setdefault('params', {})['ohm'] = ohm
    return q


def physical(nominal, offset):
    return round(nominal * (1 + offset/100.), 12)


def selection_key(batch, cfg):
    return digest(['rc-lab-dc-selection-v1', batch, cfg])[:24]


def replay(g, data, cases, reviews, batch, proof):
    """Resolve a selected standard and endpoint again from the current server plan."""
    if not isinstance(proof, dict) or proof.keys() != {'key','search','ohm','corner'}:
        raise ValueError('选值复算只接受本次清单标识、选值设置、标称阻值和偏差点。')
    cfg, row, values, offsets = config(g, data, cases, proof['search'])
    if proof['key'] != selection_key(batch, cfg):
        raise ValueError('工况、要求或选值范围已变化，请重新筛选标准电阻。')
    nominal = number(proof['ohm'], .1, 1e9)
    corner = proof['corner']
    if nominal not in values or not isinstance(corner, str) or corner not in offsets:
        raise ValueError('选择的阻值或偏差点不在这次搜索范围内。')
    old = common_value(reviews, row)
    value = physical(nominal, offsets[corner])
    return dict(kind='resize', resistor=row['id'], ohm=value, old_ohm=old, nominal_ohm=nominal,
                tolerance_pct=cfg['tolerance_pct'], corner=corner, origin='selection',
                label=row['ref']+' 从 '+resistance(old)+' 试改为 '+resistance(value),
                basis=f"{cfg['series']} 标称 {resistance(nominal)}，{CORNERS[corner]} {offsets[corner]:g}%。"
                      '仅复算所选点，完整偏差对比请查看选值记录。')


def has_constraints(review):
    """A component label, a passive high-Z pin or 'auto' alone imposes no constraint."""
    q = review.req
    if q.get('logic') or any(s.get('limit_mA') is not None for s in q['sources']):
        return True
    if any(p.get('mode') in ('low', 'high', 'od_low') and p.get('limit_mA') is not None
           for p in q.get('gpio', {}).values()):
        return True
    if q.get('led_limit_mA') is not None and any(r['kind'] == 'LED' for r in review.rows.values()):
        return True
    if any(p['expect'] != 'auto' or p['source'] == 'user' and p['role'] in INTENT_ROLES
           for p in review.roles.values()):
        return True
    return any(patch.get('params', {}).get('limit_mA') is not None
               or patch.get('params', {}).get('minimum_mA') is not None
               for patch in q.get('edits', {}).values())


def caveats(review):
    """Keep representative limitations on the compact record, including unmodelled branches."""
    result = review.result
    notes = [f['ref']+' · '+f['reason'] for f in review.entries if f['severity'] in ('review', 'unknown')]
    if result['missing']:
        notes.insert(0, '未计入 '+str(len(result['missing']))+' 项，含 '+
                     '、'.join(m['ref'] for m in result['missing'][:4])+'。')
    if result['warnings']:
        notes.append('原图另有 '+str(len(result['warnings']))+' 项提示。')
    opened = [r['ref'] for r in review.rows.values() if r['kind'] == 'open']
    if opened:
        notes.append('已按开路处理 '+ '、'.join(opened[:4])+'。')
    tree = result['power_tree']
    if tree['unresolved']:
        notes.append('上游未确定或未回算，涉及 '+ '、'.join(tree['unresolved'][:4])+'。')
    if tree['partial'] and not notes:
        notes.append('供电或支路覆盖不完整，需复核详细工作点。')
    return list(dict.fromkeys(s[:240] for s in notes))[:4]


def sample(review, targets, pid, original=()):
    """Reject missing requested readings. Other unmodelled branches qualify a local result."""
    r = review.result
    checks = [check_target(r, target) for target in targets]
    pts = dict(values=[x['value'] for x in checks], margins=[x['margin'] for x in checks],
               mW=None, mA=None, kcl_A=None, gaps=None, notes=0, caveats=[], blockers=[], state='blocked')
    reasons = []
    def obstacle(code, text, status='failed'):
        reasons.append(dict(code=code, message=text[:310], status=status))
    if r is None:
        obstacle('blocked', review.blocked or '没有取得工作点。', 'blocked')
    else:
        pts['kcl_A'] = max((a['kcl_A'] for a in r['rails']), default=None)
        pts['gaps'] = len(r['missing'])
        pts['notes'] = sum(f['severity'] in ('review','unknown') for f in review.entries) + len(r['warnings'])
        flow = next((f for f in r['flows'] if f['id']==pid), None)
        if flow is None:
            obstacle('inactive', review.rows[pid]['ref']+' 未接入可解支路。', 'unknown')
        else:
            pts.update(mW=flow['mW'], mA=abs(flow['mA']))
        for k, (c, target) in enumerate(zip(checks, targets)):
            label = target['label']
            if c['status']=='unknown':
                obstacle('unread:'+str(k), label+' 没有可靠读数。', 'unknown')
            elif c['status']=='outside':
                obstacle('target:'+str(k), f"{label} 为 {c['value']:.7g} {target['unit']}，越界 {-c['margin']:.6g} {target['unit']}。")
        for f in review.entries:
            if f['severity'] in ('critical','high'):
                obstacle(f['code']+'@'+f['ref'], f['ref']+' · '+f['reason'])
            elif f['code'] in ('logic_unknown','logic_level'):
                obstacle(f['code']+'@'+f['ref'], f['ref']+' · '+f['reason'], 'unknown' if f['code']=='logic_unknown' else 'failed')
            elif f['code'] == 'load_condition':
                obstacle('load_condition@'+f['ref'], f['ref']+' · '+f['reason'], 'unknown')
            elif f['code'] == 'over_limit':
                obstacle('rating@'+f['ref'], f['ref']+' · '+f['reason']+' 额定值来源待核。', 'unknown')
        for p in r['purposes']:
            minimum = review.rows[p['id']]['params'].get('minimum_mA')
            explicit = (p['expect']!='auto' or p['source']=='user' and p['role'] in INTENT_ROLES
                        or minimum is not None and p['role']!='clamp')
            if explicit and p['status'] in ('unknown','review','observed'):
                obstacle('purpose@'+p['ref'], p['ref']+' · '+p['reason'], 'unknown')
        lost = sorted(set(original)-set(r['included']))
        if lost:
            obstacle('lost', '原有支路不再可判定。'+ '、'.join(review.rows[k]['ref'] for k in lost[:8]), 'unknown')
        incomplete = bool(r['missing'] or r['warnings'] or pts['notes'] or r['power_tree']['partial']
                          or any(x['kind']=='open' for x in review.rows.values()))
        if incomplete:
            pts['caveats'] = caveats(review)
        pts['state'] = ('failed' if any(t['status']=='failed' for t in reasons) else
                        'unknown' if reasons else 'partial' if incomplete else 'met')
    pts['blockers'] = reasons[:8]
    pts['blocker_count'] = len(reasons)
    return pts


def acceptable(pt):
    return pt['state'] in ('met','partial')


def rollup(points):
    counts = Counter(pt['state'] for pt in points)
    return dict(total=len(points), met=counts['met'], partial=counts['partial'], failed=counts['failed'],
                unknown=counts['unknown'], blocked=counts['blocked'],
                accepted=counts['met']+counts['partial'])


def extremes(points, metric):
    usable = [(i,p[metric]) for i,p in enumerate(points) if p[metric] is not None]
    if not usable:
        return None
    i, value = max(usable, key=lambda p:p[1])
    return dict(index=i, value=value)


def compact_candidate(nominal, points, count_corners):
    counts = rollup(points)
    qualified = all(acceptable(s) for s in points)
    worst = []
    for j in range(len(points[0]['margins'])):
        valid = [(i, p['margins'][j]) for i,p in enumerate(points) if p['margins'][j] is not None]
        index, margin = min(valid, key=lambda item:item[1]) if valid else (None, None)
        worst.append(dict(index=index, margin=margin, known=len(valid)))
    nominal_ok = all(acceptable(s) for s in points[::count_corners])
    return dict(ohm=nominal, qualified=qualified, nominal_ok=nominal_ok,
                conditional=bool(counts['partial']), counts=counts, points=points, worst=worst,
                peak_mW=extremes(points, 'mW'), peak_mA=extremes(points, 'mA'),
                first_issue=next((i for i,s in enumerate(points) if not acceptable(s)), None))


def case_conflicts(candidates, cases, count_corners):
    """Find a small set of cases whose individually admissible candidates do not overlap."""
    all_values = {r['ohm'] for r in candidates}
    sets = []
    for i, case in enumerate(cases):
        j = i*count_corners
        valid = {r['ohm'] for r in candidates if all(acceptable(p) for p in r['points'][j:j+count_corners])}
        sets.append((case['name'],valid))
    rows = []
    for i, (name, values) in enumerate(sets):
        begin = i*count_corners
        inconclusive = [c['ohm'] for c in candidates if c['ohm'] not in values and
                        all(p['state'] != 'failed' for p in c['points'][begin:begin+count_corners])]
        rows.append(dict(name=name, qualified=sorted(values), inconclusive=inconclusive))
    if set.intersection(all_values, *(s for _,s in sets)):
        return rows, []
    # Deterministically remove redundant cases; the result is irreducible, not necessarily minimum-sized.
    needed = list(range(len(sets)))
    for i in reversed(range(len(sets))):
        rest = [k for k in needed if k!=i]
        if rest and not set.intersection(all_values, *(sets[k][1] for k in rest)):
            needed = rest
    return rows, [sets[k][0] for k in needed]


def search(g, req, store=None):
    data, cases, targets, packet, batch = validated(g, req)
    if req.get('selection') is not None or req.get('trial') is not None:
        raise ValueError('标准阻值搜索以原工况为准，请移除之前的试算选择。')
    cfg, row, values, offsets = config(g, data, cases, req.get('search'))
    pid = row['id']
    from solver import StaticBatch
    engine = None
    runs = 0
    def solve(scenario):
        nonlocal engine, runs
        if engine is None or engine.closed:
            if engine is not None:
                runs += engine.runs
            engine = StaticBatch()
        return Review(g, scenario, store, template=data, engine=engine)
    reviews = [solve(c['scenario']) for c in cases]
    if not targets and not any(has_constraints(r) for r in reviews):
        raise ValueError('请先设置读数要求、工作区预期、门限或电流限制。')
    old = common_value(reviews, row)
    base = [sample(r,targets,pid) for r in reviews]
    details = [dict(case=i, name=c['name'], corner=corner, offset_pct=offset)
               for i,c in enumerate(cases) for corner,offset in offsets.items()]
    choices = []
    for nominal in values:
        samples = []
        for i,c in enumerate(cases):
            prior = reviews[i].result
            cache = {old:base[i]}
            for offset in offsets.values():
                ohm = physical(nominal,offset)
                if ohm not in cache:
                    modified = changed(c['scenario'],pid,ohm)
                    rev = solve(modified)
                    cache[ohm] = sample(rev,targets,pid,prior['included'] if prior else ())
                samples.append(dict(cache[ohm], actual_ohm=ohm))
        choices.append(compact_candidate(nominal,samples,len(offsets)))
    key = selection_key(batch,cfg)
    good = [c for c in choices if c['qualified']]
    def rank(c):
        delta = abs(old-c['ohm'])
        amount = {'nearest': delta, 'smallest': c['ohm'], 'largest': -c['ohm'],
                  'coolest': c['peak_mW']['value']}[cfg['order']]
        return c['conditional'], amount, delta, c['ohm']
    chosen = min(good,key=rank) if good else None
    per_case, conflict = case_conflicts(choices,cases,len(offsets))
    # A missing reading does not establish a physical conflict. Distinguish it from known failures.
    unresolved = [c['ohm'] for c in choices if not c['qualified'] and not c['counts']['failed']]
    criteria = []
    for j in range(len(targets)):
        qualified = [c['ohm'] for c in choices if c['worst'][j]['known'] == len(details)
                     and c['worst'][j]['margin'] >= -1e-9]
        unknown = [c['ohm'] for c in choices if c['worst'][j]['known'] < len(details)
                   and (c['worst'][j]['margin'] is None or c['worst'][j]['margin'] >= -1e-9)]
        criteria.append(dict(qualified=qualified, inconclusive=unknown))
    all_pts = [p for c in choices for p in c['points']]
    counters = rollup(all_pts)
    counters.update(candidates=len(choices), qualified=len(good), solver_runs=runs+engine.runs,
                    nominal_only=sum(c['nominal_ok'] and not c['qualified'] for c in choices),
                    conditional=sum(c['conditional'] for c in good),
                    max_kcl_A=max((s['kcl_A'] for s in all_pts if s['kcl_A'] is not None), default=None))
    state = 'conditional' if chosen and chosen['conditional'] else 'selected' if chosen else 'none'
    proof = dict(key=key, search=cfg, ohm=chosen['ohm'], corner='nominal') if chosen else None
    return dict(format='rc-lab-static-selection-v1', revision=data['revision'], batch=batch,
                key=key, status='review' if counters['blocked'] < counters['total'] else 'blocked',
                state=state, scope=SCOPE, ref=row['ref'], old_ohm=old, search=cfg, order=ORDERS[cfg['order']],
                request=dict(packet, search=cfg), targets=targets, points=details, baseline=base,
                candidates=choices, summary=counters, cases=per_case, conflict=conflict, selection=proof,
                inconclusive=unresolved, criteria=criteria)


def preview(r, offset=0):
    fields = ('ohm','qualified','nominal_ok','conditional','counts','peak_mW','first_issue','worst')
    options = []
    for c in r['candidates'][offset:offset+8]:
        item = {k:c[k] for k in fields}
        if c['first_issue'] is not None:
            i=c['first_issue']
            item['example'] = dict(r['points'][i], blockers=c['points'][i]['blockers'][:2])
        options.append(item)
    return dict(metrics=r['summary'], task=dict(ref=r['ref'], old_ohm=r['old_ohm'], state=r['state'],
                selection=r['selection'], conflict=r['conflict'], inconclusive=r['inconclusive'],
                targets=r['targets'], candidates=options, key=r['key'], search=r['search']))
