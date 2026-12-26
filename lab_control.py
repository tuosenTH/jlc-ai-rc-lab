"""Read-only project control for MCP and repeatable regression. Only named operations."""
from collections import Counter,OrderedDict
from hashlib import sha256
import json
import math
import re
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

from analysis_plan import suggestions
from passive_sections import discover,simulate
from simulation_agent import PROMPTS,example,run_agent
from run_records import write_record

ROOT=Path(__file__).resolve().parent
FORMATS={'.eprj','.eprj2','.eprj3','.epro','.epro2','.epcb2','.kicad_pcb'}
MODES={'input','output','ground','analysis','supply','supply_V','wave','bias','amplitude','hz',
       'cycles','dc_start','dc_stop','start','stop'}


def read_folder(index):
    from import_eprj3 import import_eprj3
    folder=index.parent.resolve()
    files={}
    size=0
    for f in sorted(folder.rglob('*')):
        if f.suffix.lower() not in ('.eprj3','.ecfg','.esch2','.evar') or not f.is_file():continue
        if not f.resolve().is_relative_to(folder):raise ValueError('工程侧文件超出目录')
        size+=f.stat().st_size
        if size>96<<20:raise ValueError('原理图资料超过 96 MiB')
        files[f.relative_to(folder).as_posix()]=f.read_bytes()
    fingerprint=sha256(json.dumps({k:sha256(v).hexdigest() for k,v in files.items()},sort_keys=True).encode()).hexdigest()
    doc=import_eprj3(files,batch=True)
    boards={}
    for p in sorted(folder.rglob('*.epcb2')):
        if not p.is_file() or not p.resolve().is_relative_to(folder) or p.stat().st_size>8<<20:
            continue
        if len(boards)>=8 or sum(map(len,boards.values()))+p.stat().st_size>32<<20:
            doc.setdefault('projectWarnings',[]).append('板文件总量超出可选核对范围，需单独核对。')
            break
        boards[p.relative_to(folder).as_posix()]=p.read_bytes()
    if boards:
        from designlab.board_link import board_sources
        doc['_boards']=board_sources(boards)
    return doc,fingerprint


def convert(data,suffix):
    from tools.prepare_projects import cli,CODE
    if not data.startswith(b'PK'):raise ValueError('缺少原生工程归档标记')
    with tempfile.TemporaryDirectory(prefix='rc-lab-') as d:
        f=Path(d)/('source'+suffix)
        f.write_bytes(data)
        dest=Path(d)/'converted'
        dest.mkdir()
        sid=cli('open','--headless')['sessionId']
        try:
            result=cli('invoke','--session',str(sid),'--code',CODE,'--timeout','120000',
                       '--args',json.dumps(dict(input=str(f),output=str(dest))))
            indices=list(dest.rglob('*.eprj3'))
            if result.get('bytes')!=len(data) or len(indices)!=1:raise ValueError('转换结果不完整')
            return read_folder(indices[0])[0]
        finally:
            cli('session','close','--session',str(sid))


def import_source(path):
    ext=path.suffix.lower()
    if ext=='.eprj3':return read_folder(path)
    if path.stat().st_size>64<<20:raise ValueError('单个工程文件超过 64 MiB')
    raw=path.read_bytes()
    digest=sha256(raw).hexdigest()
    if ext in ('.epro','.epro2'):obj=convert(raw,ext)
    elif ext=='.eprj2':
        from import_eprj2 import import_eprj2
        obj=import_eprj2(raw)
    elif ext=='.eprj':
        from circuit import parse_project
        obj=parse_project(raw)
    elif ext in ('.epcb2','.kicad_pcb'):
        from pcb_import import parse_pcb
        obj=parse_pcb(raw)
    else:raise ValueError('不支持此文件类型')
    return obj,digest


def compile_group(obj,group,digest):
    from import_eprj3 import select_schematic
    from editor_topology import compile_document
    from recover_models import restore_verified
    if 'pages' in obj:
        if group:obj=select_schematic(obj,group)
        board = obj.get('_boardConnectivity')
        board_sha = obj.get('_boardDigest') or digest
        obj=restore_verified(compile_document(obj,batch=True),saved=False)
        if board:
            from designlab.board_link import attach_checked
            attach_checked(obj,board,board_sha)
    return obj|dict(source_sha256=digest)


