"""Read LCEDA Pro current board atoms, not its schematic. No disk extraction or remote reads."""
from collections import defaultdict,Counter
from contextlib import closing
from math import tan,pi
import io,json,sqlite3
from pcb_import import newboard,geometry,label,num,loc,LIMIT
TYPES={'PCB':set('META LAYER NET PAD_NET ATTR COMPONENT LINE ARC POLY PAD VIA POUR POURED REGION FILL TEARDROP'.split()),
       'FOOTPRINT':{'META','PAD','VIA'},'DEVICE':{'META'}}
class Atoms:
    def __init__(self,active=None):
        self.active=active;self.tables={};self.total=0
    def add(self,data):
        doc=None;client='';dt=''
        for n,line in enumerate(io.BytesIO(data),1):
            self.total+=1
            if self.total>320000 or len(line)>8<<20:raise ValueError('嘉立创 PCB 原子记录数量或长度超限')
            line=line.strip().removeprefix(b'\xef\xbb\xbf')
            if not line:continue
            h,sep,v=line.partition(b'||')
            if not sep or len(h)>4096:raise ValueError('嘉立创板记录头无效')
            h=json.loads(h);v=v.removesuffix(b'|');t=h['type'];ticket=h.get('ticket',0)
            if type(ticket) is not int or ticket<0:raise ValueError('嘉立创板记录版本无效')
            if t=='EDIT_HEAD':doc=None;dt='';continue
            if t=='DOCHEAD':
                hd=json.loads(v);dt=hd['docType'];u=label(hd['uuid']);client=label(hd.get('client'))
                doc=self.tables.setdefault((dt,u),{}) if dt in TYPES and (dt!='PCB' or self.active is None or u in self.active) else None
                if len(self.tables)>4000:raise ValueError('工程文档数量超限')
                continue
            if doc is None:continue
            if t=='DELETE_DOC':raise ValueError('存在整文档删除操作，无法可靠恢复 PCB')
            # Preserve evidence of unsupported copper objects for DC extraction without changing normal import.
            if dt=='PCB' and t=='LAYER_PHYS':pass
            elif t not in TYPES[dt]:
                if dt not in ('PCB','FOOTPRINT') or t in ('PRIMITIVE','RULE','LAYER','LAYER_PHYS','CANVAS','SILK_OPTS','ELE_PLACEHOLDER','ACTIVE_LAYER','PREFERENCE','META','PAD_NET'):continue
                if t in ('ATTR','POLY','FILL','LINE','ARC','STRING','TEXT','REGION','TEARDROP','POUR','POURED'):
                    body=json.loads(v) if v not in (b'',b'""',b'null') else None
                    lay=body.get('layerId') if isinstance(body,dict) else None
                    if lay is not None and lay not in (1,2,12) and not (isinstance(lay,int) and 15<=lay<=46):continue
                t='DC_UNKNOWN:'+t
            ident=h.get('id','META' if t=='META' else '')
            if not isinstance(ident,str) or not 0<len(ident)<1024:raise ValueError('无效嘉立创板对象 ID')
            old=doc.get((t,ident));key=(ticket,client)
            if old and (old[0]>ticket or old[0]==ticket and old[1]<client):continue
            # Keep bounded fill data for the independent sheet solver. Other paths still block pours.
            obj=None if v in (b'',b'""',b'null') else {} if t.startswith('DC_UNKNOWN:') or t in ('REGION','FILL','TEARDROP') or (t in ('POUR','POURED') and len(v)>262144) else json.loads(v)
            if obj is not None and not isinstance(obj,dict):raise ValueError('嘉立创板记录正文无效')
            doc[t,ident]=(ticket,client,obj)
    def current(self):
        out={}
        for key,entries in self.tables.items():
            ds=defaultdict(dict)
            for (t,i),(_,_,obj) in entries.items():
                if obj is not None:ds[t][i]=obj
            out[key]=ds
        return out

