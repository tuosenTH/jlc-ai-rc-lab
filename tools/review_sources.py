"""Local evidence audit. Only catalog SKUs and public handbooks are queried on --online."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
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


def evidence_set(folder,out,online=False,workers=2):
    store=Store(out/'records')
    groups={};counts=[]
    for filename,sheet,graph in projects(folder):
        report=inventory(graph)
        counts.append(dict(file=filename,group=sheet,source=graph.get('source_sha256'),parts=len(graph['parts']),
            gap_instances=report['missing'],gap_groups=len(report['groups'])))
        for ids in report['groups']:
            p=target(graph,ids[0])
            sig=identity(p)
            key=digest(sig)
            bucket=groups.setdefault(key,dict(part=p,locations=[]))
            bucket['locations'].append(dict(file=filename,group=sheet,ids=ids,refs=[target(graph,i)['ref'] for i in ids]))
    def do(pair):
        key,record=pair
        p=record['part']
        try:
            data=store.lookup(p,online=online)
        except Exception as err:
            data=dict(status='error',message=str(err)[:250],entries=[],log=[])
        values=[x for x in data['entries'] if x.get('params') or x.get('vendor')]
        result=dict(key=key,locations=record['locations'],identity=identity(p),status=data['status'],
                    numeric_candidates=len(values),candidate_count=len(data['entries']),
                    network=any(l['state'] in ('network','restricted') for l in data['log']),report=data)
        (out/(key+'.json')).write_text(json.dumps(result,ensure_ascii=False),'utf8')
        return result
    with ThreadPoolExecutor(workers) as executor:
        results=list(executor.map(do,groups.items()))
    report=dict(projects=counts,online=online,identities=len(groups),status=dict(Counter(r['status'] for r in results)),
                with_parameters=sum(r['numeric_candidates']>0 for r in results),
                access_gaps=sum(r['network'] for r in results),approved=0,
                parts=[{k:v for k,v in r.items() if k!='report'} for r in results])
    (out/'index.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--online',action='store_true')
    a=parser.parse_args()
    report=evidence_set(a.folder,a.output,a.online)
    print({k:v for k,v in report.items() if k not in ('parts','projects')})
