"""Whole-board DC copper extraction, not ideal-net import or a field solver.
All coordinates/widths in mm. Electrical identities include copper layer AND physical
position. Only intersections/contacts of actual copper may join an electrical node.
"""
from __future__ import annotations
import math
from collections import defaultdict, Counter
EPS = 1e-7

def finite(x, name, lo, hi):
    if isinstance(x, bool) or x is None: raise ValueError(name+' missing')
    n=float(x)
    if not math.isfinite(n) or not lo<=n<=hi: raise ValueError(name+' invalid')
    return n

def coord(x):
    if not isinstance(x,(list,tuple)) or len(x)!=2:raise ValueError('coordinate missing')
    return tuple(round(finite(i,'coordinate',-1e6,1e6),7) for i in x)

def sub(a,b):return (a[0]-b[0],a[1]-b[1])
def dot(a,b):return a[0]*b[0]+a[1]*b[1]
def cross(a,b):return a[0]*b[1]-a[1]*b[0]
def interp(a,b,t):return tuple(round(x+(y-x)*t,7) for x,y in zip(a,b))
def proj(p,a,b):
    v=sub(b,a); d=dot(v,v)
    t=max(0.,min(1.,dot(sub(p,a),v)/d)) if d else 0.
    q=(a[0]+v[0]*t,a[1]+v[1]*t)
    return math.dist(q,p),t
def intersection(a,b,c,d):
    """Centerline intersection, no collinear overlap approximation."""
    u=sub(b,a);v=sub(d,c); w=sub(c,a); den=cross(u,v)
    if abs(den)<=1e-12*max(math.dist(a,b)*math.dist(c,d),1):
        if abs(cross(w,u))>EPS*max(math.dist(a,b),EPS):return None
        points={p for p in (a,b,c,d) if proj(p,a,b)[0]<=EPS and proj(p,c,d)[0]<=EPS}
        if len(points)>1:return 'overlap'
        return next(iter(points),None)
    t=cross(w,v)/den; h=cross(w,u)/den
    if -EPS/max(math.dist(a,b),EPS)<=t<=1+EPS/max(math.dist(a,b),EPS) and -EPS/max(math.dist(c,d),EPS)<=h<=1+EPS/max(math.dist(c,d),EPS):
        for p in (a,b,c,d):
            if proj(p,a,b)[0]<=EPS and proj(p,c,d)[0]<=EPS:return p
        return interp(a,b,min(1,max(0,t)))
    return None
def segdist(a,b,c,d):
    if math.dist(a,b)<EPS:return proj(a,c,d)[0]
    if math.dist(c,d)<EPS:return proj(c,a,b)[0]
    if intersection(a,b,c,d) is not None:return 0.
    return min(proj(a,c,d)[0],proj(b,c,d)[0],proj(c,a,b)[0],proj(d,a,b)[0])
def sides(poly):
    return list(zip(poly,poly[1:]+poly[:1])) if len(poly)>2 else [(poly[0],poly[-1])]
def inside(p,poly):
    if len(poly)<3:return False
    sig=[cross(sub(b,a),sub(p,a)) for a,b in sides(poly)]
    return min(sig)>=-EPS or max(sig)<=EPS
def coredist(p,q):
    if inside(p[0],q) or inside(q[0],p):return 0.
    return min(segdist(a,b,c,d) for a,b in sides(p) for c,d in sides(q))
def padshape(center,size,shape,deg,ratio=None):
    # Regular pad = rotated convex core plus a circular rim. Exact shape for these forms.
    w,h=(finite(i,'pad dimension',1e-6,1000) for i in size)
    if shape=='circle' and abs(w-h)>EPS:raise ValueError('noncircular circle pad')
    if shape in ('circle','oval'):r=min(w,h)/2
    elif shape=='rect':r=0.
    elif shape=='roundrect':
        r=min(w,h)*finite(ratio,'roundrect radius ratio',0,0.5)
    else:raise ValueError('unsupported pad shape: '+str(shape))
    x=w/2-r;y=h/2-r
    corners=([(0,0)] if max(x,y)<=EPS else [(-x,0),(x,0)] if y<=EPS else [(0,-y),(0,y)] if x<=EPS else [(-x,-y),(x,-y),(x,y),(-x,y)])
    # KiCad board XY increases downwards; positive pad orientation is CCW on screen.
    angle=-math.radians(finite(deg,'pad angle',-1e5,1e5));c=math.cos(angle);s=math.sin(angle)
    return [(center[0]+a*c-b*s,center[1]+a*s+b*c) for a,b in corners],r

