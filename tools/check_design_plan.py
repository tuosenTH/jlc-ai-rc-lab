"""Question -> controlled trial -> overlay in Edge, with no online model required."""
from pathlib import Path
import sys
from playwright.sync_api import sync_playwright

def check(base,scope,out):
    out.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='msedge',headless=True)
        p=b.new_page(viewport=dict(width=1500,height=985))
        errors=[]
        p.on('pageerror',lambda e:errors.append(str(e)))
        p.set_default_timeout(60000)
        data=p.request.post(base+'/import-native-eprj2',data=scope.read_bytes()).json()
        p.goto(base+'/design?tab=experiments&project='+data['project'])
        p.fill('#goal','示波器为什么有波形却测不到频率？')
        p.click('#propose')
        p.wait_for_selector('#runAll')
        assert p.locator('.planStep').count()==3
        p.screenshot(path=out/'questions.png')
        p.click('#runAll')
        p.wait_for_selector('#compareRuns')
        p.wait_for_selector('#caseData svg')
        assert p.locator('#planState1').inner_text()=='未通过'
        assert p.locator('#planState2').inner_text()=='通过'
        p.click('#compareRuns')
        p.wait_for_selector('#overlay svg')
        overlay=p.locator('#comparison')
        assert 'amplitude_V' in overlay.inner_text()
        overlay.screenshot(path=out/'overlay.png')
        p.locator('#planList').screenshot(path=out/'steps.png')
        p.set_viewport_size(dict(width=390,height=845))
        overflow=p.evaluate('document.documentElement.scrollWidth-innerWidth')
        assert overflow<2,overflow
        assert not errors,errors
        print('三步计划、阴性与阳性工况、单项参数差异、手机宽度已核对')
        b.close()

if __name__=='__main__':
    check('http://127.0.0.1:'+sys.argv[1],Path(sys.argv[2]),Path(sys.argv[3]))
