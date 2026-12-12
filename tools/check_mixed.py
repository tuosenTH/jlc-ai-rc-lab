"""Exercise firmware, analog and coupled preview, including offline plots."""
import json,sys
from pathlib import Path
from playwright.sync_api import sync_playwright
base='http://127.0.0.1:'+str(int(sys.argv[1]))
out=Path(sys.argv[2]).resolve()
out.mkdir(parents=True,exist_ok=True)
with sync_playwright() as pw:
    browser=pw.chromium.launch(channel='msedge',headless=True)
    page=browser.new_page(viewport={'width':1440,'height':1020})
    page.set_default_timeout(12000)
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    def solve(name):
        with page.expect_response('**/agent/run',timeout=60000) as result:
            page.click('#run')
        r=result.value.json()
        assert r.get('status')=='completed',r.get('error')
        page.wait_for_selector('#run:enabled')
        assert not errors,errors
        assert page.locator('.conclusion').count()==1
        c=r['checks'][0]
        print(name,c['diagnosis'],flush=True)
        if c['kind'] in ('mcu','joint'):
            assert page.locator('svg[aria-label="GPIO 输出与 ADC0 反馈"] circle').count()==c['task']['metrics']['conversions']
        page.screenshot(path=out/(name+'.png'),full_page=True)
        with page.expect_download() as dl:page.get_by_text('离线报告 HTML').click()
        path=out/(name+'.html')
        dl.value.save_as(path)
        offline=browser.new_page()
        offline.goto(path.as_uri())
        assert r['run_id'] in offline.locator('body').inner_text()
        if c['kind'] in ('mcu','joint'):assert offline.locator('svg circle').count()>=c['task']['metrics']['conversions']
        offline.close()
        (out/(name+'.json')).write_text(json.dumps(r,ensure_ascii=False),'utf8')
        return c
    page.goto(base+'/agent?lab=joint')
    page.wait_for_selector('#run:enabled')
    assert page.input_value('#source')=='joint'
    a=solve('joint-22n')
    page.fill('[data-field=c_nf]','47')
    b=solve('joint-47n')
    assert b['task']['metrics']['gpio_transitions']<a['task']['metrics']['gpio_transitions']
    page.select_option('#source','mcu')
    solve('mcu')
    page.select_option('#source','chip')
    for part in ['TL072','LM393','INA226']:
        page.select_option('[data-field=model]',part)
        solve(part)
    page.set_viewport_size(dict(width=390,height=844))
    assert page.evaluate('document.documentElement.scrollWidth')<=390
    assert not errors,errors
    browser.close()
