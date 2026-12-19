"""Small public fixture for the schematic-coupled dropout study."""
from .inventory import digest


def demo():
    def part(ref, kind, value, pins, nets, center, contacts, group, **fields):
        return dict(id=ref, ref=ref, kind=kind, value=value,
                    pin_numbers=[str(i+1) for i in range(len(contacts))],
                    pin_roles=pins.split(), nets=nets.split(), x=center[0], y=-center[1],
                    pins=[[x, -y] for x,y in contacts], pending_roles=[], unresolved=[],
                    dc_region=dict(source='frame', title=group, key=group), **fields)

    parts = [
        part('R1', 'R', '0.05R', 'P N', 'BAT VIN', (140, 120),
             [(100,120),(180,120)], '电源路径'),
        part('U1', 'UNSUPPORTED', 'ME6210A33M3G', 'VSS VOUT VIN', 'GND OUT VIN',
             (330,120), [(330,195),(410,120),(250,120)], '线性稳压器',
             sourceMetadata=dict(mpn='ME6210A33M3G', manufacturer='MICRONE',
                                 package='SOT-23-3', sku='C236680')),
        part('R2', 'R', '22R', 'P N', 'OUT GND', (510,185),
             [(510,145),(510,225)], '电阻负载')]
    paths = [('BAT', [(40,120),(100,120)]), ('VIN', [(180,120),(250,120)]),
             ('OUT', [(410,120),(510,120),(510,145)]),
             ('GND', [(330,195),(330,275),(510,275),(510,225)]),
             ('GND', [(330,275),(330,305)])]
    wires = [dict(net=net, a=[x,-y], b=[u,-v]) for net,path in paths
             for (x,y),(u,v) in zip(path, path[1:])]
    return dict(sheet='稳压器输入余量与电阻负载 · 教学电路', parts=parts, wires=wires,
                nets=['BAT','VIN','OUT','GND'], issues=[], erc=[], source_sha256=digest(parts),
                teaching_fixture=True, regulation_demo=True)


def cases(data):
    if not data.get('regulation_demo'):
        raise ValueError('稳压教学工况仅用于独立示例。')
    output = next(s for s in data['sources'] if s.get('owner') == 'U1')
    rows = []
    for volts, ohm in [(3.6,22), (3.4575,22), (3.4,22), (3.3,22), (3.2,22), (3.4,470)]:
        params = dict(revision=data['revision'], ground='GND',
                      sources=[dict(output), dict(net='BAT', volts=volts)],
                      edits={'R2':dict(params=dict(ohm=ohm))}, purposes={}, gpio={}, logic={})
        rows.append(dict(name=f'{volts:g} V · {ohm} Ω', scenario=params, notes=[
            '输入经 R1（0.05 Ω）接 U1，输出经 R2 回地。未计静态电流。'
            + ('470 Ω 用于演示手册点外停算。' if ohm==470 else '22 Ω 负载电流随输出变化。')]))
    return rows, [dict(metric='node_V', net='OUT', min=3.15, max=3.35)]
