"""Read drawing annotations without creating or cutting electrical connections."""
from collections import defaultdict
from math import isfinite, cos, sin, radians
import re

from .inventory import digest


def native_shapes(records, point):
    shapes=[]
    def add(rid,pts):
        if 3<=len(pts)<=96:
            shapes.append(dict(id=rid,points=pts))
    for rid,r in records.get('RECT',{}).items():
        try:
            x,y,a,b=(r[k] for k in ('dotX1','dotY1','dotX2','dotY2'))
            angle=radians(r.get('rotation') or 0)
            # Rotate before the native-to-editor Y transformation.
            if not angle:
                corners=[point(x,y),point(a,y),point(a,b),point(x,b)]
            else:
                c,s=cos(angle),sin(angle)
                corners=[point(round(x+dx*c-dy*s,8),round(y+dx*s+dy*c,8))
                         for dx,dy in ((0,0),(a-x,0),(a-x,b-y),(0,b-y))]
            add(rid,corners)
        except (ValueError,KeyError,TypeError):continue
    edges=defaultdict(set)
    for kind in ('POLY','POLYGON','LINE'):
        for rid,r in records.get(kind,{}).items():
            try:
                if kind=='LINE':
                    if r.get('lineGroup'):continue
                    pts=[point(r[k+'X'],r[k+'Y']) for k in ('start','end')]
                else:
                    if not isinstance(r.get('points'),list) or len(r['points'])>96:continue
                    pts=[point(p['x'],p['y']) for p in r['points']]
                if len(pts)>2 and (r.get('closed') or pts[0]==pts[-1] or kind=='POLYGON'):
                    add(rid,pts[:-1] if pts[0]==pts[-1] else pts)
                elif len(pts)==2:
                    a,b=pts;edges[a].add(b);edges[b].add(a)
            except (ValueError,KeyError,TypeError):continue
    seen=set()
    for a in edges:
        if a in seen:continue
        path=[];prev=None;b=a
        while b not in seen and len(edges[b])==2 and len(path)<96:
            seen.add(b);path.append(b)
            prev,b=b,next(x for x in sorted(edges[b]) if x!=prev)
        if b==a and len(path)>=4:add('lines'+str(len(shapes)),path)
    return shapes[:256]


def contains(x,y,pts):
    hit=False
    for (u,v),(a,b) in zip(pts,pts[1:]+pts[:1]):
        if min(u,a)<=x<=max(u,a) and min(v,b)<=y<=max(v,b) and abs((a-u)*(y-v)-(b-v)*(x-u))<1e-6:
            return 2
        if (v>y)!=(b>y) and x<(a-u)*(y-v)/(b-v)+u:hit=not hit
    return int(hit)


