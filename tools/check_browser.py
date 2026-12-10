"""Optional Playwright acceptance test; run locally while server.py is listening."""
import base64
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

root=Path(__file__).resolve().parents[1]
with sync_playwright() as driver:
    browser=driver.chromium.launch(headless=True)
    page=browser.new_page(viewport={'width':1280,'height':900})
    page.set_default_timeout(8000)
    errors=[]
    page.on('pageerror',lambda exc:errors.append(str(exc)))
    page.goto('http://127.0.0.1:8767')
    encoded=base64.b64encode((root/'examples/RC-lowpass.eprj').read_bytes()).decode()
    page.evaluate("""b64=>{
      const transfer=new DataTransfer();
      transfer.items.add(new File([Uint8Array.from(atob(b64),c=>c.charCodeAt(0))],'RC-lowpass.eprj'));
      document.dispatchEvent(new DragEvent('drop',{dataTransfer:transfer,bubbles:true,cancelable:true}));
    }""",encoded)
    page.wait_for_function("document.querySelector('#title').textContent.includes('lowpass')")
    point=page.locator('#schematic .wire').first.evaluate("""n=>{
      const p=n.getPointAtLength(n.getTotalLength()/2).matrixTransform(n.getScreenCTM());
      return [p.x,p.y];
    }""")
    page.mouse.click(*point)
    assert page.locator('#output').input_value()=='IN'
    page.locator('#output').select_option('OUT')
    for cap,expected in [('100nF',1591.55),('200nF',795.77)]:
        page.locator('#values input').nth(1).fill(cap)
        with page.expect_response('**/sweep') as response:
            page.locator('#run').click()
        result=response.value.json()
        assert len(result['samples'])==401 and abs(result['cutoff']-expected)<.2
        saved=json.loads((root/'runs'/(result['run_id']+'.json')).read_text('utf8'))
        assert saved['result']['cutoff']==result['cutoff']
        page.wait_for_function("document.querySelector('#result').textContent.includes('Hz')")
        print(cap,result['cutoff'])
    assert page.locator('#legend span').count()==2
    page.screenshot(path=root/'verification/浏览器验收.png')
    page.locator('#values input').first.fill('invalid')
    page.locator('#run').click()
    page.wait_for_function("document.querySelector('#result').textContent.includes('失败')")
    assert page.locator('#legend span').count()==0
    page.locator('#values input').first.fill('1k')
    page.locator('#run').click()
    page.wait_for_function("document.querySelector('#result').textContent.includes('Hz')")
    page.locator('#demo').select_option('RC-highpass')
    page.wait_for_function("document.querySelector('#title').textContent.includes('highpass')")
    page.locator('#run').click()
    page.wait_for_function("document.querySelector('#result').textContent.includes('未检出')")
    assert not errors
    browser.close()
