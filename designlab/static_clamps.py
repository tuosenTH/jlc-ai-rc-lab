"""Verified BAV99S connectivity, bounded piecewise DC behavior and explicit unknowns.

The pin map and absolute limits come from the two individual manufacturer sheets.
The linearized forward voltage and resistance are editable assumptions, not fitted
parameters or a substitute for a surge, recovery, or ESD model.
"""
from collections import defaultdict
import re

from .inventory import identity

SHEETS = {
    'C68987': dict(maker='CJ', manufacturer='CJ',
        url='https://atta.szlcsc.com/upload/public/pdf/source/20160516/1463363920524.pdf',
        sha256='9d51fc16618ff2d612c4137d1eebec1f871cbb0e996e50cdc76f59239a043cea'),
    'C19267766': dict(maker='HXY MOSFET', manufacturer='华轩阳',
        url='https://atta.szlcsc.com/upload/public/pdf/source/20231127/314B1A7F84308C808926EA57C3E5ACE3.pdf',
        sha256='fa794c6829076f40b914c35e4bf5fc2db03738fa9737f05e18ce1baabe40370b'),
}
# Both sheets, page 1. The two strings do not share an internal terminal.
STRINGS = (('1', '6', '2'), ('4', '3', '5'))
NAMES = {'1': {'1', 'A', 'A1'}, '2': {'2', 'K', 'C', 'K1', 'C1'}, '3': {'3', 'AC2'},
         '4': {'4', 'A2'}, '5': {'5', 'K2', 'C2'}, '6': {'6', 'AC1'}}
LIMITS = dict(reverse_V=75., forward_mA=150., package_mW=200., ambient_C=25.)
ASSUMPTIONS = dict(vf=.7, ron=1.)
SCOPE = '采用分段直流近似，导通压降与动态电阻为场景假设。未计算反向漏电、击穿、恢复时间、浪涌和芯片内部保护。'


def recognize(part):
    ident = identity(part)
    sheet = SHEETS.get(ident['sku'])
    if not sheet or ident['mpn'] != 'BAV99S' or ident['package'] not in ('SOT-363', 'SOT363'):
        return
    raw = part.get('sourceMetadata') or {}
    if (re.split(r'[(（]', ident['manufacturer'])[0].strip() != sheet['maker']
            or raw.get('sku') and raw['sku'] != ident['sku']
            or raw.get('datasheetUrl') and raw['datasheetUrl'] != sheet['url']
            or part.get('pending_roles') or part.get('review') or part.get('generated')):
        return
    numbers = [str(n) for n in part.get('pin_numbers', [])]
    roles = part.get('pin_roles', [])
    nets = part['nets']
    if len(numbers) != 6 or len(roles) != 6 or len(nets) != 6 or set(numbers) != set(NAMES):
        return
    if any(not isinstance(net, str) or not net for net in nets):
        return
    if any(str(role).upper().strip() not in NAMES[num] for num, role in zip(numbers, roles)):
        return
    meta_pins = raw.get('pins')
    if meta_pins is not None:
        if (not isinstance(meta_pins,list) or not all(isinstance(p,dict) for p in meta_pins)
                or len(meta_pins) != 6 or {str(p.get('number')) for p in meta_pins} != set(NAMES)
                or any(p.get('nc') or str(p.get('name', '')).strip().upper() not in NAMES[str(p.get('number'))]
                       for p in meta_pins)):
            return
    by_number = dict(zip(numbers, nets))
    paths = []
    for low, mid, high in STRINGS:
        paths.append(dict(numbers=[low, mid, high], low=by_number[low], mid=by_number[mid],
                          high=by_number[high], key=mid))
    return dict(sku=ident['sku'], sheet=dict(sheet, page=1), paths=paths, limits=dict(LIMITS), scope=SCOPE)


def contacts(row):
    for path in row['array']['paths']:
        lo, mid, hi = path['numbers']
        yield dict(key=lo+'→'+mid, a=path['low'], k=path['mid'], mid=path['mid'], terminal=mid, side='low')
        yield dict(key=mid+'→'+hi, a=path['mid'], k=path['high'], mid=path['mid'], terminal=mid, side='high')


def drives_with_resistance(req):
    return {s['net']: s['series_ohm'] for s in req['sources'] if s.get('series_ohm')}


def fixed_potentials(drives, ground, series):
    return {ground: 0., **{n: v for n, v in drives.items() if n not in series}}


