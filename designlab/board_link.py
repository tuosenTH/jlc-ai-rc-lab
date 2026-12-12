"""Cross-check schematic labels against numbered PCB pads and connected copper endpoints."""
from collections import defaultdict,deque
import math


def compact(board):
    """Keep only information needed to anchor physical pins and same-net paths."""
    fps=board.get('footprints',[])
    from collections import Counter
    counts=Counter(f['ref'] for f in fps)
    components={f['ref']:dict(value=f.get('value'),source=f.get('value_origin','unknown'),
                 mpn=f.get('props',{}).get('MPN'),sku=f.get('props',{}).get('LCSC'),package=f.get('footprint'))
                 for f in fps if counts[f['ref']]==1}
    return dict(components=components,pads=[{k:p.get(k) for k in ('ref','number','net','at','layers','size','shape','angle')} for p in board['pads']],
                segments=[{k:s.get(k) for k in ('net','start','end','mid','width','layer','source_id')} for s in board['segments']],
                vias=[{k:v.get(k) for k in ('net','at','layers','size','drill')} for v in board['vias']],
                copper=board.get('dc_stackup_um',{}),format=board['format'],dielectrics=board.get('dielectrics',[]),
                zones=board.get('zones',0))


def length_mm(s):
    a,b,c=s['start'],s.get('mid'),s['end']
    if b is None:
        return math.dist(a,c)
    ab,bc,ac=math.dist(a,b),math.dist(b,c),math.dist(a,c)
    cross=abs((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]))
    if min(ab,bc,ac)<1e-9 or cross<1e-12:
        raise ValueError('退化圆弧无法计算实际线长')
    radius=ab*bc*ac/(2*cross)
    return sum(2*radius*math.asin(min(1,d/(2*radius))) for d in (ab,bc))


def route(board,net,first,last):
    def point(xy,layer):
        return (round(xy[0],6),round(xy[1],6),layer)
    adj=defaultdict(list)
    contacts=defaultdict(list)
    layers=set()
    def join(a,b,label):
        adj[a].append((b,label));adj[b].append((a,label))
    for n,s in enumerate(board['segments']):
        if s.get('net')!=net:
            continue
        layer=s['layer']
        layers.add(layer)
        join(point(s['start'],layer),point(s['end'],layer),n)
    if not layers:
        return None
    for p in board['pads']+board.get('vias',[]):
        if p.get('net')!=net:
            continue
        accessible=set(p['layers'])
        if '*.Cu' in accessible:
            accessible=layers
        points=[point(p['at'],layer) for layer in sorted(accessible & layers)]
        # Endpoints can terminate inside the actual land or drilled via disc.
        # Use the inscribed circle only. Do not infer contact merely from proximity.
        size=p.get('size')
        radius=(min(size)/2 if isinstance(size,list) and len(size)==2 else size/2 if type(size) in (float,int) else 0)
        if radius>0:
            for vertex in points:
                for endpoint in list(adj):
                    if endpoint!=vertex and endpoint[-1]==vertex[-1] and math.dist(vertex[:2],endpoint[:2])<radius-1e-6:
                        join(vertex,endpoint,None)
        if 'ref' in p:
            contacts[(p['ref'],str(p['number']))].append(points)
        for q in points[1:]:
            join(points[0],q,None)
    if len(contacts[first])!=1 or len(contacts[last])!=1:
        return None
    seen=set()
    todo=deque()
    for v in contacts[first][0]:
        todo.append((v,[]));seen.add(v)
    while todo:
        node,path=todo.popleft()
        if node in contacts[last][0]:
            sections=[board['segments'][k] for k in path]
            length=sum(length_mm(s) for s in sections)
            return dict(net=net,first=list(first),last=list(last),length_mm=length,
                        layers=sorted({s['layer'] for s in sections}),segments=sections,
                        basis='按同网脚号、铜段端点及落入焊盘或过孔内切圆的端点追踪。未用覆铜推断。')
        for nxt,k in adj[node]:
            if nxt in seen:
                continue
            seen.add(nxt)
            todo.append((nxt,path+[k] if k is not None else path))
    return None


def attach(graph,board):
    groups=defaultdict(set)
    by_pad=defaultdict(list)
    for p in board.get('pads',[]):
        by_pad[(p['ref'],str(p['number']))].append(p)
    pins=defaultdict(list)
    matches={};ambiguous=[]
    for part in graph['parts']:
        rows=[]
        for n,net in zip(part.get('pin_numbers',[]),part['nets']):
            groups[net.casefold()].add(net)
            key=(part['ref'],str(n))
            choices=by_pad.get(key,[])
            if len(choices)!=1:
                continue
            pad=choices[0]
            exact=normnet(pad['net'])==normnet(net)
            row=dict(number=str(n),net=pad['net'],at=pad['at'],agrees=exact)
            rows.append(row)
            if exact:
                pins[net].append((key,pad['net']))
        if rows:
            matches[part['id']]=rows
    for names in groups.values():
        if len(names)<2:
            continue
        names=sorted(names)
        proof=None
        if len(names)==2:
            a,b=names
            for key1,net in sorted(pins[a],key=lambda x:priority(x[0])):
                for key2,other in sorted(pins[b],key=lambda x:priority(x[0])):
                    if net and net==other:
                        proof=route(board,net,key1,key2)
                    if proof:
                        break
                if proof:
                    break
        ambiguous.append(dict(labels=names,path=proof))
    graph['board_evidence']=dict(pins=matches,aliases=ambiguous,format=board['format'],
                                 copper=board.get('copper',{}))
    return graph


def normnet(net):
    return str(net or '').casefold()


def priority(key):
    return (0 if key[0].upper().startswith(('U','IC')) else 1,key)


def board_sources(files):
    """Optional topology overlay. Reject ambiguous matches, preserve compiled schematic either way."""
    from pathlib import PurePosixPath
    from hashlib import sha256
    from pcb_native import from_stream
    result=[]
    for name,data in files.items():
        if not name.lower().endswith('.epcb2') or len(data)>8<<20:
            continue
        doc=dict(stem=PurePosixPath(name).stem,sha256=sha256(data).hexdigest())
        try:
            doc['board']=compact(from_stream(data))
        except (ValueError,TypeError,KeyError,IndexError,OverflowError) as e:
            doc['warning']='板级核对未完成。'+str(e)[:180]
        result.append(doc)
    return result


def select_board(doc,group):
    available=doc.get('_boards',[])
    hits=[v for v in available if v['stem']==group]
    if not hits and len(available)==1 and len({pg.get('schematicGroup') for pg in doc['pages']})==1:
        hits=available
    return hits[0] if len(hits)==1 else None


def attach_checked(graph,board,board_sha=None):
    if not board:
        return graph
    from .interconnect import channels
    attach(graph,board)
    proof=graph['board_evidence']
    proof['sha256']=board_sha or graph.get('source_sha256')
    proof['components']=board.get('components',{})
    proof['dielectrics']=board.get('dielectrics',[])
    proof['totals']=dict(pads=len(board['pads']),segments=len(board['segments']),vias=len(board.get('vias',[])))
    proof['channels'],proof['channel_gaps']=channels(graph,board)
    return graph
