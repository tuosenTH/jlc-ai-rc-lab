"""Two independent loads on one resistive feed. Pure teaching data."""
from .inventory import digest


def demo():
    parts, wires = [], []

    def add(ref, kind, value, roles, nets, center, contacts, group, **fields):
        parts.append(dict(id=ref, ref=ref, kind=kind, value=value, pin_roles=roles.split(),
                          pin_numbers=[str(i+1) for i in range(len(contacts))],
                          nets=nets.split(), x=center[0], y=-center[1],
                          pins=[[x, -y] for x, y in contacts], pending_roles=[], unresolved=[],
                          dc_region=dict(source='frame', title=group, key=group), **fields))

    def wire(net, *points):
        for (x, y), (u, v) in zip(points, points[1:]):
            wires.append(dict(net=net, a=[x, -y], b=[u, -v]))

    add('R1', 'R', '0.5R', 'P N', 'BAT VIN', (140, 120),
        [(100, 120), (180, 120)], '共同供电路径')
    wire('BAT', (40, 120), (100, 120))
    wire('VIN', (180, 120), (232, 120), (232, 380))
    for i, y, net, load in [(1, 120, 'DIGITAL', '33R'), (2, 380, 'AUDIO', '22R')]:
        add('U'+str(i), 'UNSUPPORTED', 'ME6210A33M3G', 'VSS VOUT VIN', 'GND '+net+' VIN',
            (390, y), [(390,y+70),(470,y),(310,y)], net+' 稳压器',
            sourceMetadata=dict(mpn='ME6210A33M3G', manufacturer='MICRONE',
                                package='SOT-23-3', sku='C236680'))
        add('R'+str(i+1), 'R', load, 'P N', net+' GND', (560,y+70),
            [(560,y+30),(560,y+110)], net+' 负载')
        wire('VIN', (232,y), (310,y))
        wire(net, (470,y), (560,y), (560,y+30))
        wire('GND', (390,y+70), (390,y+155), (560,y+155), (560,y+110))
        wire('GND', (390,y+155), (390,y+180))
    return dict(sheet='双路稳压与共同供电路径 · 教学电路', parts=parts, wires=wires,
                nets=['BAT', 'VIN', 'DIGITAL', 'AUDIO', 'GND'], issues=[], erc=[],
                source_sha256=digest(parts), teaching_fixture=True, network_demo=True)


def cases(data):
    if not data.get('network_demo'):
        raise ValueError('双路供电教学工况仅用于独立示例。')
    rows = []
    for title, volts, load in [('正常供电', 3.8, 22), ('接近拐点', 3.55, 22),
                               ('低电压', 3.4, 22), ('音频重载', 3.4, 18),
                               ('轻载超出手册', 3.4, 470)]:
        sources = [dict(net='BAT', volts=volts, limit_mA=260),
                   dict(net='DIGITAL', owner='U1', volts=3.3),
                   dict(net='AUDIO', owner='U2', volts=3.3)]
        edits = {'R3':dict(params=dict(ohm=load))}
        for pid in ('U1', 'U2'):
            edits[pid] = dict(params=dict(iq_mA=.0016))
        q = dict(revision=data['revision'], ground='GND', sources=sources, edits=edits,
                 gpio={}, logic={}, purposes={})
        rows.append(dict(name=title, scenario=q,
                         notes=[f'BAT 为 {volts:g} V，经 R1 的 0.5 Ω 供给两路。R2 为 33 Ω，R3 为 {load} Ω。',
                                '每路静态电流假设 1.6 µA，外部电流上限假设 260 mA。']))
    targets = [dict(metric='node_V', net=net, min=3.15, max=3.35) for net in ('DIGITAL', 'AUDIO')]
    targets.append(dict(metric='margin_mA', net='BAT', min=0))
    return rows, targets
