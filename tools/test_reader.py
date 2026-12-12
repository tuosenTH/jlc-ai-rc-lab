"""Opt-in Astra evaluation on public product snapshots. Each query consumes Codex quota."""
import json,sys,argparse
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from model_reader import evidence_build
from sheet_models import evaluate
if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit',type=int,default=1,choices=range(1,171),metavar='1..170')
    args=parser.parse_args()
    lab=ROOT/'runs'/'astra-catalog'
    lab.mkdir(parents=True,exist_ok=True)
    products=json.loads((ROOT/'datasheet_lab'/'sources.json').read_text('utf8'))
    output=[]
    for i,p in enumerate(products[:args.limit]):
        s,review=evidence_build(p);r=evaluate(s)
        output.append(dict(code=p['code'],mpn=p['mpn'],**review,ngspice=r['passed']))
        if i%10==9:print(i+1,sum(x['accepted'] for x in output),flush=True)
        (lab/'AI字段核验.json.tmp').write_text(json.dumps(output,ensure_ascii=False,indent=1),'utf8')
        (lab/'AI字段核验.json.tmp').replace(lab/'AI字段核验.json')
