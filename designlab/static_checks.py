"""DC connectivity and operating checks. Network names alone never establish a drive or a rating."""
from collections import defaultdict

from . import static_fixes as fixes
from .audit import limits
from .operating import identify_all, from_nets
from .static_plan import LOADS, REGS

DC = '直流工作点'
BOUNDARY = '场景边界'


def driver_conflicts(ctx):
    drivers = defaultdict(list)
    sources = ctx.req.get('sources')
    if isinstance(sources, list):
        for s in sources:
            if not isinstance(s, dict) or not isinstance(s.get('net'), str):
                continue
            owner = s.get('owner')
            row = ctx.rows.get(owner) if isinstance(owner, str) else None
            drivers[s['net']].append((row, '边界源' if not row else row['ref'], 'source'))
    for pin in ctx.pins.values():
        if pin['mode'] not in ('z', 'release'):
            drivers[pin['net']].append((ctx.rows[pin['id']], pin['ref'] + ' / ' + pin['role'], pin['mode']))
    for r in ctx.rows.values():
        if r['kind'] in REGS and r['params']['enable'] != 'off':
            n = r['ports'].get('out')
            if n and not any(owner is r for owner, _, _ in drivers[n]):
                drivers[n].append((r, r['ref'], 'regulator'))
        if r['kind'] in ('OP', 'INV', 'TIMER') and r['ports'].get('supply') in ctx.fixed:
            n = r['ports'].get('out')
            if n and (r['kind'] == 'OP' or r['params']['state'] != 'unknown'):
                drivers[n].append((r, r['ref'], 'output'))
    for n, items in drivers.items():
        if n == ctx.ground:
            items.append((None, '参考地', 'ground'))
        if len(items) < 2 or all(mode == 'od_low' for _, _, mode in items):
            continue
        rows = [r for r, _, _ in items if r]
        ctx.add('driver_conflict', 'high', rows[0] if rows else None,
                '同一网络有多个驱动候选，涉及 ' + '、'.join(label for _, label, _ in items) + '。',
                '检查输出使能、外部激励和隔离路径。仅多个开漏同时拉低可以共用此节点。',
                net=n, related=[r['id'] for r in rows], origin=BOUNDARY)
    return drivers