def validate(row):
    if not 0 < row['params']['vf'] <= 5. or not .001 <= row['params']['ron'] <= 1e6:
        raise ValueError('二极管阵列的正向压降须大于 0 且不超过 5 V，导通电阻应在 0.001 Ω 至 1 MΩ 之间。')


def direct(row, fixed):
    for d in contacts(row):
        if d['a'] in fixed and d['k'] in fixed and fixed[d['a']] - fixed[d['k']] > row['params']['vf'] + 1e-10:
            yield d


def anchored(passive, reached, driven, ground):
    """Do not use a reverse-biased junction or another open terminal as a DC reference."""
    known = set(driven) | {ground}
    queue = list(known)
    while queue:
        for n in passive.get(queue.pop(), set()) - known:
            if n in reached:
                known.add(n)
                queue.append(n)
    return known


def prepare(row, known, fixed):
    conflict = next(direct(row, fixed), None)
    if conflict:
        raise ValueError(f"{row['ref']} 的 {conflict['key']} 支路直接由理想源正向驱动，请加入外部串阻或设置实际信号源内阻。")
    branches = []
    for d in contacts(row):
        d['observable'] = d['a'] in known and d['k'] in known
        branches.append(d)
    row['junctions'] = branches
    unknown = [d['key'] for d in branches if not d['observable']]
    return '以下支路缺少已知直流通路，未猜测浮空端电位。'+'、'.join(unknown) if unknown else ''


def stamp(row, state, branch):
    active = state.split(',')
    for d in row['junctions']:
        if d['observable'] and d['key'] in active:
            vf, ron = row['params']['vf'], row['params']['ron']
            branch(row, d['a'], d['k'], 'Varr{i} {a} d{i} '+str(vf)+'\nRarr{i} d{i} {b} '+str(ron),
                   '阵列 '+d['key'])


def next_state(row, volts):
    on = []
    for d in row['junctions']:
        if not d['observable']:
            continue
        if d['a'] not in volts or d['k'] not in volts:
            raise ValueError(row['ref']+' 端点缺少直流读数，无法判断阵列工作区。')
        if volts[d['a']]-volts[d['k']] > row['params']['vf'] + 1e-10:
            on.append(d['key'])
    return ','.join(on) or 'off'


def report(rows, volts, flows, states, flag):
    grouped = defaultdict(dict)
    for flow in flows:
        if flow['label'].startswith('阵列 '):
            grouped[flow['id']][flow['label'][3:]] = flow
    results = []
    for row in rows.values():
        if row['kind'] != 'D_ARRAY' or 'junctions' not in row:
            continue
        pid, spec = row['id'], row['array']
        junctions = []
        losses = 0.
        known = 0
        for d in row['junctions']:
            f = grouped[pid].get(d['key'])
            if not d['observable']:
                junctions.append(dict(d, state='unknown', VAK_V=None, mA=None, mW=None))
                continue
            known += 1
            v = volts[d['a']] - volts[d['k']]
            current = f['mA'] if f else 0.
            power = f['mW'] if f else 0.
            if current < -1e-6:
                raise ValueError(row['ref']+' 阵列电流方向与工作区矛盾。')
            losses += power
            junctions.append(dict(d, state='forward' if f else 'off', VAK_V=v, mA=current, mW=power))
            if f:
                flag(row, f"{d['key']} 正向导通，{d['a']} → {d['k']} 约 {current:.6g} mA。"
                     '核实注入电流限制、电源吸收能力和引脚耐压。', 'review', code='array_conduction',
                     net=d['mid'], source=spec['sheet']['url'], basis='引脚连接经手册第 1 页核对。电流为分段模型估计。')
            if -v > LIMITS['reverse_V'] + 1e-9 or current > LIMITS['forward_mA'] + 1e-6:
                flag(row, f"{d['key']} 的反向电压或正向电流超过所列 25 °C 绝对额定值，模型在此条件下不适用。",
                     'critical', code='array_limit', net=d['mid'], source=spec['sheet']['url'],
                     basis='手册第 1 页，VR 75 V，IF 150 mA。')
        if losses > LIMITS['package_mW'] + 1e-6:
            flag(row, f'已计支路功耗合计 {losses:.6g} mW，超过 25 °C 下封装所列 200 mW。',
                 'critical', code='array_power', source=spec['sheet']['url'], basis='手册第 1 页，PD 200 mW。')
        results.append(dict(id=pid, ref=row['ref'], sku=spec['sku'], junctions=junctions, known=known,
                            state=states.get(pid), mW=losses if known else None,
                            params=dict(row['params']), scope=SCOPE, sheet=spec['sheet'], limits=spec['limits']))
    return results


