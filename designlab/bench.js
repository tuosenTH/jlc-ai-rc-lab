import {Scope, channels, fmt, duration, crossing, valueAt, nearest, eventText, bases, divisions, readView} from './scope.js'

const $=id=>document.getElementById(id)
const $$=sel=>Array.from(document.querySelectorAll(sel))
const scope=new Scope($('plot'),$('readPoint'))
const end=100000000, maxBatch=5000000
let job=null, reference=null, history=[], nextVersion=1, running=false, locked=false
let pending=null, inFlight=null, timer=0, rateTime=0, rateNs=0
let panel='adjust', instrument='measure', checked=''
const trace=(name,txt)=>{$(name).textContent=txt}
const note=txt=>trace('note',txt)
const problem=e=>{
  $('error').hidden=false
  trace('error',e.message||String(e))
}
const clear=()=>{$('error').hidden=true}
const button=(text,action)=>{
  const b=document.createElement('button')
  b.textContent=text; b.onclick=action
  return b
}
const specLabel=p=>p.kind==='RC'?fmt(p.c_F*1e6)+' µF':fmt(p.l_H)+' H'
const sourceLabel={step:'阶跃',sine:'正弦',pulse:'窄脉冲'}
const version=j=>'V'+j.id
const summary=j=>version(j)+' · '+j.settings.kind+' · '+fmt(j.settings.r_ohm/1000)+' kΩ / '+specLabel(j.settings)
  +' · '+sourceLabel[j.settings.source]+' · '+duration(j.now_ns/1e6)
const pointText=(r,k)=>r?fmt(valueAt(r,k),6)+' '+channels[k].unit:'—'
const beforeAfter=(e,k)=>fmt(valueAt(e.before,k),6)+' → '+fmt(valueAt(e.after,k),6)
const cmds=j=>j.events.map(e=>'@ '+e.at_ns+' ns   '+e.commands.join(' | ')).join('\n')
const logText=j=>[j.netlist,'',cmds(j),'',j.diagnostics.join('\n'),j.engine+'  '+j.revision,
  'ngspice 原始点 '+j.samples+'，回调 '+j.callbacks+'，另含零初值与事件右极限。'].join('\n')

