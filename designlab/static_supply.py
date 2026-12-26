"""Supply evidence tied to physical pins. None of the tables describes a complete board."""
from collections import defaultdict
from math import isclose
import re

from .inventory import identity, norm

# Page numbers in this module count PDF pages from 1, including covers.
SHEETS = {
    'CH334F': ('WCH', 'CH334/335 V2.8 §4.2', 19,
               'https://atta.szlcsc.com/upload/public/pdf/source/20251203/8637D32ED47CF794A9A8B48356F899BC.pdf',
               '9e465af73c8572a1c0c774404b704953f1179d72fdfd817c0975d54ee2b73f08'),
    'CH340C': ('WCH', 'CH340 V3C §6.3', 9,
               'https://www.electrokit.com/upload/quick/5f/5e/6075_41035640.pdf',
               '5cb6dc879dd59ee50464e45f9cda081fa675fbe34e443220d7d5acd2d7618967'),
    'CH224K': ('WCH', 'CH224 V2.1 §8.2.3', 14,
               'https://atta.szlcsc.com/upload/public/pdf/source/20250227/6D68A1393FFD6E9F0B2393231A5DDBA5.pdf',
               'df4f8a9f305df715b1c3617e89505faaa2223a0e4053b44373c5deb565b63c0d'),
    'MCP4017T-103E/LT': ('MICROCHIP', 'DS22147A · IDD 注 8', 4,
                         'https://ww1.microchip.com/downloads/en/devicedoc/22147a.pdf',
                         '639a6adea91aa644803521328b5770290b7598002a73e4c41c6a4bb97340069d'),
    'LTH7R.': ('FM', 'LTH7R. V1.2 §七及注 3', 3,
               'https://atta.szlcsc.com/upload/public/pdf/watermark/20200922/C841234_3C53FAF5AD8735FEFC41B6316B95ED82.pdf',
               '18d90a1ce6a4750f411d08c4e3f1612039384a493b3100696a49b752da5ce009'),
    'XD7660': ('XINLUDA', 'XD/XL7660 Rev 2.3 §5.2', 3,
               'https://voron.ua/files/pdf/XINLUDA/XD7660.pdf',
               'a1367528311a934457d72c75bf9e2cc1ec023418327b855d9f2a35f150f1bdd8'),
    'RP2040': ('RASPBERRY PI', 'RP2040 §5.7.2 表 658', 601,
               'https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf',
               '32288d6569556cc8347a978b71af030f9e6d317f87f89f29b0c841cf016462c0'),
}

SHEETS['CH334P'] = SHEETS['CH334F']
# For CH334P the package library numbers the exposed ground pad 17 (0 in Fig. 1-1).
# Only qualify the verified package and full numbered role set, independent of import order.
USB_PACKAGES = {
    'CH334P': ('C5373042','QFN-16(3X3)','XO XI DM4 DP4 DM3 DP3 DM2 DP2 DM1 DP1 DMU DPU RESET#/CDP PGANG V5 VDD33 GND'),
    'CH340C': ('C84681','SOP-16','GND TXD RXD V3 D+ D- NC. OUT# CTS# DSR# RI# DCD# DTR# RTS# R232 VP')
}

# Each group lists *all* the physical pins needed for the corresponding conclusion.
# Supply names VDD, VCC and V+ may already be normalised to VP by the importer.
PINS = {
    'CH334F': {'V5': (19,), 'VDD33': (20,), 'GND': (25,)},
    'CH334P': {'V5': (15,), 'VDD33': (16,), 'GND': (17,)},
    'CH340C': {'V3': (4,), 'VCC': (16,), 'GND': (1,)},
    'CH224K': {'VDD': (1,), 'VBUS': (8,), 'GND': (11,)},
    'MCP4017T-103E/LT': {'VDD': (1,), 'VSS': (2,), 'B': (5,), 'W': (6,)},
    'LTH7R.': {'VCC': (4,), 'GND': (2,), 'BAT': (3,), 'PROG': (5,)},
    'XD7660': {'V+': (8,), 'GND': (3,), 'VOUT': (5,)},
    'RP2040': {'IOVDD': (1, 10, 22, 33, 42, 49), 'USB_VDD': (48,), 'ADC_AVDD': (43,),
               'VREG_VIN': (44,), 'VREG_VOUT': (45,), 'DVDD': (23, 50), 'GND': (57,)},
}
ALIASES = {'V+': {'VP', 'V+'}, 'VCC': {'VCC', 'VP'}, 'VDD': {'VDD', 'VP'},
           'VSS': {'VSS', 'VN'}, 'VREG_VIN': {'VREG_IN', 'VREG_VIN'}}
