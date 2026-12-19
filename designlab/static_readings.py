"""Strict, unit-aware local CSV interchange for DC readings. No formulas are evaluated."""
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import csv
import io
import re

FIXED = ('清单编号', '测点编号', '工况', '版本', '测量项', '正端或起点', '负端或终点', '单位', '正端同网测试点', '负端同网测试点', '起点图脚', '终点图脚')
EDITABLE = ('读数', '绝对容差', '相对容差%', '备注')
OUTPUT = ('仿真值', '归一读数', '读数减仿真', '绝对偏差', '相对偏差%', '允许偏差', '判读', '范围提示', '数据来源', '来源说明')
FIELDS = ('reading', 'absolute', 'relative', 'note')
MAX_BYTES = 1024 * 1024
UNITS = {
    'V': {'V': '1', 'mV': '.001', 'uV': '.000001', 'nV': '.000000001'},
    'mA': {'A': '1000', 'mA': '1', 'uA': '.001', 'nA': '.000001'},
    '%': {'%': '1'}
}
TOKEN = re.compile(r'([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]{1,3})?)\s*([A-Za-z%]*)')
VERDICTS = {'pending': '未填', 'unavailable': '无仿真读数', 'unrated': '未设容差', 'absolute_needed': '零基准需绝对容差',
            'inside': '偏差在限内', 'outside': '偏差超限'}
ORIGINS = {'bench': '用户标注的实物读数', 'exercise': '软件演练数据', 'blank': '空表'}


def field(value, size=80):
    if not isinstance(value, str) or len(value) > size or any(ord(c) < 32 for c in value):
        raise ValueError(f'需要不超过 {size} 个字符的单行文本。')
    return value.strip()


def safe(value):
    """Escape untrusted labels for spreadsheet display, including whitespace-prefixed formulas."""
    s = re.sub(r'[\x00-\x1f\x7f]', ' ', str(value))
    return "'" + s if s.startswith("'") or re.match(r"[\s\ufeff]*[=+@\-]", s) else s


def quantity(text, unit, *, tolerance=False):
    s = field(text).replace('μ', 'u').replace('µ', 'u').replace('−', '-').replace('％', '%')
    if not s:
        return None
    m = TOKEN.fullmatch(s)
    if not m or (m[2] or unit) not in UNITS[unit]:
        raise ValueError('数值或单位无效，请使用 '+ '、'.join(UNITS[unit])+'。')
    try:
        x = Decimal(m[1])
        if not x.is_finite() or len(x.as_tuple().digits) > 18 or (x and abs(x.adjusted()) > 18):
            raise ValueError('请使用不超过 18 位有效数字和常规量程。')
        x *= Decimal(UNITS[unit][m[2] or unit])
    except InvalidOperation:
        raise ValueError('数值格式无效。') from None
    if tolerance and x < 0:
        raise ValueError('容差不能为负。')
    if abs(x) > (Decimal(10000) if unit == '%' else Decimal('1e12')):
        raise ValueError('数值超出支持范围。')
    return x


def fixed(row):
    return [row['sheet'], row['id'], safe(row['case']), safe(row['side_label']), safe(row['label']),
            safe(row['a']), safe(row['b']), row['unit'], safe('、'.join(row['pads_a'])), safe('、'.join(row['pads_b'])),
            safe((row['contact_a'] or {}).get('label','')), safe((row['contact_b'] or {}).get('label',''))]


def raw_record(values):
    reading, absolute, relative, note = values
    return dict(reading=field(reading), absolute=field(absolute), relative=field(relative), note=field(note, 200))


def parse_csv(text, entries):
    if not isinstance(text, str) or not text or len(text.encode('utf8')) > MAX_BYTES or '\x00' in text:
        raise ValueError('请导入不超过 1 MiB 的 UTF-8 测点 CSV。')
    value = text.removeprefix('\ufeff')
    head = value.split('\n', 1)[0]
    delim = '\t' if '\t' in head else ';' if ';' in head else ','
    columns = [*FIXED, *EDITABLE]
    results = {}
    try:
        reader = csv.reader(io.StringIO(value, newline=''), delimiter=delim, strict=True)
        if next(reader, None) != columns:
            raise ValueError('测点表头不匹配。请从当前工况下载空白模板，保留锁定列的名称和顺序。')
        for cells in reader:
            if not cells or not any(c.strip() for c in cells):
                continue
            line = reader.line_num
            if len(cells) != len(columns):
                raise ValueError(f'第 {line} 行列数不匹配。')
            key = cells[1]
            if key not in entries or cells[0] != entries[key]['sheet']:
                raise ValueError(f'第 {line} 行与当前图纸、工况或测点清单不匹配，请重新生成模板。')
            if key in results:
                raise ValueError(f'第 {line} 行重复填写了同一个测点。')
            reference = fixed(entries[key])
            for index, expected in enumerate(reference):
                if cells[index] != expected:
                    raise ValueError(f'第 {line} 行的“{FIXED[index]}”已改变，请保留原列并在读数后写单位。')
            try:
                editable = cells[len(FIXED):]
                # Strip only our own escaping on free-form remarks, never on numbers or locked cells.
                if editable[3].startswith("'") and safe(editable[3][1:]) == editable[3]:
                    editable[3] = editable[3][1:]
                results[key] = raw_record(editable)
            except ValueError as exc:
                raise ValueError(f'第 {line} 行。{exc}') from None
    except csv.Error:
        raise ValueError('CSV 引号、字段长度或分隔符无效。') from None
    if not results:
        raise ValueError('没有可识别的测点行。')
    return results


