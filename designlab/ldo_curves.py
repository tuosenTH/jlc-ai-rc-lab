"""Traceable, bounded DC dropout laws. No learned parameters or vendor model changes."""
from dataclasses import dataclass
import math
import re

from .inventory import identity
from .operating_limits import profile

# The electrical data themselves live in operating_limits.PROFILES. Order-code and
# package checks here are deliberately stronger than the non-binding diagnostics.
SHEETS = {
    'ME6210A33M3G': dict(version='V05', pages=[2, 3, 5, 6], table=5, definition=6, cap_uF=10,
        iq_uA=1.6, iq_max_uA=2.5, sku='C236680', packages=('SOT23', 'SOT233'),
        pins={'1': 'return', '2': 'out', '3': 'supply'}, dissipation_mW=300,
        sha256='5fcecab77b641617999291c69b9445a9d1a37afd661a5e033395911e8abbf25f'),
    'ME6211C33M5G-N': dict(version='V14', pages=[3, 4, 5, 8, 9, 11], table=8, definition=11, cap_uF=1,
        iq_uA=60., iq_max_uA=None, sku='C82942', packages=('SOT235',),
        pins={'1': 'supply', '2': 'return', '3': 'enable', '4': 'nc', '5': 'out'},
        enable_low_V=.5, enable_high_V=1., dissipation_mW=300,
        sha256='7e33d6651f019782b16169a5b26b7cad43e9d462b5e25dc54815b458f88fd59b')
}
PIN_NAMES = {'supply': ('VIN', 'IN'), 'out': ('VOUT', 'OUT'), 'return': ('VSS', 'GND', 'VN'),
             'enable': ('CE', 'EN'), 'nc': ('NC', 'N/C')}
TOL_A = 1e-10
DC_OPTIONS = '.options reltol=1e-8 vntol=1e-10 abstol=1e-12'


def qualification(part, row):
    """Return the applicable manufacturer record or a reason to retain ideal mode."""
    ident = identity(part)
    spec = profile(part)
    sheet = SHEETS.get(ident['mpn'])
    if row['kind'] != 'LDO' or not sheet or not spec.get('drops'):
        return None, '未匹配已核对的线性稳压器型号与厂商。'
    model_gap = part['ref']+' 类型 UNSUPPORTED 尚未接入求解器'
    if (part.get('pending_roles') or any(v != model_gap for v in part.get('unresolved', []))
            or (part.get('review') or {}).get('replacement')
            or ident['sku'] and ident['sku'] != sheet['sku']):
        return None, '存在待核连接、替代型号或物料编码不一致。'
    if re.sub(r'[- ]', '', ident['package']) not in sheet['packages']:
        return None, '封装与手册订货型号不匹配。'
    pairs = ident['pins']
    q = row['ports']
    if (len(pairs) != len(sheet['pins']) or len(pairs) != len(part['nets'])
            or len(pairs) != len(part['pin_numbers']) or len(pairs) != len(part['pin_roles'])
            or set(dict(pairs)) != set(sheet['pins'])):
        return None, '图纸脚号缺失、重复或与封装不符。'
    for (pin, role), net in zip(pairs, part['nets']):
        terminal = sheet['pins'][pin]
        if role not in PIN_NAMES[terminal] or terminal != 'nc' and q.get(terminal) != net:
            return None, f'图纸 {pin} 脚与手册端口不一致。'
    if len({q.get(k) for k in ('supply', 'out', 'return')}) != 3:
        return None, '稳压器输入、输出或地短接。'
    points = [dict(mA=a*1000, typ_mV=v*1000, max_mV=mx*1000 if mx is not None else None)
              for a, v, mx in spec['drops']]
    return dict(**{k: v for k, v in sheet.items() if k != 'packages'}, mpn=ident['mpn'],
                manufacturer=ident['manufacturer'], package=ident['package'], url=spec['url'],
                target_V=spec['target_V'], vin_min_V=spec['supply_min_V'], vin_max_V=spec['supply_max_V'],
                abs_max_V=spec['absolute_max_V'], temperature_C=25, points=points,
                columns=['typ', 'max'] if all(p['max_mV'] is not None for p in points) else ['typ']), ''


