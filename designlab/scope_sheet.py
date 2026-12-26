"""Read-only LCEDA fixture. Electrical compilation and the drawing share original ids."""
from collections import Counter, defaultdict
from hashlib import sha256
from html import escape
import json
import math
from pathlib import Path

from import_eprj2 import unpack_eprj2
from import_eprj3 import parse_native_records, group_attrs, from_page, make_document
from lab_control import compile_group
from pcb_native import from_database

SOURCE = 'ac4049a488d78662f8114c10c3163861f853d0321090948e9f96c6d26e5b364d'
ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / 'work' / 'scope-sheet.json'
SNAP_HASH = '807e3a3c62e2321dc525456940bee0b83108713d577d878b239b82f8673e52a9'


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def sha(data):
    return sha256(data).hexdigest()


def sample_path():
    return ROOT.parents[2] / '测试' / '示波器' / '简易数字示波器设计（入门版）.eprj2'


def arc(r):
    x,y,u,v,a,b = (r[k] for k in ('startX','startY','referX','referY','endX','endY'))
    cross = (u-x)*(b-y)-(v-y)*(a-x)
    if not cross:
        return f'M{x} {y}L{a} {b}'
    radius = math.dist((x,y),(u,v))*math.dist((u,v),(a,b))*math.dist((x,y),(a,b))/(2*abs(cross))
    large = int((x-u)*(a-u)+(y-v)*(b-v)>0)
    return f'M{x} {y}A{radius} {radius} 0 {large} {int(cross>0)} {a} {b}'


def graphic(kind, r, color):
    stroke = r.get('strokeColor') or r.get('color') or color
    width = r.get('strokeWidth') or 0.85
    fill = r.get('fillColor') or 'none'
    style = f'stroke="{stroke}" stroke-width="{width}" fill="{fill}"'
    if r.get('strokeStyle') in ('DASH','DASHED'):
        style += ' stroke-dasharray="5 3"'
    if kind=='RECT':
        x,y,a,b = (r[k] for k in ('dotX1','dotY1','dotX2','dotY2'))
        angle = -r.get('rotation',0)
        return (f'<rect x="{min(x,a)}" y="{min(y,b)}" width="{abs(x-a)}" height="{abs(y-b)}" '
                f'rx="{r.get("radiusX") or 0}" transform="rotate({angle} {x} {y})" {style}/>')
    if kind=='CIRCLE':
        return f'<circle cx="{r["centerX"]}" cy="{r["centerY"]}" r="{r["radius"]}" {style}/>'
    if kind=='ARC':
        return f'<path d="{arc(r)}" {style}/>'
    if kind in ('POLY','POLYGON'):
        points = ' '.join(f'{p["x"]},{p["y"]}' for p in r['points'])
        tag = 'polygon' if r.get('closed') or kind=='POLYGON' else 'polyline'
        return f'<{tag} points="{points}" {style}/>'
    if kind=='LINE':
        x,y,a,b = (r[k] for k in ('startX','startY','endX','endY'))
        if x==a and y==b:
            return f'<circle cx="{x}" cy="{y}" r="1" fill="#008800"/>'
        return f'<path d="M{x} {y}L{a} {b}" {style}/>'
    if kind=='PIN' and r.get('display',True):
        x,y = r['x'],r['y']
        return f'<path d="M{x} {y}h{r["length"]}" transform="rotate({-r["rotation"]} {x} {y})" {style}/>'
    return ''


def label(r, text, color, component=None):
    x,y = r['x'],r['y']
    if x is None or y is None or text in (None,''):
        return ''
    angle = -r.get('rotation',0)
    align = r.get('align') or 'LEFT_BOTTOM'
    anchor = {'CENTER':'middle','RIGHT':'end'}.get(align.split('_')[0],'start')
    dy = '.34em' if 'MIDDLE' in align else '.91em' if 'TOP' in align else '-.08em'
    if component:
        # Transform the baseline point, keeping pin numbers legible after a mirror.
        t = math.radians(-component['rotation'])
        m = -1 if component['isMirror'] else 1
        x,y = (component['x']+m*(x*math.cos(t)-y*math.sin(t)),
               component['y']+x*math.sin(t)+y*math.cos(t))
        if m*math.cos(t)<-.5:
            anchor = {'start':'end','end':'start'}.get(anchor,anchor)
        angle = (angle-component['rotation'])%180
        if angle==90:
            angle=-90
    size = r.get('fontSize') or 7
    weight = 'bold' if r.get('fontWeight') else 'normal'
    font = escape(r.get('fontFamily') or 'Arial',quote=True)
    text = escape(str(text))
    return (f'<text x="{x}" y="{y}" dy="{dy}" font-size="{size}" font-weight="{weight}" '
            f'font-family="{font},sans-serif" text-anchor="{anchor}" fill="{r.get("color") or color}" '
            f'transform="rotate({angle} {x} {y})">{text}</text>')