async function request(body,keepalive=false) {
  const reply=await fetch('/bench/advance',{method:'POST',headers:{'Content-Type':'application/json','X-RC-Lab':'bench'},
    body:JSON.stringify(body),keepalive})
  const data=await reply.json()
  if (!reply.ok || data.error) throw Error(data.error || '无法求解，请检查服务。')
  return data
}
async function closeJob(j) {
  if (j?.session && !j.done) {
    const token=j.session
    j.session=null
    try {await request({session:token,stop:true},true)} catch {}
  }
}
function accept(j,reply) {
  if (j.revision && j.revision!==reply.revision) throw Error('网表版本发生变化，已拒绝追加。')
  if (!j.revision) {
    for (const k of ['revision','settings','columns','netlist','diagnostics','engine']) j[k]=reply[k]
  }
  for (const k of ['session','serial','now_ns','samples','callbacks','controls','done']) j[k]=reply[k]
  for (const row of reply.rows) j.rows.push(row)
  j.events.push(...reply.events)
}
const recipe=j=>({
  settings:j.settings, revision:j.revision, until_ns:j.now_ns,
  events:j.events.map(({at_ns,change})=>({at_ns,change})),
  breaks:j.breaks.filter(t=>t<j.now_ns), id:j.id, label:j.label,
  last:j.rows.at(-1), samples:j.samples
})
function validateSpec(s) {
  if (!s || !s.settings || !Number.isInteger(s.until_ns) || s.until_ns<0 || s.until_ns>end
      || !Array.isArray(s.events) || s.events.length>2000 || !Array.isArray(s.breaks) || s.breaks.length>12000
      || s.events.some((e,i)=>!Number.isInteger(e?.at_ns) || e.at_ns<0 || e.at_ns>s.until_ns
        || (i && e.at_ns<s.events[i-1].at_ns))
      || s.breaks.some((t,i)=>!Number.isInteger(t) || t<=0 || t>=s.until_ns || (i && t<=s.breaks[i-1])))
    throw Error('实验文件中有无效的时间或事件。')
}
async function solve(s) {
  validateSpec(s)
  const j={rows:[], events:[], breaks:[], now_ns:0}
  let index=0, b=0
  try {
    do {
      // Retain original pause locations instead of adding arbitrary stops on replay.
      let limit=Math.min(s.until_ns,j.now_ns+maxBatch)
      const batch=[]
      while (b<s.breaks.length && s.breaks[b]<=limit) batch.push(s.breaks[b++])
      if (limit<s.until_ns && batch.length) limit=batch.pop()
      const events=[]
      while (index<s.events.length && s.events[index].at_ns<=limit) events.push(s.events[index++])
      j.breaks.push(...batch)
      if (limit<s.until_ns) j.breaks.push(limit)
      const base=j.session ? identity(j) : {settings:s.settings}
      const response=await request({...base, until_ns:limit, events, breaks:batch})
      accept(j,response)
      if (s.revision && j.revision!==s.revision) throw Error('保存的电路版本与当前求解模板不一致。')
    } while (j.now_ns<s.until_ns)
    if (s.last) {
      if (s.last.length!==5 || s.last.some((v,i)=>!Number.isFinite(v) || Math.abs(v-j.rows.at(-1)[i])>(i===3?1e-6:.001)))
        throw Error('复算终点与存档不一致，未替换原实验。')
    }
    if (s.trace_sha256 && (s.samples!==j.samples || await digest(j.rows)!==s.trace_sha256))
      throw Error('重算样点与存档不一致，原实验已保留。请检查求解器版本。')
    return j
  } catch (e) {await closeJob(j);throw e}
}
const identity=j=>({session:j.session,serial:j.serial,revision:j.revision})
function freeze(j) {
  return {...j, session:null, rows:j.rows.slice(),events:j.events.slice(),breaks:j.breaks.slice()}
}
function preserve(j) {
  if (!j?.now_ns && !j?.events.length) return
  reference=freeze(j)
  history=[reference,...history].slice(0,4)
}
function compare(a,b) {
  let maxV=0, maxI=0
  if (a.rows.length!==b.rows.length) throw Error('重放样点数发生变化，保留原实验。')
  for (let i=0;i<a.rows.length;i++) {
    const x=a.rows[i],y=b.rows[i]
    if (Math.abs(x[0]-y[0])>1e-13) throw Error('重放时间轴不一致，保留原实验。')
    maxV=Math.max(maxV,Math.abs(x[2]-y[2]))
    maxI=Math.max(maxI,Math.abs(x[3]-y[3]))
  }
  if (maxV>.001 || maxI>1e-6) throw Error('重放差异超过 1 mV 或 1 µA，保留原实验。')
  return '重放 '+a.rows.length+' 行，最大输出电压差 '+fmt(maxV*1e3,6)+' mV，最大电流差 '+fmt(maxI*1e6,6)+' µA。'
}
function pause() {
  running=false
  clearTimeout(timer)
  trace('rate','')
  status()
}
async function settle() {
  pause()
  while (inFlight || pending) await (inFlight || tick())
}
async function exclusive(action) {
  if (locked) return
  locked=true
  clear()
  try {
    await settle()
    status()
    await action()
  } catch(e) {problem(e)}
  finally {locked=false;status();draw()}
}
async function replace(s,label,{keep=false,replay=false,view=null}={}) {
  const fresh=await solve(s)
  try {
    checked=replay?compare(job,fresh):''
    if (keep) preserve(job)
    const old=job
    fresh.id=replay?old.id:nextVersion++
    fresh.label=label
    job=fresh
    scope.trigger=null
    if (view) scope.v=readView(view)
    else if (!replay) {
      scope.v=readView(null)
      scope.fit(Math.max(3,job.now_ns/1e6))
      if (job.settings.source==='pulse') {
        scope.v.visible=[true,false,true,false];scope.v.meter=2
      }
    }
    resetFields()
    if (!replay && !view) choose('adjust')
    note(checked || label)
    draw()
    await closeJob(old)
  } catch(e) {await closeJob(fresh);throw e}
}
function startSpec(settings,until_ns=0,events=[]) {
  return {settings,until_ns,events,breaks:[]}
}
function demo() {
  return exclusive(async()=>{
    await replace(startSpec({},3000000,[{at_ns:1000000, change:{r_ohm:2000}}]),'1 ms 换阻示例 · 已算至 3 ms',{keep:true})
    reference=null
    choose('measure')
  })
}

