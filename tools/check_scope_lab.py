"""End-to-end offline Edge acceptance for the real U5 sheet and project replay."""
import argparse
import csv
import io
import json
from zipfile import ZipFile

from check_static_coverage import ROOT, local_server, download, sync_playwright, expect, Path
from designlab.scope_sheet import sample_path, sha, SOURCE
from designlab.scope_fixture import fixture, evaluate


def compare(package,reference):
    diffs=[]
    with ZipFile(package) as actual, ZipFile(reference) as expected:
        for i,label in enumerate('ABCD',1):
            name=next(n for n in expected.namelist() if n.startswith(label+'_') and n.endswith('.csv'))
            def rows(z,n):
                data=csv.reader(io.StringIO(z.read(n).decode('utf-8-sig')))
                return next(data),[list(map(float,r)) for r in data]
            cols,a=rows(actual,f'runs/{i:02}.csv')
            keys,b=rows(expected,name)
            assert cols[:4]==keys and len(a)==len(b)==1208
            err=[max(abs(x[j]-y[j]) for x,y in zip(a,b,strict=True)) for j in range(4)]
            assert err[0]<=1e-12 and max(err[1:])<=1e-8,err
            diffs.append(dict(group=label,columns=keys,rows=len(a),max_abs=err))
    return diffs


