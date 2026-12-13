"""Opt-in Edge acceptance test on a real oscilloscope. Creates trial records, never sends a decision."""
import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def run(source,out,base):
    out.mkdir(parents=True,exist_ok=True)
    errors=[];decisions=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        host=browser.new_page(viewport=dict(width=1540,height=1020))
        host.on('pageerror',lambda e:errors.append(str(e)))
        host.goto(base)
        with host.expect_response('**/import-native-eprj2') as incoming:
            host.set_input_files('#file',str(source))
        assert incoming.value.ok
        host.wait_for_function("document.getElementById('designEntry').href.includes('project=')")
        op=host.evaluate("graph.parts.find(x=>x.value==='TL072IP')")
        with host.expect_popup() as popup:
            host.click('#designEntry')
        page=popup.value
        page.set_default_timeout(45000)
        page.on('pageerror',lambda ex:errors.append(str(ex)))
        page.on('request',lambda r:decisions.append(r.url) if '/design/decide' in r.url else None)
        page.wait_for_selector('[data-part]')
        page.locator('[data-part="'+op['id']+'"]').click()
        page.wait_for_selector('#params [data-param=gbw]')
        page.wait_for_function("!document.getElementById('preview').disabled")
        with page.expect_response('**/design/prepare',timeout=340000) as response:
            page.click('#research')
        report=response.value.json()
        assert report.get('prepared'),str(report.get('error') or report.get('draft_error'))
        assert report['research']['receipt']['searches']>0
        page.wait_for_selector('#trialWave svg',timeout=60000)
        page.wait_for_function("!document.getElementById('preview').disabled")
        assert page.locator('.research').count()==1
        value=float(page.locator('[data-param=gbw]').input_value())
        proof=next(x for x in report['entries'] if x['id']==report['prepared']['evidence'])
        assert proof['params']['gbw']==value
        assert not page.locator('#approve').is_enabled()
        assert not page.locator('#ack').is_checked()
        page.evaluate('scrollTo(0,0)')
        page.screenshot(path=out/'web-search.png')
        page.locator('.research').screenshot(path=out/'public-evidence.png')
        page.locator('#trialPanel').screenshot(path=out/'web-trial.png')
        with page.expect_download() as dl:
            page.click('#saveModel')
        dl.value.save_as(out/'review-only.lib')
        assert '.subckt ' in (out/'review-only.lib').read_text('utf8')
        page.reload()
        page.wait_for_selector('[data-part]')
        page.locator('[data-part="'+op['id']+'"]').click()
        page.wait_for_selector('#trialWave svg',timeout=60000)
        page.wait_for_function("!document.getElementById('preview').disabled")
        assert '已恢复本机' in page.locator('#findResults').inner_text()
        assert float(page.locator('[data-param=gbw]').input_value())==value
        assert page.locator('#checkWave svg').count()==1
        # Change a field in the sandbox only. Old approval must be unavailable, even when followed by another run.
        page.locator('[data-param=gbw]').fill('4200000')
        assert not page.locator('#signPanel').is_visible()
        with page.expect_response('**/design/preview',timeout=60000) as second:
            page.click('#preview')
        changed=second.value.json()
        assert changed['draft']['params']['gbw']==4200000
        assert changed['version']!=report['prepared']['version'] and changed['draft']['sources']['gbw']=='用户覆盖'
        page.wait_for_selector('#trialWave svg')
        page.set_viewport_size(dict(width=390,height=844))
        page.wait_for_function("document.documentElement.scrollWidth<=innerWidth+1")
        page.locator('#research').scroll_into_view_if_needed()
        page.screenshot(path=out/'mobile-search.png')
        assert not decisions and not errors,(errors,decisions)
        summary=dict(source=source.name,ref=op['ref'],value_Hz=value,
                     evidence=proof.get('grade'),fields=proof.get('confirmed_fields'),version=report['prepared']['version'],
                     checks=[dict(name=c['name'],observed=c['observed'],passed=c['passed']) for c in changed['result']['checks']],
                     edited_Hz=changed['draft']['params']['gbw'],new_version=changed['version'],
                     width=390,restored_without_new_search=True,approved=0,errors=errors)
        (out/'browser.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),'utf8')
        print(summary)
        browser.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--port',type=int,default=8771)
    parser.add_argument('--online',action='store_true',required=True,help='允许检索公开器件信息，可能使用 Codex 额度')
    args=parser.parse_args()
    run(args.source,args.output,'http://127.0.0.1:'+str(args.port))
