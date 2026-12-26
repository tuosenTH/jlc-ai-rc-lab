"""Version-bound simulation catalogue, local replay and portable offline evidence."""
from copy import deepcopy
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
from types import SimpleNamespace

from .dynamic_examples import examples
from .experiments import DYNAMIC, run
from .inventory import digest, source_revision
from .scenario_timeline import label, prepare, report, require, verify_report
from .static_coverage import demo


ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT/'work'/'dynamic'
GAPS = ('models', 'measurements', 'outside')
FIXED = {'operating_point','original_capture','routed_edge'}
ACTIONS = DYNAMIC | FIXED
SOLVED = {'simulated','compared','review'}


def _json(value, pretty=False):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2 if pretty else None,
                      separators=None if pretty else (',',':'))


def _read(path):
    return json.loads(path.read_text('utf-8-sig'))


def _id(key):
    if not isinstance(key, str) or not re.fullmatch('[a-z][a-z0-9_-]{0,63}', key) or (
            re.fullmatch('con|prn|aux|nul|com[0-9]|lpt[0-9]|manifest|summary|index',key)):
        raise ValueError('无效的场景编号')
    return key


def graph_file(folder, key):
    if not isinstance(key, str) or not re.fullmatch('[0-9a-f]{64}', key):
        raise ValueError('原图快照需要 SHA-256')
    return Path(folder)/'graphs'/(key+'.json')


def _graph(spec, folder):
    key = spec['graph']
    if key=='demo':
        return demo()
    graph = _read(graph_file(folder,key))
    if digest(graph)!=key:
        raise ValueError('原图快照已变更')
    return graph


def _validate_specs(specs):
    seen = set()
    if not isinstance(specs,list) or not 1<=len(specs)<=250:
        raise ValueError('批次须包含 1 至 250 个场景')
    for spec in specs:
        require(spec,'id','action','project','title','graph','scenario','needs','basis')
        key = _id(spec['id'])
        if key in seen or spec['action'] not in ACTIONS:
            raise ValueError('场景编号重复或未登记验证类型')
        for k in ('title','project','basis'):
            label(spec[k], k)
        if not isinstance(spec['needs'],dict) or set(spec['needs'])-set(GAPS):
            raise ValueError('缺项分类无效')
        for items in spec['needs'].values():
            if not isinstance(items,list) or any(not isinstance(x,str) or not x.strip() for x in items):
                raise ValueError('缺项内容无效')
        seen.add(key)
    return specs


def catalog(folder=DEFAULT):
    file = Path(folder)/'collection.json'
    return _validate_specs((_read(file) if file.is_file() else []) + examples())


def _dc(graph, sc):
    from .static_dc import run as static_run
    require(sc, 'static_scenario', 'target_id')
    dc = sc['static_scenario']
    def sources(s):
        return {v['net']:v['volts'] for v in s['sources']}
    if sc['ground']!=dc['ground'] or sources(sc)!=sources(dc):
        raise ValueError('静态工作点与动态边界不同')
    out = static_run(graph,dc)
    if not out.get('solved'):
        raise ValueError('原直流工作点未求解')
    loads = [v for v in out['loads'] if v['id']==sc['target_id']]
    if len(loads)!=1 or sc['loads']!=[dict(net=loads[0]['supply'],current_A=loads[0]['mA']/1000)]:
        raise ValueError('所选负载与原静态工况不匹配')
    load = loads[0]
    # Keep solved DC data separate. A DC point has no time series.
    keys = ('solved','complete','conditions','rails','volts','alerts','missing','loads','warnings','scope','netlist')
    info = {k:out[k] for k in keys}
    return report(sc, 'operating_point', '原图静态工作点', dict(
        status='review' if out['status']=='review' else 'simulated', dc=info, selected_load=load,
        diagnosis=f"{load['ref']} 在所选工况下为 {load['mA']:.6g} mA。"+out['conditions']+'。',
        scope=[out['scope']], unresolved=[f"直流求解排除了 {len(out['missing'])} 项。"] if out['missing'] else []))


def _route(graph, sc):
    from .interconnect import interconnect
    cfg, board = sc.get('route'), graph.get('board_evidence') or {}
    require(cfg,'board_sha256','channel','settings')
    require(cfg['settings'],'source_ohm','c_pF','pad_pF','rise_ns','return_model')
    options = [v for v in board.get('channels',[]) if v['id']==cfg['channel']]
    if len(options)!=1 or cfg['board_sha256']!=board.get('sha256'):
        raise ValueError('PCB 版本或通道不匹配')
    ch = options[0]['channel']
    if (sc['sources']!=[dict(net=ch['outside'],volts=3.3)] or
            sc['loads']!=[dict(net=ch['network'],current_A=0)]):
        raise ValueError('通道边界不符')
    result = interconnect(options[0],cfg['settings'])
    if result['status']=='measured':
        result['status']='simulated'
    return report(sc,'routed_edge',result['title'],result)


