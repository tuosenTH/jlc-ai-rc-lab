"""Three independent voltage readings on one rail. No simulated value enters the sum."""
import csv
from decimal import Decimal, localcontext
from io import StringIO

from .static_readings import field, quantity, safe

STATUS = {'pending':'未填齐', 'missing':'缺测点', 'unrated':'仅列差值',
          'inside':'差值在限内', 'outside':'差值超限'}
SCOPE = ('同一工况下，把输入对地减输出对地，再减输入与输出间的直接读数。'
         '只用录入值，按端点方向换算，仿真停算时也能检查。'
         '请保持负载、参考点与测量条件一致，单独设置三次读数合计允许的绝对差值。'
         '留空只显示差值。即使三项相符，也不能据此证明电路或仪表准确。')


def check(rows, devices, cases, models, tolerance=''):
    raw = field(tolerance)
    limit = quantity(raw, 'V', tolerance=True)
    requested = {m['part'] for m in models}
    checks = []
    for i, case in enumerate(cases):
        owners = requested | {s.get('owner') for s in case['scenario']['sources']}
        values = {(r['a'], r['b']): r for r in rows if r['case_index'] == i and r['unit'] == 'V'}
        for device in devices:
            if device['id'] not in owners:
                continue
            q = device['ports']
            vin, out, ground = (q.get(k) for k in ('supply','out','return'))
            if not all((vin, out, ground)) or len({vin, out, ground}) != 3:
                continue
            terms, missing, readings = [], [], []
            for a, b in ((vin, ground), (out, ground), (vin, out)):
                direct = values.get((a,b))
                reverse = values.get((b,a))
                # A directed reading wins. In its absence, a recorded reverse pair is usable.
                row = direct if direct and direct['measured'] is not None else reverse or direct
                sign = -1 if row is not None and row is reverse else 1
                if row is None:
                    missing.append([a,b])
                value = quantity(row['raw']['reading'], 'V') if row else None
                readings.append(value*sign if value is not None else None)
                terms.append(dict(a=a, b=b, reading_id=row['id'] if row else None, sign=sign,
                                  volts=float(readings[-1]) if readings[-1] is not None else None))
            status = 'missing' if missing else 'pending'
            residual = None
            if None not in readings:
                with localcontext() as ctx:
                    ctx.prec = 64
                    delta = readings[0] - readings[1] - readings[2]
                    residual = float(delta)
                    status = 'unrated' if limit is None else 'inside' if abs(delta) <= limit else 'outside'
            checks.append(dict(case=case['name'], case_index=i, part=device['id'], ref=device['ref'],
                               ground=ground, terms=terms, missing=missing, residual_V=residual,
                               verdict=status, status=STATUS[status]))
    counts = {key:sum(c['verdict'] == key for c in checks) for key in STATUS}
    return dict(scope=SCOPE, tolerance=raw, limit_V=float(limit) if limit is not None else None,
                counts=counts, rows=checks)


def report(result, sheet, origin, source):
    data = StringIO(newline='')
    writer = csv.writer(data, lineterminator='\r\n')
    writer.writerow(['清单编号','工况','位号','输入','输出','参考点','输入对地 V','输出对地 V','端间直读 V',
                     '差值 V','绝对限值 V','判读','数据来源','来源说明','测点及系数'])
    for c in result['rows']:
        a, b, direct = c['terms']
        writer.writerow([sheet, safe(c['case']), safe(c['ref']), safe(a['a']), safe(b['a']), safe(c['ground']),
                         a['volts'], b['volts'], direct['volts'], c['residual_V'], result['limit_V'],
                         c['status'], safe(origin), safe(source),
                         ' / '.join(str(t['reading_id'])+' × '+str(t['sign']) if t['reading_id'] else '缺测点'
                                    for t in c['terms'])])
    return '\ufeff'+data.getvalue()