def drawing(page, symbols, images, graph, junctions, device_symbols, parts):
    attrs = group_attrs(page)
    values = {p['id'][2:]:p for p in graph['parts']}
    out, missing = [], []
    line_count = Counter()
    for typ in ('RECT','POLY','POLYGON','LINE','TEXT'):
        for key,r in page.get(typ,{}).items():
            shape = label(r,r['value'],'#111111') if typ=='TEXT' else graphic(typ,r,'#167341')
            out.append(f'<g data-item="{key}" data-kind="{typ}">{shape}</g>')
            line_count[typ]+=1
    for j in junctions:
        out.append(f'<circle cx="{j["x"]/2}" cy="{j["y"]/2}" r="2.5" fill="#cc0000"/>')
    for cid,c in page['COMPONENT'].items():
        sym = symbols[attrs[cid].get('Symbol') or device_symbols[attrs[cid]['Device']]]
        ref = attrs[cid].get('Designator','')
        color = '#c00' if sym['META']['META']['docType']==20 else '#a00000'
        transform = f'translate({c["x"]} {c["y"]}) scale({-1 if c["isMirror"] else 1} 1) rotate({-c["rotation"]})'
        shapes, texts = [], []
        for typ,items in sym.items():
            if typ in ('CANVAS','META','PART','ELE_PLACEHOLDER','GROUP'):
                continue
            for key,r in items.items():
                if r.get('partId')!=c['partId']:
                    continue
                if typ=='ATTR':
                    if r.get('valueVisible') and r['key'] in ('Pin Name','Pin Number'):
                        texts.append(label(r,r['value'],'#414d63',c))
                elif typ=='TEXT':
                    texts.append(label(r,r.get('value'),color,c))
                elif typ=='OBJ':
                    url = images.get(r['content'].removeprefix('blob:'),'')
                    if url.startswith(('data:image/svg+xml;base64,','data:image/png;base64,')):
                        shapes.append(f'<image href="{url}" x="{r["startX"]}" y="{r["startY"]}" width="{r["width"]}" height="{r["height"]}"/>')
                    else:
                        missing.append([cid,key,typ])
                else:
                    shape = graphic(typ,r,color)
                    if shape:
                        shapes.append(shape)
                    elif typ!='PIN':
                        missing.append([cid,key,typ])
        dim=' opacity="0.45"' if ref.startswith('TP') or ref in ('C10','C11') else ''
        out.append(f'<g{dim} data-item="{cid}" data-kind="COMPONENT" data-ref="{escape(ref)}"><g transform="{transform}">')
        out.extend(shapes)
        out.append('</g>')
        out.extend(texts)
        out.append('</g>')
        line_count['COMPONENT']+=1
    for p in parts:
        a=values[p['id'][2:]]
        for num in p['nc']:
            x,y=a['pins'][a['pin_numbers'].index(num)]
            out.append(f'<path data-nc="{num}" d="M{x/2-2} {-y/2-2}l4 4m0 -4l-4 4" stroke="#258847" stroke-width=".9"/>')
    for key,r in page['ATTR'].items():
        if not r.get('valueVisible'):
            continue
        cid = r.get('parentId')
        field = r.get('key')
        text = r.get('value')
        if field=='Device' and cid in values:
            text=values[cid]['value']
        if field=='Designator' and text in ('U4','U5'):
            text += '.'+page['COMPONENT'][cid]['partId'].split('.')[-1]
        # Generated date fields in the official export differ from stored legacy strings.
        if field in ('@Update Date','@Create Date'):
            text={'@Update Date':'2026-05-25','@Create Date':'2024-03-04'}[field]
        if field=='Value' and attrs[cid].get('Designator') in ('R4','R15'):
            out.append(f'<g data-value="{attrs[cid]["Designator"]}">{label(r,text,"#225484")}</g>')
        else:
            out.append(label(r,text,'#000080'))
    return ''.join(out),dict(line_count),missing


