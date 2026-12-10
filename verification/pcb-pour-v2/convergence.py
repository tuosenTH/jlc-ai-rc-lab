"""Pinned real-board polygon mesh and reduced planar multiport comparison."""
from pathlib import Path
from collections import defaultdict
import copy, hashlib, itertools, json, math, sys
import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.linalg import splu

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from pcb_import import parse_pcb
from pcb_whole_geometry import extract
from pcb_whole_solver import solve_whole_board
D=Path(__file__).resolve().parent
GND='/GND'; SIG='Net-(J2-Pad2)'
FAB={'copper_um':35,'plating_um':25,'board_thickness_mm':1.6}
TASK={
 'interfaces':['J1','J2'],
 'sources':[{'positive':'J1.2','negative':'J1.1','volts':1,'label':'left input'},{'positive':'J1.3','negative':'J1.1','volts':.5,'label':'right input'}],
 'resistors':[{'positive':'J2.'+k,'negative':'J2.1','ohms':10000,'label':'receiver '+k} for k in ('2','3')],
 'open_pins':[{'pad':k,'reason':'Both plugs inserted; the isolated switch contacts are open, no voltage is assigned.'} for k in ('J1.10','J1.11','J2.10','J2.11')],
}
def require(x,why):
 if not x:raise ValueError(why)

def raster(polys,xs,ys):
 result=np.zeros((len(ys),len(xs)),dtype=bool)
 def setpoly(region,ring,flag):
  p=np.asarray(ring,dtype=float)
  q=np.roll(p,-1,axis=0);a,b=p[:,1],q[:,1];mask=a!=b
  a,b,p,q=a[mask],b[mask],p[mask],q[mask]
  if len(a)==0:return
  first,last=np.searchsorted(ys,[min(a.min(),b.min()),max(a.max(),b.max())])
  slope=(q[:,0]-p[:,0])/(b-a)
  for i in range(first,last):
   y=ys[i]; hits=((a<=y)&(y<b))|((b<=y)&(y<a))
   cross=np.sort(p[hits,0]+(y-a[hits])*slope[hits])
   require(len(cross)%2==0,'unpaired filled polygon intersections')
   coords=np.searchsorted(xs,cross)
   for lo,hi in zip(coords[::2],coords[1::2]):region[i,lo:hi]=flag
 for p in polys:
  part=np.zeros_like(result);setpoly(part,p['outer'],True)
  for h in p['holes']:setpoly(part,h,False)
  result|=part
 return result

def plane(entry,pitch,phase=0.0):
 xy=np.asarray([xy for p in entry['polygons'] for xy in p['outer']],float)
 x0,y0=np.floor(xy.min(axis=0)/pitch)*pitch-pitch
 x1,y1=np.ceil(xy.max(axis=0)/pitch)*pitch+pitch
 xs=np.arange(x0+(0.5+phase)*pitch,x1,pitch);ys=np.arange(y0+(0.5+phase)*pitch,y1,pitch)
 require(len(xs)*len(ys)<=1_200_000,'mesh bounded to 1.2M domain cells')
 copper=raster(entry['polygons'],xs,ys)
 n=int(copper.sum());mask_area=n*pitch*pitch
 area_err=abs(mask_area-entry['area_mm2'])/entry['area_mm2']
 require(area_err<=.04,f'raster copper area differs by {area_err:.2%}: {entry["net"]} {entry["layer"]}')
 labels,n_cc=ndimage.label(copper)
 # Every copper pixel must belong to an identified connected component.
 require(n_cc==len(entry['polygons']),f'grid changed native component count ({n_cc} vs {len(entry["polygons"])})')
 ports=entry['contacts']; counts=[]; electrode=np.full(copper.shape,-1,dtype=np.int32); components={}
 for i,c in enumerate(ports):
  reg=raster(c['shapes'],xs,ys)&copper
  part=np.unique(labels[reg]); require(len(part)==1,f'contact absent or spans multiple regions: {c}')
  require(not np.any(electrode[reg]>=0),'overlapping annular contacts')
  electrode[reg]=i;counts.append(int(reg.sum()));components.setdefault(int(part[0]),[]).append(i)
 require(set(components)==set(range(1,n_cc+1)),'unmatched copper islands')
 k=len(ports); g=FAB['copper_um']*1e-6/(1.72e-8) # S per square
 internal=copper&(electrode<0);ids=electrode.copy();ids[internal]=np.arange(k,k+int(internal.sum()))
 u=[];v=[]
 for aa,bb in (( (slice(None),slice(0,-1)),(slice(None),slice(1,None)) ),( (slice(0,-1),slice(None)),(slice(1,None),slice(None)) )):
  a,b=ids[aa],ids[bb];yes=(a>=0)&(b>=0)&(a!=b);u.append(a[yes]);v.append(b[yes])
 a,b=np.concatenate(u),np.concatenate(v);one=np.ones(len(a))
 mat=sparse.coo_matrix((np.r_[one,one,-one,-one],(np.r_[a,b,a,b],np.r_[a,b,b,a])),shape=(k+int(internal.sum()),)*2).tocsr()
 Y=mat[:k,:k].toarray()
 if mat.shape[0]>k:
  lu=splu(mat[k:,k:].tocsc())
  for j in range(k):Y[:,j]-=mat[:k,k:] @ lu.solve(mat[k:,j].toarray().ravel())
 Y*=g
 require(float(np.max(np.abs(Y-Y.T)))<=1e-7,'nonreciprocal network reduction')
 require(float(np.max(np.abs(Y.sum(axis=1))))<=1e-7,'sheet conductance not conserved')
 require(np.max(Y-np.diag(np.diag(Y)))<1e-7,'positive off-diagonal in passive sheet')
 info={'layer':entry['layer'],'net':entry['net'],'native_area_mm2':entry['area_mm2'],'raster_area_mm2':mask_area,'relative_area_error':area_err,'cells':n,
       'copper_regions':int(n_cc),'polygon_holes':sum(len(p['holes']) for p in entry['polygons']),'contacts':[{k:v for k,v in c.items() if k!='shapes'} for c in ports],'contact_cells':counts,
       'port_groups':list(components.values()),'port_matrix_S':Y.tolist()}
 return Y,info

