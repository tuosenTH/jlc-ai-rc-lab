"""Compare native source atoms and compiled pin endpoints to independent EasyEDA exports."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import sys
from xml.etree import ElementTree

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from contest_eda import protel
from designlab.scope_sheet import sha, extract, sample_path, unpack_eprj2, parse_native_records, SNAP_HASH, compact


def check(source,folder,out):
    raw=source.read_bytes()
    data=extract(raw)
    assert sha(compact(data).encode())==SNAP_HASH
    _,records=unpack_eprj2(raw)
    [page]=[r for k,_,r in parse_native_records(records) if k=='SCH_PAGE']
    net=(folder/'official.net').read_bytes()
    svg=(folder/'page.svg').read_bytes()
    official=protel(net.decode('utf-8-sig'))
    root=ElementTree.fromstring(svg)
    ref={n.get('id'):n for n in root.iter() if n.get('id')}
    counts=Counter(n.get('c_partid') for n in root.iter())
    for key,r in page['TEXT'].items():
        node=ref[key]
        assert ''.join(node.itertext())==r['value'],key
        assert (float(node.get('x')),float(node.get('y')))==(r['x'],r['y']),key
    for key,r in page['LINE'].items():
        assert ref[key].get('c_partid')=='wire'
        assert list(map(float,ref[key].get('points').split()))==[r[k] for k in ('startX','startY','endX','endY')],key
    for key,r in page['RECT'].items():
        x,y,a,b=(r[k] for k in ('dotX1','dotY1','dotX2','dotY2'))
        assert [float(ref[key].get(k)) for k in ('x','y','width','height')]==[min(x,a),min(y,b),abs(a-x),abs(b-y)],key
    visible=[(k,r) for k,r in page['ATTR'].items() if r['valueVisible'] and r['value']]
    for key,r in visible:
        assert (float(ref[key].get('x')),float(ref[key].get('y')))==(r['x'],r['y']),key
    assert counts['wire']==len(page['LINE'])
    assert sum(counts[k] for k in ('sheet','part','netflag','netport'))==len(page['COMPONENT'])
    lookup={(p['ref'],n):(key,n in p['nc']) for p in data['parts'] for n,key in p['nativePins'].items()}
    assert len(lookup)==len(data['pins']) and set(official)=={r for r,n in lookup}
    sch,eda=defaultdict(set),defaultdict(set)
    names={}
    for p in data['pins']:
        key=p['ref'],p['num']
        sch[p['net']].add(key)
    for refdes,d in official.items():
        for num,value in d['pins'].items():
            names[refdes,num]=value
            eda[value].add((refdes,num))
    assert names.keys()<=lookup.keys()
    rows=[]
    for p in data['pins']:
        key=p['ref'],p['num']
        pid,nc=lookup[key]
        node=ref[pid]
        assert node.get('c_partid')=='part_pin' and int(node.get('noconnect'))==int(nc),key
        pos=re.match(r'M\s*([-\d.]+)\s+([-\d.]+)',node[0].get('d'))
        assert pos and list(map(float,pos.groups()))==p['xy'],(key,p['xy'],node[0].get('d'))
        if nc:
            assert key not in names and sch[p['net']]=={key},key
        else:
            assert key in names and sch[p['net']]==eda[names[key]],key
        assert p['same'],key
        rows.append([*key,pid,*p['xy'],p['net'],names.get(key,'NC'),p['pad'],p['pcb'],'OK'])
    assert counts['noconnect']==len(rows)-len(names)
    report=dict(source=data['source'],net_sha256=sha(net),svg_sha256=sha(svg),snapshot=SNAP_HASH,
                components=counts['part'],packages=len(official),pins=len(rows),connected=len(names),
                nc=counts['noconnect'],nets=len(eda),lines=counts['wire'],frames=len(page['RECT']),
                texts=len(page['TEXT']),attribute_positions=len(visible),sheet_members=len(page['COMPONENT']),
                mismatch=0,scope='Original coordinates, annotation text, pin endpoints, NC flags and connectivity. No pixel identity claim.')
    out.mkdir(exist_ok=True,parents=True)
    with (out/'parity.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.writer(f)
        w.writerow(['ref','pin','id','x','y','compiled','Protel2','PCB ref','pad net','status'])
        w.writerows(rows)
    (out/'parity.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    return report


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('folder',type=Path)
    ap.add_argument('--out',type=Path)
    ap.add_argument('--source',type=Path,default=sample_path())
    a=ap.parse_args()
    print(check(a.source,a.folder,a.out or a.folder))