RP_RAILS = ('DVDD', 'IOVDD', 'USB_VDD')
RP_CASES = (
    ('active', 'BOOTSEL · USB 活动', (9.4, 1.2, 1.4), (14.7, 4.3, 2.0)),
    ('idle', 'BOOTSEL · USB 空闲', (9.0, 1.2, .2), (14.3, 4.3, .6)),
    ('active', 'Popcorn · 48 MHz', (10.9, 24.8, None), (16.6, 35.5, None)),
    ('sleep', 'Dormant', (.18, None, None), (4.2, None, None)),
    ('sleep', 'Sleep', (.39, None, None), (4.5, None, None)),
)


def sheet(part):
    ident = identity(part)
    code = ident['mpn']
    if code not in SHEETS or (part.get('review') or {}).get('replacement'):
        return None
    brand, title, page, url, checksum = SHEETS[code]
    maker = re.split(r'[(（]', ident['manufacturer'])[0].strip()
    if maker and maker != brand:
        return None
    if code in USB_PACKAGES:
        sku, package, roles = USB_PACKAGES[code]
        expected = {str(i):r for i,r in enumerate(roles.split(),1)}
        if (not maker or ident['sku'] != sku or ident['package'] != package
                or len(ident['pins']) != len(expected) or dict(ident['pins']) != expected):
            return None
    return dict(mpn=code, brand=brand, maker_known=bool(maker), title=title, url=url+'#page='+str(page),
                page=page, sha256=checksum)


def pin_map(part, code):
    """Return a map only for unambiguous physical pin numbers, roles and nets."""
    numbers = [str(n) for n in part.get('pin_numbers', [])]
    roles, nets = part.get('pin_roles', []), part['nets']
    if (len(numbers) != len(roles) or len(nets) != len(numbers)
            or len(set(numbers)) != len(numbers) or part.get('pending_roles')):
        return {}
    raw = (part.get('sourceMetadata') or {}).get('pins')
    if raw is not None:
        if not isinstance(raw, list) or any(not isinstance(p, dict) for p in raw):
            return {}
        original = {str(p.get('number')): p for p in raw}
        if len(original) != len(raw):
            return {}
    pins = {n: (norm(role), net) for n, role, net in zip(numbers, roles, nets)}
    mapped = {}
    for role, nums in PINS[code].items():
        names = ALIASES.get(role, {role})
        expected = {str(n) for n in nums}
        if {n for n, (name, _) in pins.items() if name in names} != expected:
            return {}
        if raw is not None and any(n not in original or original[n].get('nc')
                                   or norm(original[n].get('name')) not in names for n in expected):
            return {}
        found = {pins[n][1] for n in expected}
        if len(found) != 1:
            return {}
        net = found.pop()
        if not net or re.fullmatch(r'(?:NC|N/C|NO[ _-]?CONNECT)(?:[._-]\d*)?', norm(net)):
            return {}
        mapped[role] = net
    return mapped


def rp_binding(pins):
    """Only a single external rail with the core fed by the on-chip linear regulator."""
    if not pins:
        return None
    src, core, ret = pins['VREG_VIN'], pins['VREG_VOUT'], pins['GND']
    if (len({src, core, ret}) != 3 or pins['DVDD'] != core
            or any(pins[key] != src for key in ('IOVDD', 'USB_VDD', 'ADC_AVDD'))):
        return None
    return {'supply': src, 'return': ret, 'core': core}


