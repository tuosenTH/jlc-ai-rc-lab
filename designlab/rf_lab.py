"""AC and Touchstone two-ports, real power-wave terminations, optional spectral edge."""
from bisect import bisect_left
import cmath
import math

import instrument_lab
from .interconnect import rf_line
from .scenario_timeline import label, number, prepare, report, require
from .touchstone import read
from .transient import crossings


PARAMS = ('S11', 'S21', 'S12', 'S22')


def _join(a, b):
    """Series connection of two scattering matrices, including reverse coupling."""
    p, q, r, s = a
    x, y, z, w = b
    d = 1-s*x
    if abs(d)<1e-14:
        raise ValueError('内部反射环路奇异，不能级联')
    return p+r*x*q/d, y*q/d, r*z/d, w+y*s*z/d


def _junction(left, right):
    reflection = (right-left)/(right+left)
    thru = 2*math.sqrt(left*right)/(left+right)
    return reflection, thru, thru, -reflection


def _delay(freq, data):
    slopes = []
    for x, y, a, b in zip(freq, freq[1:], data, data[1:]):
        slopes.append(-cmath.phase(b/a)/(2*math.pi*(y-x)) if min(abs(a),abs(b))>1e-12 else None)
    if not slopes:
        return [None]
    delay = [slopes[0]]
    for i in range(1, len(slopes)):
        left, right = slopes[i-1], slopes[i]
        dt1, dt2 = freq[i]-freq[i-1], freq[i+1]-freq[i]
        delay.append((left*dt2+right*dt1)/(dt1+dt2) if None not in (left, right) else None)
    return delay+[slopes[-1]]


def _edge(freq, data, delays, rise):
    """Gaussian-step spectrum. Midpoint quadrature avoids a singular DC sample."""
    rise = number(rise, 'edge_rise_s', positive=True)
    if (len(freq)<12 or freq[0]*rise>.01 or freq[-1]*rise<1.5 or abs(data[0].real)<1e-9 or
            abs(data[0].imag)>abs(data[0].real)*.1):
        return None, '频率覆盖或低频传输不足，不能估算阶跃。'
    delay = max(0., delays[0] or 0.)
    if delay>12*rise:
        return None, '群时延超过边沿积分窗口。'
    sigma = rise/2.5631031311
    df = 1.5/rise/512
    bins = []
    for i in range(512):
        f = (i+.5)*df
        k = bisect_left(freq, f)
        if k==0:
            h = data[0].real + 1j*data[0].imag*f/freq[0]
        else:
            h = data[k-1]+(data[k]-data[k-1])*(f-freq[k-1])/(freq[k]-freq[k-1])
        w = 2*math.pi*f
        bins.append((w, (h/data[0].real)*math.exp(-.5*(w*sigma)**2)*df/(math.pi*f)))
    rows = []
    for i in range(601):
        t = -3*rise+i*(11*rise+4*delay)/600
        rows.append([t, .5+.5*math.erf(t/(math.sqrt(2)*sigma)),
                     .5+sum((v*cmath.exp(1j*w*t)).imag for w,v in bins)])
    a, b = (crossings(rows, 2, level, 'rising') for level in (.1, .9))
    if not a or not b or b[0]['time_s']<=a[0]['time_s']:
        return None, '边沿未在给定频带和时窗内形成可分辨的 10% 至 90% 交越。'
    tr = b[0]['time_s']-a[0]['time_s']
    return dict(name='高斯边沿频谱复算', waveform=dict(columns=['time_s','input_norm','output_norm'],rows=rows),
                metrics=dict(input_rise_s=rise, rise_time=tr, distortion_s=tr-rise,
                             overshoot=max(0.,max(r[2] for r in rows)-1))), None


