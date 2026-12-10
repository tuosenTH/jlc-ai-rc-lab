"""Batch verification only. Refuses to start if any of the six projects is absent."""
import argparse,json,math,os,shutil,sqlite3,subprocess,sys,tempfile,time
from collections import Counter
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
import make_complex_lab as kit
sys.path.insert(0,str(kit.ROOT))
from circuit import records

def call(url,mode,data=None,timeout=50):
    req=Request(url+mode,data=data,headers={'Content-Type':'application/json'} if mode=='/sweep' else {})
    try:
        with urlopen(req,timeout=timeout) as f:return json.load(f)
    except HTTPError as e:
        raise AssertionError(e.read().decode(errors='replace')) from e

def vfreq(rows,f):return min(rows,key=lambda x:abs(math.log(x[0]/f)))
def avg(xs):return sum(xs)/len(xs)
def interpolate(x0,y0,x1,y1,x):
    if x0==x1:return (y0+y1)/2
    return y0+(x-x0)*(y1-y0)/(x1-x0)
def verify_data(key,rows,settings):
    if key.startswith('10A'):
        trough=min(rows,key=lambda v:v[1]);lo=vfreq(rows,100)[1];hi=vfreq(rows,10000)[1]
        m=dict(notch_Hz=trough[0],notch_dB=trough[1],gain_100Hz_dB=lo,gain_10kHz_dB=hi)
        ok=1470<trough[0]<1740 and min(lo,hi)-trough[1]>29 and min(lo,hi)>-8
    elif key.startswith('10B'):
        last=[x[2] for x in rows if x[0]>=(settings['cycles']-1)/settings['hz']]
        m=dict(mean_V=avg(last),ripple_Vpp=max(last)-min(last),input_peak_V=max(x[1] for x in rows))
        ok=.85<m['mean_V']<1.65 and m['ripple_Vpp']<.12
    elif key.startswith('20A'):
        mid=vfreq(rows,1000);phase=math.degrees(math.atan2(mid[5],mid[4]))
        m=dict(gain_1kHz_dB=mid[1],phase_deg=phase,gain_10Hz_dB=rows[0][1])
        ok=25<mid[1]<52 and abs(phase)<25 and rows[0][1]<mid[1]-7
    elif key.startswith('20B'):
        y=lambda t:min(rows,key=lambda x:abs(x[1]-t))[2]
        small=(y(.2)-y(-.2))/.4;large=(y(5)-y(4)+y(-4)-y(-5))/2
        m=dict(small_signal_V_per_V=small,large_signal_V_per_V=large,output_pos5_V=y(5),output_neg5_V=y(-5))
        ok=.82<small<1 and 0<large<small*.75 and abs(y(5)+y(-5))<.02
    elif key.startswith('30A'):
        cycle=1/settings['hz'];ts=[x for x in rows if x[0]>=(settings['cycles']-1.5)*cycle]
        low,high=min(x[2] for x in ts),max(x[2] for x in ts);mid=(low+high)/2
        hits={True:[],False:[]}
        for a,b in zip(ts,ts[1:]):
            if (a[2]<mid<=b[2]) or (b[2]<mid<=a[2]):
                hits[b[2]>a[2]].append(interpolate(a[2],a[1],b[2],b[1],mid))
        rise=avg(hits[True]) if hits[True] else None;fall=avg(hits[False]) if hits[False] else None
        hyst=abs(rise-fall) if rise is not None and fall is not None else 0
        m=dict(output_low_V=low,output_high_V=high,rising_output_cross_input_V=rise,falling_output_cross_input_V=fall,hysteresis_V=hyst)
        ok=high-low>1 and hyst>.12
    else:
        t=1/settings['hz'];p5=[v[2] for v in rows if 4*t<=v[0]<=5*t];last=[v[2] for v in rows if v[0]>=19*t]
        m=dict(input_peak_V=max(v[1] for v in rows),mean_cycle5_V=avg(p5),mean_cycle20_V=avg(last),ripple_cycle20_Vpp=max(last)-min(last))
        ok=m['mean_cycle20_V']>5 and m['mean_cycle20_V']>m['mean_cycle5_V']+.3
    return m,ok