def extra_options(part):
    from .static_loads import option
    doc = sheet(part)
    if not doc:
        return []
    code = doc['mpn']
    pins = pin_map(part, code)
    if not pins:
        return []
    result = []
    def add(mode, label, condition, test_v, caution, typ, maximum=None, **extra):
        for column, token in (('typ', typ), ('max', maximum)):
            if token is None:
                continue
            warning = ('' if doc['maker_known'] else '原图未注明厂商，先核对器件身份。') + caution
            result.append(option(mode, label, token, column, condition, doc['url'], doc['page'],
                                 source=doc['title'], sha256=doc['sha256'], caution=warning,
                                 test_v=test_v, partial=True, **extra))
    if code in ('CH334F','CH334P') and pins['V5'] == pins['VDD33'] != pins['GND']:
        cond = '25 °C，V5 与 VDD33 同接外部 3.3 V。'
        caution = '仅计集线器芯片，需核对端口速率和设备数，下游供电另计。'
        for label, ma in [('高速上行 · 4 个高速设备', 85), ('高速上行 · 1 个高速设备', 42),
                          ('高速上行 · 4 个全速设备', 25), ('高速上行 · 1 个全速设备', 21),
                          ('全速上行 · 4 个全速设备', 20)]:
            add('active', label, cond, 3.3, caution, f'{ma} mA')
        add('idle', '无下游设备', cond+'上行高速或全速，含 1.5 kΩ 上拉。', 3.3, caution, '0.3 mA')
        add('sleep', '深睡眠或未接主机', cond+'深睡眠不含 1.5 kΩ 上拉，或未接 USB 主机自行睡眠。',
            3.3, caution, '0.12 mA', '0.4 mA')
    elif code == 'CH340C' and pins['VCC'] == pins['V3'] != pins['GND']:
        cond = '25 °C，VCC 与 V3 同接 3.3 V，不含 USB 总线引脚负载。'
        add('active', '串口工作', cond, 3.3, '', '4 mA', '12 mA')
        add('sleep', 'USB 挂起', cond, 3.3, '', '0.04 mA', '0.15 mA')
    elif code == 'MCP4017T-103E/LT' and pins['VDD'] != pins['VSS']:
        caution = 'IDD 不含 B、W 端电阻网络电流，需单独核对。'
        add('active', 'I²C 写入', 'VDD 5.5 V，400 kHz，向滑动端写入全零。典型值为 25 °C。',
            5.5, caution, '45 µA', '80 µA')
        add('idle', 'I²C 停止后', 'VDD 5.5 V，STOP 后 SCL 和 SDA 拉高，滑动端为 0。典型值为 25 °C。',
            5.5, caution, '2.5 µA', '5 µA')
    elif code == 'XD7660' and pins['V+'] != pins['GND']:
        add('active', '自由振荡', 'V+ 5 V，25 °C，OSC 自由振荡。',
            5., '该行 RL 条件缺字。只作芯片自身电流参考，未生成负电源或回算输出负载。', '80 µA', '160 µA')
    elif code == 'LTH7R.' and pins['VCC'] != pins['GND']:
        caution = '第 4 页注 3 说明 ICC 含 PROG 支路，不含 BAT 充电电流。不能当作输入总电流。'
        add('active', '充电时芯片 ICC', 'VIN 5 V，结温 25 °C，RPROG 为 10 kΩ。', 5., caution,
            '170 µA', '500 µA', required_prog_ohm=10000.)
        add('idle', '充电终止后 ICC', '电气特性表，VIN 5 V，结温 25 °C。', 5.,
            '概述与电气表中的待机值不一致，需另行核对。'+caution, '70 µA')
        add('sleep', '关断 ICC', '按表列关断条件核对 PROG 断开、VCC 低于 VBAT 或欠压等状态。', None,
            '需先确认关断条件。'+caution, '38 µA', '50 µA')
    elif code == 'RP2040':
        binding = rp_binding(pins)
        if not binding:
            return []
        for mode, label, typ, maximum in RP_CASES:
            if None in typ or None in maximum:
                continue
            for column, values in [('avg_typ', typ), ('avg_max', maximum)]:
                terms = dict(zip(RP_RAILS, values))
                total = round(sum(values), 9)
                result.append(option(mode, label, f'{total:g} mA', column,
                    '表 658 三项平均电流之和。按片内线性稳压器供内核，DVDD 仅折算到 VREG_VIN 一次。'
                    + ('典型值按室温和标称电压。' if column == 'avg_typ' else '按各项最大平均值相加，各项可能不同时出现。'),
                    doc['url'], doc['page'], source='分轨折算 · 表 658', sha256=doc['sha256'],
                    caution=('' if doc['maker_known'] else '厂商待核。') +
                            '仅为数秒平均分项估算。缺 ADC_AVDD、稳压器自身耗流和外围，不能代表整板总电流或瞬态峰值。',
                    test_v=3.3 if column == 'avg_typ' else None,
                    partial=True, binding=binding, components_mA=terms))
    return result