def parse_records(records, entries):
    if not isinstance(records, list) or len(records) > len(entries):
        raise ValueError('读数列表超出测点范围。')
    result = {}
    for item in records:
        if not isinstance(item, dict) or item.keys() - {'id', *FIELDS}:
            raise ValueError('读数只接受测点编号、读数、容差和备注。')
        key = item.get('id')
        if not isinstance(key, str) or key not in entries or key in result:
            raise ValueError('测点编号重复或不属于本次清单。')
        result[key] = raw_record([item.get(k, '') for k in FIELDS])
    return result


def compare(row, record):
    unit = row['unit']
    try:
        value = quantity(record['reading'], unit)
        absolute = quantity(record['absolute'], unit, tolerance=True)
        relative = quantity(record['relative'], '%', tolerance=True)
    except ValueError as exc:
        raise ValueError(f"{row['case']} · {row['label']}（{row['a']} → {row['b']}）。{exc}") from None
    ref = None if row['model'] is None else Decimal(str(row['model']))
    delta = magnitude = percent = allowed = None
    if value is None:
        verdict = 'pending'
    elif ref is None:
        verdict = 'unavailable'
    else:
        delta = value - ref
        magnitude = abs(delta)
        if ref:
            percent = magnitude / abs(ref) * 100
        if absolute is None and relative is None:
            verdict = 'unrated'
        elif not ref and absolute is None:
            verdict = 'absolute_needed'
        else:
            allowed = (absolute or Decimal(0)) + abs(ref) * (relative or Decimal(0)) / 100
            verdict = 'inside' if magnitude <= allowed else 'outside'
    def number(x):
        return None if x is None else float(x)
    return dict(row, raw=record, measured=number(value), absolute=number(absolute), relative=number(relative),
                delta=number(delta), error=number(magnitude), percent=number(percent), allowed=number(allowed),
                verdict=verdict, status=VERDICTS[verdict])


def write_csv(rows, origin='blank', source='', *, form='blank'):
    data = io.StringIO(newline='')
    writer = csv.writer(data, lineterminator='\r\n')
    writer.writerow([*FIXED, *EDITABLE, *(OUTPUT if form == 'report' else ())])
    for row in rows:
        fields = fixed(row)
        if form == 'blank':
            fields.extend([''] * 4)
        else:
            fields.extend(row['raw'][k] for k in FIELDS[:3])
            fields.append(safe(row['raw']['note']))
        if form == 'report':
            fields.extend(row[k] for k in ('model', 'measured', 'delta', 'error', 'percent', 'allowed'))
            fields.extend([row['status'], safe(row['reason']), ORIGINS[origin], safe(source)])
        writer.writerow(fields)
    return '\ufeff' + data.getvalue()


def evaluate(rows, request):
    lookup = {r['id']: r for r in rows}
    if 'csv' in request and 'records' in request:
        raise ValueError('请选择回填表格或直接输入其中一种方式。')
    source_hash = None
    if 'csv' in request:
        records = parse_csv(request['csv'], lookup)
        source_hash = sha256(request['csv'].encode('utf8')).hexdigest()
    else:
        records = parse_records(request.get('records', []), lookup)
    origin = request.get('origin', 'blank')
    if not isinstance(origin, str) or origin not in ORIGINS:
        raise ValueError('请选择读数来源。')
    source = field(request.get('source', ''), 180)
    filled = any(record['reading'] for record in records.values())
    if filled and origin == 'blank':
        raise ValueError('有回填读数，请标注实物记录或软件演练。')
    if filled and origin == 'bench' and not source:
        raise ValueError('实物记录需注明仪器、记录编号或采集条件，方便以后复核。')
    if not filled:
        origin, source = 'blank', ''
    empty = {k: '' for k in FIELDS}
    out = [compare(row, records.get(row['id'], empty)) for row in rows]
    counts = {k: sum(r['verdict'] == k for r in out) for k in VERDICTS}
    counts.update(total=len(out), filled=sum(r['measured'] is not None for r in out),
                  no_model=sum(r['model'] is None for r in out), omitted=len(out)-len(records) if 'csv' in request else 0)
    return dict(rows=out, counts=counts, origin=origin, origin_label=ORIGINS[origin], source=source,
                input_sha256=source_hash, template_csv=write_csv(out),
                readings_csv=write_csv(out, origin, source, form='readings'),
                report_csv=write_csv(out, origin, source, form='report'))
