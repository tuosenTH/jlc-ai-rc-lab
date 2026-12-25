"""Run the multi-rail demo against a local server, then open its downloads offline."""
import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from check_ldo import fits, obtain

PANELS = '.pnPanel,.pnInner,.pnHeader,.pnBottom,.pnSummary,.pnGrid,.pnRail,.pnFocus,.pnStage,.pnSettings,.pnScanFields:not([hidden])'


def put_record(page, path, data, selector='[data-pn-file]'):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf8')
    page.locator(selector).set_input_files(path)


def verify_sheet(page, folder):
    page.locator('[data-pn-meter]').click()
    expect(page.locator('[data-reading-id]')).to_have_count(117)
    expect(page.locator('[data-meter-side]')).to_have_value('network')
    obtain(page,'[data-meter-template]',folder/'blank.csv')
    with (folder/'blank.csv').open(encoding='utf-8-sig',newline='') as stream:
        lines=list(csv.reader(stream))
    assert len(lines)==118 and all(not any(row[-4:]) for row in lines[1:])
    page.locator('[data-probe-map]').first.click()
    expect(page.locator('dialog.meterMap')).to_be_visible()
    page.locator('[data-map-close]').click()
    page.locator('[data-meter-origin]').select_option('exercise')
    page.locator('[data-meter-loop-limit]').fill('5 mV')
    for i,value in {0:'3.1 V',1:'3.0 V',3:'3.25 V',4:'150 mV',5:'260 mV'}.items():
        page.locator('[data-value="reading"]').nth(i).fill(value)
    page.locator('[data-meter-calc]').click()
    expect(page.locator('[data-meter-loops] summary')).to_contain_text('已填齐 2 / 26')
    expect(page.locator('[data-meter-loops] summary')).to_contain_text('超限 1')
    page.locator('[data-meter-case-select]').select_option('1')
    expect(page.locator('[data-meter-loops] summary')).to_contain_text('已填齐 0 / 2')
    fits(page,'.meterDialog,.meterBody,.pnLoopInput,.pnMeterCase')
    obtain(page,'[data-meter-loop-download]',folder/'loops.csv')
    with (folder/'loops.csv').open(encoding='utf-8-sig',newline='') as stream:
        lines=list(csv.reader(stream))
    assert len(lines)==27 and lines[1][9]=='0.0' and lines[2][9]=='-0.01'
    obtain(page,'[data-meter-json]',folder/'measured.json')
    record=json.loads((folder/'measured.json').read_text('utf8'))
    assert record['context']['scan']['points']==13 and record['loops']['counts']['outside']==1
    record['rows'][0]['model']=999
    record['loops']['rows'][0]['residual_V']=999
    put_record(page,folder/'copy.json',record,'[data-meter-file]')
    expect(page.locator('[data-meter-progress]')).to_contain_text('所有仿真值和判读均已重新生成')
    obtain(page,'[data-meter-json]',folder/'recovered.json')
    saved=json.loads((folder/'recovered.json').read_text('utf8'))
    assert saved['rows'][0]['model']!=999 and saved['loops']['rows'][0]['residual_V']==0
    page.locator('[data-meter-close]').click()


def verify_grid(page, folder):
    expect(page.locator('[data-pn-case]')).to_have_count(13)
    expect(page.locator('.pnGrid')).to_contain_text('3.45 V 至 3.8 V')
    expect(page.locator('[data-pn-sample="4"][data-pn-node="0"]')).to_have_class('pnSample pn-inside')
    page.locator('[data-pn-sample="4"][data-pn-node="1"]').click()
    expect(page.locator('.pnStage h3')).to_contain_text('U2 · AUDIO')
    expect(page.locator('.pnStage')).to_contain_text('3.13781 V')
    if page.url.startswith('file:'):
        expect(page.locator('[data-pn-case-meter]')).to_have_count(0)
    else:
        page.locator('[data-pn-case-meter]').click()
        expect(page.locator('[data-meter-case-select]')).to_have_value('4')
        expect(page.locator('[data-reading-id]:visible')).to_have_count(9)
        expect(page.locator('[data-meter-loops] summary')).to_contain_text('已填齐 0 / 2')
        expect(page.locator('[data-meter-foot]')).to_contain_text('9 / 117')
        page.locator('[data-meter-case-select]').select_option('')
        expect(page.locator('[data-reading-id]:visible')).to_have_count(117)
        expect(page.locator('[data-meter-loops] summary')).to_contain_text('已填齐 0 / 26')
        page.locator('[data-meter-close]').click()
    page.locator('.pnExtras summary').last.click()
    obtain(page,'[data-pn-deck]',folder/'network.cir')
    deck=(folder/'network.cir').read_text('ascii')
    assert deck.count('Breg')==2 and deck.count('Bfeed')==2
    obtain(page,'[data-pn-csv]',folder/'network.csv')
    with (folder/'network.csv').open(encoding='utf-8-sig',newline='') as stream:
        rows=list(csv.DictReader(stream))
    assert len(rows)==39 and all(None not in row and None not in row.values() for row in rows)
    assert len([r for r in rows if r['扫描 V']=='3.4' and r['已设项检查']=='越界'])==3
    fits(page,PANELS)


