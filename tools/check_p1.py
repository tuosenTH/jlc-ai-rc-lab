"""Run browser verification of the engineering fixtures against an active local preview."""
import json
from pathlib import Path
import sys
from playwright.sync_api import sync_playwright

out=Path(sys.argv[2])
out.mkdir(parents=True,exist_ok=True)
base='http://127.0.0.1:'+str(int(sys.argv[1]))
with sync_playwright() as pw:
    browser=pw.chromium.launch(channel='msedge',headless=True)
    page=browser.new_page(viewport={'width':1420,'height':1000})
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto(base+'/agent')
    page.wait_for_selector('#run:enabled',timeout=6000)
    examples=page.request.get(base+'/agent/fixtures').json()
    for mode in ['dynamic','multidrop','plane']:
        page.select_option('#source',mode)
        with page.expect_response('**/agent/run',timeout=15000) as resp:
            page.click('#run')
        r=resp.value.json()
        print(mode,resp.value.status,r.get('status'),r.get('error'),flush=True)
        assert r.get('status')=='completed' and not r['provider']['called']
        page.wait_for_selector('#run:enabled')
        assert page.locator('.conclusion').count()==(5 if mode=='dynamic' else 1),page.locator('#report').inner_text()[:240]
        if mode!='plane':
            for sel in page.get_by_label('查看仿真工况').all():sel.select_option('1')
            assert page.locator('svg polyline').count()
        if mode!='dynamic':
            assert page.locator('svg polygon' if mode=='plane' else 'svg circle').count()
        page.screenshot(path=out/(mode+'.png'),full_page=True)
        for title,suffix in [('离线报告 HTML','html'),('下载完整报告 JSON','json')]:
            with page.expect_download(timeout=5000) as saved:page.get_by_text(title).click()
            path=out/(mode+'.'+suffix)
            saved.value.save_as(path)
            if suffix=='html':
                offline=browser.new_page()
                offline.goto(path.resolve().as_uri())
                assert r['run_id'] in offline.locator('body').inner_text()
                assert offline.locator('article').count()==sum(len(c['cases']) for c in r['checks'])
                assert not offline.locator('script').count()
                offline.close()
            else:
                assert json.loads(path.read_text('utf8'))['run_id']==r['run_id']
        if mode=='dynamic':continue
        raw=page.request.get(base+'/agent/'+('plane-port' if mode=='plane' else 'multidrop')+'.epcb2').body()
        res=page.request.post(base+'/import-pcb',data=raw).json()
        work=browser.new_page()
        work.goto(base+'/agent?project='+res['project'])
        work.wait_for_selector('#run:enabled')
        work.select_option('#mode',mode)
        for k,v in examples[mode].items():
            el=work.locator('[data-field="'+k+'"]')
            if isinstance(v,bool):el.check()
            else:el.fill(json.dumps(v) if isinstance(v,(list,dict)) else str(v))
        with work.expect_response('**/agent/run',timeout=15000) as reply:work.click('#run')
        result=reply.value.json()
        assert result.get('status')=='completed',result.get('error')
        assert result['source_sha256']==res['source_sha256'] and result['demo'] is None
        assert result['checks'][0]['diagnosis']==r['checks'][0]['diagnosis']
        work.close()
    page.goto(base+'/')
    page.select_option('#demo','BJT-common-emitter')
    page.wait_for_selector('#agentEntry[href*="project="]')
    page.locator('#schematic [data-part="Q1"]').first.dispatch_event('dblclick')
    page.locator('#param-model-tr').fill('80n')
    with page.expect_response('**/editor/device-params') as changed:
        page.locator('dialog[open] button[type=submit]').click()
    assert changed.value.json()['fields']['tr']==8e-8
    assert not errors,errors
    browser.close()