function status() {
  const done=job?.done, ready=!!job && !locked
  const stopped=!job?.session && !done
  const state=!job?'正在加载':locked?'求解中':done?'已到终点':stopped?'已停止':running?'运行中':job.now_ns?'已暂停':'就绪'
  if ($('state').textContent!==state) trace('state',state)
  $('state').classList.toggle('on',running)
  $('run').classList.toggle('active',running)
  $('run').querySelector('use').setAttribute('href',running?'#pause':'#play')
  $('run').querySelector('span').textContent=running?'暂停':job&&stopped?'重放':'运行'
  $('run').disabled=!ready || done
  for (const id of ['step','power','applySource','resistance','arm','stop']) $(id).disabled=!ready || done || stopped
  for (const el of $$('[data-r]')) el.disabled=!ready || done || stopped
  for (const id of ['timed','reset','recalc','records','csv','pin','save','replay','kind']) $(id).disabled=!ready
  $('pin').disabled ||= !job?.now_ns
  $('demo').disabled=$('open').disabled=locked
  $('step').disabled ||= running || !!inFlight
}
function checkTrigger(rows,prev) {
  const t=scope.trigger
  if (!t || t.complete) return
  if (t.hit===null) for (const row of rows) {
    const hit=crossing(prev,row,t.k,t.level,t.up)
    if (hit!==null) { t.hit=hit;break }
    prev=row
  }
  if (t.hit!==null) {
    const start=Math.max(0,t.hit-t.pre*scope.span)
    if (job.now_ns/1e6>=start+scope.span-1e-10) {
      scope.v.left=start;scope.v.follow=false;t.complete=true;pause()
    }
  }
}
function schedule(delay) {
  clearTimeout(timer)
  timer=setTimeout(tick,delay)
}
function tick(step=false) {
  if (inFlight) return inFlight
  if (!job?.session || job.done) {pending=null;return}
  if (!running&&!pending&&!step) return
  const change=pending
  pending=null
  const at=performance.now()
  const increment=step?25000:running?Number($('speed').value):0
  const until_ns=Math.min(end,job.now_ns+increment)
  const prev=job.rows.at(-1)
  inFlight=(async()=>{
    try {
      const response=await request({...identity(job),until_ns,change})
      if (job.now_ns>0 && until_ns>job.now_ns && job.breaks.at(-1)!==job.now_ns) job.breaks.push(job.now_ns)
      accept(job,response)
      checked=''
      checkTrigger(response.rows,prev)
      if (job.done) {pending=null;pause()}
      const elapsed=performance.now()-rateTime
      if (running && elapsed>500) {
        trace('rate',fmt((job.now_ns-rateNs)/1000/elapsed,2)+' ms/s')
        rateTime=performance.now();rateNs=job.now_ns
      }
      draw()
      // Expose a paint receipt only after the canvas has been drawn with this solver batch.
      if (response.events.length) {
        $('plot').dispatchEvent(new CustomEvent('sampledrawn',{detail:{
          at_ns:response.events.at(-1).at_ns, until_ns, count:response.samples,
          change:response.events.at(-1).change, first:response.rows.find(r=>r[0]>response.events.at(-1).at_ns/1e9+1e-14)
        }}))
      }
    } catch(e) {
      pause()
      pending=null
      await closeJob(job)
      problem(e)
    } finally {
      inFlight=null
      if (running || pending) schedule(running?Math.max(1,50-(performance.now()-at)):0)
      status()
    }
  })()
  return inFlight
}
function run() {
  if (locked || !job || job.done) return
  if (!job.session) {
    exclusive(()=>replace(recipe(job),job.label,{replay:true}))
    return
  }
  if (running) { pause();if (pending) schedule(0);return }
  clear()
  if (scope.trigger?.complete) scope.trigger=null
  scope.v.follow=true
  running=true
  rateNs=job.now_ns;rateTime=performance.now()
  status()
  schedule(0)
}
function adjust(values) {
  if (locked || !job?.session || job.done) return
  clear()
  pending={...pending,...values}
  // Coalesce fast drags at the next solver tick. A pointer must not accelerate time.
  if (!running) schedule(0)
}
function changeR(value) {
  if (!Number.isFinite(value) || value<100 || value>10000) {
    problem(Error('R1 可调范围为 0.1 至 10 kΩ。'));return
  }
  const r=Math.round(value*1000)/1000
  if (r===(pending?.r_ohm??job.controls.r_ohm) && !inFlight) return
  dial(r)
  adjust({r_ohm:r})
}
$('run').onclick=run
$('step').onclick=()=>{if (!running&&!locked) tick(true)}
$('demo').onclick=demo
$('stop').onclick=()=>exclusive(async()=>{
  await closeJob(job)
  scope.trigger=null
  note('已释放求解进程，波形仍可查看。重放后可继续。')
})
$('timed').onclick=()=>exclusive(async()=>{
  trace('startFrom','起始条件　'+summary(job).split(' · ').slice(1,-1).join(' · '))
  $('switchR').value=job.settings.r_ohm===2000?1:2
  $('schedule').showModal()
})
$('timing').oninput=()=>$('finishMs').setCustomValidity('')
$('timing').onsubmit=e=>{
  e.preventDefault()
  const at_ns=Math.round(+$('switchMs').value*1e6), end_ns=Math.round(+$('finishMs').value*1e6)
  if (at_ns>=end_ns) {
    $('finishMs').setCustomValidity('结束时刻必须晚于换阻时刻。')
    $('finishMs').reportValidity()
    return
  }
  $('schedule').close()
  const change={r_ohm:+$('switchR').value*1000}
  exclusive(()=>replace(startSpec(job.settings,end_ns,[{at_ns,change}]),'定时换阻 · '+duration(at_ns/1e6),{keep:true}))
}
$('reset').onclick=()=>exclusive(async()=>{
  const initial=job.settings
  await replace(startSpec(initial),'已复位 · 零初值',{keep:true})
  reference=null
})
$('kind').onchange=()=>exclusive(async()=>{
  const kind=$('kind').value
  await replace(startSpec({kind},3000000,[{at_ns:1000000,change:{r_ohm:2000}}]),kind+' · 1 ms 换阻',{keep:true})
  reference=null;choose('measure')
})
$('power').onclick=()=>adjust({enabled:!(pending?.enabled??job.controls.enabled)})
$('resistance').onchange=e=>changeR(e.target.valueAsNumber*1000)
$('resistance').onkeydown=e=>{if(e.key==='Enter') e.target.blur()}
for (const el of $$('[data-r]')) el.onclick=()=>changeR(+el.dataset.r)
document.addEventListener('keydown',e=>{
  if (e.target.closest('input,select,button,[role=slider],dialog,[role=button]') || e.ctrlKey || e.altKey || e.metaKey) return
  if (e.code==='Space') {e.preventDefault();run()}
  if (e.code==='ArrowRight') {e.preventDefault();$('step').click()}
})

