"""Exercise the local model on each preserved public product snapshot."""
import json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from model_reader import evidence_build
from sheet_models import design,evaluate
lab=ROOT/'datasheet_lab'
if __name__=='__main__':
    for _ in range(240):
        if (ROOT/'work/model-reader/revision.txt').is_file():break
        time.sleep(3)
    products=json.loads((lab/'sources.json').read_text('utf8'))
    output=[]
    for i,p in enumerate(products):
        s,review=evidence_build(p);r=evaluate(s)
        output.append(dict(code=p['code'],mpn=p['mpn'],**review,ngspice=r['passed']))
        if i%10==9:print(i+1,sum(x['accepted'] for x in output),flush=True)
        (lab/'AI字段核验.json.tmp').write_text(json.dumps(output,ensure_ascii=False,indent=1),'utf8')
        (lab/'AI字段核验.json.tmp').replace(lab/'AI字段核验.json')