def validate_binding(part, proof, graph, scenario):
    """Recheck the graph and every source before inserting a derived single load."""
    binding = proof['binding']
    if binding != rp_binding(pin_map(part, 'RP2040')):
        raise ValueError('分轨依据与当前引脚不一致。')
    core = binding['core']
    sources = scenario.get('sources', [])
    if not isinstance(sources, list) or any(not isinstance(s, dict) for s in sources):
        raise ValueError('请核对分轨场景的电源设置。')
    if any(s.get('net') == binding['supply'] and s.get('role', 'power') != 'power' for s in sources):
        raise ValueError('片内稳压器的输入不能接到信号边界。')
    if (core == scenario.get('ground') or any(s.get('net') == core for s in sources)
            or set(binding.values()).intersection(graph.get('quarantine', {}).get('nets', ()))):
        raise ValueError('内核网络另有边界源、被选为地或有未确认连线，不能按片内稳压折算。')
    for p in graph['parts']:
        if p['id'] == part['id'] or core not in p['nets']:
            continue
        edit = scenario.get('edits', {}).get(p['id'], {})
        if (p.get('kind') != 'C' or p.get('pending_roles') or not isinstance(edit, dict)
                or 'load' in edit or set(p['nets']) != {core, binding['return']}):
            raise ValueError('内核供电还有其他支路，暂不按单路输入折算。请核对外部驱动和其他负载。')
    return {k: binding[k] for k in ('supply', 'return')}


def feed_reason(ports, scenario, datum, drives=None):
    """Before a solve only an explicit, positive, ground-referenced supply is certain."""
    supply, ret = ports.get('supply'), ports.get('return')
    if not supply or not ret or supply == ret:
        return '供电对不唯一或两端同网。'
    if ret != scenario['ground']:
        return '回流脚未直接接到所选参考地，需核对回流压降。'
    source = [s for s in scenario.get('sources', []) if s.get('net') == supply]
    if len(source) != 1:
        return '供电脚未唯一对应直连边界源，需核对串阻、开关和稳压输出。'
    source = source[0]
    if source.get('role', 'power') != 'power' or source.get('series_ohm', 0):
        return '当前边界为信号或有源内阻，需单独核对。'
    v = drives.get(supply) if drives is not None else source.get('volts')
    if type(v) not in (int, float) or not 0 < v <= 1000:
        return '供电电压未确认或不是正电压。'
    if datum and datum.get('test_V') is not None and abs(v-datum['test_V']) > 1e-6:
        return f"供电 {v:g} V 与手册测试电压 {datum['test_V']:g} V 不一致。"
    return ''


def neighbours(rows):
    by_net = defaultdict(list)
    for row in rows.values():
        if row['kind'] != 'open':
            for net in set(row['nets']):
                by_net[net].append(row)
    return by_net


def single_resistor(adj, owner, net, ret, raw):
    """Only one series branch, in parallel with optional DC-open bypass capacitors."""
    others = [r for r in adj[net] if r['id'] != owner and
              not (r['kind'] == 'C' and set(r['nets']) == {net, ret})]
    if len(others) != 1:
        return None
    r = others[0]
    if r['kind'] != 'R' or len(set(r['nets'])) != 2 or raw[r['id']].get('pending_roles'):
        return None
    return dict(id=r['id'], ref=r['ref'], ohm=r['params']['ohm'], net=next(n for n in r['nets'] if n != net))


def prog_resistor(part, adj, raw):
    pins = pin_map(part, 'LTH7R.')
    if not pins:
        return None
    row = single_resistor(adj, part['id'], pins['PROG'], pins['GND'], raw)
    return row if row and row['net'] == pins['GND'] else None


def prog_warning(part, proof, adj, raw):
    if 'required_prog_ohm' not in proof:
        return ''
    r = prog_resistor(part, adj, raw)
    if r and abs(r['ohm']-proof['required_prog_ohm']) < 1e-6:
        return ''
    label = f"{r['ref']} 为 {r['ohm']:g} Ω" if r else '未识别到唯一的 PROG 对地电阻'
    return f"{label}，与手册要求的 {proof['required_prog_ohm']:g} Ω 条件不符或未确认。"