def accept(out,reference):
    errors=[]
    report={}
    with local_server() as root,sync_playwright() as api:
        browser=api.chromium.launch(channel='msedge',headless=True)
        context=browser.new_context(viewport={'width':1440,'height':900},accept_downloads=True)
        context.route('**/*',lambda route:route.continue_() if route.request.url.startswith(root+'/') else route.abort())
        def start():
            p=context.new_page()
            p.on('pageerror',lambda e:errors.append(str(e)))
            p.set_default_timeout(14000)
            p.goto(root+'/u5')
            expect(p.locator('#status')).to_contain_text('1208')
            return p
        def select(btn,file):
            with p.expect_file_chooser() as pick:
                p.click('#'+btn)
            pick.value.set_files(file)
        def run(n):
            p.click('#run')
            expect(p.locator('.record')).to_have_count(n)
            expect(p.locator('#status')).to_contain_text('1208')
        p=start()
        try:
            if sample_path().is_file():
                assert sha(sample_path().read_bytes())==SOURCE
                with p.expect_response('**/u5/import') as res:
                    select('import',sample_path())
                assert res.value.ok
                expect(p.locator('#status')).to_contain_text('1208')
            p.click('#full')
            expect(p.locator('[data-kind=TEXT]')).to_have_count(18)
            expect(p.locator('[data-kind=RECT]')).to_have_count(11)
            expect(p.locator('[data-kind=LINE]')).to_have_count(182)
            p.screenshot(path=out/'page.png')
            if (ROOT/'work'/'scope-official.svg').is_file():
                p.click('#reference')
                expect(p.locator('#sourceSvg')).to_have_attribute('visibility','visible')
                p.screenshot(path=out/'official-view.png')
                p.click('#reference')
            p.click('#audit')
            expect(p.locator('#details')).to_contain_text('191 / 191')
            (out/'pins.txt').write_text(p.locator('#details').inner_text(),encoding='utf8')
            p.keyboard.press('Escape')
            p.click('#home')
            for ref in ('TP6','TP7','TP8'):
                p.locator('[data-tp='+ref+']').click()
                expect(p.locator('#trace')).to_have_value(ref)
            quick=[b.inner_text() for b in p.locator('#channels button').all()]
            p.drag_and_drop('#drag','#paper',target_position={'x':40,'y':25})
            for port,tp in zip(('CH1','CH2','CH3','COM'),('TP6','TP7','TP8','AGND')):
                a=p.locator('[data-port='+port+'] circle').bounding_box()
                b=p.locator('[data-tp='+tp+']').bounding_box()
                p.mouse.move(a['x']+a['width']/2,a['y']+a['height']/2)
                p.mouse.down()
                p.mouse.move(b['x']+b['width']/2,b['y']+b['height']/2,steps=8)
                p.mouse.up()
            wired=[b.inner_text().split(' ',1)[1] for b in p.locator('#channels button').all()]
            assert quick==wired,(quick,wired)
            expect(p.locator('#channels')).to_contain_text('COM AGND')
            report.update(quick=quick,wired=wired)
            p.screenshot(path=out/'wiring.png')
            p.click('#hide')
            assert [b.inner_text().split(' ',1)[1] for b in p.locator('#channels button').all()]==quick
            p.click('#hide')
            p.select_option('#trace','TP8')
            p.dblclick('[data-edit=R15]')
            expect(p.locator('#R15')).to_be_focused()
            p.fill('#R15','15')
            run(2)
            p.fill('#R15','20')
            run(3)
            p.click('#clip')
            expect(p.locator('#status')).to_contain_text('U5.7')
            p.screenshot(path=out/'clipping.png')
            p.dblclick('[data-edit=R4]')
            expect(p.locator('#R4')).to_be_focused()
            p.fill('#R4','30')
            run(4)
            expect(p.locator('#clip')).to_have_count(0)
            p.click('#undo')
            expect(p.locator('#clip')).to_be_visible()
            expect(p.locator('#R4')).to_have_value('20')
            p.uncheck('#load')
            expect(p.locator('#run')).to_be_disabled()
            expect(p.locator('#status')).to_contain_text('待补条件')
            expect(p.locator('.record')).to_have_count(4)
            p.screenshot(path=out/'load.png')
            p.check('#load')
            p.click('#redo')
            p.click('#wire')
            p.select_option('#trace','TP8')
            p.click('#minus')
            p.click('#plot',position={'x':320,'y':88})
            p.screenshot(path=out/'overlay.png')
            package=download(p,p.locator('#save'),out/'U5-ABCD.rclab.zip')
            with ZipFile(package) as z:
                before=json.loads(z.read('project.json'))
                report['cases']=[json.loads(z.read(f'runs/{i:02}.json'))['metrics'] for i in range(1,5)]
                assert before['state']['wires']==dict(CH1='TP6',CH2='TP7',CH3='TP8',COM='AGND')
                assert before['state']['edit']['R4']==30
                assert before['state']['index']==3
                assert before['state']['route']=='wire'
            if reference:
                report['reference']=compare(package,reference)
            p.close()
            p=start()
            select('open',package)
            expect(p.locator('#status')).to_contain_text('逐点复算通过 4 组')
            after=download(p,p.locator('#save'),out/'reopened.zip')
            with ZipFile(after) as z:
                assert before==json.loads(z.read('project.json'))
            p.select_option('#model','test')
            run(5)
            expect(p.locator('#history')).to_contain_text('假设')
            p.click('#undo')
            expect(p.locator('#model')).to_have_value('TL072')
            for w,h in [(1366,768),(390,844)]:
                p.set_viewport_size(dict(width=w,height=h))
                p.wait_for_timeout(180)
                assert p.evaluate('document.documentElement.scrollWidth')<=w
                p.screenshot(path=out/f'view-{w}.png',full_page=True)
            if sample_path().is_file():
                assert sha(sample_path().read_bytes())==SOURCE
            assert not errors,errors
            report.update(source=SOURCE,browser=browser.version,state=before['state'],errors=errors)
            (out/'browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
            raw,doc=fixture()
            (out/'pages.esch2').write_bytes(raw)
            for key,obj in [('bus',doc),('compiled',evaluate())]:
                (out/(key+'.json')).write_text(json.dumps(obj,ensure_ascii=False,indent=2),'utf8')
            print('PASS: import, pin audit, probe, drag/wire, A-D, undo, missing load, replay, model isolation, layout')
        except Exception:
            print(errors,p.locator('#status').inner_text())
            p.screenshot(path=out/'failure.png',full_page=True)
            raise
        finally:
            browser.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=ROOT/'work'/'scope-acceptance')
    parser.add_argument('--reference',type=Path)
    args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    accept(args.out,args.reference)