def page_hints(pg):
    """Regions use original page coordinates. Titles alone never count as explicit boundaries."""
    labels=[]
    for note in pg.get('notes',[])[:1000]:
        if not isinstance(note,dict):continue
        title=' '.join(str(note.get('text','')).split())
        try:
            x,y,size=map(float,(note['x'],note['y'],note.get('fontSize') or 0))
        except (TypeError,KeyError,ValueError,OverflowError):continue
        if not all(map(isfinite,(x,y,size))) or not 1<=len(title)<=40 or re.search(r'[=。；]|不焊|当使用|焊接|引脚连接',title):continue
        labels.append((size,title,x,y))
    frames=[]
    raw=pg.get('regions') or pg.get('sections') or []
    if not isinstance(raw,list):raw=[]
    for i,r in enumerate(raw[:256]):
        if not isinstance(r,dict):continue
        try:
            x,y,w,h=map(float,(r['x'],r['y'],r.get('w',r.get('width')),r.get('h',r.get('height'))))
            if w<=0 or h<=0:continue
            frames.append((str(r.get('id',i)),str(r.get('title') or r.get('name') or '区域 '+str(i+1))[:110],
                           [(x,y),(x+w,y),(x+w,y+h),(x,y+h)]))
        except (TypeError,KeyError,ValueError,OverflowError):continue
    raw=pg.get('drawingFrames',[])
    if isinstance(raw,list):
        for r in raw[:256]:
            try:
                if not isinstance(r['points'],list) or not 3<=len(r['points'])<=96:continue
                pts=[(float(x),float(y)) for x,y in r['points']]
                if not all(isfinite(x) and abs(x)<=4e6 for p in pts for x in p):continue
                names=[a for a in labels if contains(a[2],a[3],pts)]
                if not names:continue
                largest=max(a[0] for a in names)
                best=[a for a in names if a[0]==largest]
                if len(best)!=1:continue
                frames.append((str(r['id'])[:100],best[0][1],pts))
            except (TypeError,KeyError,ValueError,OverflowError):continue
    result={}
    for part in pg['parts']:
        group=part.get('namedGroup')
        if isinstance(group,dict) and isinstance(group.get('title'),str) and group['title'].strip():
            result[part['id']]=dict(source='frame',title=group['title'][:110],key=['group',str(group.get('id',''))[:110]])
            continue
        x=part.get('x');y=part.get('y')
        if not all(type(n) in (int,float) for n in (x,y)):continue
        hits=[(rid,name,match) for rid,name,pts in frames if (match:=contains(x,y,pts))]
        if hits:
            result[part['id']]=dict(source='frame' if len(hits)==1 and hits[0][2]==1 else 'overlap',
                title=' / '.join(a[1] for a in hits[:4]),key=[a[0] for a in hits[:4]])
        elif not frames and labels:
            # A heading is a clue, not authority to rewire the drawing.
            possible=[a for a in labels if a[0]>=16 and len(a[1])<=24]
            if possible:
                roles={str(p.get('role','')).upper() for p in part.get('pins',[]) if isinstance(p,dict)}
                # Functional title hints are stronger than proximity for recognizable pin sets.
                hint=next((pat for required,pat in [({'BAT','PROG'},r'充电|CHARG'),({'VIN','VOUT'},r'LDO|稳压'),
                    ({'TXD','RXD'},r'串口|UART'),({'MCLK','AVDD'},r'音频|AUDIO')] if required<=roles),None)
                matches=[a for a in possible if hint and re.search(hint,a[1],re.I)]
                size,title,tx,ty=min(matches or possible,key=lambda a:(x-a[2])**2+(y-a[3])**2)
                if len(possible)==1 or (x-tx)**2+(y-ty)**2<600**2:
                    result[part['id']]=dict(source='title',title=title,key=[tx,ty])
    return result


def partition(graph,items):
    # Rail and ground fanout must not group every device into the same module.
    from chip_sections import rail
    from .audit import explain
    chosen={};neighbors=defaultdict(list)
    def set_group(row,source,title,key):
        row.update(group=digest(key)[:16],group_name=title,origin=source)
        chosen[row['id']]=row
    for part,row in zip(graph['parts'],items):
        hint=part.get('dc_region')
        path=part.get('instance') or [part.get('pageId')]
        if hint:
            set_group(row,hint['source'],hint['title'],[path,hint['source'],hint['key']])
        elif len(path)>1:
            set_group(row,'hierarchy',' / '.join(path[1:]),path)
        for net in set(part['nets']):
            if net and rail(net) is None:neighbors[net].append(row)
    by_ref=defaultdict(list)
    for row in items:by_ref[row['ref']].append(row)
    if len(chosen)!=len(items):
        try:groups=explain(graph)['groups']
        except (ValueError,KeyError,IndexError,TypeError):groups=[]
        for i,g in enumerate(groups):
            for ref in g.get('refs',[]):
                if len(by_ref[ref])!=1:continue
                row=by_ref[ref][0]
                if row['id'] not in chosen:set_group(row,'auto',g['title'],['topology',i])
    for row in items:
        if row['id'] not in chosen and row['kind'] not in ('R','C','L','open','unknown','D','LED'):
            set_group(row,'auto',row['ref']+' · '+row['function'],['chip',row['id']])
    for row in items:
        if row['id'] in chosen:continue
        nearby={q['group']:q for n in row['nets'] if 1<len(neighbors[n])<=12 for q in neighbors[n]
                if q.get('origin')=='auto' and q['id']!=row['id']}
        if len(nearby)==1:
            m=next(iter(nearby.values()))
            row.update(group=m['group'],group_name=m['group_name'],origin='auto')
        else:
            set_group(row,'auto','其余支路 · '+row['page'],['other',row['page_id']])
