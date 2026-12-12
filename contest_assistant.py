"""Local contest assistant: adapt validated intent to independent solver modules."""
import copy
import hashlib
import json
import re
import secrets
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from run_records import write_record

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / 'runs' / 'contest'
PARSES = RUNS / 'task-provenance'
LOCK = threading.BoundedSemaphore(2)
DEMO = {
 'divider': {'analysis':'divider_dc','question':'检查直流分压带载：供电 5 V，电源容差 2%，电阻容差 1%，负载范围 10 到 100 kΩ，目标输出 2.25 到 2.60 V，空载电流上限 2 mA。','targets':{'supply_net':'VDD','output_net':'OUT','ground_net':'GND','top_ref':'R1','bottom_ref':'R2'},'parameters':{}},
 'rc': {'analysis':'rc_cutoff','question':'比较 RC 低通的截止频率，电容用 100 nF 和 200 nF','targets':{'input_net':'IN','output_net':'OUT','ground_net':'GND','resistor_ref':'R1','capacitor_ref':'C1'},'parameters':{'capacitance_candidates_nF':[100,200]}},
 'i2c': {'analysis':'i2c_rise','question':'3.3 V I²C 快速模式，SDA 总线电容 100 pF，对比 4.7 kΩ 和 2.2 kΩ 上拉，看看上升时间','targets':{'signal_net':'SDA','pullup_ref':'R1','ground_net':'GND'},'parameters':{'supply_V':3.3,'bus_capacitance_pF':100,'pullup_candidates_ohm':[4700,2200],'limit_ns':300}},
 'pcb': {'analysis':'pcb_dc','question':'比较 PCB 供电走线压降，电源 3.3 V，负载 0.5 A，铜厚 35 μm，最低 3.25 V','targets':{'source_pad':'J1.1','load_pad':'J2.1','source_ground_pad':'J1.2','load_ground_pad':'J2.2'},'parameters':{'supply_V':3.3,'load_A':.5,'copper_um':35,'target_min_V':3.25}},
}
KEYS = {'input_net':'input','output_net':'output','ground_net':'ground','signal_net':'signal'}

def _assert(ok,message):
    if not ok: raise ValueError(message)

def _source_id(graph):
    return (graph.get('simulation_sha256') or graph.get('source_sha256')) if graph else None

def _context(project, graph, demo, supplied):
    targets = supplied.get('targets', {}); parameters = supplied.get('parameters', {})
    for obj in (targets, parameters):
        _assert(isinstance(obj,dict) and len(obj)<=32,'工况或测点格式无效')
    base=DEMO.get(demo,{}) if not graph else {}
    t={**base.get('targets',{}),**targets}; p={**base.get('parameters',{}),**parameters}
    pv={f'{kind}.{k}':('user' if k in u else 'fixture') for kind,vals,u in [('targets',t,targets),('parameters',p,parameters)] for k in vals}
    refs=[]; nets=[]; pads=[]
    if graph:
        refs=[str(x.get('ref') or x.get('name')) for x in graph.get('parts',[]) if x.get('ref') or x.get('name')]
        raw=graph.get('nets',[])
        nets=list(raw) if isinstance(raw,dict) else [x if isinstance(x,str) else x.get('name') for x in raw if isinstance(x,(dict,str))]
        board=graph.get('pcb',{})
        if 'copper_um' not in p and board.get('dc_stackup_um'):
            selected_layers={s.get('layer') for s in board.get('segments',[])}
            stack=board['dc_stackup_um']
            if selected_layers and selected_layers<=stack.keys() and len({stack[k] for k in selected_layers})==1:
                p['copper_um']=stack[next(iter(selected_layers))]
                pv['parameters.copper_um']='board:declared_stackup'
        for x in graph.get('pcb',{}).get('pads',[]):
            ref=x.get('ref'); num=x.get('number',x.get('pin',x.get('pad')))
            if (ref is None or num is None) and not x.get('id'): continue
            pads.append(f'{ref}.{num}' if ref is not None and num is not None else str(x['id']))
    if not graph:
        # Inventory comes from the fixed bundled-case contract; the solver independently verifies the fixtures.
        defaults=DEMO[demo]['targets']
        nets=[v for k,v in defaults.items() if k.endswith('_net')]
        refs=[v for k,v in defaults.items() if k.endswith('_ref')]
        pads=[v for k,v in defaults.items() if k.endswith('_pad')]
    return {'project_id':_source_id(graph) or f'demo:{demo}','refs':list(dict.fromkeys(refs)),'nets':list(dict.fromkeys(x for x in nets if isinstance(x,str))),'pads':list(dict.fromkeys(pads)), 'targets':t,'parameters':p,'provenance':pv,
            **{label:[{'ref':part['ref'],'nets':part['nets']} for part in (graph or {}).get('parts',[])
                       if part.get('kind')==kind and part.get('ref') and len(part.get('nets',[]))==2]
               for label,kind in (('resistor_pairs','R'),('capacitor_pairs','C'))}}