def original():
 src=next((ROOT/'verification/pcb-whole-github/audio-attenuator').rglob('attenuator circuit.kicad_pcb'))
 raw=src.read_bytes(); j=json.loads((ROOT/'verification/pcb-whole-github/UPSTREAM.json').read_text('utf-8-sig'))
 expected=next(f['sha256'] for d in j if d['case']=='audio-attenuator' for f in d['files'] if f['path'].endswith('.kicad_pcb'))
 h=hashlib.sha256(raw).hexdigest();require(h==expected,'source board hash mismatch')
 p=parse_pcb(raw);p['source_sha256']=h
 return p

def topology(g):
 ids={x['id']:x['id'] for x in g['nodes']}
 def find(n):
  while ids[n]!=n:
   ids[n]=ids[ids[n]];n=ids[n]
  return n
 for e in g['edges']:ids[find(e['a'])]=find(e['b'])
 groups=defaultdict(list)
 for k,v in g['pads'].items():groups[find(v)].append(k)
 return sorted(sorted(g) for g in groups.values())

def qualified(p,doc,pitch,phase):
 g=extract(p,FAB)
 require({(i['code'],i['net']) for i in g['issues']}=={('unmodeled_zone',GND),('unresolved_continuity',GND),('ambiguous_copper_contact',SIG)},'untested geometry conditions: '+str(g['issues']))
 require({(x['net'],x['layer']) for x in doc['layers']}=={(GND,'B.Cu'),(SIG,'F.Cu'),(SIG,'B.Cu')},'incomplete native planar export')
 require(doc['board_sha256']==hashlib.sha256((D/'upgraded-working-copy.kicad_pcb').read_bytes()).hexdigest(),'native contour provenance mismatch')
 keys={(x['net'],x['layer']) for x in doc['layers']};remove={n['id'] for n in g['nodes'] if (n['net'],n['layer']) in keys}
 keep=set(g['pads'].values()); nextedges=[]
 for e in g['edges']:
  if e['kind'] in ('pth','via'):
   keep.update([e['a'],e['b']]);nextedges.append(e)
  elif not ({e['a'],e['b']}&remove):nextedges.append(e)
  else:
   require({e['a'],e['b']}<=remove,'planar edge touches an unexpected layer')
 g['nodes']=[n for n in g['nodes'] if n['id'] not in remove or n['id'] in keep]
 by_id={n['id']:n for n in g['nodes']};g['edges']=nextedges
 coverage=[]
 for o in doc['layers']:
  Y,evidence=plane(o,pitch,phase)
  ports=[]
  for port in o['contacts']:
   x,y=port['at']; cand=[n['id'] for n in by_id.values() if n['net']==o['net'] and n['layer']==o['layer'] and math.hypot(n['x_mm']-x,n['y_mm']-y)<.00001]
   require(len(cand)==1,'native contact not uniquely mapped to board net: '+str(port))
   if port.get('ref'):
    require(port['ref'] in g['pads'],'missing original logical pad')
    # A top and bottom land can differ, but must be bridged by this exact plated pad.
    origin=g['pads'][port['ref']]
    require(origin==cand[0] or any(ed['kind']=='pth' and {ed['a'],ed['b']}=={origin,cand[0]} and ed['source'].endswith(':'+port['ref']) for ed in nextedges),'wrong logical pad / barrel')
   ports.append(cand[0])
  for i,j in itertools.combinations(range(len(ports)),2):
   cond=-float(Y[i,j])
   if cond>1e-8:g['edges'].append({'id':f'plane{len(coverage)}:{i}:{j}','a':ports[i],'b':ports[j],'r_ohm':1/cond,'kind':'plane_reduced','net':o['net'],'source':'native plane reduction on '+o['layer']})
  coverage.append(evidence)
 g['issues']=[];g['status']='ready'
 g['coverage']={'mode':'pinned V2, dedicated experimental production-solver handoff','complete':True,'native_planar_replacements':len(coverage),'terminal_count':len(g['pads'])}
 g['assumptions']+=['Native polygon domains only, cell-center four-neighbor finite volume and Kron reduction; in-plane annular contacts equipotential; PTH and vias retain explicit plated resistance.','Source comparison is simulated; no physical measurements or full-wave claim.']
 refs=json.loads((ROOT/'verification/pcb-whole-github/NATIVE-REFERENCES.json').read_text('utf-8-sig'))
 ref=next(x for x in refs['cases'] if x['case']=='audio-attenuator')
 require(ref['terminalPartitionsMatch'] and ref['nativeDRCUnconnected']==0,'external KiCad / schematic terminal reference failed')
 expected=sorted(sorted(x) for x in ref['boardGroups'])
 require(topology(g)==expected,'topological terminal partition failed Native IPC-D-356 group comparison')
 r=solve_whole_board(p,g,TASK)
 require(r.get('status')=='solved',str(r.get('issues')))
 return r,coverage

