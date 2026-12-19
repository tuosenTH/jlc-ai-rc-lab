"""Conservative one-change hypotheses for unambiguous DC circuits."""
from math import floor, log10
from .inventory import digest

E24 = (10, 11, 12, 13, 15, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 43, 47, 51, 56, 62, 68, 75, 82, 91)


def standard(value, *, up=False):
    if not 1 <= value <= 1e9:
        return None
    scale = 10 ** (floor(log10(value)) - 1)
    values = [round(i * scale, 8) for i in (*E24, 100)]
    if up:
        return min(x for x in values if x >= value - 1e-10)
    return max(x for x in values if x <= value + 1e-10)


def isolated(ctx, node, allowed):
    return (node not in ctx.fixed and node not in ctx.uncertain
            and not any(p['net'] == node for p in ctx.pins.values())
            and all(r['kind'] == 'C' or r['id'] in allowed for r in ctx.adj[node]))


def resistance(ohm):
    if ohm >= 1e6:
        return f'{ohm/1e6:g} MΩ'
    if ohm >= 1e3:
        return f'{ohm/1e3:g} kΩ'
    return f'{ohm:g} Ω'


def resize(resistor, ohm, why, **extra):
    if ohm is None or ohm == resistor['value']:
        return None
    return dict(kind='resize', resistor=resistor['id'], ohm=ohm, old_ohm=resistor['value'],
                label=f"{resistor['ref']} 从 {resistance(resistor['value'])} 改为 {resistance(ohm)}", basis=why, **extra)


def bjt(ctx, row):
    q, p = row['ports'], row['params']
    b, c, e = q['base'], q['c'], q['e']
    rb, rc = list(ctx.resistors(b)), list(ctx.resistors(c))
    if len(rb) != 1 or len(rc) != 1 or e not in ctx.fixed:
        return
    (base, drive), (load, supply) = rb[0], rc[0]
    if drive not in ctx.fixed or supply not in ctx.fixed:
        return
    if not all(isolated(ctx, n, {row['id'], r['id']}) for n, r in ((b, base), (c, load))):
        return
    sign = 1 if row['kind'] == 'Q' else -1
    vb = sign * (ctx.fixed[drive] - ctx.fixed[e]) - p['vbe']
    ic = (sign * (ctx.fixed[supply] - ctx.fixed[e]) - p['sat']) / load['value']
    if vb <= 0 or ic <= 0:
        return
    max_r = vb * p['beta'] / ic
    return resize(base, standard(max_r * .9),
                  f"按场景 β = {p['beta']:g} 和饱和负载电流 {ic*1000:.5g} mA，基极串阻上界约 {resistance(max_r)}。"
                  '取上界的 90% 再向下选 E24 试算。需另查最小增益、驱动能力和温度。')


def zener(ctx, row):
    q, p = row['ports'], row['params']
    a, k = q['a'], q['k']
    if a not in ctx.fixed or not p.get('minimum_mA') or not p.get('vz'):
        return
    feed, load = [], []
    for resistor, net in ctx.resistors(k):
        if net == a:
            load.append(resistor)
        elif net in ctx.power:
            feed.append((resistor, net))
    if len(feed) != 1:
        return
    r, supply = feed[0]
    if not isolated(ctx, k, {row['id'], r['id'], *(x['id'] for x in load)}):
        return
    headroom = ctx.fixed[supply] - ctx.fixed[a] - p['vz']
    needed = p['minimum_mA'] / 1000 + sum(p['vz'] / x['value'] for x in load)
    if headroom <= 0:
        return
    max_r = headroom / needed
    return resize(r, standard(max_r * .9),
                  f'剩余压差 {headroom:.5g} V，最低稳压电流加负载分流为 {needed*1000:.5g} mA。'
                  f'串阻上界约 {resistance(max_r)}，按 90% 向下选 E24。需另查高输入、轻载时的耗散。')


