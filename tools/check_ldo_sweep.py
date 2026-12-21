"""Local browser checks for the public schematic supply sweep and its offline archive."""
import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from check_ldo import fits, obtain


def point_in_download(page, folder, point):
    obtain(page, '[data-scan-request]', folder/'one.json')
    q=json.loads((folder/'one.json').read_text('utf8'))
    assert set(q)=={'scenario','model'} and q['model']==dict(part='U1',column='max')
    assert next(s for s in q['scenario']['sources'] if s['net']=='BAT')['volts']==point['source_V']
    return q


def verify_interactive(page, folder):
    expect(page.locator('[data-scan-row]')).to_have_count(4,timeout=20000)
    expect(page.locator('[data-scan-row="2"]')).to_contain_text('0 / 25')
    expect(page.locator('[data-scan-common]')).to_contain_text('存在停算点')
    expect(page.locator('[data-scan-line]')).to_have_count(2)
    expect(page.locator('[data-scan-gate="0-nominal"]')).to_contain_text('3.457')
    page.locator('[data-scan-gate="1-minimum"]').click()
    expect(page.locator('[data-scan-title]')).to_contain_text('最大值列')
    expect(page.locator('[data-scan-point]')).to_contain_text('达到 3.15 V')
    page.locator('[data-scan-prev]').click()
    expect(page.locator('[data-scan-point]')).to_contain_text('低于 3.15 V')
    page.locator('[data-scan-slider]').press('ArrowRight')
    expect(page.locator('[data-scan-point]')).to_contain_text('达到 3.15 V')
    page.locator('[data-scan-metric]').select_option('output_mA')
    expect(page.locator('.sweepPlot')).to_have_attribute('aria-label','BAT 电压与负载电流 / mA的关系')
    page.locator('.sweepPlot').click(position=dict(x=10,y=65))
    expect(page.locator('[data-scan-slider]')).to_have_value('0')
    expect(page.locator('[data-scan-prev]')).to_be_disabled()
    page.locator('[data-scan-metric]').select_option('out_V')
    page.locator('[data-scan-gate="1-minimum"]').click()
    obtain(page,'[data-scan-csv]',folder/'sweep.csv')
    with (folder/'sweep.csv').open('r',encoding='utf-8-sig',newline='') as stream:
        rows=list(csv.DictReader(stream))
    assert len(rows)==148 and sum(not r['VOUT / V'] for r in rows)==50
    assert all((not r['VOUT / V'])==bool(r['停算原因']) for r in rows)
    assert {r['采样'] for r in rows}=={'等距','加密'}
    assert all(r.get(None) is None for r in rows)


def verify_restore(page, path, result):
    base=page.locator('[data-ldo-scan]')
    invalid=dict(result,revision='not-this-sheet')
    def upload(data):
        path.write_text(json.dumps(data,ensure_ascii=False),'utf8')
        base.locator('[data-scan-file]').set_input_files(path)
    upload(invalid)
    expect(page.locator('[data-ldo-progress]')).to_contain_text('当前图纸版本')
    changed=json.loads(json.dumps(result))
    changed['request']['matrix']['cases'][0]['scenario']['sources'][1]['volts']=5
    upload(changed)
    expect(page.locator('[data-ldo-progress]')).to_contain_text('原工况或读数要求')
    assert page.locator('[data-scan-minimum]').input_value()=='3.15'
    edited=json.loads(json.dumps(result))
    for s in edited['series']:
        for p in s['points']:
            p['out_V']=9988
    edited['scope']='</script><img src=x onerror=alert(1)>'
    page.locator('[data-scan-minimum]').fill('3.21')
    expect(page.locator('[data-ldo-report]')).to_be_disabled()
    expect(page.locator('[data-ldo-load]')).to_be_disabled()
    expect(page.locator('[data-scan-row]')).to_have_count(0)
    upload(edited)
    expect(page.locator('[data-ldo-progress]')).to_contain_text('全部读数均由本机重新求解',timeout=20000)
    expect(page.locator('[data-scan-minimum]')).to_have_value('3.15')
    obtain(page,'[data-ldo-export]',path)
    fresh=json.loads(path.read_text('utf8'))
    assert fresh==result, 'Recalculation must match the actual study, ignoring client result fields'


