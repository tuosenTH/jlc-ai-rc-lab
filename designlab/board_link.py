"""Cross-check schematic labels against numbered PCB pads and connected copper endpoints."""
from collections import defaultdict,deque
import math


def compact(board):
    """Keep only information needed to anchor physical pins and same-net paths."""
    return dict(pads=[{k:p.get(k) for k in ('ref','number','net','at','layers','size','shape')} for p in board['pads']],
                segments=[{k:s.get(k) for k in ('net','start','end','width','layer','source_id')} for s in board['segments']],
                vias=[{k:v.get(k) for k in ('net','at','layers')} for v in board['vias']],
                copper=board.get('dc_stackup_um',{}),format=board['format'])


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
            length=sum(math.dist(s['start'],s['end']) for s in sections)
            return dict(net=net,first=list(first),last=list(last),length_mm=length,
                        layers=sorted({s['layer'] for s in sections}),segments=sections,
                        basis='按板上同名网络、焊盘编号和铜段端点逐段追踪。未使用覆铜推断。')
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
