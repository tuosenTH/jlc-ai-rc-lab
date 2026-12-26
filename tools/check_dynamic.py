"""Headless Chromium tests on localhost and a file URL. Uses a temporary profile."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright, expect

from check_static_coverage import local_server, download, ROOT
from designlab.dynamic_suite import catalog, DEFAULT, replay, render
from designlab.inventory import digest


def fit(page, width):
    page.set_viewport_size(dict(width=width,height=900))
    box=page.locator('#wave')
    if box.is_visible():
        rect=box.bounding_box()
        assert rect['x']>=0 and rect['x']+rect['width']<=width+1,rect
        assert rect['width']>width*.45,(rect,width)
    assert page.locator('body').evaluate('el=>el.scrollWidth<=window.innerWidth'),width


def flow(page, base, out, offline, shots=None):
    errors=[]
    page.on('pageerror',lambda exc:errors.append(str(exc)))
    page.goto(offline.resolve().as_uri())
    expect(page.locator('#run')).to_be_hidden()
    expect(page.locator('#wave')).to_be_visible()
    if shots:
        shots.mkdir(exist_ok=True,parents=True)
        page.screenshot(path=shots/'desktop.png')
    count=page.locator('.pick').count()
    for i in range(count):
        entry=page.locator('.pick').nth(i)
        entry.click()
        expect(page.locator('#title')).to_have_text(entry.locator('b').inner_text())
        for tab in ('events','proof','params','results'):
            page.locator('[data-pane="'+tab+'"]').click()
            expect(page.locator('#'+tab)).to_be_visible()
        if page.locator('#wave').is_visible():
            for n in range(page.locator('#case option').count()):
                page.locator('#case').select_option(index=n)
                page.locator('#signal').select_option(index=0)
                page.locator('#wave').click(position=dict(x=92,y=56))
                assert page.locator('#readout').inner_text().strip()
        assert not errors,(i,errors)
    page.locator('[data-id=startup]').click()
    expect(page.locator('#metrics')).to_contain_text('输入电流峰值')
    assert '175.2' in page.locator('#metrics').inner_text()
    for w in (1420,884,820,390,320):
        fit(page,w)
        if shots and w==390:
            page.evaluate('window.scrollTo(0,0)')
            page.screenshot(path=shots/'mobile.png')
    data=json.loads(download(page,page.locator('#save'),out/'test.json').read_text('utf8'))
    assert data['scenario_revision']==digest(data['replay']['scenario'])
    csv=download(page,page.locator('#csv'),out/'test.csv').read_text('utf-8-sig')
    assert len(csv.splitlines())==len(data['cases'][0]['waveform']['rows'])+1
    assert 'input_A' in csv.splitlines()[0]
    page.locator('#coverage summary').click()
    expect(page.locator('#counts')).to_contain_text('已求解')
    fit(page,1280)
    response=page.goto(base+'/dynamic#startup')
    assert response.ok,(response.status,response.text()[:100])
    expect(page.locator('#run')).to_be_visible()
    page.locator('#run').click()
    expect(page.locator('#notice')).to_contain_text('已按当前条件复算',timeout=35000)
    expect(page.locator('#metrics')).to_contain_text('175.2')
    page.locator('[data-pane=params]').click()
    editor=page.locator('#inputs')
    sc=json.loads(editor.input_value())
    sc['rails'][0]['cap_F']/=2
    editor.fill(json.dumps(sc))
    page.locator('#apply').click()
    expect(page.locator('#title')).to_contain_text('修改后',timeout=35000)
    newdata=json.loads(download(page,page.locator('#save'),out/'new.json').read_text('utf8'))
    assert newdata['scenario_revision']==digest(sc) and newdata['peak_input_current']<data['peak_input_current']
    page.locator('[data-pane=params]').click()
    sc['revision']='stale'
    editor.fill(json.dumps(sc))
    page.locator('#apply').click()
    expect(page.locator('#notice')).to_contain_text('原理图版本不符',timeout=35000)
    page.locator('[data-id=current]').click()
    page.locator('#run').click()
    expect(page.locator('#results')).to_contain_text('合成数据',timeout=35000)
    expect(page.locator('#metrics')).to_contain_text('留出 RMSE')
    page.locator('[data-pane=params]').click()
    inp=page.locator('#uploads input').first
    test=out/'synthetic.csv'
    test.write_text('time_s,channel,current_A,state\n0,A,0.1,a\n','utf8')
    inp.set_input_files(test)
    expect(page.locator('#notice')).to_contain_text('参数已修改')
    record=json.loads(editor.input_value())['calibration']['records'][0]
    assert record['metadata']['source']==test.name and not record['metadata']['kind']
    assert not errors,errors
    print('Chromium OK, offline reports',count,'widths 1420/884/820/390/320, local recalc, stale rejection, file input and downloads')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--offline',type=Path)
    parser.add_argument('--screenshots',action='store_true')
    args=parser.parse_args()
    os.chdir(ROOT)
    with TemporaryDirectory() as tmp,local_server() as base,sync_playwright() as driver:
        out=Path(tmp)
        offline=args.offline or DEFAULT/'reports'/'index.html'
        if not args.offline and not offline.is_file():
            specs=[s for s in catalog() if s['id'] in ('startup','thermal','usb','rf','current')]
            offline=out/'index.html'
            offline.write_text(render(specs,[replay(s) for s in specs]),'utf8')
        browser=driver.chromium.launch(headless=True)
        page=browser.new_context(viewport=dict(width=1420,height=900)).new_page()
        page.set_default_timeout(8000)
        try:
            flow(page,base,out,offline,ROOT/'output'/'playwright' if args.screenshots else None)
        except Exception:
            print(page.locator('body').inner_text()[:1200])
            raise
        finally:
            browser.close()


if __name__=='__main__':
    main()
