"""Read native LCEDA-Pro text records. No extraction, SQLite, source execution or writes.

convert_esch2() also accepts the reconstructed current native records of an eprj2.
Native coordinates are scaled 2:1 and converted from y-up to the editor's y-down.
"""
from collections import Counter, defaultdict
import io
import json
import math
import re
from pathlib import PurePosixPath
from native_part_metadata import metadata_from_native

LIMIT = 32 << 20
MAX_ROWS = 160000
KEEP = {'SYMBOL': {'META', 'ATTR', 'PIN', 'PART', 'RECT'},
        'DEVICE': {'META'},
        'SCH_PAGE': None}
IGNORED_GRAPHICS = {'DOCHEAD','META','CANVAS','META_PLACEHOLDER','ELE_PLACEHOLDER','GROUP','POLY','POLYGON','RECT','ARC','CIRCLE','ELLIPSE','BEZIER','TABLE','OBJ','IMAGE','FILL','LAYER','PREFERENCE','FONTSTYLE','LINESTYLE'}
PAGE_KINDS = {'COMPONENT','ATTR','WIRE','LINE','JUNCTION','TEXT','NETLABEL','PORT'}
MAX_GROUP_TESTS = 3_000_000

def string(v, limit=160):
    return ' '.join(str(v if v is not None else '').split())[:limit]

def identifier(v, msg='标识', limit=90):
    if not isinstance(v,str) or not v.strip() or len(v)>limit or any(ord(c)<32 or ord(c)==127 for c in v):
        raise ValueError(msg+' 无效')
    return v

def number(v):
    if type(v) not in (int,float) or not math.isfinite(v) or abs(v)>2000000:
        raise ValueError('无效原理图坐标')
    return v

def point(x,y):
    return (round(2*number(x),5),round(-2*number(y),5))

def group_attrs(records):
    a=defaultdict(dict)
    for r in records.get('ATTR',{}).values():
        p,key=r.get('parentId'),r.get('key')
        if isinstance(p,str) and isinstance(key,str):
            a[p][key]=r.get('value')
    return a

def parse_native_records(data, *, graphics=False):
    """[(native doc type, uuid, {record type: {id: current payload}})].

    Empty bodies are native tombstones. Tickets are per document, not global.
    Ignore non-schematic libraries (BLOB/footprints/PCB) without decoding their bodies.
    """
    if not isinstance(data,bytes) or not 0<len(data)<=LIMIT:raise ValueError('原理图文件大小无效或超过 32 MiB')
    out=[];current=None;dt=None;order={};seen=set()
    for n,b in enumerate(io.BytesIO(data),1):
        if n>MAX_ROWS or len(b)>4<<20:raise ValueError('图纸记录数或单行长度超限')
        b=b.strip()
        if n==1:b=b.removeprefix(b'\xef\xbb\xbf')
        if not b:continue
        h,sep,body=b.partition(b'||')
        if not sep or len(h)>2048:raise ValueError(f'第 {n} 行不是原生图纸记录')
        try:
            h=json.loads(h)
            if not isinstance(h,dict) or not isinstance(h.get('type'),str):raise ValueError('记录头无效')
            t=h['type']
            body=body[:-1] if body.endswith(b'|') else body
            if t=='DOCHEAD':
                head=json.loads(body);dt=head['docType'];u=head['uuid']
                current=None;order={}
                if dt in KEEP:
                    identifier(u,'图纸或符号 ID')
                    if (dt,u) in seen:raise ValueError('同一原生文档出现多个快照，须先合并版本')
                    seen.add((dt,u));current=defaultdict(dict);out.append((dt,u,current))
                continue
            if dt is None:raise ValueError('记录前缺少 DOCHEAD')
            if current is None or (not (graphics and dt=='SYMBOL') and KEEP[dt] is not None and t not in KEEP[dt]):continue
            if not graphics and t in IGNORED_GRAPHICS and t!='META' and not (dt=='SYMBOL' and t=='RECT') and not (dt=='SCH_PAGE' and t in ('RECT','POLY','POLYGON','GROUP')):continue
            key=h.get('id')
            if key is None and t=='META':key='META'
            if not isinstance(key,str) or len(key)>2048:raise ValueError('记录 ID 无效')
            ticket=h.get('ticket',n)
            if type(ticket) is not int:raise ValueError('ticket 无效')
            old=order.get((t,key))
            if old is not None and old>ticket:continue
            order[t,key]=ticket
            if not body:current[t].pop(key,None);continue
            obj=json.loads(body)
            if not isinstance(obj,dict):raise ValueError('记录正文无效')
            current[t][key]=obj
        except (ValueError,KeyError,TypeError,RecursionError,UnicodeError) as exc:
            raise ValueError(f'第 {n} 行原理图记录不受支持：{string(exc,130)}') from exc
    return out

