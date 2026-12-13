"""A bounded, user-selected cut of an imported and reviewed schematic."""
from collections import defaultdict
from copy import deepcopy

from solver import run as solve
from chip_models import positive
from .inventory import source_revision
from .measurements import sample
from .statistics import integer


def describe(g,request):
    ids=request.get('ids',[])
    if not isinstance(ids,list) or not 1<=len(ids)<=180 or not all(isinstance(k,str) for k in ids) or len(set(ids))!=len(ids):
        raise ValueError('请选择 1–180 个不重复的原图实例。')
    by_id={p['id']:p for p in g['parts']}
    if set(ids)-by_id.keys():
        raise ValueError('所选元件不存在，请重新导入原图。')
    selected=[by_id[k] for k in ids]
    graph_nodes=sorted({n for p in selected for n in p['nets'] if n})
    touched=set(graph_nodes)
    outside=defaultdict(list)
    for p in g['parts']:
        if p['id'] in ids:
            continue
        for number,n in zip(p.get('pin_numbers',[]),p['nets']):
            if n in touched:
                outside[n].append(p['ref']+'.'+str(number))
    bad=set(g.get('quarantine',{}).get('nets',[]))&touched
    blocked=[]
    if bad:
        blocked.append('未确认线段关联 '+'、'.join(sorted(bad)[:8]))
    for p in selected:
        if p.get('unresolved') or p.get('pending_roles') or p['kind']=='UNSUPPORTED':
            blocked.append(p['ref']+' 需要批准可用模型及正确脚序。')
        if p.get('review') and g.get('review_bindings',{}).get(p['id'])!=p['review']['version']:
            blocked.append(p['ref']+' 缺少对应批准记录。')
        if len(p['nets'])!=len(p.get('pin_numbers',[])) or any(not n for n in p['nets']):
            blocked.append(p['ref']+' 端口信息不完整。')
    for item in g.get('erc',[]):
        if item.get('severity')!='error' or item.get('code') in ('unsupported-model','unverified-geometry'):
            continue
        if item.get('objectId') in {p.get('editorId',p['id']) for p in selected} or any(
                item.get('message','').endswith('：'+n) for n in touched):
            blocked.append(item.get('message','关联的原图 ERC 尚未解决。'))
    return dict(ids=ids,refs=[p['ref'] for p in selected],nets=graph_nodes,open_pins=dict(outside),
        review_versions={p['id']:p['review']['version'] for p in selected if p.get('review')},
        blocked=list(dict.fromkeys(blocked)),revision=source_revision(g))


def run(g,req):
    desc=describe(g,req)
    if req.get('revision')!=desc['revision']:
        raise ValueError('工程或模型已改变，请重新核对支路边界。')
    if desc['blocked']:
        raise ValueError('当前选区受阻。'+' '.join(desc['blocked'][:5]))
    if desc['open_pins'] and req.get('open_confirmed') is not True:
        raise ValueError('请先查看并确认所有外部引脚开路的假设。')
    mode=req.get('analysis','tran')
    if mode not in ('tran','dc','ac'):
        raise ValueError('仅支持瞬态、直流和交流分析。')
    if req.get('input') not in desc['nets'] or req.get('output') not in desc['nets'] or req.get('ground') not in desc['nets']:
        raise ValueError('输入、输出和参考端必须来自当前网表。')
    if req['ground'] in (req['input'],req['output']):
        raise ValueError('参考端不能与输入或输出相同。')
    if req.get('supply') and req['supply'] not in desc['nets']:
        raise ValueError('供电节点不在当前选区。')
    selected=deepcopy([p for p in g['parts'] if p['id'] in desc['ids']])
    sub=dict(parts=selected,nets=desc['nets'],issues=[],wires=[],sheet='independent cut')
    task=dict(input=req['input'],output=req['output'],ground=req['ground'],analysis=mode,graph=sub)
    if mode=='tran':
        task.update(hz=positive(req.get('hz',1000),1,1e7),amplitude=positive(req.get('amplitude_V',1),1e-5,100),
                    bias=positive(req.get('bias_V',0),-100,100),wave=req.get('wave','sin'),cycles=integer(req.get('cycles',4),1,32))
    elif mode=='dc':
        task.update(dc_start=positive(req.get('dc_start',0),-100,100),dc_stop=positive(req.get('dc_stop',5),-100,100))
    else:
        task.update(start=positive(req.get('start',10),1e-3,1e9),stop=positive(req.get('stop',1e5),1e-3,1e10))
    if req.get('supply'):
        task.update(supply=req['supply'],supply_V=positive(req.get('supply_V',5),-100,100))
    cases=[]
    if 'operating_conditions' in req:
        task['operating_conditions']=req['operating_conditions']
    for factor in ([1,2] if mode=='tran' else [1]):
        if mode=='tran':
            task['tran_step']=1/(task['hz']*200*factor)
        result=solve(task)
        rows=result['samples']
        columns=result.get('columns') or ['frequency_Hz','gain_dB','Vin_real','Vin_imag','Vout_real','Vout_imag']
        case=dict(name='选区 '+('瞬态' if mode=='tran' else '扫频' if mode=='ac' else '直流')+(' · 半步长' if factor==2 else ''),
                  waveform=dict(columns=columns,rows=rows),metrics=dict(samples=len(rows),cutoff_Hz=result.get('cutoff')),
                  log=result['log'],netlist=result['netlist'],settings={k:v for k,v in task.items() if k!='graph'})
        case['operating']=result.get('operating',[])
        cases.append(case)
    status='measured'
    checks=[]
    if mode=='tran':
        a,b=[c['waveform']['rows'] for c in cases]
        error=max(abs(sample(b,t,2)-v) for t,_,v,*_tail in a if b[0][0]<=t<=b[-1][0])
        goal=max(.001,max(abs(r[2]) for r in b)*.005)
        if error>goal:
            status='blocked'
        checks.append(dict(name='输出节点最大步长复核',status='pass' if status=='measured' else 'blocked',
                 detail=f'插值到相同时刻后，最大差异 {error:.5g} V，开发阈值 {goal:.5g} V。',cases=[0,1]))
    warnings=cases[-1].get('operating',[])
    if status=='measured' and any(x['severity'] in ('critical','high') for x in warnings):
        status='review'
    return dict(title='自选原图支路',task=desc,status=status,cases=cases,checks=checks,operating=warnings,
        diagnosis='对 '+'、'.join(desc['refs'])+f" 运行 {mode}，测量 {task['output']} 相对 {task['ground']}。"
                  +('减半步长后输出偏差偏大，保持阻断。' if status=='blocked' else ''),
        scope=['只使用所选实例已绑定的模型。所有未选器件的外部支路断开。需额外供电的器件必须显式指定电源。',
               '测点可回到原始网络，完整网表与每次采样分别保存。局部结果不能代替整图验证。'])