def mm(v):return round(num(v)*0.0254,8)
def xy(o,k1,k2):return [mm(o[k1]),-mm(o[k2])]
def lyr(i):return {1:'F.Cu',2:'B.Cu',11:'Edge.Cuts',12:'*.Cu'}.get(i,f'In{i-14}.Cu' if isinstance(i,int) and 15<=i<=46 else f'Layer.{i}')
def tol(x):return round(x,8)
def board(ds,fmt):
    which=[(k,d) for (t,k),d in ds.items() if t=='PCB']
    if len(which)!=1:raise ValueError('请选择包含一张非空 PCB 的项目或一个 .epcb2 板文件；不会任选第一张板。')
    uid,pcb=which[0];b=newboard(fmt);b['title']=label(pcb['META'].get('META',{}).get('title','PCB'))
    b['layers']=sorted({lyr(int(json.loads(k)[1])) for k in pcb['LAYER']})
    b['nets']=sorted({label(json.loads(k)[1]) for k in pcb['NET']})
    b['dc_geometry_audited']=True;b['dc_stackup_um']={};b['dc_unmodeled']=[]
    b['dielectrics']=[]
    for ident,t in pcb['LAYER_PHYS'].items():
        try:
            layer=lyr(int(json.loads(ident)[1]));th=mm(t['thickness'])*1000
            if layer.endswith('.Cu') and th>0:b['dc_stackup_um'][layer]=th
            if t.get('material') and th>0 and type(t.get('permittivity')) in (int,float):
                er=num(t['permittivity'])
                if 1<er<=25:
                    b['dielectrics'].append(dict(material=label(t['material']),height_mm=th/1000,er=er,layer=layer))
        except (ValueError,KeyError,TypeError,IndexError):pass
    # Unknown records, filled copper, and polylines on copper are not solved as straight traces.
    for (dt,key),doc in ds.items():
        if dt in ('PCB','FOOTPRINT'):
            b['dc_unmodeled'].extend(k for k,r in doc.items() if k.startswith('DC_UNKNOWN:') and r)
    if pcb['POURED']:
        b['dc_unmodeled'].append('POURED')
        b['sheet_fills']=[]
        for token,record in pcb['POURED'].items():
            try:
                tag,key=json.loads(token)
                pour=pcb['POUR'][key]
                fill,=record['pourFill']
                path,=fill['path']
                if (tag!='POURED' or fill.get('fill') is not True or fill.get('strokeWidth')!=0 or
                    len(path)>520 or not all(x=='L' or type(x) in (int,float) for x in path)):
                    continue
                if not isinstance(path,list) or path[:1]==['L'] or path[-1:] == ['L']:
                    continue
                pts=[]
                for i,v in enumerate(path):
                    if v=='L':
                        if len(pts)%2 or path[i-1]=='L':
                            raise ValueError('invalid fill edge')
                    else:pts.append(v)
                if len(pts)%2 or len(pts)<8:continue
                ring=[[mm(x),-mm(y)] for x,y in zip(pts[::2],pts[1::2])]
                b['sheet_fills'].append(dict(id=key,net=label(pour['netName']),layer=lyr(pour['layerId']),outer_mm=ring))
            except (KeyError,TypeError,ValueError,IndexError,AttributeError):
                continue
    if any(lyr(z.get('layerId')).endswith('.Cu') for z in pcb['POLY'].values()):b['dc_unmodeled'].append('POLY copper')
    b['dc_unmodeled']=sorted(set(b['dc_unmodeled']))
    a=defaultdict(dict)
    for z in pcb['ATTR'].values():a[z.get('parentId')][z.get('key')]=z.get('value')
    bindings={};byid=defaultdict(list)
    for k,z in pcb['PAD_NET'].items():
        t,comp,no,pad=json.loads(k);pn=label(z.get('padNet'));bindings[comp,pad]=(str(no),pn);byid[comp].append(pad)
    notes=Counter()
    def padout(p,ref,number,n,base,ang,back):
        if p.get('padOffsetX') or p.get('padOffsetY') or p.get('specialPad') or (p.get('defaultPad') or {}).get('padType') not in ('RECT','ELLIPSE','ROUNDRECT','OVAL','CIRCLE'):
            if 'custom/offset pad' not in b['dc_unmodeled']:b['dc_unmodeled'].append('custom/offset pad')
        size=p.get('defaultPad') or {};w,h=size.get('width'),size.get('height')
        if w is None or h is None:
            w=h=0;notes['自定义焊盘边界未还原']+=1
        l=p.get('layerId');l=(3-l if back and l in (1,2) else l);local=xy(p,'centerX','centerY')
        if back:local[1]=-local[1]  # native bottom-side footprint mirror about local X axis
        shape={'RECT':'rect','ELLIPSE':'oval','ROUNDRECT':'roundrect','OVAL':'oval','CIRCLE':'circle'}.get(size.get('padType'),'custom')
        b['pads'].append(dict(ref=ref,number=number,net=n,at=loc(base,local,ang),angle=ang+(-1 if back else 1)*num(p.get('padAngle',0)),
            size=[mm(w),mm(h)],shape=shape,layers=[lyr(l)],role='',pintype='',technology='np_thru_hole' if p.get('hole') and p.get('plated') is False else 'thru_hole' if p.get('hole') else 'smd'))
    for i,(cid,c) in enumerate(pcb['COMPONENT'].items(),1):
        at=a[cid];did=at.get('Device');device=ds.get(('DEVICE',did),{}).get('META',{}).get('META',{})
        props=device.get('attributes') or {};fid=at.get('Footprint') or props.get('Footprint');foot=ds.get(('FOOTPRINT',fid),{});props={**props,**{k:v for k,v in at.items() if v is not None}}
        ref=label(props.get('Designator') or '@FP'+str(i));v=label(props.get('Value') or props.get('Resistance') or props.get('Capacitance') or props.get('Manufacturer Part') or device.get('title'))
        fprops={'MPN':label(props.get('Manufacturer Part')),'LCSC':label(props.get('Supplier Part'))}
        value_origin='instance' if any(at.get(k) not in (None,'') for k in ('Value','Resistance','Capacitance','Inductance')) else 'device'
        p=xy(c,'x','y');ang=num(c.get('angle',0));back=c.get('layerId')==2
        fp=label(foot.get('META',{}).get('META',{}).get('title') or props.get('Supplier Footprint') or fid or '')
        f=dict(ref=ref,value=v,footprint=fp,at=p,angle=ang,layer=lyr(c.get('layerId')),props=fprops,value_origin=value_origin,dnp=False,pad_count=0)
        if isinstance(c.get('attrs'),dict) and c['attrs'].get('Unique ID'):
            f['native_uid']=label(c['attrs']['Unique ID'])
        b['footprints'].append(f)
        if c.get('pinSwap'):raise ValueError(ref+' 带原生换脚记录，暂不能验证焊盘映射')
        paddefs=foot.get('PAD',{})
        if not foot and byid[cid]:raise ValueError(ref+' 缺少板上引用的封装，未采用猜测坐标')
        # Native PAD_NET may bind the vias embedded in a power package's thermal pad.
        # Keep them separate from external pins and transform their local coordinates.
        vias=foot.get('VIA',{})
        missing=set(byid[cid])-set(paddefs)-set(vias)
        for via_id,via in vias.items():
            binding=bindings.get((cid,via_id))
            net=binding[1] if binding else label(via.get('netName'))
            if binding and binding[0]!=via_id:
                raise ValueError(ref+' 的封装过孔标识冲突，不能恢复网络')
            local=xy(via,'centerX','centerY')
            if back:local[1]=-local[1]
            ends=[via.get('startLayer',1),via.get('endLayer',2)]
            if back:ends=[3-i if i in (1,2) else i for i in ends]
            b['vias'].append(dict(at=loc(p,local,ang),size=mm(via['viaDiameter']),drill=mm(via['holeDiameter']),
                                  layers=[lyr(n) for n in ends],net=net,component=ref,source_id=via_id))
        if missing:raise ValueError(ref+' 的原生网络指向不存在的焊盘，无法恢复')
        if not paddefs and not byid[cid] and not foot:raise ValueError(ref+' 缺少封装信息，无法判断电气引脚')
        for padid,pad in paddefs.items():
            number=label(pad.get('num'),48);pn=bindings.get((cid,padid))
            if pn is not None and pn[0]!=number:raise ValueError(ref+' 的焊盘编号与网络绑定冲突')
            padout(pad,ref,number,pn[1] if pn else '',p,ang,back);f['pad_count']+=1
    for k,p in pcb['PAD'].items():
        n=label(p.get('netName'));padout(p,'',label(p.get('num')),n,[0,0],0,False)
    for k in ('LINE','ARC'):
        for trace_id,t in pcb[k].items():
            l=t.get('layerId');s,e=xy(t,'startX','startY'),xy(t,'endX','endY')
            if l==11:
                if k=='LINE':b['outline'].append(dict(type='line',start=s,end=e))
                else:notes['原生圆弧板框']+=1
                continue
            if not (l in (1,2) or isinstance(l,int) and 15<=l<=46):continue
            seg=dict(source_id=trace_id,start=s,end=e,net=label(t.get('netName')),layer=lyr(l),width=mm(t.get('width',0)))
            if k=='ARC':
                a=num(t.get('angle',0))
                if not -360<a<360 or abs(a)<1e-6:notes['退化圆弧']+=1;continue
                dx,dy=e[0]-s[0],e[1]-s[1];factor=tan(a*pi/720)/2
                seg['mid']=[tol((s[0]+e[0])/2-dy*factor),tol((s[1]+e[1])/2+dx*factor)]
            b['segments'].append(seg)
    for v in pcb['VIA'].values():
        b['vias'].append(dict(at=xy(v,'centerX','centerY'),size=mm(v['viaDiameter']),drill=mm(v['holeDiameter']),layers=[lyr(v.get('startLayer',1)),lyr(v.get('endLayer',2))],net=label(v.get('netName'))))
    for t in pcb['POLY'].values():
        if t.get('layerId')!=11:continue
        path=t.get('path',[])
        if len(path)>=5 and all(isinstance(v,(float,int)) or v=='L' for v in path):
            ps=[p for p in path if p!='L']
            if len(ps)%2:raise ValueError('原生板框坐标错位')
            points=[[mm(x),-mm(y)] for x,y in zip(ps[::2],ps[1::2])]
            b['outline'].extend(dict(type='line',start=a,end=c) for a,c in zip(points,points[1:]))
        else:notes['复合板框']+=1
    b['zones']=len(pcb['POUR']);notes.update({k:len(pcb[k]) for k in ('REGION','FILL','TEARDROP') if pcb[k]})
    b['not_shown']=dict(notes);geometry(b);return b

