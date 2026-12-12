"""End-to-end checks for two native project archives and two external CSV acquisitions."""
import argparse
from pathlib import Path
from playwright.sync_api import sync_playwright


def exercise(base,exlink,radio,firmware,fit,validation,out):
    out.mkdir(exist_ok=True,parents=True)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        host=browser.new_page(viewport=dict(width=1500,height=1024))
        host.set_default_timeout(150000)
        errors=[]
        host.on('pageerror',lambda e:errors.append(str(e)))
        def load(f,group=None):
            host.goto(base,wait_until='domcontentloaded')
            host.set_input_files('#file',str(f))
            if group:
                host.locator('#schematicPicker button').filter(has_text=group).click()
            host.wait_for_function("document.getElementById('designEntry').href.includes('project=')")
            with host.expect_popup() as tab:
                host.click('#designEntry')
            page=tab.value
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.set_default_timeout(65000)
            page.wait_for_selector('[data-part]')
            page.click('[data-tab=experiments]')
            page.wait_for_selector('#testKey')
            return page
        def request(p,btn,action):
            with p.expect_response('**/design/'+action,timeout=150000) as response:
                p.click(btn)
            data=response.value.json()
            assert response.value.ok,data.get('error')
            return data
        def verify(p,name,expected='measured'):
            data=request(p,'#runTask','run')
            assert data['status']==expected,(name,data['status'],data.get('diagnosis'))
            if data.get('cases'):
                p.wait_for_selector('#caseData')
                p.wait_for_function("document.getElementById('caseData').textContent.length>5")
            print(name,data['diagnosis'],flush=True)
            p.locator('#testResult .paper').first.screenshot(path=out/(name+'.png'))
            return data
        p=load(exlink,'信号板')
        p.select_option('#testKey','copper/PCB1')
        p.select_option('[data-condition=return_model]','ideal_plane')
        d=verify(p,'pcb')
        assert d['limit_error_V']<.001
        p.select_option('#testKey','original/BUS1')
        p.set_input_files('#imageFile',str(firmware))
        info=request(p,'#inspectFirmware','firmware')
        if not info['rom_available']:
            p.check('#rom')
            info=request(p,'#inspectFirmware','firmware')
        assert info['rom_available'] and info['is_exlink']
        d=verify(p,'original','pass')
        assert d['firmware']['capture']['bit_errors']==0 and len(d['firmware']['capture']['host'])==64
        p.close()
        p=load(exlink,'功率控制板')
        p.select_option('#testKey','buck/IC1')
        d=verify(p,'buck')
        assert len(d['codes'])==128
        p.select_option('#testKey','switching/IC1')
        d=verify(p,'switch')
        assert d['checks'][0]['status']=='pass'
        p.close()
        p=load(radio)
        p.select_option('#testKey','supply/IC1')
        verify(p,'supply')
        p.select_option('#testKey','audio/AUDIO1')
        verify(p,'audio')
        p.select_option('#testKey','calibrate')
        for key,file in [('fit',fit),('validation',validation)]:
            p.set_input_files('#csv-'+key,str(file))
            p.fill('#condition-'+key,file.stem)
            d=request(p,'[data-measurement="'+key+'"]','measurement')
            assert d['samples']>=30
        d=verify(p,'calibration','fail')
        assert d['cases'][1]['metrics']['rmse_V']>1
        p.select_option('#caseSelect','1')
        p.wait_for_function("document.getElementById('caseData').textContent.includes('2.079')")
        p.locator('#casePanel').screenshot(path=out/'validation.png')
        assert not errors,errors
        browser.close()
        print('Native archives, firmware, PCB, power, audio and CSV browser verification completed.')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('port',type=int)
    for name in ('exlink','radio','firmware','fit','validation','out'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    exercise('http://127.0.0.1:'+str(args.port),args.exlink,args.radio,args.firmware,args.fit,args.validation,args.out)
