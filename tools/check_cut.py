"""Schematic boundary, review approval on a synthetic local fixture, and evidence-linked overlay."""
from pathlib import Path
import sys
from playwright.sync_api import sync_playwright

def check(base,out):
    out.mkdir(exist_ok=True,parents=True)
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='msedge',headless=True)
        p=b.new_page(viewport=dict(width=1450,height=1000));p.set_default_timeout(25000)
        errors=[]
        p.on('pageerror',lambda e:errors.append(str(e)))
        p.goto(base+'/design')
        p.wait_for_selector('#evidence .ok')
        p.click('[data-path=replace]')
        p.fill('#substitute','C47018524')
        p.click('#replaceLocal')
        p.wait_for_selector('#signPanel')
        assert 'SS34' in p.locator('#evidence').inner_text()
        assert p.locator('#approve').is_disabled()
        p.check('#ack');p.click('#approve')
        p.click('#confirm button[value=ok]')
        p.wait_for_selector('#undo')
        p.click('[data-tab=experiments]')
        p.select_option('#testKey','cut')
        p.click('#checkCut')
        p.wait_for_selector('#cutAnalysis')
        p.select_option('#cutAnalysis','dc')
        p.fill('[data-condition=dc_stop]','2')
        p.click('#runTask')
        p.wait_for_selector('#experimentWave svg, #error:not([hidden])')
        assert p.is_hidden('#error'),p.locator('#error').inner_text()
        assert p.locator('#testResult .badge').first.inner_text()=='已测量'
        p.screenshot(path=out/'cut.png')
        p.click('[data-tab=review]')
        p.click('#undo')
        p.wait_for_selector('#currentModel:empty',state='attached')
        assert not errors,errors
        b.close()
        print('选区采用已审核 SS34 版本，直流运行、撤销与原始记录正常。')

if __name__=='__main__':
    check('http://127.0.0.1:'+sys.argv[1],Path(sys.argv[2]))
