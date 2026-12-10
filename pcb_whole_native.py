"""Board-agnostic saved copper geometry, multi-resolution DC interconnect extraction."""
from __future__ import annotations
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json, math, os, re, shutil, subprocess
from pcb_whole_geometry import UF, finite

ROOT=Path(__file__).resolve().parent
class NativeBlocked(ValueError):
    def __init__(self,code,detail,evidence=()):
        self.code=code;self.evidence=evidence
        super().__init__(detail)
def need(condition,code,detail):
    if not condition:raise NativeBlocked(code,detail)

def tool(name,env):
    paths=[os.environ.get(env),shutil.which(name)]
    if os.name=='nt':
        paths.extend([str(Path(base)/name) for base in (r'E:\KiCad\bin',r'C:\Program Files\KiCad\10.0\bin',r'C:\Program Files\KiCad\9.0\bin')])
    return next((p for p in paths if p and Path(p).is_file()),None)
def native_doc(raw,project):
    expected=project['source_sha256']
    need(sha256(raw).hexdigest()==expected,'source_hash_mismatch','原始板文件与导入会话不一致。')
    cli=tool('kicad-cli.exe' if os.name=='nt' else 'kicad-cli','RC_LAB_KICAD_CLI')
    python=tool('python.exe','RC_LAB_KICAD_PYTHON') if os.environ.get('RC_LAB_KICAD_PYTHON') else None
    if not python and cli:
        local=Path(cli).with_name('python.exe') if os.name=='nt' else Path('/usr/bin/python3')
        if local.is_file():python=str(local)
    need(python,'native_engine_missing','未找到可读取实铜的 KiCad Python。')
    env=os.environ.copy()
    if cli:env['PATH']=str(Path(cli).parent)+os.pathsep+env.get('PATH','')
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    def call(argv,timeout,code):
        try:
            r=subprocess.run(argv,cwd=folder,capture_output=True,env=env,timeout=timeout,creationflags=flags)
        except subprocess.TimeoutExpired:
            raise NativeBlocked(code,'KiCad 原生读取超时，未发布分析结果。')
        need(not r.returncode,code,'KiCad 原生读取失败：'+r.stderr.decode('utf8','replace')[-350:])
    with TemporaryDirectory(prefix='rc-lab-native-') as folder:
        folder=Path(folder);src=folder/'board.kicad_pcb'; src.write_bytes(raw)
        m=re.search(rb'\(version\s+([0-9]{8})\)',raw[:2048])
        need(m,'native_board_header','未识别为可带版本核对的 KiCad 板。')
        was_upgraded=int(m[1])<20260206  # Old fill modes must be normalized without UI dialogs.
        if was_upgraded:
            need(cli,'native_engine_missing','旧 KiCad 文件需通过官方 CLI 在临时副本升级。')
            call([cli,'pcb','upgrade','--force',str(src)],12,'native_upgrade_failed')
        dest=folder/'native.json'
        call([python,'-B',str(ROOT/'pcb_native_copper_export.py'),str(src),str(dest),expected],22,'native_geometry_failed')
        need(dest.is_file() and dest.stat().st_size<20*1024*1024,'native_geometry_budget','原生铜几何为空或过大。')
        doc=json.loads(dest.read_text('utf8'))
        if doc['status']!='exported':
            raise NativeBlocked(doc.get('code','native_geometry_failed'),doc.get('detail','KiCad 未能提取实铜。'),doc.get('verified_jumpers',[]))
        need(doc['native_sha256']==sha256(src.read_bytes()).hexdigest(),'native_provenance','原生几何的板文件散列不一致。')
        if was_upgraded:
            # Official whole-board IPC-D-356 exports ensure converted legacy pins/net assignments are not lost.
            original=folder/'original.kicad_pcb';original.write_bytes(raw)
            for i,p in enumerate((original,src)):
                call([cli,'pcb','export','ipcd356','-o',str(folder/f'check{i}.ipc'),str(p)],10,'legacy_reference_failed')
            def records(i):return sorted(l[0:70] for l in (folder/f'check{i}.ipc').read_bytes().splitlines() if l.startswith((b'317',b'327',b'367')))
            a,b=records(0),records(1)
            need(a and a==b,'legacy_reference_mismatch','旧板升级前后 IPC-D-356 端点记录不一致。')
            doc['legacy_ipc_records']=len(a)
        return doc

