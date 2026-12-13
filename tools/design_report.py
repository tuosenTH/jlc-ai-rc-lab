"""Render a portable HTML report and SVG previews from recorded runs."""
from pathlib import Path
import argparse
import gzip
from hashlib import sha256
import html
import json
import math

HERE=Path(__file__).resolve().parent


def esc(value):
    return html.escape(str(value or ''),quote=True)


def pack(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')


def load(path):
    return json.loads(path.read_text('utf8'))


def evidence(folder,item):
    link=item['evidence']
    file=(folder/link['file']).resolve()
    if not file.is_relative_to(folder.resolve()):
        raise ValueError('报告引用超出本地证据目录')
    raw=gzip.decompress(file.read_bytes())
    if sha256(raw).hexdigest()!=link['raw_sha256']:
        raise ValueError('原始记录与摘要不一致')
    return json.loads(raw)


def thin(rows,limit=750):
    if len(rows)<=limit:
        return rows
    size=max(1,math.ceil(len(rows)/(limit//4)))
    data=[]
    for k in range(0,len(rows),size):
        subset=rows[k:k+size]
        indices={0,len(subset)-1}
        for j in range(1,min(9,len(subset[0]))):
            indices.update([min(range(len(subset)),key=lambda i:subset[i][j]),max(range(len(subset)),key=lambda i:subset[i][j])])
        data.extend(subset[i] for i in sorted(indices))
    return data


def charts(report,group,root):
    data=[]
    for item in group['results']:
        if not item.get('evidence'):
            data.append(dict(key=item['key'],title=item['title'],diagnosis=item.get('reason','无有效记录'),
                status='blocked',scope=['该项未生成有效的波形或网表。'],checks=[],cases=[],link=None,sha=None))
            continue
        raw=evidence(root,item)
        cases=[]
        for index,c in enumerate(raw.get('cases',[]),1):
            w=c.get('waveform')
            sample=None
            if w and w.get('rows'):
                cols=w['columns']
                rows=thin(w['rows'],550)
                sample=dict(columns=cols,rows=[[float(f'{v:.9g}') for v in r] for r in rows],total=len(w['rows']))
            cases.append(dict(title=c.get('name') or f'工况 {index}',wave=sample,metrics={k:v for k,v in c.get('metrics',{}).items()
                        if isinstance(v,(int,float,bool,str,type(None)))},netlist=c.get('netlist','')[:10000]))
        data.append(dict(key=item['key'],title=item['title'],diagnosis=item.get('diagnosis',''),status=item['status'],
                 scope=item['scope'],checks=[dict(name=x.get('name'),status=x.get('status') or ('pass' if x.get('passed') else 'fail' if 'passed' in x else 'measured'),
                    detail=x.get('detail') or (f"{x['observed']:.7g} {x.get('unit','')}" if 'observed' in x else str(x.get('max_difference_V',''))))
                     for x in item.get('checks',[])],cases=cases,link=item['evidence']['file'],sha=item['evidence']['raw_sha256']))
    return data


def make_batch(root,filename='查看波形.html'):
    record=load(root/'report.json')
    groups=[]
    for g in record['groups']:
        proof=load(root/g['inventory'])
        groups.append(dict(id=g['id'],name=g['group'] if g['group'] and not g['group'].startswith('Schematic') else g['sheet'],
          parts=g['parts'],summary=g['coverage'],modules=g['modules'],missing=g['missing'],issues=g['issues'],
          full=g['full_design'],inventory=g['inventory'],quarantine=g['connectivity_gaps'],board=g['board'],
          modules_detail=proof['audit']['groups'],conflicts=proof['audit']['value_conflicts'],
          erc=[v for v in proof['audit']['findings'] if v['severity'] in ('critical','high','info')],
          items=charts(record,g,root)))
    doc=(HERE/'batch_view.html').read_text('utf8')
    head=dict(imported=record['imported'],total=record['projects'],parts=record['parts'],tasks=record['tasks'],
              states=record['states'],groups=groups,errors=record['errors'],full=record['full_design_passed'])
    rendered=doc.replace('/*EVIDENCE*/null',pack(head))
    (root/filename).write_text(rendered,'utf8')
    return head


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder',type=Path)
    args=p.parse_args()
    summary=make_batch(args.folder)
    print(len(summary['groups']),summary['tasks'],'离线图纸组与试算记录')