def connections(ctx):
    drivers = driver_conflicts(ctx)
    checked = set()

    def pullup(r, net, supply, released):
        if not net or net in checked or net in ctx.fixed or net in ctx.uncertain:
            return
        if any(mode != 'od_low' for _, _, mode in drivers.get(net, [])):
            return
        legs = list(ctx.resistors(net))
        if any(n in ctx.power for _, n in legs):
            return
        checked.add(net)
        # Indirect bias or another domain may exist. Do not add a parallel pull blindly.
        uncertain = any(n != ctx.ground for _, n in legs) or bool(ctx.volts.get(net, 0) > .01)
        eligible = released and not legs and not uncertain and not drivers.get(net)
        change = fixes.pullup(ctx, r, net, supply) if eligible else None
        ctx.add('pullup', 'unknown' if uncertain else 'review', r,
                '未识别到直连已选正电源的上拉。' + ('存在其他偏置路径，需确认实际驱动。' if uncertain else
                '输出释放时可能没有确定的高电平。'),
                '核对外部或内部上拉、电源域、允许灌电流和总线电容。', net=net, trial=change)

    for pin in ctx.pins.values():
        if pin['mode'] in ('release', 'od_low') and ctx.rows[pin['id']]['kind'] != 'open':
            pullup(ctx.rows[pin['id']], pin['net'], pin['supply'] if pin['ground'] == ctx.ground else None,
                   pin['mode'] == 'release')
    for r in ctx.rows.values():
        k, q, p, pid = r['kind'], r['ports'], r['params'], r['id']
        if k == 'open':
            continue
        if ctx.raw[pid].get('pending_roles') or ctx.uncertain.intersection(r['nets']):
            ctx.add('pin_unknown', 'unknown', r, '涉及待确认的引脚或网络，跳过依赖连接方向的审查。',
                    '先确认符号脚序和网络归属。')
            continue
        if k in ('D', 'LED', 'ZENER'):
            a, c = q['a'], q['k']
            if a == c:
                ctx.add('shorted_diode', 'review', r, '两个端子接在同一网络。', '核对旁路和脚序。', net=a)
            elif a in ctx.fixed and c in ctx.fixed:
                v = ctx.fixed[a] - ctx.fixed[c]
                if v > p['vf'] or k == 'ZENER' and p.get('vz') and -v > p['vz']:
                    change = fixes.led_series(ctx, r, fixes.led_limit(ctx, r)) if k == 'LED' else None
                    ctx.add('led_direct' if k == 'LED' else 'diode_direct', 'high', r,
                            f'直接跨接理想源，A 对 K 为 {v:.5g} V。模型将导通且没有串联限流路径。',
                            '核对限流电阻或恒流驱动。' + ('填写 LED 电流上限后可试算串阻。' if k == 'LED' and not change else ''),
                            net=a, trial=change, origin=BOUNDARY)
        elif k == 'D_ARRAY':
            from .static_clamps import direct
            for contact in direct(r, ctx.fixed):
                ctx.add('array_direct', 'high', r, contact['key'] + ' 正向跨接两个理想电位，缺少外部限流路径。',
                        '核对实际源内阻或串联电阻后再计算注入电流。', net=contact['mid'], origin=BOUNDARY,
                        source=r['datasheet'], basis='手册第 1 页脚序，正向压降为场景假设。')
        elif k == 'COMP' and q.get('plus') != q.get('minus') and q.get('supply') in ctx.power:
            released = ctx.result and ctx.result['states'].get(pid) == 'off'
            pullup(r, q.get('out'), q['supply'], released)
        elif k in ('M', 'PMOS'):
            gate, source = q['gate'], q['s']
            if gate not in drivers and gate not in ctx.fixed and not any(
                    n == source or n in ctx.fixed for _, n in ctx.resistors(gate)):
                ctx.add('gate_bias', 'review', r, '栅极没有明确的静态驱动或直连偏置电阻，复位时电位待确认。',
                        '核对内部偏置、驱动器和栅源间' + ('上拉' if k == 'PMOS' else '下拉') + '。场景指定通断不能证明栅压。', net=gate)
        elif k == 'OP' and ctx.roles[pid]['role'] in ('feedback', 'buffer'):
            out, inv = q.get('out'), q.get('minus')
            if not out or not inv or out != inv and not any(n == out for _, n in ctx.resistors(inv)):
                ctx.add('feedback', 'review', r, '预期线性工作，未找到输出至反相端的直接连线或单电阻反馈。',
                        '核对反馈极性、跨级反馈和场景中设为开路的元件。', net=out or '')
        elif k in ('Q', 'PNP'):
            b, e = q['base'], q['e']
            if b in ctx.fixed and e in ctx.fixed and (ctx.fixed[b] - ctx.fixed[e]) * (1 if k == 'Q' else -1) > p['vbe']:
                ctx.add('base_direct', 'high', r, '基极和发射极被理想源直接驱动，正向压差超过模型 VBE。',
                        '核对基极串阻和驱动电流。', net=b, origin=BOUNDARY)


def logic(ctx):
    for pin in ctx.result['gpio']:
        key, mode = pin['key'], pin['mode']
        bounds = ctx.req.get('logic', {}).get(key)
        if not bounds:
            continue
        r = ctx.rows[pin['id']]
        if pin['volts'] is None or pin['ground'] not in ctx.volts:
            ctx.add('logic_unknown', 'unknown', r, pin['role'] + ' 未获得相对本端地的电压。',
                    '核对回流路径和驱动。', net=pin['net'], origin=DC)
            continue
        v = pin['volts'] - ctx.volts[pin['ground']]
        lo, hi = bounds['vil'], bounds['vih']
        if (mode in ('high', 'release') and v < hi - 1e-8 or
                mode in ('low', 'od_low') and v > lo + 1e-8 or mode == 'z' and lo + 1e-8 < v < hi - 1e-8):
            ctx.add('logic_level', 'high' if mode != 'z' else 'review', r,
                    f"{pin['role']} 为 {v:.5g} V，未满足所设接收门限（低 ≤ {lo:g} V，高 ≥ {hi:g} V）。",
                    '确认接收端与 GPIO 共地，核对输出负载、上拉电源及电平转换。', net=pin['net'], origin=DC)


