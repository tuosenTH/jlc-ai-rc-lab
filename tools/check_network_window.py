"""Exercise both voltage comparison entries, probe replay and offline reports."""
import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from check_ldo import fits, obtain

PANELS = ('.nwPanel,.pnInner,.pnHeader,.pnBottom,.nwConfig,.nwIntro,.nwNav,.nwLegend,'
          '.nwCompare,.nwPoint,.nwEdge,.nwChecks,.nwInputs,.nwModel')


def load(path):
    return json.loads(path.read_text('utf8'))


def import_file(page, path, data):
    path.write_text(json.dumps(data,ensure_ascii=False),encoding='utf8')
    page.locator('[data-nw-file]').set_input_files(path)


def widths(page):
    fits(page,PANELS)
    page.set_viewport_size(dict(width=320,height=800))
    # The current column and pinned case name must both remain visible after resizing.
    bounds=page.evaluate("""async()=>{
        await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
        const rect=s=>document.querySelector(s).getBoundingClientRect();
        const a=rect('.nwMatrix'),b=rect('.nwMatrix .nwChosen'),c=rect('.nwMatrix [aria-pressed=true]');
        return [a.left,b.left,b.right,c.left,c.right,a.right]
    }""")
    a,b,c,d,e,f=bounds
    assert abs(a-b)<2 and d>=c-1 and e<=f+1,bounds
    page.set_viewport_size(dict(width=1420,height=900))


def check(browser,port,folder):
    root = 'http://127.0.0.1:'+str(port)
    errors,external=[],[]
    def visit(url,offline=False):
        p=browser.new_page(offline=offline,viewport=dict(width=1420,height=900))
        p.on('pageerror',lambda exc:errors.append(str(exc)))
        p.on('request',lambda req:external.append(req.url) if not req.url.startswith(
            ('file:','blob:') if offline else (root+'/','blob:')) else None)
        p.goto(url)
        return p
    page=visit(root+'/design?tab=static&example=network&view=window')
    expect(page.locator('.nwRange')).to_contain_text('3.45644',timeout=20000)
    expect(page.locator('.nwIntro')).to_contain_text('AUDIO')
    expect(page.locator('.nwDelta')).to_contain_text('比 A')
    expect(page.locator('.nwIntro .nwEdge')).to_contain_text('低于下限')
    widths(page)
    for ext in ('csv','json','html'):
        obtain(page,'[data-nw-'+ext+']',folder/('demo.'+ext))
    report=load(folder/'demo.json')
    edge,=report['common']['edges']
    with (folder/'demo.csv').open(encoding='utf-8-sig',newline='') as stream:
        table=list(csv.DictReader(stream))
    assert len(table)==report['counts']['total']*3 and all(None not in row and None not in row.values() for row in table)
    assert set(row['采样'] for row in table)=={'初始','补算'}
    assert all(row['记录指纹']==report['fingerprint'] for row in table)
    page.locator('.nwIntro .nwEdge button').last.click()
    expect(page.locator('[data-nw-decision]')).to_contain_text('全部满足')
    page.locator('[data-nw-step="-1"]').click()
    expect(page.locator('[data-nw-voltage]')).to_have_value(str(edge['left']))
    page.locator('[data-nw-net]').select_option('DIGITAL')
    page.locator('[data-nw-net]').select_option('AUDIO')
    page.locator('[data-nw-meter]').click()
    expect(page.locator('[data-reading-id]')).to_have_count(9)
    obtain(page,'[data-meter-json]',folder/'meter.json')
    m=load(folder/'meter.json')
    assert m['context']['scan']['at_V']==edge['low_V'] and m['context']['models']==report['request']['alternate']
    page.locator('[data-meter-file]').set_input_files(folder/'meter.json')
    expect(page.locator('[data-meter-progress]')).to_contain_text('所有仿真值和判读均已重新生成')
    page.locator('[data-meter-close]').click()
    fake=load(folder/'demo.json')
    fake['request']['matrix']['cases'][0]['name']='different'
    import_file(page,folder/'foreign.json',fake)
    expect(page.locator('[data-nw-error]')).to_contain_text('工况')
    expect(page.locator('.nwRange')).to_be_visible()
    fake=load(folder/'demo.json')
    fake['tracks'][1]['samples'][edge['left']]['netlist']='untrusted'
    fake['common']['spans']=[]
    import_file(page,folder/'changed.json',fake)
    expect(page.locator('[data-nw-status]')).to_contain_text('重新求解',timeout=15000)
    obtain(page,'[data-nw-json]',folder/'replay.json')
    assert load(folder/'replay.json')==report
    page.locator('[data-nw-settings] summary').click()
    page.locator('[data-nw-reg]').check()
    expect(page.locator('[data-nw-json]')).to_be_disabled()
    expect(page.locator('.nwMatrix')).to_have_count(0)
    fits(page,PANELS)
    page.locator('[data-nw-run]').click()
    expect(page.locator('.nwRange')).to_contain_text('3.6200',timeout=15000)
    page.locator('[data-nw-settings] summary').click()
    page.locator('[data-nw-case]').nth(4).check()
    page.locator('[data-nw-both]').uncheck()
    page.locator('[data-nw-count]').fill('3')
    page.locator('[data-nw-run]').click()
    expect(page.locator('.nwRange')).to_contain_text('未找到',timeout=15000)
    expect(page.locator('.nwPoint')).to_contain_text('U2')
    page.locator('.nwCompare button').last.click()
    expect(page.locator('[data-nw-deck]')).to_have_count(0)
    obtain(page,'[data-nw-csv]',folder/'blocked.csv')
    with (folder/'blocked.csv').open(encoding='utf-8-sig',newline='') as stream:
        blocked=[x for x in csv.DictReader(stream) if x['判断']=='停算']
    assert blocked and all(not r['输出 V'] and r['原因'] for r in blocked)
    page.close()

    page=visit((folder/'demo.html').as_uri(),True)
    expect(page.locator('[data-nw-meter]')).to_have_count(0)
    widths(page)
    obtain(page,'[data-nw-deck]',folder/'point.cir')
    assert (folder/'point.cir').read_bytes()==report['tracks'][1]['samples'][edge['left']]['netlist'].encode()
    page.locator('.nwIntro .nwEdge button').last.click()
    expect(page.locator('[data-nw-decision]')).to_contain_text('全部满足')
    for ext in ('json','csv'):
        obtain(page,'[data-nw-'+ext+']',folder/('offline.'+ext))
        assert (folder/('offline.'+ext)).read_bytes()==(folder/('demo.'+ext)).read_bytes()
    page.close()

    page=visit(root+'/design?tab=static&example=network')
    page.locator('[data-pn-window]').click()
    expect(page.locator('[data-nw-settings]')).to_be_visible()
    page.locator('[data-nw-case]').nth(3).check()
    page.locator('[data-nw-both]').uncheck()
    page.locator('[data-nw-run]').click()
    expect(page.locator('.nwRange')).to_contain_text('未找到',timeout=15000)
    page.locator('[data-nw-close]').click()
    expect(page.locator('[data-pn-case]')).to_have_count(5)
    page.close()
    assert not errors and not external,(errors,external)
    print('Verified shared bounds, blockers, probe and deck replay, JSON, CSV, offline and 320–1420 px.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('port',type=int)
    with TemporaryDirectory() as tmp,sync_playwright() as p:
        session=p.chromium.launch()
        try:
            check(session,parser.parse_args().port,Path(tmp))
        finally:
            session.close()