def sizes(board, opts, layers):
    copt=opts.get('copper_um'); known=board.get('dc_stackup_um') or {}
    t={l:finite((copt.get(l,known.get(l)) if isinstance(copt,dict) else copt if copt is not None else known.get(l)),
                 '铜厚 '+l+' (μm)',.1,2000) for l in layers}
    rho=finite(opts.get('rho_ohm_m',1.724e-8),'铜电阻率',1e-9,1e-6)
    return t,rho

def depths(board,opts,layers):
    zs=opts.get('layer_z_mm')
    if zs:
        need(isinstance(zs,dict) and set(layers)<=set(zs),'missing_layer_centers','请补齐每个铜层的实际深度。')
        z={l:finite(zs[l],'铜层深度 '+l,-100,100) for l in layers}
    else:
        z={};remaining=list(layers);position=0;spacer=False
        for item in board.get('dc_stackup_layers',[]):
            n=item.get('name');typ=(item.get('type') or '').casefold()
            if n not in layers and typ not in ('core','prepreg'):
                if z and remaining:break
                continue
            if item.get('thickness_mm') is None or item.get('unresolved_sublayers'):break
            thick=finite(item['thickness_mm'],'物理层厚度',1e-8,100)
            if n in layers:
                if not remaining or remaining[0]!=n or z and not spacer:break
                remaining.pop(0);z[n]=position+thick/2;spacer=False
                if not remaining:break
            else:spacer=True
            position+=thick
        if remaining and len(layers)==2 and opts.get('board_thickness_mm') is not None:
            z={layers[0]:0.,layers[1]:finite(opts['board_thickness_mm'],'两层铜中心距',.0001,100)}
    need(set(z)==set(layers) and all(z[a]<z[b] for a,b in zip(layers,layers[1:])),
         'missing_layer_centers','镀孔需要可验证的铜层中心距。两层可填间距，多层需明确叠层。')
    return z

def raster(polys,xs,ys):
    import numpy as np
    result=np.zeros((len(ys),len(xs)),dtype=bool)
    def setpoly(region,ring,flag):
        p=np.asarray(ring,dtype=float);q=np.roll(p,-1,axis=0);a,b=p[:,1],q[:,1];keep=a!=b
        a,b,p,q=a[keep],b[keep],p[keep],q[keep]
        if len(a)==0:return
        first,last=np.searchsorted(ys,[min(a.min(),b.min()),max(a.max(),b.max())])
        slope=(q[:,0]-p[:,0])/(b-a)
        for i in range(first,last):
            y=ys[i];hit=((a<=y)&(y<b))|((b<=y)&(y<a))
            cross=np.sort(p[hit,0]+(y-a[hit])*slope[hit])
            need(len(cross)%2==0,'mesh_fill_invalid','填充多边形交点无法配对。')
            coords=np.searchsorted(xs,cross)
            for lo,hi in zip(coords[::2],coords[1::2]):region[i,lo:hi]=flag
    for p in polys:
        part=np.zeros_like(result);setpoly(part,p['outer'],True)
        for h in p['holes']:setpoly(part,h,False)
        result|=part
    return result

