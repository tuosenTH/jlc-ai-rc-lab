"""Local web boundary for whole-board DC. Numeric solve is isolated from the UI process."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import base64, json, re, subprocess, sys, secrets, threading

ROOT=Path(__file__).resolve().parent
RUNS=ROOT/'runs'/'pcb-whole'
LOCK=threading.BoundedSemaphore(2)
_LIMIT=32*1024*1024

SAMPLES={
 'audio-v1':('audio-attenuator-v1','b98b7c19afe3d52994c2b781ee790064664f6cdb','ef0033b7243d7d543dad3e572cc52c0c7dd77898bbe24a2f912cbd98b41b5310'),
 'audio-v2':('audio-attenuator','fe866f152113cd4eaf76277c6a99694e29b7a66a',None),
}
def sample_path(name):
    folder=SAMPLES[name][0]
    return ROOT/"verification"/"pcb-whole-github"/folder/"attenuator circuit"/"attenuator circuit.kicad_pcb"

def sample(name):
    from pcb_import import parse_pcb
    if not isinstance(name,str) or name not in SAMPLES:raise ValueError('未知的板卡案例。')
    folder,commit,expected=SAMPLES[name]
    path=sample_path(name)
    if not path.is_file():raise ValueError('未找到本地已核对的 GitHub 板文件。')
    raw=path.read_bytes(); src=sha256(raw).hexdigest()
    manifest=json.loads((ROOT/'verification'/'pcb-whole-github'/'UPSTREAM.json').read_text('utf-8-sig'))
    record=next((r for r in manifest if r['case']==folder and r['commit']==commit),None)
    if not record or src not in {f['sha256'] for f in record['files'] if f['path'].endswith('.kicad_pcb')} or expected and src!=expected:
        raise ValueError('本地板文件散列与来源不一致，未导入。')
    graph=parse_pcb(raw);graph['source_sha256']=src
    return graph,dict(commit=commit,repo=record['repo'],license=record['license'],name=folder)

def project_info(graph):
    board=graph.get('pcb')
    if not isinstance(board,dict):
        raise ValueError('请先导入 PCB 板文件。')
    return dict(format=board.get('format'),source_sha256=graph.get('source_sha256'),
                counts={k:len(board.get(k,[])) for k in ('footprints','pads','nets','segments','vias')},
                zones=board.get('zones',0),stackup_um=board.get('dc_stackup_um',{}),layers=board.get('copper_layers',[]),
                footprints=[{k:p.get(k) for k in ('ref','value','dnp','pad_count')} for p in board.get('footprints',[])],
                pads=[{k:p.get(k) for k in ('ref','number','net','at','layers','technology')} for p in board.get('pads',[])],
                notes=['整板静态直流和全波电磁仿真不是同一分析。','未能建模的几何或器件不能被静默视为理想短路。'])

def perform(project, task, options=None, *, audit_only=False, experimental_v2=False, board_raw=None):
    if not isinstance(task,dict) or not isinstance(options or {},dict):
        raise ValueError('工况和制造参数必须是 JSON 对象。')
    info=project_info(project)
    raw=json.dumps(dict(project=project,task=task,options=options or {},audit_only=audit_only,experimental_v2=experimental_v2,board_b64=base64.b64encode(board_raw).decode("ascii") if board_raw else None),ensure_ascii=False,allow_nan=False).encode()
    if len(raw)>_LIMIT: raise ValueError('板卡拓扑过大，本次未求解。')
    if not LOCK.acquire(blocking=False):
        raise ValueError('当前正在处理两份分析，请等完成后重试。')
    try:
        r=subprocess.run([sys.executable,'-B',str(Path(__file__))],input=raw,capture_output=True,timeout=118,cwd=ROOT)
        if r.returncode or not r.stdout:
            value={'status':'solver_failed','issues':[{'detail':'计算进程未正常结束，没有发布电压或电流。'}]}
        else:
            value=json.loads(r.stdout.decode('utf8'))
    except subprocess.TimeoutExpired:
        value={'status':'solver_failed','issues':[{'detail':'本机分析超时，没有发布电压或电流。'}]}
    finally: LOCK.release()
    result=dict(source=info['source_sha256'],board_format=info['format'],task=task,manufacturing_options=options or {},result=value)
    if audit_only:return result
    run=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+secrets.token_hex(6)
    result['run_id']=run
    RUNS.mkdir(parents=True,exist_ok=True)
    f=RUNS/(run+'.json')
    payload=json.dumps(result,ensure_ascii=False,allow_nan=False).encode('utf8')
    with f.open('xb') as out:out.write(payload)
    return result

def record(run):
    if not re.fullmatch(r'\d{8}T\d{6}-[a-f0-9]{12}',run):
        return None
    p=RUNS/(run+'.json')
    return p.read_bytes() if p.is_file() else None

def _worker(data):
    if data.get('experimental_v2') is True:
        import importlib.util
        src=ROOT/'verification'/'pcb-pour-v2'/'convergence.py'
        spec=importlib.util.spec_from_file_location('rc_lab_pinned_v2',src)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        return module.demo(data['project'])
    from pcb_whole_geometry import extract
    p=data['project']; task=data['task']; g=extract(p,data['options'])
    if g.get('status')!='ready' and p['pcb'].get('format')=='kicad_pcb' and data.get('board_b64'):
        from pcb_whole_native import extract_native
        old=g
        g=extract_native(base64.b64decode(data['board_b64'],validate=True),p,data['options'])
        if g.get('status')!='ready':
            g['legacy_geometry_issue_counts']=old.get('coverage',{}).get('issue_counts',{})
    if g.get('status')!='ready' or data['audit_only']:return g
    from pcb_whole_solver import solve_whole_board
    probe_specs=task.get('measurements',[])
    if not isinstance(probe_specs,list) or len(probe_specs)>128:
        raise ValueError('测量列表最多 128 项。')
    for v in probe_specs:
        if not isinstance(v,dict) or set(v)-{'positive','negative','label'} or not all(
            isinstance(v.get(k),str) and v[k] in g.get('pads',{}) for k in ('positive','negative')
        ) or v.get('positive')==v.get('negative'):
            raise ValueError('差分测量需要两个不同且存在的焊盘。')
    value=solve_whole_board(p,g,{k:v for k,v in task.items() if k!='measurements'})
    measurements=[]
    volts=value.get('pad_voltages',{})
    for v in probe_specs:
        a,b=volts.get(v['positive'],{}),volts.get(v['negative'],{})
        local=a.get('island')==b.get('island') and a.get('volts') is not None and b.get('volts') is not None
        actual=a['volts']-b['volts'] if local else None
        ideal=a['ideal_volts']-b['ideal_volts'] if local and a.get('ideal_volts') is not None and b.get('ideal_volts') is not None else None
        measurements.append({**v,'voltage_V':actual,'ideal_voltage_V':ideal,'difference_vs_ideal_V':actual-ideal if ideal is not None else None,
                             'status':'measured' if local else 'unexcited_or_different_references'})
    for key in ('native_filled_preview','mesh_regions','verified_jumpers'):
        if key in g:value[key]=g[key]
    value['measurements']=measurements
    value.setdefault('geometry_coverage',g.get('coverage',{}))
    return value

if __name__=='__main__':
    try:
        data=json.loads(sys.stdin.buffer.read())
        result=_worker(data)
        sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False,allow_nan=False).encode('utf8'))
    except (ValueError,TypeError,KeyError) as e:
        sys.stdout.buffer.write(json.dumps({'status':'blocked','issues':[{'detail':str(e)}]},ensure_ascii=False).encode('utf8'))

