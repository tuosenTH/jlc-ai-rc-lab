"""Local browser exercise for live sessions, seeded optimization and optional real firmware."""
from pathlib import Path
import sys
from playwright.sync_api import sync_playwright


def run(base,out,scope=None,axf=None):
    out.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='msedge',headless=True)
        p=b.new_page(viewport=dict(width=1510,height=1060))
        p.set_default_timeout(30000)
        errors=[]
        p.on('pageerror',lambda ex:errors.append(str(ex)))
        p.goto(base+'/design?tab=experiments')
        def request(selector,url):
            with p.expect_response('**/design/'+url,timeout=80000) as resp:
                p.click(selector)
            data=resp.value.json()
            assert resp.value.ok,data.get('error')
            return data
        p.wait_for_selector('#testKey')
        p.select_option('#testKey','continuous')
        first=request('#advance','live')
        assert not first['done']
        p.wait_for_selector('#livePlot svg')
        second=request('#advance','live')
        assert second['done'] and second['replay_error_V']<1e-5
        p.wait_for_selector('#liveData .ok')
        p.locator('#testExtras').screenshot(path=out/'continue.png')
        for key in ['statistics','protocol','fault']:
            p.select_option('#testKey',key)
            response=request('#runTask','run')
            assert response['status']==('fail' if key=='statistics' else 'pass')
            p.wait_for_selector('#caseData svg')
            p.screenshot(path=out/(key+'.png'))
        if scope and axf:
            r=p.request.post(base+'/import-native-eprj2',data=scope.read_bytes())
            assert r.ok,r.status
            token=r.json()['project']
            p.goto(base+'/design?tab=experiments&project='+token)
            p.wait_for_selector('#testKey')
            p.select_option('#testKey','gd32/CHAIN1')
            p.set_input_files('#imageFile',str(axf))
            info=request('#inspectFirmware','firmware')
            assert info['format']=='AXF'
            result=request('#runTask','run')
            assert result['checks'][0]['status']=='pass' and result['checks'][-1]['status']=='fail'
            p.wait_for_selector('#testResult svg[aria-label="屏幕波形"]')
            p.screenshot(path=out/'gd32.png',full_page=True)
        assert not errors,errors
        b.close()
        print('交互、通信和统计检查已完成，原固件检查',bool(scope and axf))

if __name__=='__main__':
    run('http://127.0.0.1:'+sys.argv[1],Path(sys.argv[2]),*(Path(f) for f in sys.argv[3:]))
