from pathlib import Path
import io,json,math,sys,zipfile
from urllib.request import build_opener,ProxyHandler,Request
from playwright.sync_api import sync_playwright
HERE=Path(__file__).resolve().parent;sys.path.insert(0,str(HERE.parents[1]))
from contest_divider_closure import graph,QUESTION
from circuit import magnitude
port=int(sys.argv[1]);base=f'http://127.0.0.1:{port}'
op=build_opener(ProxyHandler({}))
def get(path):return op.open(base+path,timeout=60).read()
def post(path,payload):
    return json.load(op.open(Request(base+path,json.dumps(payload).encode(),headers={'Content-Type':'application/json'}),timeout=120))
def browser():
    with sync_playwright() as m:
        b=m.chromium.launch(headless=True,executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe')
        p=b.new_page(viewport={'width':1400,'height':1000});errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
        p.goto(base+'/contest');p.locator('[data-demo="divider"]').click()
        with p.expect_response(lambda r:r.url.endswith('/contest/parse'),timeout=30000) as q:p.locator('#parse').click()
        assert q.value.ok
        p.wait_for_function("!document.querySelector('#run').disabled")
        with p.expect_response(lambda r:r.url.endswith('/contest/run'),timeout=110000) as q:p.locator('#run').click()
        assert q.value.ok
        p.locator('#closureReport svg').wait_for()
        assert '1500 Ω' in p.locator('#closureReport').inner_text()
        p.screenshot(path=HERE/'分压带载-网页.png')
        report=json.loads(get(p.locator('#evidence').get_attribute('href')))
        raw=get(p.locator('#closureBundle').get_attribute('href'))
        assert not errors,errors
        b.close()
    return report,raw

if __name__=='__main__':
    r,raw=browser();cl=r['result']['closure']
    assert cl['status']=='adjusted_and_verified' and cl['candidate']['ohm']==[1500,1500]
    eq=lambda a,b,l,v:v/(1+a/b+a/l)
    old=(eq(10100,9900,1e4,4.9),eq(9900,10100,1e5,5.1))
    new=(eq(1515,1485,1e4,4.9),eq(1485,1515,1e5,5.1))
    assert max(abs(a-b) for a,b in zip(old,cl['before_V']))<1e-7
    assert max(abs(a-b) for a,b in zip(new,cl['candidate']['voltage_range_V']))<1e-7
    assert abs(cl['candidate']['worst_idle_mA']-5100/2970)<1e-7
    assert 64090<cl['before_load_window']['min_ohm']<64105
    assert 9605<cl['candidate']['load_window']['min_ohm']<9625
    assert cl['candidate']['load_window']['verified_min_edge']['first_V']<2.25<cl['candidate']['load_window']['verified_min_edge']['last_V']
    z=zipfile.ZipFile(io.BytesIO(raw));assert z.testzip() is None
    assert len([n for n in z.namelist() if n.endswith('.csv')])==8
    assert json.loads(z.read('report.json'))['run_id']==r['run_id']
    def source(label):
        files={name[len(label)+1:]:z.read(name).decode('utf8') for name in z.namelist() if name.startswith(label+'/')}
        g=graph(files)
        return {x['ref']:(magnitude(x['value'],'R'),tuple(x['nets'])) for x in g['parts']}
    a,b=source('original'),source('revised')
    assert set(a)==set(b)=={'R1','R2'} and all(a[k]==(10000,b[k][1]) and b[k][0]==1500 for k in a)
    (HERE/'直流分压带载_复验包.zip').write_bytes(raw)
    (HERE/'browser-proof.json').write_text(json.dumps({'run_id':r['run_id'],'port':port,'before_V':old,'after_V':new,'zip_files':z.namelist()},ensure_ascii=False,indent=2),encoding='utf8')
    print(r['run_id'],old,new,cl['candidate']['worst_idle_mA'])

