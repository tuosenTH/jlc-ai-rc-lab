"""Deterministic host workload, separate from state-dependent power estimation."""
from .current_models import usb_state
from .inventory import digest
from .scenario_timeline import label, number, require

FRAME = {'FS': .001, 'HS': .000125}
STATES = ('enumeration', 'idle', 'periodic', 'full', 'suspend', 'resume')


def _int(x, name, lo=0, hi=1000000):
    if type(x) is not int or not lo <= x <= hi:
        raise ValueError('无效整数 '+name)
    return x


def _endpoints(descriptors, speed):
    require(descriptors, 'endpoints')
    endpoints = {}
    for ep in descriptors['endpoints']:
        require(ep, 'address', 'type', 'max_packet')
        addr = _int(ep['address'], 'endpoint', 1, 143)
        if addr in endpoints or not (1 <= addr <= 15 or 129 <= addr <= 143):
            raise ValueError('端点重复或地址保留')
        packet = _int(ep['max_packet'], 'max_packet', 1, 1024)
        if ep['type']=='bulk':
            if packet not in ((8, 16, 32, 64) if speed=='FS' else (512,)):
                raise ValueError('批量端点包长与速度不符')
        elif ep['type']=='interrupt':
            if speed=='FS' and packet>64:
                raise ValueError('全速中断包超过 64 字节')
            _int(ep.get('interval_frames'), 'interval_frames', 1, 32768)
        else:
            raise ValueError('仅建模批量和中断数据端点')
        endpoints[addr] = ep
    if not endpoints:
        raise ValueError('需要数据端点')
    return endpoints


