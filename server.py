"""Local RC schematic viewer and analysis service; runs each solver in a fresh process."""
import argparse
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
from run_records import write_record
from circuit import parse_project,CATALOG

ROOT=Path(__file__).resolve().parent
projects=OrderedDict()
pcb_sources=OrderedDict()  # In-memory raw uploads for the native reader; not returned to the browser.
candidates=OrderedDict()
# Preserve serialized project/model mutations while pages load independently.
post_lock=threading.Lock()
model_lab_slots=threading.BoundedSemaphore(2)
sweep_slots=threading.BoundedSemaphore(2)
agent_slots=threading.BoundedSemaphore(1)
archive_slot=threading.BoundedSemaphore(1)
design_slots=threading.BoundedSemaphore(3)
from designlab.live import Sessions
live_sessions=Sessions()
from designlab.bench_service import BenchSessions
bench_sessions=BenchSessions()
converted_documents=OrderedDict()

MIB=1024*1024
BODY_LIMITS={
    '/u5/sheet':512, '/u5/run':2048, '/u5/import':4*MIB, '/u5/save':12*MIB, '/u5/open':12*MIB,
    '/power/default':512, '/power/run':16384, '/power/scan':16384, '/power/replay':4*MIB,
    '/bench/advance':512*1024,
    '/agent/run':16384, '/agent/context':2048,
    '/whole/v2-experiment':1000, '/whole/sample':1000,
    '/whole/context':200_000, '/whole/audit':200_000, '/whole/run':200_000,
    '/contest/parse':200_000, '/contest/run':200_000, '/contest/context':200_000,
    '/editor/device-params':16384, '/editor/stock-samples/run':512,
    '/editor/validate':8*MIB, '/editor/project':8*MIB, '/editor/report':8*MIB,
    '/editor/import-spice':8*MIB, '/editor/import-eprj':8*MIB, '/import-pcb':8*MIB, '/compare-pcb':8*MIB,
    '/trace/context':2048, '/analysis-plan':2048, '/model-lab/source':16384, '/model-lab/reuse':16384, '/model-lab/save':4096, '/model-lab/apply':16384,
}