def planar(poly,ports,t,rho,pitch,phase,budget):
    import numpy as np
    from scipy import ndimage,sparse
    from scipy.sparse.linalg import splu
    xy=np.asarray(poly['outer'],float);low=np.floor(xy.min(axis=0)/pitch)*pitch-pitch
    high=np.ceil(xy.max(axis=0)/pitch)*pitch+pitch
    xs=np.arange(low[0]+(.5+phase)*pitch,high[0],pitch)
    ys=np.arange(low[1]+(.5+phase)*pitch,high[1],pitch)
    cells=len(xs)*len(ys)
    need(cells<=900_000,'mesh_domain_limit','单片铜达到 90 万网格上限。')
    budget[0]+=cells
    need(budget[0]<=18_000_000,'board_mesh_budget','整板网格达到计算预算；未以粗略数据替代。')
    cu=raster([poly],xs,ys);_,nc=ndimage.label(cu)
    area=poly['area_mm2'];err=abs(cu.sum()*pitch*pitch-area)/area
    need(nc==1,'mesh_disconnected','网格丢失了真实连通性。')
    need(err<=.04,'mesh_area','离散铜面积误差超过 4%。')
    ids=np.full(cu.shape,-1,np.int32)
    for i,c in enumerate(ports):
        x0,x1,y0,y1=c['bbox'];a,b=np.searchsorted(xs,[x0/1e6,x1/1e6]);d,e=np.searchsorted(ys,[y0/1e6,y1/1e6])
        box=ids[d:e,a:b];inside=raster(c['shapes'],xs[a:b],ys[d:e])&cu[d:e,a:b]
        need(inside.any(),'mesh_missing_contact','网格没有捕获 '+c['label']+' 接触。')
        need(not (box[inside]>=0).any(),'overlapping_ports','焊盘/过孔金属接触相重叠，不能擅自合并独立端子。')
        box[inside]=i
    k=len(ports);inner=cu&(ids<0);ids[inner]=np.arange(k,k+int(inner.sum()))
    uu=[];vv=[]
    for a,b in ((ids[:,:-1],ids[:,1:]),(ids[:-1,:],ids[1:,:])):
        yes=(a>=0)&(b>=0)&(a!=b);uu.append(a[yes]);vv.append(b[yes])
    a,b=np.concatenate(uu),np.concatenate(vv);one=np.ones(len(a))
    n=k+int(inner.sum())
    lap=sparse.coo_matrix((np.r_[one,one,-one,-one],(np.r_[a,b,a,b],np.r_[a,b,b,a])),shape=(n,n)).tocsr()
    y=lap[:k,:k].toarray()
    if n>k:
        lu=splu(lap[k:,k:].tocsc());kp=lap[:k,k:]
        for j in range(k):y[:,j]-=kp@lu.solve(kp[j,:].toarray().ravel())
    y*=t*1e-6/rho
    need(np.max(np.abs(y-y.T))<1e-7 and np.max(np.abs(y.sum(axis=1)))<1e-7 and np.max(y-np.diag(y.diagonal()))<1e-7,
         'mesh_not_passive','约化网络未通过互易、守恒或无源性检查。')
    ref=np.linalg.inv(y[:-1,:-1]);inv=np.pad(ref,((0,1),(0,1)))
    diag=inv.diagonal()
    resistance=diag[:,None]+diag[None,:]-2*inv
    return y,resistance,float(err)

def mesh(poly,ports,t,rho,budget,label):
    import numpy as np
    need(2<=len(ports)<=48,'plane_port_limit',label+'：单铜区最多 48 个端点。')
    prior=None;reasons=Counter()
    def fits(a,b):
        return float(np.max(np.abs(a-b)/np.maximum(np.maximum(a,b),.0001)))
    for pitch in (.10,.075,.060,.050,.040,.035,.030,.024,.018,.012):
        try:y,r,e=planar(poly,ports,t,rho,pitch,0.,budget)
        except NativeBlocked as ex:
            if ex.code in ('overlapping_ports','mesh_domain_limit','board_mesh_budget'):raise NativeBlocked(ex.code,label+'：'+str(ex))
            reasons[ex.code]+=1;continue
        if prior is not None:
            delta=fits(prior[1],r)
            if delta<=.05:
                try:
                    y2,r2,e2=planar(poly,ports,t,rho,pitch,.27,budget)
                    shift=fits(r,r2)
                    if shift<=.05 and fits(prior[1],r2)<=.05:
                        return y2,dict(coarse_mm=prior[0],fine_mm=pitch,phase_cells=.27,
                              max_relative_pair_R_change=max(delta,shift,fits(prior[1],r2)),max_raster_area_error=max(e,e2,prior[2]))
                except NativeBlocked as ex:
                    if ex.code in ('overlapping_ports','mesh_domain_limit','board_mesh_budget'):raise NativeBlocked(ex.code,label+'：'+str(ex))
                    reasons[ex.code]+=1
            reasons['pair_R_not_converged']+=1
        prior=(pitch,r,e)
    raise NativeBlocked('mesh_not_converged',label+'：两级加密和平移复核未通过 '+str(dict(reasons)))

