"""Evidence audit. --online --ai requests live public sources, creates human-review drafts, never approves."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from designlab.review import Store
from designlab.inventory import inventory,target,identity,digest
from lab_control import import_source,compile_group
from import_eprj3 import schematic_groups


def projects(folder):
    indices=sorted(folder.rglob('*.eprj3'))+sorted(folder.glob('*.eprj2'))
    for f in indices:
        obj,checksum=import_source(f)
        groups=schematic_groups(obj) if f.suffix.lower()=='.eprj3' else [{'name':None}]
        for group in groups:
            graph=compile_group(obj,group['name'],checksum)
            yield f.stem,group['name'],graph


def evidence_set(folder,out,online=False,workers=2,*,ai=False,configured=False,prepare=False,records=None,instances=False,pin_ai=False):
    if pin_ai and not ai:
        raise ValueError('手册脚表复读需明确指定 --online --ai --pin-ai。')
    if ai and not online:
        raise ValueError('AI 联网补模需明确指定 --online --ai。')
    if not 1<=workers<=4:
        raise ValueError('并行进程数须为 1 至 4。')
    prepare=bool(prepare or ai or instances)
    records=records or out/'records'
    out.mkdir(parents=True,exist_ok=True)
    Store(records)
    groups={};counts=[];by_project={}
    for filename,sheet,graph in projects(folder):
        if instances:
            by_project[filename,sheet]=graph
        report=inventory(graph)
        counts.append(dict(file=filename,group=sheet,source=graph.get('source_sha256'),parts=len(graph['parts']),
            gap_instances=report['missing'],gap_groups=len(report['groups'])))
        for ids in report['groups']:
            p=target(graph,ids[0])
            sig=identity(p)
            key=digest(sig)
            bucket=groups.setdefault(key,dict(part=p,graph=graph if prepare else None,locations=[]))
            bucket['locations'].append(dict(file=filename,group=sheet,ids=ids,refs=[target(graph,i)['ref'] for i in ids]))
    if not counts:
        raise ValueError('未找到可读取的 .eprj2 或 .eprj3 工程，请核对目录与配套文件。')
    jobs=[(key,record,out,records,online,ai,configured,prepare,pin_ai) for key,record in groups.items()]
    # ngspice and PDF engines have process-wide native state. One solver at a time per worker.
    with ProcessPoolExecutor(workers) as executor:
        results=list(executor.map(audit_one,jobs))
    report=dict(projects=counts,online=online,ai=ai,prepare=prepare,pin_ai=pin_ai,identities=len(groups),status=dict(Counter(r['status'] for r in results)),
                package_drafts=sum(r['assembled'] for r in results),
                pin_rows=sum(r['pin_matches'] for r in results),
                pin_readers=sum(r['pin_reader'] for r in results),
                public_searches=sum(r['web_actions']>0 for r in results),
                research_state=dict(Counter(r['research_state'] for r in results)),
                evidence=dict(Counter(r['grade'] for r in results)),
                prepared=sum(bool(r['version']) for r in results),passed=sum(r['passed'] for r in results),
                awaiting_review=sum(r['draft_status']=='awaiting_review' for r in results),
                with_original_text=sum(r['located'] for r in results),
                with_suggestions=sum(r['suggestions']>0 for r in results),
                with_parameters=sum(r['numeric_candidates']>0 for r in results),
                access_gaps=sum(r['network'] for r in results),approved=0,
                parts=results)
    if instances:
        # Re-run every physical context, including repeated identities and other sheets. Reuse only search evidence.
        jobs=[]
        for row in results:
            lookup={(row['locations'][0]['file'],row['locations'][0]['group'],row['locations'][0]['ids'][0])}
            for loc in row['locations']:
                graph=by_project[loc['file'],loc['group']]
                for pid in loc['ids']:
                    if (loc['file'],loc['group'],pid) not in lookup:
                        jobs.append((row['key'],loc['file'],loc['group'],graph,pid,records,online,configured,ai,pin_ai))
        every=[dict(key=r['key'],file=r['locations'][0]['file'],group=r['locations'][0]['group'],part=r['locations'][0]['ids'][0],
                    ref=r['locations'][0]['refs'][0],version=r['version'],passed=r['passed'],status=r['draft_status'],grade=r['grade'],
                    error=r.get('error')) for r in results]
        if jobs:
            with ProcessPoolExecutor(workers) as executor:
                every.extend(executor.map(audit_instance,jobs))
        assert len(every)==sum(c['gap_instances'] for c in counts)
        report['instance_summary']=dict(total=len(every),prepared=sum(bool(r['version']) for r in every),
              passed=sum(r['passed'] for r in every),awaiting_review=sum(r['status']=='awaiting_review' for r in every),
              grades=dict(Counter(r['grade'] for r in every)),approved=0)
        (out/'instances.json').write_text(json.dumps(every,ensure_ascii=False,indent=2),'utf8')
    (out/'index.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
    return report


def audit_instance(job):
    from designlab.api import operate
    key,filename,sheet,graph,pid,records,online,configured,ai,pin_ai=job
    store=Store(records)
    part=target(graph,pid)
    if digest(identity(part))!=key:
        raise ValueError('重新定位后器件身份发生了变化。')
    try:
        data=operate('prepare',graph,dict(part=pid,online=online,ai=ai,configured=configured,pin_ai=pin_ai),store)
        prep=data.get('prepared') or {}
        if prep:
            draft=store.get('version',prep['version'])
            if draft['ids']!=[pid] or part['ref'] not in draft['refs']:
                raise ValueError('副本中的作用范围不正确。')
        error=data.get('draft_error')
    except Exception as exc:
        error=str(exc)[:250]
        prep={}
    return dict(key=key,file=filename,group=sheet,part=pid,ref=part['ref'],version=prep.get('version'),
                passed=bool(prep.get('passed')),status=prep.get('status'),grade=prep.get('grade','none'),error=error)


def audit_one(job):
    from designlab.api import operate
    key,record,out,records,online,ai,configured,prepare,*extra=job
    pin_ai=bool(extra and extra[0])
    store=Store(records)
    p=record['part']
    draft=None
    try:
        if prepare:
            graph=record['graph']
            data=operate('prepare',graph,dict(part=p['id'],online=online,ai=ai,configured=configured,pin_ai=pin_ai),store)
            if data.get('prepared'):
                draft=store.inspect(graph,data['prepared']['version'])
                if draft['draft']['ids']!=[p['id']] or draft['draft']['identity']!=identity(p):
                    raise ValueError('试算版本与目标实例不符。')
        else:
            data=store.lookup(p,online=online)
    except Exception as err:
        data=dict(status='error',message=str(err)[:250],entries=[],log=[])
        draft=None
    values=[x for x in data['entries'] if x.get('params') or x.get('vendor')]
    # Comparable with the earlier supplier/family count. Exclude raw AI suggestions, design values and defaults.
    sourced=[x for x in values if x.get('grade') not in ('ai_lead','ai_partial','schematic','default')]
    prep=data.get('prepared') or {}
    research=data.get('research') or {}
    result=dict(key=key,locations=record['locations'],identity=identity(p),status=data['status'],
                numeric_candidates=len(sourced),suggestions=len(values),candidate_count=len(data['entries']),
                network=any(l['state'] in ('network','restricted') for l in data['log']),
                research_state=research.get('state','off'),
                web_actions=sum(stage.get('receipt',{}).get('searches',0) for stage in (research,research.get('alternate',{}))),
                located=any(e.get('confirmed_fields') for e in values),
                assembled=bool(prep.get('assembled')),pin_matches=prep.get('pins',0),
                pin_reader=bool(data.get('pin_proof',{}).get('receipt')),
                version=prep.get('version'),grade=prep.get('grade','none'),draft_status=prep.get('status'),
                passed=bool(prep.get('passed')),samples=prep.get('samples'),kind=prep.get('kind'),
                blocked=prep.get('blocked',[]),error=data.get('message') or data.get('draft_error'))
    (out/(key+'.json')).write_text(json.dumps(result|dict(report=data,draft=draft),ensure_ascii=False,allow_nan=False),'utf8')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--online',action='store_true')
    parser.add_argument('--pin-ai',action='store_true',help='额外读取最多 108 行公开手册，提取封装脚表和功能模块')
    parser.add_argument('--ai',action='store_true',help='查找公开资料并试算，可能使用 Codex 额度')
    parser.add_argument('--configured',action='store_true',help='使用本机已配置的 Codex 提供方')
    parser.add_argument('--prepare',action='store_true',help='独立试算候选，不审批')
    parser.add_argument('--instances',action='store_true',help='按全部位号重新核对端口、外围参数和试算结果')
    parser.add_argument('--workers',type=int,default=2)
    parser.add_argument('--records',type=Path,help='独立试验记录目录，默认位于输出目录内')
    a=parser.parse_args()
    report=evidence_set(a.folder,a.output,a.online,a.workers,ai=a.ai,configured=a.configured,prepare=a.prepare,records=a.records,instances=a.instances,pin_ai=a.pin_ai)
    print({k:v for k,v in report.items() if k not in ('parts','projects')})
