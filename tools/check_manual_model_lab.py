"""Browser coverage for PDF-only modelling and return to the source project."""
import sys
from pathlib import Path
from playwright.sync_api import expect, sync_playwright
import fitz

port=int(sys.argv[1])
local_pdf=Path(sys.argv[2]) if len(sys.argv)>2 else None
with fitz.open() as pdf:
    pdf.new_page().insert_text((40,60),'B0520W\nMaximum Forward Voltage Vf at If = 0.5 A     0.385     0.43      0.51 V\nTa = 25 C')
    pdf_bytes=local_pdf.read_bytes() if local_pdf else pdf.tobytes()

with sync_playwright() as pw:
    browser=pw.chromium.launch(channel='msedge',headless=True)
    page=browser.new_page()
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto(f'http://127.0.0.1:{port}/')
    page.locator('#demo').select_option('Datasheet-rectifier')
    with page.expect_popup() as popup:
        page.get_by_role('button',name='D1 · 查资料并生成候选模型').click()
    lab=popup.value
    lab.on('pageerror',lambda e:errors.append(str(e)))
    expect(lab.locator('#manualMPN')).to_have_value('B0520W')
    lab.locator('#upload').set_input_files(dict(name='B0520W.pdf',mimeType='application/pdf',buffer=pdf_bytes))
    lab.locator('#manualPanel summary').click()
    with lab.expect_response('**/model-lab/manual',timeout=90000) as scan:
        lab.locator('#manualScan').click()
    assert scan.value.ok,scan.value.text()
    data=scan.value.json()
    for key,prefix in [('vf','0.385'),('if','0.5'),('temp','25')]:
        field=next(f for f in data['fields'] if f['key']==key)
        row=next(r for r in field['rows'] if any(x.startswith(prefix) for x in r['values']))
        value=next(v for v in row['values'] if v.startswith(prefix))
        lab.locator('#manual-row-'+key).select_option(row['id'])
        lab.locator('#manual-value-'+key).select_option(value)
    lab.locator('#manualMeaning').select_option('最大值')
    expect(lab.locator('#manualBuild')).to_be_disabled()
    lab.locator('#manualConfirm').check()
    with lab.expect_response('**/model-lab/build') as response:
        lab.locator('#manualBuild').click()
    result=response.value.json()
    assert result['binding_preview']['status']=='ready',result
    assert abs(result['check']['actual']-.385)<1e-5
    with lab.expect_response('**/model-lab/save') as saved:
        lab.locator('#persist').click()
    assert saved.value.ok
    with lab.expect_response('**/model-lab/reuse') as reused:
        lab.locator('#manualReuse').click()
    assert reused.value.json()['product']['code']==result['product']['code']
    with lab.expect_response('**/model-lab/apply') as applied:
        lab.locator('#bind').click()
    assert applied.value.ok
    expect(page.locator('#run')).to_be_enabled()
    with page.expect_response('**/sweep') as sweep:
        page.locator('#run').click()
    graph=sweep.value.json()
    peak=max(row[2] for row in graph['samples'])
    assert 1.6<peak<2 and not errors,(graph,errors)
    print(f"PDF-only B0520W: {result['check']['actual']:.6f} V; saved/reloaded; schematic peak {peak:.6f} V")
    browser.close()