def probes(items, gpio, ground, uncertain=()):
    """Offer explicit probe points. A series resistor is suggested only at a connector.
    Keep the direct node and every distinct series path separate for review.
    """
    from .inventory import digest
    by_net = defaultdict(list)
    for row in items:
        for net in set(row['nets']):
            by_net[net].append(row)
    options = []
    for r in items:
        if r['kind'] != 'D_ARRAY' or set(r['nets']).intersection(uncertain):
            continue
        for path in r['array']['paths']:
            mid, high, low = (path[k] for k in ('mid', 'high', 'low'))
            if low != ground or len({mid, low, high}) != 3:
                continue
            path_pins = [p for p in gpio if p['net'] == mid]
            paths = []
            for rs in by_net[mid]:
                if rs['kind'] != 'R' or len(set(rs['nets'])) != 2 or not rs['value']:
                    continue
                end = next(n for n in rs['nets'] if n != mid)
                if end in (low, high) or end in uncertain:
                    continue
                # Connector labels are hints for a user-selected test point, never proof of its load.
                headers = [c['ref'] for c in by_net[end] if c['kind'] == 'unknown'
                           and re.fullmatch(r'(?:H|J|P|CN|CON|TP)\d+', c['ref'], re.I)]
                if headers:
                    paths.append((end, rs, ' / '.join(headers)))
            paths.append((mid, None, ''))
            for end, rs, connector in paths:
                label = f"{r['ref']} · {mid}（{path['key']} 脚）"
                if rs:
                    label += f" ← {rs['ref']} {rs['value']:g} Ω ← {connector} · {end}"
                else:
                    label += ' · 直接在该节点激励'
                ident = digest([r['id'], path['key'], end, rs and rs['id']])[:20]
                options.append(dict(key=ident, label=label, id=r['id'], mid=mid, net=end, high=high,
                                    low=low, resistor=rs and rs['id'], connector=connector,
                                    pins=[p['key'] for p in path_pins]))
    return sorted(options, key=lambda p: (not p['connector'], not p['pins'], p['label']))


