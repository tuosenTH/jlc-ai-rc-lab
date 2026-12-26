"""Opt-in, schematic-coupled DC regulation studies. No client-supplied models."""
from collections import Counter

from .ldo_curves import Curve
from .static_matrix import point, validated
from .static_plan import plan
from .static_profiles import original, scenario_digest
from .static_review import Review

SCOPE = ('仅对所选 LDO 用 25 °C 手册压差点作分段线性近似，其他稳压输出仍按理想边界。'
         '所列最大值的点间插值只是一种假设。VOUT = min(标称输出, VIN − 压差)，'
         '退出稳压的拐点与 98% 测试交点不同。只计算已接入的支路，不含负载随欠压重启、'
         '瞬态、电容稳定性、限流、热保护或整机保证。')
LABELS = dict(regulated='维持标称', knee='稳压拐点', dropout='退出稳压', blocked='未采用')


def selected(data, model):
    if (not isinstance(model, dict) or set(model) != {'part', 'column'}
            or not isinstance(model['part'], str) or model['column'] not in ('typ', 'max')):
        raise ValueError('请选择原图中的线性稳压器与压差列。')
    item = next((x for x in data['ldos'] if x['id'] == model['part']), None)
    if not item:
        raise ValueError('仅支持已核对的线性稳压器，不适用于降压开关电源。')
    return item, Curve.make(item, model['column'])


def terminal_values(review, item):
    row, q = review.rows[item['id']], item['ports']
    result = review.result
    if not result:
        return {}
    volts = result['volts']
    stage = next((r for r in result['power_tree']['stages'] if r.get('id') == item['id']), None)
    pad = lambda k: volts.get(q.get(k))
    return dict(vin_V=pad('supply'), out_V=pad('out'), enable_V=pad('enable'),
                output_mA=stage['mA'] if stage else None, input_mA=stage['input_mA'] if stage else None,
                upstream=stage['parent'] if stage else None, loss_mW=stage['loss_mW'] if stage else None,
                iq_mA=row['params'].get('iq_mA'), missing_ids=stage['missing_ids'] if stage else [],
                limit_mA=stage['limit_mA'] if stage else None, notes=stage['notes'] if stage else [])


def preflight(review, item):
    part = item['id']
    sheet, q = item['sheet'], item['ports']
    row = review.rows[part]
    if row['kind'] != 'LDO':
        return '本工况中器件已开路或被改为其他功能。'
    if row['params']['enable'] != 'on':
        return '未选择有效使能。'
    if q['return'] != review.ground:
        return '请将稳压器回流脚对应网络选为参考地。'
    source = next((s for s in review.req['sources'] if s.get('owner') == part), None)
    if not source:
        return '请在工况中添加该位号的稳压输出。'
    if row['params'].get('drop') is not None:
        return '已有手填压差，已保留原设置。请在独立工况中清空手填值再使用手册曲线。'
    if row['params'].get('target') != sheet['target_V'] or source.get('volts') != sheet['target_V']:
        return '目标或边界与手册标称输出不同，未替换已有电压。'
    if not review.result:
        return review.blocked or '理想工况未取得可对照的工作点。'
    first = terminal_values(review, item)
    if first['vin_V'] is None:
        return '原工况没有可用的输入电压，请设置 '+q['supply']+' 或接通上游供电。'
    if not first['upstream'] or first['input_mA'] is None:
        if first['output_mA'] is not None and first['output_mA'] < -1e-6:
            return '理想输出发生反灌，不能用正向压差模型。'
        return '上游供电不唯一、电压无效或仅由信号驱动。'
    return ''


