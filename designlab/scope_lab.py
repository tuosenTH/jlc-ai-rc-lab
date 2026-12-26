"""Stage B. Only structured edits on the fingerprinted, read-only scope fixture."""
from copy import deepcopy
import csv
import io
import json
import math
import subprocess
import sys
import threading
from zipfile import ZipFile, ZIP_DEFLATED

from .scope_sheet import SOURCE, SNAP_HASH, ROOT, compact, sha, extract, read_snapshot
from chip_sections import inspect, stage
from device_params import validate_value

POINTS = {'TP6':2, 'TP7':3, 'TP8':1}
MODELS = {'TL072':1.5, 'test':1.0}
FIXED = dict(rails_V=[5,-5],reference='AGND',input='U5.3',hz=1000,amplitude_V=.25,bias_V=0,
             temperature_C=27,initial='DC operating point',load_ohm=100000,probe='ideal DC',
             assembly={'C10':'NC','C11':'NC','R16':'0 Ω • outside fixture'},
             cuts=['SW3.2','U1.28','U4.2','C11'],events=[])
TOL = dict(time_s=1e-12, voltage_V=1e-8)
FORMAT = 'RC-Lab.U5/1'
LIMIT = 16
_snapshot = None
_gate = threading.BoundedSemaphore(2)


def set_sheet(sheet):
    global _snapshot
    if sha(compact(sheet).encode())!=SNAP_HASH:
        raise ValueError('图纸版本与验收样例不匹配')
    _snapshot = sheet
    return sheet


def sheet():
    return _snapshot or set_sheet(read_snapshot())


def validate_edit(edit):
    if set(edit)!=set(('R15','R4','model','load')):
        raise ValueError('只允许修改 R15、R4、模型和负载确认状态')
    if edit['model'] not in MODELS or type(edit['load'])!=bool:
        raise ValueError('模型或负载状态无效')
    for k in ('R15','R4'):
        v=edit[k]
        if type(v) not in (float,int) or not 1<=v<=100 or v!=round(v,3):
            raise ValueError('电阻范围为 1–100 kΩ，最小步进 1 Ω')
    return edit


def prepare(parts,edit):
    validate_edit(edit)
    if not edit['load']:
        raise ValueError('待补条件：TP8 缺少 100 kΩ 输出负载，反馈级及其上游负载须重新确认。')
    graph={'parts':deepcopy(parts)}
    for k in ('R15','R4'):
        [p]=[p for p in graph['parts'] if p['ref']==k and p['kind']=='R']
        p['value']=validate_value(p,str(round(edit[k]*1000))+'Ω')
    [m]=[m for m in inspect(graph)['modules'] if m['ref']=='U5' and m['mode']=='cascade']
    values={v['ref']:v['value'] for v in (m['feedback'],m['leg'],*m['divider'])}
    if (m['model']!='TL072' or m['high_V']!=5 or m['low_V']!=-5 or m['caps'] or
        values!={'R4':round(edit['R4']*1000),'R15':round(edit['R15']*1000),'R8':10000,'R13':20000}
        or [d['to'] for d in m['divider']]!=['AGND','+5V']):
        raise ValueError('两级网络或参数传递不一致')
    nets={p['ref']:p['nets'] for p in parts if p['ref'] in POINTS}
    for ref,pin in zip(POINTS,('3','1','7')):
        if nets.get(ref)!=[m['pins'][pin][1]]:
            raise ValueError(ref+' 与 U5 连接不一致')
    return m


def readings(rows):
    stable=[r for r in rows if r[0]>=.002]
    # Interpolate just the integration boundary. Keep actual samples for Vpp.
    first=stable[0]
    prev=rows[len(rows)-len(stable)-1]
    f=(.002-prev[0])/(first[0]-prev[0])
    edge=[.002]+[a+(b-a)*f for a,b in zip(prev[1:],first[1:])]
    interval=[edge,*stable]
    readings={}
    for ref,i in POINTS.items():
        vals=[r[i] for r in stable]
        mean=sum((a[i]+b[i])*(b[0]-a[0])/2 for a,b in zip(interval,interval[1:]))/(stable[-1][0]-.002)
        readings[ref]=dict(min=min(vals),max=max(vals),vpp=max(vals)-min(vals),mean=mean)
    return readings


