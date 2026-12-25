"""Read-only review of a DC scenario. Findings and trial changes are derived here, never trusted from the client."""
from collections import Counter, defaultdict
from copy import deepcopy

from .inventory import digest
from .operating import ORDER
from .static_dc import number, prepare_rows, prepare_sources, run_prepared
from .static_purpose import settings
from .static_power import MODES
from .static_plan import plan

SCOPE = '仅审查当前场景的连接和简化直流工作点。缺少的负载、外部驱动、器件额定值和动态行为仍需核实。'
FIELDS = ('revision', 'ground', 'sources', 'edits', 'gpio', 'purposes', 'led_limit_mA', 'logic')
# All text passed to the optional classifier comes from this vocabulary, never from a drawing.
ADVICE = {
    'led_direct': ('指示灯正向跨接理想电源，未串联电阻', '核对正向压降和允许电流后串联限流电阻'),
    'led_current': ('指示灯正向电流超出指定上限', '增大串联电阻并检查亮度和功耗'),
    'led_reverse': ('预期点亮的指示灯处于反向偏置', '先核实符号、封装与极性，再比较对调两端的结果'),
    'pullup': ('开漏或开集电极释放，未识别到上拉', '核实上拉电源域、内部上拉和低电平灌电流'),
    'gate_bias': ('开关栅极缺少明确的静态偏置', '核对复位状态和栅源间偏置电阻'),
    'feedback': ('指定线性放大但未找到直接或电阻负反馈', '追踪反相端直流反馈和输出摆幅'),
    'bjt_drive': ('指定三极管饱和导通，工作点仍在放大区', '核实基极驱动能力与集电极负载后试调基极电阻'),
    'zener_bias': ('持续稳压时反向电流低于要求', '核实输入余量和负载分流后调整供电串阻'),
    'driver_conflict': ('同网多个主动驱动或存在理想源冲突', '核对输出类型、使能时序和隔离路径'),
    'logic_level': ('端口电压未满足给定的接收端门限', '核对电平转换、驱动内阻和负载'),
    'supply_reversed': ('供电相对器件回流端为负', '优先核实电源对和参考端极性'),
    'over_limit': ('直流工作点超过器件给定的额定值', '复核额定条件、降额和最大负载'),
}


def validate_limits(req, pins):
    if req.get('led_limit_mA') is not None:
        number(req['led_limit_mA'], .000001, 10000)
    levels = req.get('logic', {})
    if not isinstance(levels, dict) or levels.keys() - pins.keys():
        raise ValueError('接收门限只能用于本场景已选择的 GPIO。')
    for bounds in levels.values():
        if not isinstance(bounds, dict) or bounds.keys() != {'vil', 'vih'}:
            raise ValueError('请同时填写 VIL 上限和 VIH 下限。')
        if number(bounds['vil']) >= number(bounds['vih']):
            raise ValueError('VIL 上限必须低于 VIH 下限。')