const theta=r=>Math.log10(r/100)*135-135
function xy(deg,r) {
  const a=deg*Math.PI/180
  return [80+r*Math.sin(a),77-r*Math.cos(a)]
}
function dial(r) {
  const a=theta(r)
  $('wheel').style.setProperty('--angle',a+'deg')
  $('arc').setAttribute('d','M'+xy(-135,56)+' A56 56 0 '+(a>45?1:0)+' 1 '+xy(a,56))
  $('dial').setAttribute('aria-valuenow',r)
  $('dial').setAttribute('aria-valuetext',fmt(r/1000,6)+' kΩ')
  if (document.activeElement!==$('resistance')) $('resistance').value=fmt(r/1000,6)
}
const knob=$('dial')
for(let i=0;i<=54;i++){
  const angle=-135+i*5
  const tick=document.createElementNS('http://www.w3.org/2000/svg','path')
  tick.setAttribute('d','M'+xy(angle,61)+'L'+xy(angle,i%9?66:71))
  tick.setAttribute('stroke',i%9?'#8ca0b2':'#2d5271')
  tick.setAttribute('stroke-width',i%9?'1.2':'2')
  $('notches').append(tick)
}
let drag=null
knob.onpointerdown=e=>{
  if (!job?.session || locked || job.done) return
  knob.setPointerCapture(e.pointerId)
  drag={r:job.controls.r_ohm,x:e.clientX,y:e.clientY}
}
knob.onpointermove=e=>{
  if (!drag) return
  const exponent=(e.clientX-drag.x+drag.y-e.clientY)/(e.shiftKey?700:145)
  changeR(Math.min(10000,Math.max(100,10*Math.round(drag.r*10**exponent/10))))
}
knob.onlostpointercapture=()=>{drag=null}
function nudge(amount) {
  if (!job?.session || locked || job.done) return
  changeR(Math.min(10000,Math.max(100,+knob.getAttribute('aria-valuenow')+amount)))
}
knob.onwheel=e=>{e.preventDefault();nudge((e.shiftKey?10:100)*-Math.sign(e.deltaY))}
knob.onkeydown=e=>{
  if (e.key.startsWith('Arrow')) {
    e.preventDefault()
    nudge((e.shiftKey?10:100)*(['ArrowLeft','ArrowDown'].includes(e.key)?-1:1))
  }
}

