"""Browser regression for the public LDO fixture and offline reports."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright


def obtain(page, selector, path):
    with page.expect_download() as pending:
        page.locator(selector).click()
    pending.value.save_as(path)


def fits(page, selector):
    for width in (1420, 1024, 768, 390, 320):
        page.set_viewport_size(dict(width=width,height=900))
        widths = page.locator(selector).evaluate_all(
            '(els)=>els.map(x=>[x.className,x.scrollWidth-x.clientWidth])')
        assert widths and all(delta<=1 for _,delta in widths), (width,widths)
    page.set_viewport_size(dict(width=1420,height=900))


def check_curves(page, folder):
    for idx, drop, amps in [(2,260,'0.2'),(0,13,'0.01'),(1,130,'0.1')]:
        button = page.locator(f'[data-cross="{idx}"]')
        button.click()
        expect(button).to_have_attribute('aria-pressed','true')
        expect(page.locator('.ldoCheck')).to_contain_text(f'{drop} mV')
        expect(page.locator('[data-vin-chart] .ldoKnown')).to_have_count(1)
        obtain(page,'[data-cross-deck]',folder/'cross.cir')
        assert f'Iload output 0 {amps}\n' in (folder/'cross.cir').read_text('ascii')
    page.locator('[data-load="38"]').click()
    expect(page.locator('[data-sweep-chart] output')).to_contain_text('3.14 V')


def check(browser, port, folder):
    root = f'http://127.0.0.1:{port}'
    errors, unexpected = [], []
    page = browser.new_page()
    page.on('pageerror',lambda exc: errors.append(str(exc)))
    page.on('request',lambda req: unexpected.append(req.url) if not req.url.startswith(root+'/') else None)
    page.goto(root+'/design?tab=static&example=regulation')
    expect(page.locator('.ldoStats')).to_contain_text('5 / 6',timeout=20000)
    expect(page.locator('.ldoDialog')).to_have_count(1)
    expect(page.locator('[data-reg-row="1"]')).to_contain_text('稳压拐点')
    expect(page.locator('[data-reg-row="2"]')).to_contain_text('3.24512 V')
    page.locator('[data-select="5"]').click()
    expect(page.locator('.ldoCase')).to_contain_text('未外推')
    fits(page,'.ldoDialog,.ldoDialog .meterBody,.ldoDialog .meterActions')
    page.locator('[data-ldo-column]').select_option('max')
    expect(page.locator('[data-reg-row="2"]')).to_contain_text('3.20343 V')
    obtain(page,'[data-ldo-report]',folder/'compare.html')
    page.locator('[data-ldo-meter]').click()
    expect(page.locator('[data-reading-id]')).to_have_count(36)
    expect(page.locator('[data-probe-map="0"]')).to_contain_text('U1.3')
    expect(page.locator('[data-meter-hint]')).to_contain_text('最大值列')
    page.locator('[data-probe-map="2"]').click()
    expect(page.locator('#meterMapTitle')).to_be_visible()
    page.locator('[data-map-close]').click()
    page.locator('[data-meter-origin]').select_option('exercise')
    row = page.locator('[data-reading-id]').nth(1)
    row.locator('[data-value="reading"]').fill('3301 mV')
    row.locator('[data-value="absolute"]').fill('2 mV')
    page.locator('[data-meter-calc]').click()
    expect(row.locator('[data-reading-out]')).to_contain_text('偏差在限内')
    obtain(page,'[data-meter-json]',folder/'reading.json')
    r=json.loads((folder/'reading.json').read_text('utf-8-sig'))
    assert r['counts']['no_model']==6 and r['counts']['inside']==1 and r['origin']=='exercise'
    page.on('dialog',lambda dialog: dialog.accept())
    page.locator('[data-meter-close]').click()
    page.locator('[data-ldo-mode]').select_option('bench')
    expect(page.locator('.ldoPlot')).to_have_count(2)
    page.locator('[data-ldo-vin]').fill('')
    expect(page.locator('[data-ldo-report]')).to_be_disabled()
    page.locator('[data-ldo-vin]').fill('3.4')
    page.locator('[data-ldo-go]').click()
    expect(page.locator('.ldoPlot')).to_have_count(2)
    fits(page,'.ldoDialog,.ldoDialog .meterBody,.ldoDialog .meterActions')
    check_curves(page,folder)
    obtain(page,'[data-ldo-report]',folder/'bench.html')
    page.reload()
    expect(page.locator('.ldoStats')).to_contain_text('5 / 6',timeout=20000)
    expect(page.locator('.ldoDialog')).to_have_count(1)
    page.close()
    offline=browser.new_page(offline=True)
    offline.on('pageerror',lambda exc: errors.append(str(exc)))
    offline.on('request',lambda req: unexpected.append(req.url) if not req.url.startswith('file:') else None)
    offline.goto((folder/'compare.html').as_uri())
    expect(offline.locator('[data-jump]')).to_have_count(6)
    expect(offline.locator('[data-jump="5"]')).to_contain_text('未比较')
    offline.locator('[data-jump="3"]').click()
    offline.locator('[data-tab="1"]').click()
    expect(offline.locator('[data-select="3"]')).to_have_attribute('aria-pressed','true')
    expect(offline.locator('.ldoCase')).to_contain_text('3.1092077')
    obtain(offline,'[data-model-deck]',folder/'copy.cir')
    assert 'Breg' in (folder/'copy.cir').read_text('ascii')
    fits(offline,'html,.ldoArchive,.ldoCompare')
    offline.goto((folder/'bench.html').as_uri())
    expect(offline.locator('.ldoPlot')).to_have_count(2)
    check_curves(offline,folder)
    fits(offline,'html,.ldoArchive,.ldoBench')
    offline.close()
    assert not errors and not unexpected, (errors,unexpected)
    print('LDO demo, cached matrix, probes, reading, exports and offline comparison passed.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('port',type=int)
    with TemporaryDirectory() as temp, sync_playwright() as p:
        browser=p.chromium.launch()
        try:
            check(browser,parser.parse_args().port,Path(temp))
        finally:
            browser.close()