def _flatten(task):
    out={'analysis':task['analysis']}
    for k,v in task.get('targets',{}).items(): out[KEYS.get(k,k)]=v
    for k,v in task.get('parameters',{}).items(): out[k]=v.get('value') if isinstance(v,dict) and 'value' in v else v
    if 'capacitance_candidates_nF' in out: out['capacitance_candidates_F']=[x*1e-9 for x in out['capacitance_candidates_nF']]
    if 'pullup_ref' in out: out.setdefault('resistor_ref',out['pullup_ref'])
    return out

def _board_work(task, project, revised=None):
    from pcb_path import execute, demo_project, compare
    def evaluate(board):
        def port(src, dst):
            reference={key:[x.get('net') for x in board.get('pcb',{}).get('pads',[]) if f"{x.get('ref')}.{x.get('number')}"==key] for key in (src,dst)}
            v=list(reference.values())
            if len(v)!=2 or any(len(x)!=1 or not x[0] for x in v) or v[0]!=v[1]:
                raise ValueError(f'焊盘 {src} / {dst} 缺失、重复或不在同一网络；未计算。')
            return {'source':src,'load':dst,'net':v[0][0]}
        t={'analysis':'pcb_dc','source_v':task.get('supply_V'),'load_a':task.get('load_A'),'copper_um':task.get('copper_um'),
           'target_min_V':task.get('target_min_V'),'supply':port(task.get('source_pad'),task.get('load_pad'))}
        if task.get('source_ground_pad') or task.get('load_ground_pad'):
            t['return_path']=port(task.get('source_ground_pad'),task.get('load_ground_pad'))
        if 'resistivity_ohm_m' in task:t['rho_ohm_m']=task['resistivity_ohm_m']
        return execute({k:v for k,v in t.items() if v is not None},board)
    def entry(name,out):
        return {'name':name,'metrics':out.get('summary',{}),'verdict':out.get('summary',{}).get('verdict'), 'netlist':out.get('netlist'),'log':out.get('logs'),'source_sha256':out.get('source_sha256'),'segments':out.get('segments',[]),'evidence':out}
    if project:
        out=evaluate(project)
        if not revised:return {'status':out.get('status'),'cases':[entry('当前布线 vs 理想连线',out)]}
        other=evaluate(revised)
        return {'status':'completed','cases':[entry('当前布线',out),entry('改版布线',other)],'comparison':compare(out,other)}
    before=evaluate(demo_project('before')); after=evaluate(demo_project('after'))
    return {'status':'completed','cases':[entry('原版 0.25 mm',before),entry('改版 0.50 mm',after)],'comparison':compare(before,after)}

def _worker(payload):
    worker=subprocess.run([sys.executable,'-B',str(Path(__file__))],input=json.dumps(payload,ensure_ascii=False).encode('utf-8'),
                  capture_output=True,timeout=120,cwd=ROOT)
    if worker.returncode: raise ValueError('计算进程未正常完成；没有生成仿真结论。')
    return json.loads(worker.stdout.decode('utf-8'))

