"""Run every opened default template, 170 shop fixtures and stock subfamily coverage without user approval."""
import csv
import json
from pathlib import Path
import argparse
import sys
from collections import Counter

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from designlab.templates import TYPES,trial,parameters
from designlab.qualification import qualify
from designlab.evidence import source_entry
from sheet_service import snapshots
from sheet_models import family
from stock_devices import registry
from designlab.inventory import digest

ALIASES={'pot':'POT','cap':'C','varcap':'VARCAP','ind':'L','coupled':'XFMR','diode':'D',
    'npn':'Q','digital':'DIGITAL_BJT','mosn':'M','mosp':'PMOS','oc':'COMP','cmp':'COMP','button':'SW',
    'slide':'SPDT','clock':'OSC','inv':'LOGIC','trist':'TRISTATE','loadr':'LOAD','terminal':'CONN','DECODER2':'DECODER',
    'COUNTER3':'COUNTER','SHIFT3':'SHIFT','TEMP':'SENSOR','BATTERY':'BAT'}


def check(out):
    out.mkdir(parents=True,exist_ok=True)
    defaults=[];shop=[];coverage=[]
    for kind,spec in TYPES.items():
        test=trial(kind)
        m=test['case']['metrics']
        failures=[]
        for k,field in spec['fields'].items():
            try:
                parameters(kind,{k:field['max']*2+1})
                failures.append(k)
            except ValueError:
                pass
        good=(test['passed'] and m['samples']>=20 and m['maximum']>m['minimum'] and not failures)
        defaults.append(dict(kind=kind,label=spec['title'],ports=spec['ports'],params=test['model']['params'],
            restricted=test['model']['fixture_only'],scope=spec['scope'],netlist=test['case']['netlist'],
            status='pass' if good else 'fail',metrics=m,abnormal_checks=len(spec['fields']),missed=failures))
    for impl in sorted(set(item['implementation'] for item in registry().values())):
        k=ALIASES.get(impl,impl.upper())
        coverage.append(dict(registered=impl,template=k,covered=k in TYPES))
    for p in snapshots():
        k=family(p)
        if k=='BAT':
            k='SPEAKER'
        entry=source_entry(p,k)
        try:
            test=trial(entry['kind'],entry['params'])
            validations=qualify(test['model'],entry)
            shop.append(dict(sku=p['code'],mpn=p['mpn'],kind=entry['kind'],family=family(p),source=p.get('url'),
                   assertions=len(validations),verified=bool(validations) and all(x['passed'] for x in validations),
                   params=entry['params'],conflicts=entry['conflicts'],assumed=entry.get('assumed',[]),
                   library_sha256=digest(test['model']['lib']),netlist_sha256=digest(test['case']['netlist']),
                   measured=test['case']['metrics'],status='review' if entry['conflicts'] else 'measured'))
        except Exception as err:
            shop.append(dict(sku=p['code'],mpn=p['mpn'],kind=k,family=family(p),status='blocked',reason=str(err)[:240]))
    summary=dict(defaults=len(defaults),default_pass=sum(x['status']=='pass' for x in defaults),
                 abnormal_checks=sum(x['abnormal_checks'] for x in defaults),stock_subtypes=len(coverage),
                 covered=sum(x['covered'] for x in coverage),products=len(shop),
                 evaluated=sum('measured' in x for x in shop),with_params=sum(bool(x.get('params')) for x in shop),
                 tests=sum(bool(x.get('verified')) for x in shop),families=dict(Counter(x['family'] for x in shop)),
                 conflicting=[x['sku'] for x in shop if x.get('conflicts')])
    data=dict(summary=summary,defaults=defaults,shop=shop,mapping=coverage)
    (out/'matrix.json').write_text(json.dumps(data,indent=2,ensure_ascii=False),'utf8')
    for rows,name,header in [(defaults,'templates',['kind','label','ports','params','restricted','scope','status','abnormal_checks']),
                   (shop,'shop',['sku','mpn','family','kind','source','params','assumed','assertions','verified','conflicts','status','reason']),
                   (coverage,'subtypes',['registered','template','covered'])]:
        with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.writer(f);w.writerow(header)
            for row in rows:
                w.writerow([row.get(k,'') for k in header])
    print(json.dumps(summary,ensure_ascii=False))
    if summary['default_pass']!=len(TYPES) or summary['evaluated']!=len(shop) or summary['covered']!=len(coverage):
        print('待补分类',[x for x in coverage if not x['covered']])
        print('求解阻断',[x for x in shop if x['status']=='blocked'][:3])
        raise SystemExit(1)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('out',type=Path)
    check(p.parse_args().out)
