"""Browser regression. Own synthetic demonstration, isolated server model directory recommended."""
from pathlib import Path
import sys
from playwright.sync_api import sync_playwright


def check(base,out):
    out.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        page=browser.new_page(viewport={'width':1500,'height':1040})
        page.set_default_timeout(15000)
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.goto(base+'/design')
        page.wait_for_selector('#params [data-param=vf]')
        page.wait_for_selector('#pins select')
        page.wait_for_selector('#evidence .ok')
        def perform(button,action):
            with page.expect_response('**/design/'+action,timeout=40000) as resp:
                page.locator(button).click()
            result=resp.value.json()
            assert resp.value.ok,result.get('error')
            return result
        first=perform('#preview','preview')
        assert first['status']=='awaiting_review',first['draft']['blocked']
        page.wait_for_selector('#trialWave svg')
        page.screenshot(path=out/'preview.png',full_page=True)
        page.check('#ack')
        page.fill('[data-param=rs]','0.15')
        assert page.is_hidden('#signPanel')
        second=perform('#preview','preview')
        assert first['version']!=second['version']
        assert not page.is_checked('#ack')
        page.check('#ack')
        page.click('#approve')
        approved=perform('#confirm button[value=ok]','decide')
        assert not approved['bound']['issues']
        project=approved['bound']['project']
        for mode in ('dc','tran'):
            resp=page.request.post(base+'/sweep',data=dict(project=project,analysis=mode,input='IN',
                         output='OUT',ground='GND',dc_start=0,dc_stop=2,amplitude=2,hz=1000))
            data=resp.json()
            assert resp.ok and len(data['samples'])>20,data.get('error')
            print(mode,len(data['samples']),max(r[2] for r in data['samples']),flush=True)
        page.wait_for_selector('#undo')
        restored=perform('#undo','undo')
        assert restored['bound']['issues'] and not restored['context']['bindings']
        page.click('[data-path=upload]')
        page.fill('#sourceText','B0520W\n正向压降 0.35 V\n正向电流 200 mA')
        payload=perform('#extract','upload')
        assert payload['params']==dict(vf=.35,current=.2),payload
        page.wait_for_selector('#pins select')
        third=perform('#preview','preview')
        assert third['draft']['params']['vf']==.35
        perform('#reject','decide')
        page.click('[data-path=replace]')
        page.fill('#substitute','C47018524')
        perform('#replaceLocal','prepare')
        page.wait_for_selector('#replaceResults .choice')
        fourth=perform('#preview','preview')
        assert fourth['draft']['replacement']=='SS34'
        perform('#defer','decide')
        page.click('[data-tab=history]')
        page.wait_for_selector('#history button[data-read]')
        page.screenshot(path=out/'history.png',full_page=True)
        page.set_viewport_size(dict(width=390,height=860))
        page.click('[data-tab=review]')
        overflow=page.evaluate('document.documentElement.scrollWidth-innerWidth')
        page.screenshot(path=out/'mobile.png',full_page=True)
        assert overflow<=1,overflow
        assert not errors,errors
        browser.close()
        print('设计验证浏览器检查通过',flush=True)


if __name__=='__main__':
    check('http://127.0.0.1:'+str(int(sys.argv[1])),Path(sys.argv[2]))