def calculate(parts,edit):
    module=prepare(parts,edit)
    margin=MODELS[edit['model']]
    c=stage(module,{k:FIXED[k] for k in ('hz','amplitude_V','bias_V')},fixture_margin=margin)['cases'][0]
    rows=c['waveform']['rows']
    clipping=[]
    previous=None
    for t,_,_,_,buf,dom in rows:
        sign=1 if dom>buf+1e-8 else -1 if dom<buf-1e-8 else 0
        if sign:
            if sign!=previous:
                clipping.append(dict(start=t,end=t,sign=sign))
            clipping[-1]['end']=t
        previous=sign
    m=c['metrics']
    ceiling=5-margin
    m.update(ceiling=ceiling,headroom=min(ceiling-m['max_V'],m['min_V']+ceiling),
             vref=50/(10+edit['R4']),clipping=clipping)
    c.update(edit=edit,points=readings(rows),conditions=FIXED,source=SOURCE,
             modelHash=sha(c['netlist'].split('.subckt')[1].split('.ends')[0].encode()))
    return c


def solve_many(edits,snapshot):
    if not 1<=len(edits)<=LIMIT:
        raise ValueError('每个工程最多 16 次采集')
    for edit in edits:
        validate_edit(edit)
    # Run ngspice in a short-lived process. Never execute decks from archives.
    request=compact([snapshot['parts'],edits]).encode()
    child=subprocess.run([sys.executable,'-B','-X','utf8','-m','designlab.scope_lab'],cwd=ROOT,
                         input=request,capture_output=True,timeout=45)
    if child.returncode:
        raise ValueError('求解失败。'+child.stderr.decode(errors='replace').strip()[-320:])
    return json.loads(child.stdout)


def validate_state(state,count):
    if set(state)!={'edit','index','view','probes','instrument','trace','cursor','hidden','wires','route'}:
        raise ValueError('工程状态字段不完整')
    validate_edit(state['edit'])
    idx=state['index']
    if type(idx)!=int or not -1<=idx<count or (count and idx<0):
        raise ValueError('历史索引无效')
    def coords(a,n):
        return isinstance(a,list) and len(a)==n and all(type(v) in (float,int) and abs(v)<10000 for v in a)
    if not coords(state['view'],4) or min(state['view'][2:])<20 or not coords([state['cursor']],1) or not 0<=state['cursor']<=.004:
        raise ValueError('视口或游标无效')
    if state['instrument'] is not None and not coords(state['instrument'],2):
        raise ValueError('仪器位置无效')
    if state['route'] not in ('probe','wire') or state['trace'] not in (*POINTS,'all') or type(state['hidden'])!=bool:
        raise ValueError('测量方式无效')
    wires=state['wires']
    if (not isinstance(state['probes'],list) or len(state['probes'])>3 or not set(state['probes'])<=POINTS.keys()
        or set(wires)!={'CH1','CH2','CH3','COM'} or wires['COM'] not in ('AGND',None)
        or any(wires[ch] not in (*POINTS,None) for ch in ('CH1','CH2','CH3'))
        or (not state['instrument'] and any(wires.values()))):
        raise ValueError('测点或仪器接线无效')


def bundle(req,snapshot):
    history=req['history']
    if len(history)>LIMIT:
        raise ValueError('采集数量超限')
    validate_state(req['state'],len(history))
    meta=dict(format=FORMAT,source=SOURCE,snapshot=SNAP_HASH,tolerance=TOL,conditions=FIXED,
              state=req['state'],count=len(history))
    files={'project.json':compact(meta).encode(),'sheet.json':compact(snapshot).encode()}
    for i,record in enumerate(history):
        case=json.loads(record)
        validate_edit(case['edit'])
        if case['source']!=SOURCE or case['conditions']!=FIXED:
            raise ValueError('历史版本或工况不一致')
        prefix=f'runs/{i+1:02}'
        stream=io.StringIO(newline='')
        writer=csv.writer(stream)
        writer.writerow(case['waveform']['columns'])
        writer.writerows(case['waveform']['rows'])
        files[prefix+'.csv']=stream.getvalue().encode()
        files[prefix+'.json']=record.encode()
        files[prefix+'.cir']=case['netlist'].encode('ascii')
        files[prefix+'.log']='\n'.join(case['log']).encode()
    buf=io.BytesIO()
    with ZipFile(buf,'w',compression=ZIP_DEFLATED) as z:
        z.writestr('manifest.json',compact({n:sha(b) for n,b in files.items()}))
        for n,b in files.items():
            z.writestr(n,b)
    return buf.getvalue()


