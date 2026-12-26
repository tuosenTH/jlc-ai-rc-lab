"""Current captures: immutable CSV -> calibrated SI -> state alignment -> independent validation."""
from base64 import b64decode
import csv
from io import StringIO
from math import sqrt, hypot, isclose
from pathlib import Path
from statistics import fmean, median

from .calibration import independent_records
from .evidence import provenance
from .inventory import digest
from .measurements import resample_current
from .scenario_timeline import label, number, require


def read_csv(path, metadata):
    raw = path if isinstance(path, bytes) else Path(path).read_bytes()
    if not 0 < len(raw) <= 12*1024*1024:
        raise ValueError('电流 CSV 为空或超过 12 MiB')
    meta = dict(metadata)
    require(meta, 'source', 'conditions', 'kind', 'capture_id')
    if meta['kind'] not in ('synthetic','measurement'):
        raise ValueError('需声明数据来自实测或合成')
    label(meta['capture_id'], '采集编号')
    proof = provenance(raw, meta['source'], meta['conditions'], meta.get('sha256'))
    reader = csv.DictReader(StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
    fields = reader.fieldnames or []
    columns = set(fields) & {'current_A','shunt_V'}
    if len(set(fields)) != len(fields) or len(columns)!=1 or not {'time_s','channel','state'}<=set(fields):
        raise ValueError('时间、通道、状态和唯一电流或分流电压列必填')
    signal = columns.pop()
    shunt = signal == 'shunt_V'
    zero, noise = ('zero_V','noise_V') if shunt else ('zero_A','noise_A')
    numeric = ['sample_rate_Hz','range_A','temperature_C','supply_V','probe_gain','bandwidth_Hz',
               'gain_uncertainty', zero, noise] + (['shunt_ohm','shunt_tolerance'] if shunt else [])
    # Constants may be repeated in CSV columns, but must agree with supplied metadata.
    rows, original = [], []
    for line, row in enumerate(reader, 2):
        if None in row or None in row.values() or line>100001:
            raise ValueError('电流 CSV 列数或记录长度错误')
        for key in [*numeric, 'channel', 'probe', 'response']:
            if key in fields:
                val = float(row[key]) if key in numeric else row[key].strip()
                if key in meta and meta[key]!=val:
                    raise ValueError('混合通道或元数据不同 '+key)
                meta[key] = val
        if not rows:
            require(meta, *numeric, 'channel','probe','response')
            label(meta['channel'], '通道')
            label(meta['probe'], '探头或分流器')
            if meta['response'] not in ('flat','single_pole'):
                raise ValueError('需要明确探头频响模型')
            for key in ('range_A','sample_rate_Hz','supply_V','bandwidth_Hz','probe_gain'):
                number(meta[key], key, positive=True)
            number(meta['temperature_C'], 'temperature_C', -273.15, 2000)
            number(meta[zero], zero)
            number(meta[noise], noise, 0)
            number(meta['gain_uncertainty'], 'gain_uncertainty', 0, 1)
            resistance = number(meta['shunt_ohm'],'shunt_ohm',positive=True) if shunt else 1.
            tol = number(meta['shunt_tolerance'],'shunt_tolerance',0,1) if shunt else 0.
            divisor = meta['probe_gain']*resistance
            dt = 1/meta['sample_rate_Hz']
        t = number(float(row['time_s']), 'time_s')
        if rows and not isclose(t-rows[-1]['time_s'], dt, rel_tol=.01, abs_tol=dt*1e-9):
            raise ValueError('重复、缺失、逆序或采样率不符，行 '+str(line))
        state = label(row['state'].strip(), '工作状态')
        sample = number(float(row[signal]), signal)
        i = number((sample-meta[zero])/divisor, 'current_A', -meta['range_A'], meta['range_A'])
        u = hypot(meta[noise]/divisor, i*meta['gain_uncertainty'], i*tol)
        drop = i*resistance if shunt else 0.
        if drop >= meta['supply_V']:
            raise ValueError('分流压降不应达到或超过供电电压')
        rows.append(dict(time_s=t, current_A=i, uncertainty_A=u, dut_V=meta['supply_V']-drop,
                         shunt_drop_V=drop, state=state))
        original.append(float(f'{sample:.12g}'))
    if len(rows)<3:
        raise ValueError('至少需要三个电流样本')
    # Index order is intrinsic to a uniformly sampled capture. Time shifts, relabeling,
    # the file representation and calibration metadata must not create new captures.
    return dict(rows=rows, meta=meta, evidence=proof, raw_sha256=proof['sha256'],
                series_sha256=digest(original), calibrated_sha256=digest([float(f"{r['current_A']:.11g}") for r in rows]),
                samples=len(rows), signal=signal)


def align(measurement, events):
    if not events:
        raise ValueError('缺少状态事件')
    meta = measurement['meta']
    mapping = meta.get('state_map', {})
    measured, expected = [], []
    previous = -1
    for event in events:
        t = number(event.get('time_s'), 'time_s', 0)
        if t <= previous:
            raise ValueError('时间线必须递增')
        previous = t
        if not expected or event['state'] != expected[-1][1]:
            expected.append((t, event['state']))
    for row in measurement['rows']:
        state = mapping.get(row['state'], row['state'])
        if not measured or state != measured[-1][1]:
            measured.append((row['time_s'], state))
    if [s for _, s in expected] != [s for _, s in measured]:
        raise ValueError('实测状态顺序与时间线不一致')
    offsets = [a[0]-b[0] for a,b in zip(expected,measured)]
    shift = number(meta.get('offset_s', median(offsets)), 'offset_s')
    if max(abs(x-shift) for x in offsets)>1.01/meta['sample_rate_Hz']:
        raise ValueError('采集时钟漂移或状态事件错位超过一个样本')
    rows = [r | dict(time_s=float(f"{r['time_s']+shift:.12g}"), state=mapping.get(r['state'], r['state']))
            for r in measurement['rows']]
    return measurement | dict(rows=rows, offset_s=shift, anchors=len(offsets), event_digest=digest(events),
                              transitions=expected)


def _predict(sim, obs, interpolation):
    require(obs, 'offset_s', 'event_digest')
    meta = obs['meta']
    if any('state' in r for r in sim):
        transitions = []
        for r in sim:
            require(r, 'state','time_s')
            if not transitions or transitions[-1][1]!=r['state']:
                transitions.append((r['time_s'],r['state']))
        if (len(transitions)!=len(obs['transitions']) or
                any(a!=b or abs(t-u)>1/meta['sample_rate_Hz'] for (t,a),(u,b)
                    in zip(transitions,obs['transitions']))):
            raise ValueError('预测状态标签或切换时刻与参考事件不符')
    bandwidth = meta['bandwidth_Hz'] if meta['response']=='single_pole' else None
    return resample_current(sim, [r['time_s'] for r in obs['rows']],
                            bandwidth_Hz=bandwidth, interpolation=interpolation)


def _fit(x, y):
    mx, my = fmean(x), fmean(y)
    variance = sum((v-mx)**2 for v in x)
    if variance <= 1e-24:
        return dict(gain=1., offset_A=my-mx, mode='offset_only')
    slope = sum((u-mx)*(v-my) for u,v in zip(x,y))/variance
    if slope <= 0:
        raise ValueError('拟合增益非正，需核对电流方向与时间对齐')
    return dict(gain=slope, offset_A=my-slope*mx, mode='affine')


def _rms(values):
    return sqrt(fmean(x*x for x in values))


def compare(simulation, measurement, holdout=None, *, interpolation='linear'):
    """Only the first record determines the affine coefficients."""
    x = _predict(simulation, measurement, interpolation)
    fit = _fit(x, [v['current_A'] for v in measurement['rows']])
    if holdout is None:
        return dict(status='insufficient', fit=fit, physical=False, cases=[],
                    unresolved=['只有拟合记录，缺少独立留出验证。'])
    independent_records(measurement, holdout)
    m, h = measurement['meta'], holdout['meta']
    if (m['capture_id']==h['capture_id'] or measurement['calibrated_sha256']==holdout['calibrated_sha256']
            or measurement['event_digest']!=holdout['event_digest'] or m['channel']!=h['channel']
            or m['kind']!=h['kind']):
        raise ValueError('需要相同工况时间线和通道的独立同类记录')
    y = _predict(simulation, holdout, interpolation)
    rows = holdout['rows']
    states = {}
    raw, errors, waveform, alerts = [], [], [], []
    for pred, r in zip(y, rows):
        adjusted = fit['gain']*pred+fit['offset_A']
        actual = r['current_A']
        residual = actual-adjusted
        states.setdefault(r['state'], []).append((actual,pred,residual))
        raw.append(actual-pred)
        errors.append(residual)
        waveform.append([r['time_s'], pred, adjusted, actual, residual, r['uncertainty_A'], r['dut_V']])
        if abs(residual)>3*r['uncertainty_A']:
            alerts.append(r['state'])
    warnings = []
    if alerts:
        warnings.append('以下状态存在超过三倍输入标准不确定度的残差，原因待核：'+'、'.join(dict.fromkeys(alerts)))
    if m['temperature_C']!=h['temperature_C'] or m['supply_V']!=h['supply_V']:
        warnings.append('两次供电或温度不同，拟合可能不适用。')
    if h['bandwidth_Hz'] > h['sample_rate_Hz']/2:
        warnings.append('探头带宽高于采样率的一半，需核对抗混叠滤波。')
    if fit['mode']=='offset_only':
        warnings.append('预测电流不变，无法辨识增益，仅拟合偏移量。')
    actuals = [v['current_A'] for v in rows]
    metrics = dict(mean_A=fmean(actuals), peak_A=max(actuals), simulation_mean_A=fmean(y),
                   simulation_peak_A=max(y), raw_rmse_A=_rms(raw), rmse_A=_rms(errors),
                   max_error_A=max(map(abs, errors)), uncertainty_A=_rms([v['uncertainty_A'] for v in rows]))
    physical = m['kind']=='measurement'
    proofs = [obs['evidence'] | dict(capture_id=obs['meta']['capture_id'], offset_s=obs['offset_s'],
              kind=obs['meta']['kind'], metadata_sha256=digest(obs['meta'])) for obs in (measurement,holdout)]
    summaries = {}
    for state, values in states.items():
        obs, predicted, err = zip(*values)
        summaries[state] = dict(mean_A=fmean(obs), peak_A=max(obs), simulation_mean_A=fmean(predicted),
                                simulation_peak_A=max(predicted), rmse_A=_rms(err), samples=len(obs))
    return dict(**metrics, status='review' if warnings else 'compared', physical=physical, fit=fit,
                state_current_A={s:v['mean_A'] for s,v in summaries.items()}, state_metrics=summaries,
                coverage=dict(samples=len(rows), states=list(states), start_s=rows[0]['time_s'], end_s=rows[-1]['time_s']),
                cases=[dict(name='独立留出误差', metrics=metrics, waveform=dict(columns=['time_s','simulation_A',
                      'adjusted_A','observed_A','residual_A','uncertainty_A','dut_V'], rows=waveform))],
                measurement_evidence=proofs, training=proofs[0], holdout=proofs[1], unresolved=warnings,
                diagnosis='独立采集记录对照。' if physical else '合成数据软件复验，未使用实物测量。',
                assumptions=['按恒定采样率求样本均值，误差仅用第二份记录。增益、零点噪声和分流电阻误差按独立项合成。'],
                scope=['不确定度不含模型偏差、拟合参数协方差和触发抖动。实测标记由数据提供者声明。'])


def predicted_trace(graph, sc, config):
    """Recompute a bound input current. Never accept prior output rows as solver evidence."""
    from .scenario_timeline import prepare
    from .experiments import run
    require(config,'action','scenario','scenario_revision','signal')
    key, col = config['action'],config['signal']
    if (key,col) not in (('startup','input_A'),('usb','bus_A')):
        raise ValueError('仅支持上电输入电流或 USB 总线电流预测')
    source = prepare(graph,config['scenario'])
    if source['scenario_revision']!=config['scenario_revision'] or any(
            sc.get(k)!=source.get(k) for k in ('revision','ground','states','events','sources','loads','stop_s')):
        raise ValueError('电流预测的原图、工况、时间线或版本与采集边界不匹配')
    result = run(graph,key,dict(scenario=source))
    if result['status']!='simulated':
        raise ValueError('上游工况停算或未满足判据，不能作为校准基准')
    wf = result['cases'][0]['waveform']
    index = wf['columns'].index(col)
    series = [dict(time_s=r[0],current_A=r[index]) for r in wf['rows']]
    method = wf.get('interpolation','linear')
    volts = source['usb']['current_model']['bus_V'] if key=='usb' else source['sources'][0]['volts']
    receipt = dict(scenario_revision=source['scenario_revision'],revision=source['revision'],
                   action=key,signal=col,interpolation=method,supply_V=volts,
                   samples=len(series),series_sha256=digest(series),
                   assumptions=result['assumptions'],scope=result['scope'],unresolved=result['unresolved'])
    return series, receipt


def experiment(sc, graph=None):
    cfg = sc.get('calibration')
    require(cfg, 'records')
    if ('prediction' in cfg)==('simulation' in cfg):
        raise ValueError('需唯一指定显式电流序列或待重算的预测场景')
    prediction = None
    if 'prediction' in cfg:
        if graph is None:
            raise ValueError('需提供原图以重新求解电流预测')
        series, prediction = predicted_trace(graph,sc,cfg['prediction'])
        method = prediction['interpolation']
        if cfg.get('interpolation',method)!=method:
            raise ValueError('不能修改源波形的采样方式')
    else:
        series, method = cfg['simulation'],cfg.get('interpolation','linear')
    if not 1<=len(cfg['records'])<=2:
        raise ValueError('请提供拟合记录及独立留出记录')
    collected = []
    for item in cfg['records']:
        require(item, 'metadata','base64')
        meta = item['metadata']
        if meta.get('revision', sc['revision']) != sc['revision']:
            raise ValueError('测量原理图版本不符')
        raw = b64decode(item['base64'], validate=True)
        parsed = read_csv(raw, meta)
        if prediction and parsed['meta']['supply_V']!=prediction['supply_V']:
            raise ValueError('预测场景和采集记录中的名义供电不一致')
        collected.append(align(parsed, sc['events']))
    result = compare(series, *collected, interpolation=method)
    if prediction:
        result['prediction'] = prediction
        result.setdefault('unresolved',[]).extend(prediction['unresolved'])
    return result