def capacitor_check(graph, adj, raw, part, pins, role, pin):
    """A same-net, same-value part is only a candidate. No placement inference."""
    from circuit import magnitude
    net, ret = pins[role], pins['GND']
    board = graph.get('board_evidence') or {}
    pads = board.get('pins') or {}
    chip_pad = [p for p in pads.get(part['id'], []) if str(p.get('number')) == str(pin)]
    linked = len(chip_pad) == 1 and chip_pad[0].get('agrees') is True and chip_pad[0].get('net') == net
    caps = []
    def cap_F(value):
        try:
            return magnitude(value, 'C')
        except (ValueError, TypeError, OverflowError):
            return None
    for row in adj[net]:
        if row['kind'] != 'C' or set(row['nets']) != {net, ret}:
            continue
        original = raw[row['id']]
        v = cap_F(original.get('value'))
        pins_pcb = pads.get(row['id'], [])
        board_part = board.get('components', {}).get(row['ref'], {})
        both = linked and len(pins_pcb) == 2 and {p.get('net') for p in pins_pcb} == {net, ret}
        nominal = cap_F(board_part.get('value'))
        matches = (both and all(p.get('agrees') is True for p in pins_pcb)
                   and v is not None and nominal is not None and isclose(v, nominal, rel_tol=1e-12))
        caps.append(dict(id=row['id'], ref=row['ref'], value=original.get('value'), F=v,
                         candidate=v is not None and abs(v-1e-6) < 1e-15 and not original.get('pending_roles'),
                         pcb_match=bool(matches)))
    found = any(c['candidate'] for c in caps)
    return dict(role=role, pin=str(pin), net=net, return_net=ret, caps=caps, found=found, pad_matches=bool(linked),
                url=SHEETS['RP2040'][3]+'#page=155',
                note=('同网有标称 1 µF 候选，仍需确认安装位置。' if found else
                      '当前图纸未识别到直连的标称 1 µF 电容，请复核图纸范围、标称值和实物装配。')
                +'原厂图 20 要求输入、输出各有靠近对应引脚的 1 µF 电容。未核实距离和有效电容。')


def shunt_check(part, pins, adj, raw, sources, drives, ground, uncertain):
    """Conditional resistor current at the stated VDD range. Never an ICC or a solved source."""
    pos, sense, ret = pins['VDD'], pins['VBUS'], pins['GND']
    series = single_resistor(adj, part['id'], pos, ret, raw)
    probe = single_resistor(adj, part['id'], sense, ret, raw)
    out = dict(series=series, sense=probe, min_V=3.24, typ_V=3.3, max_V=3.36, shunt_limit_mA=30.,
               samples=[], reason='', note='VDD 支路电流需由芯片自身与并联稳压器共同承担。'
               '30 mA 为并联吸收能力，不能用作工作耗流。未模拟协议、启动或温升。')
    if not series or not probe or series['net'] != probe['net'] or len({pos, sense, ret, series['net']}) != 4:
        out['reason'] = '未识别到从同一输入分别接至 VDD 和 VBUS 检测脚的两条独立串阻。'
    elif ret != ground or {series['net'], pos, sense, ret} & uncertain or {pos, sense}.intersection(drives):
        out['reason'] = '参考地、待核连线或额外驱动与并联稳压假设冲突。'
    elif series['net'] not in drives or not any(
            s['net'] == series['net'] and s.get('role', 'power') == 'power' for s in sources):
        out['reason'] = '请先添加 '+series['net']+' 的电源边界，再按给定输入估算。'
    else:
        voltage = drives[series['net']]
        out['input_V'] = voltage
        if voltage <= out['max_V']:
            out['reason'] = '输入端未高于稳压区间上端，无法假定已经建立稳压。'
        else:
            for v in [out['min_V'], out['typ_V'], out['max_V']]:
                i = (voltage-v)/series['ohm']*1000
                out['samples'].append(dict(vdd_V=v, resistor_mA=i, resistor_mW=i*(voltage-v)))
            if any(x['resistor_mA'] > out['shunt_limit_mA'] for x in out['samples']):
                out['reason'] = '有串阻电流超过并联吸收能力。芯片自身耗流未知，需核实分流与串阻功耗。'
    return out


