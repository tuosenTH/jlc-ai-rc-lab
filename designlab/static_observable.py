"""Separate real DC references from the large resistances used to iterate device states."""
from collections import defaultdict
from .static_clamps import anchored


def screen(rows, used, ground, drives, volts, flows, states, excluded, owners):
    """Remove potentials that only exist because an off junction got a numeric shunt.

    A current source does not establish a voltage. If a floating group affects a
    controlled output or carries appreciable current we cannot retain the solution.
    Independent rails and passive branches can otherwise still be reported.
    """
    links = defaultdict(set)
    weak = set()
    for f in flows:
        pid = f['id']
        a, b = f['a'], f['b']
        kind = rows[pid]['kind']
        label = f['label']
        if label == '关断' or kind in ('Q', 'PNP') and states.get(pid) == 'off':
            weak.update((a,b))
            continue
        if (label in ('工作负载', '上游回算')
                or label == 'IC' and states.get(pid) == 'active'):
            continue
        links[a].add(b)
        links[b].add(a)
    if not weak:
        return used, flows, []
    known = anchored(links, set(volts), drives, ground)
    floating = anchored(links, set(volts) - known, weak - known, ground) - known
    # A shunt may not be used as phantom power, or as the input to a control law.
    if not floating:
        return used, flows, []
    for r in used:
        k, q = r['kind'], r['ports']
        inputs = {
            'OP': ('plus','minus','supply','return'), 'COMP': ('plus','minus','supply','return'),
            'REF': ('ref','a','k'), 'INV': ('in','supply','return'), 'TIMER': ('supply','return'),
        }.get(k, ())
        if any(q.get(key) in floating for key in inputs):
            raise ValueError(r['ref']+' 输入或参考端只通过关断支路偏置，无法确定输出。')
    for pid in owners:
        if rows[pid]['ports'].get('supply') in floating:
            raise ValueError(rows[pid]['ref']+' 的输入只通过关断支路供电，无法回算负载。')
    hide = set()
    for f in flows:
        if f['a'] not in floating and f['b'] not in floating:
            continue
        pid = f['id']
        if (abs(f['mA']) > 1e-6 or f['label'] in ('上游回算','工作负载')
                or rows[pid]['kind'] in ('Q','PNP') and states.get(pid) != 'off'):
            raise ValueError(f['ref']+' 缺少直流参考，关断等效电阻不能作为实际通路。')
        hide.add(pid)
    for pid in sorted(hide):
        r = rows[pid]
        nets = sorted(floating.intersection(r['nets']))
        excluded[pid] = dict(id=pid, ref=r['ref'], reason='、'.join(nets)+' 仅经关断支路取得数值参考，电位未知。')
        if pid in states:
            states[pid] = 'unknown'
    for net in floating:
        volts.pop(net, None)
    return ([r for r in used if r['id'] not in hide], [f for f in flows if f['id'] not in hide],
            sorted(floating))
