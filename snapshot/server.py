"""Local RC schematic viewer and analysis service; runs each solver in a fresh process."""
import argparse
import base64
import csv
import hashlib
import io
import json
import secrets
import subprocess
import sys
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from circuit import parse_project,CATALOG

ROOT=Path(__file__).resolve().parent
projects=OrderedDict()
candidates=OrderedDict()
# Preserve serialized project/model mutations while pages load independently.
post_lock=threading.Lock()

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        # Browsers may open a connection before sending a request.
        self.request.settimeout(15)
        super().setup()

    def reply(self,status,data,mime):
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.end_headers();self.wfile.write(data)

    def do_GET(self):
        path=urlsplit(self.path).path
        if path=='/':
            return self.reply(200,(ROOT/'index.html').read_bytes(),'text/html; charset=utf-8')
        if path=='/editor':
            return self.reply(200,(ROOT/'editor.html').read_bytes(),'text/html; charset=utf-8')
        if path=='/editor/examples':
            return self.reply(200,(ROOT/'editor_gallery.html').read_bytes(),'text/html; charset=utf-8')
        if path=='/editor/examples.json':
            f=ROOT/'editor_examples'/'manifest.json'
            return self.reply(200,f.read_bytes() if f.is_file() else b'{"items":[]}', 'application/json')
        if path.startswith('/editor/examples/'):
            from re import fullmatch
            name=path.rsplit('/',1)[-1]
            if fullmatch(r'(?:0[4-9]0|100)[ab][.]rceda[.]json',name):
                f=ROOT/'editor_examples'/name
                if f.is_file():
                    return self.reply(200,f.read_bytes(),'application/json')
            return self.reply(404,b'{}','application/json')
        if path=='/editor/stock-samples':
            from stock_samples import summaries
            return self.reply(200,json.dumps({'items':summaries()},ensure_ascii=False).encode(),'application/json')
        if path=='/editor/catalog':
            from editor_interop import catalog
            return self.reply(200,json.dumps({'catalog':catalog()},ensure_ascii=False).encode(),'application/json')
        if path=='/model-lab':
            return self.reply(200,(ROOT/'model_lab.html').read_bytes(),'text/html; charset=utf-8')
        if path=='/model-lab/capabilities':
            import importlib.util,os
            folder=Path(os.environ.get('RC_LAB_READER',str(ROOT/'work/model-reader')))
            reader=all((folder/name).is_file() for name in ('model.safetensors','revision.txt','config.json')) and all(importlib.util.find_spec(x) for x in ('torch','transformers'))
            return self.reply(200,json.dumps({'reader_available':bool(reader)}).encode(),'application/json')
        if path=='/model-lab/samples':
            from sheet_service import snapshots
            items=[{k:p[k] for k in ('code','mpn','brand','category','url')} for p in snapshots()]
            return self.reply(200,json.dumps(items,ensure_ascii=False).encode(),'application/json')
        if path=='/model-lab/results.csv':
            return self.reply(200,(ROOT/'datasheet_lab'/'170款逐项验证.csv').read_bytes(),'text/csv; charset=utf-8')
        if path=='/models.csv':
            stream=io.StringIO()
            writer=csv.writer(stream)
            writer.writerow(['匹配型号','模型类型','来源文件','起始行','SHA-256','直流扫描起点输出 V','直流扫描终点输出 V'])
            for name,m in sorted(CATALOG.items()):
                writer.writerow([name,m['type'],m['source'],m['line'],m['sha256'],*m['dc_endpoints_V']])
            return self.reply(200,stream.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8')
        if path in {'/examples/'+p.name for p in (ROOT/'examples').glob('*.eprj')}:
            return self.reply(200,(ROOT/path[1:]).read_bytes(),'application/octet-stream')
        self.send_error(404)

    def do_POST(self):
        try:
            origin=self.headers.get('Origin')
            if origin and urlsplit(origin).netloc!=self.headers.get('Host'):raise ValueError('请求来源无效')
            if self.headers.get('Host','').split(':')[0] not in ('localhost','127.0.0.1'):raise ValueError('仅支持本地请求')
            size=int(self.headers.get('Content-Length',0))
            if not 0<size<=32*1024*1024:raise ValueError('输入为空或超过 32 MB')
            raw=self.rfile.read(size)
            with post_lock:
                if self.path in ('/editor/import-eprj2','/editor/import-eprj3','/import-native-eprj2','/import-native-eprj3'):
                    from native_eda import import_native
                    which=self.path[-5:]
                    doc=import_native(which,raw)
                    if self.path.startswith('/editor/'):
                        result={'doc':doc}
                    else:
                        from editor_topology import compile_document
                        from recover_models import restore_verified
                        graph=restore_verified(compile_document(doc))
                        graph['editorPageNames']={p['id']:p['name'] for p in doc['pages']}
                        if len(doc['pages'])==1:
                            page=doc['pages'][0]
                            graph['editorDrawing']={k:page.get(k,[]) for k in ('labels','notes','junctions')}
                        graph['source_sha256']=hashlib.sha256(raw).hexdigest()
                        key=secrets.token_urlsafe(16);projects[key]=graph
                        if len(projects)>16:projects.popitem(last=False)
                        result={'project':key,**graph}
                elif self.path=='/editor/device-params':
                    from device_params import describe,validate_model,validate_value
                    if len(raw)>16384:raise ValueError('元件参数请求超过限制')
                    t=json.loads(raw)
                    if not isinstance(t,dict) or not isinstance(t.get('part'),dict):raise ValueError('元件描述无效')
                    part=t['part']
                    if t.get('action')=='describe':result=describe(part)
                    elif t.get('action')=='validate':
                        result={'fields':validate_model(part,t.get('fields'))}
                        if 'basic' in t:result['basic']=validate_value(part,t['basic'])
                    else:raise ValueError('参数请求操作无效')
                elif self.path=='/editor/stock-samples/run':
                    if len(raw)>512:raise ValueError('只接受料号和工况编号')
                    sample=json.loads(raw)
                    if not isinstance(sample,dict) or set(sample)!={'sku','case'}:raise ValueError('只接受料号和工况编号')
                    proc=subprocess.run([sys.executable,str(ROOT/'stock_samples.py')],input=raw,capture_output=True,cwd=ROOT,timeout=12)
                    if proc.returncode:raise ValueError('样例求解未完成')
                    result=json.loads(proc.stdout)
                    if 'error' in result:raise ValueError(result['error'])
                elif self.path in ('/editor/validate','/editor/project','/editor/report','/editor/import-spice','/editor/import-eprj'):
                    if len(raw)>8*1024*1024:
                        raise ValueError('原理图编辑输入最大 8 MB')
                    path=self.path
                    if path=='/editor/import-eprj':
                        from editor_interop import import_eprj
                        result={'doc':import_eprj(raw)}
                    else:
                        task=json.loads(raw.decode('utf-8-sig'))
                        if not isinstance(task,dict):
                            raise ValueError('编辑器请求应为对象')
                        if path=='/editor/import-spice':
                            from editor_interop import import_netlist
                            result={'doc':import_netlist(task.get('text'))}
                        elif path=='/editor/report':
                            from editor_interop import report
                            result=report(task.get('doc'),task.get('kind'))
                        else:
                            from editor_topology import compile_document
                            from recover_models import restore_verified
                            graph=restore_verified(compile_document(task.get('doc')))
                            if path=='/editor/project' and not graph.get('issues'):
                                graph['source_sha256']=hashlib.sha256(raw).hexdigest()
                                key=secrets.token_urlsafe(16);projects[key]=graph
                                if len(projects)>16:projects.popitem(last=False)
                                result={'project':key,**graph}
                            else:
                                result={'issues':graph.get('issues',[]),'erc':graph.get('erc',[]),'nets':graph.get('nets',[])}
                elif self.path=='/import':
                    from sheet_service import restore_local
                    graph=restore_local(parse_project(raw))
                    graph['source_sha256']=hashlib.sha256(raw).hexdigest()
                    key=secrets.token_urlsafe(16);projects[key]=graph
                    if len(projects)>16:projects.popitem(last=False)
                    result={'project':key,**graph}
                elif self.path=='/model-lab/source':
                    from sheet_service import lookup
                    task=json.loads(raw)
                    query=task.get('query')
                    if not isinstance(query,str) or not 1<=len(query)<=150:raise ValueError('请提供有效料号或候选型号')
                    from pdf_sources import normalized_product
                    p=normalized_product(lookup(query))
                    result={k:p[k] for k in ('code','mpn','brand','category','url','pdf') if k in p}
                elif self.path=='/model-lab/build':
                    from sheet_service import lookup,execute
                    from pdf_sources import normalized_product,fetch_public_pdf
                    from sheet_models import family
                    task=json.loads(raw);p=normalized_product(lookup(task['query']))
                    category=family(p);pdf=None
                    is_switch=p.get('code')=='C412367' and str(p.get('mpn')).strip().upper()=='TS3315A'
                    wants=bool(task.get('pdf_data') or task.get('linked_pdf'))
                    if not is_switch and wants and category in ('D','Q'):
                        if task.get('pdf_data'):
                            pdf=base64.b64decode(task['pdf_data'],validate=True)
                            if len(pdf)>16*1024*1024 or not pdf.startswith(b'%PDF-'):
                                raise ValueError('请选择 16 MB 以内的 PDF 文件。')
                        else:pdf=fetch_public_pdf(p)
                    if is_switch:
                        from switch_candidate import from_verified_switch
                        result=from_verified_switch(p)
                    else:
                        result=execute(p,False if wants and category not in ('D','Q') else task.get('ai',True),pdf)
                    if not is_switch and wants and category not in ('D','Q'):
                        result['spec']['handbook_notice']='当前手册表格拟合只支持二极管和双极型三极管；本结果使用已标注的型号资料进行单项行为验证，未冒充 PDF 拟合。'
                    token=secrets.token_urlsafe(16);candidates[token]=result
                    if len(candidates)>32:candidates.popitem(last=False)
                    result=result|{'candidate':token}
                    if task.get('project') and task.get('part'):
                        from sheet_service import binding_preview
                        result['binding_preview']=binding_preview(projects.get(task['project']),task['part'],result)
                elif self.path=='/model-lab/save':
                    from sheet_service import save_local
                    item=candidates[json.loads(raw)['candidate']]
                    save_local(item);result={'saved':item['product']['code']}
                elif self.path=='/model-lab/apply':
                    from sheet_service import apply_candidate
                    task=json.loads(raw);key=task['project']
                    g=apply_candidate(projects[key],task['part'],candidates[task['candidate']])
                    projects[key]=g;result={'project':key,**g}
                elif self.path=='/sweep':
                    task=json.loads(raw)
                    task['graph']=projects[task.pop('project')]
                    worker=subprocess.run([sys.executable,str(ROOT/'solver.py')],input=json.dumps(task),capture_output=True,text=True,timeout=25)
                    if worker.returncode:raise ValueError('ngspice 进程异常终止')
                    result=json.loads(worker.stdout)
                    if 'error' in result:raise ValueError(result['error'])
                    run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+secrets.token_hex(4)
                    result['run_id']=run_id
                    folder=ROOT/'runs'
                    folder.mkdir(exist_ok=True)
                    evidence={'task':task,'result':result,'columns':result.get('columns',['Hz','gain_dB','Vin_real','Vin_imag','Vout_real','Vout_imag'])}
                    (folder/(run_id+'.json')).write_text(json.dumps(evidence,ensure_ascii=False),encoding='utf8')
                else:
                    return self.send_error(404)
                self.reply(200,json.dumps(result,ensure_ascii=False).encode(),'application/json')
        except Exception as exc:
            self.reply(400,json.dumps({'error':str(exc)},ensure_ascii=False).encode(),'application/json')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=8767)
    args=parser.parse_args()
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    print(f'RC Lab: http://127.0.0.1:{args.port}',flush=True)
    server.serve_forever()