def _original(graph, sc, folder):
    from .capture import inputs, original, usb_traffic
    from .firmware import EXLINK_SHA, ROM_SHA, image_data
    cfg = sc.get('capture')
    require(cfg,'group','settings','sha256','rom_sha256')
    groups = [p for p in inputs(graph) if p['id']==cfg['group']]
    if len(groups)!=1 or cfg['sha256']!=EXLINK_SHA or cfg['rom_sha256']!=ROM_SHA:
        raise ValueError('采样通道或固件版本不符')
    raw = image_data(SimpleNamespace(folder=Path(folder)), EXLINK_SHA,'uf2')
    result = original(groups[0],cfg['settings'],raw)
    result['capture_status'] = result['status']
    if result['status']=='pass':
        result.update(traffic=usb_traffic(result,129,64), status='review')
    result.update(instruction_count=result['firmware']['executed'],
                  firmware_evidence=dict(sha256=EXLINK_SHA,source='本机原始 UF2',
                       conditions='仅限已核对的 Exlink 逻辑分析程序',rom_sha256=ROM_SHA))
    result['unresolved'] = [f"模拟器记录 {result['firmware'].get('warningCount',0)} 次外设警告，保留原始日志。"]
    return report(sc,'original_capture',result['title'],result)


def replay(spec, folder=DEFAULT):
    _validate_specs([spec])
    g = _graph(spec,folder)
    sc = prepare(g,spec['scenario'])
    action = spec['action']
    missing = spec.get('expected_missing',[])
    if action in FIXED and (
            len(sc['events'])!=1 or sc['events'][0].get('changes')):
        raise ValueError('固定工况不能叠加其他事件')
    try:
        if action=='operating_point':
            result = _dc(g,sc)
        elif action=='routed_edge':
            result = _route(g,sc)
        elif action=='original_capture':
            result = _original(g,sc,folder)
        else:
            result = run(g,action,dict(scenario=sc),store=SimpleNamespace(folder=Path(folder)))
    except ValueError as exc:
        if (not missing or not str(exc).startswith('缺少 ') or
                not all(x in str(exc)[3:].split(', ') for x in missing)):
            raise
        result = report(sc,action,spec['title'],dict(status='blocked', diagnosis='参数不足，未启动求解。',
                        unresolved=[str(exc)], cases=[]))
    else:
        if missing:
            raise ValueError('原有缺项已经变化，请更新场景及其证据')
    result['evidence'] += [result[k] for k in ('model_evidence','firmware_evidence') if result.get(k)]
    result['evidence'] += result.get('measurement_evidence',[])
    result.update(source_sha256=g.get('source_sha256'), sheet=g.get('sheet'), graph_sha256=digest(g),
                  spec_sha256=digest(spec), record={k:deepcopy(spec[k]) for k in
                  ('id','project','title','basis','needs','action')})
    verify(spec,result,folder)
    return result


def verify(spec, result, folder=DEFAULT):
    graph = _graph(spec,folder)
    sc = prepare(graph,spec['scenario'])
    if (result.get('kind')!=spec['action'] or result.get('spec_sha256')!=digest(spec)
            or result.get('graph_sha256')!=digest(graph) or result.get('source_sha256')!=graph.get('source_sha256')
            or any(result.get('record',{}).get(k)!=spec[k] for k in ('id','project','title','basis','needs','action'))):
        raise ValueError('工程、验证类型或复算条件不符')
    verify_report(result, source_revision(graph), sc['scenario_revision'])


def run_registered(req, folder=DEFAULT):
    if not isinstance(req,dict) or set(req)-{'id','scenario_json','expected'}:
        raise ValueError('只接受已登记的场景编号、原版本和场景文本')
    key = _id(req.get('id'))
    spec = next((s for s in catalog(folder) if s['id']==key),None)
    if spec is None:
        raise ValueError('找不到已登记的场景')
    if 'expected' in req or 'scenario_json' in req:
        if req.get('expected')!=digest(spec):
            raise ValueError('目录已更新，请刷新页面再复算')
    if 'scenario_json' in req:
        raw = req['scenario_json']
        if not isinstance(raw,str) or len(raw)>12*1024*1024:
            raise ValueError('场景文本无效或过大')
        sc = json.loads(raw)
        if digest(sc)!=digest(spec['scenario']):
            if spec['action'] in FIXED:
                raise ValueError('固定的原图对照只允许原条件重放')
            spec.pop('expected_missing',None)
            spec.update(scenario=sc, title=spec['title']+' · 修改后',
                        basis='本次临时修改，仅按所填参数复算，原项目工况和来源需重新核对。')
    return replay(spec,folder)