def cases(data, rows, base, req):
    """Build separate DC stress cases, preserving all unrelated user settings."""
    from .static_dc import number
    from .static_profiles import MAX_CASES
    from copy import deepcopy
    probe = next((p for p in data['probes'] if p['key'] == req.get('probe')), None)
    if not probe or base['ground'] != probe['low']:
        raise ValueError('请选择当前图纸和参考地下已核对的保护阵列通道。')
    array = rows[probe['id']]
    rs = rows.get(probe['resistor'])
    if array['kind'] != 'D_ARRAY' or rs and (rs['kind'] != 'R' or not rs['value']):
        raise ValueError('所选保护阵列或串阻已被替代，无法沿用此测试通道。')
    mid, high, net = probe['mid'], probe['high'], probe['net']
    supply = [s for s in base['sources'] if s['net'] == high and s.get('role', 'power') == 'power']
    if len(supply) != 1 or number(supply[0].get('volts')) <= 0:
        raise ValueError('请先在当前场景中接入正向保护电源 '+high+'。')
    if any(s['net'] in (net, mid) for s in base['sources']):
        raise ValueError('通道已有边界源。请先核对并移除该源，以免测试覆盖现有驱动。')
    if len(base['sources']) >= 32:
        raise ValueError('需要预留一路外部信号边界。')
    pins = {p['key']:p for p in data['gpio_pins'] if p['net'] in (net, mid)}
    for key, pin in pins.items():
        setting = base.get('gpio', {}).get(key, {})
        if (not isinstance(setting, dict) or setting.get('mode') not in (None, 'z','release')
                or rows[pin['id']]['kind'] == 'open'):
            raise ValueError(pin['ref']+' 的通道已主动驱动或开路，请先核对状态。')
    values = req.get('values')
    include = req.get('include_float', True)
    if (type(include) is not bool or not isinstance(values, list)
            or not 2 <= len(values)+int(include) <= MAX_CASES):
        raise ValueError('含断开外部驱动工况在内，请设置 2 至 16 个试验点。')
    values = [number(v) for v in values]
    if len(set(values)) != len(values):
        raise ValueError('测试电压不能重复。')
    resistance = number(req.get('series_ohm'), .001, 1e9)
    limit = req.get('limit_mA')
    if limit is not None:
        limit = number(limit, 1e-6, 1e7)
    output = []
    for v in values + ([None] if include else []):
        s = deepcopy(base)
        for key in pins:
            s.setdefault('gpio', {}).setdefault(key, dict(mode='z'))
        if v is not None:
            s['sources'].append(dict(net=net, volts=v, role='signal', series_ohm=resistance,
                                     source='外接信号假设', manual=True))
        name = '断开外部驱动' if v is None else f'开路电压 {v:.12g} V'
        path = f"{net} 经 {rs['ref']}（本工况 {rs['value']:g} Ω）到 {mid}" if rs else f'直接接入 {mid}'
        notes = [f"{array['ref']} · {path}。输入源内阻 {resistance:g} Ω。" if v is not None else
                 f"断开 {net} 的外部信号。保留已有偏置，缺少直流通路时不报告节点电位。",
                 f"保护结采用 VF {array['params']['vf']:g} V 和导通电阻 {array['params']['ron']:g} Ω 的分段假设。",
                 '未指定驱动的关联 GPIO 暂按高阻。未模拟芯片内部钳位、反向漏电、浪涌和时序。']
        if limit is not None:
            notes.append(f'外接保护阵列的单结电流要求 ≤ {limit:g} mA，为本次输入条件，不能代替芯片引脚额定值。')
        output.append(dict(name=name, scenario=s, notes=notes))
    if len({c['name'] for c in output}) != len(output):
        raise ValueError('测试电压过于接近，请增大两点间距。')
    targets = [dict(metric='node_V', net=mid, min=0., max=supply[0]['volts'])]
    if limit is not None:
        targets.append(dict(metric='clamp_mA', net=mid, max=limit))
    for c in output:
        c['notes'].append('节点电压仅与初始设置的 0 至 '+f"{supply[0]['volts']:g} V 供电范围比较，未核定引脚耐压。")
    return output, targets


def demo():
    """Self-contained public clamp fixture. All names and coordinates are synthetic."""
    from .inventory import digest
    parts = []
    def add(ref, kind, value, roles, nets, xy, points, group):
        p = dict(id=ref, ref=ref, kind=kind, value=value, pin_roles=roles.split(), nets=nets.split(),
                 x=xy[0], y=-xy[1], pins=[[x,-y] for x,y in points], pending_roles=[], unresolved=[],
                 pin_numbers=[str(i+1) for i in range(len(points))],
                 dc_region=dict(source='frame', title=group, key=group))
        parts.append(p)
        return p
    clamp = add('D1', 'UNSUPPORTED', 'BAV99S', '1 2 3 4 5 6', 'GND 3V3 B GND 3V3 A', (350,210),
                [(310,280),(310,140),(440,210),(390,280),(390,140),(260,210)], '外部保护')
    clamp['sourceMetadata'] = dict(mpn='BAV99S', manufacturer='CJ', sku='C68987', package='SOT-363')
    add('J1','UNSUPPORTED','排针','1 2','IN GND',(45,240),[(88,210),(88,270)],'信号输入')
    add('R1','R','33','1 2','IN A',(165,210),[(128,210),(202,210)],'信号输入')
    add('R2','R','10k','1 2','B GND',(530,275),[(530,235),(530,315)],'另一路下拉')
    wires = []
    for net, path in [('IN',[(88,210),(128,210)]), ('A',[(202,210),(260,210)]),
                      ('B',[(440,210),(530,210),(530,235)]),
                      ('3V3',[(310,140),(310,85),(390,85),(390,140)]), ('3V3',[(310,85),(240,85)]),
                      ('GND',[(88,270),(88,360),(310,360),(390,360),(530,360),(530,315)]),
                      ('GND',[(310,280),(310,360)]), ('GND',[(390,280),(390,360)])]:
        for a,b in zip(path,path[1:]):
            wires.append(dict(net=net,a=[a[0],-a[1]],b=[b[0],-b[1]]))
    return dict(sheet='外部输入与双串保护 · 独立演示', parts=parts, nets=sorted({n for p in parts for n in p['nets']}),
                issues=[], erc=[], wires=wires, source_sha256=digest(parts), protection_demo=True)