def describe_supply(part, graph, adj, raw, sources, drives, ground, uncertain):
    doc = sheet(part)
    if not doc:
        return {}
    code = doc['mpn']
    pins = pin_map(part, code)
    detail = dict(sheet=doc, pins=pins, notes=[])
    notes = detail['notes']
    if not doc['maker_known']:
        notes.append('原图未注明厂商，请先核对型号、封装和脚序。')
    if not pins or set(pins.values()) & uncertain:
        notes.append('供电脚、同名引脚网络或未连接标记有待核实，未进行供电折算。')
        return detail
    if code == 'CH224K':
        notes.append('K 型手册没有给出可直接采用的 ICC。Q/A 型的 1.8 mA 和 12 mA 不适用于 K 型。')
        detail['shunt'] = shunt_check(part, pins, adj, raw, sources, drives, ground, uncertain)
    elif code == 'RP2040':
        detail['domains'] = [dict(label=label, typ_mA=dict(zip(RP_RAILS, typ)), max_mA=dict(zip(RP_RAILS, maximum)))
                             for _, label, typ, maximum in RP_CASES]
        detail['bypass'] = [capacitor_check(graph, adj, raw, part, pins, role, pin)
                            for role, pin in [('VREG_VIN', 44), ('VREG_VOUT', 45)]]
        if rp_binding(pins):
            notes.append('内核与片内稳压器输出同网。表中三路数据齐全时，可把内核电流折算到输入一次。'
                         '电源网名不能确定内核实测电压。')
        else:
            notes.append('分轨供电或内核连接不同，按各自电源列出数据，未合成单路电流。')
        notes.append('数值为数秒平均电流，空缺项保持未知。ADC 供电、稳压器自身耗流、外部 Flash 和其他外围另核。')
    elif code == 'LTH7R.':
        detail['prog'] = prog_resistor(part, adj, raw)
        notes.append(prog_warning(part, {'required_prog_ohm': 10000.}, adj, raw)
                     or 'PROG 标称阻值与手册充电模式 ICC 的测试设置相符，仍须核实充电状态和输入条件。')
        notes.append('芯片 ICC 含 PROG 支路，不含流入电池的 BAT 电流。未据此推断实际充电电流或电池状态。')
    elif code in ('CH334F','CH334P'):
        notes.append('V5 和 VDD33 同网。请按外接 3.3 V、主机状态和下游速率逐项核对。'
                     if pins['V5'] == pins['VDD33'] else 'V5 和 VDD33 异网，不套用外接 3.3 V 工况。')
    elif code == 'CH340C':
        notes.append('V3 与 VCC 同网，按 3.3 V 工况核对串口状态。' if pins['V3']==pins['VCC']
                     else 'V3 与 VCC 异网，不套用外接 3.3 V 工况。')
    elif code == 'XD7660':
        notes.append('只列出 5 V 条件下的芯片自身电流。VOUT 的负载、电荷泵效率及启动未知。')
    elif code == 'MCP4017T-103E/LT':
        notes.append('表中 IDD 按 5.5 V 列出，B 与 W 间的电阻网络电流另计。')
    return detail


def trace(net, stop, rows, raw, uncertain):
    """Shortest passive paths to explicit boundaries. Never cross the common return."""
    from collections import deque
    if not net or net in uncertain:
        return []
    paths = []
    queue = deque([(net, [])])
    visited = {net}
    while queue:
        here, steps = queue.popleft()
        if here in stop:
            paths.append(dict(net=here, steps=steps))
            continue
        for row in rows[here]:
            kind, params = row['kind'], row['params']
            if raw[row['id']].get('pending_roles'):
                continue
            if kind in ('R', 'L'):
                terminals = row['nets']
            elif kind in ('SW', 'M', 'PMOS') and params.get('state') == 'on':
                terminals = row['nets'] if kind == 'SW' else [row['ports']['d'], row['ports']['s']]
            else:
                continue
            if here not in terminals:
                continue
            other = next((n for n in terminals if n != here), None)
            if not other or other in visited or other in uncertain:
                continue
            visited.add(other)
            step = dict(id=row['id'], ref=row['ref'], kind=kind, net=other,
                        ohm=params.get('ohm', params.get('dcr', params.get('ron'))))
            queue.append((other, steps+[step]))
    return paths


def initial_point(graph, scenario, ground):
    """Recompute DC voltages rather than accepting a client-supplied voltage table."""
    from .inventory import digest
    from .static_dc import run
    if scenario.get('ground') != ground:
        raise ValueError('直流与瞬态参考地不一致')
    data = run(graph, scenario)
    if not data.get('solved'):
        raise ValueError('指定直流工作点未求解，不能作为初态')
    return dict(kind='static', revision=scenario['revision'], scenario_revision=digest(scenario),
                volts=data['volts'], rails=data['rails'], missing=data['missing'], complete=data['complete'])


