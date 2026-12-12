"""Optional browser tests against an already running RC Lab server."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('port',type=int)
parser.add_argument('--astra',action='store_true')
args=parser.parse_args()
base=f'http://127.0.0.1:{args.port}'

with TemporaryDirectory() as folder, sync_playwright() as pw:
    browser=pw.chromium.launch(channel='msedge',headless=True)
    page=browser.new_page()
    errors=[]
    page.on('pageerror',lambda exc:errors.append(str(exc)))
    page.goto(base+'/agent')
    page.wait_for_selector('#run:enabled')
    if args.astra:
        assert page.input_value('#provider')=='codex_astra'
        assert page.locator('#astraNote').is_visible()
    for key in ('i2c','filter','divider','bjt','rectifier','pcb'):
        ai=args.astra and key=='bjt'
        page.select_option('#source',key)
        page.select_option('#provider','codex_astra' if ai else 'rules')
        assert not page.locator('.conclusion').count()
        with page.expect_response('**/agent/run',timeout=200000) as reply:
            page.click('#run')
        result=reply.value.json()
        assert result.get('status')=='completed',result.get('error')
        assert result['provider']['called']==ai
        if ai:
            assert result['provider']['accepted'] and result['review']['selected']
            for stage in ('provider','review'):
                receipt=result[stage]['codex']
                assert receipt['requested_model']=='gpt-6.3-astra'
                assert receipt['reasoning_effort']=='low' and receipt['transport']=='codex exec'
        check,=result['checks']
        assert check['status']==('measured' if key=='rectifier' else 'adjusted_and_verified')
        page.wait_for_selector('#run:enabled')
        page.get_by_label('查看仿真工况').select_option(str(len(check['cases'])-1))
        if key=='bjt':
            page.get_by_label('测量通道').select_option(label='Q1.VCE_V')
            assert page.locator('svg').get_attribute('aria-label').endswith('Q1.VCE_V')
        for title,suffix in [('下载完整报告 JSON','json'),('离线报告 HTML','html')]:
            with page.expect_download() as saved:
                page.get_by_text(title).click()
            path=Path(folder)/(key+'.'+suffix)
            saved.value.save_as(path)
            if suffix=='json':
                assert json.loads(path.read_text('utf8'))['run_id']==result['run_id']
            else:
                offline=browser.new_page()
                offline.goto(path.as_uri())
                assert result['run_id'] in offline.locator('body').inner_text()
                assert offline.locator('svg polyline').count()==sum('waveform' in c for c in check['cases'])
                offline.close()
        print(key,check['status'],len(check['cases']))
    page.goto(base+'/')
    page.select_option('#demo','BJT-common-emitter')
    page.wait_for_selector('#agentEntry[href*="project="]')
    with page.expect_popup() as opened:
        page.locator('#agentEntry').click()
    agent=opened.value
    agent.wait_for_selector('#run:enabled')
    assert agent.input_value('#source')=='project'
    agent.select_option('#provider','rules')
    agent.fill('#question','检查Q1')
    agent.click('#run')
    agent.get_by_text('请在问题中注明供电',exact=False).first.wait_for()
    assert not agent.locator('svg').count()
    assert not errors,errors
    browser.close()
