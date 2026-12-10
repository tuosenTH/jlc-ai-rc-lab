"""Process-isolated KiCad native saved-fill copper reader. No refill, no DRC modifications."""
from collections import defaultdict
from pathlib import Path
import hashlib, json, math, sys
import pcbnew as k

def require(x, code, detail):
    if not x:
        raise ValueError(code,detail)
def new(): return k.SHAPE_POLY_SET()
def ring(c): return [[c.CPoint(i).x/1e6,c.CPoint(i).y/1e6] for i in range(c.PointCount())]
def dump(p):
    return [{'outer':ring(p.COutline(i)),'holes':[ring(p.CHole(i,j)) for j in range(p.HoleCount(i))]} for i in range(p.OutlineCount())]
def shape(obj,ly):
    p=new()
    obj.TransformShapeToPolygon(p,ly,0,1000,k.ERROR_INSIDE)
    return p
def hole(obj,via):
    p=new()
    if via:
        c=obj.GetPosition();r=obj.GetDrillValue()/2/math.cos(math.pi/128)
        q=k.SHAPE_LINE_CHAIN()
        for i in range(128):
            t=i*math.tau/128
            q.Append(k.VECTOR2I(round(c.x+r*math.cos(t)),round(c.y+r*math.sin(t))))
        q.SetClosed(True);p.AddOutline(q)
    else: obj.TransformHoleToPolygon(p,0,1000,k.ERROR_OUTSIDE)
    return p
def at(item):
    xy=item.GetPosition();return [xy.x/1e6,xy.y/1e6]
def bounds(p):
    r=p.BBox();return r.GetLeft(),r.GetRight(),r.GetTop(),r.GetBottom()
def near(a,b):
    return a[1]+1000>=b[0] and b[1]+1000>=a[0] and a[3]+1000>=b[2] and b[3]+1000>=a[2]
def pieces(p):
    for j in range(p.OutlineCount()):
        island=new();island.AddOutline(p.COutline(j))
        for h in range(p.HoleCount(j)):island.AddHole(p.CHole(j,h),0)
        yield island,bounds(island)