class LocalServer(ThreadingHTTPServer):
    def __init__(self, address, handler):
        super().__init__(address,handler)
        self.slots=threading.BoundedSemaphore(24)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request,address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request,address)
        finally:
            self.slots.release()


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
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            # A superseded browser request may be cancelled before the response finishes.
            self.close_connection=True

    def local_host(self):
        host=self.headers.get('Host','')
        return host in ('localhost','127.0.0.1',
                        f'localhost:{self.server.server_port}',f'127.0.0.1:{self.server.server_port}')

    def do_GET(self):
        if not self.local_host():
            return self.send_error(400,'Invalid local host')
        path=urlsplit(self.path).path
        if path=='/':
            return self.reply(200,(ROOT/'index.html').read_bytes(),'text/html; charset=utf-8')
        if path=='/u5-source.svg':
            file=ROOT/'work'/'scope-official.svg'
            if file.is_file():
                data=file.read_bytes()
                if hashlib.sha256(data).hexdigest()=='4a6f24866df939d78037687478b05b0b78b3aab28476fc3bb1951768e04f1699':
                    return self.reply(200,data,'image/svg+xml')
            return self.reply(204,b'','image/svg+xml')
        if path in ('/power','/power.js','/power.css','/u5', '/u5.js', '/u5.css', '/bench', '/bench.js', '/scope.js', '/bench.css'):
            file = path[1:]+'.html' if path in ('/power','/u5','/bench') else path[1:]
            mime = {'.html':'text/html', '.js':'text/javascript', '.css':'text/css'}[Path(file).suffix]
            return self.reply(200,(ROOT/'designlab'/file).read_bytes(),mime+'; charset=utf-8')
        if path=='/dynamic':
            from designlab.dynamic_suite import local_page
            try:
                page=local_page()
            except (ValueError, OSError, KeyError, TypeError) as exc:
                return self.reply(409,('动态报告校验失败，请重新生成。'+str(exc)[:180]).encode(),'text/plain; charset=utf-8')
            return self.reply(200,page.encode('utf-8'),'text/html; charset=utf-8')
        if path=='/studies/instance':
            return self.json_reply(dict(study_server=getattr(self.server,'study_server',None)))
        if path in ('/studies','/studies.js','/studies.css'):
            name,mime={'/studies':('studies.html','text/html'),'/studies.js':('studies.js','text/javascript'),
                       '/studies.css':('studies.css','text/css')}[path]
            return self.reply(200,(ROOT/'designlab'/name).read_bytes(),mime+'; charset=utf-8')
        if path in ('/schematic-view.js','/dc-overlay.js'):
            asset={'/schematic-view.js':'schematic_view.js','/dc-overlay.js':'dc_overlay.js'}[path]
            return self.reply(200,(ROOT/'designlab'/asset).read_bytes(),'text/javascript; charset=utf-8')
        if path in ('/static-coverage.js','/static-dc.js','/static-review.js','/static-matrix.js','/static-profiles.js','/static-supply.js','/static-meter.js','/static-regulation.js','/ldo-sweep.js','/power-network.js','/network-window.js','/workbench-format.js'):
            name=path[1:].replace('-','_')
            return self.reply(200,(ROOT/'designlab'/name).read_bytes(),'text/javascript; charset=utf-8')
        if path=='/static-coverage.css':
            return self.reply(200,(ROOT/'designlab'/'static_coverage.css').read_bytes(),'text/css; charset=utf-8')
        if path=='/power-network.css':
            return self.reply(200,(ROOT/'designlab'/'power_network.css').read_bytes(),'text/css; charset=utf-8')
        if path in ('/design','/design.js','/design.css'):
            name,mime={'/design':('workbench.html','text/html'),'/design.js':('workbench.js','text/javascript'),
                       '/design.css':('workbench.css','text/css')}[path]
            return self.reply(200,(ROOT/'designlab'/name).read_bytes(),mime+'; charset=utf-8')
        if path=='/schematic-picker.js':
            return self.reply(200,(ROOT/'schematic-picker.js').read_bytes(),'text/javascript; charset=utf-8')
        if path=='/api-settings':
            return self.reply(200,(ROOT/'api_settings.html').read_bytes(),'text/html; charset=utf-8')
        if path=='/agent':
            return self.reply(200,(ROOT/'agent.html').read_bytes(),'text/html; charset=utf-8')
        if path=='/agent/fixtures':
            from pcb_multi import SIGNAL,SHEET
            from mixed_lab import LIB,DEFAULT,BUFFERS
            return self.json_reply(dict(multidrop=SIGNAL,plane=SHEET,dynamic={},chip=LIB,joint=DEFAULT,buffers=BUFFERS))
        if path in ('/agent/multidrop.epcb2','/agent/plane-port.epcb2'):
            return self.reply(200,(ROOT/'verification'/'contest-pcb'/path.split('/')[-1]).read_bytes(),'application/octet-stream')
        if path=='/agent/examples':
            from simulation_agent import PROMPTS
            return self.json_reply(PROMPTS)
        if path=='/trace':
            return self.reply(200,(ROOT/'trace.html').read_bytes(),'text/html; charset=utf-8')
        if path in ('/trace/before.epcb2','/trace/after.epcb2','/trace/i2c-test.epcb2'):
            sample=ROOT/'verification'/'contest-pcb'/path.rsplit('/',1)[1]
            return self.reply(200,sample.read_bytes(),'application/octet-stream')
        if path=='/whole/status':
            ready=all((ROOT/name).is_file() for name in ('pcb_whole_geometry.py','pcb_whole_solver.py'))
            return self.reply(200,json.dumps({'ready':ready}).encode(),'application/json')
        if path=='/pcb-whole':
            return self.reply(200,(ROOT/'pcb_whole.html').read_bytes(),'text/html; charset=utf-8')
        if path.startswith('/whole/evidence/'):
            from pcb_whole_web import record
            raw=record(path.removeprefix('/whole/evidence/'))
            return self.reply(200,raw,'application/json; charset=utf-8') if raw else self.send_error(404)
        if path=='/contest':
            return self.reply(200,(ROOT/'contest_assistant.html').read_bytes(),'text/html; charset=utf-8')
        if path.startswith('/contest/bundle/'):
            from contest_assistant import evidence
            from contest_i2c_closure import make_bundle
            raw=evidence(path.removeprefix('/contest/bundle/'))
            zip_bytes=make_bundle(json.loads(raw)) if raw else None
            return self.reply(200,zip_bytes,'application/zip') if zip_bytes else self.send_error(404)
        if path.startswith('/contest/evidence/'):
            from contest_assistant import evidence
            raw=evidence(path.removeprefix('/contest/evidence/'))
            return self.reply(200,raw,'application/json; charset=utf-8') if raw else self.send_error(404)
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
            if fullmatch(r'(?:(?:0[4-9]0|100)[ab]|afe(?:[1-4]\d0|500))[.]rceda[.]json',name):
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
        if path=='/pcb-samples':
            f=ROOT/'pcb_samples'/'manifest.json'
            if f.is_file():return self.reply(200,f.read_bytes(),'application/json; charset=utf-8')
            return self.reply(404,b'{}','application/json')
        if path.startswith('/pcb-samples/'):
            from re import fullmatch
            name=path.rsplit('/',1)[-1]
            if fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{1,100}[.]kicad_pcb',name):
                f=ROOT/'pcb_samples'/name
                if f.is_file():return self.reply(200,f.read_bytes(),'application/octet-stream')
            return self.reply(404,b'{}','application/json')
        if path=='/model-lab':
            return self.reply(200,(ROOT/'model_lab.html').read_bytes(),'text/html; charset=utf-8')
        if path=='/model-lab/capabilities':
            import importlib.util
            from public_model_archive import ROOT as archive_root
            from astra_reader import executable,MODEL,EFFORT
            reader=executable()
            capabilities={
                'reader_available':bool(reader),'reader_model':MODEL,'reasoning_effort':EFFORT,
                'manual_available':importlib.util.find_spec('fitz') is not None,
                'archive_available':(archive_root/'status-9054.csv').is_file(),
                'modelling_available':all(importlib.util.find_spec(x) for x in ('requests','bs4','fitz')),
                'report_available':(ROOT/'datasheet_lab'/'170款逐项验证.csv').is_file(),
            }
            return self.reply(200,json.dumps(capabilities).encode(),'application/json')
        if path=='/model-lab/samples':
            from sheet_service import snapshots
            items=[{k:p[k] for k in ('code','mpn','brand','category','url')} for p in snapshots()]
            return self.reply(200,json.dumps(items,ensure_ascii=False).encode(),'application/json')
        if path=='/model-lab/results.csv':
            try:
                report=(ROOT/'datasheet_lab'/'170款逐项验证.csv').read_bytes()
            except FileNotFoundError:
                body=json.dumps({'error':'当前安装未提供 170 款单项测试报告。'},ensure_ascii=False).encode('utf-8')
                return self.reply(404,body,'application/json; charset=utf-8')
            return self.reply(200,report,'text/csv; charset=utf-8')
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
            if not self.local_host():raise ValueError('仅支持本地请求')
            size=int(self.headers.get('Content-Length',0))
            if size<=0:raise ValueError('请求正文为空')
            if self.path.startswith('/api-settings/') and size>16384:
                raise ValueError('配置内容过长')
            if size>BODY_LIMITS.get(self.path,32*MIB):
                return self.reply(413,b'{"error":"Request body exceeds the size limit."}','application/json')
            raw=self.rfile.read(size)
            if len(raw)!=size:raise ValueError('请求正文不完整')
            if self.path in ('/model-lab/source','/model-lab/build','/model-lab/manual','/model-lab/reuse'):
                return self.model_lab(raw)
            if self.path.startswith('/power/'):
                if self.headers.get('X-RC-Lab')!='power' or self.headers.get_content_type()!='application/json':
                    raise ValueError('请从本机电源与热实验台提交。')
                from designlab.power_lab import handle
                if not sweep_slots.acquire(blocking=False):
                    raise ValueError('扫描任务繁忙，请稍后再试')
                try:
                    result=handle(self.path[7:],json.loads(raw))
                finally:
                    sweep_slots.release()
                return self.json_reply(result)
            if self.path.startswith('/u5/'):
                if self.headers.get('X-RC-Lab')!='u5':
                    raise ValueError('请通过原图实验台提交')
                from designlab.scope_lab import handle
                result=handle(self.path[4:],raw)
                if isinstance(result,bytes):
                    return self.reply(200,result,'application/zip')
                return self.json_reply(result)
            if self.path=='/bench/advance':
                if self.headers.get('X-RC-Lab')!='bench' or self.headers.get_content_type()!='application/json':
                    raise ValueError('请从本机连续实验台提交。')
                return self.json_reply(bench_sessions.apply(json.loads(raw)))
            if self.path.startswith('/design/'):
                return self.design(raw)
            if self.path.startswith('/api-settings/'):
                from api_settings import action
                if self.headers.get('X-RC-Lab')!='settings' or self.headers.get_content_type()!='application/json':
                    raise ValueError('请从本机设置页提交')
                return self.json_reply(action(self.path.removeprefix('/api-settings/'),json.loads(raw)))
            if self.path in ('/agent/run','/agent/context'):
                return self.diagnose(raw)
            if self.path=='/sweep':
                return self.sweep(raw)
            if self.path=='/trace/context':
                from pcb_trace import routes
                request=json.loads(raw)
                with post_lock:
                    graph=projects.get(request['project'])
                if not graph or 'pcb' not in graph:
                    raise ValueError('请重新导入 PCB')
                board=graph['pcb']
                info={'routes':routes(board),'copper':board.get('dc_stackup_um',{}),
                      'sha':graph['source_sha256'],'format':board['format']}
                if request.get('schematic'):
                    try:
                        info['match']=self.rc_match(request['schematic'],board)
                    except ValueError as exc:
                        info['mismatch']=str(exc)
                return self.json_reply(info)
            if self.path=='/analysis-plan':
                from analysis_plan import suggestions
                with post_lock:
                    graph=projects.get(json.loads(raw)['project'])
                if not graph:
                    raise ValueError('工程已过期，请重新导入')
                return self.json_reply({'plans':suggestions(graph)})
            if self.path=='/compare-pcb':
                from pcb_import import parse_pcb
                from pin_comparison import compare_pins
                with post_lock:
                    graph=projects.get(self.headers.get('X-RC-Project'))
                if not graph or 'pcb' in graph:
                    raise ValueError('请重新导入要核对的原理图')
                board=parse_pcb(raw)['pcb']
                result=compare_pins(graph,board)
                result['source_sha256']=graph.get('source_sha256')
                result['pcb_sha256']=hashlib.sha256(raw).hexdigest()
                return self.json_reply(result)
            if self.path=='/whole/v2-experiment':
                if json.loads(raw)!={}:raise ValueError('覆铜实验只接受固定板和固定测试工况')
                from pcb_whole_web import sample, perform
                graph,_=sample('audio-v2')
                body=perform(graph,{},experimental_v2=True)
                return self.reply(200,json.dumps(body,ensure_ascii=False,allow_nan=False).encode(),'application/json; charset=utf-8')
            if self.path=='/whole/sample':
                from pcb_whole_web import sample, project_info, sample_path
                graph,source=sample(json.loads(raw).get('id'))
                with post_lock:
                    key=secrets.token_urlsafe(16);projects[key]=graph
                    pcb_sources[key]=sample_path(json.loads(raw)['id']).read_bytes()
                    if len(pcb_sources)>16:pcb_sources.popitem(last=False)
                    if len(projects)>16:projects.popitem(last=False)
                body={'project':key,'info':project_info(graph),'source':source}
                return self.reply(200,json.dumps(body,ensure_ascii=False).encode(),'application/json; charset=utf-8')
            if self.path in ('/whole/context','/whole/audit','/whole/run'):
                from pcb_whole_web import project_info, perform
                request=json.loads(raw)
                if not isinstance(request,dict) or not isinstance(request.get('project'),str):
                    raise ValueError('请先导入 PCB 板文件')
                with post_lock:
                    project=projects.get(request['project'])
                    board_raw=pcb_sources.get(request['project'])
                if project is None:raise ValueError('工程会话已失效，请重新导入')
                if self.path=='/whole/context':body={**project_info(project),'native_source_available':bool(board_raw)}
                else:body=perform(project,request.get('task',{}),request.get('options',{}),audit_only=self.path=='/whole/audit',board_raw=board_raw)
                return self.reply(200,json.dumps(body,ensure_ascii=False,allow_nan=False).encode(),'application/json; charset=utf-8')
            if self.path in ('/contest/parse','/contest/run','/contest/context'):
                from contest_assistant import handle
                request=json.loads(raw)
                with post_lock:
                    active_projects=dict(projects)
                result=handle(self.path,request,active_projects)
                return self.reply(200,json.dumps(result,ensure_ascii=False,allow_nan=False).encode(),'application/json; charset=utf-8')
            if self.path in ('/import-archive/epro','/import-archive/epro2','/import-archive/group'):
                if self.headers.get('X-RC-Lab')!='archive':
                    raise ValueError('请在工作台选择工程归档')
                return self.import_archive(raw)
            if self.path in ('/editor/import-eprj2','/editor/import-eprj3','/import-native-eprj2','/import-native-eprj3'):
                return self.import_schematic(raw)
            with post_lock:
                if self.path=='/editor/device-params':
                    from device_params import describe,validate_model,validate_value
                    t=json.loads(raw)
                    if not isinstance(t,dict) or not isinstance(t.get('part'),dict):raise ValueError('元件描述无效')
                    part=t['part']
                    if t.get('action')=='describe':result=describe(part)
                    elif t.get('action')=='validate':
                        result={'fields':validate_model(part,t.get('fields'))}
                        if 'basic' in t:result['basic']=validate_value(part,t['basic'])
                    else:raise ValueError('参数请求操作无效')
                elif self.path=='/editor/stock-samples/run':
                    sample=json.loads(raw)
                    if not isinstance(sample,dict) or set(sample)!={'sku','case'}:raise ValueError('只接受料号和工况编号')
                    proc=subprocess.run([sys.executable,str(ROOT/'stock_samples.py')],input=raw,capture_output=True,cwd=ROOT,timeout=12)
                    if proc.returncode:raise ValueError('样例求解未完成')
                    result=json.loads(proc.stdout)
                    if 'error' in result:raise ValueError(result['error'])
                elif self.path in ('/editor/validate','/editor/project','/editor/report','/editor/import-spice','/editor/import-eprj'):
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
                elif self.path=='/import-pcb':
                    from pcb_import import parse_pcb
                    graph=parse_pcb(raw)
                    graph['source_sha256']=hashlib.sha256(raw).hexdigest()
                    key=secrets.token_urlsafe(16);projects[key]=graph
                    if graph.get('pcb',{}).get('format')=='kicad_pcb':
                        pcb_sources[key]=raw
                        if len(pcb_sources)>16:pcb_sources.popitem(last=False)
                    if len(projects)>16:projects.popitem(last=False)
                    result={'project':key,**graph}
                elif self.path=='/import':
                    from sheet_service import restore_local
                    graph=restore_local(parse_project(raw))
                    graph['source_sha256']=hashlib.sha256(raw).hexdigest()
                    key=secrets.token_urlsafe(16);projects[key]=graph
                    if len(projects)>16:projects.popitem(last=False)
                    result={'project':key,**graph}
                elif self.path=='/model-lab/save':
                    from sheet_service import save_local
                    item=candidates[json.loads(raw)['candidate']]
                    save_local(item);result={'saved':item['product']['code']}
                elif self.path=='/model-lab/apply':
                    from sheet_service import apply_candidate, apply_matching
                    task=json.loads(raw)
                    key=task['project']
                    candidate=candidates.get(task['candidate'])
                    if key not in projects or not candidate:
                        raise ValueError('工程或候选已过期，请重新导入或生成模型')
                    if 'batchRevision' in task:
                        g,refs=apply_matching(projects[key],task['part'],candidate,task['batchRevision'])
                    else:
                        g=apply_candidate(projects[key],task['part'],candidate)
                        refs=[next(p['ref'] for p in g['parts'] if p['id']==task['part'])]
                    g['simulation_sha256']=hashlib.sha256(json.dumps({k:v for k,v in g.items() if k!='simulation_sha256'},sort_keys=True,ensure_ascii=True).encode()).hexdigest()
                    projects[key]=g
                    result={'project':key,**g,'boundRefs':refs}
                else:
                    return self.send_error(404)
                self.reply(200,json.dumps(result,ensure_ascii=False).encode(),'application/json')
        except Exception as exc:
            self.reply(400,json.dumps({'error':str(exc)},ensure_ascii=False).encode(),'application/json')

    def design(self,raw):
        from designlab.api import WRITES
        if self.headers.get('X-RC-Lab')!='design' or self.headers.get_content_type()!='application/json':
            raise ValueError('请使用本机设计验证页')
        action=self.path.removeprefix('/design/')
        req=json.loads(raw)
        if not isinstance(req,dict):
            raise ValueError('请提供有效的项目设置。')
        key=req.get('project')
        if key is not None and not isinstance(key,str):
            raise ValueError('工程标识无效。')
        from designlab.static_studies import ACTIONS, PREFIX, Shelf
        snapshot=isinstance(key,str) and key.startswith(PREFIX)
        if action in ACTIONS:
            confirmed=self.headers.get('X-RC-Study')=='confirm'
            if action!='study_save':
                return self.json_reply(Shelf().action(action,req,confirmed=confirmed))
            if not confirmed:
                raise ValueError('请在本机确认保存复算副本。')
        if snapshot:
            saved_graph=Shelf().project(key,action,req)
        if action in WRITES and self.headers.get('X-RC-Review')!='confirm':
            raise ValueError('请在模型预览页确认本次操作。')
        if action=='live':
            with post_lock:
                graph=projects.get(key)
            return self.json_reply(live_sessions.apply(graph,req))
        if action in ('demo','static_demo'):
            if action=='static_demo':
                if req.get('example')=='coverage':
                    from designlab.static_coverage import demo
                elif req.get('example')=='protection':
                    from designlab.static_clamps import demo
                elif req.get('example')=='network':
                    from designlab.network_example import demo
                elif req.get('example')=='regulation':
                    from designlab.ldo_example import demo
                else:
                    from designlab.static_plan import demo
                graph=demo()
            else:
                sample=ROOT/'examples'/'Datasheet-rectifier.eprj'
                graph=parse_project(sample.read_bytes())
                graph['source_sha256']=hashlib.sha256(sample.read_bytes()).hexdigest()
            with post_lock:
                key=secrets.token_urlsafe(16)
                projects[key]=graph
                if len(projects)>16:projects.popitem(last=False)
            return self.json_reply(dict(project=key))
        if not design_slots.acquire(timeout=6):
            return self.json_reply({'error':'设计验证任务较多，请稍后重试。'},503)
        try:
            def send(graph):
                data=json.dumps(dict(action=action,request=req,graph=graph),ensure_ascii=False).encode()
                worker=subprocess.run([sys.executable,'-B','-m','designlab.api'],input=data,
                           capture_output=True,cwd=ROOT,timeout=425 if req.get('ai') and req.get('online') else 210)
                if worker.returncode or not worker.stdout:
                    raise ValueError('仿真进程意外结束，原工程未改动。请检查模型及求解器。')
                result=json.loads(worker.stdout)
                if 'error' in result:
                    raise ValueError(result['error'])
                return result
            if action in WRITES:
                with post_lock:
                    graph=projects.get(key)
                    result=send(graph)
                    projects[key]=result.pop('graph')
                    result['bound']={'project':key,**projects[key]}
            else:
                if snapshot:
                    graph=saved_graph
                else:
                    with post_lock:
                        graph=projects.get(key)
                result=send(graph)
            return self.json_reply(result)
        finally:
            design_slots.release()

    def json_reply(self, data, status=200):
        return self.reply(status,json.dumps(data,ensure_ascii=False,allow_nan=False).encode('utf8'),
                          'application/json; charset=utf-8')

    def import_archive(self,raw):
        from import_eprj3 import schematic_groups,select_schematic
        from lab_control import convert
        if self.path.endswith('/group'):
            request=json.loads(raw)
            with post_lock:
                stored=converted_documents.pop(request['ticket'],None)
            if not stored:raise ValueError('图纸选择已失效，请重新导入归档')
            doc,source=stored
            chosen=request['schematicGroup']
        else:
            if not archive_slot.acquire(blocking=False):
                raise ValueError('嘉立创正在转换另一份归档，请稍候')
            try:
                doc=convert(raw,'.'+self.path.rsplit('/',1)[1])
            except FileNotFoundError:
                raise ValueError('导入 .epro/.epro2 需要安装嘉立创 EDA 专业版并将 lceda-pro 加入 PATH') from None
            finally:
                archive_slot.release()
            source=hashlib.sha256(raw).hexdigest()
            groups=schematic_groups(doc)
            if len(groups)>1:
                ticket=secrets.token_urlsafe(16)
                with post_lock:
                    converted_documents[ticket]=(doc,source)
                    if len(converted_documents)>2:converted_documents.popitem(last=False)
                return self.json_reply(dict(schematicGroups=groups,ticket=ticket))
            chosen=groups[0]['name']
        return self.use_schematic(select_schematic(doc,chosen),source)

    def import_schematic(self, raw):
        from native_eda import import_web_document
        editor = self.path.startswith('/editor/')
        doc = import_web_document(self.path[-5:], raw, editor=editor)
        if 'schematicGroups' in doc:
            return self.json_reply(doc)
        if editor:
            return self.json_reply({'doc': doc})
        return self.use_schematic(doc,hashlib.sha256(raw).hexdigest())

    def use_schematic(self,doc,source):
        from editor_topology import compile_document
        from recover_models import restore_verified
        graph = restore_verified(compile_document(doc))
        if doc.get('_boardConnectivity'):
            from designlab.board_link import attach_checked
            attach_checked(graph,doc['_boardConnectivity'],doc.get('_boardDigest') or source)
        graph['editorPageNames'] = {page['id']:page['name'] for page in doc['pages']}
        graph['importWarnings'] = doc.get('importWarnings', [])
        if doc.get('schematicGroup'):
            graph['schematicGroup'] = doc['schematicGroup']
        if len(doc['pages']) == 1:
            page = doc['pages'][0]
            graph['editorDrawing'] = {k:page.get(k, []) for k in ('labels','notes','junctions')}
        graph['source_sha256'] = source
        with post_lock:
            key = secrets.token_urlsafe(16)
            projects[key] = graph
            if len(projects)>16:
                projects.popitem(last=False)
        return self.json_reply({'project':key, **graph})

    def model_lab(self, raw):
        if not model_lab_slots.acquire(blocking=False):
            return self.json_reply({'error':'建模实验室正在处理其他请求，请稍后重试。'},503)
        try:
            operation=self.path.rsplit('/',1)[-1]
            worker=subprocess.run([sys.executable,'-B',str(ROOT/'model_lab_worker.py'),operation],
                                  input=raw,capture_output=True,cwd=ROOT,timeout=240)
        except subprocess.TimeoutExpired:
            return self.json_reply({'error':'建模计算超时，请重试或使用本地资料。'},504)
        finally:
            model_lab_slots.release()
        if worker.returncode or not worker.stdout:
            return self.json_reply({'error':'建模进程未正常完成。'},502)
        result=json.loads(worker.stdout)
        if 'worker_error' in result:
            raise ValueError(result['worker_error'])
        if operation in ('build','reuse') and result['status']=='model_ready':
            task=json.loads(raw)
            with post_lock:
                if not result['spec'].get('lab_only'):
                    token=secrets.token_urlsafe(16)
                    candidates[token]=result
                    if len(candidates)>32:candidates.popitem(last=False)
                    result=result|{'candidate':token}
                graph=projects.get(task.get('project')) if isinstance(task.get('project'),str) else None
            if task.get('project') and task.get('part'):
                from sheet_service import binding_preview
                result['binding_preview']=binding_preview(graph,task['part'],result)
        return self.json_reply(result)

    def rc_match(self, key, board):
        from pcb_trace import match_rc
        if key=='demo:i2c':
            from contest_circuit import load_fixture, digest
            fixture=load_fixture('i2c')
            graph=fixture['graph']|{'source_sha256':digest(fixture['source_files'])}
        else:
            with post_lock:
                graph=projects.get(key)
            if graph is None:
                raise ValueError('原理图会话已过期，请重新导入')
        return match_rc(graph,board)

    def diagnose(self, raw):
        request=json.loads(raw)
        api=request.pop('api',None) if isinstance(request,dict) else None
        if api is not None:
            from ai_provider import configuration
            if request.get('provider')!='api' or request.get('mode'):
                raise ValueError('仅在 API 规划模式下填写服务信息')
            if isinstance(api,dict) and set(api)=={'saved'} and isinstance(api['saved'],str):
                from api_settings import active
                api=active(identifier=api['saved'])
            configuration(api)
        if not isinstance(request,dict) or set(request)-{'question','project','demo','provider','mode','settings'} or any(
                not isinstance(v,str) for v in request.values()):
            raise ValueError('请提交工程编号或示例、问题和模型选项')
        if bool(request.get('project'))==bool(request.get('demo')):
            raise ValueError('请仅选择一个工程来源')
        if request.get('provider','rules') not in ('rules','codex_astra','codex_profile','api'):
            raise ValueError('未知的规划方式')
        with post_lock:
            graph=projects.get(request.get('project'))
            if request.get('project') and not graph:
                raise ValueError('工程已失效，请在工作台重新导入。')
            if self.path=='/agent/context':
                if not graph:
                    raise ValueError('缺少工作台工程')
                from passive_sections import discover
                from mixed_lab import brief
                return self.json_reply(dict(sheet=graph.get('sheet'),pcb=bool(graph.get('pcb')),
                                            modules=[] if graph.get('pcb') else discover(graph),chips=brief(graph),
                                            parts=len(graph.get('parts',[])),
                                            fills=graph.get('pcb',{}).get('sheet_fills',[]),
                                            pads=[dict(name=p['ref']+'.'+p['number'],net=p['net'])
                                                  for p in graph.get('pcb',{}).get('pads',[]) if p.get('ref')]))
            payload=json.dumps(dict(request=request,graph=graph,api=api),ensure_ascii=False).encode()
        if not agent_slots.acquire(blocking=False):
            return self.json_reply({'error':'诊断助手正在运行，请稍后再试。'},503)
        try:
            worker=subprocess.run([sys.executable,'-B',str(ROOT/'simulation_agent.py')],
                                  input=payload,capture_output=True,cwd=ROOT,timeout=180)
        except subprocess.TimeoutExpired:
            return self.json_reply({'error':'本次诊断超时，请缩小检查范围或选择规则模式。'},504)
        finally:
            agent_slots.release()
        if worker.returncode:
            raise ValueError('诊断进程异常，请核对仿真环境。')
        result=json.loads(worker.stdout)
        if 'error' in result:
            raise ValueError(result['error'])
        result['run_id']=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+secrets.token_hex(4)
        write_record(ROOT/'runs'/'agent'/(result['run_id']+'.json'),result)
        return self.json_reply(result)

    def sweep(self, raw):
        task=json.loads(raw)
        with post_lock:
            graph=projects[task.pop('project')]
        if task.get('analysis')=='pcb_trace':
            schematic=task.pop('schematic',None)
            if 'pcb' not in graph or set(task)!={'analysis','trace'}:
                raise ValueError('走线分析需要已导入的 PCB 和明确工况')
            graph={'pcb':graph['pcb'],'source_sha256':graph['source_sha256']}
            if schematic:
                match=self.rc_match(schematic,graph['pcb'])
                if any(task['trace'].get(k)!=match[k] for k in ('source','load','net')):
                    raise ValueError('原理图端点与本轮 PCB 所选路径不一致')
                match['modified']=any(task['trace'].get(k)!=match[k] for k in ('resistance_ohm','load_pf'))
                graph['matched_rc']=match
        elif 'pcb' in graph:
            if graph.get('issues'):
                raise ValueError('；'.join(graph['issues'][:12]))
            graph={key:value for key,value in graph.items() if key!='pcb'}
        task['graph']=graph
        if not sweep_slots.acquire(blocking=False):
            return self.json_reply({'error':'仿真工作台正在求解，请稍后重试。'},503)
        try:
            worker=subprocess.run([sys.executable,str(ROOT/'solver.py')],input=json.dumps(task),
                                  capture_output=True,text=True,encoding='utf8',timeout=25)
        except subprocess.TimeoutExpired:
            return self.json_reply({'error':'ngspice 求解超时。'},504)
        finally:
            sweep_slots.release()
        if worker.returncode:raise ValueError('ngspice 进程异常终止')
        result=json.loads(worker.stdout)
        if 'error' in result:raise ValueError(result['error'])
        run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+secrets.token_hex(4)
        result['run_id']=run_id
        evidence={'task':task,'result':result,
                  'columns':result.get('columns',['Hz','gain_dB','Vin_real','Vin_imag','Vout_real','Vout_imag'])}
        write_record(ROOT/'runs'/(run_id+'.json'),evidence)
        return self.json_reply(result)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=8767)
    args=parser.parse_args()
    server=LocalServer(('127.0.0.1',args.port),Handler)
    print(f'RC Lab: http://127.0.0.1:{args.port}',flush=True)
    server.serve_forever()
