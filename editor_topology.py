"""Compile the RC Lab editor drawing to a trusted solver graph. No imported SPICE is executed.
Coordinates are exact fixed point (1e-5 drawing units), sheet-scoped, and enter
the legacy renderer as y-up. The canonical document is never mutated.
"""
from collections import defaultdict, Counter
from math import isfinite
from pathlib import Path
import re
import sys

try:
    from circuit import CATALOG, EDUCATIONAL_MODELS, PIN_ROLE, magnitude, model_kind, model_roles, model_available
except ModuleNotFoundError as e:
    if e.name != "circuit" or not (Path(__file__).resolve().parents[2]/"circuit.py").is_file():
        raise
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from circuit import CATALOG, EDUCATIONAL_MODELS, PIN_ROLE, magnitude, model_kind, model_roles, model_available

SCALE = 100000
# Resource budgets are on the *expanded* design, not only on the stored templates.
MAX_INST, MAX_DEPTH, MAX_OBJECTS, MAX_TESTS = 200, 16, 30000, 4_000_000
FIELDS = ("parts", "wires", "labels", "junctions", "notes", "buses")

def text(v, field, limit=100, allow_empty=False):
    if not isinstance(v,str) or len(v)>limit or any(ord(c)<32 or ord(c)==127 for c in v):
        raise ValueError(f"{field} 应为长度不超过 {limit} 的单行文本")
    v=v.strip()
    if not v and not allow_empty: raise ValueError(f"{field} 不能为空")
    return v

def vec(a):
    if not isinstance(a,(tuple,list)) or len(a)!=2: raise ValueError("坐标必须包含两个数")
    return tuple(fix(n) for n in a)

def fix(n):
    if type(n) not in (int,float) or abs(n)>1e7 or not isfinite(n):
        raise ValueError("坐标必须是范围内的有限数字")
    return round(n*SCALE)

def xy(o): return vec((o.get('x'),o.get('y')))

def plain(pt): return [p/SCALE for p in pt]

def pinpos(origin, pin, rot, mirror):
    dx,dy=vec((pin.get('dx'),pin.get('dy')))
    if mirror: dx=-dx
    dx,dy={0:(dx,dy),90:(-dy,dx),180:(-dx,-dy),270:(dy,-dx)}[rot]
    return origin[0]+dx,origin[1]+dy

def on(p,a,b):
    return (min(a[0],b[0])<=p[0]<=max(a[0],b[0]) and min(a[1],b[1])<=p[1]<=max(a[1],b[1])
            and (p[0]-a[0])*(b[1]-a[1])==(p[1]-a[1])*(b[0]-a[0]))

def rows(seq, key, maxlen):
    if not isinstance(seq,list) or len(seq)>maxlen or not all(isinstance(o,dict) for o in seq):
        raise ValueError(f"{key} 的格式或数量无效")
    return seq

class UF:
    def __init__(self): self.p={}
    def find(self,a):
        p=self.p;p.setdefault(a,a)
        while p[a]!=a:
            p[a]=p[p[a]];a=p[a]
        return a
    def union(self,a,b): self.p[self.find(b)]=self.find(a)

def wire_index(lines):
    """Index axis-aligned conductors on their exact fixed-point ordinate."""
    horizontal,vertical=defaultdict(list),defaultdict(list)
    diagonal=[]
    for index,(_,a,b) in enumerate(lines):
        if a[1]==b[1]:
            horizontal[a[1]].append(index)
        elif a[0]==b[0]:
            vertical[a[0]].append(index)
        else:
            diagonal.append(index)
    def candidates(point):
        return horizontal.get(point[1],[])+vertical.get(point[0],[])+diagonal
    return candidates


def compile_document(doc, *, batch=False):
    if not isinstance(doc,dict) or doc.get('format')!='rc-lab-editor' or type(doc.get('version')) is not int or doc['version']!=1:
        raise ValueError("不支持的原理图格式或版本")
    compiler=Compiler(doc)
    compiler.object_limit=MAX_OBJECTS*(5 if batch else 1)
    graph=compiler.finish()
    if any(page.get('unverifiedLines') for page in doc.get('pages',[])):
        from designlab.quarantine import isolate
        isolate(graph,doc['pages'],compiler)
    return graph

def erc(doc): return compile_document(doc)['erc']

