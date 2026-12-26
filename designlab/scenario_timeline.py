"""Versioned, replayable dynamic experiments. All times are SI seconds."""
from copy import deepcopy
import math
import re

from .inventory import digest, source_revision


UNITS = {'source': 'V', 'load': 'A', 'gpio': 'logic', 'firmware': 'event',
         'enable': 'V', 'power': 'W', 'reset': 'logic', 'usb': 'state'}


def number(x, name, low=None, high=None, *, positive=False):
    if (type(x) not in (int, float) or not math.isfinite(x)
            or (positive and x <= 0) or (low is not None and x < low)
            or (high is not None and x > high)):
        raise ValueError(f'{name} 缺失、非有限或超出范围')
    return float(x)


def label(x, name):
    if not isinstance(x, str) or not x.strip() or len(x) > 1024:
        raise ValueError(f'缺少或无效的 {name}')
    return x


def require(data, *fields):
    if not isinstance(data, dict):
        raise ValueError('应提供参数对象')
    missing = [k for k in fields if data.get(k) is None]
    if missing:
        raise ValueError('缺少 ' + ', '.join(missing))


def validate(scene, graph_revision):
    require(scene, 'revision', 'ground', 'states', 'events', 'sources', 'loads', 'models', 'measurements')
    if not graph_revision or scene['revision'] != graph_revision:
        raise ValueError('原理图版本不符，请重新建立场景。')
    sc = deepcopy(scene)
    label(sc['ground'], '参考地')
    for k in ('states', 'events', 'sources', 'loads', 'models', 'measurements'):
        if not isinstance(sc[k], list) or (not sc[k] and k not in ('models', 'measurements')):
            raise ValueError('场景缺少列表或列表为空 ' + k)
    states = {label(s, '工作状态') for s in sc['states']}
    if len(states) != len(sc['states']) or len(sc['events']) > 20000:
        raise ValueError('状态重复或事件过多')
    boundaries = {}
    for kind, unit in [('source', 'volts'), ('load', 'current_A')]:
        nets = set()
        for row in sc[kind + 's']:
            require(row, 'net', unit)
            n = label(row['net'], '网络')
            if n in nets or n == sc['ground']:
                raise ValueError('同一电源或负载网络重复、争用或短接到地')
            nets.add(n)
            number(row[unit], unit, 0 if kind == 'load' else None)
        boundaries[kind] = nets
    for obj in sc['models'] + sc['measurements']:
        require(obj, 'source', 'conditions', 'sha256')
        label(obj['source'], '证据来源')
        label(obj['conditions'], '适用条件')
        if not re.fullmatch('[0-9a-f]{64}', str(obj['sha256'])):
            raise ValueError('证据 SHA-256 无效')
        if 'parameters' in obj and digest(obj['parameters']) != obj['sha256']:
            raise ValueError('参数与声明的摘要不一致')
    previous = -1
    for i, e in enumerate(sc['events']):
        require(e, 'time_s', 'state', 'source')
        t = number(e['time_s'], 'time_s', 0)
        if (i == 0 and t != 0) or t <= previous:
            raise ValueError('首事件须为零，时间严格递增，同一时刻请合并 changes')
        previous = t
        if label(e['state'], '事件状态') not in states:
            raise ValueError('未知工作状态')
        label(e['source'], '事件来源')
        if not isinstance(e.get('changes', []), list):
            raise ValueError('changes 必须是列表')
        seen = set()
        for change in e.get('changes', []):
            require(change, 'kind', 'target', 'value', 'unit')
            kind, target = label(change['kind'], '事件类型'), label(change['target'], '目标')
            if (kind, target) in seen or UNITS.get(kind) != change['unit'] or kind not in UNITS:
                raise ValueError('同一时刻重复驱动，或事件类型、单位不符')
            if kind in boundaries and target not in boundaries[kind]:
                raise ValueError('事件目标不在已声明边界')
            seen.add((kind, target))
            if kind in ('firmware', 'usb'):
                label(change['value'], '事件值')
            else:
                v = number(change['value'], '事件值', 0 if kind in ('load', 'power') else None)
                if kind in ('gpio', 'reset') and v not in (0, 1):
                    raise ValueError('逻辑电平须为 0 或 1')
    if 'stop_s' in sc and number(sc['stop_s'], 'stop_s', positive=True) < previous:
        raise ValueError('事件超出停止时间')
    expected = sc.pop('scenario_revision', None)
    rev = digest(sc)
    if expected is not None and expected != rev:
        raise ValueError('场景版本不符，修改条件后须重新计算摘要')
    return sc | dict(scenario_revision=rev)


def prepare(graph, scene):
    sc = validate(scene, source_revision(graph))
    nets = set(graph.get('nets', [])) | {n for p in graph['parts'] for n in p['nets']}
    unknown = {sc['ground'], *(s['net'] for s in sc['sources'] + sc['loads'])} - nets
    if unknown:
        raise ValueError('参考地、供电或负载不在原理图中 ' + ', '.join(sorted(unknown)))
    return sc


def expand(scene):
    sc = validate(scene, scene.get('revision'))
    values = dict(source={s['net']: s['volts'] for s in sc['sources']},
                  load={s['net']: s['current_A'] for s in sc['loads']})
    out = []
    for e in sc['events']:
        for c in e.get('changes', []):
            values.setdefault(c['kind'], {})[c['target']] = c['value']
        out.append(e | dict(values=deepcopy(values)))
    return out


def report(sc, kind, title, result):
    replay = deepcopy(sc)
    rev = replay.pop('scenario_revision')
    return dict(status='simulated', cases=[], diagnosis=title, scope=[], assumptions=[], unresolved=[],
                events=expand(sc)) | result | dict(
        title=title, kind=kind, revision=sc['revision'], scenario_revision=rev,
        evidence=deepcopy(sc['models'] + sc['measurements']), replay=dict(scenario=replay))


def verify_report(result, graph_revision, scenario_revision):
    if (result.get('revision') != graph_revision or not scenario_revision
            or result.get('scenario_revision') != scenario_revision
            or validate(result['replay']['scenario'], graph_revision)['scenario_revision'] != scenario_revision):
        raise ValueError('原理图或场景版本不匹配，拒绝载入旧结果')
