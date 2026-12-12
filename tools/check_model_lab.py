"""UI test: missing project model -> Astra low evidence reader -> SPICE -> bind -> rectify."""
from pathlib import Path
import json,sys
from playwright.sync_api import sync_playwright
root=Path(__file__).resolve().parents[1]
with sync_playwright() as driver:
    browser=driver.chromium.launch(headless=True)
    p=browser.new_page(viewport={'width':1400,'height':950});p.set_default_timeout(20000)
    port=int(sys.argv[1]) if len(sys.argv)>1 else 8771
    p.goto(f'http://127.0.0.1:{port}/')
    p.locator('#demo').select_option('Datasheet-rectifier')
    with p.expect_popup() as popup:p.get_by_role('button',name='D1 · 查资料并生成候选模型').click()
    lab=popup.value;lab.set_default_timeout(180000)
    lab.wait_for_function("document.querySelector('#q').value==='C7428000'")
    lab.locator('#ai').check()
    with lab.expect_response('**/model-lab/build',timeout=180000) as reply:lab.locator('#build').click()
    r=reply.value.json()
    assert r.get('check',{}).get('passed'),r
    assert r['reader']['model']=='gpt-6.3-astra'
    lab.screenshot(path=root/'verification/商城模型生成.png',full_page=True)
    lab.locator('#bind').click();p.wait_for_function("!document.querySelector('#run').disabled")
    with p.expect_response('**/sweep') as response:p.locator('#run').click()
    sim=response.value.json();assert sim.get('analysis')=='tran',sim
    assert 1.6<max(row[2] for row in sim['samples'])<2
    print('BOUND',r['product']['mpn'],r['reader']['decision'],max(row[2] for row in sim['samples']))
    # Also run a conflicting source with and without PDF through the same web entry point.
    lab.locator('#ai').uncheck()
    lab.locator('#sample').select_option('C111205')
    with lab.expect_response('**/build') as a:lab.locator('#build').click()
    assert a.value.json()['spec']['conflict']
    lab.locator('#ai').check()
    lab.locator('#pdf').check()
    with lab.expect_response('**/build') as a:lab.locator('#build').click()
    q=a.value.json()
    assert q['check']['passed'] and .4<q['check']['actual']<.45,q
    assert q['reader']['pdf_reading']['model']=='gpt-6.3-astra'
    print('PDF HOLDOUT',q['check']['actual'])
    browser.close()