def exact_wiring(case,g):
    counts=Counter();expected={};nets=Counter()
    for kind,val,*pins in case['parts']:
        counts[kind]+=1
        if kind=='Q':pins=[pins[2],pins[0],pins[1]]
        expected[kind+str(counts[kind])]=(val,pins)
        nets.update(pins)
    actual={p['ref']:(p['value'],p['nets']) for p in g['parts']}
    assert actual==expected,(set(actual)^set(expected),{k:(actual.get(k),v) for k,v in expected.items() if actual.get(k)!=v})
    assert g['issues']==[] and len(actual)==case['count'] and len(g['parts'])==case['count']
    assert not any(p['pending_roles'] for p in g['parts'])
    isolated=set(nets)-set(g['nets'])
    assert not isolated and set(g['nets'])==set(nets)
    assert all(v>=2 or n in {'IN','OUT','VCC'} for n,v in nets.items()),nets
    known={'IN','GND'}|({'VCC'} if case['settings'].get('supply') else set())
    while True:
        fresh=set(known)
        for _,pins in actual.values():
            if known.intersection(pins):fresh.update(pins)
        if fresh==known:break
        known=fresh
    assert known==set(nets)
    return dict(parts=dict(counts),nets=len(nets),exact_pin_mapping=True)

def read_eprj_count(path):
    con=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
    try:
        docs=con.execute('select dataStr from documents where docType=1').fetchall()
        assert len(docs)==1
        return sum(row[0]=='COMPONENT' for row in records(docs[0][0]))
    finally:con.close()

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--dir',type=Path,default=kit.ROOT/'examples'/'complex-lab')
    ap.add_argument('--port',type=int,default=8783);ap.add_argument('--out',type=Path)
    args=ap.parse_args();directory=args.dir.resolve();base='http://127.0.0.1:'+str(args.port)
    paths=[directory/(x['key']+'.eprj') for x in kit.CASES]
    if not all(x.is_file() for x in paths):raise RuntimeError('generate all six projects before testing')
    reports=[]
    with tempfile.TemporaryDirectory(prefix='jia-complex-test-') as work:
        w=Path(work)
        for f in ['server.py','solver.py','circuit.py','sheet_service.py','sheet_models.py','shop_evidence.py','pdf_fit.py','index.html','model_lab.html']:
            shutil.copy2(kit.ROOT/f,w/f)
        shutil.copytree(kit.ROOT/'models',w/'models')
        env=os.environ|{'RC_LAB_GENERATED_DIR':str(w/'generated_models')}
        log=(w/'server.log').open('w+',encoding='utf8')
        server=subprocess.Popen([sys.executable,str(w/'server.py'),'--port',str(args.port)],cwd=w,env=env,stdout=log,stderr=log)
        try:
            for _ in range(75):
                if server.poll() is not None:
                    log.seek(0);raise RuntimeError(log.read())
                # Ensure this process has advertised its own socket.
                log.seek(0)
                if 'RC Lab: ' in log.read():break
                time.sleep(.15)
            else:raise RuntimeError('server did not start')
            for case,p in zip(kit.CASES,paths,strict=True):
                detail={'file':p.name,'title':case['title'],'expected_count':case['count']}
                try:
                    detail['sqlite_count']=read_eprj_count(p);assert detail['sqlite_count']==case['count']
                    graph=call(base,'/import',p.read_bytes())
                    detail.update(exact_wiring(case,graph))
                    sim=call(base,'/sweep',json.dumps(dict(project=graph['project'],**case['settings'])).encode())
                    detail['samples']=len(sim['samples']);detail['mode']=case['settings']['analysis']
                    detail['measured'],detail['passed']=verify_data(case['key'],sim['samples'],case['settings'])
                except Exception as e:detail['passed']=False;detail['error']=repr(e)
                reports.append(detail);print(json.dumps(detail,ensure_ascii=False),flush=True)
        finally:
            if server.poll() is None:server.terminate();server.wait(timeout=8)
            log.close()
    report={'pipeline':'actual local RC Lab HTTP /import and /sweep, ngspice DLL','files':reports}
    if args.out:args.out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    if not all(r['passed'] for r in reports):raise SystemExit(1)
if __name__=='__main__':main()
