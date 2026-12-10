"""Acceptance from the normal workbench: actual Chromium, actual local ngspice, no writes to the main app."""
import argparse,json,os,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
ap=argparse.ArgumentParser();ap.add_argument('--url',default='http://127.0.0.1:8771');ap.add_argument('--pdf-dir',type=Path);ap.add_argument('--also-ai',action='store_true');cfg=ap.parse_args()
R={'base':cfg.url};errs=[]
with sync_playwright() as driver:
    browser=driver.chromium.launch(headless=True)
    page=browser.new_page(viewport={'width':1380,'height':950});page.set_default_timeout(15000)
    page.on('pageerror',lambda e:errs.append(str(e)))
    page.goto(cfg.url)
    page.get_by_role('button',name='试走一遍：给 D1 补模型').click()
    expect(page.locator('#missingGuide')).to_be_visible();expect(page.locator('#run')).to_be_disabled()
    with page.expect_popup() as pop:page.locator('#guideActions button').first.click()
    lab=pop.value;lab.set_default_timeout(30000);lab.on('pageerror',lambda e:errs.append(str(e)))
    expect(lab.locator('#q')).to_have_value('C7428000')
    has_ai=lab.locator('#ai').is_enabled();R['reader_available']=has_ai
    if has_ai and not cfg.also_ai:lab.locator('#ai').uncheck()
    def build():
        with lab.expect_response('**/model-lab/build',timeout=180000) as reply:lab.locator('#build').click()
        resp=reply.value;assert resp.ok,resp.text();return resp.json()
    r=build();expect(lab.locator('#verdict')).to_have_text('单项已测 · 可绑定当前元件')
    assert r['binding_preview']['status']=='ready' and r['check']['passed'];R['reader']=r['reader']['model']
    expect(lab.locator('#evidence')).to_contain_text('未以独立手册点或实物核验');expect(lab.locator('#bind')).to_be_enabled()
    lab.screenshot(path=root/'verification'/'UX_可绑定.png',full_page=True)
    lab.locator('#bind').click();expect(lab.locator('#verdict')).to_have_text('已绑定本次仿真副本')
    expect(page.locator('#run')).to_be_enabled();expect(page.locator('#missingGuide')).to_be_hidden()
    with page.expect_response('**/sweep',timeout=30000) as reply:page.locator('#run').click()
    sim=reply.value.json();assert sim['analysis']=='tran' and 1.6<max(row[2] for row in sim['samples'])<2
    R['rectifier_peak_V']=max(v[2] for v in sim['samples'])
    # New, unbound board: a passing candidate for the wrong component must not
    # look bindable, and "pass" must not hide known manual conflict.
    lab.close();page.locator('#demoMissing').click()
    expect(page.locator('#missingGuide')).to_be_visible()
    with page.expect_popup() as pop:page.locator('#guideActions button').first.click()
    lab=pop.value;lab.set_default_timeout(30000);lab.on('pageerror',lambda e:errs.append(str(e)))
    expect(lab.locator('#q')).to_have_value('C7428000')
    if lab.locator('#ai').is_enabled():lab.locator('#ai').uncheck()
    lab.locator('#sample').select_option('C266551');w=build();expect(lab.locator('#bind')).to_be_disabled()
    expect(lab.locator('#verdict')).to_contain_text('暂不能绑定');expect(lab.locator('#next')).to_contain_text('立创料号与实例不符')
    assert w['check']['passed'] and w['binding_preview']['status']=='blocked'
    R['wrong_sku_blocked']=True
    lab.locator('#sample').select_option('C111205');r=build()
    expect(lab.locator('#verdict')).to_have_text('资料冲突 · 不能绑定');expect(lab.locator('#persist')).to_be_disabled();expect(lab.locator('#bind')).to_be_disabled()
    assert r['spec']['conflict'] and r['check']['passed'];R['conflict_blocks_passing_fixture']=True
    # Wrong and conflicting records never updated the underlying project.
    expect(page.locator('#run')).to_be_disabled()
    lab.screenshot(path=root/'verification'/'UX_证据冲突.png',full_page=True)
    lab.locator('#reviewPdf').click();expect(lab.locator('#pdf')).to_be_checked();expect(lab.locator('#verdict')).to_have_text('尚未生成')
    if cfg.pdf_dir is not None:
        lab.locator('#upload').set_input_files(cfg.pdf_dir/'C111205.pdf');r=build()
        assert r['check']['passed'] and .4<r['check']['actual']<.45
        expect(lab.locator('#evidence')).to_contain_text('手册上限 0.45');expect(lab.locator('#evidence')).to_contain_text('手册独立留出点')
        expect(lab.locator('#bind')).to_be_disabled()  # correct lab check, wrong original part
        R['independent_pdf_V']=r['check']['actual']
    lab.locator('#q').fill('');expect(lab.locator('#build')).to_be_disabled();expect(lab.locator('#persist')).to_be_disabled()
    lab.locator('#q').fill('INVALID-PART-WITHOUT-CODE');lab.locator('#build').click()
    expect(lab.locator('#verdict')).to_have_text('未完成 · 不能绑定');expect(lab.locator('#next')).to_contain_text('核对料号')
    # Mobile layout: compare content to viewport and ensure actions/warnings visible without horizontal scroll.
    lab.set_viewport_size({'width':390,'height':844})
    assert lab.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
    R['page_errors']=errs;assert not errs;R['mobile_width_px']=390
    browser.close()
print(json.dumps(R,ensure_ascii=False,indent=2))