def check(browser, port, folder):
    root=f'http://127.0.0.1:{port}'
    errors,unexpected=[],[]
    page=browser.new_page(viewport=dict(width=1420,height=960))
    page.on('pageerror',lambda exc:errors.append(str(exc)))
    page.on('request',lambda req:unexpected.append(req.url) if not req.url.startswith(root+'/') else None)
    page.goto(root+'/design?tab=static&example=regulation&view=sweep')
    verify_interactive(page,folder)
    expect(page.locator('[data-ldo-mode]')).to_have_value('sweep')
    expect(page.locator('[data-ldo-column]')).to_have_value('both')
    expect(page.locator('[data-scan-minimum]')).to_have_value('3.15')
    fits(page,'.ldoDialog,.ldoDialog .meterBody,.ldoDialog .meterActions,.sweepSplit,.sweepGraph,.sweepCase,.sweepOverview')
    obtain(page,'[data-ldo-export]',folder/'base.json')
    r=json.loads((folder/'base.json').read_text('utf8'))
    assert r['format']=='rc-lab-ldo-sweep-v1'
    series=r['series'][1]
    point=series['points'][series['gates']['minimum']['edges'][0]['right']]
    point_in_download(page,folder,point)
    obtain(page,'[data-ldo-load]',folder/'one.cir')
    deck=(folder/'one.cir').read_text('ascii')
    assert 'Breg' in deck and format(point['source_V'],'.14g') in deck
    page.locator('[data-ldo-meter]').click()
    expect(page.locator('[data-meter-hint]')).to_contain_text('最大值列压差模型')
    expect(page.locator('[data-meter-hint]')).to_contain_text('BAT 3.343')
    expect(page.locator('[data-reading-id]')).to_have_count(6)
    expect(page.locator('[data-probe-map="1"]')).to_contain_text('U1.2')
    obtain(page,'[data-meter-json]',folder/'meter.json')
    meter=json.loads((folder/'meter.json').read_text('utf8'))
    assert abs(meter['rows'][1]['model']-point['out_V'])<1e-8
    page.locator('[data-meter-close]').click()
    page.locator('[data-scan-pick="2"]').click()
    expect(page.locator('[data-scan-empty]')).to_be_visible()
    expect(page.locator('[data-scan-point]')).to_contain_text('未外推')
    expect(page.locator('[data-ldo-meter]')).to_be_disabled()
    expect(page.locator('[data-ldo-load]')).to_be_disabled()
    expect(page.locator('[data-scan-request]')).to_have_count(0)
    verify_restore(page,folder/'edited.json',r)
    page.locator('[data-scan-high]').fill('2.9')
    page.locator('[data-ldo-go]').click()
    expect(page.locator('[data-ldo-view]')).to_contain_text('扫描区间')
    expect(page.locator('[data-ldo-export]')).to_be_disabled()
    page.locator('[data-scan-high]').fill('3.6')
    page.locator('[data-scan-count]').fill('9')
    page.locator('[data-scan-minimum]').fill('3.21')
    page.locator('[data-scan-minimum]').press('Enter')
    expect(page.locator('[data-scan-row]')).to_have_count(4)
    expect(page.locator('[data-scan-gate="0-minimum"]')).to_contain_text('3.363')
    page.locator('[data-ldo-column]').select_option('max')
    expect(page.locator('[data-scan-row]')).to_have_count(2)
    expect(page.locator('[data-scan-line]')).to_have_count(1)
    page.locator('[data-ldo-mode]').select_option('bench')
    expect(page.locator('.ldoPlot')).to_have_count(2,timeout=20000)
    expect(page.locator('[data-ldo-scan]')).to_be_hidden()
    page.locator('[data-ldo-mode]').select_option('circuit')
    expect(page.locator('.ldoStats')).to_contain_text('5 / 6')
    page.locator('[data-ldo-mode]').select_option('sweep')
    expect(page.locator('[data-scan-row]')).to_have_count(4)
    expect(page.locator('[data-scan-minimum]')).to_have_value('3.21')
    page.locator('[data-scan-file]').set_input_files(folder/'base.json')
    expect(page.locator('[data-ldo-progress]')).to_contain_text('全部读数均由本机重新求解',timeout=20000)
    obtain(page,'[data-ldo-report]',folder/'sweep.html')
    page.close()

    offline=browser.new_page(offline=True)
    offline.on('pageerror',lambda exc:errors.append(str(exc)))
    offline.on('request',lambda req:unexpected.append(req.url) if not req.url.startswith('file:') else None)
    offline.goto((folder/'sweep.html').as_uri())
    verify_interactive(offline,folder)
    point_in_download(offline,folder,point)
    obtain(offline,'[data-json]',folder/'copy.json')
    assert json.loads((folder/'copy.json').read_text('utf8'))==r
    fits(offline,'html,.ldoArchive,.sweepOverview,.sweepGraph,.sweepCase,.sweepSplit')
    offline.close()
    assert not errors and not unexpected,(errors,unexpected)
    print('Verified 148 samples, dual columns, limits, gaps, local replay, measurements, netlist, CSV, offline HTML and narrow layouts.')


if __name__=='__main__':
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument('port',type=int)
    with TemporaryDirectory() as tmp,sync_playwright() as p:
        session=p.chromium.launch()
        try:
            check(session,args.parse_args().port,Path(tmp))
        finally:
            session.close()