def check(browser,port,folder):
    errors,external=[],[]
    root='http://127.0.0.1:'+str(port)
    page=browser.new_page(viewport=dict(width=1420,height=900))
    page.on('pageerror',lambda exc: errors.append(str(exc)))
    page.on('request',lambda req: external.append(req.url) if not req.url.startswith((root+'/', 'blob:')) else None)
    page.goto(root+'/design?tab=static&example=network')
    expect(page.locator('[data-pn-case]')).to_have_count(5,timeout=20000)
    expect(page.locator('.pnSummary')).to_contain_text('4 / 5')
    page.locator('[data-pn-jump][data-key="current_mA"]').click()
    expect(page.locator('.pnStage')).to_contain_text('BAT')
    page.locator('[data-pn-case="4"]').click()
    expect(page.locator('.pnBlocked')).to_contain_text('U2')
    expect(page.locator('[data-pn-deck]')).to_have_count(0)
    page.locator('[data-pn-case-meter]').click()
    expect(page.locator('[data-meter-case-select]')).to_have_value('4')
    expect(page.locator('[data-reading-id]:visible')).to_have_count(9)
    expect(page.locator('[data-reading-id]:visible').first).to_contain_text('轻载超出手册')
    page.locator('[data-meter-close]').click()
    obtain(page,'[data-pn-csv]',folder/'unsolved.csv')
    with (folder/'unsolved.csv').open(encoding='utf-8-sig',newline='') as stream:
        rows=list(csv.DictReader(stream))
    assert len(rows)==13 and '未外推' in rows[-1]['状态或停算原因'] and not rows[-1]['复算 V']
    page.locator('[data-pn-model="1"]').select_option('max')
    expect(page.locator('[data-pn-json]')).to_be_disabled()
    expect(page.locator('[data-pn-case]')).to_have_count(0)
    page.locator('[data-pn-run]').click()
    expect(page.locator('[data-pn-case]')).to_have_count(5)
    page.locator('[data-pn-model="1"]').select_option('typ')
    page.locator('[data-pn-toggle]').check()
    page.locator('[data-pn-low]').fill('3.2')
    page.locator('[data-pn-high]').fill('3.8')
    page.locator('[data-pn-points]').fill('17')
    page.locator('[data-pn-run]').click()
    expect(page.locator('[data-pn-error]')).to_be_visible()
    page.locator('[data-pn-points]').fill('13')
    page.locator('[data-pn-run]').click()
    verify_grid(page,folder)
    obtain(page,'[data-pn-json]',folder/'network.json')
    r=json.loads((folder/'network.json').read_text('utf8'))
    assert r['grid']['counts']['inside']==8
    obtain(page,'[data-pn-html]',folder/'network.html')
    verify_sheet(page,folder)
    page.locator('[data-pn-toggle]').uncheck()
    page.locator('[data-pn-model="1"]').select_option('')
    page.locator('[data-pn-run]').click()
    expect(page.locator('.pnCaveat')).to_contain_text('保留原边界')
    changed=json.loads(json.dumps(r))
    changed['cases'][0]['point']['volts']['AUDIO']=999
    changed['grid']['samples'][0]['status']='inside'
    put_record(page,folder/'tampered.json',changed)
    expect(page.locator('[data-pn-case]')).to_have_count(13)
    expect(page.locator('[data-pn-toggle]')).to_be_checked()
    expect(page.locator('[data-pn-model="1"]')).to_have_value('typ')
    obtain(page,'[data-pn-json]',folder/'fresh.json')
    fresh=json.loads((folder/'fresh.json').read_text('utf8'))
    assert fresh['grid']==r['grid'] and fresh['cases'][0]['point']['volts']==r['cases'][0]['point']['volts']
    changed['request']['matrix']['cases'][0]['scenario']['sources'][0]['volts']=7
    put_record(page,folder/'wrong.json',changed)
    expect(page.locator('[data-pn-error]')).to_contain_text('工况与记录不同')
    expect(page.locator('[data-pn-case]')).to_have_count(13)
    page.locator('[data-pn-close]').click()
    page.locator('#dcNetwork').click()
    expect(page.locator('[data-pn-case]')).to_have_count(1)
    expect(page.locator('.pnStage')).to_be_visible()
    page.close()
    page=browser.new_page(offline=True,viewport=dict(width=1420,height=900))
    page.on('pageerror',lambda exc: errors.append(str(exc)))
    page.on('request',lambda req: external.append(req.url) if not req.url.startswith(('file:', 'blob:')) else None)
    page.goto((folder/'network.html').as_uri())
    verify_grid(page,folder)
    obtain(page,'[data-pn-json]',folder/'offline.json')
    assert json.loads((folder/'offline.json').read_text('utf8'))==r
    page.close()
    assert not errors and not external,(errors,external)
    print('Verified simultaneous rails, scan and blocked points, 117 probes, consistency, replay, CSV, offline and 320–1420 px layouts.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('port',type=int)
    with TemporaryDirectory() as tmp,sync_playwright() as p:
        session=p.chromium.launch()
        try:
            check(session,parser.parse_args().port,Path(tmp))
        finally:
            session.close()
