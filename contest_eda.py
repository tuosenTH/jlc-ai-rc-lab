"""Local read-only EasyEDA Pro CLI adapter. No HTTP endpoint, no arbitrary JS input.
Only a private staged copy is ever opened. Explicit --reuse-current may read the
current canvas of an exact matching session, but never opens a tab, activates or closes it.
"""
from pathlib import Path
import argparse, hashlib, json, os, re, shutil, stat, subprocess, sys, tempfile

LIMIT = 32 * 1024 * 1024
SIDECARS = {'.esch2','.epcb2','.ecfg','.evar','.epan2','.esym2','.efoo2','.edev2','.eprj3'}
def digest(b): return hashlib.sha256(b).hexdigest()

def plain(path):
    s=path.lstat()
    if path.is_symlink() or getattr(s,'st_file_attributes',0) & getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',1024):
        raise ValueError('链接或重解析点不作为输入：'+path.name)
    return path

def snapshot(which):
    p=plain(Path(which).absolute())
    if p.is_dir():
        options=[f for f in p.iterdir() if f.suffix.lower()=='.eprj3' and f.is_file()]
        if len(options)!=1: raise ValueError('请选择恰有一个 .eprj3 清单的工程目录')
        p=plain(options[0])
    if not p.is_file() or p.suffix.lower() not in ('.eprj3','.eprj2','.eprj'):
        raise ValueError('请选择原生 .eprj/.eprj2/.eprj3 工程或工程根目录')
    files={};total=0
    def put(q):
        nonlocal total
        plain(q)
        if not q.is_file() or len(files)>=1024 or q.stat().st_size+total>LIMIT: raise ValueError('非普通文件或超出工程大小限制')
        with q.open('rb') as f: raw=f.read(LIMIT-total+1)
        total+=len(raw)
        if total>LIMIT:raise ValueError('超过 32 MiB 限制')
        files[q.relative_to(p.parent).as_posix()]=raw
    put(p)
    if p.suffix.lower()=='.eprj3':
        for group in ('sch','pcb','panel','lib','library'):
            base=p.parent/group
            if not base.exists():continue
            plain(base)
            for top,ds,fs in os.walk(base,followlinks=False):
                for n in ds: plain(Path(top)/n)
                for n in fs:
                    q=Path(top)/n
                    if q.suffix.lower() in SIDECARS: put(q)
    return p,files

def inspect_project(which, group=None):
    p,files=snapshot(which)
    if p.suffix.lower()!='.eprj3':
        from editor_topology import compile_document
        if p.suffix.lower()=='.eprj2':
            from import_eprj2 import import_eprj2
            doc=import_eprj2(files[p.name])
        else:
            from editor_interop import import_eprj
            doc=import_eprj(files[p.name])
        g=compile_document(doc)
        return {'format':p.suffix,'name':p.name,'sha256':digest(files[p.name]),'parts':[{'ref':x['ref'],'value':x['value'],'pins':dict(zip(x['pin_numbers'],x['nets'])),'page':x.get('pageId')} for x in g['parts']],'issues':g.get('issues',[]),'sheets':[{'id':s['id'],'name':s['name']} for s in doc['pages']],'note':'索引以外的板、PCB 信息请用官方 CLI export 查看'}
    idx=json.loads(files[p.name].decode('utf-8-sig'))
    from import_eprj3 import import_eprj3, schematic_groups, select_schematic
    from editor_topology import compile_document
    doc=import_eprj3({k:v for k,v in files.items() if k.lower().endswith(('.esch2','.eprj3','.evar','.ecfg'))})
    groups=schematic_groups(doc)
    if group is None and len(groups)>1:
        return {'format':p.suffix,'name':doc['name'],'schematicGroups':groups,
                'note':'请用 --group 指定一个原理图组，再核对网络。'}
    doc=select_schematic(doc,group if group is not None else groups[0]['name'])
    graph=compile_document(doc)
    profile=idx.get('profile',{})
    def view(k):
        return [{'id':uid,'name':v.get('name') or v.get('title') or uid, 'parent':v.get('board') or v.get('schematic_uuid')} for uid,v in (profile.get(k) or {}).items()]
    ids={page['id'].removeprefix('s_') for page in doc['pages']}
    sheets=[item for item in view('sheets') if item['id'] in ids]
    if not sheets:
        sheets=[{'id':page['id'].removeprefix('s_'),'name':page['name'],'parent':doc['schematicGroup']} for page in doc['pages']]
    return {'format':p.suffix,'name':doc['name'],'boards':view('boards'),'schematics':view('schematics') or groups,
            'schematicGroup':doc['schematicGroup'],'sheets':sheets,'pcbs':view('pcbs'),
            'files':{k:digest(v) for k,v in files.items()},'wires':len(graph['wires']),
            'parts':[{'ref':x['ref'],'value':x.get('value',''),'pins':dict(zip(x['pin_numbers'],x['nets'])),'page':x.get('pageId')} for x in graph['parts']],
            'issues':graph.get('issues',[])}