def ratings(ctx, r, flows):
    k, pid, ns, q = r['kind'], r['id'], r['nets'], r['ports']
    raw, volts = ctx.raw[pid], ctx.volts
    origin = DC if ctx.result else BOUNDARY
    if k == 'C' and raw.get('positive_pin') in raw.get('pin_numbers', []) and set(ns) <= volts.keys():
        idx = raw['pin_numbers'].index(raw['positive_pin'])
        if idx < 2:
            v = volts[ns[idx]] - volts[ns[1 - idx]]
            if v < -.001:
                ctx.add('cap_reverse', 'high', r, f'标记的电容正端相对负端为 {v:.5g} V。',
                        '核对正负脚编号、供电方向及允许反压。', net=ns[idx], origin=origin)
    for metric, limit, proof, grade in limits(raw):
        terminals = None
        if metric == 'voltage_V' and len(ns) == 2:
            terminals = ns
        elif metric in ('vgs_V', 'vds_V') and k in ('M', 'PMOS'):
            terminals = (q['gate' if metric == 'vgs_V' else 'd'], q['s'])
        if terminals and set(terminals) <= volts.keys():
            value, unit = abs(volts[terminals[0]] - volts[terminals[1]]), 'V'
            label = {'voltage_V': '端电压幅值', 'vgs_V': '|VGS|', 'vds_V': '|VDS|'}[metric]
        elif metric in ('power_W', 'current_A') and k in ('R', 'D', 'L', 'LED', 'ZENER') and pid in flows:
            power = metric == 'power_W'
            label, unit = ('耗散功率', 'W') if power else ('电流幅值', 'A')
            value = abs(flows[pid]['mW' if power else 'mA']) / 1000
            if k == 'LED' and not power and flows[pid]['mA'] > 0:
                continue  # Forward current is checked together with the scenario target.
        else:
            continue
        if value > limit + 1e-10:
            ctx.add('over_limit', 'critical' if grade == 'verified' else 'review', r,
                    f'{label} {value:.5g} {unit}，超过所列 {limit:g} {unit}。',
                    '核实规格来源、极限条件和降额，复查最坏工况。', basis=proof, origin=origin)


def supply(ctx, r, included):
    # A missing quiescent current does not erase an observable supply voltage.
    pid, q = r['id'], r['ports']
    a, b = q.get('supply'), q.get('return')
    origin = DC if ctx.result else BOUNDARY
    if a and a == b:
        ctx.add('supply_tied', 'high', r, '正供电与回流端同网。', '检查供电对及符号映射。', net=a)
        return
    if a in ctx.volts and b in ctx.volts and ctx.volts[a] < ctx.volts[b] - .01:
        ctx.add('supply_reversed', 'critical', r, f'正供电相对回流端为 {ctx.volts[a]-ctx.volts[b]:.5g} V。',
                '核对供电方向、符号引脚和局部参考地。', net=a, origin=origin)
    if pid in included:
        return
    for spec in identify_all(ctx.raw[pid]):
        if spec['kind'] in ('ZENER', 'ZD'):
            continue
        positive, negative = spec['nets']['positive'], spec['nets']['negative']
        if positive not in ctx.volts or negative not in ctx.volts:
            continue
        nets = {n: [ctx.volts[n]] for n in spec['nets'].values() if n in ctx.volts}
        for event in from_nets(spec, [0], nets, axis_unit='point', scope=origin):
            if event['code'] not in ('absolute_supply', 'supply_high', 'supply_low', 'bus_range', 'supply_reversed'):
                continue
            if event['code'] == 'supply_reversed' and (a, b) == (positive, negative):
                continue
            ctx.add(event['code'], event['severity'], r, event['reason'], event['fix'],
                    net=positive, source=event['source'], basis=event['basis'], origin=origin)