def catalog(g, rows):
    by_id = {p['id']: p for p in g['parts']}
    result = []
    for row in rows:
        if row['kind'] != 'LDO':
            continue
        sheet, reason = qualification(by_id[row['id']], row)
        if set(row['nets']).intersection(g.get('quarantine', {}).get('nets', [])):
            sheet, reason = None, '图纸含尚未确认的连线。'
        result.append(dict(id=row['id'], ref=row['ref'], mpn=row['mpn'], ports=row['ports'],
                           sheet=sheet, reason=reason))
    return result


def curves(regulation):
    """Normalize one legacy curve or a validated simultaneous set, with unique owners."""
    if regulation is None:
        return ()
    items = (regulation,) if isinstance(regulation, Curve) else tuple(regulation)
    if len({item.part for item in items}) != len(items):
        raise ValueError('同一稳压器只能选一条压差曲线。')
    return items


@dataclass(frozen=True)
class Curve:
    part: str
    column: str
    target: float
    points: tuple

    @classmethod
    def make(cls, item, column):
        sheet = item['sheet']
        if not sheet:
            raise ValueError(item['reason'])
        if column not in sheet['columns']:
            raise ValueError('所选压差列无完整的手册数据，不能用典型值替代最大值。')
        return cls(item['id'], column, sheet['target_V'],
                   tuple((p['mA']/1000, p[column+'_mV']/1000) for p in sheet['points']))

    def lookup(self, amps):
        for a, v in self.points:
            if abs(amps - a) <= TOL_A:
                return v, 'table', [1000*a]
        for (a, v), (b, w) in zip(self.points, self.points[1:]):
            if a < amps < b:
                return v + (w-v)*(amps-a)/(b-a), 'linear', [1000*a, 1000*b]
        raise ValueError(f'已计入负载 {amps*1000:.7g} mA 在 {self.points[0][0]*1000:g}–'
                         f'{self.points[-1][0]*1000:g} mA 手册压差点范围外，未外推。')

    def expression(self, sense):
        # Sum of bounded linear segments. The endpoint extensions are used for
        # Newton iterations only. The final point must pass the independent lookup.
        pieces = [f'{self.points[0][1]:.15g}']
        for (a, v), (b, w) in zip(self.points, self.points[1:]):
            pieces.append(f'({(w-v)/(b-a):.15g})*min({b-a:.15g},max(0,-i({sense})-{a:.15g}))')
        return '+'.join(pieces)

    def output_cards(self, sense, out, vin, suffix=''):
        # The compiler supplies numeric suffixes, never schematic names.
        buf = 'regbuf' + suffix
        return [f'{sense} {out} {buf} 0',
                f'Breg{suffix} {buf} 0 V=min({self.target:.15g},v({vin})-({self.expression(sense)}))']

    @staticmethod
    def input_card(sense, iq, suffix=''):
        return 'Bfeed'+suffix+' {a} {b} I='+f'-i({sense})+{iq:.15g}'

    def check(self, vin, vout, amps, input_A, iq):
        drop, source, bracket = self.lookup(amps)
        expected = min(self.target, vin-drop)
        err = vout-expected
        i_err = input_A-amps-iq
        if (not all(math.isfinite(v) for v in (vin, vout, amps, input_A, iq)) or
                abs(err) > 1e-7 or abs(i_err) > 1e-9):
            raise ValueError('稳压器输出方程或输入电流残差超限，未采纳本次工作点。')
        margin = vin-self.target-drop
        state = 'dropout' if margin < -1e-7 else 'knee' if abs(margin) <= 1e-7 else 'regulated'
        return dict(drop_mV=drop*1000, source=source, bracket_mA=bracket, margin_mV=margin*1000,
                    ideal_difference_mV=(vout-self.target)*1000, state=state,
                    residual_V=err, residual_A=i_err, knee_V=self.target+drop,
                    threshold_V=.98*self.target, crossing_V=.98*self.target+drop,
                    below_98=vout < .98*self.target-1e-7)
