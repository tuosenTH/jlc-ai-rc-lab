"""Portable demonstration conditions. No private graph, physical data or embedded binary."""
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256

from .inventory import source_revision
from .static_coverage import demo


def event(t, state, *changes, **extra):
    return dict(time_s=t, state=state, source='软件台架', changes=list(changes), **extra)


def scene(graph, source='5V', load='3V3', volts=5, current=0):
    return dict(revision=source_revision(graph), ground='GND', states=['初始'],
                sources=[dict(net=source, volts=volts)], loads=[dict(net=load, current_A=current)],
                models=[], measurements=[], events=[event(0,'初始')])


def supply(graph, source='5V', output='3V3', load=.02, cap=47e-6):
    sc = scene(graph, source, output, 5, load)
    sc['sources'][0].update(battery_ohm=.2, wire_ohm=.1, rise_s=2e-5)
    sc['loads'][0].update(floor_V=.3, slew_s=1e-6, pin_F=1e-11)
    sc.update(stop_s=.006, step_s=2e-6, rails=[
        dict(net=output, input=source, kind='ldo', target_V=3.3, cap_F=cap, esr_ohm=.05, esl_H=1e-9,
             initial_V=0, output_ohm=.12, dropout_V=.2, soft_start_s=.001, disable_s=1e-6,
             limit_A=.25, iq_A=.0001, en_V=3.3, en_threshold_V=1.2, brownout_V=2.9, reset_delay_s=.0002)])
    return sc


def usb(graph):
    sc = scene(graph)
    states = ['enumeration','idle','periodic','full','suspend','resume']
    modes = {s:dict(phy_A=a/1000, cpu_A=b/1000, dma_A=c/1000, peripheral_A=d/1000, external_A=e/1000)
             for s,(a,b,c,d,e) in zip(states, [(2,4,0,1,2),(1,2,0,1,2),(2,4,1,2,3),
                                                (3,8,2,4,6),(.1,.2,0,0,0),(2,6,0,2,1)])}
    model = dict(rail_V=3.3, bus_V=5, conversion='buck', efficiency=.825, modes=modes,
                 source='固定软件算例', conditions='示例电流，未按具体芯片校准')
    sc.update(states=states, events=[], stop_s=.011, usb=dict(
        device=dict(speed='FS', device_class='CDC', buffer_bytes=128),
        descriptors=dict(endpoints=[dict(address=129, type='bulk', max_packet=64)]),
        host=dict(poll_frames=1, packets_per_frame=1, timeout_frames=2, payload_budget_bytes=64),
        current_model=model))
    for ms, state in zip((0,2,3,5,8,10), states):
        traffic = {}
        if state in ('periodic','full'):
            traffic = dict(endpoint=129, bytes_per_frame=32 if state=='periodic' else 64)
        sc['events'].append(event(ms/1000, state, traffic=traffic))
    return sc