def expectations(ctx, r, check):
    pid = r['id']
    k = r['kind']
    values = check['values']
    if k == 'LED':
        limit = fixes.led_limit(ctx, r)
        if limit is None and values.get('IF_mA', 0) > 1e-8:
            ctx.add('led_limit_unknown', 'unknown', r, f"正向电流 {values['IF_mA']:.5g} mA，未指定允许电流。",
                    '按型号和亮度要求核实电流上限。', net=r['ports']['a'], origin=DC)
        if limit is not None and values.get('IF_mA', 0) > limit + 1e-6:
            ctx.add('led_current', 'high', r, f"正向电流 {values['IF_mA']:.5g} mA，超过给定上限 {limit:g} mA。",
                    '核对额定条件和设计电流，增大串联电阻后复算。', net=r['ports']['a'],
                    trial=fixes.led_resistor(ctx, r, limit), origin=DC)
    if check['status'] not in ('mismatch', 'review'):
        return
    change = None
    code = 'purpose_' + check['status']
    if k == 'LED' and check['expect'] == 'on' and values.get('VAK_V', 0) < -.05:
        code, change = 'led_reverse', fixes.swap_led(ctx, r)
    elif (k in ('Q', 'PNP') and check['role'] == 'switch' and check['expect'] == 'on'
          and ctx.result['states'].get(pid) == 'active'):
        code, change = 'bjt_drive', fixes.bjt(ctx, r)
    elif k == 'ZENER' and check['role'] == 'regulate' and values.get('minimum_mA'):
        code, change = 'zener_bias', fixes.zener(ctx, r)
    related = [change['resistor']] if change and 'resistor' in change else []
    ctx.add(code, 'high' if check['status'] == 'mismatch' else 'review', r,
            check['title'] + ' · ' + check['reason'], check['fix'], net=r['ports'].get('out', ''),
            related=related, trial=change, origin='预期与工作点')


def electrical(ctx):
    result = ctx.result
    included, flows = set(), {}
    if result:
        included.update(result['included'])
        included.update(s['id'] for s in result['power_tree']['stages'] if s['id'])
        flows = {x['id']: x for x in result['flows']}
        logic(ctx)
    for r in ctx.rows.values():
        pid = r['id']
        if r['kind'] == 'open' or ctx.raw[pid].get('pending_roles') or ctx.uncertain.intersection(r['nets']):
            continue
        if r['kind'] in LOADS | REGS | {'OP', 'COMP', 'INV', 'TIMER'}:
            supply(ctx, r, included)
        ratings(ctx, r, flows)
        if pid in ctx.solved_roles and r['kind'] == ctx.solved_roles[pid]['kind']:
            expectations(ctx, r, ctx.solved_roles[pid])
    if not result:
        return
    operating = {(w['part'], w['reason']): w for w in result['operating']}
    for alert in result['alerts']:
        pid, level = alert.get('id'), alert['severity']
        if level == 'info' or alert.get('code') in ('purpose_review', 'purpose_mismatch'):
            continue
        event = operating.get((pid, alert['reason']), {})
        code = event.get('code', alert.get('code', 'operating'))
        row = ctx.rows.get(pid)
        duplicate = {'reverse_bias': 'led_reverse', 'collector_floating': 'pullup',
                     'supply_reversed': 'supply_reversed'}.get(code)
        if duplicate and any(x['code'] == duplicate and x['id'] == pid for x in ctx.entries):
            continue
        ctx.add(code, level, row, alert['reason'], alert.get('fix', ''), ref=alert['ref'],
                net=(event.get('terminals') or {}).get('positive') or alert.get('net', ''), origin=DC,
                source=event.get('source', alert.get('source', '')), basis=event.get('basis', alert.get('basis', '')))
