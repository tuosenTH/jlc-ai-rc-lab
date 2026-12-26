"""Strict full-matrix S1P/S2P reader for Touchstone 1.x and a 2.0 subset."""
import cmath
from math import radians, isfinite
from pathlib import Path
import re

from .evidence import provenance
from .scenario_timeline import number

UNITS = {'HZ':1., 'KHZ':1e3, 'MHZ':1e6, 'GHZ':1e9}


def _options(text):
    tokens = text.upper().split()
    unit, fmt, z = 'GHZ', 'MA', 50.
    seen = set()
    while tokens:
        key = tokens.pop(0)
        if key in UNITS:
            category, unit = 'unit', key
        elif key in ('RI', 'MA', 'DB'):
            category, fmt = 'format', key
        elif key == 'S':
            category = 'S'
        elif key == 'R' and tokens:
            category = 'R'
            z = number(float(tokens.pop(0)), '参考阻抗', positive=True)
        else:
            raise ValueError('只支持 S 参数、RI/MA/DB 和实数参考阻抗')
        if category in seen:
            raise ValueError('重复的 Touchstone 类型或单位')
        seen.add(category)
    return unit, fmt, z


def _pair(a, b, fmt):
    if fmt == 'RI':
        return [a, b]
    if fmt == 'DB':
        a = 10**(number(a, 'dB', -6000, 6000)/20)
    value = cmath.rect(number(a, '幅值', 0), radians(b))
    return [value.real, value.imag]


def read(path, expected_ports=2, *, expected_sha256=None, source=None, conditions='本机导入，物理来源未核实'):
    if type(expected_ports) is not int or expected_ports not in (1, 2):
        raise ValueError('仅支持 S1P/S2P')
    if isinstance(path, bytes):
        data, name = path, 'memory'
    else:
        file = Path(path)
        if file.suffix.lower() != f'.s{expected_ports}p':
            raise ValueError('扩展名与端口数不符')
        data, name = file.read_bytes(), file.name
    if not 0 < len(data) <= 16*1024*1024:
        raise ValueError('Touchstone 文件大小异常')
    receipt = provenance(data, source or name, conditions, expected_sha256)
    keywords, option, points, pending = {}, None, [], []
    cols = 1+2*expected_ports**2
    for raw in data.decode('utf-8-sig').splitlines():
        line = raw.partition('!')[0].strip()
        if not line:
            continue
        if 'end' in keywords:
            raise ValueError('结束标记后仍有数据')
        if line.startswith('#'):
            if option is not None or points:
                raise ValueError('选项行重复或位置错误')
            option = _options(line[1:])
            continue
        if line.startswith('['):
            match = re.fullmatch(r'\[([^]]+)\]\s*(.*)', line)
            if not match or pending:
                raise ValueError('不完整的 Touchstone 数据')
            key, value = match[1].lower(), match[2].lower()
            if (key in keywords or key not in ('version','number of ports','number of frequencies',
                    'two-port data order','matrix format','reference','network data','end') or
                    (points and key!='end') or (key in ('end','network data') and value)):
                raise ValueError('不支持或重复的 Touchstone 关键字')
            keywords[key] = value
            continue
        if not option or (keywords and 'network data' not in keywords):
            raise ValueError('缺少 Touchstone 选项行或网络数据标记')
        parts = [float(x) for x in line.split()]
        if not all(isfinite(x) for x in parts):
            raise ValueError('S 参数非有限')
        pending.extend(parts)
        if len(pending) > cols:
            raise ValueError('端口数与数据列不符')
        if len(pending)==cols:
            if pending[0]<0 or (points and points[-1][0]>=pending[0]):
                raise ValueError('频率必须严格递增')
            points.append(pending)
            pending = []
    if not points or pending or len(points)>100000:
        raise ValueError('数据为空、过长或截断')
    unit, fmt, z = option
    order = keywords.get('two-port data order', '21_12')
    if keywords:
        if (keywords.get('version')!='2.0' or 'end' not in keywords or
                keywords.get('number of ports')!=str(expected_ports) or
                keywords.get('number of frequencies')!=str(len(points)) or
                keywords.get('matrix format','full')!='full' or order not in ('21_12','12_21') or
                ('two-port data order' in keywords)!=(expected_ports==2)):
            raise ValueError('仅支持完整并明确端口顺序的 Touchstone 2.0 文件')
        if 'reference' in keywords:
            refs = [float(x) for x in keywords['reference'].split()]
            if len(refs)!=expected_ports or len(set(refs))!=1:
                raise ValueError('同一文件各端口参考阻抗必须相同')
            z = number(refs[0], 'reference', positive=True)
    keys = ['S11'] if expected_ports==1 else (['S11','S21','S12','S22'] if order=='21_12'
                                             else ['S11','S12','S21','S22'])
    result = dict(**receipt, ports=expected_ports, reference_ohm=z, format=fmt, order=keys,
                  frequency_Hz=[number(x[0]*UNITS[unit], '频率', 0) for x in points])
    for i, k in enumerate(keys):
        result[k] = [_pair(x[1+2*i], x[2+2*i], fmt) for x in points]
    return result