def calibration(graph):
    sc = scene(graph)
    states = ['startup','idle','active','usb','sleep']
    sim = [dict(time_s=i/1000, current_A=x, state=states[i//2]) for i,x in enumerate(
           [.1,.11,.02,.02,.06,.07,.12,.14,.005,.005])]
    records = []
    for idx, name in enumerate(('合成训练 A','合成留出 B')):
        # Different origin and independent perturbation; not a recorded current trace.
        data = ['time_s,channel,current_A,state']
        for i, r in enumerate(sim):
            amps = 1.05*r['current_A']+.002+idx*(-1)**i*.0005
            data.append(f"{(i+idx*25)/1000:.6f},I,{amps:.9f},{r['state']}")
        raw = ('\n'.join(data)+'\n').encode()
        meta = dict(sample_rate_Hz=1000, range_A=.5, temperature_C=25, supply_V=5, probe='CH1',
                    bandwidth_Hz=400, probe_gain=1, zero_A=.001, noise_A=.0002, gain_uncertainty=.01,
                    capture_id=name, source='合成 CSV', conditions='五段确定性软件输入，未连接仪器',
                    channel='I', kind='synthetic', response='flat', sha256=sha256(raw).hexdigest())
        records.append(dict(base64=b64encode(raw).decode(), metadata=meta))
    sc.update(states=states, events=[event(i*.002,s) for i,s in enumerate(states)],
              calibration=dict(simulation=sim, records=records))
    return sc


def usb_calibration(graph):
    """Independent six-state fixture. Never use the waveform under test as capture data."""
    from .inventory import digest
    upstream = usb(graph)
    sc = deepcopy(upstream)
    states = sc['states']
    # mA = 3.3 / (5 * 0.825) times the rail budget plus the external bus load.
    currents = [7.6, 5.2, 10.2, 19.6, .24, 9.]
    records = []
    for idx in range(2):
        rows = ['time_s,channel,current_A,state']
        for ms, mode in enumerate((0, 0, 1, 2, 2, 3, 3, 3, 4, 4, 5)):
            amps = (currents[mode] + idx * (-1)**ms * .05) / 1000
            rows.append(f'{(ms + 25*idx)/1000:.6f},I,{amps:.9f},{states[mode]}')
        raw = ('\n'.join(rows)+'\n').encode()
        meta = dict(sample_rate_Hz=1000, range_A=.05, temperature_C=25, supply_V=5, probe='CH1',
                    bandwidth_Hz=400, probe_gain=1, zero_A=0, noise_A=.00005, gain_uncertainty=.01,
                    capture_id=f'usb-demo-{idx}', source='合成 CSV', conditions='USB 六状态软件测试，未连接仪器',
                    channel='I', kind='synthetic', response='flat', sha256=sha256(raw).hexdigest())
        records.append(dict(base64=b64encode(raw).decode(), metadata=meta))
    prediction = dict(action='usb', scenario=upstream, scenario_revision=digest(upstream), signal='bus_A')
    sc['calibration'] = dict(prediction=prediction, records=records)
    return sc


def examples():
    graph = demo()
    specs = []
    def add(key, title, action, sc):
        specs.append(dict(id=key, graph='demo', project='软件台架', title=title, action=action,
                          scenario=deepcopy(sc), basis='固定软件算例，参数可改。未采用实测波形或项目私有模型。',
                          needs={}))
    sc = supply(graph)
    sc['states'].append('负载阶跃')
    sc['events'].append(event(.003,'负载阶跃',dict(kind='load',target='3V3',value=.08,unit='A')))
    add('startup','软启动与负载阶跃','startup',sc)
    for key, title, field, value in [('low','最低初压 0 V','initial_V',0),
                                    ('cap','最大电容 68 µF','cap_F',68e-6),
                                    ('load','最大负载 140 mA','current_A',.14)]:
        c = supply(graph, load=.08)
        c['rails'][0]['initial_V'] = .25
        c['loads' if field=='current_A' else 'rails'][0][field] = value
        add('corner-'+key,'上电角点 · '+title,'startup',c)
    rc = scene(graph)
    rc.update(rc=dict(r_ohm=1000, c_F=1e-6, initial_V=0), stop_s=.006, step_s=3e-6)
    add('transient','1 kΩ 与 1 µF 充电','transient',rc)
    fw = scene(graph, '3V3', 'CTRL', 3.3)
    fw.update(states=['执行','外部中断'], events=[event(0,'执行'),event(1.003e-6,'外部中断',
              dict(kind='firmware',target='IRQ0',value='trigger',unit='event'))],
              firmware=dict(settings=dict(samples=12,breakpoints=[2,7],buffer='none',clock_Hz=125000000),
                            port_map=dict(gpio=2,adc=0)))
    add('firmware','RP2040 闭环与 IRQ0','firmware_timing',fw)
    th = scene(graph)
    th.update(stop_s=120, states=['发热','冷却'], events=[event(0,'发热'),event(15,'冷却',
              dict(kind='power',target='U3',value=.1,unit='W'))],
              thermal=dict(ambient_C=25,worst_ambient_C=40,ref='U3',power_W=1.5,cycles=2,
                  model=dict(Rtheta_JA=40, Rtheta_JC=5, Ctheta=.5, copper_mm2=100, pcb_factor=1.,
                             limit_C=100, package='示例', source='软件台架', conditions='假设铜面积 100 mm²')))
    add('thermal','两周期热负载 · 25 和 40 °C','thermal',th)
    add('usb','USB 六状态电流','usb',usb(graph))
    rf = scene(graph, '5V', 'EN', 0)
    rf['rf'] = dict(kind='ladder', elements=[dict(kind='series_R',value=33),dict(kind='shunt_C',value=33e-12)],
                    input='5V',output='EN',source_Z=50,load_Z=50,z0=50,start_Hz=1e4,stop_Hz=2e9,ppd=30,
                    edge_rise_s=2e-9,stackup=dict(kind='fixture',conditions='理想双端口夹具'))
    add('rf','33 Ω 与 33 pF 双端口','rf',rf)
    rf['rf'].pop('elements')
    rf['rf'].update(kind='line',width_mm=.3,length_mm=50,stackup=dict(kind='microstrip',height_mm=.17,
                             er=4.2,copper_um=35,return_model='ideal_plane'))
    add('line','50 mm 微带线估算','rf',rf)
    raw = b'# MHz S RI R 50\n1 0 0 0.9 0 0.9 0 0 0\n10 0 0 0.8 0 0.8 0 0 0\n100 0 0 0.7 0 0.7 0 0 0\n'
    part = dict(base64=b64encode(raw).decode(), sha256=sha256(raw).hexdigest(),origin='synthetic',
                source='合成二端口', conditions='相同频点，50 Ω 参考')
    rf['rf'] = dict(kind='touchstone',input='5V',output='EN',source_Z=50,load_Z=50,files=[part,part],
                    stackup=dict(kind='fixture',conditions='两个独立无反射衰减级'))
    add('s2p','Touchstone 两级级联','rf',rf)
    add('current','合成电流 · 训练与留出','current_calibration',calibration(graph))
    add('usb-current','USB 总线预测 · 合成留出','current_calibration',usb_calibration(graph))
    return specs