def classify(ref,a,meta,pins):
    """Use measured nominal values or verified exact models, never an approximate IC."""
    from circuit import magnitude, CATALOG, model_kind, model_roles, PIN_ROLE
    from stock_devices import registry
    nm=string(a.get('Manufacturer Part') or meta.get('title'))
    original=string(a.get('Value'))
    sku=string(a.get('Supplier Part')).upper()
    title=string(meta.get('title')); dsc=string(a.get('LCSC Part Name'))
    info= (str(meta.get('tags') or [])+' '+string(a.get('Type'))+' '+dsc+' '+title).lower()
    ids=[p['id'] for p in pins]
    if pins and ((re.search(r'排针|header[- ]?(male|female)|pin header',info) or re.fullmatch(r'\d+x\d+p',string(a.get('Pin Structure')).lower())) or (len(pins)==1 and title.lower() in {'test-point','test point','mark-point','螺丝孔'})):
        return 'TERMINAL',nm,'','terminal'
    kind=ref[:1].upper()
    if kind in ('R','C') and len(pins)==2 and original and not re.search(r'热敏|光敏|压敏|电位器|thermistor|varistor|photores|variable|可调|变容',info):
        try:magnitude(original,kind)
        except ValueError:pass
        else:return kind,original,'','ideal'
    if nm.upper() in CATALOG:
        m=nm.upper();roles=[PIN_ROLE.get(p['role'].upper(),p['role'].upper()) for p in pins]
        if sorted(roles)==sorted(model_roles(m)):
            return model_kind(m),m,m,'exact'
    stock=registry().get(sku)
    if stock and stock['kind']=='Z' and set(ids)=={q['id'] for q in stock['pins']}:
        # This is the very same catalog part number and exact numbered pad set.
        roles={q['id']:q['role'] for q in stock['pins']}
        for p in pins:p['role']=roles[p['id']]
        return 'Z',sku,sku,'exact'
    return 'UNSUPPORTED',original or nm or ref,'','unresolved'

def attr_value(a,key):
    v=a.get(key)
    return v if isinstance(v,(str,int,float)) else ''

