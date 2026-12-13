"""Read-only browser playback of an imported scope. No model approval or file upload to third parties."""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

def exercise(base,source,out):
    out.mkdir(parents=True,exist_ok=True)
    errors=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        host=browser.new_page(viewport=dict(width=1580,height=970))
        host.on('pageerror',lambda e:errors.append(str(e)))
        host.goto(base)
        with host.expect_response('**/import-native-eprj2') as incoming:
            host.set_input_files('#file',str(source))
        assert incoming.value.ok
        host.wait_for_function("document.getElementById('designEntry').href.includes('project=')")
        doc=host.evaluate("({parts:graph.parts,board_evidence:graph.board_evidence})")
        assert doc.get('board_evidence',{}).get('aliases')
        with host.expect_popup() as popup:
            host.click('#designEntry')
        page=popup.value
        page.set_default_timeout(35000)
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.wait_for_selector('[data-part]')
        op=next(x for x in doc['parts'] if x['value']=='TL072IP')
        page.locator('[data-part="'+op['id']+'"]').click()
        page.wait_for_selector('#params [data-param=gbw]')
        page.wait_for_selector('#pins [data-role=VP]')
        page.click('#locate')
        host.wait_for_selector('[data-sim-focus="'+op['ref']+'"]')
        host.screenshot(path=out/'schematic.png')
        page.click('[data-tab=audit]')
        page.wait_for_selector('#audit .paper')
        # Four straight segments plus two 90-degree arcs, not straight chords.
        import math
        expected=1.4478+9.398+4.2164+math.hypot(.0254,.0254)+math.pi/2*(.381+.5334)
        assert f'{expected:.3f}' in page.locator('#audit').inner_text()
        page.screenshot(path=out/'audit.png')
        page.click('[data-tab=experiments]')
        page.wait_for_selector('#testKey')
        page.select_option('#testKey','chain/CHAIN1')
        with page.expect_response('**/design/run',timeout=90000) as response:
            page.click('#runTask')
        r=response.value.json()
        assert 'error' not in r,r.get('error')
        checks={c['id']:c for c in r['checks']}
        assert checks['S03']['status']=='fail' and checks['S04-4000']['status']=='pass'
        page.wait_for_selector('#caseData svg')
        page.screenshot(path=out/'scope-report.png')
        for key,name in [('S04-1000','square'),('S05-0.1','small'),('S03','hysteresis')]:
            idx=checks[key]['cases'][-1]
            with page.expect_response('**/design/result'):
                page.locator('[data-case="'+str(idx)+'"]').click()
            page.wait_for_function("n=>document.getElementById('caseSelect').value===n",arg=str(idx))
            page.locator('#casePanel').screenshot(path=out/(name+'.png'))
        page.click('#previous')
        page.wait_for_selector('[data-run]')
        page.locator('[data-run]').first.click()
        page.wait_for_selector('#caseData svg')
        assert not errors,errors
        print('Browser scope',r['record']['id'],len(r['cases']),len(r['checks']),flush=True)
        browser.close()

if __name__=='__main__':
    exercise('http://127.0.0.1:'+sys.argv[1],Path(sys.argv[2]),Path(sys.argv[3]))