def demo(p):
    """Re-solve the exact verified sample only; not a general copper import."""
    checked=original()
    require(p.get('source_sha256')==checked['source_sha256'],'V2 experiment requires pinned board')
    docfile=D/'native-contours.json'
    require(hashlib.sha256(docfile.read_bytes()).hexdigest()==NATIVE_EXPORT_SHA,'native contour file mismatch')
    doc=json.loads(docfile.read_text('utf8'))
    rows=[]; fin=None
    for pitch,phase in ((.04,0.),(.035,0.),(.035,.27)):
        r,planes=qualified(p,doc,pitch,phase)
        v=r['pad_voltages']
        probes=[]
        for pad,label in (('J2.2','左输出（对本地地）'),('J2.3','右输出（对本地地）')):
            actual=v[pad]['volts']-v['J2.1']['volts']
            ideal=v[pad]['ideal_volts']-v['J2.1']['ideal_volts']
            probes.append({'positive':pad,'negative':'J2.1','label':label,'voltage_V':actual,
                           'ideal_voltage_V':ideal,'difference_vs_ideal_V':actual-ideal,'status':'measured'})
        rows.append({'pitch_mm':pitch,'phase':phase,'measurements':probes,'return_V':v['J2.1']['volts'],'planes':planes})
        fin=r
    for k in (0,1):
        vals=[x['measurements'][k]['voltage_V'] for x in rows]
        require(max(vals)-min(vals)<=0.15e-6,'loaded port response fails 0.15 μV mesh agreement')
    rv=[x['return_V'] for x in rows]
    require(max(rv)-min(rv)<=0.15e-6,'GND offset fails 0.15 μV mesh agreement')
    fin['measurements']=rows[-1]['measurements']
    fin['mesh_convergence']=rows
    fin['native_filled_preview']=next(o for o in doc['layers'] if o['zone_count']>0)
    fin['experimental']=True
    fin['fixed_task']=TASK
    fin['issues'].append({'code':'pinned_v2_experiment','detail':'固定真板与固定工况的实验结果，仅验证直流。没有开启任意板的铺铜自动求解。'})
    return fin

NATIVE_EXPORT_SHA='1818211c549a9ad49a890e760528468974d184d3474553db9ddacbc2dcc899d3'

if __name__=='__main__':
 p=original();doc=json.loads((D/'native-contours.json').read_text('utf8'))
 report=[]
 for spec in sys.argv[1:] or ['.10','.075','.05','.04','.04:0.27']:
  ss=spec.split(':');pitch=float(ss[0]);phase=float(ss[1]) if len(ss)>1 else 0.
  try:
   r,planes=qualified(p,doc,pitch,phase);v=r['pad_voltages']
  except ValueError as e:
   report.append({'pitch_mm':pitch,'phase_in_cells':phase,'status':'blocked','reason':str(e)})
   print(pitch,phase,'BLOCKED',e,flush=True);continue
  ideal_gnd=v['J2.1']['ideal_volts']; gnd=v['J2.1']['volts']; vals=[]
  for pad in ('J2.2','J2.3'):
   act=v[pad]['volts']-gnd;ideal=v[pad]['ideal_volts']-ideal_gnd
   vals.append({'pad':pad,'actual_V':act,'ideal_V':ideal,'layout_delta_mV':1000*(act-ideal)})
  report.append({'pitch_mm':pitch,'phase_in_cells':phase,'measurements':vals,'output_return_offset_uV':1e6*(gnd-v['J1.1']['volts']),'planes':planes,'checks':r['checks'],'status':r['status']})
  print(pitch,phase,gnd,vals,flush=True)
 (D/'convergence.json').write_text(json.dumps({'source_sha256':p['source_sha256'],'native_polygon_sha256':doc['board_sha256'],'manufacturing_assumptions':FAB,'task':TASK,'levels':report},ensure_ascii=False,indent=2),encoding='utf8')

