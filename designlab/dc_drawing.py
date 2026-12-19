"""Join solved DC quantities to immutable drawing coordinates by instance and terminal."""
from collections import defaultdict
from math import isfinite
from .inventory import digest


def demo_geometry():
    # The independent static fixture has no imported drawing. These are its physical display anchors.
    coords={
        'U1':(110,105,[(50,105),(110,150),(170,105)]),
        'R1':(300,105,[(255,105),(345,105)]),
        'C1':(395,210,[(395,170),(395,250)]),
        'U2':(525,210,[(525,165),(525,255)]),
        'R2':(100,370,[(100,330),(100,410)]),
        'R3':(245,370,[(245,330),(245,410)]),
        'R4':(515,360,[(515,320),(515,400)]),
        'Q1':(515,475,[(465,475),(515,435),(515,515)])}
    wires=[]
    for net,pts in [('VIN',[(15,105),(50,105)]),('3V3',[(170,105),(210,105),(255,105)]),
                    ('VLOAD',[(345,105),(395,105),(525,105),(525,165)]),('VLOAD',[(395,105),(395,170)]),
                    ('3V3',[(210,105),(210,300)]),('3V3',[(100,330),(100,300),(210,300),(245,300),(515,300),(515,320)]),
                    ('3V3',[(245,300),(245,330)]),('BASE',[(245,410),(245,475),(465,475)]),
                    ('OUT',[(515,400),(515,435)]),('GND',[(110,150),(110,195)]),
                    ('GND',[(395,250),(395,270),(525,270),(525,255)]),
                    ('GND',[(100,410),(100,550),(515,550),(515,515)])]:
        for a,b in zip(pts,pts[1:]):
            wires.append(dict(net=net,a=[a[0],-a[1]],b=[b[0],-b[1]]))
    return coords,wires


def layout(g):
    """Physical symbols and page coordinates, independent of all operating points."""
    geometry,wires=demo_geometry() if g.get('static_demo') else ({},g.get('wires',[]))
    parts=[];unplaced=[]
    for p in g['parts']:
        pid=p['id']
        q={k:p[k] for k in ('id','ref','kind','value','x','y','pageId','instance','pins','nets','pin_roles',
            'pin_numbers','model_label','model_type','labelLayout') if k in p}
        meta=p.get('sourceMetadata') or {}
        q['sourceMetadata']={k:meta[k] for k in ('nativeBodyRect','nativeBodyMirror','nativeBodyRotation','pins') if k in meta}
        if pid in geometry:
            x,y,pins=geometry[pid]
            q.update(x=x,y=-y,pins=[[a,-b] for a,b in pins])
        pins=q.get('pins') or []
        if (not pins or len(pins)!=len(p['nets']) or
            not all(type(v) in (int,float) and isfinite(v) for v in [q.get('x'),q.get('y')]) or
            any(not isinstance(pt,(list,tuple)) or len(pt)!=2 or
                not all(type(a) in (int,float) and isfinite(a) for a in pt) for pt in pins)):
            unplaced.append(pid);continue
        q.setdefault('pin_numbers',[str(i+1) for i in range(len(pins))])
        q.setdefault('pin_roles',['']*len(pins))
        if q['kind']=='Q' and len(pins)==3 and set(q.get('pin_roles',[]))=={'B','C','E'}:
            # The shared drawing primitive expects C/B/E; preserve electrical order.
            q['symbol_order']=[q['pin_roles'].index(role) for role in ('C','B','E')]
        if len(pins)<2 or q['kind']=='Q' and len(pins)!=3:q['kind']='UNSUPPORTED'
        if q['kind'] in ('R','C','D') and len(pins)!=2:q['kind']='UNSUPPORTED'
        parts.append(q)
    return dict(sheet=g.get('sheet') or '静态分析',parts=parts,wires=wires,unplaced=unplaced,
                editorPageNames=g.get('editorPageNames',{}),editorDrawing=g.get('editorDrawing'),
                wire_named_anchors=g.get('wire_named_anchors',{}),demo=bool(g.get('static_demo')),
                source=g.get('source_sha256'),bindings=g.get('review_bindings',{}))


def drawing(g,result):
    by_id={r['id']:r for r in result['applied']}
    flows=defaultdict(list);warnings=defaultdict(list);omitted={r['id']:r for r in result['missing']}
    for f in result['flows']:flows[f['id']].append(f)
    for w in result['alerts']:
        if w.get('id'):warnings[w['id']].append(w)
    stages={s['id']:s for s in result['power_tree']['stages'] if s['id']}
    page=layout(g)
    originals={p['id']:p for p in g['parts']}
    for q in page['parts']:
        pid=q['id'];r=by_id[pid];p=originals[pid]
        if q['kind']=='R' and 'ohm' in r.get('edited',[]):q['value']=f"{r['value']:g} Ω"
        stage=stages.get(pid)
        details=[]
        for f in flows[pid]:
            a,b=f['a'],f['b']
            if f['mA']<0:a,b=b,a
            # A net may reach multiple package pins. Do not invent one current arrow per duplicate.
            unique=all(p['nets'].count(n)==1 for n in (a,b))
            indices=[p['nets'].index(a),p['nets'].index(b)] if unique and a!=b and abs(f['mA'])>1e-8 else None
            if r['kind']=='D_ARRAY' and f['label'].startswith('阵列 ') and f['mA']>1e-8:
                # Both pairs share the rail nets but use separate physical pins.
                numbers=[str(x) for x in p['pin_numbers']]
                indices=[numbers.index(num) for num in f['label'][3:].split('→')]
            details.append(dict(start=a,end=b,mA=abs(f['mA']),mW=f['mW'],label=f['label'],arrow=indices))
        level=next((k for k in ('critical','high','review','unknown','info')
                    if any(w['severity']==k for w in warnings[pid])),None)
        loss=stage['loss_mW'] if stage else sum(f['mW'] for f in details) if details else None
        state=result['states'].get(pid)
        q['dc']=dict(flow=details,loss=loss,stage=stage,level=level,state=state,missing=omitted.get(pid),
                     alerts=warnings[pid],group=r['group'],group_name=r['group_name'])
    page.update(revision=result['scenario']['revision'],stamp=digest(result['scenario']))
    return page