def conditions(values, item, *, final):
    sheet = item['sheet']
    vin = values['vin_V']
    errors = []
    if vin is None or not values['upstream'] or values['input_mA'] is None:
        return ['缺少可信的输入供电和回算电流。']
    if vin >= sheet['abs_max_V']-1e-8:
        errors.append('输入达到或超过手册绝对上限。')
    elif vin < sheet['vin_min_V']-1e-8 or vin > sheet['vin_max_V']+1e-8:
        errors.append('输入不在手册所列工作范围内。')
    if 'enable_high_V' in sheet:
        ce = values['enable_V']
        if ce is None:
            errors.append('CE 电压未知，仅假设使能不足以采用压差模型。')
        elif ce > vin+.3+1e-8 or ce < -.3-1e-8:
            errors.append('CE 超出手册绝对额定范围。')
        elif ce <= sheet['enable_low_V']+1e-8:
            errors.append('CE 处于关断电平。')
        elif ce < sheet['enable_high_V']-1e-8:
            errors.append('CE 处于高、低电平门限之间。')
    if final:
        limit = values['limit_mA']
        if limit is not None and values['output_mA'] > limit+1e-6:
            errors.append('负载超过给定电流上限，本模型不含限流。')
        if values['loss_mW'] is None:
            errors.append('未取得正向耗散功率。')
        elif values['loss_mW'] >= sheet['dissipation_mW']-1e-6:
            errors.append(f"计算耗散 {values['loss_mW']:.6g} mW，达到或超过封装所列绝对上限。")
    return errors


def coupled_values(changed, item, values):
    """Report the final bounded solve consistently for one or several regulators."""
    values.update(changed.rows[item['id']]['ldo_result'])
    values['missing_refs'] = [changed.rows[pid]['ref'] for pid in values['missing_ids']]
    values['cautions'] = []
    if values['missing_ids']:
        values['cautions'].append('只计入已建模负载，压差可能随实际负载变化。')
    if values['iq_mA'] is None:
        values['cautions'].append('未提供静态电流，输入电流和器件耗散均未计入此项。')
    if 'enable_high_V' in item['sheet'] and abs(values['enable_V']-values['vin_V']) > 1e-6:
        values['cautions'].append('CE 达到高电平，但与手册测试时 CE 接 VIN 的条件不同。')
    return values


def evaluate(graph, data, case, targets, item, curve, store, *, engine=None):
    scenario = case['scenario']
    first = Review(graph, scenario, store, template=data, engine=engine)
    ideal = terminal_values(first, item)
    base = dict(name=case['name'], notes=case.get('notes', []), before=point(first, targets),
                ideal=ideal, blocked='', solved=False, coupled=None, after=None,
                state='blocked', state_label=LABELS['blocked'])
    reason = preflight(first, item)
    if reason:
        return dict(base, blocked=reason)
    errors = conditions(ideal, item, final=False)
    if errors:
        try:
            curve.lookup(ideal['output_mA']/1000)
        except ValueError as exc:
            errors.append(str(exc))
        return dict(base, blocked=' '.join(errors))
    try:
        changed = Review(graph, scenario, store, template=data, regulation=curve, engine=engine)
    except ValueError as exc:
        # A load can move outside the bounded table after the output voltage changes.
        # Keep that case in the report instead of turning one matrix row into an HTTP error.
        return dict(base, blocked='压差复算未采用。'+str(exc)[:500])
    if not changed.result:
        return dict(base, blocked=changed.blocked or '压差复算未取得可用工作点。')
    values = terminal_values(changed, item)
    errors = conditions(values, item, final=True)
    if errors:
        return dict(base, blocked=' '.join(errors))
    coupled_values(changed, item, values)
    after = point(changed, targets)
    after.update(partial=True, outcome='partial' if after['outcome'] == 'checked' else after['outcome'])
    values['changes'] = [dict(net=net, before_V=first.volts.get(net), after_V=changed.volts.get(net))
                         for net in sorted(set(first.volts) | set(changed.volts))
                         if net not in first.volts or net not in changed.volts or
                         abs(first.volts[net]-changed.volts[net]) > 1e-7]
    state = values['state']
    return dict(base, coupled=values, after=after, solved=True, state=state, state_label=LABELS[state])


