"""Run only allowlisted test cases shipped with this RC Lab copy."""
from pathlib import Path
import json,sys,math,re
from functools import lru_cache
ROOT=Path(__file__).resolve().parent
@lru_cache(maxsize=1)
def bank():
 return json.loads((ROOT/'stock_sample_decks.json').read_text('utf-8'))
def summaries():
 from stock_devices import stock_catalog
 fields=('sku','mpn','title','category','family','scope','behavior','package','source')
 return [dict({k:r[k] for k in fields if k in r},cases=[{k:c[k] for k in ('label','mode','reference','unit') if k in c} for c in bank()[r['sku']]]) for r in stock_catalog() if r.get('sku') in bank()]
def run(sku,case):
 from solver import solve_deck
 if not isinstance(sku,str) or not re.fullmatch(r'C[1-9][0-9]{1,9}',sku) or sku not in bank():raise ValueError('未找到这个仿真样例')
 if type(case)!=int or not 0<=case<len(bank()[sku]):raise ValueError('无效的样例工况')
 x=bank()[sku][case];names=x['vectors']
 axis={'tran':'time','ac':'frequency','dc':'v-sweep'}.get(x['mode'])
 def finite(v):
  return v if math.isfinite(v) else None
 vectors,_=solve_deck(x['deck'],set(names)|({axis} if axis else set()))
 channels={}
 for name in names:
  seq=[abs(v) if x['mode']=='ac' else v.real for v in vectors[name]]
  channels[name]={'last':finite(seq[-1]),'min':finite(min(seq)),'max':finite(max(seq))}
 points=[]
 if axis:
  seq=vectors[axis]; y=vectors[names[0]]; n=min(len(seq),len(y))
  # Preserve extrema around the end and keep a bounded payload.
  if n:
   for i in sorted({j*(n-1)//max(1,min(n,301)-1) for j in range(min(n,301))}):
    u,v=seq[i].real,abs(y[i]) if x['mode']=='ac' else y[i].real
    if math.isfinite(u) and math.isfinite(v):points.append([u,v])
 return {'sku':sku,'label':x['label'],'mode':x['mode'],'channels':channels,'points':points,'axis':axis,'trace':names[0]}
if __name__=='__main__':
 try:
  payload=json.load(sys.stdin)
  if not isinstance(payload,dict) or set(payload)!={'sku','case'}:raise ValueError('只接受料号和工况编号')
  print(json.dumps(run(payload['sku'],payload['case']),ensure_ascii=True,allow_nan=False))
 except Exception as exc:
  print(json.dumps({'error':str(exc)},ensure_ascii=True))


