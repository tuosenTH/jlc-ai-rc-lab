"""RP2040 functional timing. Simulator time is relative to reset release."""
from .firmware import checked, execute, image_data, verified_image
from .measurements import sample
from .scenario_timeline import number, require


def experiment(sc, store):
    from cosim import run
    cfg = sc.get('firmware')
    require(cfg, 'settings', 'port_map')
    require(cfg['port_map'], 'gpio', 'adc')
    ref = cfg.get('image')
    if ref is not None:
        require(ref, 'format', 'sha256')
        checked(store is not None and hasattr(store, 'folder'), '外部固件须从本机经确认的映像库加载')
        ref = ref | dict(raw=image_data(store, ref['sha256'], ref['format']))
    else:
        checked(any(row['volts']==3.3 for row in sc['sources']), '内置控制固件需要 3.3 V 边界')
    result = run(cfg['settings'], ref, cfg['port_map'], sc['events'])
    if result['status'] == 'measured':
        result['status'] = 'simulated'
    result['assumptions'] = ['外接 RC 为指定台架，GPIO/ADC 由端口映射提供，未据此认定整板可用。']
    return result


def configure(settings, port_map, timeline, port):
    from cosim import DEFAULT
    if settings is not None and not isinstance(settings, dict):
        raise ValueError('需要固件设置')
    raw = dict(settings or {})
    mapping = port_map or {}
    checked(isinstance(mapping, dict) and not set(mapping)-{'gpio', 'adc'}, '只支持一条 GPIO 和 ADC0')
    pin = mapping.get('gpio', (port or {}).get('pin', raw.get('pin', 2)))
    checked(type(pin) is int and 0 <= pin <= 25 and pin == raw.get('pin', pin)
            and mapping.get('adc', 0) == 0, 'GPIO 或 ADC0 映射不符')
    raw['pin'] = pin
    opt = dict(clock_Hz=125_000_000, breakpoints=[], reset_release_s=0, timeout_s=None,
               period_budget_s=None, watchdog_s=None, max_cycles=None, steps=200000,
               couple_adc=False, bootrom=False, pc_break=0)
    for k in opt:
        if k in raw:
            opt[k] = raw.pop(k)
    checked(not set(raw)-DEFAULT.keys(), '固件设置字段不支持')
    for key, low, high in [('clock_Hz', 1_000_000, 300_000_000), ('steps', 1, 8_000_000),
                           ('pc_break', 0, 0xffffffff)]:
        checked(type(opt[key]) is int and low <= opt[key] <= high, '无效的 '+key)
    for key in ('period_budget_s', 'watchdog_s', 'timeout_s', 'max_cycles'):
        if opt[key] is not None:
            number(opt[key], key, positive=True)
    release = number(opt['reset_release_s'], 'reset_release_s', 0)
    checked(isinstance(opt['breakpoints'], list) and all(
        type(i) is int and 0 <= i < raw.get('samples', 32) for i in opt['breakpoints']), '断点样本越界')
    irq = []
    released = False
    previous = -1
    for event in timeline or []:
        t = number(event.get('time_s'), 'time_s', 0)
        checked(t > previous, '固件时间线顺序错误')
        previous = t
        for change in event.get('changes', []):
            kind, target, value = change['kind'], change['target'], change['value']
            if kind == 'gpio' and target.upper() in (f'GP{pin}', f'GPIO{pin}', str(pin)):
                raise ValueError('固件输出脚存在外部驱动竞争')
            if kind == 'firmware':
                checked(target == 'IRQ0' and value == 'trigger', '未支持的固件事件')
                irq.append(t)
            elif kind == 'reset':
                checked(not released and value == 1 and release in (0, t), '仅支持首次释放复位')
                released = True
                release = t
            else:
                raise ValueError('该闭环仅支持 IRQ0 和首次释放复位，其他激励需要对应外设或电路模型')
    checked(len(irq) <= 256 and all(t >= release for t in irq), '中断超出预算或位于复位期间')
    opt.update(irq_ns=[(t-release)*1e9 for t in irq], reset_release_s=release)
    return raw, opt