def export(src, approvals=None, verified=None):
    approvals=approvals or {}
    verified=[] if verified is None else verified
    b=k.LoadBoard(str(src))
    require(b,'native_read_failed','KiCad did not load the board.')
    lids=[l for l in b.GetEnabledLayers().SeqStackupTop2Bottom() if k.IsCopperLayer(l)]
    name=lambda l:b.GetLayerName(l)
    require(len(lids)==b.GetCopperLayerCount(),'missing_layer_order','Native copper order does not reconcile.')
    b.BuildConnectivity()
    areas=defaultdict(new); contacts=defaultdict(list); layerholes=defaultdict(new)
    identified_art=defaultdict(list)
    terms=[]; barrels=[]; names=set(); nc=0; nd=0; fp_count=0
    tracks=list(b.GetTracks());zones=list(b.Zones())
    def net(o):
        nonlocal nc
        if o.GetNetCode()>0 and o.GetNetname():
            names.add(o.GetNetname());return str(o.GetNetCode()),o.GetNetname()
        nc+=1;return 'unassigned:'+str(nc),''
    def add_item(o,n,label,term,ls,isvia=False,drill_layers=None,drill_dims=None):
        nonlocal nd
        pos=at(o);portids={}
        for l in ls:
            p=shape(o,l)
            require(p.Area()>0,'native_empty_land',label+' '+name(l))
            nd+=1;i='n'+str(nd)
            contacts[l,n].append((i,label,p,pos));areas[l,n].BooleanAdd(p)
            portids[l]=i
        if term: terms.append(dict(key=term,n=n,ports={name(l):i for l,i in portids.items()},pos=pos,label=label))
        if drill_layers:
            d=hole(o,isvia)
            require(d.Area()>0,'native_empty_drill',label)
            for l in drill_layers:layerholes[l].BooleanAdd(d)
            if portids:barrels.append(dict(n=n,ports={name(l):v for l,v in portids.items()},dims=drill_dims,kind='via' if isvia else 'pth',label=label))
    def graphics(items,label):
        for draw in items:
            for l in lids:
                if not draw.IsOnLayer(l):continue
                require(isinstance(draw,(k.PCB_SHAPE,k.PCB_TEXT)),'copper_graphic','Unsupported copper graphic object at '+label)
                p=shape(draw,l)
                require(p.Area()>0,'copper_graphic','Empty copper graphic at '+label)
                if label in approvals and name(l)==approvals[label]['layer']:
                    identified_art[label].append((l,p))
                else:areas[l,'isolated_artwork'].BooleanAdd(p)
    graphics(b.GetDrawings(),'board')

    pads_count=0
    for fp in b.GetFootprints():
        fp_count+=1
        ref=fp.GetReference()
        require(not fp.IsNetTie(),'net_tie','Explicit net tie '+ref+' needs a cross-net terminal model.')
        graphics(fp.GraphicalItems(),ref)
        zones.extend(fp.Zones())
        for pa in fp.Pads():
            pads_count+=1
            a=pa.GetAttribute();num=pa.GetNumber()
            n,nn=net(pa);label=ref+'.'+num if num else ref+' (unnumbered)'
            ls=[l for l in lids if pa.FlashLayer(l)]
            dls=None;dims=None
            if pa.GetDrillSizeX()>0:
                require(pa.GetSecondaryDrillSizeX()==0 and pa.GetTertiaryDrillSizeX()==0,
                        'backdrill_unsupported',label)
                q=pa.GetDrillSize();dims=[q.x/1e6,q.y/1e6];dls=lids
                require(min(dims)>0,'missing_finished_drill',label)
                if a==k.PAD_ATTRIB_NPTH:
                    for l in dls:layerholes[l].BooleanAdd(hole(pa,False))
                    require(not nn and not any(shape(pa,l).Area()-hole(pa,False).Area()>1e6 for l in ls),
                            'mechanical_copper','Mechanical hole with assigned net or additional copper: '+label)
                    continue
                require(a==k.PAD_ATTRIB_PTH,'drill_profile',label)
            elif a==k.PAD_ATTRIB_PTH:
                require(False,'missing_finished_drill',label)
            require(ls or not nn,'missing_copper_land',label)
            if ls:add_item(pa,n,label,label if ref and num else None,ls,False,dls,dims)
    vcount=0;scount=0
    for tr in tracks:
        n,nn=net(tr)
        if isinstance(tr,k.PCB_VIA):
            vcount+=1
            require(tr.GetViaType() in (k.VIATYPE_THROUGH,k.VIATYPE_BLIND,k.VIATYPE_BURIED),
                    'unsupported_via_profile','Microvia or noncylindrical via at '+str(at(tr)))
            require(tr.GetSecondaryDrillStartLayer()==k.UNDEFINED_LAYER and tr.GetTertiaryDrillStartLayer()==k.UNDEFINED_LAYER,
                    'backdrill_unsupported',str(at(tr)))
            span=sorted([lids.index(tr.TopLayer()),lids.index(tr.BottomLayer())])
            ls=lids[span[0]:span[1]+1];fl=[l for l in ls if tr.FlashLayer(l)]
            d=tr.GetDrillValue()/1e6
            require(d>0 and len(fl)>0,'invalid_via','Missing via drill or all copper lands at '+str(at(tr)))
            add_item(tr,n,'Via '+str(at(tr)),None,fl,True,ls,[d,d])
        else:
            scount+=1;l=tr.GetLayer()
            require(l in lids,'invalid_track','Track not on a physical copper layer.')
            p=shape(tr,l);require(p.Area()>0,'invalid_track','Degenerate track at '+str(at(tr)))
            areas[l,n].BooleanAdd(p)
    zcount=0;fills=defaultdict(int)
    for z in zones:
        if z.GetIsRuleArea():continue
        ls=[l for l in lids if z.IsOnLayer(l)]
        if not ls:continue
        n,nn=net(z)
        for l in ls:
            require(z.IsFilled() and z.HasFilledPolysForLayer(l),'missing_saved_fill',
                    'Zone '+(nn or '(unassigned)')+' on '+name(l)+' has no saved fill. Refill and save in KiCad, then reimport.')
            p=k.SHAPE_POLY_SET(z.GetFilledPolysList(l));p.Unfracture()
            require(p.Area()>0,'missing_saved_fill','Empty saved zone '+(nn or '(unassigned)')+' on '+name(l))
            areas[l,n].BooleanAdd(p);fills[l,n]+=1
        zcount+=1
    joins=[]
    def diff(a,b):
        v=k.SHAPE_POLY_SET(a);v.BooleanIntersection(b)
        return v.Area()
    def nname(n):return b.FindNet(int(n)).GetNetname() if n.isdecimal() else n
    for ref,spec in approvals.items():
        expected={tuple(sorted(tuple(e) for e in pair)) for pair in spec['bridges']}
        seen=set()
        require(len(identified_art[ref])==len(expected),'vendor_bridge_inventory',ref+' 的默认铜桥数量与厂商记录不符。')
        for l,p in identified_art[ref]:
            p.BooleanSubtract(layerholes[l]);pb=bounds(p)
            matches=[];ids=[];hits=[]
            for (ly,n),items in contacts.items():
                if ly!=l:continue
                for _,label,q,_ in items:
                    if near(pb,bounds(q)) and diff(p,q)>1e6:
                        matches.append((label,n));ids.append(n)
            expected_pair=tuple(sorted((label.rpartition('.')[2],nname(n)) for label,n in matches))
            require(all(label.rpartition('.')[0]==ref for label,n in matches) and expected_pair in expected-seen and len(set(ids))==2,
                    'vendor_bridge_geometry',ref+' 的实铜没有唯一匹配厂商记录中的两个焊盘。')
            for (ly,n),q in areas.items():
                if ly!=l or not near(pb,bounds(q)):continue
                q0=k.SHAPE_POLY_SET(q);q0.BooleanSubtract(layerholes[l])
                if p.Collide(q0,0):hits.append(n)
            require(set(hits)==set(ids),'vendor_bridge_extra_contact',ref+' 铜桥接触了预期之外的铜。')
            seen.add(expected_pair)
            joins.append((l,p,*ids))
            verified.append(dict(ref=ref,layer=name(l),pads=[ref+'.'+a for a,n in expected_pair],
                networks=[n for a,n in expected_pair],source=spec['source'],default='closed',area_mm2=p.Area()/1e12))
        require(seen==expected,'vendor_bridge_geometry',ref)
    roots={}
    def root(n):
        while n in roots:n=roots[n]
        return n
    for l,p,n,m in joins:
        a,c=root(n),root(m)
        if a!=c:roots[max(a,c)]=min(a,c)
    # Do not let an authorization for a tiny specific bridge hide a separate
    # short between the now-associated declared nets anywhere on the board.
    alln=set(roots)|set(roots.values())
    for a in sorted(alln):
        for c in sorted(alln):
            if a>=c or root(a)!=root(c):continue
            for l in lids:
                p,q=areas.get((l,a)),areas.get((l,c))
                if p is None or q is None or not near(bounds(p),bounds(q)):continue
                p0=k.SHAPE_POLY_SET(p);p0.BooleanSubtract(layerholes[l])
                q0=k.SHAPE_POLY_SET(q);q0.BooleanSubtract(layerholes[l])
                require(not p0.Collide(q0,0),'additional_cross_net_contact',
                        '已核对的跳线之外仍有直接跨网铜接触：'+nname(a)+' / '+nname(c)+' '+name(l))
    # Handle unapproved graphics before merging approved nets. Their overlaps
    # still reference the original named nets and are not covered by this rule.
    out=[];budget=0;attached_artwork=0
    for l in lids:
        # Conductive artwork has no logical net. Identify actual filled overlap per
        # island. A graphic joining different declared nets is a galvanic bridge,
        # even if a human intended it as a solder jumper. Never infer that model.
        art=areas.pop((l,'isolated_artwork'),None)
        if art is not None:
            art.BooleanSubtract(layerholes[l])
            fixed=[(n,p,bounds(p)) for (ly,n),p in areas.items() if ly==l and p.Area()>0]
            detached=new()
            for part,bb in pieces(art):
                hit=[]
                for n,c,cb in fixed:
                    if not near(bb,cb) or not part.Collide(c,0):continue
                    overlap=k.SHAPE_POLY_SET(part);overlap.BooleanIntersection(c)
                    require(overlap.Area()>1e6,'artwork_edge_contact','Copper graphic only touches a boundary on '+name(l))
                    hit.append(n)
                require(len(hit)<=1,'artwork_bridges_nets',
                        'Copper graphic bridges different electrical nets or unknown lands on '+name(l)+': '+', '.join(b.FindNet(int(n)).GetNetname() if n.isdecimal() else n for n in hit))
                if hit:
                    areas[l,hit[0]].BooleanAdd(part);attached_artwork+=1
                else:detached.BooleanAdd(part)
            if detached.Area()>0:areas[l,'isolated_artwork']=detached
        for l0,p,n,m in joins:
            if l==l0:areas[l,root(n)].BooleanAdd(p)
        for ly,n in list(areas):
            if ly!=l or root(n)==n:continue
            a=root(n);areas[l,a].BooleanAdd(areas.pop((l,n)))
            contacts[l,a].extend(contacts.pop((l,n),[]));fills[l,a]+=fills.pop((l,n),0)
        candidates=[]
        for (ly,n),p in areas.items():
            if ly!=l:continue
            p.BooleanSubtract(layerholes[l])
            require(p.Area()>0,'copper_removed_by_drill','Drilling removes copper on '+name(l)+' '+n)
            candidates.append((n,p,bounds(p)))
        active=[]
        for n,p,box in sorted(candidates,key=lambda item:item[2][0]):
            active=[q for q in active if q[2][1]+1000>=box[0]]
            budget+=len(active)
            require(budget<=1600000,'native_contact_budget','Too many cross-net overlap candidates.')
            for m,s,sbox in active:
                if not near(box,sbox): continue
                require(not p.Collide(s,0),'cross_net_contact',
                        'Native copper of different nets touches on '+name(l)+': '+str(b.FindNet(int(n)).GetNetname() if n.isdecimal() else n)+' / '+str(b.FindNet(int(m)).GetNetname() if m.isdecimal() else m))
            active.append((n,p,box))
            regions=list(pieces(p))
            ed=[]
            for i,label,mask,pos in contacts[l,n]:
                mask.BooleanSubtract(layerholes[l])
                require(mask.Area()>0,'native_empty_contact','Drilling consumes '+label+' on '+name(l))
                overlap=k.SHAPE_POLY_SET(mask);overlap.BooleanIntersection(p)
                require(abs(overlap.Area()-mask.Area())<=max(1000,mask.Area()*1e-4),'native_contact_unmapped','Contact is not contained in copper: '+label+' delta='+str((overlap.Area()-mask.Area())/1e12))
                box=bounds(mask);refs=[]
                for j,(island,regionbox) in enumerate(regions):
                    if not near(box,regionbox):continue
                    inter=k.SHAPE_POLY_SET(mask);inter.BooleanIntersection(island)
                    if inter.Area()>1000:refs.append((j,inter.Area()))
                require(len(refs)==1 and abs(refs[0][1]-mask.Area())<=max(1000,mask.Area()*1e-4),'native_contact_unmapped','Port crosses copper regions: '+label)
                ed.append(dict(id=i,label=label,at=pos,shapes=dump(mask),bbox=box,region=refs[0][0]))
            if n.isdecimal():nn=b.FindNet(int(n)).GetNetname()
            else:nn=''
            out.append(dict(net_id=n,net=nn,layer=name(l),polygons=dump(p),area_mm2=p.Area()/1e12,contacts=ed,filled_zones=fills[l,n]))
    return dict(status='exported',native_version=k.Version(),native_sha256=hashlib.sha256(src.read_bytes()).hexdigest(),verified_jumpers=verified,
                layer_names=[name(l) for l in lids],attached_copper_artwork=attached_artwork,counts=dict(footprints=fp_count,pads=pads_count,vias=vcount,segments=scount,filled_copper_zones=zcount),shapes=out,terms=terms,barrels=barrels)

if __name__=='__main__':
    from pcb_vendor_jumpers import CATALOG
    verified=[]
    try: data=export(Path(sys.argv[1]),CATALOG.get(sys.argv[3]) if len(sys.argv)>3 else {},verified)
    except ValueError as e:
        data=dict(status='blocked',code=e.args[0] if len(e.args)>1 else 'native_invalid',detail=str(e.args[-1]))
    except Exception as e: data=dict(status='blocked',code='native_read_failed',detail=str(e))
    data['verified_jumpers']=verified
    Path(sys.argv[2]).write_text(json.dumps(data,ensure_ascii=False,allow_nan=False),encoding='utf8')






