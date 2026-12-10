"""Extract standalone Diodes model cards, check each in ngspice, retain source coordinates."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import circuit
from solver import run

def extract(path):
    raw=path.read_bytes()
    sha=hashlib.sha256(raw).hexdigest()
    lines=raw.decode('latin1').splitlines()
    depth=0
    for i,line in enumerate(lines):
        line=line.strip()
        if line.startswith('* DIODES INCORPORATED AND ITS AFFILIATED'):
            depth=0
        if re.match(r'^\.subckt\b',line,re.I):depth+=1
        if re.match(r'^\.ends\b',line,re.I):depth=max(0,depth-1)
        m=re.match(r'\.model\s+([A-Z0-9_.-]+)\s+(NPN|PNP|D)\b',line,re.I)
        chosen_3904=path.name=='Transistor-(BJT)-Master-Table.spice.txt' and i+1==9316 and m and m[1].upper()=='DI_MMBT3904'
        if not m or (depth and not chosen_3904):continue
        body=[line]
        for cont in lines[i+1:]:
            if not cont.strip().startswith('+'):break
            body.append(cont.strip())
        name=m[1].upper().removeprefix('DI_')
        yield name,dict(type=m[2].upper(),card=body,source=path.name,line=i+1,sha256=sha)

def fixture(kind):
    file={'D':'Diode-rectifier','NPN':'BJT-common-emitter','PNP':'BJT-PNP'}[kind]
    return circuit.parse_project((ROOT/'examples'/(file+'.eprj')).read_bytes())

def qualify(name,entry,templates):
    kind=entry['type']
    graph=templates[kind]
    part=next(p for p in graph['parts'] if p['kind'] in ('D','Q'))
    part['value']=name
    t=dict(graph=graph,input='IN',output='OUT',ground='GND',analysis='dc',
           supply='' if kind=='D' else 'VCC',dc_start=-1 if kind=='D' else 0,dc_stop=2 if kind=='D' else 5)
    circuit.CATALOG[name]=entry
    r=run(t)
    warnings=[s for s in r['log'] if 'initialization file spinit' not in s.lower() and any(term in s.lower() for term in ('warning','unrecognized','ignored','unknown parameter'))]
    if warnings:raise ValueError(warnings[0])
    first,last=r['samples'][0],r['samples'][-1]
    if kind=='D':
        if not (last[2]>.1 and last[3]>.1 and abs(first[3])<last[3]*.1):raise ValueError('正反向电流区分不足')
    elif kind=='NPN':
        if not (first[2]>4.8 and last[2]<2 and last[3]>.5):raise ValueError('NPN 端点未通过')
    elif not (first[2]>3 and last[2]<.2 and first[3]<-.5):raise ValueError('PNP 端点未通过')
    return [round(first[2],7),round(last[2],7)]

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('source',type=Path)
    parser.add_argument('--collections',type=Path,help='Directory with extracted models_ugr and MicroCap-LIBRARY')
    args=parser.parse_args()
    src=args.source
    templates={k:fixture(k) for k in ('D','NPN','PNP')}
    pools={};qualified={};rejected={}
    for f in sorted(src.glob('*.spice.txt')):
        if 'MOSFET' in f.name or f.name.startswith('2N7002'):continue
        for n,entry in extract(f):
            pools.setdefault(n,[]).append(entry)
    if args.collections:
        for relative,names in [('models_ugr/modelos_subckt/spice_complete/cadlab.lib',{'Q2N3904':'2N3904','Q2N3906':'2N3906'}),
                               ('MicroCap-LIBRARY/MicroCap-LIBRARY-for-ngspice/On_Semi.lib',{'D1N4148':'1N4148'})]:
            for original,entry in extract(args.collections/relative):
                if original in names:
                    entry['source']=relative
                    pools[names[original]]=[entry]
    for n,entries in pools.items():
        # Prefer the manufacturer's standalone file; select a recorded reference for 3904.
        singles=[e for e in entries if e['source'].upper()==n+'.SPICE.TXT']
        preferred=singles or entries
        if n=='MMBT3904':preferred=[e for e in entries if e['line']==9316]
        variants={''.join(''.join(e['card']).upper().split()) for e in preferred}
        if len(variants)!=1:
            rejected[n]='同名参数卡有差异，需确定版本';continue
        entry=preferred[0]
        try:
            entry['dc_endpoints_V']=qualify(n,entry,templates)
            qualified[n]=entry
        except Exception as exc:
            rejected[n]=str(exc)
    for filename,data in [('catalog.json',qualified),('qualification-exclusions.json',rejected)]:
        (ROOT/'models'/filename).write_text(json.dumps(data,ensure_ascii=False,indent=1),'utf8')
    print('qualified:',len(qualified),'excluded:',len(rejected))