def from_stream(raw):
    if len(raw)>LIMIT:raise ValueError('板文件超过 8 MiB')
    a=Atoms();a.add(raw);return board(a.current(),'lceda_epcb2')

def from_database(raw):
    from import_eprj2 import _table,_uid,_history,_expand,MAX_SQL_STEPS
    if len(raw)>LIMIT:raise ValueError('板文件超过 8 MiB')
    with closing(sqlite3.connect(':memory:')) as c:
        try:
            c.deserialize(raw);c.execute('pragma trusted_schema=off');c.execute('pragma query_only=on');c.execute('pragma temp_store=memory')
            c.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,32<<20)
            steps=MAX_SQL_STEPS//1000
            def progress():
                nonlocal steps
                steps-=1;return steps<=0
            c.set_progress_handler(progress,1000)
            c.set_authorizer(lambda op,*_: sqlite3.SQLITE_OK if op in (sqlite3.SQLITE_SELECT,sqlite3.SQLITE_READ) else sqlite3.SQLITE_DENY)
            for t in ('projects','project_structures','history_data','branches'):_table(c,t)
            ps=c.execute('select uuid,branch_uuid from projects limit 2').fetchall()
            if len(ps)!=1:raise ValueError('无法确认当前嘉立创 PCB 工程')
            project,br=ps[0];br=_uid(br,'分支')
            r=c.execute('select structure from project_structures where project_uuid=? and branch_uuid=? order by ticket desc,id desc limit 1',(project,br)).fetchone()
            if not r:raise ValueError('工程缺少当前分支结构')
            mmf=json.loads(r[0]);pcbs=mmf.get('pcbs',{})
            if not isinstance(pcbs,dict) or len(pcbs)!=1:raise ValueError('EPRJ2 须含恰好一张板；多板请分别导出 .epcb2')
            a=Atoms(set(pcbs));remaining=48<<20
            for uid,key,num_chunks in _history(c,br):
                for i in range(num_chunks+1):
                    cid=f'{uid}-{i}' if i else uid
                    r=c.execute('select dataStr from history_data where history_uuid=? and uuid=?',(uid,cid)).fetchone()
                    if not r:raise ValueError('嘉立创 PCB 历史缺块')
                    by=_expand(r[0],key,uid,remaining);remaining-=len(by);a.add(by)
            return board(a.current(),'lceda_eprj2')
        except sqlite3.DatabaseError as e:raise ValueError('无法读取 EPRJ2 板数据库，或文件超出限制') from e