class Review:
    def __init__(self, graph, request, store=None, *, template=None, engine=None, regulation=None):
        self.graph = graph
        self.req = {k: request[k] for k in FIELDS if k in request}
        data, self.rows, self.ground = prepare_rows(graph, self.req, store, template=template)
        self.raw = {p['id']: p for p in graph['parts']}
        self.roles = settings(data, self.req)
        self.warnings = data['warnings']
        self.adj = defaultdict(list)
        self.entries = []
        self.drives = {}
        self.result = None
        self.blocked = ''
        gpio = self.req.get('gpio', {})
        known = {p['key']: p for p in data['gpio_pins']}
        if not isinstance(gpio, dict) or len(gpio) > 128 or gpio.keys() - known.keys():
            raise ValueError('GPIO 选择无效，请重新核对。')
        self.pins = {}
        for key, v in gpio.items():
            if not isinstance(v, dict) or not isinstance(v.get('mode'), str) or v['mode'] not in MODES:
                raise ValueError('请核对 GPIO 模式。')
            self.pins[key] = dict(known[key], mode=v['mode'])
        validate_limits(self.req, self.pins)
        self.uncertain = set(graph.get('quarantine', {}).get('nets', []))
        for r in self.rows.values():
            if r['kind'] != 'open':
                for n in set(r['nets']):
                    self.adj[n].append(r)
        try:
            prepared = prepare_sources(data, self.rows, self.ground, self.req)
            self.drives = prepared[3]
            self.result = run_prepared(graph, self.req, *prepared, engine=engine, regulation=regulation)
        except ValueError as exc:
            self.blocked = str(exc)[:750]
        from .static_clamps import drives_with_resistance, fixed_potentials
        self.fixed = fixed_potentials(self.drives, self.ground, drives_with_resistance(self.req) if self.drives else {})
        from .ldo_curves import curves
        for curve in curves(regulation):
            # A controlled output is not an independently fixed ideal voltage.
            self.fixed.pop(self.rows[curve.part]['ports']['out'], None)
        self.volts = self.result['volts'] if self.result else self.fixed
        self.power = {s['net'] for s in self.req.get('sources', [])
                      if s.get('role', 'power') == 'power' and self.drives[s['net']] > 0} if self.drives else set()
        self.solved_roles = {r['id']: r for r in self.result['purposes']} if self.result else {}
        self.scenario_key = digest(self.req)
        from .static_checks import connections, electrical
        connections(self)
        electrical(self)
        self.entries.sort(key=lambda x: (ORDER[x['severity']], not bool(x.get('trial')), x['ref'], x['code']))

    def resistors(self, net):
        for r in self.adj.get(net, []):
            if r['kind'] == 'R' and len(set(r['nets'])) == 2 and not self.raw[r['id']].get('pending_roles'):
                yield r, next(n for n in r['nets'] if n != net)

    def add(self, code, severity, row, reason, fix, *, net='', trial=None, related=(), origin='连接检查',
            ref='', source='', basis=''):
        pid = row['id'] if row else None
        ref = ref or (row['ref'] if row else net or '场景')
        ids = list(dict.fromkeys(([pid] if pid else []) + list(related)))
        entry = dict(code=code, severity=severity, id=pid, ref=ref, ids=ids, net=net, origin=origin,
                     reason=reason, fix=fix, source=source, basis=basis, ai=code in ADVICE)
        if trial and all(not self.uncertain.intersection(self.rows[i]['nets']) and
                         not self.raw[i].get('pending_roles') for i in ids):
            entry['trial'] = trial
        entry['key'] = digest([self.scenario_key, entry])[:24]
        self.entries.append(entry)

    def report(self):
        result = self.result
        gaps = list(result['missing']) if result else []
        if not result:
            for r in self.rows.values():
                if r['kind'] == 'unknown' or self.raw[r['id']].get('pending_roles'):
                    gaps.append(dict(id=r['id'], ref=r['ref'], reason=r['source'] if r['mpn']=='BAV99S' else '功能或引脚待核对'))
                elif r['kind'] != 'open' and any(v is None for v in r['params'].values()):
                    gaps.append(dict(id=r['id'], ref=r['ref'], reason='场景参数尚未补齐'))
        counts = Counter(x['severity'] for x in self.entries)
        return dict(status='review' if result else 'blocked', solved=bool(result), blocked=self.blocked,
                    revision=self.req['revision'], scenario=self.req, scope=SCOPE, findings=self.entries,
                    warnings=self.warnings, missing=gaps, rails=result['rails'] if result else [],
                    refs={pid: self.rows[pid]['ref'] for entry in self.entries for pid in entry['ids']},
                    gpio=result['gpio'] if result else [], arrays=result['arrays'] if result else [],
                    floating=result['floating'] if result else [],
                    counts=dict(risk=counts['critical'] + counts['high'], review=counts['review'],
                                unknown=counts['unknown'], trials=sum('trial' in x for x in self.entries),
                                missing=len(gaps), total=len(self.rows),
                                included=len(result['included']) if result else 0))

    def point(self, finding):
        if not self.result:
            return dict(solved=False, blocked=self.blocked, values={}, rails=[], netlist='', state='未求解')
        pid = finding['id']
        r = self.result
        check = self.solved_roles.get(pid, {})
        values = {k: v for k, v in check.get('values', {}).items() if type(v) in (float, int)}
        net = finding['net']
        if finding['code'] == 'pullup' and net in self.volts:
            values['node_V'] = self.volts[net]
        change = finding['trial']
        resistor = change.get('resistor')
        if change['kind'] in ('pullup', 'series'):
            from .static_fixes import trial_resistor_id
            resistor = trial_resistor_id(change)
        for f in r['flows']:
            if f['id'] == resistor:
                values['resistor_mW'] = f['mW']
        return dict(solved=True, blocked='', values=values, state=check.get('actual', '已求解'),
                    verdict=check.get('status'), rails=r['rails'], netlist=r['netlist'], node_map=r['node_map'],
                    missing=len(r['missing']), iterations=r['iterations'])


