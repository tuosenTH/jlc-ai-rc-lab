"""Fetch the exact small local inference model for the datasheet evidence reader."""
import hashlib,json,sys
from pathlib import Path
import requests
ROOT=Path(__file__).resolve().parents[1]
def fetch():
    dest=ROOT/'work/model-reader';dest.mkdir(parents=True,exist_ok=True)
    rev='7ae557604adf67be50417f59c2c2f167def9a775'
    names=['config.json','generation_config.json','merges.txt','tokenizer.json','tokenizer_config.json','vocab.json','model.safetensors','LICENSE']
    for name in names:
        p=dest/name
        u=f'https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/resolve/{rev}/{name}'
        if p.exists():continue
        with requests.get(u,stream=True,timeout=(15,90)) as response:
            response.raise_for_status()
            tmp=p.with_suffix('.partial')
            with tmp.open('wb') as f:
                for chunk in response.iter_content(2**20):f.write(chunk)
            size=response.headers.get('Content-Length')
            if size and not response.headers.get('Content-Encoding') and tmp.stat().st_size!=int(size):raise IOError('incomplete: '+name)
            tmp.replace(p)
        print(name,p.stat().st_size,flush=True)
    (dest/'revision.txt').write_text(rev,'ascii')
if __name__=='__main__':fetch()