def handle(path, data, projects):
    from contest_intent import validate
    _assert(isinstance(data,dict),'请求格式无效')
    project=data.get('project'); demo=data.get('demo')
    _assert(project is None or isinstance(project,str),'工程标识无效')
    _assert(demo is None or isinstance(demo,str) and demo in DEMO,'样例标识无效')
    _assert(bool(project)!=bool(demo),'请选择一个本地工程或一个随附案例')
    graph=projects.get(project) if project else None
    _assert(not project or graph is not None,'工程会话已失效，请重新导入原工程')
    supplied={k:data[k] for k in ('targets','parameters') if k in data}
    ctx=_context(project,graph,demo,supplied)
    if path.endswith('/context'):
        if not graph:raise ValueError('请先导入工程')
        return {'project':project,'name':graph.get('sheet','当前工程'),'nets':graph.get('nets',[]),'parts':[{'ref':x.get('ref')} for x in graph.get('parts',[])],'pcb':{'pads':graph['pcb'].get('pads',[])} if 'pcb' in graph else None}
    if path.endswith('/parse'):
        question=data.get('question',''); provider=data.get('provider','rules')
        _assert(isinstance(question,str) and 0<len(question)<=2000,'请输入 1–2,000 字的中文测试目标')
        _assert(provider in ('rules','codex_astra'),'未支持该模型来源')
        with LOCK: res=_worker({'action':'parse','question':question,'provider':provider,'context':ctx})
        if res.get('task'):
            res['task'].update({'project_id':ctx['project_id']})
            if res.get('status')=='ready':
                h=secrets.token_hex(16)
                res['receipt']=h
                PARSES.mkdir(parents=True,exist_ok=True)
                tmp=PARSES/(h+'-'+secrets.token_hex(4)+'.tmp')
                tmp.write_text(json.dumps({'provider':res.get('provider'),'task':res['task'],'recorded_at':datetime.now(timezone.utc).isoformat()},ensure_ascii=False),encoding='utf-8')
                tmp.replace(PARSES/(h+'.json'))
        res.update({'input_version':ctx['project_id'],'project_context':ctx,'demo':demo})
        return res
    _assert(path.endswith('/run'),'未知操作')
    task=data.get('task')
    _assert(isinstance(task,dict) and task.get('project_id')==ctx['project_id'],'测试任务与当前工程版本不符，请重新导入对应版本或重新解析')
    verified=validate(task,ctx)
    if verified.get('status')!='ready': return verified
    task=verified['task']
    solver_task=_flatten(task)
    if graph and ctx.get('provenance',{}).get('parameters.copper_um')=='board:declared_stackup' and task.get('provenance',{}).get('parameters.copper_um')=='board:declared_stackup':
        solver_task.pop('copper_um',None)    # PCB solver reads each layer's own certified source.

    revision_key=data.get('revision_project')
    revised=None
    if revision_key is not None:
        _assert(isinstance(revision_key,str) and graph and solver_task['analysis']=='pcb_dc','仅 PCB 工程可选择改版板文件')
        revised=projects.get(revision_key)
        _assert(revised and 'pcb' in revised and 'pcb' in graph,'改版会话失效或没有 PCB 文件')
        _assert(_source_id(revised)!=ctx['project_id'],'改版板与原版是同一文件')
    with LOCK:
        try: result=_worker({'action':'run','task':solver_task,'project':graph,'revised':revised,'demo':demo})
        except subprocess.TimeoutExpired: result={'status':'solver_failed','error':'本次求解超时，没有物理结论'}
    run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+secrets.token_hex(6)
    recorded=None
    receipt=data.get('receipt')
    if isinstance(receipt,str) and re.fullmatch(r'[a-f0-9]{32}',receipt):
        provenance=PARSES/(receipt+'.json')
        if provenance.is_file():
            rec=json.loads(provenance.read_text('utf8'))
            if rec.get('task')==task:
                recorded={k:v for k,v in rec.items() if k!='task'}
    report={'run_id':run_id,'task':task,'result':result,'input_version':ctx['project_id'],'source_sha256':graph.get('source_sha256') if graph else None,'revision_version':_source_id(revised),'demo':demo, 'task_proposal':recorded, 'replay_note':'仿真执行不调用语言模型' if recorded else '结构化任务重放：无本机解析记录'}
    write_record(RUNS/(run_id+'.json'),report)
    return report

def evidence(run_id):
    if not re.fullmatch(r'\d{8}T\d{6}-[a-f0-9]{12}',run_id):return None
    f=RUNS/(run_id+'.json')
    return f.read_bytes() if f.is_file() else None

if __name__=='__main__':
    payload=json.loads(sys.stdin.buffer.read())
    try:
        if payload['action']=='parse':
            from contest_intent import parse
            out=parse(payload['question'],payload['context'],provider=payload['provider'])
        else:
            task=payload['task']; project=payload.get('project'); demo=payload.get('demo')
            if task['analysis']=='pcb_dc':
                out=_board_work(task,project,payload.get("revised"))
            elif task['analysis']=='divider_dc':
                from contest_divider_closure import execute
                out=execute(task,project)
            else:
                from contest_circuit import execute
                out=execute(task,project)
        sys.stdout.buffer.write(json.dumps(out,ensure_ascii=False,allow_nan=False).encode('utf-8'))
    except ValueError as e:
        sys.stdout.buffer.write(json.dumps({'status':'invalid','error':str(e)},ensure_ascii=False).encode('utf-8'))