def replay(raw):
    with ZipFile(io.BytesIO(raw)) as z:
        if len(z.infolist())>67 or sum(i.file_size for i in z.infolist())>24<<20:
            raise ValueError('复算包体积或文件数量超限')
        manifest=json.loads(z.read('manifest.json'))
        if sorted(z.namelist())!=sorted([*manifest,'manifest.json']) or 'manifest.json' in manifest:
            raise ValueError('清单与文件不一致')
        files={n:z.read(n) for n in manifest}
        if {k:sha(v) for k,v in files.items()}!=manifest or manifest['sheet.json']!=SNAP_HASH:
            raise ValueError('校验失败，保留原实验')
    meta=json.loads(files['project.json'])
    count=meta['count']
    if (meta['format']!=FORMAT or meta['source']!=SOURCE or meta['snapshot']!=SNAP_HASH or
        meta['conditions']!=FIXED or meta['tolerance']!=TOL or type(count)!=int or not 0<=count<=LIMIT):
        raise ValueError('不兼容的版本或工况')
    validate_state(meta['state'],count)
    snapshot=json.loads(files['sheet.json'])
    old=[json.loads(files[f'runs/{i+1:02}.json']) for i in range(count)]
    results=solve_many([c['edit'] for c in old],snapshot) if count else []
    diffs=[]
    for i,(prev,case) in enumerate(zip(old,results,strict=True),1):
        if (prev['netlist']!=case['netlist'] or files[f'runs/{i:02}.cir']!=case['netlist'].encode() or
            prev['conditions']!=FIXED or prev['modelHash']!=case['modelHash'] or prev['source']!=SOURCE or
            prev['waveform']['columns']!=case['waveform']['columns']):
            raise ValueError(f'记录 {i} 模型或网表已变化')
        rows=case['waveform']['rows']
        data=list(csv.reader(io.StringIO(files[f'runs/{i:02}.csv'].decode())))
        if data[0]!=case['waveform']['columns'] or [[float(x) for x in r] for r in data[1:]]!=prev['waveform']['rows']:
            raise ValueError('原始 CSV 与历史不一致')
        dt=dv=0.
        for a,b in zip(prev['waveform']['rows'],rows,strict=True):
            if not all(type(x) in (float,int) and math.isfinite(x) for x in a):
                raise ValueError('无效采样点')
            dt=max(dt,abs(a[0]-b[0]))
            dv=max(dv,*(abs(x-y) for x,y in zip(a[1:],b[1:],strict=True)))
        if dt>TOL['time_s'] or dv>TOL['voltage_V']:
            raise ValueError(f'记录 {i} 逐点差异超限')
        diffs.append(dict(rows=len(rows),max_dt=dt,max_dV=dv))
    return dict(sheet=set_sheet(snapshot),state=meta['state'],history=[compact(c) for c in results],diffs=diffs)


def handle(action,raw):
    if not _gate.acquire(False):
        raise ValueError('实验台正忙，请稍后重试')
    try:
        if action=='import':
            return set_sheet(extract(raw))
        if action=='sheet':
            return sheet()
        if action=='open':
            return replay(raw)
        if action=='run':
            return dict(record=compact(solve_many([json.loads(raw)],sheet())[0]))
        if action=='save':
            return bundle(json.loads(raw),sheet())
        raise ValueError('未知原图操作')
    finally:
        _gate.release()


if __name__=='__main__':
    if len(sys.argv)==2:
        from pathlib import Path
        print(compact(replay(Path(sys.argv[1]).read_bytes())['diffs']))
    else:
        parts,edits=json.load(sys.stdin)
        print(compact([calculate(parts,edit) for edit in edits]))