def timings(result, opt):
    task = result['task']
    data = task['metrics']
    offset = opt['reset_release_s']
    hz = opt['clock_Hz']
    elapsed = result.pop('elapsed_ns') * 1e-9
    rows = next((c['waveform']['rows'] for c in result['cases']
                 if c['waveform']['columns'][-1] == 'ADC0_V'), None)
    samples = []
    for r in task['adc']:
        end = r.get('complete_ns')
        v = sample(rows, end*1e-9, -1) if end is not None and rows else None
        samples.append(r | dict(time_s=offset+r['time_ns']*1e-9, analog_before_V=r['voltage_V'],
                                complete_s=offset+end*1e-9 if end is not None else None, analog_after_V=v))
    periods = [dict(index=i, period_s=(b['time_ns']-a['time_ns'])*1e-9,
                    cycles=round((b['time_ns']-a['time_ns'])*1e-9*hz))
               for i, (a, b) in enumerate(zip(samples, samples[1:]), 1)]
    worst = sorted(periods, key=lambda x: -x['period_s'])[:10]
    cycles = round(elapsed*hz)
    timeout = result.get('timeout', False) or bool(opt['timeout_s'] and elapsed > opt['timeout_s'])
    over = bool((opt['period_budget_s'] and worst and worst[0]['period_s'] > opt['period_budget_s'])
                or (opt['max_cycles'] and cycles > opt['max_cycles']))
    feeds = [0.] + [s['complete_ns']*1e-9 for s in samples if s.get('complete_ns') is not None] + [elapsed]
    expired = bool(opt['watchdog_s'] and any(b-a > opt['watchdog_s'] for a, b in zip(feeds, feeds[1:])))
    edges = [dict(time_s=offset+t*1e-9, level=v, pin=data['pin']) for t, v in task['events_ns']]
    irq = []
    for r in result.pop('irq_trace'):
        req = r.get('request_ns')
        irq.append(r | dict(time_s=offset+r['entry_ns']*1e-9,
                            latency_s=None if req is None else (r['entry_ns']-req)*1e-9))
    if len(opt['irq_ns']) > len(irq):
        result.setdefault('unresolved', []).append('仿真结束前仍有中断未进入处理程序')
        over = True
    if offset:
        for c in result['cases']:
            for row in c['waveform']['rows']:
                row[0] += offset
    if timeout or over or expired:
        result['status'] = 'blocked'
    result['scope'].extend(['指令时钟为功能级估算，未模拟时钟抖动、真实板级中断、未使用外设或第二内核的硬实时行为。',
                            '看门狗以转换完成作为喂狗事件，仅判断超时，不触发真实芯片复位。纳秒字段与网表以释放复位为零点。'])
    if opt['irq_ns']:
        result['scope'].append('IRQ0 为合成请求，使用测试向量立即返回。延迟仅表示模拟器进入异常的时间。')
    result.setdefault('firmware_evidence', dict(sha256=data['firmware_sha256'], source='firmware/control.c',
                                                conditions='内置单核控制固件，按启动参数载入 SRAM'))
    result.update(instruction_count=data['instructions'], cycle_time=1/hz, elapsed_s=elapsed,
                  reset_release_s=offset, reset_reason='power_on', clock_Hz=hz, cycles=cycles, gpio_edges=edges,
                  adc_samples=samples, interrupts=irq, timeout=timeout, over_budget=over,
                  watchdog=dict(expired=expired, interval_s=opt['watchdog_s'], modeled='ADC completion'),
                  worst_events=worst, periods=periods, max_replay_error_mV=data.get('max_replay_error_mV'))
    return result