def area_of(poly):
    def signed(r):
        x0,y0=r[0]
        return abs(sum((a[0]-x0)*(b[1]-y0)-(b[0]-x0)*(a[1]-y0) for a,b in zip(r,r[1:]+r[:1])))/2
    return signed(poly['outer'])-sum(map(signed,poly['holes']))

def make_graph(project,doc,opts):
    import itertools
    board=project['pcb'];layers=doc['layer_names'];order={l:i for i,l in enumerate(layers)}
    need(board.get('copper_layers')==layers,'native_inventory_mismatch','导入器与 KiCad 原生铜层顺序不一致。')
    for key in ('footprints','pads','segments','vias'):
        need(doc['counts'][key]==len(board.get(key,[])),'native_inventory_mismatch','导入器与 KiCad 对 '+key+' 的数量不一致。')
    counts=Counter(t['key'] for t in doc['terms'])
    dup=[k for k,v in counts.items() if v>1]
    need(not dup,'duplicate_physical_pin','同编号的独立焊盘需指定封装内部连接/测量位置：'+', '.join(dup[:12]))
    expected={(str(p['ref'])+'.'+str(p['number'])) for p in board['pads'] if p.get('ref') and p.get('number')
              and p.get('technology')!='np_thru_hole' and any('Cu' in l for l in p.get('layers',[]))}
    need(expected==set(counts),'native_terminal_mismatch','原生铜与导入器的逻辑端点列表不一致。')
    t,rho=sizes(board,opts,layers)
    if any(len(x['ports'])>1 for x in doc['barrels']):
        z=depths(board,opts,layers)
        plating=finite(opts.get('plating_um'),'镀孔壁厚 (μm)，需明确输入',.1,500)/1e3
    nodes={};edges=[];pads={};budget=[0];regions=[];u=UF();floating=0
    def edge(a,b,r,kind,net,origin,**more):
        need(math.isfinite(r) and r>0,'invalid_conductance','无效的物理铜电阻。')
        edges.append(dict(id='e'+str(len(edges)+1),a=a,b=b,r_ohm=r,kind=kind,net=net,source=origin,**more));u.join(a,b)
    # Exact port-to-region membership from KiCad polygon Boolean intersections, not center proximity.
    for d in doc['shapes']:
        l=d['layer'];nn=d['net'];net=nn or '@native/'+d['net_id']
        for c in d['contacts']:
            x,y=c['at'];i=c['id'];u.make(i)
            nodes[i]=dict(id=i,net=net,layer=l,x_mm=x,y_mm=y)
        for j,poly in enumerate(d['polygons']):
            ports=[c for c in d['contacts'] if c['region']==j]
            if len(ports)<2:
                floating+=not ports;continue
            poly['area_mm2']=area_of(poly)
            label=(nn or '(无网络)')+' '+l
            matrix,proof=mesh(poly,ports,t[l],rho,budget,label)
            regions.append(dict(net=nn,layer=l,area_mm2=poly['area_mm2'],holes=len(poly['holes']),ports=len(ports),**proof))
            for i,jj in itertools.combinations(range(len(ports)),2):
                g=-float(matrix[i,jj])
                if g>1e-8:edge(ports[i]['id'],ports[jj]['id'],1/g,'plane_reduced',net,'KiCad 实铜：'+label)
    source_pad={}
    for i,p in enumerate(board['pads'],1):
        label=str(p.get('ref',''))+'.'+str(p.get('number',''))
        source_pad[label]=p.get('source_id') or f'pad:{i}:{label}'
    for d in doc['barrels']:
        ls=sorted(d['ports'],key=order.get)
        if len(ls)<2:continue
        a,b=d['dims'];diam=min(a,b)
        area=(math.pi*diam+2*(max(a,b)-diam))*plating+math.pi*plating**2
        for p,q in zip(ls,ls[1:]):
            i,j=d['ports'][p],d['ports'][q];span=z[q]-z[p]
            edge(i,j,rho*1000*span/area,d['kind'],nodes[i]['net'],source_pad.get(d['label'],d['label']),layers=[p,q],length_mm=span,native_label=d['label'])
    terminal_layers=opts.get('pad_terminal_layers') or {}
    per=defaultdict(set)
    for d in doc['terms']:
        key=d['key'];p=d['ports'];layer=terminal_layers.get(key,min(p,key=order.get))
        need(layer in p,'terminal_layer_invalid','端点不在指定铜层 '+key)
        n=pads[key]=p[layer]
        if d['n'].isdecimal():per[nodes[n]['net']].add(u.root(n))
    bad=[f'{k} ({len(v)} islands)' for k,v in per.items() if len(v)>1]
    need(not bad,'physical_open','保存的实铜未连接同网焊盘：'+', '.join(bad[:20]))
    need(edges,'empty_extraction','板上没有已求得的相邻铜接点。')
    cov=dict(complete=True,scope='whole_board',mode='kicad_saved_copper_multigrid',native_version=doc['native_version'],
             native_sha256=doc['native_sha256'],legacy_ipc_records=doc.get('legacy_ipc_records'),input_layers=layers,
             terminal_count=len(pads),edges=len(edges),physical_nodes=len(nodes),regions_solved=len(regions),
             regions_without_port=floating,attached_copper_artwork=doc.get('attached_copper_artwork',0),zone_shapes=sum(d['filled_zones'] for d in doc['shapes']),mesh_cells_sampled=budget[0],
             model_limits='Fixed-temperature DC; mesh agreement is not measured hardware accuracy.')
    preview=next((d for d in doc['shapes'] if d['filled_zones'] and sum(len(p['outer'])+sum(map(len,p['holes'])) for p in d['polygons'])<10000),None)
    return dict(status='ready',verified_jumpers=doc.get('verified_jumpers',[]),nodes=list(nodes.values()),edges=edges,pads=pads,issues=[],coverage=cov,mesh_regions=regions,rho_ohm_m=rho,
      native_filled_preview=preview,
      assumptions=['使用 KiCad 保存的真实铺铜，不自动重铺，不把同网名称当作连线。','每片铜独立做两级网格加密与平移复核，均匀铜厚；焊盘/过孔环当等电位，孔壁有有限电阻。','没有外部端点的浮铜担任几何核对，但不进入直流节点方程。'])

def extract_native(raw,project,opts):
    doc={}
    try:
        doc=native_doc(raw,project)
        return make_graph(project,doc,opts)
    except NativeBlocked as ex:code=ex.code;detail=str(ex);proof=ex.evidence or doc.get('verified_jumpers',[])
    except (KeyError,TypeError,ValueError,RuntimeError,OverflowError,ArithmeticError) as ex:
        code='native_input_or_geometry';detail=str(ex);proof=doc.get('verified_jumpers',[])
    return dict(status='blocked',verified_jumpers=proof,issues=[dict(code=code,detail=detail,severity='error')],coverage=dict(complete=False,scope='whole_board',mode='kicad_saved_copper_multigrid'))



