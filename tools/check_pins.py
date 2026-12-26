"""Headless smoke and replay. External AI is only used with --live and a public TI PDF."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright, expect
from check_static_coverage import local_server, ROOT, download


def verify(page,base,folder):
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto(base+'/pins')
    el=lambda key:page.locator('#'+key)
    expect(el('summary')).to_contain_text('4.987562')
    for width in (320,390,820,1440):
        page.set_viewport_size({'width':width,'height':980})
        assert page.locator('body').evaluate('e=>e.scrollWidth<=innerWidth+1'),width
    page.screenshot(path=str(folder/'screen.png'))
    page.get_by_label('OE#',exact=True).fill('5')
    el('run').click()
    expect(el('summary')).to_contain_text('2.5 V')
    record=download(page,el('save'),folder/'replay.json')
    el('examples').select_option('bus')
    expect(page.locator('.card')).to_have_count(8)
    el('examples').select_option('switch')
    expect(el('summary')).to_contain_text('4.989622')
    el('examples').select_option('gpio')
    expect(el('summary')).to_contain_text('3.296703')
    el('chip').locator('select').select_option(label='开漏释放')
    el('run').click()
    expect(el('summary')).to_contain_text('0 V')
    el('record').set_input_files(str(record))
    expect(el('summary')).to_contain_text('2.5 V')
    el('generate').locator('summary').first.click()
    el('text').fill('TEST VCC 1 GND 2')
    el('preview').click()
    expect(el('excerpt')).to_contain_text('TEST')
    page.goto(base+'/design?tab=static&example=coverage&view=coverage')
    expect(el('pinLab')).to_have_attribute('href',__import__('re').compile('/pins#project=.+'))
    expect(page.locator('.cvPanel')).to_be_visible()
    with page.expect_popup() as opened:
        el('pinLab').click()
    page=opened.value
    page.on('pageerror',lambda e:errors.append(str(e)))
    expect(el('useStatic')).to_be_checked()
    expect(el('parts')).to_contain_text('TPS22918')
    expect(el('name')).to_contain_text('TPS22918')
    expect(page.get_by_label('5V',exact=True)).to_have_value('5')
    el('run').click()
    expect(el('summary')).to_contain_text('5 V')
    assert not errors,errors
    print('PASS: demo, modes, replay, layout, preview, schematic',flush=True)
    if '--live' in sys.argv:
        page.goto(base+'/pins')
        expect(el('summary')).to_contain_text('4.987562')
        el('generate').locator('summary').first.click()
        el('mpn').fill('TPS22918')
        el('pdf').set_input_files(str(ROOT/'work/completion28/tps22918.pdf'))
        el('pages').fill('1,3,4,5')
        el('preview').click()
        expect(el('excerpt')).to_contain_text('TPS22918')
        el('read').click()
        expect(el('read')).to_be_enabled(timeout=115000)
        assert el('draft').is_visible(),el('msg').text_content()
        print(el('model').input_value()[:680])
        el('bench').click()
        expect(el('name')).to_contain_text('TPS22918')
        page.get_by_label('3 · ON',exact=True).fill('3.3')
        el('run').click()
        expect(el('summary')).to_contain_text('5 V')
        el('plus').click()
        page.get_by_label('电阻 1 阻值').fill('25')
        el('run').click()
        expect(el('summary')).to_contain_text('4.989622')
        print(el('summary').inner_text())
        download(page,el('save'),folder/'live_switch.json')
        assert not errors,errors


if __name__=='__main__':
    with local_server() as base,sync_playwright() as driver,TemporaryDirectory() as tmp:
        folder=ROOT/'work/pin-check' if '--keep' in sys.argv else Path(tmp)
        folder.mkdir(exist_ok=True)
        browser=driver.chromium.launch(headless=True)
        page=browser.new_page()
        page.set_default_timeout(9000)
        expect.set_options(timeout=9000)
        try:
            verify(page,base,folder)
        except Exception:
            print(page.locator('body').inner_text()[:800])
            raise
        finally:
            browser.close()
