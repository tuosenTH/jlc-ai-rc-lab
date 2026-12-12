"""One registry for the browser, CLI and read-only MCP. Results are evidence, not approvals."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import gzip
import json
import re
import secrets

from chip_sections import inspect,stage
from passive_sections import discover
from . import scope_chain
from .audit import audit,TITLES
from .inventory import digest,source_revision
from .measurements import probe_bench,fault_bench

PASSIVE={'input_V','probe_ohm','probe_pF','initial_V','load_ohm'}
WAVE={'wave','amplitude_V','bias_V','hz','probe_pF','coupling','scale'}


def tasks(g):
    out=[]
    def add(mode,title,module='',fields=None,description='',category='design',**extra):
        out.append(dict(key=mode+('/'+module if module else ''),mode=mode,title=title,module=module,fields=fields or {},
                        description=description,category=category,**extra))
    for chain in scope_chain.paths(g):
        add('chain','示波器 · 输入到比较器',chain['id'],dict(models=['ideal','approved']),
            '保留输入耦合、衰减、两级运放、正反馈与上拉。运行 20 周期正反例。',probes=chain['probes'])
        add('trigger','逐次改变输入再测',chain['id'],dict(models=['ideal','approved'],wave=['sin','square'],
            amplitude_V=.1,bias_V=0,hz=1000,probe_pF=20,coupling=['dc','ac'],scale=['direct','attenuated']),
            '输入从接口进入。正弦按峰值，方波从偏置跳到偏置加幅度。',probes=chain['probes'])
    for m in discover(g):
        add('probe',m['id']+' · '+m['output']+' 探头对照',m['id'],
            dict(input_V=1,probe_ohm=1e6,probe_pF=15,initial_V=.25),
            '、'.join(m['refs'])+'。对比理想探头、实际输入阻抗、电容和初始状态。',probes={
                'input':m['input'],'output':m['output'],'ground':m['ground']})
    for m in inspect(g)['modules']:
        if m['mode']=='gpio':
            continue
        add('stage',m['ref']+' · '+TITLES[m['mode']],m['id'],{},'使用现有系列行为台架。保留原图可核对的外围。')
    add('fault','反接、漏装与过载对照',fields=dict(input_V=3.3,load_ohm=1000),category='fixture',
        description='独立二极管与 RC 台架，检测最早超过 50 mV 的偏差。')
    add('vendor','TL072 三种模型对照',category='fixture',description='首次运行从 TI 下载原厂模型至本机。±15 V 跟随器共用直流、交流台架。')
    return out


def select(seq,key):
    hits=[x for x in seq if x['id']==key]
    if len(hits)!=1:
        raise ValueError('未找到唯一可用的模块。请刷新图纸或检查缺失连接。')
    return hits[0]


def run(g,key,params=None,*,current=None):
    current=current or g
    mode,_,item=key.partition('/')
    params=dict(params or {})
    if mode in ('chain','trigger'):
        chain=select(scope_chain.paths(g),item)
        choice=params.pop('models','ideal')
        if choice not in ('ideal','approved') or set(params)-(WAVE if mode=='trigger' else set()):
            raise ValueError('未支持的测试条件或模型类型')
        approved=scope_chain.fixed_model_set(current,chain) if choice=='approved' else None
        if mode=='chain':
            return scope_chain.test_chain(chain,params,approved)
        return scope_chain.intervention(chain,params,approved)
    if mode=='probe' and not set(params)-PASSIVE:
        return probe_bench(select(discover(g),item),params)
    if mode=='stage' and not params:
        return stage(select(inspect(g)['modules'],item),params)
    if mode=='fault' and not set(params)-{'input_V','load_ohm'}:
        return fault_bench(params)
    if mode=='vendor' and not params:
        from .vendor import comparison,fetch
        result=comparison(fetch('TL072'))
        return result|dict(title='同一台架三种模型',status='measured',scope=[result['scope']],
                           diagnosis='比较直流误差及小信号带宽。原厂文件仅在本机缓存。')
    raise ValueError('此图纸没有对应任务，或给出了未声明的参数。')


def run_folder(store,base):
    root=store.folder/'runs'/base
    root.mkdir(parents=True,exist_ok=True)
    return root


def record(store,base,g,key,params,result):
    folder=run_folder(store,base)
    name=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+secrets.token_hex(5)
    meta=dict(id=name,design=base,source=g.get('source_sha256'),revision=source_revision(g),
              bindings=g.get('review_bindings',{}),key=key,params=params,title=result['title'],status=result['status'],
              time=datetime.now(timezone.utc).isoformat(timespec='seconds'),
              solver=sorted({s for c in result.get('cases',[]) for s in c.get('log',[]) if 'ngspice-' in s}))
    result['record']=meta.copy()
    payload=json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    meta['sha256']=sha256(payload).hexdigest()
    tmp=folder/(name+'.tmp')
    with gzip.open(tmp,'wb',compresslevel=3) as f:
        f.write(payload)
    tmp.replace(folder/(name+'.json.gz'))
    (folder/(name+'.meta')).write_text(json.dumps(meta,ensure_ascii=False),'utf8')
    return meta


def records(store,base):
    folder=run_folder(store,base)
    return [json.loads(p.read_text('utf8')) for p in sorted(folder.glob('*.meta'),reverse=True)[:60]]


def read_record(store,base,run_id):
    if not isinstance(run_id,str) or not re.fullmatch(r'\d{8}T\d{6}Z-[0-9a-f]{10}',run_id):
        raise ValueError('无效运行编号')
    root=run_folder(store,base)
    meta=json.loads((root/(run_id+'.meta')).read_text('utf8'))
    with gzip.open(root/(run_id+'.json.gz'),'rb') as f:
        raw=f.read()
    if sha256(raw).hexdigest()!=meta['sha256']:
        raise ValueError('报告已变化，无法给出可复核的结论。')
    return json.loads(raw)


def summary(result):
    out={k:v for k,v in result.items() if k!='cases'}
    out['cases']=[dict(name=c.get('name'),metrics=c.get('metrics',{}),settings=c.get('settings',{}),
                       columns=(c.get('waveform') or {}).get('columns',[]),samples=len((c.get('waveform') or {}).get('rows',[])))
                  for c in result.get('cases',[])]
    return out


def diagnosis(result,question,ai=False):
    evidence=[row.get('detail') or row.get('name') for row in result.get('checks',[]) if isinstance(row,dict)]
    evidence=[x for x in evidence if x][:18]
    case=result.get('cases',[])
    controls=[f"{c.get('name')} {str({k:c['metrics'][k] for k in ('min_adc_V','max_adc_V','rising','falling','last_V') if k in c.get('metrics',{})})}"
              for c in case if c.get('metrics') and any(k in c['metrics'] for k in ('min_adc_V','last_V'))]
    options=list(dict.fromkeys([result['diagnosis'],*evidence,*controls]))[:25]
    receipt=None
    if ai:
        from astra_reader import choose
        receipt=choose('选择与这个问题最相关且可由采样复查的一条证据。'+question[:350],options)
    return dict(question=question,diagnosis=receipt.get('selected') if receipt and receipt.get('selected') else options[0],
                evidence=options,receipt=receipt,restrictions=result.get('scope',[]))


def operate(action,g,req,store):
    original,base=store.snapshot(g)
    if action=='audit':
        result=audit(original)
        if g.get('review_bindings'):
            current=audit(g)
            # Preserve original limits and add findings introduced by the reviewed work copy.
            keys={digest(x) for x in result['findings']}
            result['after_review']=[f for f in current['findings'] if digest(f) not in keys]
        return result
    if action=='experiments':
        return dict(tasks=tasks(original),runs=records(store,base),current=source_revision(g))
    if action=='run':
        key=req['key']
        params=req.get('params',{})
        if not isinstance(params,dict) or key not in {t['key'] for t in tasks(original)}:
            raise ValueError('没有识别到所选的可运行任务')
        result=run(original,key,params,current=g)
        if key.startswith(('probe/','trigger/','chain/')):
            result['stress_findings']=stress_from_cases(original,result)
            if any(f['severity']=='critical' for f in result['stress_findings']):
                result['status']='blocked'
        record(store,base,g,key,params,result)
        return summary(result)
    if action in ('result','diagnosis'):
        result=read_record(store,base,req['run'])
        if action=='diagnosis':
            return diagnosis(result,str(req.get('question','')),req.get('ai') is True)
        if 'case' in req:
            index=req['case']
            if type(index)!=int or not 0<=index<len(result.get('cases',[])):
                raise ValueError('试验索引超出范围。')
            return result['cases'][index]
        return result if req.get('full') is True else summary(result)
    raise ValueError('操作尚不可用')

def stress_from_cases(graph,result):
    from .audit import stresses
    task=result.get('task',{})
    mappings={'source_V':'source','coupled_V':'coupled','selected_V':'selected','buffer_V':'buffer',
              'ADC_V':'adc','threshold_V':'threshold','frequency_pin_V':'frequency'}
    task_nodes=task.get('probes',{})
    ground=task.get('ground')
    if not ground:
        return []
    findings=[]
    for i,c in enumerate(result.get('cases',[])):
        w=c.get('waveform',{})
        cols=w.get('columns',[])
        if not cols or cols[0]!='time_s':
            continue
        rows=w['rows']
        nets={ground:[0]*len(rows)}
        for j,column in enumerate(cols):
            n=task_nodes.get(mappings.get(column)) if task_nodes else task.get({'input_V':'input','output_V':'output'}.get(column))
            if n:
                nets[n]=[r[j] for r in rows]
        traces=dict(time=[r[0] for r in rows],nets=nets,reference=ground)
        for p in graph['parts']:
            if len(p['nets'])!=2 or not set(p['nets'])<=nets.keys():
                continue
            for f in stresses(p,traces):
                if f['code'] in ('over_limit','low_margin','reversed_polarity'):
                    f.update(case=i)
                    findings.append(f)
    return findings