class UF:
    def __init__(self):self.p={};self.size={}
    def make(self,x):
        if x not in self.p:self.p[x]=x;self.size[x]=1
        return x
    def root(self,x):
        while self.p[x]!=x:
            self.p[x]=self.p[self.p[x]];x=self.p[x]
        return x
    def join(self,x,y):
        a,b=self.root(x),self.root(y)
        if a==b:return
        if self.size[a]<self.size[b]:a,b=b,a
        self.p[b]=a;self.size[a]+=self.size[b]

def extract(project,options=None):
    """No partial geometry is solve-eligible. Losses model uniform copper, not EM/temperature."""
    b=project.get('pcb',{}) if isinstance(project,dict) else {};o=options or {}
    issues=[];counts=Counter(); coverage={'scope':'whole_board','per_net':{},'islands':{},'complete':False}
    sha=project.get('source_sha256','') if isinstance(project,dict) else ''
    result={'status':'blocked','source_sha256':sha,'nodes':[],'edges':[],'pads':{},'issues':issues,'coverage':coverage,
            'assumptions':['DC at fixed resistivity; uniform rectangular trace cross-section; rounded trace end effects, spreading/contact resistance and thermal feedback not modeled.',
                           'Pads/annular lands equipotential per copper layer; a through-hole package terminal is referenced to its first copper layer unless pad_terminal_layers overrides.']}
    def issue(code,detail,net='',source='board',severity='error'):
        counts[code]+=1
        if len(issues)<300:issues.append(dict(code=code,detail=str(detail),net=net,source=source,severity=severity))
    def finish():
        coverage['issue_counts']=dict(counts);coverage['reported_issues']=len(issues);coverage['complete']=not bool(counts)
        result['status']='ready' if coverage['complete'] else 'blocked'
        return result
    try:
        if not isinstance(b,dict) or not b or not isinstance(o,dict):raise ValueError('invalid board/options')
        if not b.get('dc_geometry_audited'):issue('geometry_not_audited','Reimport with a copper-aware parser')
        if len(sha)!=64 or any(c not in '0123456789abcdef' for c in sha):issue('missing_source_hash','Board source SHA-256 required')
        segs=b.get('segments',[]);ps=b.get('pads',[]);vs=b.get('vias',[])
        coverage.update(input_segments=len(segs),input_pads=len(ps),input_vias=len(vs),input_zones=b.get('zones',0))
        for k in b.get('dc_unmodeled',[]):issue('unmodeled_copper',k)
        for k,v in (b.get('not_shown') or {}).items():
            if v:issue('incomplete_geometry',f'{k}: {v}')
        zr=b.get('zone_records',[])
        if len(zr)!=b.get('zones',0):issue('unresolved_zones','Zone inventory missing or not reconciled')
        for i,z in enumerate(zr):
            if not z.get('keepout'):issue('unmodeled_zone','Copper pour not discretized; refusing full-board result',z.get('net',''),z.get('source_id') or 'zone:'+str(i))
        layers=[x for x in (b.get('copper_layers') or b.get('layers',[])) if isinstance(x,str) and x.endswith('.Cu') and x!='*.Cu']
        if not b.get('copper_layers'):
            if set(layers)=={'F.Cu','B.Cu'}:layers=['F.Cu','B.Cu']
            elif len(layers)>1:issue('missing_layer_order','Unordered multilayer stack; reimport with physical Z order')
        if len(set(layers))!=len(layers) or not layers:issue('missing_layer_order','Physical copper layers are required')
        stack=b.get('dc_stackup_layers',[])
        zs=o.get('layer_z_mm',{});zsrc='explicit.layer_z_mm'
        if zs:
            zs={l:finite(zs[l],'layer depth',-100,100) for l in layers}
        else:
            z=0.;zs={};zsrc='board.stackup';seen=[];insulated=False
            for item in stack:
                n=item.get('name');typ=(item.get('type') or '').casefold()
                if n not in layers and typ not in ('core','prepreg'):
                    if seen and len(seen)<len(layers):zs={};break
                    continue
                if item.get('thickness_mm') is None or item.get('unresolved_sublayers'):zs={};break
                t=finite(item['thickness_mm'],'layer thickness',1e-8,100)
                if n in layers:
                    if (seen and not insulated) or n in zs:zs={};break
                    zs[n]=z+t/2;seen.append(n);insulated=False
                else:insulated=True
                z+=t
            if seen!=layers or not all(l in zs for l in layers):zs={}
            if not zs and len(layers)==2 and o.get('board_thickness_mm') is not None:
                zs={layers[0]:0.,layers[1]:finite(o['board_thickness_mm'],'effective layer spacing',1e-4,100)}
                zsrc='explicit.board_thickness_mm (effective two-layer copper-center spacing)'
        if zs and any(zs[x]>=zs[y] for x,y in zip(layers,layers[1:])):raise ValueError('copper layer depths must increase in physical order')
        rho=finite(o.get('rho_ohm_m',1.724e-8),'Cu resistivity',1e-9,1e-6)
        result['rho_ohm_m']=rho
        # Reserve an internal prefix that cannot collide with a user-defined electrical net.
        reserved='@unassigned:'
        declared=[str(q.get('net','')) for q in [*segs,*ps,*vs]]
        while any(n.startswith(reserved) for n in declared):reserved='@'+reserved
        known=dict(b.get('dc_stackup_um') or {});copt=o.get('copper_um');per=defaultdict(Counter)
        def thickness(l):
            c=copt.get(l) if isinstance(copt,dict) else copt
            return (finite(c,'explicit copper um',0.1,2000),'explicit.copper_um') if c is not None else (finite(known.get(l),'stackup copper um '+l,0.1,2000),'board.dc_stackup_um')
        lands=[];tracks=[];bylayer=defaultdict(list);u=UF();padkeys=defaultdict(list);barrels=[]
        def node(n,l,p):return u.make((n,l,*p))
        def obj(kind,n,l,poly,r,src,**kw):
            xs=[x for x,_ in poly]; ys=[y for _,y in poly]
            d=dict(kind=kind,net=n,l=l,poly=poly,r=r,src=src,box=(min(xs)-r,max(xs)+r,min(ys)-r,max(ys)+r),**kw)
            bylayer[l].append(d);return d
        def addland(n,l,at,poly,rad,src,**kw):
            d=obj('land',n,l,poly,rad,src,node=node(n,l,at),at=at,**kw);lands.append(d);return d
        for i,s in enumerate(segs):
            n=s.get('net','');l=s.get('layer','');src=s.get('source_id') or f'segment:{i+1}';per[n]['segments']+=1
            if not n:issue('unnamed_track','Track has no authoritative net assignment',n,src)
            if 'mid' in s:issue('unmodeled_arc','Arc not discretized; chord is not a substitute',n,src);continue
            try:
                a,bp=coord(s['start']),coord(s['end']);w=finite(s['width'],'trace width',1e-5,1000)
                if l not in layers or math.dist(a,bp)<=EPS:raise ValueError('degenerate trace or unknown copper layer')
                th,ts=thickness(l)
                d=obj('track',n,l,[a,bp],w/2,src,a=a,b=bp,w=w,th=th,ts=ts,cuts={a,bp},index=i)
                tracks.append(d)
            except (KeyError,TypeError,ValueError) as e:issue('invalid_track',e,n,src)
        def plated(n,at,ls,src,drill,k):
            if len(ls)<=1:return
            try:
                plating=finite(o.get('plating_um'),'explicit finished barrel plating (um)',0.1,500)
                dims=list(drill) if isinstance(drill,(list,tuple)) else [drill]
                if len(dims) not in (1,2):raise ValueError('missing finished round or obround hole size')
                dims=[finite(v,'finished hole size mm',0.001,100) for v in dims]
                d=min(dims);straight=max(dims)-d
                if not all(l in zs for l in ls):raise ValueError('missing stackup or explicit layer-center spacing')
                t=plating/1000.
                area=(math.pi*d+2.*straight)*t+math.pi*t*t # uniform plating about a circle or obround, mm²
                for a,g in zip(ls,ls[1:]):
                    span=zs[g]-zs[a]
                    barrels.append((node(n,a,at),node(n,g,at),rho*1000.*span/area,k,n,src,dict(layers=[a,g],drill_mm=d,drill_diameters_mm=dims,barrel_area_mm2=area,plating_um=plating,length_mm=span,depth_source=zsrc)))
            except (TypeError,ValueError) as e:issue('missing_barrel_model',e,n,src)

        for i,p in enumerate(ps):
            n=p.get('net','');ref=str(p.get('ref',''));num=str(p.get('number',''));key=ref+'.'+num
            src=p.get('source_id') or f'pad:{i+1}:{key}';kind=p.get('technology') or p.get('type');per[n]['pads']+=1
            try:
                at=coord(p['at']); orig=p.get('layers',[]);ls=[l for l in layers if l in orig or '*.Cu' in orig or 'F&B.Cu' in orig and l in ('F.Cu','B.Cu')]
                if kind=='np_thru_hole':
                    # No conducting contact is created. A track crossing a mechanical hole is not a good resistor.
                    if n:issue('mechanical_net','Unplated hole with a named net',n,src)
                    dims=p.get('drill_diameters_mm') or [p.get('drill_mm')]
                    if len(dims)==1:dims=dims*2
                    if any(abs(v)>EPS for v in p.get('drill_offset',[0,0])):raise ValueError('offset hole not supported')
                    poly,rad=padshape(at,dims,'oval',p.get('angle',0))
                    for l in layers:obj('hole','',l,poly,rad,src)
                    if p.get('size') and any(float(x)>float(y)+EPS for x,y in zip(p['size'],dims)):issue('mechanical_pad_copper','Non-plated pad may have annular copper not modeled',n,src)
                    continue
                if not ls:
                    if n or kind not in ('connect','aperture'):raise ValueError('no physical copper layer')
                    continue
                if p.get('chamfer_pad') or p.get('remove_unused_layers') or p.get('keep_end_layers') or p.get('layer_connection_policy_supported') is False:raise ValueError('custom copper landing/layer policy not modeled')
                if kind not in ('smd','thru_hole','connect'):raise ValueError('unsupported pad technology '+str(kind))
                if kind=='thru_hole' and len(ls)<2:raise ValueError('PTH does not identify at least two plated copper layers')
                if b.get('format')!='kicad_pcb' and p.get('shape')=='oval' and abs(float(p['size'][0])-float(p['size'][1]))>EPS and p.get('native_pad_shape')!='OVAL':
                    raise ValueError('noncircular native pad: ellipse or stadium geometry not established')
                if kind!='thru_hole' and len(ls)!=1:raise ValueError('ambiguous multilayer non-PTH land')
                if any(abs(float(v))>EPS for v in p.get('drill_offset',[0,0])):raise ValueError('offset hole not supported')
                poly,rad=padshape(at,p['size'],p['shape'],p.get('rotation',p.get('angle',0)),p.get('roundrect_rratio'))
                # Distinct unassigned copper must not be implicitly shorted by blank net names.
                nn=n or f'{reserved}{i+1}'
                for l in ls:addland(nn,l,at,poly,rad,src)
                if ref and num:
                    terminal=(o.get('pad_terminal_layers') or {}).get(key,ls[0])
                    if terminal not in ls:raise ValueError('terminal layer is not a pad layer')
                    padkeys[key].append(node(nn,terminal,at))
                if kind=='thru_hole':
                    plated(nn,at,ls,src,p.get('drill_diameters_mm') if p.get('drill_shape')=='oval' else p.get('drill_mm'),'pth')
            except (KeyError,ValueError,TypeError) as e:issue('invalid_pad',e,n,src)
        for i,v in enumerate(vs):
            n=v.get('net','');src=v.get('source_id') or f'via:{i+1}';per[n]['vias']+=1
            try:
                if not n:raise ValueError('via missing assigned net')
                ends=v.get('layers') or []
                if len(ends)!=2 or ends[0] not in layers or ends[1] not in layers or ends[0]==ends[1]:raise ValueError('invalid via start/end layers')
                i1,i2=sorted(layers.index(l) for l in ends);ls=layers[i1:i2+1]
                if v.get('via_kind','through') not in ('through','blind'):raise ValueError('unsupported via/barrel profile; no cylindrical approximation for microvias')
                if v.get('layer_connection_policy_supported') is False or any(v.get(k) for k in ('remove_unused_layers','keep_end_layers','unconnected_layer_mode')):raise ValueError('per-layer via pad removal not modeled')
                at=coord(v['at']);d=finite(v.get('size'),'via diameter',1e-4,100);dr=finite(v.get('drill'),'finished drill',1e-4,d)
                for l in ls:addland(n,l,at,[at],d/2,src)
                plated(n,at,ls,src,dr,'via')
            except (KeyError,ValueError,TypeError) as e:issue('invalid_via',e,n,src)
        def contact(x,y):
            if x['kind']=='hole' and y['kind']=='hole':return
            if coredist(x['poly'],y['poly'])>x['r']+y['r']+EPS:return
            sx,sy=x['src'],y['src'];n=x['net'];src=f'{sx} / {sy}'
            if x['kind']=='hole' or y['kind']=='hole':
                issue('mechanical_hole_contact','Copper intersects a mechanical drill; no resistance inferred',n,src);return
            if n!=y['net']:
                issue('physical_short',f"Overlapping copper on {x['l']}: {n!r} and {y['net']!r}",n,src);return
            if x['kind']==y['kind']=='track':
                p=intersection(x['a'],x['b'],y['a'],y['b'])
                if p=='overlap':issue('overlap_segments','Collinear copper overlaps; not counted as independent parallel tracks',n,src);return
                if p is None:
                    issue('ambiguous_copper_contact','Finite track widths touch but centerlines do not meet; mesh/contact model needed',n,src);return
                # A narrow fork can share copper for a long distance; two separate strip resistors are then unjustified.
                for e in (x['a'],x['b']):
                    for f in (y['a'],y['b']):
                        de,df=math.dist(e,p),math.dist(f,p)
                        if min(de,df)<=4*max(x['w'],y['w']):continue
                        if dot(sub(e,p),sub(f,p))/(de*df)>0.995:
                            issue('shallow_copper_overlap','Near-collinear fork shares an extended width; copper mesh required',n,src);return
                x['cuts'].add(p);y['cuts'].add(p)
            elif x['kind']==y['kind']=='land':
                if x['at']==y['at'] and x['src']!=y['src']:
                    issue('coincident_lands','Coincident lands/vias may describe the same barrel twice',n,src);return
                u.join(x['node'],y['node'])
            else:
                if x['kind']!='track':x,y=y,x
                a,bp=x['a'],x['b'];land=y['node'];matched=False
                for p in (a,bp):
                    if coredist([p],y['poly'])<=y['r']+EPS:
                        u.join(node(n,x['l'],p),land);matched=True
                if proj(y['at'],a,bp)[0]<=EPS:
                    p=y['at'];x['cuts'].add(p);u.join(node(n,x['l'],p),land);matched=True
                if not matched:issue('ambiguous_pad_contact','Trace grazes a pad or crosses it off-center; landing geometry needs meshing',n,src)
        budget=0
        for l,items in bylayer.items():
            active=[]
            for x in sorted(items,key=lambda s:s['box'][0]):
                x0,x1,y0,y1=x['box'];active=[y for y in active if y['box'][1]>=x0-EPS]
                budget+=len(active)
                if budget>4000000:raise ValueError('geometric contact candidate limit reached; full-board result not certified')
                for y in active:
                    if min(y1,y['box'][3])>=max(y0,y['box'][2])-EPS:contact(x,y)
                active.append(x)
        raw=list(barrels);split=0
        for s in tracks:
            points=sorted(s['cuts'],key=lambda p:dot(sub(p,s['a']),sub(s['b'],s['a'])))
            split+=max(0,len(points)-2)
            for p,q in zip(points,points[1:]):
                d=math.dist(p,q)
                if d<=EPS:continue
                k=node(s['net'],s['l'],p);h=node(s['net'],s['l'],q)
                r=rho*1e6*d/(s['w']*s['th'])
                raw.append((k,h,r,'trace',s['net'],s['src'],{'layer':s['l'],'length_mm':d,'width_mm':s['w'],'copper_um':s['th'],'thickness_source':s['ts'],'start':list(p),'end':list(q),'segment_index':s['index']}))
        ids={};phys=UF()
        for key in u.p:
            k=u.root(key)
            if k not in ids:
                i='n'+str(len(ids)+1);ids[k]=i;phys.make(i)
                result['nodes'].append(dict(id=i,net=k[0],layer=k[1],x_mm=k[2],y_mm=k[3]))
        def idof(k):return ids[u.root(k)]
        shorted=0
        for a,g,r,k,n,src,meta in raw:
            ia,ib=idof(a),idof(g)
            if ia==ib:
                shorted+=1;continue
            phys.join(ia,ib)
            result['edges'].append(dict(id='e'+str(len(result['edges'])+1),a=ia,b=ib,r_ohm=r,kind=k,net=n,source=src,**meta))
            per[n]['modeled_'+k+'_edges']+=1
        for key,values in padkeys.items():
            ids_=set(map(idof,values))
            if len(ids_)==1:result['pads'][key]=next(iter(ids_))
            else:issue('duplicate_physical_pin','Multiple distinct lands share terminal '+key+'; package-terminal bond model required',values[0][0],key)
        islands=defaultdict(lambda:defaultdict(list))
        for v in result['nodes']:islands[v['net']][phys.root(v['id'])].append(v['id'])
        unknown_global=any(i['code'] in ('unresolved_zones','unmodeled_copper','incomplete_geometry','geometry_not_audited','missing_layer_order') or (i['code']=='unmodeled_zone' and not i['net']) for i in issues) or len(issues)>=300
        unknown_nets={i['net'] for i in issues if i['code'] not in ('physical_short',)}
        for n,groups in islands.items():
            coverage['islands'][n]=len(groups);per[n]['nodes']=sum(map(len,groups.values()))
            if len(groups)>1:
                if unknown_global or n in unknown_nets:
                    issue('unresolved_continuity',f'{len(groups)} islands in supported subset; missing geometry prevents an open-circuit verdict',n)
                else:issue('physical_open',f'{len(groups)} distinct copper islands on named net; no connection inferred from name',n)
        for net_name in b.get('nets',[]):
            if net_name not in per:per[net_name]['declared_without_copper']=1
        coverage.update(per_net={n:dict(c) for n,c in sorted(per.items())}, modeled_segments=len(tracks),modeled_barrel_edges=len(barrels), copper_layers=layers,modeled_layer_lands=len(lands),cut_points=split,physical_nodes=len(ids),edges=len(result['edges']),ideal_land_collapsed_edges=shorted, terminal_count=len(result['pads']),checked_candidates=budget)
        if not tracks and not barrels:issue('empty_extraction','No demonstrated board interconnect to simulate')
    except (ValueError,TypeError,KeyError,OverflowError,AttributeError,IndexError) as e:issue('invalid_geometry',e)
    return finish()