def led_limit(ctx, row):
    values = [ctx.req.get('led_limit_mA')]
    rating = (ctx.raw[row['id']].get('ratings') or {}).get('current_A')
    if type(rating) in (int, float) and 0 < rating < 1e4:
        values.append(1000 * rating)
    return min((v for v in values if v is not None), default=None)


def led_series(ctx, row, limit):
    if limit is None:
        return
    a, k = row['ports']['a'], row['ports']['k']
    headroom = ctx.fixed[a] - ctx.fixed[k] - row['params']['vf']
    ohm = standard(headroom * 1000 / limit, up=True)
    if ohm:
        return dict(kind='series', part=row['id'], rail=a, net=k, ohm=ohm, limit_mA=limit,
                    label=f"在 {row['ref']} 阳极串入 {ohm:g} Ω",
                    basis=f'按剩余压差 {headroom:.5g} V 和上限 {limit:g} mA 向上选 E24。需另核对亮度和功耗。')


def led_resistor(ctx, row, limit):
    a, k = row['ports']['a'], row['ports']['k']
    for inner, outer in ((a, k), (k, a)):
        legs = list(ctx.resistors(inner))
        if outer not in ctx.fixed or len(legs) != 1:
            continue
        r, far = legs[0]
        if far not in ctx.fixed or not isolated(ctx, inner, {r['id'], row['id']}):
            continue
        drop = (ctx.fixed[far] - ctx.fixed[outer]) * (1 if inner == a else -1) - row['params']['vf']
        return resize(r, standard(drop * 1000 / limit, up=True),
                      f'仅一条串联支路。按可用压差 {drop:.5g} V 和上限 {limit:g} mA 向上选 E24。', limit_mA=limit)


def swap_led(ctx, row):
    a, k = row['ports']['a'], row['ports']['k']
    for n in (a, k):
        legs = list(ctx.resistors(n))
        if len(legs) != 1 or not isolated(ctx, n, {row['id'], legs[0][0]['id']}):
            continue
        return dict(kind='swap', part=row['id'], resistor=legs[0][0]['id'], label='仅在副本对调 ' + row['ref'] + ' 的 A / K',
                    basis='保持电阻、供电和 GPIO 指令不变。只检验极性假设，请对照原图符号、封装脚号和实物方向。')


def pullup(ctx, row, net, supply):
    if supply not in ctx.power or net in ctx.fixed or net in ctx.uncertain:
        return
    return dict(kind='pullup', part=row['id'], net=net, rail=supply, ohm=10000.,
                label=f'在 {net} 与 {supply} 之间试加 10 kΩ 上拉',
                basis='10 kΩ 仅为示例。只核对释放时能否建立静态电位，仍需检查低电平灌电流和上升时间。')


def trial_resistor_id(change):
    return 'R_trial_' + digest(change)[:12]


def apply_trial(graph, req, change):
    """Only server-created records reach this function. Do not accept arbitrary client patches."""
    kind = change['kind']
    if kind == 'resize':
        edit = req.setdefault('edits', {}).setdefault(change['resistor'], {})
        edit.setdefault('params', {})['ohm'] = change['ohm']
        return
    part = next(p for p in graph['parts'] if p['id'] == change['part'])
    if kind == 'swap':
        part['nets'] = part['nets'][::-1]
        return
    if kind not in ('pullup', 'series'):
        raise ValueError('不支持的试算类型。')
    token = digest(change)[:12]
    net = change['net']
    if kind == 'series':
        net = 'trial_' + token
        if net in graph['nets']:
            raise ValueError('临时节点与原有网络重名。')
        graph['nets'].append(net)
        part['nets'] = [net if n == change['rail'] else n for n in part['nets']]
    rid = trial_resistor_id(change)
    if any(rid in (r['id'], r['ref']) for r in graph['parts']):
        raise ValueError('试算电阻与原图实例重名。')
    graph['parts'].append(dict(id=rid, ref=rid, kind='R', value=f"{change['ohm']:.12g}",
                               nets=[change['rail'], net], pin_roles=['P', 'N'], pin_numbers=['1', '2'],
                               pageId=part.get('pageId', ''), unresolved=[], pending_roles=[]))