def report(graph, request, store=None):
    """Audit current coverage on one immutable scenario, including unsolved and disconnected loads."""
    from .static_plan import LOADS, plan
    from .static_profiles import original, scenario_digest
    from .static_review import Review
    from .static_loads import catalog, suggest, MODES
    mode = request.get('mode', 'active')
    if not isinstance(mode, str) or mode not in MODES:
        raise ValueError('请选择工作、待机或低功耗。')
    data = plan(graph)
    scenario = original(data, request.get('scenario'))
    review = Review(graph, scenario, store, template=data)
    measured = {x['id']: x for x in (review.result or {}).get('loads', [])}
    missing = {x['id']: x['reason'] for x in (review.result or {}).get('missing', [])}
    rows, sources, drives = review.rows, scenario['sources'], review.drives
    ground, uncertain, raw = review.ground, review.uncertain, review.raw
    adj = neighbours(rows)
    boundaries = set(drives) | {ground}
    paths = {}
    def links(net):
        if net not in paths:
            paths[net] = trace(net, boundaries, adj, raw, uncertain)
        return paths[net]
    entries = []
    for base in data['items']:
        row = rows[base['id']]
        if base['kind'] not in LOADS and row['kind'] not in LOADS:
            continue
        pid = row['id']
        part = raw[pid]
        manual = 'load' in scenario.get('edits', {}).get(pid, {})
        opened = row['kind'] == 'open'
        proof = row.get('current_evidence')
        options = catalog(part) if not manual and not opened else []
        suggested = suggest(options, mode)
        datum = next((x for x in options if x['key'] == suggested), None)
        detail = {} if opened or manual else describe_supply(part, graph, adj, raw, sources, drives, ground, uncertain)
        ports = row['ports']
        binding = next((x['binding'] for x in options if x.get('binding')), None)
        if binding:
            try:
                validate_binding(part, dict(binding=binding), graph, scenario)
                ports = binding
            except ValueError as exc:
                if detail:
                    detail['notes'].append(str(exc))
                options = []
        pos, ret = ports.get('supply'), ports.get('return')
        actual = measured.get(pid)
        pending = row['params'].get('load_mA') is None
        reason = feed_reason(ports, scenario, proof or datum, drives)
        if opened:
            state, reason = 'open', '本工况明确开路。'
        elif review.blocked:
            state, reason = 'blocked', '场景未取得有效工作点，先核对停算原因。'
        elif actual:
            reason = next((a['reason'] for a in review.result['alerts'] if a.get('id') == pid and
                           ('与耗流测试电压' in a['reason'] or '该耗流假设失效' in a['reason'])), '')
            state = 'partial' if reason or proof and (proof.get('partial') or proof.get('caution')) else 'included'
        elif not pending:
            state, reason = 'inactive', missing.get(pid, '已填电流，供电或回流未接入本次求解。')
        elif not pos or not ret or pos == ret:
            state, reason = 'unbound', '需要核对多个供电域或指定等效供电对。'
        elif not datum:
            state = 'review' if options else 'missing'
            reason = (reason+' ' if reason else '') + ('候选的条件或器件身份需逐项核对。' if options else
                                                      '没有可用的芯片耗流依据，请核对手册或录入实测值。')
        elif reason:
            state = 'review'
        else:
            state = 'ready'
        entries.append(dict(id=pid, ref=row['ref'], mpn=row['mpn'], module=row['group_name'], state=state,
                            supply=pos, return_net=ret, feeds=links(pos), returns=links(ret),
                            configured_mA=row['params'].get('load_mA'), included_mA=actual['mA'] if actual else None,
                            volts=actual['volts'] if actual else None, reason=reason, detail=detail,
                            options=len(options), suggested=datum if state == 'ready' else None,
                            evidence=proof, manual=manual))
    return dict(status='review', revision=data['revision'], mode=mode, scenario_key=scenario_digest(scenario),
                blocked=review.blocked, solved=bool(review.result), rows=entries,
                counts=dict(total=len(entries), included=sum(r['included_mA'] is not None for r in entries),
                            partial=sum(r['state'] == 'partial' for r in entries),
                            ready=sum(r['state'] == 'ready' for r in entries),
                            evidence=sum(bool(r['options']) for r in entries)),
                scope='按当前场景核对芯片供电。路径列出经过电阻、电感或已导通开关至各边界的一条最短连接，'
                      '不证明实际导通或安装位置。电流仅含已求解的负载，未把缺项记为零。')