def run(graph, request, store=None):
    if not isinstance(request, dict):
        raise ValueError('请提供压差试算设置。')
    base = {'project', 'mode', 'model'}
    mode = request.get('mode', 'circuit')
    if mode == 'bench':
        if request.keys()-base-{'volts', 'revision'}:
            raise ValueError('独立台架不接收原图工况或外部模型参数。')
        data = plan(graph)
        if request.get('revision') != data['revision']:
            raise ValueError('请按当前图纸版本重建台架。')
        item, curve = selected(data, request.get('model'))
        from .ldo_bench import stand
        return dict(stand(item, curve.column, request.get('volts', 3.4)), revision=data['revision'])
    allowed = base | {'scenario', 'matrix'}
    if mode == 'sweep':
        allowed.add('scan')
    if mode == 'window':
        allowed = {'project', 'mode', 'matrix', 'scenario', 'models', 'alternate', 'scan'}
    if mode == 'network':
        allowed = (allowed - {'model'}) | {'models', 'scan'}
        if 'scan' in request and not isinstance(request['scan'], dict):
            raise ValueError('请提供多路供电扫描设置。')
    if (mode not in ('circuit', 'sweep', 'network', 'window') or request.keys()-allowed
            or ('scenario' in request) == ('matrix' in request)):
        raise ValueError('请选择一个原场景或一份工况清单，不接受外部计算结果。')
    if 'scenario' in request:
        data = plan(graph)
        cases = [dict(name='当前场景', scenario=original(data, request['scenario']))]
        targets = []
        context = dict(scenario=cases[0]['scenario'])
    else:
        matrix = request['matrix']
        if not isinstance(matrix, dict) or matrix.keys()-{'revision', 'cases', 'targets'}:
            raise ValueError('只能基于原工况核对压差，请先移除选值或其他试算改动。')
        data, cases, targets, packet, _ = validated(graph, matrix)
        context = dict(matrix=packet)
    if mode == 'window':
        from .network_window import analyze
        return analyze(graph, data, cases, targets, context, request, store)
    if mode == 'network':
        from .power_network import network
        return network(graph, data, cases, targets, context, request.get('models'), store, request.get('scan'))
    if mode == 'sweep':
        from .ldo_sweep import sweep
        return sweep(graph, data, cases, targets, context, request.get('model'), request.get('scan'), store)
    item, curve = selected(data, request.get('model'))
    model = dict(part=curve.part, column=curve.column)
    label = item['ref']+' · '+('典型压差' if curve.column == 'typ' else '最大值列压差')+'模型'
    change = dict(kind='ldo', **model, label=label, fingerprint=scenario_digest(
        ['rc-lab-ldo-dc-v1', item['sheet'], model]))
    rows = [evaluate(graph, data, c, targets, item, curve, store) for c in cases]
    counts = Counter(row['state'] for row in rows)
    stats = {state: counts[state] for state in LABELS}
    stats.update(total=len(rows), solved=len(rows)-counts['blocked'],
                 below_98=sum(1 for x in rows if x['coupled'] and x['coupled']['below_98']))
    return dict(format='rc-lab-ldo-circuit-v1', device=item, revision=data['revision'], change=change,
                request=dict(context, model=model), cases=rows, targets=targets, counts=stats, scope=SCOPE)


def preview(data, offset):
    if data['format'] == 'rc-lab-network-window-v1':
        from .network_window import preview as window_preview
        return window_preview(data, offset)
    if data['format'] == 'rc-lab-power-network-v1':
        from .power_network import preview as network_preview
        return network_preview(data, offset)
    if data['format'] == 'rc-lab-ldo-sweep-v1':
        from .ldo_sweep import preview as sweep_preview
        return sweep_preview(data, offset)
    if data['format']=='rc-lab-ldo-bench-v1':
        return dict(checks=[{k:v for k,v in row.items() if k not in ('trace_V','netlist','log')}
                            for row in data['checks']], volts=data['volts'],
                    loads=data['sweep']['points'][offset:offset+12], column=data['column'], source=data['sheet']['url'])
    return dict(change=data['change'], source=data['device']['sheet']['url'],
                cases=[{k:x[k] for k in ('name', 'state', 'state_label', 'blocked', 'ideal', 'coupled')}
                       for x in data['cases'][offset:offset+4]])