class Compiler:
    object_limit=MAX_OBJECTS
    def __init__(self,doc):
        self.name=text(doc.get('name','未命名工程'),'工程名',160,True) or '未命名工程'
        ps=rows(doc.get('pages'),'pages',128)
        if not ps: raise ValueError("至少需要一张图纸")
        self.pages={};self.root=doc.get('rootPageId')
        for p in ps:
            pid=text(p.get('id'),'图纸 ID')
            if pid in self.pages: raise ValueError("重复的图纸 ID："+pid)
            for k in FIELDS: rows(p.get(k,[]),k,6000)
            self.pages[pid]=p
        self.uf=UF();self.issues=[];self.count=self.tests=0
        self.inst=[];self.parts=[];self.lines=[];self.labels=[];self.blocks=[]
        self.refs={};self.xyoff={};self.contacts={};self.pins_at=defaultdict(list)
        self.edgedegr=Counter();self.tile_right=None;self.inst_names={};self.loc_labels=defaultdict(list)
        self.net_ids={};self.names_used=set();self.source_metadata={}

    def report(self,sev,code,msg,hint,inst,pt=(0,0),ref='',obj=None):
        if len(self.issues)>=12000: raise ValueError("ERC 发现过多问题，请分批检查图纸")
        x,y=plain(pt); iid,pid=self.inst[inst]
        r=dict(severity=sev,code=code,message=msg,hint=hint,page=pid,pageId=pid,x=x,y=y,ref=ref,instance=iid)
        if obj:r['objectId']=obj
        self.issues.append(r)

    def take(self,n):
        self.count+=n
        if self.count>self.object_limit: raise ValueError("展开后的元件、引脚与导线数量超出范围")

    def walk(self,pid,trail,ancestor,top):
        if len(self.inst)>=MAX_INST: raise ValueError("层次图纸展开数量超出范围")
        pg=self.pages[pid]; i=len(self.inst)
        self.inst.append((trail,pid));self.take(sum(len(pg.get(k,[])) for k in FIELDS))
        pts=set();endpoints=set();junc=set();lpts=defaultdict(list)
        lines=[];links=[];child_ports=defaultdict(list);seen_ids=set()
        def ident(o,what):
            k=text(o.get('id'),what+' ID')
            if k in seen_ids: raise ValueError('图纸内重复对象 ID：'+k)
            seen_ids.add(k);return k
        for o in pg.get('wires',[]):
            k=ident(o,'导线');a=vec(o.get('a'));b=vec(o.get('b'))
            if a==b:
                self.report('warning','zero-wire','零长度导线没有电气作用','删除重叠端点或重新布线。',i,a,obj=k);continue
            pts.update((a,b));endpoints.update((a,b));lines.append((k,a,b))
        for o in pg.get('junctions',[]):
            p=xy(o);junc.add(p);pts.add(p)
        buses=[]
        for bus in pg.get('buses',[]):
            k=ident(bus,'总线');a=vec(bus.get('a'));b=vec(bus.get('b'));ms=bus.get('members',[])
            if not isinstance(ms,list) or len(ms)>256:raise ValueError('总线成员列表无效')
            members=[text(m,'总线成员') for m in ms]
            if len(set(members))!=len(members) or not members:
                self.report('warning','bus-members','总线成员为空或重复','在总线属性内填写互不相同的网络名。',i,a,obj=k)
            buses.append((k,a,b,set(members)))
        for lab in pg.get('labels',[]):
            k=ident(lab,'标签');p=xy(lab);kind=lab.get('kind','net')
            if kind not in ('ground','power','net','port','bus'):raise ValueError('未知的标签类型')
            name=text(lab.get('name',''),'标签名',100,True)
            if kind=='ground' or (kind=='power' and name.upper() in ('0','GND')): name='GND'
            if not name:
                self.report('error','empty-label','网络标签缺少名称','填写网络名称，或删除空标签。',i,p,obj=k);continue
            bus_id=lab.get('busId');bus_at=vec(lab['busAt']) if kind=='bus' and 'busAt' in lab else None
            if kind=='bus' and not any((bus_id==bid if bus_id is not None else on(p,a,b))
                    and (bus_at is None or on(bus_at,a,b)) and name in ms for bid,a,b,ms in buses):
                self.report('error','bus-tap','总线分支 '+name+' 未在落点对应的总线中声明','把分支放在总线上并选定一个已声明的成员。',i,p,obj=k);continue
            pts.add(p);lpts[p].append((name,kind,k))
            self.labels.append((i,p,name,kind,top));self.loc_labels[i,p].append((name,kind))
            if kind=='port': child_ports[name].append(p)
        for part in pg.get('parts',[]):
            k=ident(part,'元件');r=text(part.get('ref',k),'位号',80,True) or k
            pos=xy(part);rot=part.get('rotation',0);mir=part.get('mirror',False)
            if type(rot) not in (int,float) or rot not in (0,90,180,270) or type(mir)!=bool:raise ValueError('无效的元件旋转或镜像')
            pins=rows(part.get('pins',[]),'元件引脚',256);self.take(len(pins))
            pinrows=[];nums=set();nc=part.get('nc',[])
            if not isinstance(nc,list) or len(nc)>256 or any(not isinstance(v,str) for v in nc):raise ValueError('未连接引脚标记无效')
            for pin in pins:
                n=text(str(pin.get('id','')),'引脚 ID',80)
                if n in nums:raise ValueError('重复的引脚 ID：'+r+'.'+n)
                nums.add(n);p=pinpos(pos,pin,rot,mir);pts.add(p);role=text(str(pin.get('role','')),'引脚角色',100,True)
                pinrows.append((n,role,p,n in nc))
                self.pins_at[i,p].append((k,n,r,n in nc))
            if not set(nc)<=nums:
                self.report('warning','unknown-nc','未连接标记指向不存在的引脚','删除失效的 NC 标记。',i,pos,r,k)
            refkey=(None if top else i,r.casefold())
            props=part.get('props') or {}
            unit=props.get('sourcePartId')
            package=(props.get('deviceId'),props.get('symbolId'),props.get('sku'))
            prior=self.refs.setdefault(refkey,[])
            if prior:
                # Keep model blocking in place. A shared physical ref does not bind a chip.
                split=(part.get('kind')=='UNSUPPORTED' and all(package) and unit and nums and
                       all(pkg==package and prev and prev!=unit and previous and nums.isdisjoint(previous)
                           and typ=='UNSUPPORTED' for pkg,prev,previous,typ in prior))
                if split:
                    self.report('warning','split-package',r+' 为多单元器件，分单元核对引脚。','需确认共用电源及完整封装模型。',i,pos,r,k)
                else:
                    self.report('error','duplicate-ref','位号重复：'+r,'为同一设计层级内的每个元件分配唯一位号。',i,pos,r,k)
            prior.append((package,unit,nums,part.get('kind')))
            st=part.get('sheetId');kind=text(part.get('kind','?'),'元件类型',32).upper()
            if kind=='X' and st:
                st=text(st,'子图纸 ID');links.append((k,r,st,pinrows,pos))
            else:
                self.device(i,k,r,kind,part,pos,pinrows)
        # A geometric contact exists at a conductor endpoint, T, pin touching a single
        # trace, or explicit junction. A floating label at an unmarked X cannot
        # disambiguate either trace; report it rather than implicitly shorting both.
        candidates=wire_index(lines)
        jobs=defaultdict(list)
        for p in pts:
            indices=candidates(p)
            self.tests+=len(indices)
            if self.tests>MAX_TESTS:raise ValueError('图纸过于密集，请分开编辑或减少重复布线')
            self.uf.find((i,p))
            hits=sorted(idx for idx in indices if on(p,lines[idx][1],lines[idx][2]))
            if len(hits)>1 and p not in endpoints and p not in junc:
                _,a,b=lines[hits[0]]
                if any(not (b[0]-a[0])*(q[1]-u[1])==(b[1]-a[1])*(q[0]-u[0]) for _,u,q in (lines[t] for t in hits[1:])):
                    self.report('error','ambiguous-crossing','裸交叉处的标签或引脚无法确定归属','要短接请放置连接点；要接一根线请把锚点移开交叉处。',i,p);hits=[]
            for idx in hits: jobs[idx].append(p)
            self.contacts[i,p]=len(hits)
        for idx,(k,a,b) in enumerate(lines):
            cs=sorted(jobs[idx],key=lambda p:((p[0]-a[0])*(b[0]-a[0])+(p[1]-a[1])*(b[1]-a[1])))
            for u,v in zip(cs,cs[1:]):
                self.uf.union((i,u),(i,v));self.edgedegr[i,u]+=1;self.edgedegr[i,v]+=1
                self.lines.append((i,k,u,v))
            self.take(len(cs))
        physical_names=defaultdict(set)
        for p,ls in lpts.items():
            nr=self.uf.find((i,p));physical_names[nr].update(n for n,_,_ in ls)
        for (ii,p),names in physical_names.items():
            if len(names)>1:
                self.report('error','net-name-conflict','同一导体有不同网络名：'+'、'.join(sorted(names)),'统一名称或断开误接的导线。',i,p)
        for p,labels in lpts.items():
            for name,kind,k in labels:
                self.uf.union((i,p),('local',i,name))
                if kind in ('ground','power') or top and kind=='port':
                    self.uf.union((i,p),('global',name))
                if not self.contacts[i,p] and not self.pins_at.get((i,p)) and len(labels)==1:
                    self.report('warning','orphan-label',name+' 标签未接触导线或引脚','把锚点吸附到导线或引脚上。',i,p,obj=k)
        # Tiles are for the old single-schematic renderer only. ERC coordinates above
        # remain in original page space. Disjoint pages must never share a probe point.
        extent=[*pts,*[p for _,_,_,_,p in links],(0,0)];left=min(p[0] for p in extent);right=max(p[0] for p in extent)
        off=0 if self.tile_right is None else self.tile_right+180*SCALE-left
        self.xyoff[i]=off;self.tile_right=right+off
        for k,r,st,pr,pos in links:
            if st not in self.pages or st in ancestor+(pid,) or len(ancestor)>=MAX_DEPTH:
                self.report('error','hierarchy-reference',r+' 子图纸不存在、循环引用或层级过深','选择有效且无循环的子图纸。',i,pos,r,k);continue
            ch,ports=self.walk(st,trail+(k,),ancestor+(pid,),False)
            used=Counter()
            for n,role,p,nc in pr:
                used[role]+=1
                if role not in ports:
                    self.report('error','hierarchy-port',r+' 引脚 '+n+' 找不到同名子图纸端口 '+role,'引脚角色必须等于子图纸端口名称（区分大小写）。',i,p,r,k);continue
                self.uf.union((i,p),(ch,ports[role][0]))
                # Bridges may span physically separate pages. Expose both sides
                # as named islands to the legacy bridge-current measurement proof.
                self.blocks.append((i,p));self.blocks.append((ch,ports[role][0]))
            unmatched=set(ports)-set(used)
            if unmatched or any(n>1 for n in used.values()):
                self.report('error','hierarchy-ports-mismatch',r+' 的端口映射不完整或重复','同步端口后检查：'+', '.join(sorted(unmatched)),i,pos,r,k)
        return i,child_ports


    def device(self,i,k,r,kind,raw,pos,pr):
        active=kind in ('D','Q','U','M')
        value=text(str(raw.get('value','')),'元件值',160,True)
        model=text(str(raw.get('model','')),'模型名',100,True)
        roles=[PIN_ROLE.get(t.upper(),t.upper()) for _,t,_,_ in pr]
        unresolved=[];typ='';scope=''
        def err(code,msg,hint):
            unresolved.append(msg);self.report('error',code,msg,hint,i,pos,r,k)
        if kind in ('R','C'):
            if len(pr)!=2:err('pin-count',r+' 的两端元件必须有两个引脚','核对符号和元件类型。')
            try:magnitude(value,kind)
            except (ValueError, OverflowError):
                err('invalid-value',r+' 的元件值无效：'+value,'采用正有限数值，例如 10k 或 100nF。')
        elif kind=='TERMINAL':
            if not 1<=len(pr)<=64:err('pin-count',r+' 的无源端子引脚数无效','检查来源图纸上的端子。')
            typ='TERMINAL';scope='无源连接器或测试端子。焊盘之间默认互不相连，不提供激励。'
        elif kind=='Z':
            from stock_devices import registry
            value=(model or value).upper()
            row=registry().get(value)
            if not row or row['kind']!='Z':
                err('unsupported-model',r+' 缺少已安装的料号模型：'+value,'从扩展元件库重新选取器件。')
            else:
                def rk(n,t):return (str(n),t.strip().upper())
                by={rk(n,t):q for q in pr for n,t,_,_ in [q]}
                need=[rk(q['id'],q['role']) for q in row['pins']]
                if len(pr)!=len(need) or set(by)!=set(need):
                    err('model-pin-mismatch',r+' 的端子与料号模型不匹配','按元件库中标出的端子和角色接线。')
                else:
                    pr=[by[k] for k in need];roles=[t for _,t in need]
                typ='STOCK';scope=row['scope']
                if not hasattr(self,'model_values'):self.model_values={}
                setting=str(raw.get('value') or '')
                self.model_values[i,k]=setting if setting!=value else ''
        elif active:
            value=(model or value).upper()
            if model_kind(value)!=kind:
                err('unsupported-model',r+' 缺少受支持的模型：'+(value or '未指定'),'选择与器件类型、引脚角色匹配的内置模型。')
            else:
                if not model_available(value):
                    err('model-unavailable',f'{r} 已识别 {value}，当前安装缺少对应仿真模型','安装该型号模型或在建模实验室生成有明确适用范围的候选。')
                need=list(model_roles(value))
                if sorted(roles)!=sorted(need):
                    err('model-pin-mismatch',r+' 的引脚与模型角色不符','核对引脚数量和角色：'+', '.join(need))
                else:
                    pr=[pr[roles.index(j)] for j in need];roles=need
                generic=EDUCATIONAL_MODELS.get(value)
                if generic: typ,scope=generic[1],generic[3]
                else: typ=CATALOG.get(value,{}).get('type',kind)
        else:
            err('unsupported-model',r+' 类型 '+kind+' 尚未接入求解器','可以继续绘图或导出；进行仿真前请换成支持的模型。')
        changes=(raw.get('props') or {}).get('simParams')
        if changes:
            from device_params import validate_model
            try:
                if not hasattr(self,'sim_params'): self.sim_params={}
                self.sim_params[i,k]=validate_model({'kind':kind,'value':value},changes)
            except ValueError as e:
                err('invalid-model-parameter',r+' '+str(e),'重新打开元件参数修改或恢复型号默认。')
        from native_part_metadata import metadata_for_graph
        metadata=metadata_for_graph(raw,[q[0] for q in pr])
        if metadata:self.source_metadata[i,k]=metadata
        self.parts.append((i,k,r,kind,value,pos,pr,roles,typ,scope,unresolved))

    def simxy(self,i,p): return plain((p[0]+self.xyoff[i],-p[1]))

    def finish(self):
        candidate=[pid for pid,p in self.pages.items() if not p.get('template',False)]
        if not candidate:raise ValueError("至少需要一张非模板图纸作为顶层")
        # A referenced sheet is a child even in older files without the optional
        # template flag. Never accidentally simulate a third copy of two instances.
        edges={pid:{p['sheetId'] for p in pg.get('parts',[]) if p.get('kind')=='X' and
                    isinstance(p.get('sheetId'),str) and p['sheetId'] in self.pages}
               for pid,pg in self.pages.items()}
        def closure(starts):
            seen=set();stack=list(starts)
            while stack:
                node=stack.pop()
                if node not in seen:seen.add(node);stack.extend(edges[node]-seen)
            return seen
        refs={ch for pid in closure(candidate) for ch in edges[pid]}
        top=[pid for pid in candidate if pid not in refs]
        if self.root in top:top.remove(self.root);top.insert(0,self.root)
        seen=closure(top)
        for pid in candidate:  # surface even a disconnected cycle
            if pid not in seen:top.append(pid);seen.update(closure([pid]))
        for pid in top:self.walk(pid,(pid,),(),True)
        # An uninstantiated template is not an electrical page. Structural ERC
        # of that page is run when it is instantiated, never as a second circuit.
        uf=self.uf;rpoints=defaultdict(list);named=defaultdict(list)
        for coord in self.contacts:rpoints[uf.find(coord)].append(coord)
        for i,p,n,kind,topflag in self.labels:named[uf.find((i,p))].append((n,kind,i,p,topflag))
        # Preserve unambiguous signal names for the old B/C/D instruments and
        # disambiguate equal, unrelated local labels. True global names win.
        selected={}; groups=defaultdict(list)
        def sortpoint(row):return (row[0],row[1][0],row[1][1])
        roots=sorted(rpoints,key=lambda rt:min(map(sortpoint,rpoints[rt])))
        for rt in roots:
            if not named[rt]:continue
            named[rt].sort(key=lambda z:(0 if z[1]=='ground' else 1 if z[1]=='power' else 2 if z[4] and z[1]=='port' else 3 if z[4] else 4,z[2],z[0]))
            row=named[rt][0];selected[rt]=row;groups[row[0]].append(rt)
        names={}
        reserved=set(groups);taken=set()
        def fresh(s,allow=False):
            new=s;k=1
            while new in taken or (not allow and new in reserved):k+=1;new=s+'_'+str(k)
            taken.add(new);return new
        for base,rts in groups.items():
            for rt in rts:
                _,kind,i,_,topflag=selected[rt]
                is_global=kind in ('ground','power') or kind=='port' and topflag
                trail=self.inst[i][0]
                candidate=base if len(rts)==1 or is_global else '/'.join(trail)+':'+base
                names[rt]=fresh(candidate,candidate==base)
        for n,rt in enumerate(roots,1):
            if rt not in names:names[rt]=fresh('N_auto_'+str(n))
        parts=[];drivers=defaultdict(list);has_gnd=False;pinroots=set();rolehits=defaultdict(list);clusters=UF();anchors=defaultdict(set);power=defaultdict(set)
        from designlab.dc_layout import page_hints
        regions={page:page_hints(pg) for page,pg in self.pages.items()}
        uidseen=set()
        for i,k,r,kind,value,pos,pr,roles,typ,scope,unresolved in self.parts:
            trail,pid=self.inst[i];roots_part=[uf.find((i,p)) for _,_,p,_ in pr];pinroots.update(roots_part)
            for rr in roots_part:clusters.union(roots_part[0],rr)
            # Keep conventional IDs for a single root page, and guarantee uniqueness
            # for repeated instances even if the hierarchical path has '/'s in it.
            encoded=lambda path:'/'.join(el.replace('%','%25').replace('/','%2F') for el in path)
            id_=k if len(top)==1 and len(trail)==1 else encoded((*trail,k))
            if id_ in uidseen:
                suffix=2
                while id_+'#'+str(suffix) in uidseen:suffix+=1
                id_=id_+'#'+str(suffix)
            uidseen.add(id_)
            display=r if len(trail)==1 else encoded((*trail[1:],r))
            simpos=self.simxy(i,pos)
            rec=dict(id=id_,editorId=k,ref=display,kind=kind,value=value,x=simpos[0],y=simpos[1],pageId=pid,instance=list(trail),
                     pins=[self.simxy(i,p) for _,_,p,_ in pr],nets=[names[rt] for rt in roots_part],
                     pin_numbers=[n for n,_,_,_ in pr],pin_roles=roles,pending_roles=[],model_type=typ,
                     identities=[value] if value else [],sku=None,unresolved=unresolved)
            if kind=='Z':
                from stock_devices import registry
                stock=registry().get(value,{})
                rec.update(sku=stock.get('sku'),model_label=stock.get('mpn') or stock.get('title') or value, model_setting=getattr(self,'model_values',{}).get((i,k),'') )
            if (i,k) in getattr(self,'sim_params',{}):rec['sim_params']=self.sim_params[i,k]
            meta=self.source_metadata.get((i,k))
            if meta:
                rec['sourceMetadata']=meta
                if not rec.get('sku') and meta.get('sku'):rec['sku']=meta['sku']
                if meta.get('mpn'):rec['identities']=list(dict.fromkeys([meta['mpn'],*rec['identities']]))
            if k in regions[pid]:rec['dc_region']=regions[pid][k]
            if scope:rec['model_scope']=scope
            parts.append(rec)
            for j,rr in enumerate(roles):
                rolehits[roots_part[j]].append((kind,rr,i,pr[j][2],r,k,pr[j][3]))
                if rr=='OUT' and kind!='TERMINAL':drivers[roots_part[j]].append((i,pr[j][2],r,k))
            if kind=='U' and 'VP' in roles and 'VN' in roles and roots_part[roles.index('VP')]==roots_part[roles.index('VN')]:
                self.report('error','supply-short',r+' 的正负供电脚短接','把 VP 与 VN 接到不同的供电网络。',i,pos,r,k)
            if kind in ('R','C','D') and len(roots_part)==2 and roots_part[0]==roots_part[1]:
                self.report('warning','shorted-part',r+' 的两端属于同一个网络','检查跨线或网络名是否误接。',i,pos,r,k)
        for rt in roots:
            rails={n for n,kind,i,p,topflag in named[rt] if kind in ('ground','power')}
            if len(rails)>1:
                _,_,i,p,_=named[rt][0]
                self.report('error','power-net-short','不同电源网络短接：'+'、'.join(sorted(rails)),'断开冲突电源之间的连接。',i,p)
            for name,kind,i,p,topflag in named[rt]:
                sg=tuple(self.simxy(i,p));anchors[names[rt]].add(sg)
                if kind in ('ground','power'):power[names[rt]].add(sg)
                if kind=='ground' or (kind=='power' and name=='GND'):has_gnd=True
            pins=rolehits[rt]
            if pins and not any(t[-1] for t in pins) and not named[rt] and all(
                    k in ('U','M') and role in ('POS','NEG','G') for k,role,*_ in pins):
                _,_,i,p,r,k,_=pins[0]
                self.report('warning','undriven-input','网络 '+names[rt]+' 只连接了高阻输入，没有可见驱动或偏置','核对信号驱动、偏置电阻或外部激励连接。',i,p,r,k)
            outs=drivers[rt]
            if len(outs)>1 or outs and rails:
                i,p,r,k=outs[0]
                self.report('error','output-short','输出端直接连到另一个输出或电源轨：'+names[rt],'检查输出驱动冲突，必要时通过负载连接。',i,p,r,k)
        for i,p in self.blocks:
            net=names[uf.find((i,p))];anchors[net].add(tuple(self.simxy(i,p)))
        for (i,p),ls in self.pins_at.items():
            for k,n,r,nc in ls:
                attached=bool(self.contacts.get((i,p)) or len(ls)>1 or self.loc_labels.get((i,p)))
                if not nc and not attached:
                    self.report('error','unconnected-pin',r+'.'+n+' 未连接','从引脚端点布线、放置网络标签，或显式标记 NC。',i,p,r,k)
                if attached and nc:
                    self.report('error','nc-connected',r+'.'+n+' 已接线但仍标记 NC','删除 NC 标记或断开该引脚。',i,p,r,k)
        for (i,p),degree in self.edgedegr.items():
            if degree==1 and not self.pins_at.get((i,p)) and not self.loc_labels.get((i,p)):
                self.report('warning','dangling-wire','导线末端悬空','接到引脚、其他导线或放置有意的端口标签。',i,p)
        if not has_gnd and parts:
            self.report('warning','no-ground','未放置参考地符号','放置 GND，或在仿真时明确指定参考节点。',0)
        islands=defaultdict(list)
        for rt in roots:
            if rt in pinroots:islands[clusters.find(rt)].append(rt)
        if len(islands)>1:
            for rs in islands.values():
                # External sources in the workbench can intentionally complete a floating
                # subcircuit; diagnose structurally, but don't invent a supply or block it.
                if any(k in ('ground','power','port') for rt in rs for _,k,_,_,_ in named[rt]):continue
                i,p=min(q for rt in rs for q in rpoints[rt])
                self.report('warning','isolated-island','本组元件与其余电路、地或外部端口隔离','检查断线，或在工作台上显式接入参考和激励。',i,p)
        if not parts:
            self.report('error','empty-circuit','工程中没有可仿真的元件','从元件库放置元件并接线。',0)
        for rt in roots:
            pts=rpoints[rt]
            if rt not in pinroots and any(self.edgedegr.get(q) for q in pts):
                i,p=min(pts);self.report('warning','orphan-net','导线上没有接入元件：'+names[rt],'连接元件或移除闲置导线；该网络不参与求解。',i,p)
        # Keep non-device geometry available for electrical inspection, without
        # making annotation-only islands into SPICE nodes.
        wires=[dict(id=k,a=self.simxy(i,u),b=self.simxy(i,v),net=names[uf.find((i,u))],pageId=self.inst[i][1],instance=list(self.inst[i][0])) for i,k,u,v in self.lines]
        return dict(sheet=self.name,nets=sorted(names[rt] for rt in pinroots),parts=parts,wires=wires,
                    issues=[r['message'] for r in self.issues if r['severity']=='error'],erc=self.issues,
                    wire_named_anchors={n:sorted(v) for n,v in anchors.items()},wire_power_anchors={n:sorted(v) for n,v in power.items()})