def from_page(uid,records,libs,name,default_y_direction='up'):
    symbols,devices=libs
    declared={r['yAxisDirection'] for kind in ('COMPONENT','LINE','JUNCTION','NETLABEL','PORT','TEXT') for r in records.get(kind,{}).values() if r.get('yAxisDirection') not in ('',None)}
    if not declared.issubset({'up','down'}) or len(declared)>1:
        raise ValueError('同一张原理图的原生坐标方向冲突')
    direction=next(iter(declared),default_y_direction)
    if direction not in ('up','down'):raise ValueError('未知的原理图坐标方向')
    if direction=='up':
        map_point=point
    else:
        def map_point(x,y):
            a,b=point(x,y)
            return a,-b
    meta=records.get('META',{}).get('META',{})
    pg=dict(id='s_'+uid,name=string(meta.get('title') or name),parts=[],wires=[],labels=[],
            junctions=[],notes=[],buses=[],importWarnings=[],sourceFormat='LCEDA 原生图纸')
    warnings=pg['importWarnings']
    unknown=sorted(k for k,items in records.items() if items and k not in PAGE_KINDS|IGNORED_GRAPHICS)
    if unknown:
        raise ValueError('图页含尚不支持的原生记录，未把不完整连接送入仿真：'+', '.join(unknown[:12]))
    a=group_attrs(records);pins_by_symbol={}
    counts=Counter()
    def label(k,nn,xy,kind):
        if not isinstance(nn,str) or not nn.strip():return
        identifier(nn,'网络名称',100)
        pg['labels'].append(dict(id='n'+str(len(pg['labels'])+1),name=nn,kind=kind,x=xy[0],y=xy[1],sourceId=k))
    for cid,c in records.get('COMPONENT',{}).items():
        identifier(cid,'原生器件 ID')
        ca=a[cid];inp=c.get('attrs') or {};di=ca.get('Device')
        if not di and isinstance(inp,dict) and isinstance(inp.get('DeviceName'),str):
            try:
                dd=json.loads(inp['DeviceName'])
                if isinstance(dd,dict):di=dd.get('uuid')
            except (ValueError,RecursionError):pass
        dm=devices.get(di,{}) if isinstance(di,str) else {}
        if not isinstance(dm.get('attributes',{}),dict):raise ValueError('器件属性格式无效')
        # Device defaults D?, etc. do not constitute an instance designator.
        attrs={**dm.get('attributes',{}),**{k:v for k,v in ca.items() if v is not None}}
        sid=ca.get('Symbol') or attrs.get('Symbol'); sym=symbols.get(sid,{}) if isinstance(sid,str) else {}
        sm=sym.get('META',{}).get('META',{});partid=c.get('partId')
        if not partid and len(sym.get('PART',{}))==1:
            # Unspecified unit in a single-unit power symbol is unambiguous.
            partid=next(iter(sym['PART']))
        if sm.get('docType')==20:
            counts['图框']+=1
            continue
        ref=string(ca.get('Designator') or cid,80)
        x,y=map_point(c.get('x'),c.get('y'))
        angle=number(c.get('rotation',0))%360; mirror=c.get('isMirror',False)
        if angle not in (0,90,180,270) or type(mirror)!=bool:raise ValueError(ref+' 含编辑器不支持的旋转/镜像')
        # LCEDA mirrors around sheet Y after CCW rotation. Editor mirrors
        # about local Y before clockwise rotation; reflection reverses rotation.
        rot=int((angle if mirror else -angle)*(1 if direction=='up' else -1))%360
        if sid not in pins_by_symbol:pins_by_symbol[sid]=group_attrs(sym)
        sa=pins_by_symbol[sid];pins=[];nc=[];seen=set();pin_ids_ok=True
        for pid,pr in sym.get('PIN',{}).items():
            if pr.get('partId')!=partid:continue
            if len(pins)>=256:raise ValueError(ref+' 引脚超过编辑器上限')
            pa=sa.get(pid,{})
            source_num=string(attr_value(pa,'Pin Number'),80); pname=string(attr_value(pa,'Pin Name'),90)
            num=source_num
            # Stacked/missing pin numbers are retained as distinct source positions;
            # never assign an executable model until the mapping is resolved.
            if not num or num in seen:
                num=identifier('pin_'+pid,'未编号原生引脚',80)
                pin_ids_ok=False
            if num in seen:raise ValueError(ref+' 引脚标识冲突')
            seen.add(num);dx,dy=map_point(pr.get('x'),pr.get('y'))
            pins.append(dict(id=num,name=pname or num,role=pname or num,dx=dx,dy=dy,sourceId=pid,
                             sourceNumber=source_num,sourceName=pname,sourceType=string(attr_value(pa,'Pin Type'),60)))
            if str(a.get(cid+'-'+pid,{}).get('NO_CONNECT','')).lower() in ('yes','true','1'):nc.append(num)
        sp=int(sm.get('docType') or 0)
        if sp==18 or sp==19:
            if len(pins)!=1:raise ValueError(ref+' 端口/电源符号缺少唯一定位引脚')
            dx,dy=pins[0]['dx'],pins[0]['dy']
            if mirror:dx=-dx
            dx,dy={0:(dx,dy),90:(-dy,dx),180:(-dx,-dy),270:(dy,-dx)}[rot]
            nn=ca.get('Global Net Name') or ca.get('Name') or attrs.get('Global Net Name') or attrs.get('Name')
            if not isinstance(nn,str) or not nn or nn.startswith('='):raise ValueError(ref+' 端口/电源缺少确定的网络名')
            label(cid,nn,[x+dx,y+dy], 'ground' if nn.upper() in ('GND','0') else 'power' if sp==18 else 'port')
            continue
        info={**dm,**sm};k,v,m,status=classify(ref,attrs,info,pins)
        if not pins or not pin_ids_ok:
            k,m,status='UNSUPPORTED','','unresolved'
        if status=='unresolved':counts['待配模型']+=1
        props=dict(source='LCEDA Pro 原生图纸',nativeId=cid,sourcePartId=string(partid),
                   sku=string(attrs.get('Supplier Part')),mpn=string(attrs.get('Manufacturer Part')),
                   symbolId=string(sid),deviceId=string(di),symbolName=string(sm.get('title') or ref),
                   modelStatus=status,symbolShape='standard' if k in ('R','C','D','Q','M','U') else 'box',
                   package=string(attrs.get('Supplier Footprint')),
                   sourceMetadata=metadata_from_native(ca,dm.get('attributes',{}),sm.get('title')))
        # Optional display evidence, not electrical data. Select an axis-aligned native
        # rectangle only if each pin projects normally onto one of its four edges.
        if props['symbolShape']=='box' and len(pins)>=6:
            candidates=[]
            for rect in sym.get('RECT',{}).values():
                if rect.get('partId')!=partid or rect.get('rotation',0) not in (0,180):continue
                try:
                    a1,b1=map_point(rect.get('dotX1'),rect.get('dotY1'))
                    a2,b2=map_point(rect.get('dotX2'),rect.get('dotY2'))
                except (ValueError,TypeError):continue
                l,r=sorted((a1,a2));t,b=sorted((b1,b2));span=max(r-l,b-t)
                if not (r>l and b>t):continue
                def projects(p):
                    x,y=p['dx'],p['dy'];limit=max(12,span*.40)
                    return (t<=y<=b and (0<=l-x<=limit or 0<=x-r<=limit) or
                            l<=x<=r and (0<=t-y<=limit or 0<=y-b<=limit))
                if all(projects(p) for p in pins):candidates.append(((r-l)*(b-t),[l,t,r,b]))
            if candidates:props['nativeBodyRect']=max(candidates,key=lambda z:z[0])[1]
        pg['parts'].append(dict(id='p_'+cid,ref=ref,kind=k,value=v,model=m,x=x,y=y,
            rotation=rot,mirror=mirror,pins=pins,nc=nc,props=props))
        gid=c.get('groupId')
        group=records.get('GROUP',{}).get(gid) if isinstance(gid,str) and gid else None
        if group and (group.get('title') or group.get('name')):
            pg['parts'][-1]['namedGroup']=dict(id=string(gid),title=string(group.get('title') or group.get('name'),110))
    wires=records.get('WIRE',{})
    grouped=defaultdict(list);degree=Counter()
    orphan=[]
    for lid,l in records.get('LINE',{}).items():
        group=l.get('lineGroup')
        if not group:continue  # plain drawing line; not a net
        p=map_point(l.get('startX'),l.get('startY'));q=map_point(l.get('endX'),l.get('endY'))
        if group not in wires:
            orphan.append(dict(id=identifier(lid,'线段 ID'),parent=identifier(group,'线组 ID'),a=list(p),b=list(q)))
            continue
        grouped[group].append((p,q))
        if p==q:continue  # dot used by native NO_CONNECT, or a label anchor
        pg['wires'].append(dict(id='w_'+identifier(lid,'线段 ID'),a=list(p),b=list(q),sourceWireId=group))
        degree.update((p,q))
    if orphan:
        if len(orphan)>6000:raise ValueError('未定位导线数量超出可核对范围')
        pg['unverifiedLines']=orphan
        warnings.append(f'{len(orphan)} 条线段缺少 WIRE 归属，已保留为待核对几何，禁止据此推断连接。')
    tests=0
    for group,record in wires.items():
        edges=grouped[group]
        # Earlier V3 documents store a polyline directly on the WIRE record.
        if not edges and record.get('dots'):
            for row in record['dots']:
                if not isinstance(row,list) or len(row)<4 or len(row)%2:
                    raise ValueError('WIRE 的 dots 必须成对给出连续坐标。')
                points=[map_point(x,y) for x,y in zip(row[::2],row[1::2])]
                for p,q in zip(points,points[1:]):
                    edges.append((p,q))
                    if p!=q:
                        pg['wires'].append(dict(id='wd_'+identifier(group,'线组 ID')+'_'+str(len(edges)),
                                                a=list(p),b=list(q),sourceWireId=group))
                        degree.update((p,q))
        if not edges:raise ValueError('原生 WIRE 缺少可定位的 LINE 记录，未生成假连线')
        nn=a.get(group,{}).get('NET')
        if not nn:continue
        # One explicit net label per physically connected group/island. Source
        # splitting at T's is the usual representation; endpoints on interiors
        # also count. No naked mid/mid crossing forms a junction.
        parents={}
        def find(p):
            parents.setdefault(p,p)
            while parents[p]!=p:
                parents[p]=parents[parents[p]];p=parents[p]
            return p
        for p,q in edges:parents[find(q)]=find(p)
        tests+=len(parents)*len(edges)
        if tests>MAX_GROUP_TESTS:raise ValueError('命名导线复杂度超限')
        for p,q in edges:
            if p==q:continue
            for s in parents:
                if s not in (p,q) and min(p[0],q[0])<=s[0]<=max(p[0],q[0]) and min(p[1],q[1])<=s[1]<=max(p[1],q[1]) and abs((s[0]-p[0])*(q[1]-p[1])-(s[1]-p[1])*(q[0]-p[0]))<1e-7:
                    parents[find(s)]=find(p)
        seen=set()
        for xy in sorted(parents,key=lambda pt:(pt[0],pt[1] if direction=='up' else -pt[1])):
            top=find(xy)
            if top not in seen:
                seen.add(top);label(group,nn,xy,'ground' if nn.upper() in ('GND','0') else 'net')
    junctions={pt for pt,count in degree.items() if count>=3}
    for j in records.get('JUNCTION',{}).values():junctions.add(map_point(j.get('x'),j.get('y')))
    pg['junctions']=[dict(id='j'+str(i+1),x=x,y=y) for i,(x,y) in enumerate(sorted(junctions,key=lambda pt:(pt[0],pt[1] if direction=='up' else -pt[1])))]
    for typ in ('PORT','NETLABEL'):
        for idx,l in records.get(typ,{}).items():
            nn=l.get('netName') or l.get('name') or a.get(idx,{}).get('NET')
            if not nn:raise ValueError(typ+' 缺少可识别的网络名')
            label(idx,nn,map_point(l.get('x'),l.get('y')),'port' if typ=='PORT' else 'net')
    for idx,t in records.get('TEXT',{}).items():
        xy=map_point(t.get('x'),t.get('y'));ss=string(t.get('text') or t.get('value'),500)
        if ss:pg['notes'].append(dict(id='t_'+identifier(idx,'文字 ID'),x=xy[0],y=xy[1],text=ss,fontSize=t.get('fontSize')))
    from designlab.dc_layout import native_shapes
    shapes=native_shapes(records,map_point)
    if shapes:pg['drawingFrames']=shapes
    if counts['待配模型']:warnings.append(f"{counts['待配模型']} 个器件保留原生符号引脚，尚未匹配可执行模型；不会代用近似型号。")
    if any(len(pg[f])>6000 for f in ('parts','wires','labels','junctions','notes')):raise ValueError('图纸对象数量超出编辑器范围')
    return pg