function choose(id) {
  const side=$(id).parentElement
  for (const element of side.querySelectorAll('.panel')) element.hidden=element.id!==id
  for (const nav of side.querySelectorAll('[data-panel]')) nav.setAttribute('aria-pressed',nav.dataset.panel===id)
  if (side.classList.contains('controls')) {
    panel=id
    if (job && id==='stimulus') stimulusFields()
  } else {
    instrument=id
    scope.showCursors=id==='cursors'
  }
  draw()
}
for (const el of $$('[data-panel]')) el.onclick=()=>choose(el.dataset.panel)
for (const group of $$('#schematic g[role]')) {
  group.onkeydown=e=>{if(e.key==='Enter'||e.code==='Space') { e.preventDefault();group.onclick() }}
  group.onclick=()=>{
    if (!job) return
    if (group.dataset.probe!==undefined) {
      const k=+group.dataset.probe
      scope.v.visible[k]=true;scope.v.meter=k
      $('meter').value=k;choose('measure')
    } else {
      choose(group.id==='srcPart'?'stimulus':'spec')
      $(group.id==='srcPart'?'source':group.id==='resPart'?'baseR':'react').focus()
    }
  }
}
function stimulusFields() {
  const p=job.controls
  $('source').value=p.source
  $('freq').value=p.freq_Hz
  $('level').value=p.input_V
  $('width').value=p.pulse_us
  updateSource()
}
function updateSource() {
  const src=$('source').value
  $('freqLine').hidden=$('phaseLine').hidden=$('freq').disabled=src!=='sine'
  $('pulseLine').hidden=$('width').disabled=src!=='pulse'
  const reset=src!==job.controls.source || (src==='pulse' && +$('width').value!==job.controls.pulse_us)
  trace('stimNote',src==='pulse'?'周期 1 ms，延时 50 µs，边沿 0.1 µs。修改脉宽从零重算。':
    reset?'切换波形将从零初值重算，保留原波形。':'幅值与频率在本次实验的断点生效。')
  trace('applySource',reset?'切换并重算':'应用到当前时刻')
}
$('source').onchange=updateSource
$('width').oninput=updateSource
$('stimulus').onsubmit=e=>{
  e.preventDefault()
  const p=job.controls, source=$('source').value
  const input_V=+$('level').value, freq_Hz=+$('freq').value, pulse_us=+$('width').value
  if (source!==p.source || (source==='pulse' && pulse_us!==p.pulse_us)) {
    const cfg={...p,source,input_V,enabled:true}
    if (source==='sine') cfg.freq_Hz=freq_Hz
    if (source==='pulse') cfg.pulse_us=pulse_us
    exclusive(()=>replace(startSpec(cfg,Math.max(3000000,job.now_ns)),sourceLabel[source]+' · 新实验',{keep:true}))
  } else {
    const change=input_V===p.input_V?{}:{input_V}
    if (source==='sine') Object.assign(change,{freq_Hz, phase:$('phase').value})
    if (source==='sine' && freq_Hz===p.freq_Hz && change.phase==='keep') {
      delete change.freq_Hz;delete change.phase
    }
    if (!Object.keys(change).length) {note('信号源参数未改变。');return}
    adjust(change)
    note('按当前仿真时刻调整信号。')
  }
}
$('spec').onsubmit=e=>{
  e.preventDefault()
  const p={...job.settings,r_ohm:+$('baseR').value*1000}
  if (p.kind==='RC') p.c_F=+$('react').value/1e6
  else p.l_H=+$('react').value
  exclusive(()=>{
    const spec=startSpec(p,job.now_ns||3000000)
    // Keep the former control times as measurement points, without applying the changes.
    spec.breaks=Array.from(new Set(job.events.map(e=>e.at_ns).filter(t=>t>0 && t<spec.until_ns)))
    return replace(spec,'器件规格已更换 · 原波形为虚线',{keep:true})
  })
}