def _summarize(freq, matrices, source, load, edge=None):
    if not matrices or any(b<=a for a,b in zip(freq,freq[1:])):
        raise ValueError('交流频率无效')
    def pair(z):
        if not math.isfinite(z.real) or not math.isfinite(z.imag):
            raise ValueError('S 参数或阻抗非有限')
        return [z.real,z.imag]
    def loss(z):
        return -20*math.log10(abs(z)) if z else None
    s11, s21, _, _ = zip(*matrices)
    delay = _delay(freq,s21)
    vals = {k:[pair(m[j]) for m in matrices] for j,k in enumerate(PARAMS)}
    impedance = [pair(source*(1+v)/(1-v)) if abs(1-v)>1e-14 else None for v in s11]
    body = [[f, *pair(a), *pair(b), loss(a), loss(b), dt] for f,a,b,dt in zip(freq,s11,s21,delay)]
    cases = [dict(name='二端口频域', waveform=dict(columns=['frequency_Hz','S11_re','S11_im',
                  'S21_re','S21_im','return_loss_dB','insertion_loss_dB','group_delay_s'],rows=body),
                  metrics=dict(points=len(freq)))]
    unresolved, rise = [], None
    if edge is not None:
        case, note = _edge(freq,s21,delay,edge)
        if note:
            unresolved.append(note)
        else:
            cases.append(case)
            rise = case['metrics']['rise_time']
    else:
        unresolved.append('未给定输入边沿，不报告时域上升时间。')
    return dict(**vals, frequency_Hz=freq, input_Z=impedance, group_delay=delay, rise_time=rise,
                return_loss_dB=[loss(z) for z in s11], insertion_loss_dB=[loss(z) for z in s21],
                impedance_assumption=dict(source_Z=source, load_Z=load, normalization='real power waves'),
                cases=cases, unresolved=unresolved,
                scope=['S 参数为实数端接的功率波，复数以实部和虚部成对存储。零幅损耗及无定义的时延或阻抗留空。',
                       '群时延要求相邻频点相位变化小于 π。边沿为有限频带高斯阶跃估计，低频实部近似直流值。'])


def touchstone_cascade(files, source_Z, load_Z, *, edge_rise_s=None, stackup=None):
    source = number(source_Z, 'source_Z', .01, 1e6)
    load = number(load_Z, 'load_Z', .01, 1e6)
    if not 1<=len(files)<=32:
        raise ValueError('需提供 1 至 32 个双端口')
    cascade = None
    receipts, left = [], source
    for item in files:
        if isinstance(item, dict):
            require(item, 'data', 'sha256', 'source', 'conditions', 'origin')
            if item['origin'] not in ('measured','simulated','synthetic','unknown'):
                raise ValueError('S 参数来源类型未知')
            table = read(item['data'], expected_sha256=item['sha256'], source=item['source'],
                         conditions=item['conditions'])
            origin = item['origin']
        else:
            table, origin = read(item), 'unknown'
        z = table['reference_ohm']
        receipts.append({k:table[k] for k in ('reference_ohm','sha256','source','conditions')} | dict(origin=origin))
        if cascade is None:
            freq = table['frequency_Hz']
            cascade = [_junction(source, source)]*len(freq)
        if freq!=table['frequency_Hz']:
            raise ValueError('级联频率网格不一致，拒绝隐式插值或外推')
        connector = _junction(left, z)
        for i, prev in enumerate(cascade):
            cascade[i] = _join(_join(prev, connector), [complex(*table[k][i]) for k in PARAMS])
        left = z
    matrices = [_join(m, _junction(left, load)) for m in cascade]
    r = _summarize(freq, matrices, source, load, edge_rise_s)
    r.update(files=receipts, stackup=stackup, measured_S=any(x['origin']=='measured' for x in receipts))
    if not stackup:
        r['unresolved'].append('仅按文件参考面级联，层叠和实际互连未给出。')
    if any(x['origin']=='unknown' for x in receipts):
        r['unresolved'].append('文件来源未经确认，不认定为实测。')
    return r


def _ladder(elements):
    if not isinstance(elements,list) or not 1<=len(elements)<=96:
        raise ValueError('需指定有序 RLC 元件列表')
    deck, j = [], 0
    for i, x in enumerate(elements):
        require(x,'kind','value')
        if x['kind'] not in {k+'_'+p for k in ('series','shunt') for p in 'RLC'}:
            raise ValueError('不支持的支路')
        kind, part = x['kind'].split('_')
        nxt = '0' if kind=='shunt' else f'n{j+1}'
        value = number(x['value'], part, positive=True)
        deck.append(f'{part}{i} n{j} {nxt} {value}')
        j += kind=='series'
    return deck, f'n{j}'