def _convert_docs(docs,name,default_y_direction='up'):
    sy={u:r for t,u,r in docs if t=='SYMBOL'};de={u:r.get('META',{}).get('META',{}) for t,u,r in docs if t=='DEVICE'}
    return [from_page(u,r,(sy,de),name,default_y_direction) for t,u,r in docs if t=='SCH_PAGE']

def convert_esch2(data, name='P1',*,default_y_direction='up'):
    pages=_convert_docs(parse_native_records(data),name,default_y_direction)
    if not pages:raise ValueError('未找到 SCH_PAGE 原理图数据')
    return pages

def make_document(name,pages):
    if not 1<=len(pages)<=128 or len({p['id'] for p in pages})!=len(pages):raise ValueError('图页数无效或出现重复图页')
    return dict(format='rc-lab-editor',version=1,name=string(name) or '导入原理图',
                rootPageId=pages[0]['id'],pages=pages,library=[],variants=[],
                importWarnings=[f"{p['name']}：{w}" for p in pages for w in p.get('importWarnings',[])])

def read_legacy_folder_sheets(clean, base):
    """Some native conversions store the tree in the .ecfg/.esch2 sidecars."""
    pages=[]
    ids=set()
    local_prefix=base.casefold()+'sch/'
    for key,(file,data) in sorted(clean.items()):
        if not key.startswith(local_prefix) or not key.endswith('.esch2'):
            continue
        rel=file[len(base):].split('/')
        if len(rel)!=3:
            continue
        _,group,sheet=rel
        identifier(group,'图纸组名称',200)
        config=clean.get(f'{base}sch/{group}/{group}.ecfg'.casefold())
        if config is None:
            raise ValueError('旧版文件夹工程缺少图纸组 .ecfg：'+group)
        try:
            # Converted projects can prefix the SCH document with embedded symbols.
            heads=[]
            for line in config[1].removeprefix(b'\xef\xbb\xbf').splitlines():
                if not line.strip():continue
                header,payload=line.strip().split(b'||',1)
                if json.loads(header).get('type')=='DOCHEAD':
                    heads.append(json.loads(payload.removesuffix(b'|')).get('docType'))
            if heads.count('SCH')!=1:
                raise ValueError('图纸组记录不匹配')
        except (ValueError,TypeError,AttributeError) as exc:
            raise ValueError('无法读取旧版图纸组配置：'+group) from exc
        converted=convert_esch2(data,sheet[:-6])
        if len(converted)!=1 or converted[0]['id'] in ids:
            raise ValueError('旧版工程的图纸 UUID 缺失或重复：'+file)
        page=converted[0]
        ids.add(page['id'])
        page.update(sourcePath=file,schematicGroup=group)
        pages.append(page)
        if len(pages)>128:
            raise ValueError('工程图页数量超过限制')
    if not pages:
        raise ValueError('旧版文件夹工程缺少可读取的原理图页')
    return pages