const metricNames=['峰峰值','有效值','平均值','最大值','频率','上升时间']
for (let i=0;i<metricNames.length;i++) {
  const cell=document.createElement('div'), dt=document.createElement('dt'), dd=document.createElement('dd')
  dt.textContent=metricNames[i]
  dd.id='metric'+i
  cell.append(dt,dd);$('measurements').append(cell)
}
function metrics(result) {
  if (!result) return
  const unit=channels[scope.v.meter].unit
  const values=[result.pp,result.rms,result.mean,result.max].map(x=>Number.isFinite(x)?fmt(x,5)+' '+unit:'—')
  values.push(result.hz?fmt(result.hz,2)+' Hz':'—',result.rise!==undefined?duration(result.rise):'—')
  values.forEach((x,i)=>trace('metric'+i,x))
  $('measurements').title='时窗内未捕获两个上升沿时，频率留空。时间加权均值与有效值使用原始样点。RC 阶跃的上升时间取输入幅值的 10% 至 90%，其余取时窗内摆幅的 10% 至 90%。'
}
function selectNumber(id,value) {
  for (const option of $(id).options) if (+option.value===value) {$(id).value=option.value;break}
}
for (const [k,c] of channels.entries()) {
  const el=button((k+1)+' '+c.name,()=>{
    const v=scope.v
    if (v.visible[k] && v.visible.filter(Boolean).length===1) return
    v.visible[k]=!v.visible[k]
    if (v.visible[k]) v.meter=k
    else if (v.meter===k) v.meter=v.visible.findIndex(Boolean)
    $('meter').value=v.meter
    draw()
  })
  el.style.setProperty('--trace',c.color)
  el.title='CH'+(k+1)+' · '+c.title+'，点击显示或隐藏'
  el.dataset.channel=k
  $('channels').append(el)
  for (const id of ['meter','trigChan','cursorChan','vertical'])
    $(id).add(new Option('CH'+(k+1)+' · '+c.name,k))
}
for (const base of bases) $('timebase').add(new Option(duration(base)+'/格',base))
function verticalFields(){
  const k=+$('vertical').value
  $('division').replaceChildren(new Option('自动',0))
  for (const d of divisions) $('division').add(new Option(d+' '+channels[k].unit+'/格',d))
  $('division').value=scope.v.div[k];$('offset').value=scope.v.offset[k]
}
function resetFields() {
  const p=job.settings,v=scope.v
  $('kind').value=p.kind
  $('baseR').value=fmt(p.r_ohm/1e3,6)
  $('react').value=fmt(p.kind==='RC'?p.c_F*1e6:p.l_H,8)
  trace('reactLabel',p.kind==='RC'?'C1 电容量 (µF)':'L1 电感量 (H)')
  trace('storeName',p.kind==='RC'?'C1':'L1')
  trace('storeValue',specLabel(p))
  trace('advice','运行中转动旋钮，保留'+(p.kind==='RC'?'电容电压':'电感电流')+'。关闭信号后输入接地。')
  $('storage').setAttribute('d',p.kind==='RC'?'M510 114v10m-23 0h46m-46 10h46m-23 0v16':
    'M510 114V92c-21 0-21 18 0 18c-21 0-21 18 0 18c-21 0-21 18 0 18c-21 0-21 18 0 18v-14')
  $('srcIcon').setAttribute('d',p.source==='sine'?'M127 128q10-26 19 0t19 0':p.source==='pulse'?
    'M127 138h10v-20h15v20h11':'M129 138h15v-20h19')
  trace('engine',(job.diagnostics.find(x=>x.includes('shared library'))?.match(/ngspice-\d+/)?.[0]||'ngspice')+' · 本机仿真')
  $('engine').title=job.diagnostics.join('\n')
  stimulusFields()
  $('timebase').value=v.base
  $('meter').value=v.meter;$('cursorChan').value=v.cursorChan
  $('trigChan').value=v.triggerChan;$('edge').value=v.edge
  $('threshold').value=v.threshold;selectNumber('pre',v.pre)
  $('thrLabel').querySelector('span').textContent='电平 ('+channels[v.triggerChan].unit+')'
  verticalFields()
}
function cursorRead() {
  const v=scope.v,k=v.cursorChan
  for (let i=0;i<2;i++) {
    const el=$(i?'curB':'curA')
    if (el!==document.activeElement) el.value=v.cursor[i]
  }
  const [a,b]=v.cursor.map(t=>nearest(job.rows,t))
  const delta=a&&b?'Δt '+fmt((b[0]-a[0])*1e3,6)+' ms\nΔ'+(k===1?'I':'U')+' '+fmt(valueAt(b,k)-valueAt(a,k),6)+' '+channels[k].unit:'游标超出已算范围'
  trace('cursorRead','A  '+pointText(a,k)+'\nB  '+pointText(b,k)+'\n'+delta)
}
function draw() {
  if (!job) return
  const p=job.controls, v=scope.v, row=job.rows.at(-1)
  trace('time',(job.now_ns/1e6).toFixed(3)+' ms')
  trace('version',version(job))
  trace('points',job.samples.toLocaleString('zh-CN')+' 点')
  trace('tau','τ = '+duration(1000*(p.kind==='RC'?p.r_ohm*p.c_F:p.l_H/p.r_ohm)))
  trace('rLabel','R1　'+fmt(p.r_ohm/1000,6)+' kΩ')
  trace('srcLabel',fmt(p.enabled?p.input_V:0)+' V')
  trace('vRead',row[2].toFixed(4)+' V')
  trace('iRead','I(R1)  '+(row[3]*1e3).toFixed(4)+' mA')
  trace('sourceStatus',sourceLabel[p.source]+' · '+fmt(p.input_V)+' V'+(p.source==='sine'?' · '+fmt(p.freq_Hz)+' Hz':''))
  $('power').setAttribute('aria-checked',p.enabled)
  $('power').querySelector('span').textContent=p.enabled?'接通':'接地'
  for (const el of $$('[data-r]')) el.setAttribute('aria-pressed',+el.dataset.r===p.r_ohm)
  if (!pending?.r_ohm) dial(p.r_ohm)
  trace('count',job.events.length)
  for (const el of $$('[data-channel]')) el.setAttribute('aria-pressed',v.visible[+el.dataset.channel])
  $('ref').hidden=!reference
  if (reference) trace('ref','虚线 '+version(reference)+' ×')
  $('follow').setAttribute('aria-pressed',v.follow)
  $('timebase').value=v.base
  const t=scope.trigger
  trace('triggerStatus',!t?(v.follow?'滚动':'回看'):t.complete?'单次已触发':t.hit!==null?'触发后采集':job.done?'未触发':'等待触发')
  metrics(scope.draw(job,reference))
  if (scope.showCursors) cursorRead()
  const event=job.events.at(-1)
  const message=event?duration(event.at_ns/1e6)+'　'+eventText(event)+'\n'+(p.kind==='RC'?
    '电流 '+beforeAfter(event,1)+' mA':'电压 '+beforeAfter(event,0)+' V'):'还没有调节记录 · 查看网表'
  trace('eventRead',message)
  $('plot').dataset.version=job.id
  $('plot').dataset.now=job.now_ns
  $('plot').dataset.samples=job.samples
  $('plot').dataset.events=job.events.length
}
scope.redraw=draw
new ResizeObserver(draw).observe($('plot'))
$('meter').onchange=e=>{scope.v.meter=+e.target.value;draw()}
$('cursorChan').onchange=e=>{scope.v.cursorChan=+e.target.value;draw()}
for (const [i,id] of ['curA','curB'].entries()) $(id).oninput=e=>{
  const val=e.target.valueAsNumber
  if (val>=0&&val<=100) {scope.v.cursor[i]=val;draw()}
}
$('timebase').onchange=e=>{scope.v.base=+e.target.value;draw()}
$('fit').onclick=()=>{scope.fit(Math.max(job.now_ns,reference?.now_ns||0)/1e6||3);draw()}
$('follow').onclick=()=>{scope.v.follow=!scope.v.follow;draw()}
$('vertical').onchange=verticalFields
$('division').onchange=e=>{scope.v.div[+$('vertical').value]=+e.target.value;draw()}
$('offset').onchange=e=>{
  const val=e.target.valueAsNumber
  if (val>=-4&&val<=4) scope.v.offset[+$('vertical').value]=val
  verticalFields();draw()
}
$('autoScale').onclick=()=>{scope.v.div.fill(0);scope.v.offset.fill(0);verticalFields();draw()}
function triggerFields() {
  const v=scope.v
  v.triggerChan=+$('trigChan').value;v.edge=$('edge').value
  v.pre=+$('pre').value
  if (Number.isFinite($('threshold').valueAsNumber)) v.threshold=+$('threshold').value
  $('thrLabel').querySelector('span').textContent='电平 ('+channels[v.triggerChan].unit+')'
}
for(const id of ['trigChan','edge','pre','threshold']) $(id).onchange=triggerFields
$('arm').onclick=()=>{
  triggerFields()
  if (!Number.isFinite($('threshold').valueAsNumber)) {problem(Error('请填写触发电平。'));return}
  const v=scope.v
  scope.trigger={k:v.triggerChan,up:v.edge==='up',level:v.threshold,pre:v.pre,hit:null,complete:false}
  v.visible[v.triggerChan]=true;v.follow=true
  if(!running) run()
  draw()
}
$('cancelTrigger').onclick=()=>{scope.trigger=null;scope.v.follow=true;draw()}
$('pin').onclick=()=>{preserve(job);note('当前波形已保留。仍可继续运行或更换规格。');draw()}
$('ref').onclick=()=>{reference=null;draw()}