def crosscheck(graph, board, attrs):
    uid_map = {f['native_uid']:f['ref'] for f in board['footprints'] if f.get('native_uid')}
    pcb = {(p['ref'],str(p['number'])):p['net'] for p in board['pads']}
    pins = {}
    for p in graph['parts']:
        uid = attrs[p['id'][2:]].get('Unique ID')
        ref = uid_map.get(uid,p['ref'])
        for num,net,xy in zip(p['pin_numbers'],p['nets'],p['pins'],strict=True):
            key = (ref,num)
            if key in pins:
                raise ValueError('存在重复物理脚')
            pins[key] = dict(ref=p['ref'],uid=uid,pad=ref,num=num,net=net,pcb=pcb.get(key),xy=[xy[0]/2,-xy[1]/2])
    if pcb.keys()!=pins.keys() or len(pcb)!=len(board['pads']):
        raise ValueError('焊盘与原理图端点不完整')
    def group(field):
        groups=defaultdict(set)
        for key,r in pins.items():
            groups[r[field] or key].add(key)
        return groups
    left,right = group('net'),group('pcb')
    for key,r in pins.items():
        r['same'] = left[r['net']]==right[r['pcb'] or key]
    return list(pins.values())


def extract(raw):
    if sha(raw)!=SOURCE:
        raise ValueError('此实验只接受规划书指定的入门版原图。源摘要不符，请用通用工作台打开其他工程。')
    evidence={}
    name,data=unpack_eprj2(raw,evidence=evidence)
    docs=parse_native_records(data,graphics=True)
    symbols={u:r for t,u,r in docs if t=='SYMBOL'}
    devices={u:r['META']['META'] for t,u,r in docs if t=='DEVICE'}
    [(uid,page)]=[(u,r) for t,u,r in docs if t=='SCH_PAGE']
    tree=evidence['structure']
    sheet=tree['sheets'][uid]
    sch=tree['schematics'][sheet['schematic_uuid']]
    pg=from_page(uid,page,(symbols,devices),name,'down')
    # This revision stores clockwise screen Y, but CCW component angles.
    # Confine that interpretation to the fingerprinted revision.
    for p in pg['parts']:
        p['rotation']=(-p['rotation'])%360
    # The same revision's Protel2 export and pad sets both identify a single FREQ.
    # Preserve verbatim Freq annotations in the display, scope this alias to SOURCE.
    for label_record in pg['labels']:
        if label_record['name']=='Freq':
            label_record['name']='FREQ'
    g=compile_group(make_document(name,[pg]),None,SOURCE)
    pins=crosscheck(g,from_database(raw),group_attrs(page))
    svg,counts,missing=drawing(page,symbols,evidence['images'],g,pg['junctions'],{k:v.get('attributes',{}).get('Symbol') for k,v in devices.items()},pg['parts'])
    by_id={p['id']:p for p in pg['parts']}
    for p in g['parts']:
        source_part=by_id[p['id']]
        p['nativePins']={pin['id']:p['id'][2:]+'-'+pin['sourceId'] for pin in source_part['pins']}
        p['nc']=source_part['nc']
    return dict(source=SOURCE,name=name,board=tree['boards'][sch['board']]['title'],
                schematic=sch['name'],page=sheet['title'],pageId=uid,counts=counts,missing=missing,
                pins=pins,svg=svg,issues=g['issues'],parts=g['parts'],nets=len(g['nets']),
                annotations=[r['value'] for r in page['TEXT'].values()])


def read_snapshot():
    if sample_path().is_file():
        data=compact(extract(sample_path().read_bytes())).encode()
    elif SNAPSHOT.is_file():
        data=SNAPSHOT.read_bytes()
    else:
        raise ValueError('请导入规划书指定的 .eprj2 原图，或使用含图纸快照的本机包。')
    if sha(data)!=SNAP_HASH:
        raise ValueError('图纸快照校验失败，请重新导入原图。')
    return json.loads(data)
