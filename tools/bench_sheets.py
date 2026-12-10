"""Rebuild all sampled model cards and run every test in local ngspice."""
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from circuit import CATALOG
from sheet_models import FAMILIES,design,evaluate,family

LAB=ROOT/'datasheet_lab'
def dump(p,x):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(x,ensure_ascii=False,indent=1),'utf8')

def select():
    src=ROOT/'work/datasheets';seeds=json.loads((src/'seeds.json').read_text('utf8'));picked=[]
    for k in FAMILIES:
        eligible=[]
        for ident in dict.fromkeys(seeds[k]):
            path=src/'products'/(ident+'.json')
            if not path.exists():continue
            p=json.loads(path.read_text('utf8'))
            if family(p)!=k:continue
            try:s=design(p)
            except (ValueError,TypeError,IndexError):continue
            eligible.append(p)
        # Prefer different MPNs, brands, feature values and absent catalog entries.
        marks=set();brands=Counter();values=Counter()
        for _ in range(10):
            candidates=[p for p in eligible if p['mpn'].upper() not in marks]
            if not candidates:raise ValueError(f'{k} only {len(marks)} distinct MPNs')
            def score(p):
                return (p['mpn'].upper() in CATALOG,values[str(design(p)['evidence'])],brands[p['brand']])
            p=min(candidates,key=score);marks.add(p['mpn'].upper());brands[p['brand']]+=1;values[str(design(p)['evidence'])]+=1
            picked.append({key:v for key,v in p.items() if key!='related'})
    dump(LAB/'sources.json',picked)
def batch():
    products=json.loads((LAB/'sources.json').read_text('utf8'));results=[]
    for p in products:
        s=design(p);r=evaluate(s)
        row={**p,'library_hit':p['mpn'].upper() in CATALOG,'family':FAMILIES[s['kind']][0],
             'template':s['kind'],'evidence':s['evidence'],'metric':s['metric'],'expected':s['expected'],
             'scope':s['scope'],**r}
        folder=LAB/'parts'/p['code'];folder.mkdir(exist_ok=True,parents=True)
        (folder/'model.lib').write_text('\n'.join(s['lib'])+'\n','ascii')
        (folder/'test.cir').write_text('\n'.join(s['deck'])+'\n','ascii')
        dump(folder/'result.json',row);results.append(row)
    dump(LAB/'results.json',results)
    with (LAB/'170款逐项验证.csv').open('w',encoding='utf-8-sig',newline='') as out:
        w=csv.writer(out);w.writerow(['大类','商城目录','立创料号','制造商','制造商型号','商品页','手册链接','原489目录同名','实际建模依据','模拟范围和假设','检验量','参考','ngspice结果','容差','通过','数据点','记录类型'])
        for p in results:
            w.writerow([p['family'],p['category'],p['code'],p['brand'],p['mpn'],p['url'],p['pdf'],p['library_hit'],str(p['evidence']),p['scope'],p['metric'],p['expected'],p['actual'],p['tolerance'],p['passed'],p['points'],'商城参数功能模型的一致性测试'])
    print(Counter((p['template'],p['passed']) for p in results))
    print('unique',len({p['code'] for p in results}),'name hits',sum(p['library_hit'] for p in results))
if __name__=='__main__':
    if '--select' in sys.argv:select()
    batch()
