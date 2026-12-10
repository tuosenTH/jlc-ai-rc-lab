import hashlib,io,json,math,sys,zipfile
from pathlib import Path
from playwright.sync_api import sync_playwright
from urllib.request import build_opener,ProxyHandler
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1];sys.path.insert(0,str(ROOT))
from contest_circuit import execute,load_fixture
from contest_intent import parse
from import_eprj3 import import_eprj3
from editor_topology import compile_document
from circuit import magnitude
settings=dict(analysis='rc_cutoff',auto_close=True,cutoff_band_Hz=[900,1100],rc_temp_range_C=[-20,70],rc_temp_ref_C=27,
              rc_r_tol_pct=1,rc_c_tol_pct=5,r_tc_ppm_C=100,c_tc_ppm_C=150)
port=int(sys.argv[1]) if len(sys.argv)>1 else 8801
base='http://127.0.0.1:'+str(port)
o=build_opener(ProxyHandler({}))
def fetch(path):return o.open(base+path,timeout=15).read()
def test():
    with sync_playwright() as pw:
        b=pw.chromium.launch(headless=True,executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe')
        p=b.new_page(viewport={'width':1440,'height':960});errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
        p.goto(base+'/contest');p.locator('#rcClosedDemo').click()
        with p.expect_response(lambda r:r.url.endswith('/contest/parse'),timeout=30_000) as q:p.locator('#parse').click()
        assert q.value.ok
        p.wait_for_function("!document.querySelector('#run').disabled")
        with p.expect_response(lambda r:r.url.endswith('/contest/run'),timeout=115_000) as q:p.locator('#run').click()
        assert q.value.ok
        p.locator('#closureReport svg').wait_for()
        assert p.locator('#closureReport').inner_text().find('160 nF')>=0
        meta=json.loads(fetch(p.locator('#evidence').get_attribute('href')))
        bundle=fetch(p.locator('#closureBundle').get_attribute('href'))
        p.screenshot(path=HERE/'RC闭环页面.png')
        assert not errors,errors
        b.close()
    result=meta['result'];c=result['closure']
    assert result['status']=='completed' and c['status']=='adjusted_and_verified',result.get('error')
    assert c['candidate']['new_nF']==160 and c['candidate']['native_project_reimported']
    assert c['target']['temperature_C']==[-20,70]
    assert c['before_Hz'][0]>1100 and 900<c['candidate']['range_Hz'][0]<c['candidate']['range_Hz'][1]<1100
    assert c['boundary']['spice'][0]['fc_Hz']>1100>c['boundary']['spice'][1]['fc_Hz']
    k=1/(2*math.pi*1000*160e-9)
    expect=[k/(1.01*1.05*(1+43e-4)*(1+43*150e-6)),k/(.99*.95*(1-47e-4)*(1-47*150e-6))]
    assert all(abs(a-b)<.08 for a,b in zip(expect,c['candidate']['range_Hz'])),expect
    assert {float(x['metrics']['temperature_C']) for x in result['cases']}=={-20,70}
    z=zipfile.ZipFile(io.BytesIO(bundle));assert z.testzip() is None
    assert len([x for x in z.namelist() if x.endswith('.csv')])==6
    def g(prefix):
        files={n[len(prefix)+1:]:z.read(n) for n in z.namelist() if n.startswith(prefix+'/')}
        return compile_document(import_eprj3(files))
    aa,bb=g('original'),g('revised')
    inventory=lambda g:{p['ref']:(p['value'],p['nets']) for p in g['parts']}
    x,y=inventory(aa),inventory(bb)
    assert list(x)==list(y) and [k for k in x if x[k]!=y[k]]==['C1'] and x['C1'][1]==y['C1'][1]
    assert math.isclose(magnitude(x['C1'][0],'C'),100e-9) and math.isclose(magnitude(y['C1'][0],'C'),160e-9)
    for path,sha in c['revised_project']['source_sha256'].items():
        assert sha==hashlib.sha256((ROOT/'verification/contest-circuit/fixtures/rc100'/path).read_bytes()).hexdigest()
    (HERE/'RC温度容差_复验包.zip').write_bytes(bundle)
    (HERE/'browser-proof.json').write_text(json.dumps({'run_id':meta['run_id'],'port':port,'before':c['before_Hz'],'after':c['candidate']['range_Hz'],'zip_members':z.namelist(),'errors':errors},ensure_ascii=False,indent=2),encoding='utf8')
    print(meta['run_id'],c['before_Hz'],c['candidate']['range_Hz'])
if __name__=='__main__':test()