def trial(before, finding, store):
    from .static_fixes import apply_trial
    graph, req = deepcopy(before.graph), deepcopy(before.req)
    change = finding['trial']
    apply_trial(graph, req, change)
    req['revision'] = plan(graph)['revision']
    after = Review(graph, req, store)
    first, last = before.point(finding), after.point(finding)
    prior = {(x['code'], x['id'], x['ref'], x['net'], x['reason']) for x in before.entries}
    added = [x for x in after.entries if x['severity'] in ('critical', 'high', 'review')
             and (x['code'], x['id'], x['ref'], x['net'], x['reason']) not in prior]
    passed = False
    if last['solved']:
        kind = change['kind']
        if kind == 'pullup':
            # Without a receiver specification, only claim a restored pull to the selected rail.
            target = after.volts.get(change['rail'])
            node = last['values'].get('node_V')
            passed = (node is not None and target is not None and abs(node - target) <= 1e-6
                      and not any(x['net'] == finding['net'] and x['code'] in ('pullup', 'logic_level', 'logic_unknown')
                                  for x in after.entries))
        elif kind == 'series' or finding['code'] == 'led_current':
            current = last['values'].get('IF_mA', 0.)
            passed = 1e-8 < current <= change['limit_mA'] + 1e-6
        else:
            passed = last.get('verdict') == 'consistent'
    summary = ('修改后仍未求解' if not last['solved'] else '本项条件仍未满足' if not passed
               else '本项条件已满足，另有变化需复核' if added else '本项条件已满足')
    return dict(status='review' if last['solved'] else 'blocked', finding=finding['key'], change=change,
                before=first, after=last, target_met=passed, summary=summary, added=added,
                remaining=after.entries, missing=after.report()['missing'], scenario=after.req,
                scope='仅在临时副本复算这一个改动，原图和当前场景保持不变。结果只适用于此工作点，请复核余量、器件额定值和其他提示。')


def operate(action, graph, req, store=None):
    if action == 'static_review_ai' and req.get('ai') is not True:
        raise ValueError('请明确请求 AI 复核。')
    review = Review(graph, req, store)
    if action == 'static_review':
        return review.report()
    finding = next((x for x in review.entries if x['key'] == req.get('finding')), None)
    if not finding:
        raise ValueError('该问题与当前图纸或场景不匹配，请重新审查。')
    if action == 'static_trial':
        if 'trial' not in finding:
            raise ValueError('这项检查没有可自动复算的单一改动。')
        return trial(review, finding, store)
    if action != 'static_review_ai' or not finding['ai']:
        raise ValueError('该问题没有 AI 复核选项。')
    from astra_reader import choose
    title, _ = ADVICE[finding['code']]
    options = [fix for _, fix in ADVICE.values()]
    result = choose('根据匿名电路检查现象，选择最值得先验证的一步。证据不足时放弃。现象为' + title, options)
    selected = result['selected']
    return dict(finding=finding['key'], advice=selected if selected in options else None, receipt=result['codex'])