def external(ref, raw, opt, plant):
    """Replay causal prefixes to ADC requests without running guest code on the host."""
    from cosim import BUFFERS, DEFAULT
    evidence = verified_image(ref)
    checked(not opt['irq_ns'] and not opt['breakpoints'], '外部固件请使用原有向量与 PC 断点')
    cfg = DEFAULT | raw
    coupled = opt['couple_adc'] is True
    count = cfg['samples'] if coupled else 0
    checked(type(count) is int and 0 <= count <= 16 and (count+1)*opt['steps'] <= 8_000_000,
            '外部 ADC 闭环支持至多 16 次采样，总指令预算 800 万')
    if coupled:
        checked(count > 0 and cfg['buffer'] in BUFFERS, '外部模拟回路设置无效')
        for k, a, b in [('r_ohm', 10, 1e6), ('c_nf', .1, 10000), ('load_ohm', 100, 1e8)]:
            number(cfg[k], k, a, b)
    params = {k: opt[k] for k in ('steps', 'clock_Hz', 'bootrom', 'pc_break')}
    params.update(target=ref['target'], base=ref.get('base'))
    samples, cases, edges = [], [], []
    for _ in range(count+1):
        info = execute(ref['raw'], ref['format'], params, adc_codes=[s['adc'] for s in samples])
        pins = [[p['at_ns'], p['value']] for p in info['pins']
                if p['pin'] == cfg['pin'] and p['value'] in (0, 1)]
        checked(pins[:len(edges)] == edges, '重放时 GPIO 历史发生变化')
        edges = pins
        if not coupled:
            break
        checked(len(info['pins']) < 256 and not info['dual']['launched'], 'GPIO 记录过长或双核超出 ADC 闭环范围')
        checked(len(info['adc']) >= len(samples), '重放时 ADC 历史丢失')
        for r, observed in zip(samples, info['adc']):
            checked(observed['at_ns'] == r['time_ns'] and observed['code'] == r['adc']
                    and 'complete_ns' in observed, '外部固件 ADC 历史或转换完成状态不一致')
            r['complete_ns'] = observed['complete_ns']
        if len(samples) == count:
            break
        checked(info['state'] == 'adc_wait' and info['adc'][-1]['channel'] == 0, '指定窗口未观察到 ADC0 采样')
        when = info['adc'][-1]['at_ns']
        checked(edges and edges[0][1] == 1, 'ADC 采样前没有已知 GPIO 上升沿')
        v = plant(cfg, edges, when, 33.)['waveform']['rows'][-1][-1]
        number(v, 'ADC0', 0, 3.3)
        samples.append(dict(time_ns=when, adc=round(v*4095/3.3), voltage_V=v))
    metrics = dict(pin=cfg['pin'], instructions=info['executed'], firmware_sha256=ref['sha256'])
    if coupled:
        case = plant(cfg, edges, info['last']['at_ns']+500, 33., 2)
        rows = case['waveform']['rows']
        error = max(abs(s['voltage_V']-sample(rows, s['time_ns']*1e-9, -1)) for s in samples)
        checked(error <= .002, '外部固件减半步长重放误差超过 2 mV')
        metrics.update(max_replay_error_mV=1000*error)
        cases.append(case)
    waiting = info['state'] == 'adc_wait' and not coupled
    scope = [info['scope'], info['image']['boot'], '外部固件按摘要运行，未为它注入测试向量。']
    if coupled:
        scope.append('外接 3.3 V、25 Ω 驱动与 33 Ω 串阻，ADC0 在请求时采样。逐次重放程序前缀。')
    if waiting:
        scope.append('程序已在 ADC 请求处停下，未输入虚构采样数据。')
    if len(info['irqEntries']) == 256 or len(info['pins']) == 256:
        scope.append('中断或 GPIO 达到 256 条记录上限，只展示前缀。中断入口只跟踪核 0。')
    result = dict(kind='firmware_timing', title='RP2040 映像时序', status='simulated' if
                  info['state'] in ('breakpoint', 'adc_wait') and not waiting else 'attention',
                  firmware_evidence=evidence, diagnosis=info['reason'], scope=scope, cases=cases,
                  task=dict(events_ns=edges, adc=samples, settings=cfg, metrics=metrics),
                  timeout=info['state'] in ('budget', 'peripheral_gap'), elapsed_ns=info['last']['at_ns'],
                  breakpoints=[info['last']] if info['state']=='breakpoint' else [], irq_trace=info['irqEntries'],
                  execution=info)
    return timings(result, opt)
