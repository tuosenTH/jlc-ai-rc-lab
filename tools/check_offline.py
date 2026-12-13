"""Exercise each task and waveform using only local files in a browser with networking disabled."""
from pathlib import Path
from playwright.sync_api import sync_playwright
import sys
import json


def verify(root, output):
    output.mkdir(exist_ok=True,parents=True)
    record=json.loads((root/'report.json').read_text('utf8'))
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='msedge',headless=True)
        context=b.new_context(offline=True,viewport=dict(width=1400,height=970))
        p=context.new_page()
        errors=[]
        p.on('pageerror',lambda e:errors.append(str(e)))
        p.goto((root/'查看波形.html').resolve().as_uri())
        checked=0
        for i,group in enumerate(record['groups']):
            p.locator(f'[data-group="{i}"]').click()
            assert p.locator('[data-index]').count()==len(group['results'])
            for j,item in enumerate(group['results']):
                p.locator(f'[data-index="{j}"]').click()
                if 'evidence' in item:
                    assert item['evidence']['raw_sha256'] in p.locator('#results').inner_text()
                for k,c in enumerate(item['cases']):
                    p.select_option('#trial',str(k))
                    if c['samples']:
                        assert p.locator('#wave svg polyline').count()>0,(item['key'],k)
                        assert p.locator('#readout').inner_text().strip()
                        checked+=1
                    if (item['key'],k) in [('chain/CHAIN1',7),('chain/CHAIN1',17),('original/BUS1',2),('audio/AUDIO1',0)]:
                        p.locator('#results').screenshot(path=output/(item['key'].split('/')[0]+'-'+str(k)+'.png'))
        assert not errors,errors
        p.set_viewport_size(dict(width=390,height=844))
        for i in range(len(record['groups'])):
            p.locator(f'[data-group="{i}"]').click()
            assert p.evaluate('document.documentElement.scrollWidth-innerWidth')<=1,(root,i)
        b.close()
        print(root.name,record['tasks'],'tasks,',checked,'waveforms, offline OK')


if __name__=='__main__':
    verify(Path(sys.argv[1]),Path(sys.argv[2]))
