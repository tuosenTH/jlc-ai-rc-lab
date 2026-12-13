"""Reproducible application-level verification of imported originals. Never approves a project model."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys
import json
import argparse
import gzip
import csv
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from lab_control import import_source,compile_group
from import_eprj3 import schematic_groups
from designlab.audit import audit
from designlab.inventory import inventory,digest
from designlab.experiments import tasks,run,summary,stress_from_cases
from designlab.review import Store
from designlab.firmware import EXLINK_SHA
from designlab.gd32 import AXF


def compact_result(record):
    small=summary(record)
    return dict(title=record.get('title',''),status=record.get('status','blocked'),diagnosis=record.get('diagnosis',''),
          scope=record.get('scope',[]),checks=record.get('checks',[]),cases=[dict(name=x['name'],samples=x['samples'],
          metrics={k:v for k,v in x['metrics'].items() if isinstance(v,(float,int,bool,str,type(None)))}) for x in small['cases']],
          limits=record.get('stress_findings',[]))


def write_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2),'utf8')


def write_run(out,case_id,record):
    raw=json.dumps(record,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    file=out/'evidence'/(case_id+'.json.gz')
    file.parent.mkdir(parents=True,exist_ok=True)
    file.write_bytes(gzip.compress(raw,compresslevel=3,mtime=0))
    return dict(file=file.relative_to(out).as_posix(),raw_sha256=sha256(raw).hexdigest(),
                archive_sha256=sha256(file.read_bytes()).hexdigest())


def result_for(g,spec,store,out,case_id):
    key=spec['key']
    params={k:(v[0] if isinstance(v,list) else v) for k,v in spec['fields'].items()}
    if spec['mode']=='copper':
        params['return_model']='ideal_plane'
    row=dict(key=key,params=params,title=spec['title'],category=spec['category'])
    try:
        result=run(g,key,params,store=store)
        if spec['mode'] in ('chain','trigger','probe'):
            result['stress_findings']=stress_from_cases(g,result)
            if any(f['severity']=='critical' for f in result['stress_findings']):
                result['status']='blocked'
        record=dict(source=g['source_sha256'],key=key,params=params,board=g.get('board_evidence',{}).get('sha256'),
                    model_bindings=g.get('review_bindings',{}),group_id=case_id.rsplit('-',1)[0])
        result['record']=record
        row.update(compact_result(result))
        row['evidence']=write_run(out,case_id,result)
    except Exception as e:
        row.update(status='blocked',reason=str(e)[:550],cases=[],checks=[])
    return row


def evaluate(g,label,out,store,number):
    inv=inventory(g)
    details=audit(g)
    matches=details['coverage']
    ident=f'g{number:02d}'
    write_json(out/'inventory'/(ident+'.json'),dict(graph_summary=inv,audit=details,
                board_evidence=g.get('board_evidence',{}),quarantine=g.get('quarantine',{})))
    work=[item for item in tasks(g) if item['category']=='design']
    results=[]
    for j,item in enumerate(work):
        row=result_for(g,item,store,out,ident+'-'+str(j+1).zfill(2))
        results.append(row)
        print(ident,row['key'],row['status'],row.get('reason','')[:110],flush=True)
    return dict(id=ident,label=label,source=g['source_sha256'],sheet=g.get('sheet'),parts=len(g['parts']),
                nets=len(g['nets']),missing=inv['missing'],unresolved_groups=len(inv['groups']),issues=len(g.get('issues',[])),
                connectivity_gaps=len(g.get('quarantine',{}).get('lines',[])),modules=len(details['groups']),
                value_conflicts=len(details['value_conflicts']),reference_gaps=len(details['unmatched']),
                board=g.get('board_evidence',{}).get('totals'),coverage=matches,severity=details['severity'],
                full_design='blocked' if g.get('issues') else 'insufficient',
                results=results,states=dict(Counter(r['status'] for r in results)),inventory='inventory/'+ident+'.json')


def load_projects(folder,converted_only):
    if converted_only:
        paths=list(folder.rglob('*.eprj3'))+list(folder.glob('*.eprj2'))
    else:
        paths=[f for f in folder.rglob('*') if f.suffix.lower() in ('.eprj','.eprj2','.eprj3','.epro','.epro2') and f.is_file()]
    return sorted(paths,key=lambda f:str(f.relative_to(folder)))


def batch(folder,out,*,converted=False,store=None):
    out.mkdir(parents=True,exist_ok=True)
    groups=[];errors=[]
    projects=load_projects(folder,converted)
    if not projects:
        raise ValueError('目录没有支持的工程文件。')
    store=store or Store()
    for f in projects:
        name=f.relative_to(folder).as_posix()
        try:
            document,checksum=import_source(f)
            sheets=schematic_groups(document) if 'pages' in document and f.suffix.lower()!='.eprj2' else [dict(name=None)]
            for item in sheets:
                group=item['name']
                label=name+((' / '+group) if group else '')
                try:
                    g=compile_group(document,group,checksum)
                    sample=evaluate(g,label,out,store,len(groups)+1)
                    sample['source_name']=name
                    sample['group']=group
                    groups.append(sample)
                except Exception as e:
                    errors.append(dict(project=name,group=group,error=str(e)[:400]))
        except Exception as e:
            errors.append(dict(project=name,error=str(e)[:400]))
        write_json(out/'progress.json',dict(groups=groups,errors=errors))
    states=Counter(row['status'] for group in groups for row in group['results'])
    failed_names={e['project'] for e in errors}
    data=dict(created_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),projects=len(projects),
              imported=len({g['source_name'] for g in groups}-failed_names),groups=groups,errors=errors,
              parts=sum(g['parts'] for g in groups),tasks=sum(states.values()),states=dict(states),approved_models=0,
              full_design_passed=sum(g['full_design']=='pass' for g in groups),
              scope='仅选择通过局部电气拓扑匹配的试验。已运行和有判据的通过分开报告，整图未满足时保留阻断。')
    write_json(out/'report.json',data)
    with (out/'tasks.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['图纸组','任务','项目','状态','说明','证据文件','原始记录 SHA-256'])
        for g in groups:
            for row in g['results']:
                evidence=row.get('evidence',{})
                fields=[g['id'],row['key'],row['title'],row['status'],row.get('diagnosis') or row.get('reason'),evidence.get('file'),evidence.get('raw_sha256')]
                w.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v for v in fields])
    from tools.design_report import make_batch
    make_batch(out)
    print('Completed',len(groups),'groups,',data['tasks'],'local tasks,',states,'import failures',len(errors),flush=True)
    return data


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--converted',action='store_true',help='Read only converted folders and standalone EPRJ2 files.')
    args=parser.parse_args()
    data=batch(args.folder,args.out,converted=args.converted)
    if data['errors']:
        raise SystemExit(2)