def schedule(device, descriptors, traffic, host):
    require(device, 'speed', 'device_class', 'buffer_bytes')
    speed = device['speed']
    if speed not in FRAME:
        raise ValueError('仅支持 FS 或 HS')
    label(device['device_class'], '设备类')
    frame = FRAME[speed]
    capacity = _int(device['buffer_bytes'], 'buffer_bytes', 1, 1<<24)
    endpoints = _endpoints(descriptors, speed)
    poll = _int(host.get('poll_frames'), 'poll_frames', 1)
    packets = _int(host.get('packets_per_frame'), 'packets_per_frame', 1, 64)
    timeout = _int(host.get('timeout_frames'), 'timeout_frames', 1)
    budget = _int(host.get('payload_budget_bytes'), 'payload_budget_bytes', 1, 1500 if speed=='FS' else 7500)
    if not isinstance(traffic, list) or not traffic or traffic[0].get('state')!='enumeration':
        raise ValueError('工作负载应从枚举开始')
    logs, occupancy, utilization, states, captures = [], [], [], [], []
    queue = dict.fromkeys(endpoints, 0)
    stalled, waiting = set(), {}
    lost = timeouts = sent = 0
    previous = None
    for block in traffic:
        require(block, 'state', 'frames')
        state = block['state']
        n = _int(block['frames'], 'frames', 1, 100000)
        if len(states)+n > 100000:
            raise ValueError('帧数超过 100000')
        if (state not in STATES or (state=='enumeration' and previous)
                or (state=='resume') != (previous=='suspend')):
            raise ValueError('未知状态或不合法的挂起、恢复顺序')
        if state=='enumeration':
            enumeration = n*frame
        active = state in ('full', 'periodic')
        if active:
            addr = _int(block.get('endpoint'), 'endpoint', 1, 143)
            if addr not in endpoints:
                raise ValueError('端点未声明')
            ep = endpoints[addr]
            interval = max(poll, ep.get('interval_frames', 1) if ep['type']=='interrupt' else 1)
            packet = ep['max_packet']
            if bool('packet_bytes' in block) == bool('bytes_per_frame' in block):
                raise ValueError('每帧须有唯一字节来源')
            fixed = block.get('packet_bytes')
            if fixed is not None and (not isinstance(fixed, list) or len(fixed)!=n):
                raise ValueError('固定包序列长度与帧数不符')
            responses = block.get('responses')
            if responses is not None and (not isinstance(responses, list) or len(responses)!=n
                    or not set(responses)<={'ACK','NAK','STALL','TIMEOUT'}):
                raise ValueError('握手脚本与帧序列不符')
            if block.get('clear_halt') is True:
                stalled.discard(addr)
                waiting.pop(addr, None)
            if 'capture' in block:
                captures.append(block['capture'])
            if addr < 128:
                drain = _int(block.get('drain_bytes'), 'drain_bytes')
        elif set(block)-{'state', 'frames'}:
            raise ValueError('非传输状态不能安排端点传输')
        for i in range(n):
            k = len(states)
            states.append(state)
            used = 0
            if active:
                incoming = (_int(fixed[i], 'packet_bytes', 0, packet) if fixed is not None else
                            _int(block['bytes_per_frame'], 'bytes_per_frame'))
                if addr >= 128:
                    # Shared DMA budget. Producer runs even when the host skips a poll.
                    accepted = min(capacity-sum(queue.values()), incoming)
                    queue[addr] += accepted
                    lost += incoming-accepted
                else:
                    queue[addr] = max(0, queue[addr]-drain)
                if k % interval == 0:
                    response = 'STALL' if addr in stalled else (responses[i] if responses else 'ACK')
                    available = queue[addr] if addr>=128 else incoming
                    limit = min(budget, packet*(1 if ep['type']=='interrupt' else packets))
                    size = min(available, limit)
                    if response=='ACK' and (not size or (addr<128 and size>capacity-sum(queue.values()))):
                        response = 'NAK'
                    if response=='ACK':
                        used = size
                        queue[addr] += -size if addr>=128 else size
                        sent += size
                        waiting.pop(addr, None)
                    if response=='STALL':
                        stalled.add(addr)
                        waiting.pop(addr, None)
                    if response=='NAK':
                        waiting.setdefault(addr, k)
                    timed_out = response=='TIMEOUT' or (addr in waiting and k+1-waiting[addr]>=timeout)
                    if timed_out:
                        timeouts += 1
                        waiting.pop(addr, None)
                    logs.append(dict(frame=k, time_s=k*frame, endpoint=addr, response=response,
                                     timeout=timed_out, bytes=used, packets=(used+packet-1)//packet))
            occupancy.append(sum(queue.values()))
            utilization.append(used/budget)
        previous = state
    failed = bool(timeouts or lost or stalled)
    return dict(status='blocked' if failed else 'simulated', speed=speed, frame_s=frame, states=states,
                enumeration_time=enumeration, frame_utilization=utilization, endpoint_events=logs,
                buffer_occupancy=occupancy, overflow_bytes=lost, transferred_bytes=sent,
                duration_s=len(states)*frame, timeouts=timeouts, stalled=sorted(stalled), captures=captures,
                assumptions=['利用率为已传有效载荷与主机预设帧预算之比。包时刻按轮询调度估算。'],
                scope=['工作负载级模型，未验证最高采样率、实际 USB 带宽、PHY 眼图或电气合规性。'])


def power_trace(schedule, current_model):
    require(current_model, 'source', 'conditions')
    source = label(current_model['source'], '电流来源')
    cond = label(current_model['conditions'], '电流适用条件')
    dt = schedule['frame_s']
    states = schedule['states']
    currents = {s: usb_state(current_model, s) for s in dict.fromkeys(states)}
    labels = ['phy_A','cpu_A','dma_A','peripheral_A','external_A','rail_A','bus_A']
    rows = [[i*dt, *(currents[state][k] for k in labels)] for i, state in enumerate(states)]
    device, bus = [r[-2] for r in rows], [r[-1] for r in rows]
    charge = sum(bus)*dt
    metrics = dict(charge_C=charge, mean_A=charge/(len(states)*dt), peak_A=max(bus),
                   energy_J=charge*current_model['bus_V'])
    rows.append([len(states)*dt, *rows[-1][1:]])
    return dict(**metrics, device_current=device, bus_current=bus, state_current_A=currents,
                current_trace=[dict(time_s=i*dt, current_A=value, state=states[i]) for i, value in enumerate(bus)],
                model_evidence=dict(sha256=digest(current_model), source=source, conditions=cond),
                cases=[dict(name='工作状态电流', metrics=metrics,
                            waveform=dict(columns=['time_s', *labels], rows=rows, interpolation='hold'))])


def experiment(sc):
    config = sc.get('usb')
    require(config, 'device', 'descriptors', 'host')
    step = FRAME.get(config['device'].get('speed'))
    if step is None:
        raise ValueError('速度未知')
    blocks = []
    stop = number(sc.get('stop_s'), 'stop_s', positive=True)
    for i, event in enumerate(sc['events']):
        end = sc['events'][i+1]['time_s'] if i+1 < len(sc['events']) else stop
        count = (end-event['time_s'])/step
        if abs(round(count)-count)>1e-7:
            raise ValueError('状态持续时间应为完整帧或微帧')
        if any(c['kind']!='usb' or c['value']!=event['state'] for c in event.get('changes', [])):
            raise ValueError('USB 模式与工作状态不一致')
        blocks.append(event.get('traffic', {}) | dict(state=event['state'], frames=round(count)))
    protocol = schedule(config['device'], config['descriptors'], blocks, config['host'])
    try:
        model = config.get('current_model', {})
        require(model, 'bus_V')
        feeds = [r for r in sc['sources'] if r['volts']==model['bus_V'] and
                 ('bus_net' not in config or r['net']==config['bus_net'])]
        if len(feeds) != 1:
            raise ValueError('USB 供电电压与场景不符或供电网络不唯一')
        power = power_trace(protocol, model)
    except ValueError as exc:
        return protocol | dict(status='blocked', diagnosis='已执行协议调度，负载停算。'+str(exc),
                               unresolved=[str(exc)], cases=[])
    return protocol | power
