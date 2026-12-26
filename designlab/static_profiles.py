"""Construct editable DC case lists without silently inventing firmware or load modes."""
from copy import deepcopy

from .inventory import digest
from .static_dc import number, prepare_rows
from .static_loads import MODES, catalog, resolve, suggest
from .static_plan import LABELS, LOADS, OPTIONS, plan
from .static_power import MODES as GPIO_MODES
from .static_review import FIELDS

MAX_CASES = 16


def scenario_digest(value):
    """Stamp new cross-client records without changing legacy review and batch identities."""
    def canonical(item):
        if isinstance(item, dict):
            return {k: canonical(v) for k, v in item.items()}
        if isinstance(item, list):
            return [canonical(v) for v in item]
        if type(item) is float and item.is_integer():
            return int(item)
        return item
    return digest(canonical(value))


def original(data, value, *, allow_empty_sources=False):
    if not isinstance(value, dict) or value.keys() - set(FIELDS):
        raise ValueError('每个工况只能包含静态场景字段。')
    if value.get('revision') != data['revision']:
        raise ValueError('工况与当前图纸版本不一致，请重新建立工况。')
    if not isinstance(value.get('ground'), str) or value['ground'] not in data['nets']:
        raise ValueError('工况需要有效的参考地。')
    sources = value.get('sources')
    if not isinstance(sources, list) or not (0 if allow_empty_sources else 1) <= len(sources) <= 32 or not all(
            isinstance(s, dict) and isinstance(s.get('net'), str) for s in sources):
        raise ValueError('每个工况需要 1 至 32 路边界源。')
    for s in sources:
        if s.keys() - {'net', 'volts', 'owner', 'source', 'role', 'manual', 'limit_mA', 'series_ohm'}:
            raise ValueError('存在未知的边界源字段。')
        if ('manual' in s and type(s['manual']) is not bool
                or any(not isinstance(s.get(k, ''), str) for k in ('owner', 'source', 'role'))):
            raise ValueError('请核对电源归属和边界用途。')
    if any(not isinstance(value.get(k, {}), dict) for k in ('edits', 'gpio', 'logic', 'purposes')):
        raise ValueError('请核对工况参数、GPIO、门限和用途。')
    return deepcopy(value)


def demo_cases(data):
    if not data['demo']:
        raise ValueError('教学工况仅用于独立示例。')
    cases = []
    for name, current in [('上电后', 2.), ('待机', .25), ('正常工作', 8.), ('满载', 14.)]:
        sources = [dict(data['sources'][0], limit_mA=17.), dict(net='VIN', volts=5., limit_mA=20.)]
        scenario = dict(revision=data['revision'], ground='GND', sources=sources,
                        edits={'U1': dict(params=dict(iq_mA=1., drop=.5)),
                               'U2': dict(params=dict(load_mA=current))},
                        purposes={'Q1': dict(role='switch', expect='on')}, gpio={}, logic={})
        cases.append(dict(name=name, scenario=scenario, notes=[
            f'U2 耗流假设为 {current:g} mA，要求 Q1 饱和。3V3 上限 17 mA，VIN 为 5 V，稳压器静态耗流假设为 1 mA。',
            '各点彼此独立。上电后仅指指定的直流状态，不含启动浪涌或时序。']))
    return cases, [dict(metric='node_V', net='VLOAD', min=3.15, max=3.35)]


