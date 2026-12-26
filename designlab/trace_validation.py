"""Independent, version-bound scope / thermal CSV comparisons. No extrapolation."""
import csv
from io import StringIO
import math
from pathlib import Path

from .evidence import provenance
from .measurements import sample
from .scenario_timeline import label, number, require


def compare_trace(result, raw, metadata, columns, training_ids=()):
    require(metadata, 'source', 'conditions', 'kind', 'capture_id', 'revision', 'scenario_revision', 'offset_s')
    if metadata['kind'] not in ('synthetic', 'measurement'):
        raise ValueError('必须声明合成记录或独立实测')
    if any(metadata[k] != result[k] for k in ('revision', 'scenario_revision')):
        raise ValueError('波形与项目或场景版本不符')
    key = label(metadata['capture_id'], '采集编号')
    if key in training_ids:
        raise ValueError('不能复用拟合记录')
    shift = number(metadata['offset_s'], 'offset_s')
    data = raw if isinstance(raw, bytes) else Path(raw).read_bytes()
    if not 1 <= len(data) <= 16*1024*1024:
        raise ValueError('波形文件大小不符合要求')
    proof = provenance(data, metadata['source'], metadata['conditions'], metadata.get('sha256'))
    if proof['sha256'] in training_ids:
        raise ValueError('独立验证文件与拟合文件相同')
    reader = csv.DictReader(StringIO(data.decode('utf-8-sig'), newline=''), strict=True)
    headers = reader.fieldnames or []
    if len(headers) != len(set(headers)) or not {'time_s', *columns.values()} <= set(headers):
        raise ValueError('波形通道不全或重复')
    wf = result['cases'][0]['waveform']
    errors = {c: [] for c in columns}
    previous = -math.inf
    first = None
    for row in reader:
        if None in row or None in row.values():
            raise ValueError('波形列宽错误')
        t = number(float(row['time_s'])+shift, 'time_s')
        if t <= previous:
            raise ValueError('采样时刻不递增')
        if first is None:
            first = t
        previous = t
        for c, field in columns.items():
            actual = number(float(row[field]), field)
            if c.endswith('_RESET_logic'):
                actual = int(actual >= number(metadata.get('reset_threshold_V'), 'reset_threshold_V', positive=True))
                if not wf['rows'][0][0] <= t <= wf['rows'][-1][0]:
                    raise ValueError('采样时刻越界')
                expected = int(not any(w['start_s'] <= t and (w['open'] or t < w['end_s'])
                                       for w in result['reset_windows'][c[:-12]]))
            else:
                expected = sample(wf['rows'], t, wf['columns'].index(c))
            errors[c].append(actual-expected)
    if first is None or first == previous:
        raise ValueError('需要至少两个不同的采样点')
    return dict(physical=metadata['kind']=='measurement', evidence=proof, metadata=metadata,
                start_s=first, end_s=previous, metrics={c: dict(samples=len(v), max_error=max(map(abs, v)),
                rmse=math.sqrt(math.fsum(e*e for e in v)/len(v))) for c, v in errors.items()})