function download(name,data,type) {
  const url=URL.createObjectURL(new Blob([data],{type}))
  const link=document.createElement('a')
  link.href=url;link.download='RC-Lab-'+version(job)+'-'+name;link.click()
  setTimeout(()=>URL.revokeObjectURL(url),30000)
}
$('csv').onclick=()=>{
  const lines=[job.columns.join(',')+',kind']
  let event=0
  for (const [i,row] of job.rows.entries()) {
    const side=i===0?'initial':row[0]===job.rows[i-1][0]?'right_limit_'+(++event):'ngspice'
    lines.push(row.join(',')+','+side)
  }
  download('waveform.csv',lines.join('\r\n'),'text/csv')
}
$('netDownload').onclick=()=>{
  const lines=[job.netlist,'','* Commands executed after loading the deck']
  let wasRun=false
  const stops=Array.from(new Set([0,...job.breaks,...job.events.map(e=>e.at_ns),job.now_ns])).sort((a,b)=>a-b)
  for (const ns of stops) {
    if (ns>0) {
      if (ns<end) lines.push('stop when time = '+ns/1e9)
      lines.push(wasRun?'resume':'run')
      wasRun=true
      if (ns<end) lines.push('delete all')
    }
    for (const e of job.events.filter(ev=>ev.at_ns===ns)) lines.push(...e.commands)
  }
  download('netlist-and-commands.txt',lines.join('\r\n'),'text/plain')
}
async function digest(payload) {
  const hash=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify(payload)))
  return Array.from(new Uint8Array(hash),x=>x.toString(16).padStart(2,'0')).join('')
}
$('save').onclick=()=>exclusive(async()=>{
  const state={format:'rc-lab-bench/1',current:recipe(job),history:history.map(j=>recipe(j)),
    reference:history.indexOf(reference),view:structuredClone(scope.v),panel,instrument,speed:+$('speed').value,
    engine:job.engine,netlist:job.netlist,commands:cmds(job),diagnostics:job.diagnostics}
  for (const [i,j] of [job,...history].entries()) {
    const item=i===0?state.current:state.history[i-1]
    item.trace_sha256=await digest(j.rows)
  }
  const checksum=await digest(state)
  download('experiment.json',JSON.stringify({state,sha256:checksum}),'application/json')
  note('已保存可重放实验，打开时重新求解。')
})
$('open').onclick=()=>$('load').click()
$('load').onchange=()=>{
  const file=$('load').files[0]
  $('load').value=''
  if (!file) return
  exclusive(async()=>{
    if (file.size>8*1024**2) throw Error('实验文件大于 8 MiB。')
    const {state:s,sha256}=JSON.parse(await file.text())
    if (s?.format!=='rc-lab-bench/1' || !Array.isArray(s.history) || s.history.length>4 ||
        await digest(s)!==sha256) throw Error('格式或文件摘要不符，未加载。')
    if (!Number.isInteger(s.reference) || s.reference < -1 || s.reference>=s.history.length)
      throw Error('历史索引无效，原实验已保留。')
    for (const spec of [s.current,...s.history]) {
      validateSpec(spec)
      if (!Number.isSafeInteger(spec.id) || spec.id<1 || !spec.revision || !Array.isArray(spec.last) || !/^[a-f0-9]{64}$/.test(spec.trace_sha256))
        throw Error('实验版本或校验点缺失。')
    }
    const restored=[]
    for (const item of s.history) {
      const old=await solve(item)
      await closeJob(old)
      old.id=item.id;old.label='已复算的历史'
      restored.push(old)
    }
    await replace(s.current,'已打开并重新求解',{view:s.view})
    job.id=s.current.id
    history=restored;reference=history[s.reference]||null
    nextVersion=Math.max(nextVersion,job.id+1,...history.map(j=>j.id+1))
    if (['adjust','stimulus','spec'].includes(s.panel)) choose(s.panel)
    if (['measure','display','trigger','cursors'].includes(s.instrument)) choose(s.instrument)
    selectNumber('speed',s.speed)
    note('已校验文件并复算当前波形及 '+history.length+' 条历史。')
  })
}
function records() {
  const body=$('eventList')
  body.replaceChildren()
  for (const e of job.events) {
    const tr=body.insertRow()
    for (const text of [duration(e.at_ns/1e6),eventText(e),beforeAfter(e,0),beforeAfter(e,1)])
      tr.insertCell().textContent=text
  }
  if (!job.events.length) {
    const cell=body.insertRow().insertCell()
    cell.colSpan=4;cell.textContent='未调节，沿用起始网表。'
  }
  trace('logVersion',summary(job))
  trace('netlist',logText(job))
  trace('replayResult',checked || '断点两侧共用同一个储能状态。右侧值按新参数和欧姆定律计算。')
  const container=$('historyList')
  container.replaceChildren()
  for (const old of history) {
    const div=document.createElement('div'), label=document.createElement('span')
    label.textContent=summary(old)
    div.append(label,button('叠加',()=>{
      reference=old;$('log').close();scope.fit(Math.max(job.now_ns,old.now_ns)/1e6);draw()
    }),button('恢复',()=>{
      $('log').close()
      exclusive(()=>replace(recipe(old),'已从 '+version(old)+' 恢复并重新求解',{keep:true}))
    }))
    container.append(div)
  }
  if (!history.length) container.textContent='保留曲线或更换规格后，可以在这里叠加或恢复。'
}
$('records').onclick=$('eventRead').onclick=()=>exclusive(async()=>{records();$('log').showModal()})
$('replay').onclick=()=>exclusive(async()=>{
  await replace(recipe(job),job.label,{replay:true})
  records()
})
$('help').onclick=()=>$('about').showModal()
for (const el of $$('.close')) el.onclick=()=>el.closest('dialog').close()
window.addEventListener('pagehide',()=>{pause();closeJob(job)})
window.addEventListener('pageshow',e=>{
  if (e.persisted && job && !job.done) exclusive(()=>replace(recipe(job),job.label,{replay:true}))
})
document.addEventListener('visibilitychange',()=>{if(document.hidden && running) pause()})
demo()