def ac_sweep(graph, scenario):
    sc = prepare(graph, scenario)
    rf = sc.get('rf')
    require(rf, 'kind','input','output','source_Z','load_Z','stackup')
    p1, p2, g = rf['input'], rf['output'], sc['ground']
    if (len({p1,p2,g})!=3 or p1 not in {x['net'] for x in sc['sources']}
            or p2 not in {x['net'] for x in sc['loads']}):
        raise ValueError('端口与场景边界不符')
    src = number(rf['source_Z'], 'source_Z', .01, 1e6)
    load = number(rf['load_Z'], 'load_Z', .01, 1e6)
    kind, stack = rf['kind'], rf['stackup']
    require(stack, 'kind')
    if len(sc['events']) != 1 or sc['events'][0].get('changes'):
        raise ValueError('一次 AC 扫描只允许一个固定偏置，请按工作点分别建立场景')
    if len(sc['loads'])!=1 or len(sc['sources'])!=1 or sc['loads'][0]['current_A']!=0:
        raise ValueError('双端口测量须把其他偏置和负载显式纳入电路，端口仅由指定阻抗端接')
    if stack['kind']=='microstrip':
        require(stack, 'height_mm', 'er', 'copper_um', 'return_model')
        for key in ('height_mm', 'er', 'copper_um'):
            number(stack[key], key, positive=True)
        label(stack['return_model'], '回流条件')
    else:
        label(stack.get('conditions'), '层叠或参考面条件')
    if kind in ('antenna','PA','coupled','matching'):
        return report(sc, 'rf', '电磁模型待补', dict(status='blocked',
                      unresolved=['需要 HFSS 或实测 S 参数，当前没有完整电磁网络。'],
                      stackup=stack, measured_S=False, impedance_assumption=dict(source_Z=src,load_Z=load)))
    if kind=='touchstone':
        import base64
        require(rf, 'files')
        records = []
        for f in rf['files']:
            require(f, 'base64')
            records.append(f | dict(data=base64.b64decode(f['base64'], validate=True)))
        result = touchstone_cascade(records, src, load, edge_rise_s=rf.get('edge_rise_s'), stackup=stack)
        return report(sc, 'rf', 'Touchstone 二端口级联', result)
    require(rf, 'z0','start_Hz','stop_Hz','ppd')
    z = number(rf['z0'], 'z0', .01, 1e6)
    lo = number(rf['start_Hz'], 'start_Hz', 1e-6, 1e12)
    hi = number(rf['stop_Hz'], 'stop_Hz', 1e-6, 1e12)
    ppd = instrument_lab.bounded_int(rf['ppd'], 3, 100, 'ppd')
    if hi<=lo or ppd*math.log10(hi/lo)<1:
        raise ValueError('频率范围不够')
    if kind!='line':
        if stack['kind']!='fixture':
            raise ValueError('离散网络须说明理想夹具边界')
        label(stack.get('conditions'), '参考面假设')
    geometry = part = None
    if kind=='network':
        bench = instrument_lab.network({}, dict(p1=p1,p2=p2,ground=g,z0=z,start=lo,stop=hi,ppd=ppd,
                  dc1=next(x['volts'] for x in sc['sources'] if x['net']==p1),dc2=rf.get('dc2',0)), graph)
    else:
        if kind=='line':
            geometry, deck, end = rf_line(stack, rf.get('length_mm'), rf.get('width_mm'), hi)
        elif kind=='ladder':
            deck, end = _ladder(rf.get('elements'))
        elif kind=='series_part':
            from circuit import magnitude
            rows = [p for p in graph['parts'] if p.get('id')==label(rf.get('part'), '串联器件 ID')]
            if len(rows)!=1 or rows[0]['kind']!='R' or sorted(rows[0]['nets'])!=sorted([p1,p2]):
                raise ValueError('原图串联电阻、器件 ID 或端口不匹配')
            part = {k:rows[0][k] for k in ('id','ref','nets','value')}
            part['resistance_ohm'] = magnitude(part['value'], 'R')
            deck, end = _ladder([dict(kind='series_R', value=part['resistance_ohm'])])
        elif kind=='through':
            deck, end = [], 'n0'
        else:
            raise ValueError('不支持的射频网络')
        bench = instrument_lab.two_port(deck, 'n0', end, z, lo, hi, ppd, p1, p2, g)
    frequencies, matrices = [], []
    for row in bench['samples']:
        frequencies.append(row[0])
        m = [complex(row[i], row[i+1]) for i in (1,3,5,7)]
        matrices.append(_join(_join(_junction(src,z),m),_junction(z,load)))
    result = _summarize(frequencies, matrices, src, load, rf.get('edge_rise_s'))
    result.update(line=geometry, stackup=stack, measured_S=False, netlists=bench['netlists'],
                  assumptions=[bench['note'],'理想公共参考，未计入连接器、过孔、耦合、趋肤及辐射损耗。'])
    result['impedance_assumption']['fixture_Z'] = z
    if part:
        result['part_evidence'] = part
        result['scope'].append('只保留原图所选串联电阻和两端参考阻抗，未计入真实收发器及相邻支路。')
    return report(sc, 'rf', '交流小信号与边沿', result)
