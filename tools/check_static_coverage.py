"""Local UI and offline export checks with Chromium. Creates only an ephemeral browser profile."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


@contextmanager
def local_server():
    from launch_studies import bind,identity
    server,port=bind(0,identity())
    worker=Thread(target=server.serve_forever,daemon=True)
    worker.start()
    try:
        yield f'http://127.0.0.1:{port}'
    finally:
        server.shutdown()
        server.server_close()
        worker.join(5)


def download(page,button,path):
    with page.expect_download() as event:
        button.click()
    event.value.save_as(path)
    return path


def fit(page,box):
    for width in [1420,820,390,320]:
        page.set_viewport_size(dict(width=width,height=880))
        box.scroll_into_view_if_needed()
        rect=box.bounding_box()
        assert rect['x']>=-1 and rect['x']+rect['width']<=width+1,(width,rect)
        bad=box.evaluate("""root=>[root,...root.querySelectorAll('.cvBody,.cvMetrics,.cvTools,.cvPersonal,.cvFields')].
          filter(x=>x.clientWidth&&x.scrollWidth>x.clientWidth+2).map(x=>[x.className,x.scrollWidth,x.clientWidth])""")
        assert not bad,(width,bad)
    page.set_viewport_size(dict(width=1420,height=950))


def demo_flow(page,base,folder):
    import fitz
    page.goto(base+'/design?tab=static&example=coverage&view=coverage')
    box=page.locator('.cvPanel')
    box.wait_for(timeout=20000)
    expect(box).to_contain_text('40.0%')
    expect(box.locator('[data-fill]')).to_be_enabled()
    box.locator('[data-filter]').select_option('control')
    expect(box.locator('.cvItem')).to_have_count(2)
    box.locator('[data-search]').fill('SHDN')
    expect(box).to_contain_text('控制脚或参考端电压未知')
    box.locator('[data-search]').fill('U2')
    expect(box).to_contain_text('高电平')
    expect(box).to_contain_text('R1')
    box.locator('[data-filter]').select_option('all')
    box.locator('[data-search]').fill('')
    page.on('dialog',lambda d:d.accept())
    box.locator('[data-fill]').click()
    expect(box).to_contain_text('60.0%')
    expect(box.locator('[data-delta]')).to_contain_text('+0.33 mA')
    box.locator('[data-undo]').click()
    expect(box).to_contain_text('40.0%')
    box.locator('[data-search]').fill('U2')
    row=box.locator('.cvItem').filter(has_text='TPS22918DBVR')
    row.locator('summary').filter(has_text='本地手册候选').click()
    expect(row).to_contain_text('控制脚与手册测试条件不符')
    row.locator('[data-adopt="0"]').click()
    expect(box.locator('[data-delta]')).to_contain_text('+0.0087 mA')
    box.locator('[data-undo]').click()
    expect(box).to_contain_text('40.0%')
    box.locator('[data-fill]').click()
    expect(box).to_contain_text('60.0%')
    expect(box.locator('[data-fill]')).to_be_disabled()
    box.locator('[data-search]').fill('U3')
    box.locator('.cvPersonal>summary').click()
    box.locator('.cvPersonal details>summary').click()
    with fitz.open() as pdf:
        p=pdf.new_page()
        p.insert_text((60,60),'DEMO-LOAD')
        p.insert_text((60,95),'IQ Quiescent current 190 uA')
        p.insert_text((60,115),'Supply current IOUT = 0 A')
        file=folder/'sample.pdf'
        pdf.save(file)
    box.locator('[data-pdf]').set_input_files(file)
    box.locator('[data-hit]').first.click()
    expect(box.locator('[name="token"]')).to_have_value('190 uA')
    expect(box.locator('[name="page"]')).to_have_value('1')
    expect(box.locator('[name="mode"]')).to_have_value('idle')
    box.locator('[name="condition"]').fill('演示数据 <test> · 3.3 V')
    box.locator('[name="test_V"]').fill('3.3')
    fit(page,box)
    box.locator('[data-create]').click()
    expect(box).to_contain_text('80.0%')
    expect(box.locator('[data-delta]')).to_contain_text('+0.19 mA')
    fit(page,box)
    expect(box).to_contain_text('个人 · 手册录入')
    expect(box).to_contain_text('0.19 mA')
    page.reload()
    expect(box).to_contain_text('80.0%')
    box.locator('[data-filter]').select_option('record')
    box.locator('.cvPersonal>summary').click()
    file=download(page,box.locator('[data-export]'),folder/'load.json')
    saved=json.loads(file.read_text('utf8'))
    assert saved['token']=='190 uA' and len(saved['pdf_sha256'])==64
    box.locator('[data-remove]').click()
    expect(box.locator('[data-reuse]')).to_be_disabled()
    box.locator('[data-import]').set_input_files(file)
    expect(box.locator('[data-reuse]')).to_be_enabled()
    box.locator('[data-reuse]').click()
    expect(box.locator('[data-search]')).to_have_value('U3')
    data=json.loads(download(page,box.locator('[data-json]'),folder/'report.json').read_text('utf8'))
    assert data['counts']['applied']==2
    rail=next(v for v in data['rails'] if v['net']=='3V3')
    assert abs(rail['mA']-.52)<1e-8,rail
    html=download(page,box.locator('[data-offline]'),folder/'report.html')
    offline=page.context.new_page()
    try:
        page.context.set_offline(True)
        offline.goto(html.as_uri())
        expect(offline.locator('body')).to_contain_text('80.0%')
        assert offline.locator('test').count()==0
        expect(offline.locator('body')).to_contain_text('演示数据 <test>')
        for width in [1280,390,320]:
            offline.set_viewport_size(dict(width=width,height=860))
            offline.locator('details').evaluate_all('(xs)=>xs.forEach(x=>x.open=true)')
            assert offline.evaluate('document.body.scrollWidth')<=width
    finally:
        page.context.set_offline(False)
        offline.close()
    box.locator('[data-locate]').click()
    field=page.locator('[data-dcid="U3"] [data-field="load_mA"]')
    field.fill('1.5')
    expect(box).to_have_count(0)
    page.locator('#dcCoverage').click()
    expect(box).to_contain_text('估算 · 手填')
    corrupt=json.loads(json.dumps(data))
    corrupt['scenario']['sources'][0]['volts']=.9
    badfile=folder/'changed.json'
    badfile.write_text(json.dumps(corrupt),'utf8')
    box.locator('[data-replay-file]').set_input_files(badfile)
    expect(box.locator('[data-replay-status]')).to_contain_text('未载入')
    expect(box).to_contain_text('估算 · 手填')
    data['rails'].clear()
    data['rows'].clear()
    goodfile=folder/'inputs.json'
    goodfile.write_text(json.dumps(data),'utf8')
    box.locator('[data-replay-file]').set_input_files(goodfile)
    expect(box).to_contain_text('个人 · 手册录入')
    expect(box.locator('[data-delta]')).to_contain_text('0.52 mA')
    box.locator('[data-undo]').click()
    expect(box).to_contain_text('估算 · 手填')
    expect(box.locator('[data-delta]')).to_have_count(0)
    box.locator('[data-mode]').select_option('sleep')
    expect(box.locator('[data-mode]')).to_have_value('sleep')
    box.locator('[data-close]').click()
    expect(box).to_have_count(0)
    print('OK: coverage, manual and batch adoption, before/after, PDF, records, offline, replay, rollback and narrow layouts')


def main():
    os.chdir(ROOT)
    with TemporaryDirectory() as tmp,local_server() as base,sync_playwright() as driver:
        browser=driver.chromium.launch(headless=True)
        page=browser.new_context(viewport=dict(width=1420,height=950)).new_page()
        page.set_default_timeout(12000)
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        try:
            demo_flow(page,base,Path(tmp))
            assert not errors,errors
        except Exception:
            print('browser errors:',errors)
            print('last view:',page.locator('body').inner_text()[:1350])
            raise
        finally:
            browser.close()


if __name__=='__main__':
    main()
