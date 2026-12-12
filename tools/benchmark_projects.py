"""Benchmark real LCEDA folder projects. Source archives are never modified or redistributed."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from import_eprj3 import import_eprj3, schematic_groups, select_schematic
from editor_topology import compile_document
from recover_models import restore_verified
from simulation_agent import run_agent
from circuit import magnitude
from run_records import write_record

MANIFEST=json.loads((ROOT/'tools'/'public_projects.json').read_text('utf8'))
PDF_SHA='b6751c07a5813309be2b6bf04671a86432938e8c8bbd4b064c895b70a8720d98'


def reviewed_pdf(path):
    from manual_model import build,inspect
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=PDF_SHA:
        raise ValueError('非已复核的鲁晶 DO-35 手册版本')
    info=inspect(raw,dict(mpn='1N4148',kind='D'))
    fields={}
    for f in info['fields']:
        key=f['key']
        token={'if':'200mA','vf':'1000 mV','temp':'25°C'}[key]
        row=next(r for r in f['rows'] if r['id'].startswith('1:') and token in r['values']
                 and ('Ambient Temperature' if key=='temp' else 'Forward voltage') in r['quote'])
        fields[key]=dict(id=row['id'],value=token)
    model=build(raw,dict(mpn='1N4148',kind='D',pdf_sha256=PDF_SHA,confirmed=True,meaning='最大值',fields=fields))
    if not model['check']['passed']:raise ValueError('二极管工作点复验失败')
    return model


def count(graph):
    parts=[p for p in graph['parts'] if p['kind']!='TERMINAL']
    missing=[p for p in parts if p['kind']=='UNSUPPORTED' or p.get('unresolved') or p.get('pending_roles')]
    return len(parts),len(parts)-len(missing),dict(Counter(p['value'] or p['ref'] for p in missing))


def bind(graph,model):
    from sheet_service import matching_parts,apply_matching,batch_revision
    if model:
        for p in graph['parts']:
            if p.get('sku')=='C49318123' and p['value']=='1N4148':
                matches=matching_parts(graph,p['id'],model)
                if len(matches)>1:
                    return apply_matching(graph,p['id'],model,batch_revision(graph,matches))
    return graph,[]


def probe(graph):
    """An explicitly isolated two-terminal parallel RC, never an entire-board success."""
    from solver import solve_deck
    import math
    for r in graph['parts']:
        if r['kind']!='R' or r.get('unresolved') or len(set(r['nets']))!=2:continue
        for c in graph['parts']:
            if c['kind']!='C' or c.get('unresolved') or set(c['nets'])!=set(r['nets']):continue
            rv,cv=magnitude(r['value'],'R'),magnitude(c['value'],'C')
            tau=rv*cv
            if not 1e-11<tau<100:continue
            deck=['Isolated RC discharge',f'R1 x 0 {rv:.14g}',f'C1 x 0 {cv:.14g} IC=1',
                  f'.tran {tau/200:.14g} {4*tau:.14g} 0 {tau/200:.14g} uic','.end']
            raw,_=solve_deck(deck,['time','x'])
            points=[[t.real,v.real] for t,v in zip(raw['time'],raw['x'])]
            error=max(abs(v-math.exp(-t/tau)) for t,v in points)
            if not math.isfinite(error) or error>.001 or points[-1][0]<3.99*tau:
                raise ValueError('RC 独立支路放电不符合解析解')
            return dict(refs=[r['ref'],c['ref']],nets=r['nets'],tau_s=tau,max_error_V=error,
                        scope='仅取原图并联 RC，初始 1 V，脱离所有外部支路。',netlist=deck,samples=points)


def evaluate(g,model):
    size,native,missing=count(g)
    row=dict(parts=size,native=native,covered=native,missing=missing,applied=[],solved=False,
             electrical_issues=len(g['issues']),warnings=sum(e['severity']=='warning' for e in g.get('erc',[])))
    try:
        g,refs=bind(g,model)
        row.update(applied=refs,covered=count(g)[1],remaining=len(g['issues']))
        if g['issues']:
            row['reason']=' / '.join(g['issues'][:2])
            row['local_rc']=probe(g)
            return row
        from analysis_plan import suggestions
        plans=suggestions(g)
        if not plans:
            row['reason']='无可自动确定的工况'
            return row
        # Full imported netlist only. Never replace unsupported ICs or omit branches.
        kind=plans[0]['kind']
        if kind=='matrix':
            key=plans[0]['keys'][0]['ref']
            question=f'检查按键 {key}，扫描电压 3.3 V，下拉电阻 10 kΩ，触点间隔 1.5 ms。'
        elif kind in ('rectifier','bjt','opamp','mos'):
            question={'rectifier':'检查二极管整流','bjt':'检查共射放大器','opamp':'检查运放','mos':'检查 MOS'}[kind]+'，供电 5 V'
        elif kind=='filter' and size==2:
            question='检查 RC 低通'
        else:
            row['reason']='无已定义的整图工况'
            row['local_rc']=probe(g)
            return row
        results=run_agent(dict(question=question),g)
        checks=results['checks']
        row['solved']=results['status']=='completed' and bool(checks) and all(
            c['cases'] and all(a.get('netlist') and a.get('waveform',{}).get('rows') for a in c['cases'])
            for c in checks)
        row['reason']=' / '.join(results['blocked']+results['unmatched']+[c['diagnosis'] for c in checks])[:450]
        row['report']=results
    except Exception as exc:
        row['reason']=str(exc)[:360]
    return row


def project(folder,pdf):
    indices=list(folder.rglob('*.eprj3'))
    if len(indices)!=1:raise ValueError('目录需要恰好一个 .eprj3')
    root=indices[0].parent
    files={}
    size=0
    for f in sorted(root.rglob('*')):
        if f.is_file() and f.suffix.lower() in ('.ecfg','.esch2','.eprj3','.evar'):
            size+=f.stat().st_size
            if size>96*1024*1024:
                raise ValueError('原理图资料总大小超过 96 MiB')
            files[f.relative_to(root).as_posix()]=f.read_bytes()
    digest=sha256(json.dumps({k:sha256(v).hexdigest() for k,v in files.items()},sort_keys=True).encode()).hexdigest()
    doc=import_eprj3(files,batch=True)
    rows=[]
    model=reviewed_pdf(pdf) if pdf else None
    for group in schematic_groups(doc):
        try:
            g=restore_verified(compile_document(select_schematic(doc,group['name']),batch=True),saved=False)
            g['source_sha256']=digest
            rows.append(dict(group=group['name'],compiled=True,**evaluate(g,model)))
        except Exception as exc:
            rows.append(dict(group=group['name'],compiled=False,solved=False,reason=str(exc)[:360]))
    return dict(fingerprint=digest,groups=rows,imported=bool(rows) and all(r['compiled'] for r in rows),
                any_solved=any(r['solved'] for r in rows),all_solved=bool(rows) and all(r['solved'] for r in rows))


def totals(results):
    groups=[g for r in results for g in r.get('groups',[]) if g['compiled']]
    return dict(projects=len(results),imported=sum(bool(r.get('imported')) for r in results),
                any_solved=sum(bool(r.get('any_solved')) for r in results),
                all_solved=sum(bool(r.get('all_solved')) for r in results),
                groups=len(groups),solved_groups=sum(g['solved'] for g in groups),
                isolated_rc=sum(bool(g.get('local_rc')) for g in groups),
                **{k:sum(g[k] for g in groups) for k in ('native','covered','parts')})


def publish(out,results):
    summary={key:totals([r for r in results if r['group']==key]) for key in sorted({r['group'] for r in results})}
    evidence=None
    if any(g.get('applied') for r in results for g in r.get('groups',[])):
        evidence=dict(mpn='1N4148',sku='C49318123',pdf_sha256=PDF_SHA,page=1,temperature_C=25,
                      If_A=.2,Vf_limit_V=1,method='按正向压降单点拟合，N=1.3，未绑定动态台架参数')
    write_record(out/'batch.json',dict(summary=summary,projects=results,manual_evidence=evidence))
    table=[['工程','图纸组','导入','元件','原生覆盖','补模后','整图求解','独立 RC','结论或阻断原因']]
    sources=[]
    for r in results:
        if r.get('url'):sources.append(f'<a href="{escape(r["url"])}">{escape(r["name"])}</a>')
        for g in r.get('groups') or [dict(reason=r.get('error','没有图纸组'))]:
            table.append([r['name'],g.get('group','—'),'成功' if g.get('compiled') else '失败',
              *[str(g.get(k,'—')) for k in ('parts','native','covered')],
              '通过' if g.get('solved') else '未通过','通过' if g.get('local_rc') else '—',g.get('reason','')])
    with (out/'batch.csv').open('w',encoding='utf-8-sig',newline='') as fp:
        writer=csv.writer(fp)
        for row in table:
            writer.writerow(["'"+v if v.lstrip().startswith(('=','+','-','@')) else v for v in row])
    html=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>真实工程批测</title>',
          '<style>body{font:15px/1.7 system-ui;color:#163257;margin:4%}td,th{padding:9px;border-bottom:1px solid #cbd8e8}th{background:#e9f2ff;white-space:nowrap}a{color:#1959bb}table{border-collapse:collapse}</style>',
          '<h1>RC Lab · 嘉立创原理图批测</h1>']
    def ratio(a,b):return f'{a}/{b}（{a/b:.1%}）' if b else '无样本'
    for k,s in summary.items():
        label={'hardware':'公开硬件','format':'格式样本','local':'本地工程'}[k]
        html.append(f"<h2>{label}</h2><p>导入 {ratio(s['imported'],s['projects'])}　原生模型覆盖 {ratio(s['native'],s['parts'])}　补模后 {ratio(s['covered'],s['parts'])}　全部图纸组有求解结果的工程 {ratio(s['all_solved'],s['projects'])}　有求解结果的图纸组 {ratio(s['solved_groups'],s['groups'])}</p>")
    if evidence:
        html.append('<p>补模使用鲁晶 1N4148 在 25 °C、200 mA 下 1 V 的手册列值进行单点拟合，未验证实际按键电流下的压降。FATAR 每组仅激励 SW1，其余按键松开。</p>')
    html.append('<p>按转换后的工程目录计数。覆盖率按已编译组的元件实例计，不含无源端子。整图求解只验证所列激励下得到波形。独立 RC 不计入整图成功。空图纸组也不会计为求解通过。</p><table>')
    for i,row in enumerate(table):
        tag='th' if not i else 'td'
        html.append('<tr>'+''.join(f'<{tag}>{escape(v)}</{tag}>' for v in row)+'</tr>')
    html.append('</table><p>原始文件　'+' · '.join(sources)+'</p></html>')
    (out/'batch.html').write_text(''.join(html),'utf8')
    print(json.dumps(summary,ensure_ascii=False))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('folder',type=Path)
    ap.add_argument('--out',required=True,type=Path)
    ap.add_argument('--public',action='store_true',help='use manifest and verify hashes of local archives')
    ap.add_argument('--pdf',type=Path,help='Optional previously reviewed 1N4148 manual for C49318123')
    ap.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=ap.parse_args()
    if args.worker:
        try:result=project(args.folder,args.pdf)
        except Exception as exc:result=dict(error=str(exc)[:400])
        print(json.dumps(result,allow_nan=False))
        return
    if args.pdf:reviewed_pdf(args.pdf)
    args.out.mkdir(parents=True,exist_ok=True)
    items=MANIFEST if args.public else [dict(name=str(p.parent.relative_to(args.folder)),group='local')
                                       for p in sorted(args.folder.rglob('*.eprj3'))]
    if not items:raise ValueError('未发现 .eprj3 文件夹工程')
    results=[]
    for item in items:
        folder=args.folder/item['name']
        try:
            if args.public:
                if sha256((args.folder.parent/item['file']).read_bytes()).hexdigest()!=item['sha256']:
                    raise ValueError('源文件版本与公开清单不符')
            cmd=[sys.executable,'-B',__file__,str(folder),'--out',str(args.out),'--worker']
            if args.pdf:cmd.extend(['--pdf',str(args.pdf)])
            proc=subprocess.run(cmd,capture_output=True,timeout=100,check=True)
            data=json.loads(proc.stdout)
        except Exception as exc:data=dict(error=str(exc)[:400])
        results.append(item|data)
        print(item['name'],data.get('error') or [g['solved'] for g in data['groups']],flush=True)
    publish(args.out,results)


if __name__=='__main__':main()
