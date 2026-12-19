"""Independent DC sweeps of the very same controlled source used in a board deck."""
import math

from .ldo_curves import Curve, DC_OPTIONS
from .static_dc import number
from .templates import measure

TOLERANCE_V = 1e-7


def sweep(model, source, load, command, end):
    lines = ['RC Lab LDO DC characteristic at 25 C', 'Vstep step 0 0', source,
             *model.output_cards('vs0', 'output', 'vin'), load, DC_OPTIONS, '.temp 25', command, '.end']
    data = measure(lines, ['vin', 'output', 'vs0#branch'], axis='v-sweep', end=end)
    rows = data.pop('rows')
    if len(rows) < 2 or abs(rows[0][0]) > 1e-10 or abs(rows[-1][0]-end) > 1e-8:
        raise ValueError('压差台架未覆盖指定扫描范围。')
    return rows, data


def crossing(model, amps, nominal):
    start = model.target+1
    rows, run = sweep(model, f'Bin vin 0 V={start:.12g}-v(step)', f'Iload output 0 {amps:.15g}',
                      '.dc Vstep 0 1.6 .002', 1.6)
    initial = rows[0][2]
    threshold = .98*initial
    if (abs(initial-model.target) > TOLERANCE_V or len(rows) != 801
            or any(abs(i+amps) > 1e-9 or abs(vin-(start-x)) > TOLERANCE_V for x, vin, _, i in rows)):
        raise ValueError('台架起点、设定负载或下扫电压不一致。')
    endpoints = next(((a, b) for a, b in zip(rows, rows[1:]) if a[2] > threshold >= b[2]), None)
    if not endpoints:
        raise ValueError('输入下扫没有跨过稳态输出的 98%。')
    a, b = endpoints
    vin = a[1]+(b[1]-a[1])*(threshold-a[2])/(b[2]-a[2])
    observed = vin-threshold
    worst = max(abs(out-min(model.target, v-nominal)) for _, v, out, _ in rows)
    if abs(observed-nominal) > TOLERANCE_V or worst > TOLERANCE_V:
        raise ValueError('手册压差点或扫描结果不符合既定方程，未自动调整参数。')
    return dict(mA=amps*1000, reference_V=initial, start_V=start, threshold_V=threshold,
                crossing_V=vin, extracted_mV=observed*1000, specification_mV=nominal*1000,
                error_mV=(observed-nominal)*1000, max_error_V=worst, samples=len(rows),
                trace_V=[[vin, out] for _, vin, out, _ in rows], **run)


def stand(item, column, volts=3.4):
    model = Curve.make(item, column)
    sheet = item['sheet']
    volts = number(volts, sheet['vin_min_V'], sheet['vin_max_V'])
    if volts >= sheet['abs_max_V']:
        raise ValueError('测试输入已达到绝对上限，请降低台架电压。')
    checks = [crossing(model, amps, v) for amps, v in model.points]
    low, high = model.points[0][0], model.points[-1][0]
    end = high-low
    rows, data = sweep(model, f'Vin vin 0 {volts:.15g}', f'Bload output 0 I={low:.15g}+v(step)',
                       f'.dc Vstep 0 {end:.15g} .005', end)
    trace = []
    for x, vin, out, current in rows:
        amps = -current
        v, source, _ = model.lookup(amps)
        expected = min(model.target, volts-v)
        if (abs(amps-low-x) > 1e-9 or abs(volts-vin) > TOLERANCE_V
                or not math.isclose(out, expected, abs_tol=TOLERANCE_V)):
            raise ValueError('台架扫描与独立分段计算不一致。')
        power = (vin-out)*amps*1000
        trace.append(dict(mA=amps*1000, out_V=out, drop_mV=v*1000, source=source,
                          loss_mW=power, power_flag=power >= sheet['dissipation_mW']-1e-8))
    if len(rows) != round(end/.005)+1:
        raise ValueError('负载扫描不完整。')
    return dict(format='rc-lab-ldo-bench-v1', ref=item['ref'], part=item['id'], ports=item['ports'], sheet=sheet, column=column,
                volts=volts, checks=checks, sweep=dict(points=trace, **data),
                counts=dict(crossings=len(checks), voltages=sum(row['samples'] for row in checks), loads=len(rows)),
                scope='独立 ngspice 台架。固定负载，从标称输出加 1 V 下扫 VIN，按初值的 98% 提取压差。'
                      '数值用于核对模型实现。手册点也用于建模，不能作为独立实测验证。'
                      '仅按 25 °C 表格建立静态关系，未模拟温度、使能过程、静态耗流、限流、稳定性和热保护。')
