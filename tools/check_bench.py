"""End-to-end RC bench acceptance. Run against the current checkout in an isolated Edge profile."""
import argparse
import csv
import json
import math
from pathlib import Path
import platform
import statistics
import time

import psutil
from playwright.sync_api import sync_playwright, expect

from check_static_coverage import local_server, download, ROOT


def check(condition, msg):
    if not condition:
        raise AssertionError(msg)


def csv_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return [[float(v) for v in line[:5]] for line in list(csv.reader(stream))[1:]]


def snapshot(page, folder, name, width=1440, height=900):
    page.set_viewport_size(dict(width=width,height=height))
    page.wait_for_timeout(150)
    dims = page.evaluate("""()=>({
      width:document.documentElement.scrollWidth, height:document.documentElement.scrollHeight,
      overflow:[...document.querySelectorAll('header,section,aside,.panel,.scopeHead,.scopeFoot,.boardHead,.boardFoot,.tabs')]
        .filter(el=>el.scrollWidth>el.clientWidth+2).map(el=>el.id||el.className)
    })""")
    check(dims['width']<=width and not dims['overflow'],(width,dims))
    if width>=1100:
        check(dims['height']<=height+2,(width,dims))
    if name:
        page.screenshot(path=folder/(name+'.png'),full_page=True)
    return dims


def memory(page):
    children=psutil.Process().children(recursive=True)
    workers=[]
    for p in children:
        try:
            if 'designlab.bench' in p.cmdline():
                workers.append(p.memory_info().rss)
        except (psutil.NoSuchProcess,psutil.AccessDenied):
            pass
    return dict(ns=int(page.locator('#plot').get_attribute('data-now')),worker_rss=sum(workers),
                workers=len(workers),browser_heap_estimate=page.evaluate("performance.memory?.usedJSHeapSize||null"))


def wait_for(page, expression, arg=None, timeout=10000):
    deadline = time.monotonic()+timeout/1000
    while time.monotonic()<deadline:
        if page.evaluate(expression, arg):
            return
        page.wait_for_timeout(15)
    raise AssertionError((expression, page.locator('#error').inner_text()))