def solve(payload):
    graph=payload['graph']
    name=payload['action']
    args=payload['args']
    changes=[]
    for ref,value in args.get('values',{}).items():
        from device_params import validate_value
        matches=[p for p in graph['parts'] if p['ref']==ref]
        if len(matches)!=1 or matches[0]['kind'] not in ('R','C'):
            raise ValueError('改值仅支持唯一且已识别的 R/C 位号')
        part=matches[0]
        checked=validate_value(part,value)
        changes.append(dict(ref=ref,old=part['value'],new=checked))
        part['value']=checked
    api=None
    if args.get('provider')=='api':
        from api_settings import active
        api=active(mcp=True)
    if name=='experiment':
        from mixed_lab import operate
        mode=args['mode']
        obj=operate(mode,{k:v for k,v in args.items() if k not in ('mode','project')},graph)
        return dict(status=obj['status'],checks=[obj],blocked=[],metrics=obj['cases'][0]['metrics'],scope=obj['scope'])
    if name=='design':
        from designlab.experiments import tasks,run
        from designlab.inventory import inventory
        from designlab.audit import audit
        from designlab.api import operate
        if graph.get('pcb'):
            raise ValueError('设计验证仅接收原理图')
        action=args['action']
        if action=='firmware_timing':
            data=run(graph,action,dict(scenario=json.loads(args['scenario'])))
            keys=('instruction_count','cycle_time','elapsed_s','timeout','over_budget','watchdog','worst_events')
            return dict(status=data['status'],scope=data['scope'],
                        task=dict(revision=data['revision'],scenario_revision=data['scenario_revision'],
                                  firmware=data['firmware_evidence']),
                        metrics={k:data[k] for k in keys} | dict(gpio_edges=len(data['gpio_edges']),
                                adc_samples=len(data['adc_samples'])))
        if action=='static_loads':
            d=operate('static_plan',graph,{})
            online=bool(args.get('public_search'))
            info=operate(action,graph,dict(id=args.get('part'),mode=args.get('mode','active'),revision=d['revision'],
                                         online=online,ai=online,configured=args.get('public_search')=='configured'))
            offset=args.get('offset',0)
            return dict(status='review',task={**info,'rows':info['rows'][offset:offset+12],'total':len(info['rows'])},
                        scope='只返回耗流候选，不改变原图、场景或模型。')
        if action in ('static_plan','static_run','static_review','static_trial','static_matrix','static_profiles','static_select','static_coverage','static_supply','static_meter','static_regulation'):
            offset=args.get('offset',0)
            if action=='static_plan':
                data=operate(action,graph,{})
                return dict(status='review',task={**data,'items':data['items'][offset:offset+24],'total':len(data['items'])})
            scenario=json.loads(args.get('scenario','{}'))
            if not isinstance(scenario,dict):raise ValueError('需要静态场景对象。')
            if action=='static_coverage':
                if 'revision' in scenario and 'scenario' not in scenario:
                    scenario=dict(scenario=scenario)
                if 'mode' in args:
                    if 'mode' in scenario and scenario['mode']!=args['mode']:
                        raise ValueError('建议模式不一致，请核对场景和 mode。')
                    scenario['mode']=args['mode']
            data=operate(action,graph,scenario)
            if action=='static_regulation':
                from designlab.static_regulation import preview
                return dict(status='review',scope=data['scope'],metrics=data['counts'],static_result=data,
                            task=preview(data,offset))
            if action=='static_meter':
                return dict(status='review',scope=data['scope'],metrics=data['counts'],static_result=data,
                            task=dict(sheet=data['sheet'],origin=data['origin'],rows=data['rows'][offset:offset+12],
                                      **({'voltage_checks':data['loops']['counts']} if 'loops' in data else {})))
            if action=='static_coverage':
                return dict(status='review',scope=data['scope'],metrics=data['counts'],static_result=data,
                            task=dict(revision=data['revision'],blocked=data['blocked'],sheet=data['sheet'],mode=data['mode'],
                                      rows=data['rows'][offset:offset+6],total=len(data['rows']),offset=offset))
            if action=='static_supply':
                return dict(status='review',scope=data['scope'],metrics=data['counts'],static_result=data,
                            task=dict(revision=data['revision'],blocked=data['blocked'],rows=data['rows'][offset:offset+6]))
            if action=='static_profiles':
                return dict(status='review',scope=data['scope'],static_result=data,
                            metrics={'count':len(data['cases'])},task=dict(revision=data['revision'],
                            cases=data['cases'][offset:offset+4],targets=data['targets']))
            if action=='static_select':
                from designlab.static_select import preview
                return dict(status=data['status'],scope=data['scope'],static_result=data,**preview(data,offset))
            if action=='static_matrix':
                from designlab.static_matrix import preview
                return dict(status=data['status'],scope=data['scope'],static_result=data,**preview(data,offset))
            if action=='static_review':
                return dict(status=data['status'],scope=data['scope'],metrics=data['counts'],static_result=data,
                            task=dict(blocked=data['blocked'],findings=data['findings'][offset:offset+12],
                                      total=len(data['findings']),missing=data['missing'][offset:offset+12],
                                      arrays=data['arrays'][offset:offset+4],floating=data['floating'][:24],
                                      warnings=data['warnings'][:12]))
            if action=='static_trial':
                return dict(status=data['status'],scope=data['scope'],static_result=data,
                            metrics={k:data[k] for k in ('target_met','summary','change')},
                            task={k:{key:v for key,v in data[k].items() if key not in ('netlist','node_map')}
                                  for k in ('before','after')}|dict(added=data['added'][:12]))
            return dict(status=data['status'],scope=data['scope'],metrics=dict(rails=data['rails'],complete=data['complete'],loads=data['loads'][:24],
                power_tree=data['power_tree'],gpio=data['gpio'][:32],purposes=data['purposes'][offset:offset+24],
                conditions=data['conditions'],missing=len(data['missing'])),task=dict(alerts=data['alerts'][:12],
                missing=data['missing'][offset:offset+24],flows=data['flows'][offset:offset+24],
                arrays=data['arrays'][offset:offset+4],floating=data['floating'][:24]),static_result=data)
        if action=='overview':
            report=audit(graph)
            start=args.get('offset',0)
            return dict(status='review',scope=report['scope'],metrics=dict(coverage=report['coverage'],
                        severity=report['severity'],parts=inventory(graph)['counts']),
                        task=dict(tasks=tasks(graph)[start:start+24],findings=report['findings'][start:start+12],
                                  modules=report['groups'][start:start+12]))
        if action=='find':
            result=operate('find',graph,dict(part=args['part'],query=args.get('query',''),online=False))
            return dict(status=result['status'],task=result,scope='仅检索本机库，未绑定。')
        if action=='research':
            if args.get('public_search') not in ('configured','independent'):
                raise ValueError('用户授权后请显式选择 public_search 的 Codex 服务。本次未联网。')
            result=operate('prepare',graph,dict(part=args['part'],query=args.get('query',''),online=True,ai=True,
                           configured=args['public_search']=='configured',pin_ai=args.get('pin_table')=='public'))
            research=result.get('research',{})
            return dict(status=result['status'],task=dict(
                prepared=result.get('prepared'),error=result.get('draft_error'),state=research.get('state'),
                receipt=research.get('receipt'),gaps=result['gaps'],warnings=result['warnings'][:12],
                pin_state=result.get('pin_proof',{}).get('state'),assembly=result.get('assembly'),
                recommendations=(result['entries'][0].get('recommendations',{}) if result['entries'] else {}),
                remedies=result.get('next_steps') or result['remedies'],
                sources=[{k:s.get(k) for k in ('url','mpn','brand','located','download','corroboration')}
                         for s in research.get('sources',[])],
                candidates=[{k:e.get(k) for k in ('id','source','kind','grade','params','bound_fields','unlocated_fields','conflicts')}
                            for e in result['entries'][:10]]),
                scope='完成资料查找或局部试算，未绑定。AI 线索、原图值和默认演示须分开审核。')
        values=args.get('params',{})
        if action=='preview':
            params={k:float(v) for k,v in values.items()}
            result=operate('preview',graph,dict(part=args['part'],kind=args.get('kind'),
                      evidence=args.get('evidence'),params=params,feature=args.get('feature','')))
            d=result['draft']
            return dict(status=result['status'],task=dict(version=result['version'],refs=d['refs'],
                      mapping=d['plans'],parameters=d['params'],blocked=d['blocked'],warnings=d['warnings'],
                      accuracy=result['result'].get('accuracy'),operating=result['result'].get('operating',[])),
                      metrics=result['result']['case']['metrics'],scope='仅生成试算草稿，请用户在网页中确认版本和作用范围。')
        if action=='run':
            spec=next((t for t in tasks(graph) if t['key']==args['key']),None)
            if not spec or spec['mode'] in ('vendor','firmware','original','gd32','calibrate','cut'):
                raise ValueError('任务不可用，联网下载请从网页执行')
            if set(values)-spec['fields'].keys():
                raise ValueError('未知工况参数')
            params={k:(v if isinstance(spec['fields'][k],list) else float(v)) for k,v in values.items()}
            result=run(graph,args['key'],params)
            return dict(status=result['status'],scope=result.get('scope',[]),task=dict(key=args['key'],params=params),
                        metrics=dict(conclusions=result.get('checks',[]),probe_delta_V=result.get('probe_delta_V'),
                                     operating=result.get('operating',[]),observed=result.get('observed',{}),
                                     load_rails=result.get('load_rails',[])),
                        checks=[dict(title=result['title'],diagnosis=result['diagnosis'],status=result['status'],
                                     changes=[],cases=result.get('cases',[]))],blocked=[])
        raise ValueError('只读工具不接受该操作')
    if name=='recommend':
        if args.get('provider','codex_astra') not in ('codex_astra','api'):
            raise ValueError('请刷新 MCP 工具列表后选用 codex_astra 或 api')
        from ai_provider import choose as api_choose
        from model_reader import choose as codex_choose
        if graph.get('pcb'):raise ValueError('仅支持原理图中的无源支路')
        candidates=discover(graph)
        if not candidates:raise ValueError('没有可独立检查的无源网络')
        refs=set(re.findall(r'(?<![A-Z0-9])[RC][0-9]+(?![A-Z0-9])',args['question'].upper()))
        if refs:
            candidates=[m for m in candidates if refs.issubset({s.upper() for s in m['refs']})]
            if not candidates:
                return dict(status='needs_input',provider=dict(called=False),module=None,
                            scope='未找到同时包含指定位号的已验证拓扑，未发送 API 请求。')
        start=args.get('offset',0)
        batch=candidates[start:start+24]
        if not batch:raise ValueError('候选页为空')
        options=[f"{m['id']} {m['kind']} {' / '.join(m['refs'])} 输入 {m['input']} 输出 {m['output']}" for m in batch]
        if args.get('provider')=='api':
            answer=api_choose(args['question'],options,api)
        else:
            answer=codex_choose(args['question'],options)
        selected=answer['selected']
        pick=batch[options.index(selected)] if selected in options else None
        accepted=bool(pick and refs.issubset({s.upper() for s in pick['refs']}))
        return dict(status='proposal' if accepted else 'needs_input',question=args['question'],
                    provider=dict(called=True,options=options,accepted=accepted,**answer),
                    module=pick if accepted else None,scope='仅推荐候选，尚未运行。请核对输入、参考地和外部开路条件后调用 rc_section。')
    if name=='diagnose':
        return run_agent(dict(question=args['question'],provider=args.get('provider','codex_astra')),graph,api)
    if name=='section':
        item=next((m for m in discover(graph) if m['id']==args['module']),None)
        if item is None:raise ValueError('未找到该模块，请先检查工程')
        if set(args.get('values',{}))-set(item['refs']):
            raise ValueError('存在目标支路之外的改值')
        return simulate(item,**{k:args[k] for k in ('voltage','load_ohm','load_pf') if k in args})|dict(changes=changes)
    if name=='sweep':
        from solver import run
        if graph.get('pcb') or graph.get('issues'):raise ValueError('原理图尚有未解决问题，不能作为完整网表运行')
        if args['analysis'] not in ('tran','dc','ac'):raise ValueError('未知分析方式')
        task={k:v for k,v in args.items() if k in MODES}
        result=run(task|dict(graph=graph))
        cols=result.get('columns',['frequency_Hz','gain_dB','Vin_real','Vin_imag','Vout_real','Vout_imag'])
        return dict(status='measured',task=task,changes=changes,metrics=dict(cutoff_Hz=result.get('cutoff')),
                    waveform=dict(columns=cols,rows=result['samples']),netlist=result['netlist'],log=result['log'])
    raise ValueError('未定义的仿真操作')