def mode_cases(g, base, rows, data):
    """Use only unambiguous local typical readings for previously unassigned loads."""
    from .static_supply import feed_reason
    from .static_dc import prepare_sources
    drives = prepare_sources(data, rows, base['ground'], base)[3]
    candidates = []
    for part in g['parts']:
        pid = part['id']
        row = rows[pid]
        if row['kind'] not in LOADS or 'load' in base.get('edits', {}).get(pid, {}):
            continue
        if row['params'].get('load_mA') is not None:
            continue
        candidates.append((row, catalog(part)))
    cases = []
    for mode, title in MODES.items():
        scenario = deepcopy(base)
        notes = []
        applied = 0
        for row, options in candidates:
            pid, ports, ref = row['id'], row['ports'], row['ref']
            key = suggest(options, mode)
            datum = next((x for x in options if x['key'] == key), None)
            reason = feed_reason(ports, scenario, datum, drives)
            if not ports.get('supply') or not ports.get('return') or ports['supply'] == ports['return']:
                notes.append(ref + ' 供电对待核。')
            elif not datum:
                notes.append(ref + ' 无唯一且条件明确的典型值，保持未填。')
            elif reason:
                notes.append(ref + ' ' + reason + '保持未填。')
            else:
                patch = scenario.setdefault('edits', {}).setdefault(pid, {})
                patch.setdefault('params', {})['load_mA'] = datum['mA']
                patch['current_key'] = key
                applied += 1
                notes.append(f"{ref} · {datum['label']} · {datum['token']}，仅作典型值试算。")
        if applied:
            notes.insert(0, f'按本地索引补入 {applied} 个未填负载。其他已设负载和 GPIO 保持原值。')
            if len(notes) > 512:
                notes = notes[:511] + [f'另有 {len(notes)-511} 项，请在工况参数和未计入清单中逐项核对。']
            cases.append(dict(name=title, scenario=scenario, notes=notes))
    if not cases:
        raise ValueError('没有可自动补入的唯一典型值。可改用参数扫描或保存手动工况。')
    if len(cases) == 1:
        cases.insert(0, dict(name='原场景', scenario=deepcopy(base), notes=['保留尚未指定的负载，用于核对覆盖变化。']))
    return cases


def axis_values(g, data, base, rows, axis, store):
    """One typed axis, also used by the independent two-axis corner grid."""
    if not isinstance(axis, dict) or axis.keys() - {'kind', 'target', 'param', 'values'}:
        raise ValueError('扫描轴字段无效。')
    kind, target, param, values = (axis.get(k) for k in ('kind', 'target', 'param', 'values'))
    if not isinstance(target, str) or not isinstance(kind, str) or not isinstance(values, list) or not 2 <= len(values) <= MAX_CASES:
        raise ValueError(f'每个扫描轴需要明确对象和 2 至 {MAX_CASES} 个取值。')
    if kind != 'param' and param is not None:
        raise ValueError('该扫描轴不使用器件参数名。')
    axis_id = (kind, target, param)
    choices = []
    if kind in ('source', 'source_ohm'):
        hits = [i for i, s in enumerate(base['sources']) if s['net'] == target]
        if len(hits) != 1 or target == base['ground']:
            raise ValueError('电压扫描需选择当前场景的唯一边界源。')
        if kind == 'source_ohm':
            src = base['sources'][hits[0]]
            if src.get('role') != 'signal' or src.get('owner'):
                raise ValueError('源内阻扫描只适用于外部信号。')
        for v in values:
            if kind == 'source_ohm':
                v = number(v, 0, 1e9)
                if 0 < v < .001:
                    raise ValueError('请使用 0 或至少 0.001 Ω 的源内阻。')
                choices.append((f'{target} 内阻 {v:.9g} Ω', dict(index=hits[0], series_ohm=v)))
            else:
                v = number(v)
                choices.append((f'{target} {v:.9g} V', dict(index=hits[0], volts=v)))
    elif kind == 'gpio':
        found = next((p for p in data['gpio_pins'] if p['key'] == target), None)
        if not found:
            raise ValueError('未找到要切换的 GPIO。')
        for mode in values:
            if not isinstance(mode, str) or mode not in GPIO_MODES or (found['input_only'] and mode != 'z'):
                raise ValueError('GPIO 状态与该引脚不匹配。')
            choices.append((found['ref'] + ' ' + found['role'] + ' ' + GPIO_MODES[mode], dict(mode=mode)))
    elif kind in ('param', 'evidence'):
        row = rows.get(target)
        if not row:
            raise ValueError('找不到扫描的器件实例。')
        if kind == 'evidence':
            if row['kind'] not in LOADS or 'load' in base.get('edits', {}).get(target, {}):
                raise ValueError('手册工况只适用于已识别供电对的芯片负载。')
            part = next(p for p in g['parts'] if p['id'] == target)
            axis_id = ('param', target, 'load_mA')
            for key in values:
                opt = resolve(part, key, store)
                choices.append((f"{row['ref']} {opt['label']} {opt['token']}", dict(current_key=key, value=opt['mA'])))
        else:
            if not isinstance(param, str) or param not in row['params']:
                raise ValueError('要扫描的参数不适用于当前器件。')
            if param == 'load_mA' and not base.get('edits', {}).get(target, {}).get('load'):
                original_row = next(x for x in data['items'] if x['id'] == target)
                pair = original_row['ports']
                if not pair.get('supply') or not pair.get('return') or pair['supply'] == pair['return']:
                    raise ValueError('多电源芯片请先指定等效负载的两个端口，或扫描有分轨依据的手册工况。')
            for v in values:
                if param in OPTIONS:
                    if v not in OPTIONS[param]:
                        raise ValueError('无效的器件通断状态。')
                    val = {'off': '关闭', 'on': '导通', 'unknown': '未指定'}[v]
                else:
                    v = number(v, 0., 1e12)
                    val = f'{v:.9g}'
                title, _, unit = LABELS.get(param, param).partition(' / ')
                choices.append((f"{row['ref']} {title} {val} {unit}".strip(), dict(value=v)))
    else:
        raise ValueError('未知的扫描轴。')
    if len({digest(change) for _, change in choices}) != len(choices):
        raise ValueError('同一轴的取值不能重复。')
    return axis_id, choices


