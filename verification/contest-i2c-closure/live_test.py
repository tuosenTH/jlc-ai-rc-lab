import sys,hashlib,io,json,math,zipfile
from pathlib import Path
from playwright.sync_api import sync_playwright
HERE=Path(__file__).resolve().parent
HEAD=HERE.parents[1];sys.path.insert(0,str(HEAD))
from import_eprj3 import import_eprj3
from editor_topology import compile_document
from urllib.request import Request,build_opener,ProxyHandler
port=int(sys.argv[1]) if len(sys.argv)>1 else 8799
base='http://127.0.0.1:'+str(port)
op=build_opener(ProxyHandler({}))
def req(path,data=None):
    if data is not None:
        data=json.dumps(data).encode('utf8')
    return op.open(Request(base+path,data,headers={'Content-Type':'application/json'}),timeout=120)
def measure(browser):
    p=browser.new_page(viewport={'width':1400,'height':980})
    errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
    p.goto(base+'/contest')
    p.locator('#i2cClosedDemo').click()
    with p.expect_response(lambda r:r.url.endswith('/contest/parse'),timeout=30_000) as result:p.locator('#parse').click()
    assert result.value.ok
    p.wait_for_function("!document.querySelector('#run').disabled",timeout=6000)
    with p.expect_response(lambda r:r.url.endswith('/contest/run'),timeout=115_000) as result:p.locator('#run').click()
    assert result.value.ok
    # Read the persisted evidence independently of Chromium's response-body cache.
    link=p.locator('#evidence')
    link.wait_for()
    report=json.load(req(link.get_attribute('href')))
    assert not errors,errors
    c=report['result']['closure']
    assert p.locator('#closureReport svg').count()==1
    assert p.locator('#closureBundle').is_visible()
    p.locator('#closureReport').scroll_into_view_if_needed()
    p.screenshot(path=HERE/'闭环页面.png')
    return report,req(p.locator('#closureBundle').get_attribute('href')).read()
def close(a,b,tol=1e-5):return abs(a-b)<=tol
if __name__=='__main__':
    with sync_playwright() as m:
        b=m.chromium.launch(headless=True,executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe')
        report,bundle=measure(b)
        b.close()
    proof=report['result'];c=proof['closure'];assert c['status']=='adjusted_and_verified',c
    assert c['pullup']['ref']=='R1' and c['pullup']['signal_net']=='SDA'
    cc=300/ (.001*math.log(7/3)*4700*1.05)
    a=c['boundary'];assert close(a['original_effective_limit_pf_at_r_plus'],cc)
    assert a['spice_pass_sample_pf'] < cc < a['spice_fail_sample_pf'] and a['spice_pass_ns']<300<a['spice_fail_ns']
    old=math.log(7/3)*.001*4700*1.05*120
    new=math.log(7/3)*.001*2400*1.05*120
    assert c['candidate']['new_ohm']==2400 and close(old,c['before']['max_rise_ns'],.03) and close(new,c['candidate']['max_rise_ns'],.03)
    assert c['candidate']['static_sink_mA_at_low_r']<3
    z=zipfile.ZipFile(io.BytesIO(bundle));assert z.testzip() is None
    assert json.loads(z.read('report.json'))['run_id']==report['run_id'] and len([n for n in z.namelist() if n.endswith('.csv')])==5
    def g(prefix):
        files={n[len(prefix)+1:]:z.read(n) for n in z.namelist() if n.startswith(prefix+'/')}
        return compile_document(import_eprj3(files))
    aa,bb=g('original'),g('revised')
    from circuit import magnitude
    refs=lambda graph:{p['ref']:(p['value'],p['nets']) for p in graph['parts']}
    x,y=refs(aa),refs(bb)
    assert set(x)==set(y) and [k for k in x if x[k]!=y[k]]==['R1'] and x['R1'][1]==y['R1'][1]
    assert magnitude(x['R1'][0],'R')==4700 and magnitude(y['R1'][0],'R')==2400
    for path,sha in c['revised_project']['source_sha256'].items():
        assert sha==hashlib.sha256((HEAD/'verification/contest-circuit/fixtures/i2c'/path).read_bytes()).hexdigest()
    (HERE/'I2C自动诊断_复验包.zip').write_bytes(bundle)
    (HERE/'browser-proof.json').write_text(json.dumps({'id':report['run_id'],'before_ns':old,'after_ns':new,'zip_members':z.namelist(),'browser_port':port,'statuses':[r['verdict'] for r in proof['cases']]},ensure_ascii=False,indent=2),encoding='utf8')
    print(report['run_id'],old,new,c['candidate']['new_ohm'])