def protel(s):
    """Protel2 component sections plus pin-number-to-net map, independent of viewer geometry."""
    if not s.lstrip('\ufeff\r\n ').startswith('PROTEL NETLIST 2.0'):raise ValueError('需要嘉立创导出的 Protel2 网表')
    comps={};pins={}
    for b in re.findall(r'(?ms)^\[\s*?\n(.*?)^\]\s*$',s.replace('\r','')):
        lines=b.splitlines();ref=lines[lines.index('DESIGNATOR')+1].strip()
        i=lines.index('Value')+1 if 'Value' in lines else None
        if ref in comps: raise ValueError('重复位号 '+ref)
        comps[ref]=lines[i].strip() if i is not None else ''
        pins[ref]={}
    for b in re.findall(r'(?ms)^\(\s*?\n(.*?)^\)\s*$',s.replace('\r','')):
        name,*rest=b.strip().splitlines();name=name.strip()
        for line in rest:
            if not line.strip():continue
            endpoint=line.split()[0]
            if '-' not in endpoint:raise ValueError('不认识网表引脚 '+endpoint)
            ref,pin=endpoint.rsplit('-',1)
            if ref not in pins: raise ValueError('缺少元件 '+ref)
            if pin in pins[ref] and pins[ref][pin]!=name:raise ValueError('引脚重接 '+endpoint)
            pins[ref][pin]=name
    if not comps or not any(pins.values()):raise ValueError('网表不含连接的元件引脚')
    return {r:{'value':v,'pins':pins[r]} for r,v in comps.items()}

def parity(parts,reference,check_values=True):
    actual={p['ref']:{'value':p['value'],'pins':p['pins']} for p in parts}
    if len(actual)!=len(parts):raise ValueError('重复位号：请按板/图组分别比对')
    differences=[]
    for r in sorted(actual.keys()|reference.keys()):
        a=actual.get(r); b=reference.get(r)
        if not a or not b: differences.append({'ref':r,'missingFrom':'native' if not a else 'official'});continue
        if a['pins']!=b['pins']: differences.append({'ref':r,'nativePins':a['pins'],'officialPins':b['pins']})
        if check_values and a['value']!=b['value']:
            from circuit import magnitude
            try:
                def val(v):
                    kind=r[0].upper()
                    if kind=='L':
                        if str(v).endswith(('f','F')):raise ValueError('invalid H unit')
                        v=str(v).removesuffix('H')
                    return magnitude(v,kind)
                equal=bool(re.fullmatch(r'[RCL]\d+',r,re.I)) and abs(val(a['value'])-val(b['value']))<=1e-12*max(abs(val(a['value'])),1e-100)
            except (ValueError,TypeError,KeyError):equal=False
            if not equal:differences.append({'ref':r,'nativeValue':a['value'],'officialValue':b['value']})
    return {'match':not differences,'checkedComponents':len(reference),'checkedPins':sum(len(x['pins']) for x in reference.values()),'differences':differences}