def performance(page, count):
    """Measure from a genuine slider pointer event to the rAF following the paint opportunity."""
    loc=page.locator
    loc('#reset').click()
    expect(loc('#time')).to_have_text('0.000 ms')
    loc('#run').click()
    expect(loc('#state')).to_have_text('运行中')
    wait_for(page,"()=>Number(document.querySelector('#plot').dataset.samples)>100")
    page.evaluate("""()=>{
      window.timings=[]
      let mark, target
      document.querySelector('#dial').addEventListener('pointermove',e=>{
        if (!e.buttons) return
        mark=performance.now()
        target=+document.querySelector('#dial').getAttribute('aria-valuenow')
      })
      document.querySelector('#plot').addEventListener('sampledrawn',e=>{
        const d=e.detail
        if(!mark || d.change.r_ohm!==target || !d.first || d.at_ns>=d.until_ns) return
        const start=mark, ohms=target
        mark=null
        requestAnimationFrame(()=>requestAnimationFrame(()=>window.timings.push({
          start, latency_ms:performance.now()-start, ohms, accepted_ns:d.at_ns, until_ns:d.until_ns,
          first_t:d.first[0], first_V:d.first[2], first_A:d.first[3]})))
      })
    }""")
    pos=loc('#dial').bounding_box()
    x,y=pos['x']+.5*pos['width'],pos['y']+.5*pos['height']
    measures=[]
    for i in range(6+count):
        if i in (6,6+count//2):
            measures.append(memory(page))
        page.mouse.move(x,y)
        page.mouse.down()
        page.mouse.move(x+(22 if i%2==0 else -22),y,steps=1)
        page.mouse.up()
        wait_for(page,'n=>window.timings.length>=n',arg=i+1,timeout=2500)
        page.wait_for_timeout(40)
    measures.append(memory(page))
    loc('#run').click()
    expect(loc('#state')).to_have_text('已暂停')
    timings=page.evaluate("window.timings")[6:]
    check(len(timings)==count,len(timings))
    for item in timings:
        check(abs((1-item['first_V'])/item['ohms']-item['first_A'])<1e-10,item)
        check(item['first_t']>item['accepted_ns']/1e9,item)
    latency=sorted(r['latency_ms'] for r in timings)
    speed=(timings[-1]['accepted_ns']-timings[0]['accepted_ns'])/1000/(timings[-1]['start']-timings[0]['start'])
    return dict(warmup=6,count=count,median_ms=statistics.median(latency),p95_ms=latency[math.ceil(count*.95)-1],
                max_ms=max(latency),speed_ms_per_s=speed,memory_bytes=measures,events=timings)


def replay(page):
    loc=page.locator
    loc('#records').click()
    loc('#replay').click()
    expect(loc('#replayResult')).to_contain_text('最大输出电压差',timeout=12000)
    text=loc('#replayResult').inner_text()
    loc('#log .close').click()
    return text


def run(page, root, out, report):
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    loc=page.locator
    def ok():
        check(not errors,errors)
        check(not loc('#error').is_visible(),loc('#error').text_content())
    def channel(name):
        loc('[data-panel="'+name+'"]').click()
    def ready():
        expect(loc('#reset')).to_be_enabled(timeout=12000)
        ok()
    def wait_draw(condition):
        wait_for(page,"()=>{const c=document.querySelector('#plot').dataset;return "+condition+"}", timeout=10000)
        ready()
    page.goto(root+'/bench')
    wait_draw("+c.now===3000000 && +c.events===1")
    report['viewports']={}
    for width,height,name in [(1440,900,'bench'),(1366,768,'compact'),(1280,720,None),(1024,768,None),
                              (820,900,None),(390,844,'mobile'),(320,800,None)]:
        report['viewports'][str(width)]=snapshot(page,out,name,width,height)
    page.set_viewport_size(dict(width=1440,height=900))
    original=csv_rows(download(page,loc('#csv'),out/'scheduled.csv'))
    limits=[r for r in original if abs(r[0]-.001)<1e-13]
    check(len(limits)==2 and limits[0][2]==limits[1][2],limits)
    check(abs(limits[0][3]-math.exp(-1)/1000)<1e-6,limits)
    check(abs(limits[1][3]-math.exp(-1)/2000)<1e-6,limits)
    check(abs(original[-1][2]-1+math.exp(-2))<.001,original[-1])
    report['scheduled']=dict(before=limits[0],after=limits[1],end=original[-1])
    channel('cursors')
    expect(loc('#cursorRead')).to_contain_text('0.6321')
    expect(loc('#cursorRead')).to_contain_text('0.8646')
    channel('measure')
    loc('#resPart').click()
    loc('#baseR').fill('2')
    loc('#recalc').click()
    wait_draw("+c.version===2 && +c.now===3000000 && +c.events===0")
    expect(loc('#ref')).to_be_visible()
    fixed=csv_rows(download(page,loc('#csv'),out/'fixed.csv'))
    near=min(fixed,key=lambda r:abs(r[0]-.001))
    check(abs(near[2]-(1-math.exp(-near[0]/.002)))<.001,near)
    check(abs(near[2]-(1-math.exp(-.5)))<.001,near)
    check(abs(near[0]-.001)<1e-13,near)
    report['fixed_nearest']=near
    snapshot(page,out,'overlay')
    loc('#records').click()
    expect(loc('#netlist')).to_contain_text('R1 src out 2000')
    loc('#log .close').click()
    saved=download(page,loc('#save'),out/'example.json')
    state=json.loads(saved.read_text('utf8'))['state']
    check(state['current']['settings']['r_ohm']==2000 and state['history'][0]['settings']['r_ohm']==1000,state)
    loc('#demo').click()
    wait_draw("+c.version===3 && +c.events===1")
    loc('#load').set_input_files(saved)
    wait_draw("+c.version===2 && +c.events===0")
    expect(loc('#ref')).to_be_visible()
    check(csv_rows(download(page,loc('#csv'),out/'reopened.csv'))==fixed,'reopen failed')
    report['reopened']=True
    invalid=json.loads(saved.read_text('utf8'))
    invalid['state']['current']['settings']['r_ohm']=8000
    loc('#load').set_input_files(dict(name='bad.json',mimeType='application/json',buffer=json.dumps(invalid).encode()))
    expect(loc('#error')).to_contain_text('摘要不符')
    expect(loc('#rLabel')).to_contain_text('2 kΩ')
    loc('#demo').click()
    wait_draw("+c.events===1 && +c.now===3000000")
    report['performance']=performance(page,30)
    ok()
    manual=csv_rows(download(page,loc('#csv'),out/'manual.csv'))
    saved_manual=download(page,loc('#save'),out/'manual.json')
    controls=json.loads(saved_manual.read_text('utf8'))['state']['current']['events']
    v=0.;prev=0.;r=1000.;max_diff=0.;switches=0
    for i,(t,x,y,current,vr) in enumerate(manual):
        if i and t==prev:
            ev=controls[switches]
            check(abs(t-ev['at_ns']/1e9)<1e-13,ev)
            switches+=1
            r=ev['change']['r_ohm']
            check(abs(y-manual[i-1][2])<1e-12 and abs((1-y)/r-current)<1e-10,(i,r,y,current))
        else:
            v=1+(v-1)*math.exp(-(t-prev)/r/1e-6)
        max_diff=max(max_diff,abs(y-v))
        prev=t
    check(switches==36 and max_diff<.001,(switches,max_diff))
    report['manual']=dict(max_error_V=max_diff,changes=switches,replay=replay(page))
    check(manual==csv_rows(download(page,loc('#csv'),out/'manual-replay.csv')),'manual replay changed samples')
    ready()
    loc('#stop').click()
    expect(loc('#state')).to_have_text('已停止')
    loc('#run').click()
    expect(loc('#state')).to_have_text('已暂停',timeout=10000)
    ready()
    old=int(loc('#plot').get_attribute('data-now'))
    loc('#step').click()
    wait_draw(f"+c.now==={old+25000}")
    loc('#power').click()
    wait_draw("+c.events===37")
    expect(loc('#power')).to_have_attribute('aria-checked','false')
    loc('#step').click()
    wait_draw(f"+c.now==={old+50000}")
    report['switch_replay']=replay(page)
    channel('stimulus')
    loc('#source').select_option('sine')
    loc('#applySource').click()
    expect(loc('#sourceStatus')).to_contain_text('正弦')
    ready()
    loc('#ref').click()
    loc('[data-channel="2"]').click()
    channel('stimulus')
    loc('#freq').fill('2000')
    loc('#applySource').click()
    wait_draw("+c.events===1")
    loc('#step').click()
    wait_draw(f"+c.now==={max(old+50000,3000000)+25000}")
    channel('trigger')
    loc('#trigChan').select_option('2')
    loc('#threshold').fill('0')
    loc('#timebase').select_option('0.2')
    loc('#speed').select_option('250000')
    loc('#arm').click()
    expect(loc('#triggerStatus')).to_have_text('单次已触发',timeout=10000)
    expect(loc('#state')).to_have_text('已暂停')
    channel('measure')
    loc('#meter').select_option('2')
    freq=float(loc('#metric4').inner_text().split()[0])
    check(abs(freq-2000)<2,freq)
    report['sine_Hz']=freq
    snapshot(page,out,'sine')
    channel('stimulus')
    loc('#source').select_option('pulse')
    loc('#applySource').click()
    expect(loc('#sourceStatus')).to_contain_text('窄脉冲')
    ready()
    loc('#ref').click()
    channel('measure')
    expect(loc('#metric0')).to_have_text('1 V')
    snapshot(page,out,'pulse')
    report['pulse']=page.evaluate("""async()=>{
      const {envelope,measure}=await import('/scope.js')
      const a=[[0,0],[.1,0],[.101,1],[.102,0],[1,0]]
      return {peak:Math.max(...envelope(a,()=>0,2).map(r=>r[1])),mean:measure(a,2).mean,
        rms:measure(a,2).rms}
    }""")
    check(report['pulse']['peak']==1 and abs(report['pulse']['mean']-.001)<1e-10,report['pulse'])
    loc('#kind').select_option('RL')
    expect(loc('#storeName')).to_have_text('L1')
    ready()
    loc('#records').click()
    expect(loc('#eventList')).to_contain_text('0.632121 → 0.632121')
    loc('#log .close').click()
    ok()
    loc('#timed').click()
    loc('#switchMs').fill('0.75')
    loc('#switchR').fill('3')
    loc('#finishMs').fill('6.5')
    loc('#timing button').click()
    wait_draw("+c.now===6500000 && +c.events===1")
    expect(loc('#eventRead')).to_contain_text('750 µs')
    expect(loc('#rLabel')).to_contain_text('3 kΩ')
    report['custom_replay']=replay(page)
    loc('#step').click()
    wait_draw("+c.now===6525000")
    report['long_replay']=replay(page)
    archive=download(page,loc('#save'),out/'long.json')
    loc('#reset').click()
    wait_draw("+c.now===0")
    loc('#load').set_input_files(archive)
    wait_draw("+c.now===6525000 && +c.events===1")
    expect(loc('#note')).to_contain_text('已校验文件')
    ready()
    loc('#demo').click()
    wait_draw("+c.now===3000000 && +c.events===1")
    channel('display')
    loc('#division').select_option('0.5')
    loc('#offset').fill('1')
    loc('#offset').blur()
    loc('#timebase').select_option('0.2')
    expect(loc('#time')).to_have_text('3.000 ms')
    check(int(loc('#plot').get_attribute('data-samples'))==len(original)-2,'view change affected data')
    channel('trigger')
    loc('#edge').select_option('down')
    loc('#threshold').fill('0.5')
    loc('#power').click()
    wait_draw("+c.events===2")
    loc('#arm').click()
    expect(loc('#triggerStatus')).to_have_text('单次已触发',timeout=10000)
    ok()
    report['errors']=errors
    check(report['performance']['p95_ms']<=200,report['performance']['p95_ms'])


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=ROOT/'work'/'bench-acceptance')
    args=parser.parse_args()
    out=args.out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    with local_server() as root,sync_playwright() as api:
        b=api.chromium.launch(channel='msedge',headless=True)
        page=b.new_page(viewport=dict(width=1440,height=900),accept_downloads=True)
        report=dict(browser=b.version,os=platform.platform(),python=platform.python_version(),
                    cpu=platform.processor(),memory=psutil.virtual_memory().total)
        try:
            run(page,root,out,report)
            report['passed']=True
        except Exception:
            report['passed']=False
            page.screenshot(path=out/'failure.png',full_page=True)
            print(page.locator('body').inner_text()[-1350:])
            raise
        finally:
            (out/'browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
            b.close()
    print('Bench OK',json.dumps({k:v for k,v in report['performance'].items() if k!='events'},indent=2))


if __name__=='__main__':
    main()
