"""Export the local review queue as a portable, offline-first report and separate editable draft files."""
import argparse
import base64
import gzip
import csv
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from designlab.templates import TYPES
from designlab.research import engineering


def write_csv(path,headers,rows):
    def cell(v):
        # Prevent spreadsheet formula interpretation of imported free-text fields.
        return "'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(headers)
        for row in rows:
            writer.writerow([cell(v) for v in row])


def classify(r):
    if r['numeric_candidates']:
        return '有来源候选'
    if r['grade']=='schematic':
        return '仅原图标称'
    if r['suggestions']:
        return '仅待核线索'
    if r['grade']=='default':
        return '仅默认演示'
    return '未生成'


def brief_name(loc):
    group=(loc.get('group') or '').strip()
    return ' · '.join(filter(None,[loc['file'],group]))


def checked_read(folder,row):
    if not re.fullmatch('[0-9a-f]{64}',row['key']):
        raise ValueError('身份摘要无效。')
    data=json.loads((folder/(row['key']+'.json')).read_text('utf8'))
    if data['identity']!=row['identity'] or data['version']!=row['version'] or data['key']!=row['key']:
        raise ValueError('清单与草稿不符。')
    return data


def create(folder,out,baseline=None):
    index=json.loads((folder/'index.json').read_text('utf8'))
    prior={}
    if baseline:
        old=json.loads(baseline.read_text('utf-8-sig'))
        prior={r['key']:bool(r['numeric_candidates']) for r in old['parts']}
        if ({x['key'] for x in index['parts']}!=set(prior) or
                sorted((x['source'],str(x['group'])) for x in index['projects'])!=
                sorted((x['source'],str(x['group'])) for x in old['projects'])):
            raise ValueError('基线的工程摘要、图纸组或器件身份不同，不能直接比较。')
    out.mkdir(parents=True,exist_ok=True)
    drafts=out/'草稿与试算';drafts.mkdir(exist_ok=True)
    detail=[]
    for i,row in enumerate(index['parts'],1):
        result=checked_read(folder,row)
        report=result['report']
        item=result.get('draft') or {}
        draft=item.get('draft') or {}
        entry=item.get('entry') or {}
        tr=item.get('result') or {}
        model=draft.get('model') or {}
        c=tr.get('case') or {}
        ident=row['identity']
        name=f"{i:03d}"+'-'+row['key'][:8]
        link=name+'.json'
        if model.get('vendor'):
            raise ValueError('包含厂商原件的记录不可导出为自建草稿。')
        (drafts/link).write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=1),'utf8')
        lib=fixture=None
        if model.get('lib'):
            lib=name+'.lib'
            header=['* RC Lab / UNAPPROVED DRAFT / isolated fixture only','* Grade: '+row['grade'],
                '* Review version: '+row['version'],'* Model: '+str(row['kind'])+' / see companion JSON for assumptions and limits.']
            (drafts/lib).write_text('\n'.join(header+model['lib'])+'\n','ascii')
            if c.get('netlist'):
                fixture=name+'.cir'
                (drafts/fixture).write_text(c['netlist'].rstrip()+'\n','ascii')
        research=report.get('research',{})
        sources=[]
        for src in research.get('sources',[]):
            facts=[]
            for f in src.get('facts',[]):
                point=f.get('location') or {}
                facts.append(dict(key=f.get('key'),token=f.get('token'),column=f.get('column'),condition=f.get('condition'),
                     page=point.get('page'),line=point.get('line'),rejected=f.get('rejected'),
                     corrected=f.get('corrected_from'),table=bool(f.get('table_column')),
                     other=(f.get('corroboration') or {}).get('url')))
            sources.append(dict(url=src['url'],name=src.get('mpn'),brand=src.get('brand'),facts=facts,
                    access=src.get('download'),detail=src.get('detail'),identity=bool(src.get('identity_hit'))))
        checks=[{k:v for k,v in x.items() if k not in ('netlist','log')} for x in tr.get('checks',[])]
        params=[]
        spec=TYPES.get(row['kind'],{})
        for k,val in draft.get('params',{}).items():
            field=spec.get('fields',{}).get(k,{})
            params.append(dict(key=k,label=field.get('label',k),v=engineering(val,field.get('unit','')),
                source=draft['sources'][k],bound=k in entry.get('bound_fields',[])))
        labels={}
        for loc in row['locations']:
            labels.setdefault(brief_name(loc),[]).extend(loc['refs'])
        item=dict(n=i,key=row['key'],mpn=ident['mpn'] or '未注明',sku=ident['sku'],brand=ident['manufacturer'],
            package=ident['package'],pins=ident['pins'],locations=labels,kind=spec.get('title',''),group=classify(row),
            added=bool(prior and not prior[row['key']] and row['numeric_candidates']),
            file=link,lib=lib,fixture=fixture,state=row['draft_status'],grade=row['grade'],version=row['version'],
            passed=row['passed'],blocked=row['blocked'],warnings=draft.get('warnings',[]),scope=model.get('scope',''),
            source=entry.get('source',''),source_url=entry.get('url',''),conditions=entry.get('conditions'),
            params=params,checks=checks,curve=c.get('waveform'),metrics=c.get('metrics'),
            notes=report.get('gaps',[]),error=row.get('error',''),next=report.get('next_steps') or [],
            research=research.get('state'),actions=row.get('web_actions',0),sources=sources,
            search_model=research.get('receipt',{}).get('requested_model'),more=research.get('alternate') is not None,
            reread=research.get('reread') is not None,scan=report.get('scanned',{}).get('warning'),
            ids=entry.get('identity_hit'),signal=report.get('impact'),product=report.get('catalog_product'),
            conflicts=report.get('warnings',[]),feedback=entry.get('feedback'),program=entry.get('programming'),
            shunt=entry.get('shunt_network'),rail_notes=entry.get('rail_notes'),comments=tr.get('qualification'))
        # Browser file:// policies vary. Embed the exact bytes as an offline download, keeping sidecars too.
        item['files']={filename:base64.b64encode(gzip.compress((drafts/filename).read_bytes(),mtime=0)).decode('ascii')
                       for filename in (link,lib,fixture) if filename}
        circuit=tr.get('circuit')
        pin_plan=next(iter(draft.get('plans',{}).values()),{})
        item.update(accuracy=tr.get('accuracy'),operating=tr.get('operating',[]),assembly=entry.get('assembly'),network=entry.get('network'),audit=pin_plan.get('audit'),
             pin_proof=report.get('pin_proof'),suggestions=entry.get('recommendations',{}),
             circuit=({k:val for k,val in circuit.items() if k not in ('log','netlist')} if circuit else None))
        if circuit:
            filename=name+'-local.cir'
            item['slice_file']=filename
            content=(circuit['netlist'].rstrip()+'\n').encode('ascii')
            (drafts/filename).write_bytes(content)
            item['files'][filename]=base64.b64encode(gzip.compress(content,mtime=0)).decode('ascii')
        detail.append(item)
    data=dict(rows=detail,baseline=sum(prior.values()) if prior else None,
          summary={k:v for k,v in index.items() if k!='parts'})
    payload=json.dumps(data,ensure_ascii=False,separators=(',',':'),allow_nan=False).replace('<',r'\u003c')
    template=Path(__file__).with_name('research_report.html').read_text('utf8')
    (out/'器件审核与波形.html').write_text(template.replace('/*LOCAL_DATA*/',payload),'utf8')
    levels={'deviation':'存在偏差','incomplete':'工况未验证完整','reference':'仅典型值对照','self_check':'仅模型自检',
            'checked_points':'通过所列独立点','solver_only':'仅求解完成'}
    headers=['序号','完整型号或原图值','厂商','公开料号','封装','工程与位号','覆盖分层','较基线新增来源','主草稿类别','选用来源','模型复核结论',
             '可进入本人审核','参数与出处','仍需核对','后续操作','查询回执中的网页操作数','资料链接','版本摘要','记录文件']
    write_csv(out/'逐组核对.csv',headers,([v['n'],v['mpn'],v['brand'],v['sku'],v['package'],
       ' / '.join(label+' '+'、'.join(refs) for label,refs in v['locations'].items()),v['group'],'是' if v['added'] else '',
       v['kind'],v['source'],levels.get((v.get('accuracy') or {}).get('status'),'历史试算未分级' if v['version'] else '未生成'),
       '是' if v['state']=='awaiting_review' else '否',
       ' / '.join(x['label']+' '+x['v']+'（'+x['source']+'）' for x in v['params']),
       ' / '.join(v['blocked']+v['notes']+([v['error']] if v['error'] else [])),' / '.join(v['next']),v['actions'],
       ' / '.join(dict.fromkeys([x['url'] for x in v['sources']]+([v['source_url']] if v['source_url'] else []))),
       v['version'],'草稿与试算/'+v['file']] for v in detail))
    if any(v.get('accuracy') for v in detail):
        write_csv(out/'精度与工作条件.csv',['序号','型号','模型复核','项目','观测值','单位','判定','说明','来源'],
            ([v['n'],v['mpn'],(v.get('accuracy') or {}).get('status'),c.get('name'),c.get('observed'),c.get('unit'),
              '未验证' if c.get('unavailable') else '典型值对照' if c.get('reference_only') else '通过' if c.get('passed') else '偏差',
              c.get('note',''),(c.get('criteria') or {}).get('source','')] for v in detail for c in v['checks']))
        write_csv(out/'原图支路工况提示.csv',['序号','型号','位号','级别','现象','建议','采样区间','单位','来源'],
            ([v['n'],v['mpn'],'、'.join(w['refs']),w['severity'],w['reason'],w['fix'],str(w.get('windows','')),
              w.get('axis_unit',''),w.get('source','')] for v in detail for w in v['operating']))
    if index.get('pin_ai'):
        write_csv(out/'引脚核对.csv',['序号','型号','脚号','符号名','原图网络','板上网络','留空','手册名','手册页','行号','核对结果','手册来源'],
            ([v['n'],v['mpn'],pin['number'],pin['symbol'],pin['net'],pin['board'],pin['no_wire'],
              (pin.get('manual') or {}).get('name'),(pin.get('manual') or {}).get('page'),(pin.get('manual') or {}).get('line'),
              pin['state'],(v.get('pin_proof') or {}).get('url')] for v in detail for pin in (v.get('audit') or {}).get('rows',[])))
        write_csv(out/'参数推荐与工况.csv',['序号','型号','字段','候选值','来源','建议','依据','工况','与当前供电的差异','手册页','链接'],
            ([v['n'],v['mpn'],item['label'],option['display'],option['source'],item['mode'] if i==0 else '其他候选',
               ' / '.join(option['reason']),option['condition'],option.get('application_gap'),option.get('page'),option.get('url')]
             for v in detail for item in v['suggestions'].values() for i,option in enumerate(item['choices'])))
    if index.get('instance_summary'):
        every=json.loads((folder/'instances.json').read_text('utf8'))
        refs={r['key']:r for r in detail}
        write_csv(out/'逐位号试算.csv',['序号','工程','图纸组','位号','型号','主草稿类型','求解及检查','审核状态','说明','版本','实例 ID'],
             ([refs[x['key']]['n'],x['file'],x.get('group') or '',x['ref'],refs[x['key']]['mpn'],x['grade'],
               '有偏差' if x['version'] and not x['passed'] else '待补工况' if (refs[x['key']].get('accuracy') or {}).get('status')=='incomplete' else '已求解' if x['passed'] else '未运行',{'blocked':'需核对','awaiting_review':'可送审'}.get(x.get('status'),'未生成'),
               x.get('error') or '',x.get('version'),x['part']] for x in sorted(every,key=lambda r:(refs[r['key']]['n'],r['ref']))))
    return data['summary']


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--baseline',type=Path)
    args=parser.parse_args()
    print(create(args.folder,args.output,args.baseline))