def cli(*args,timeout=65):
    exe=shutil.which('lceda-pro') or shutil.which('easyeda-pro')
    if not exe:raise RuntimeError('未安装嘉立创 EDA 专业版命令行')
    result=subprocess.run([exe,*args],capture_output=True,timeout=timeout,stdin=subprocess.DEVNULL)
    try:j=json.loads(result.stdout.decode('utf-8-sig').strip())
    except (UnicodeError,ValueError):raise RuntimeError('CLI 未返回 JSON: '+result.stderr.decode('utf-8','replace')[:180])
    if result.returncode or not j.get('ok'):raise RuntimeError(str(j.get('error','EDA CLI 失败'))[:600])
    return j['value']

TREE="""const {path}=__CLI__.args;
const ready=await eda.dmt_Project.waitForReady(path,10000);
const state=await eda.dmt_Project.getReadyState(path);
const current=await eda.dmt_Project.getCurrentProjectInfo();
const active=await eda.dmt_SelectControl.getCurrentDocumentInfo();
const trim=a=>(a||[]).map(o=>({id:o.uuid,name:o.name||o.title||'',parent:o.parentSchematicUuid||o.boardUuid||null}));
return {ready,state,hasCurrent:!!current,active:active?{id:active.uuid,project:active.parentProjectUuid}:null,boards:trim(await eda.dmt_Board.getAllBoardsInfo()),schematics:trim(await eda.dmt_Schematic.getAllSchematicsInfo()),sheets:trim(await eda.dmt_Schematic.getAllSchematicPagesInfo()),pcbs:trim(await eda.dmt_Pcb.getAllPcbsInfo())};"""
EXPORT="""const {id,kind,reuse}=__CLI__.args;
const current=await eda.dmt_SelectControl.getCurrentDocumentInfo();
const tab=reuse?(current?.uuid===id?current.tabId:null):await eda.dmt_EditorControl.openDocument(id);
if(!tab || !await eda.dmt_EditorControl.waitForDocumentReady(tab,15000)) throw Error('document-not-ready');
if(kind!=='pcb'){
const r=await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:12000});
if(!r.ok)throw Error('schematic-not-consistent');}
const f=kind==='pcb'?await eda.pcb_ManufactureData.getNetlistFile('rc-lab','Protel2'):kind==='simulation'?await eda.sch_ManufactureData.getSimulationNetlistFile('rc-lab','Ngspice'):await eda.sch_ManufactureData.getNetlistFile('rc-lab','Protel2');
if(reuse && (await eda.dmt_SelectControl.getCurrentDocumentInfo())?.uuid!==id)throw Error('active-document-changed');
if(!f||!f.size)throw Error('no-netlist-returned');
if(f.size>1048576)throw Error('netlist-exceeds-1MiB');
return {name:f.name,text:await f.text()};"""
def checked(cmd,sid,args=None):
    c=['invoke','--session',sid,'--timeout','32000','--code',cmd]
    if args:c+=['--args',json.dumps(args,ensure_ascii=False)]
    return cli(*c,timeout=45)

def collect(path,sid,sheet,pcb,reuse=False):
    tree=checked(TREE,sid,{'path':str(path)})
    out={'tree':tree,'sessionMode':'read-current-only' if reuse else 'private-headless-snapshot','exports':{}}
    for key,kind,sel in [('sheets','schematic',sheet),('sheets','simulation',sheet),('pcbs','pcb',pcb)]:
        items=tree[key];active=(tree.get('active') or {}).get('id')
        if sel is not None:items=[x for x in items if x['id']==sel]
        if reuse:items=[x for x in items if x['id']==active]
        if len(items)!=1 or not tree['hasCurrent']:
            msg=('EDA 会话未加载工程，状态 '+str(tree.get('state'))) if not tree['hasCurrent'] else ('当前标签不匹配（未切换）' if reuse else ('未匹配到文档' if not items else '多个文档；请指定 UUID'))
            out['exports'][kind]={'status':'unavailable','reason':msg};continue
        try:
            doc=checked(EXPORT,sid,{'kind':kind,'id':items[0]['id'],'reuse':reuse})
            txt=doc['text'];item={'file':doc['name'],'text':txt,'sha256':digest(txt.encode()),'documentId':items[0]['id']}
            if kind!='simulation':item['components']=protel(txt)
            elif not re.search(r'(?im)^\s*[RCLVDIQMXB]\S*\s+\S+\s+\S+',txt):raise ValueError('官方仿真网表只含头尾/注释，未生成器件，不能作为仿真证据')
            item['status']='exported';out['exports'][kind]=item
        except (ValueError,RuntimeError,subprocess.TimeoutExpired) as e:out['exports'][kind]={'status':'unavailable','reason':str(e)}
    return out