def summary(records):
    groups = {}
    for r in records:
        stats = groups.setdefault(r['project'],dict.fromkeys(('total','solved','blocked',*GAPS),0))
        stats['total']+=1
        stats['solved' if r['status'] in SOLVED else 'blocked']+=1
        for k in GAPS:
            stats[k]+=int(bool(r['needs'].get(k)))
    return groups


def _csv(rows):
    from io import StringIO
    def clean(v):
        if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')):
            return "'"+v
        return v
    text = StringIO(newline='')
    writer = csv.writer(text)
    writer.writerows([clean(v) for v in row] for row in rows)
    return text.getvalue().encode('utf-8-sig')


def _waves(result):
    for i, case in enumerate(result.get('cases',[]),1):
        w = case.get('waveform')
        if w and w.get('rows'):
            if any(len(row)!=len(w['columns']) for row in w['rows']):
                raise ValueError('波形列数不同')
            yield str(i), _csv([w['columns'], *w['rows']])


def _entry(spec,result):
    return {k:spec[k] for k in ('id','project','title','action','needs','basis')} | dict(
        status=result['status'] if result else 'ready', spec_sha256=digest(spec),
        scenario_revision=result['scenario_revision'] if result else None,
        revision=spec['scenario']['revision'])


def render(specs, results):
    items = [_entry(spec,r) | dict(scenario_json=_json(spec['scenario'],True),
                                   report_json=_json(r) if r else None)
             for spec,r in zip(specs,results,strict=True)]
    data = _json(dict(items=items, summary=summary(items) if all(results) else {}))
    for char in '<>&\u2028\u2029':
        data = data.replace(char,f'\\u{ord(char):04x}')
    return Path(__file__).with_name('dynamic.html').read_text('utf8').replace('@@PAYLOAD@@',data)


def _outputs(specs,results):
    for spec,result in zip(specs,results,strict=True):
        key = spec['id']
        yield key+'.json', _json(result).encode()
        for case,raw in _waves(result):
            yield f'{key}-{case}.csv', raw
    records = [_entry(spec,r) for spec,r in zip(specs,results)]
    keys = ['总数','已求解','停算或未满足判据','缺模型','缺测量','超出范围']
    yield 'summary.csv', _csv([['工程',*keys], *[[k,*v.values()] for k,v in summary(records).items()]])
    yield 'pending.csv', _csv([['工程','场景','编号','状态','模型','测量','范围','诊断','其他待核'],
        *[[r['project'],r['title'],r['id'],r['status'],*[' / '.join(r['needs'].get(k,[])) for k in GAPS],
           item['diagnosis'],' / '.join(map(str,item.get('unresolved',[])))] for r,item in zip(records,results)]])
    yield 'index.html', render(specs,results).encode()


def _manifest(specs, results, files):
    records = [_entry(s,r) for s,r in zip(specs,results,strict=True)]
    return dict(format='rc-lab-dynamic-v1', records=records, summary=summary(records), files=files)


def _proof(raw):
    return dict(bytes=len(raw),sha256=sha256(raw).hexdigest())


def build(specs, folder, out):
    specs = _validate_specs(specs)
    root = Path(out)
    if root.exists() and any(root.iterdir()):
        raise ValueError('请指定空的输出目录，保留旧报告。')
    results = [replay(s,folder) for s in specs]
    root.mkdir(parents=True, exist_ok=True)
    files = {}
    for name,raw in _outputs(specs,results):
        (root/name).write_bytes(raw)
        files[name] = _proof(raw)
    manifest = _manifest(specs,results,files)
    (root/'manifest.json').write_bytes(_json(manifest,True).encode())
    check_bundle(specs,folder,out)
    return manifest


def _checked(specs, folder, out):
    root = Path(out)
    manifest = _read(root/'manifest.json')
    results = []
    for spec in _validate_specs(specs):
        result = _read(root/(spec['id']+'.json'))
        verify(spec,result,folder)
        results.append(result)
    files = {}
    for name,expected in _outputs(specs,results):
        path = root/name
        if not path.is_file() or path.is_symlink() or path.read_bytes()!=expected:
            raise ValueError('报告或导出数据不一致 '+name)
        files[name] = _proof(expected)
    if (set(p.name for p in root.iterdir())!=set(files)|{'manifest.json'}
            or manifest!=_manifest(specs,results,files)):
        raise ValueError('场景、报告或文件摘要与清单不符')
    return results


def check_bundle(specs, folder, out):
    return dict(verified=len(_checked(specs,folder,out)), files=len(_read(Path(out)/'manifest.json')['files']))


def local_page(folder=DEFAULT):
    specs = catalog(folder)
    out = Path(folder)/'reports'
    if out.exists():
        _checked(specs,folder,out)
        return (out/'index.html').read_text('utf8')
    return render(specs,[None]*len(specs))