class Lab:
    def __init__(self,folder,output,allow_api=False):
        self.folder=Path(folder).resolve(strict=True)
        self.output=Path(output).resolve()
        self.allow_api=allow_api
        self.projects=OrderedDict()
        self.files={}
        self.runs=OrderedDict()
        self.cache={}

    def catalog(self):
        self.files={p.relative_to(self.folder).as_posix():p for p in sorted(self.folder.rglob('*'))
                    if p.suffix.lower() in FORMATS and p.is_file() and p.resolve().is_relative_to(self.folder)}
        return dict(files=list(self.files),examples=[*PROMPTS,'regulation','network'],api_enabled=self.allow_api)

    def call(self,name,args):
        if name=='catalog':
            from chip_models import LIB
            return self.catalog()|dict(chip_models=list(LIB))
        if name=='open':
            key=args['file']
            group=args.get('group')
            if key.startswith('demo:'):
                demo=key[5:]
                if demo=='network':
                    from designlab.network_example import demo as network_example
                    graph=network_example()
                elif demo=='regulation':
                    from designlab.ldo_example import demo as ldo_example
                    graph=ldo_example()
                else:
                    graph=example(demo)
                    digest=sha256(json.dumps(graph,sort_keys=True).encode()).hexdigest()
                    graph=graph|dict(source_sha256=digest)
            else:
                if key not in self.files:self.catalog()
                if key not in self.files:raise ValueError('仅接受 catalog 返回的相对文件名')
                path=self.files[key].resolve(strict=True)
                if not path.is_relative_to(self.folder) or path.suffix.lower() not in FORMATS:
                    raise ValueError('工程超出允许范围')
                stamp=(key,path.stat().st_mtime_ns,path.stat().st_size)
                if path.suffix.lower() in ('.epro','.epro2') and stamp in self.cache:
                    obj,digest=self.cache[stamp]
                    if digest!=sha256(path.read_bytes()).hexdigest():raise ValueError('源文件已修改，请重新载入')
                else:
                    obj,digest=import_source(path)
                    self.cache={stamp:(obj,digest)}
                if 'pages' in obj and path.suffix.lower()!='.eprj2':
                    from import_eprj3 import schematic_groups
                    groups=schematic_groups(obj)
                    if not group and len(groups)>1:return dict(status='select_group',groups=groups,source_sha256=digest)
                    group=group or groups[0]['name']
                elif group:raise ValueError('该文件不需要图纸组参数')
                graph=compile_group(obj,group,digest)
            token=secrets.token_hex(8)
            self.projects[token]=(graph,group)
            if len(self.projects)>12:self.projects.popitem(last=False)
            return self.call('inspect',dict(project=token))
        if name=='waveform':
            if args['run_id'] not in self.runs:raise ValueError('仅可读取本会话运行的报告')
            doc=json.loads(self.runs[args['run_id']].read_text('utf8'))
            if 'checks' in doc:doc=doc['checks'][args.get('check',0)]['cases'][args.get('case',0)]
            if 'waveform' not in doc:raise ValueError('该工况只有直流工作点，请查看 metrics')
            wave=doc['waveform']
            start=args.get('offset',0)
            limit=args.get('limit',20)
            if not 1<=limit<=200 or start<0:raise ValueError('单次读取 1–200 行')
            return dict(columns=wave['columns'],total=len(wave['rows']),rows=wave['rows'][start:start+limit])
        if name=='experiment' and 'project' not in args:
            graph,group=None,None
        else:
            if args['project'] not in self.projects:raise ValueError('工程已失效，请重新打开')
            graph,group=self.projects[args['project']]
        if name=='inspect':
            parts=graph['parts']
            issues=graph.get('issues',[])
            errors=[e for e in graph.get('erc',[]) if e.get('severity')=='error' and e.get('code')!='unsupported-model']
            from mixed_lab import brief
            sections=[] if graph.get('pcb') else discover(graph)
            chips=brief(graph)
            offset=args.get('offset',0)
            return dict(project=args['project'],group=group,source_sha256=graph['source_sha256'],
                        parts=len(parts),kinds=dict(Counter(p['kind'] for p in parts)),
                        full_precheck='blocked' if issues else 'needs_analysis',
                        issues=len(issues),first_issues=issues[:6],wiring_errors=errors[:8],
                        warnings=[e['message'] for e in graph.get('erc',[]) if e.get('severity')=='warning'][:6],
                        module_count=len(sections),modules=sections[offset:offset+20],
                        chip_count=len(chips['modules']),chips=chips['modules'][offset:offset+20],
                        unmatched_chips=chips['unmatched'][:10],
                        plans=[] if graph.get('pcb') else suggestions(graph)[:6])
        if name=='parts':
            offset=args.get('offset',0)
            selected=[p for p in graph['parts'] if (not args.get('ref') or args['ref']==p['ref'])
                      and (not args.get('net') or args['net'] in p['nets'])]
            return dict(count=len(selected),items=[{k:p.get(k) for k in ('id','ref','kind','value','sku','nets','pin_numbers','pin_roles','unresolved')}
                for p in selected[offset:offset+30]])
        if args.get('provider')=='api' and not self.allow_api:
            raise ValueError('本会话没有启用 API，请用 rules 或 codex_astra；API 由启动参数和环境变量配置。')
        data=dict(action=name,args=args,graph=graph)
        proc=subprocess.run([sys.executable,'-B',str(ROOT/'lab_control.py'),'--worker'],
                            input=json.dumps(data).encode(),capture_output=True,timeout=425 if name=='design' and args.get('action')=='research' else 180,cwd=ROOT)
        if proc.returncode:raise ValueError('独立仿真进程异常')
        result=json.loads(proc.stdout)
        if result.get('error'):raise ValueError(result['error'])
        run=time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+secrets.token_hex(6)
        path=self.output/(run+'.json')
        result.update(run_id=run,source_sha256=(graph or {}).get('source_sha256'),group=group)
        write_record(path,result)
        self.runs[run]=path
        if len(self.runs)>128:self.runs.popitem(last=False)
        preview={k:result[k] for k in ('run_id','status','source_sha256','scope','module','metrics','conditions','changes','task','provider','review','unmatched') if k in result}
        preview['report']=str(path)
        if 'waveform' in result:
            w=result['waveform']
            preview['samples']=len(w['rows'])
            preview['columns']=w['columns']
            preview['range']=[min(row[1] for row in w['rows']),max(row[1] for row in w['rows'])]
        if 'checks' in result:
            preview['blocked']=result['blocked'][:8]
            preview['checks']=[dict(title=c['title'],status=c['status'],diagnosis=c['diagnosis'],
                                    changes=c['changes'],cases=[a['name'] for a in c['cases']]) for c in result['checks']]
        return preview


if __name__=='__main__':
    try:
        from contextlib import redirect_stdout
        with redirect_stdout(sys.stderr):
            result=solve(json.load(sys.stdin.buffer))
        print(json.dumps(result,allow_nan=False))
    except Exception as e:
        print(json.dumps(dict(error=str(e)[:500])))