def live(which,sheet=None,pcb=None,reuse=False):
    p,files=snapshot(which)
    if reuse:
        def same(x):
            return x.get('status')=='alive' and x.get('path') and os.path.normcase(str(Path(x['path']).absolute()))==os.path.normcase(str(p))
        matches=[x for x in cli('session','list') if same(x)]
        if len(matches)!=1:raise ValueError('未找到唯一匹配此工程路径的活动会话；未访问其他会话')
        return collect(p,matches[0]['sessionId'],sheet,pcb,True)
    tmp=tempfile.TemporaryDirectory(prefix='rc-lab-eda-',ignore_cleanup_errors=True)
    try:
        d=Path(tmp.name)
        for k,b in files.items():
            q=d/k;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(b)
        staged=d/p.name
        opened=cli('open','--headless','true','--path',str(staged),timeout=90)
        if not isinstance(opened,dict) or opened.get('headless') is not True or os.path.normcase(str(opened.get('path','')))!=os.path.normcase(str(staged)):
            raise RuntimeError('EDA 未确认隔离副本和后台会话，不进行访问或关闭操作')
        sid=opened.get('sessionId','')
        if not isinstance(sid,str) or not re.fullmatch(r'[a-zA-Z0-9._:-]{1,160}',sid):raise RuntimeError('未获得新建副本的 sessionId')
        try:return collect(staged,sid,sheet,pcb)
        finally:cli('session','close','--session',sid,'--destroy','true',timeout=45)
    finally:
        tmp.cleanup()
        if Path(tmp.name).exists():print('提示：EDA 仍持有后台临时副本句柄，未强行终止 EDA；原文件未变更。',file=sys.stderr)

def main():
    ap=argparse.ArgumentParser(description=__doc__);sub=ap.add_subparsers(dest='cmd',required=True)
    for cmd in ('inspect','compare','export'):
        p=sub.add_parser(cmd);p.add_argument('project')
        if cmd in ('inspect','compare'):p.add_argument('--group',help='指定多组工程中的原理图组名称')
        if cmd=='compare':p.add_argument('protel',type=Path)
        if cmd=='export':
            p.add_argument('--sheet');p.add_argument('--pcb');p.add_argument('--reuse-current',action='store_true',help='仅限同路径的活动 EDA 会话，不激活/切换/关闭任何用户标签')
    a=ap.parse_args()
    if a.cmd=='export':
        out=live(a.project,a.sheet,a.pcb,a.reuse_current)
    else:
        out=inspect_project(a.project,a.group)
        if a.cmd=='compare':
            if 'schematicGroups' in out:
                raise ValueError('核对网表前请指定 --group，可选组为 '+ '、'.join(g['name'] for g in out['schematicGroups']))
            out=parity(out['parts'],protel(a.protel.read_text(encoding='utf-8-sig')))
    print(json.dumps(out,ensure_ascii=False,indent=2))
    return int(out.get('match',True) is False or (a.cmd=='export' and not any(x['status']=='exported' for x in out['exports'].values())))
if __name__=='__main__':
    try:sys.exit(main())
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError) as e:print(str(e),file=sys.stderr);sys.exit(2)