def import_eprj3(files, *, batch=False):
    """Input is a mapping of relative filenames to bytes, never filesystem paths."""
    if not isinstance(files,dict) or len(files)>1024 or not files:raise ValueError('请选择一个含 .eprj3 的工程目录')
    limit=3*LIMIT if batch else LIMIT
    clean={};used=0
    for key,b in files.items():
        if not isinstance(key,str) or not isinstance(b,bytes):raise ValueError('文件输入格式无效')
        k=key.replace('\\','/');parts=k.split('/')
        if len(k)>700 or any(s in ('','.','..') or ':' in s or any(ord(ch)<32 for ch in s) for s in parts):raise ValueError('工程路径无效')
        if k.casefold() in clean:raise ValueError('工程文件重名')
        used+=len(b)
        if used>limit:raise ValueError(f'原理图资料总大小超过 {limit//(1024*1024)} MiB')
        clean[k.casefold()]=(k,b)
    indices=[(k,b) for k,b in clean.values() if k.lower().endswith('.eprj3')]
    if len(indices)!=1:raise ValueError('请仅选择一个工程的 .eprj3 与配套 sch 目录')
    path,raw=indices[0]
    try:index=json.loads(raw.decode('utf-8-sig'))
    except (UnicodeError,ValueError,RecursionError) as ex:raise ValueError('无法解析 .eprj3 工程索引') from ex
    if not isinstance(index,dict) or index.get('format')!='folder':
        raise ValueError('不是可识别的 .eprj3 文件夹工程索引')
    prefix=path.rpartition('/')[0];base=prefix+'/' if prefix else ''
    if 'profile' not in index and isinstance(index.get('config'),str):
        pages=read_legacy_folder_sheets(clean,base)
    else:
        if not isinstance(index.get('profile'),dict):
            raise ValueError('工程索引缺少有效的 profile')
        profile=index['profile'];sheets=profile.get('sheets') or {};schem=profile.get('schematics') or {}
        if not isinstance(sheets,dict) or not isinstance(schem,dict) or not 1<=len(sheets)<=128:raise ValueError('工程索引没有有效原理图页')
        pages=[]
        for uid,sh in sheets.items():
            identifier(uid,'图页 ID')
            if not isinstance(sh,dict) or not isinstance(sh.get('schematic_uuid'),str):raise ValueError('图纸索引条目无效')
            sc=schem.get(sh['schematic_uuid'])
            if not isinstance(sc,dict):raise ValueError('缺少图纸组索引')
            group=sc.get('name') or sc.get('title');s=sh.get('title') or sh.get('name')
            for el in (group,s):
                identifier(el,'图纸名称',200)
                if '/' in el or '\\' in el or el in ('.','..'):raise ValueError('图纸名称不可含路径')
            loc=f'{base}sch/{group}/{s}.esch2'.casefold()
            if loc not in clean:raise ValueError(f'缺少 sch/{group}/{s}.esch2：.eprj3 是索引，请选择完整工程文件夹。')
            file,data=clean[loc]
            ps=convert_esch2(data,s)
            if len(ps)!=1 or ps[0]['id']!='s_'+uid:raise ValueError('图纸实际 UUID 与工程索引不一致：'+file)
            ps[0]['sourcePath']=file;ps[0]['schematicGroup']=group
            pages+=ps
    d=make_document(index.get('name') or PurePosixPath(path).stem,pages)
    d['sourceFormat']='LCEDA Pro .eprj3'
    if any(k.endswith('.epcb2') for k in clean):
        from designlab.board_link import board_sources
        d['_boards']=board_sources(files)
    if any(k.endswith('.evar') for k in clean):
        d['projectWarnings']=['已导入基础原理图，未应用可选装配变体 .evar。']
        d['importWarnings'].extend(d['projectWarnings'])
    return d


def schematic_groups(document):
    groups = {}
    for page in document['pages']:
        groups.setdefault(page['schematicGroup'], []).append(page['name'])
    return [{'name': name, 'pages': titles} for name, titles in groups.items()]


def select_schematic(document, group):
    """Keep every page of one design together, including its cross-page connections."""
    pages = [page for page in document['pages'] if page['schematicGroup'] == group]
    if not pages:
        raise ValueError('工程内没有选择的原理图组，请重新选择')
    selected = make_document(document['name'], pages)
    selected['sourceFormat'] = document['sourceFormat']
    selected['schematicGroup'] = group
    if document.get('_boards'):
        from designlab.board_link import select_board
        evidence=select_board(document,group)
        if evidence and 'board' in evidence:
            selected['_boardConnectivity']=evidence['board']
            selected['_boardDigest']=evidence['sha256']
        else:
            selected['importWarnings'].append(evidence.get('warning','PCB 未能解析。') if evidence else '不能唯一匹配板文件，已保留原理图。')
    selected['importWarnings'].extend(document.get('projectWarnings', []))
    return selected