def set_axis(scenario, axis, change):
    kind, target, param = axis
    if kind == 'source':
        scenario['sources'][change['index']].update(volts=change['volts'], manual=True, source='工况指定电压')
    elif kind == 'source_ohm':
        scenario['sources'][change['index']]['series_ohm'] = change['series_ohm']
    elif kind == 'gpio':
        scenario.setdefault('gpio', {}).setdefault(target, {}).update(change)
    else:
        patch = scenario.setdefault('edits', {}).setdefault(target, {})
        patch.setdefault('params', {})[param] = change['value']
        if param == 'target':
            for source in scenario['sources']:
                if source.get('owner') == target:
                    source.update(volts=change['value'], manual=True, source='工况指定目标')
        if param == 'load_mA':
            patch.pop('load_record', None)
            patch.pop('current_key', None)
            if 'current_key' in change:
                patch['current_key'] = change['current_key']


def profiles(g, req, store=None):
    data = plan(g)
    if req.get('revision') != data['revision']:
        raise ValueError('当前图纸版本已变化，请重新生成工况。')
    mode = req.get('mode')
    targets = []
    if mode == 'demo':
        cases, targets = demo_cases(data)
    elif mode == 'network':
        from .network_example import cases as network_cases
        cases, targets = network_cases(data)
    elif mode == 'regulation':
        from .ldo_example import cases as regulation_cases
        cases, targets = regulation_cases(data)
    else:
        base = original(data, req.get('scenario'))
        prepared, rows, _ = prepare_rows(g, base, store, template=data)
        if mode == 'modes':
            cases = mode_cases(g, base, rows, prepared)
        elif mode == 'protection':
            from .static_clamps import cases as protection_cases
            cases, targets = protection_cases(data, rows, base, req)
        elif mode == 'sweep':
            from itertools import product
            axes = req.get('axes')
            if not isinstance(axes, list) or not 1 <= len(axes) <= 2:
                raise ValueError('请选择一项或两项扫描条件。')
            resolved = [axis_values(g, data, base, rows, axis, store) for axis in axes]
            for axis_id, _ in resolved:
                if axis_id[0] == 'param' and axis_id[2] == 'target':
                    outputs = [s['net'] for s in base['sources'] if s.get('owner') == axis_id[1]]
                    if not outputs:
                        raise ValueError('请先接入该稳压器输出再扫描目标电压。')
                    if any(k == ('source', outputs[0], None) for k, _ in resolved):
                        raise ValueError('该输出已在另一轴设置电压，请只使用一项。')
            if len({k for k, _ in resolved}) != len(resolved):
                raise ValueError('两个扫描轴不能重复设置同一参数。')
            combinations = list(product(*(opts for _, opts in resolved)))
            if len(combinations) > MAX_CASES:
                raise ValueError(f'组合超过 {MAX_CASES} 组，请减少取值。')
            cases = []
            for i, combination in enumerate(combinations):
                scenario = deepcopy(base)
                labels = []
                for (axis_id, _), (label, change) in zip(resolved, combination):
                    labels.append(label)
                    set_axis(scenario, axis_id, change)
                prepare_rows(g, scenario, store)
                name = ' · '.join(labels)
                cases.append(dict(name=f'{i+1:02d}　{name[:54]}', scenario=scenario, notes=labels))
        else:
            raise ValueError('请选择教学示例、手册模式、输入保护检查或参数扫描。')
    return dict(revision=data['revision'], cases=cases, targets=targets,
                scope='工况清单仅供核对。各工况分别求直流工作点，不推断程序时序或瞬态峰值。')
