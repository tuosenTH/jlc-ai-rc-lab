"""Fetch only the exact manuals cited by the independent PDF regressions."""
import hashlib,json
from pathlib import Path
import fitz
import requests
root=Path(__file__).resolve().parents[1];lab=root/'datasheet_lab'
def fetch():
    jobs={}
    for filename in ['手册交叉检验.json','BJT饱和压降留出检验.json']:
        for row in json.loads((lab/filename).read_text('utf8')):
            jobs[row['code']]=(row.get('pdf') or row.get('source'),row['sha256'])
    d=root/'work/datasheets/pdf';d.mkdir(parents=True,exist_ok=True)
    for code,(url,digest) in jobs.items():
        pdf=d/(code+'.pdf')
        if pdf.exists() and hashlib.sha256(pdf.read_bytes()).hexdigest()==digest:raw=pdf.read_bytes()
        else:
            r=requests.get(url,timeout=(10,40));r.raise_for_status();raw=r.content
            if hashlib.sha256(raw).hexdigest()!=digest:raise ValueError('手册版本已变化，请复核 '+code)
            pdf.write_bytes(raw)
        with fitz.open(stream=raw,filetype='pdf') as doc:
            pages=[page.get_text(sort=True) for page in doc]
        pdf.with_suffix('.json').write_text(json.dumps(pages,ensure_ascii=False),'utf8')
    print('PDF references:',len(jobs))
if __name__=='__main__':fetch()
