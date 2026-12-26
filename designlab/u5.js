const $=id=>document.getElementById(id), paper=$('paper'), plot=$('plot')
const focusView=[320,-502,415,270], whole=[-12,-837,1194,849]
const presets={A:[10,20],B:[15,20],C:[20,20],D:[20,30]}
const channels={TP6:2,TP7:3,TP8:1}, names=Object.keys(channels)
const colors=['#6dc9ff','#c4a2ff','#ff9664','#53e0bc','#ffe28d']
const ports=['CH1','CH2','CH3','COM'], points={}
function initial(){
  return {edit:{R15:10,R4:20,model:'TL072',load:true},view:[...focusView],index:-1,
    probes:[...names],instrument:null,hidden:false,wires:{CH1:null,CH2:null,CH3:null,COM:null},
    trace:'TP8',cursor:.00275,route:'probe'}
}
let reference=false
let s=initial(),sheet,history=[],records=[],busy=false,selected=null,highlight=false,pan=null,graphArea
const current=()=>records[s.index]
const fmt=(n,d=3)=>Number(n).toFixed(d)
const group=e=>Object.keys(presets).find(k=>presets[k][0]===e.R15&&presets[k][1]===e.R4)||'自定'
const color=i=>colors[(Object.keys(presets).indexOf(group(records[i].edit))+5)%5]
const match=(a,b)=>['R4','R15','load','model'].every(k=>a[k]===b[k])
const active=()=>current()&&match(s.edit,current().edit)
function notice(text,warn=false){$('status').textContent=text;$('status').classList.toggle('warn',warn)}
function show(title,txt){$('heading').textContent=title;$('details').textContent=txt;$('dialog').showModal();$('details').scrollTop=0}
async function api(action,body={}){
  const r=await fetch('/u5/'+action,{method:'POST',headers:{'X-RC-Lab':'u5','Content-Type':'application/octet-stream'},
    body:body instanceof File?body:JSON.stringify(body)})
  if(!r.ok)throw new Error((await r.json()).error)
  return action==='save'?r.blob():r.json()
}
async function task(fn){
  if(busy)return
  busy=true
  $('sheet').inert=$('scope').inert=true
  document.querySelector('aside').inert=document.querySelector('nav').inert=true
  try{await fn()}catch(e){notice(e.message,true)}
  finally{busy=false;$('sheet').inert=$('scope').inert=false;document.querySelector('aside').inert=document.querySelector('nav').inert=false}
}
function pin(ref,num='1'){return sheet.pins.find(p=>p.ref===ref&&p.num===num)}
function loadSheet(doc){
  setReference(false)
  sheet=doc
  $('page').textContent=sheet.page+' · 模拟前端'
  $('project').textContent=sheet.board+' / '+sheet.page+'　只读原图'
  $('original').innerHTML=sheet.svg
  for(const ref of names)points[ref]=pin(ref).xy
  points.AGND=pin('R8').xy
  $('info').textContent=sheet.parts.length+' 个器件单元 · '+sheet.pins.length+' 脚 · '+sheet.issues.length+' 项整图预检问题'
  $('cuts').textContent='TP6 由理想源直驱，断开 SW3.2。TP8 断开 U1.28、U4.2，C11（10 pF/NC）不装。仅保留 U5、R13、R15、R4、R8 和台架负载。R16 是图中 0 Ω 跳线，GND 与 AGND 保留独立网络身份。\n未算位号：'+
    [...new Set(sheet.parts.map(x=>x.ref).filter(x=>!['U5','R4','R8','R13','R15',...names].includes(x)))].join('、')+'。\n模型只作趋势对照，未验证实物摆幅、共模和稳定性。'
}
function restore(){
  setReference(false)
  for(const ref of ['R4','R15','model'])$(ref).value=s.edit[ref]
  $('load').checked=s.edit.load;$('trace').value=s.trace
  selected=null;highlight=false
  render()
}
function edit(){
  setReference(false)
  s.edit={R15:$('R15').valueAsNumber,R4:$('R4').valueAsNumber,load:$('load').checked,model:$('model').value}
  highlight=false
  render()
}
function switchTo(i){
  if(!records[i])return
  s.index=i;s.edit={...current().edit}
  restore()
}
function available(){
  if(s.route==='probe')return s.probes
  return s.wires.COM==='AGND'?ports.slice(0,3).map(k=>s.wires[k]).filter(Boolean):[]
}
function setRoute(v){
  setReference(false)
  s.route=v
  if(v==='wire'&&!s.instrument)place(310,-497)
  else render()
}
function place(x,y){
  setReference(false)
  s.instrument=[x,y];s.route='wire';s.hidden=false;selected=null;render()
}
function coord(e){
  const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(paper.getScreenCTM().inverse())
  return [p.x,p.y]
}
function updateView(view){
  s.view=view;paper.setAttribute('viewBox',view.join(' '))
}
function zoom(f,center){
  const [x,y,w,h]=s.view,[a,b]=center||[x+w/2,y+h/2]
  if(w*f<80||w*f>2600)return
  updateView([a+(x-a)*f,b+(y-b)*f,w*f,h*f])
}
function setReference(value){
  reference=value
  $('reference').classList.toggle('on',value)
  $('reference').textContent=value?'返回实验图':'官方原图'
  $('sourceSvg').setAttribute('visibility',value?'visible':'hidden')
  for(const k of ['original','markers','leads'])$(k).setAttribute('visibility',value?'hidden':'visible')
}
$('sourceSvg').onload=()=>{$('reference').hidden=false}
$('sourceSvg').setAttribute('href','/u5-source.svg')
$('reference').onclick=()=>{setReference(!reference);drawSheet()}
function drawSheet(){
  if(!sheet)return
  updateView(s.view)
  const marks=[]
  for(const ref of ['R4','R15','R8','R13']){
    const [a,b]=pin(ref).xy,[c,d]=pin(ref,'2').xy
    const x=Math.min(a,c)-6,y=Math.min(b,d)-6,w=Math.abs(a-c)+12,h=Math.abs(b-d)+12
    const editable=ref in s.edit,changed=editable&&s.edit[ref]!==({R4:20,R15:10})[ref]
    if(editable){
      const text=paper.querySelector('[data-value="'+ref+'"] text')
      text.textContent=Number.isFinite(s.edit[ref])?s.edit[ref]+'kΩ':'—'
      text.setAttribute('fill',changed?'#b04119':'#225484')
    }
    const emph=highlight&&ref!=='R13'
    marks.push(`<rect ${editable?'data-edit="'+ref+'"':''} x="${x}" y="${y}" width="${w}" height="${h}" rx="3" fill="${emph||changed?'#ffb23833':'transparent'}" stroke="${emph?'#d75319':editable?'#15877d':'none'}" stroke-dasharray="3 2"><title>${ref} ${editable?'双击改值，原值 '+(ref==='R4'?20:10)+' kΩ':''}</title></rect>`)
  }
  if(highlight){
    const [x,y]=pin('U5','7').xy
    marks.push(`<circle cx="${x}" cy="${y}" r="7" fill="#ff8c3333" stroke="#e4491b" stroke-width="2"/>`)
  }
  for(const [ref,[x,y]] of Object.entries(points)){
    const on=available().includes(ref)||ref==='AGND'&&s.wires.COM
    const ink=on?'#00776a':'#4e6578'
    marks.push(`<g data-tp="${ref}" transform="translate(${x} ${y})"><title>${ref} · ${ref==='AGND'?'参考端':pin(ref).net}</title>
      <circle r="6" fill="${on?'#25bf9350':'#fff9'}" stroke="${ink}" stroke-width="1.5"/>
      <circle r="1.7" fill="${ink}" pointer-events="none"/></g>`)
  }
  $('markers').innerHTML=marks.join('')
  const leads=[]
  if(s.instrument&&!s.hidden){
    const [x,y]=s.instrument
    leads.push(`<rect data-box="1" x="${x}" y="${y}" width="85" height="48" rx="4" fill="#133449" style="cursor:move"/>
    <text x="${x+7}" y="${y+12}" font-size="8" fill="white" pointer-events="none">示波器 · DC</text>`)
    ports.forEach((port,i)=>{
      const u=x+12+20*i,v=y+39,ink=['#239bdf','#9954d6','#e87832','#258472'][i],target=s.wires[port]
      if(target){
        const [a,b]=points[target]
        leads.push(`<path d="M${u} ${v}Q${u} ${b+24} ${a} ${b}" fill="none" stroke="${ink}" stroke-width="1.5" pointer-events="none"/>`)
      }
      leads.push(`<g data-port="${port}" transform="translate(${u} ${v})"><text fill="white" y="-9" font-size="6.5" text-anchor="middle">${port}</text>
        <circle r="5" fill="${target?ink:'#19364a'}" stroke="${selected===port?'#ffdc83':'white'}" stroke-width="1.5"><title>${port} · ${target||'未接'}，右键断开</title></circle></g>`)
    })
  }
  $('leads').innerHTML=leads.join('')
  $('hide').hidden=!s.instrument;$('hide').textContent=s.hidden?'显示接线':'隐藏接线'
  $('hint').textContent=reference?'嘉立创官方 SVG · 原始阻值，仅供对照。点击“返回实验图”继续测量。':selected?'已选 '+selected+'，请点'+(selected==='COM'?' R8 下端的 AGND 圆点':' TP6、TP7 或 TP8 圆点'):
    highlight?'橙色标出 U5.7、反馈 R15 与分压 R4/R8。点击波形可读取实际样点。':
    s.route==='wire'?'从 CH1–3 分别拖线至测点，COM 接 R8 下端 AGND。也可依次点两端，右键端子断开。':
    '点 TP6、TP7、TP8 圆点测量，双击电阻改值。滚轮缩放，拖动空白处平移。'
}
function connect(ref){
  if(selected){
    if((selected==='COM')!==(ref==='AGND')){$('hint').textContent='端点不匹配，COM 只接 AGND，信号端接测试点。';return}
    s.wires[selected]=ref;s.route='wire';selected=null
    s.trace='all'
  }else if(ref!=='AGND'){
    if(!s.probes.includes(ref))s.probes.push(ref)
    s.route='probe';s.trace=ref
  }
  render()
}
paper.onpointerdown=e=>{
  if(e.button!==0)return
  const t=e.target.closest('[data-port],[data-tp],[data-box],[data-edit]'),p=coord(e)
  if(t?.dataset.port){selected=t.dataset.port;pan={port:selected};drawSheet()}
  else if(t?.dataset.tp){connect(t.dataset.tp);return}
  else if(t?.dataset.edit)return
  else pan={p,box:t?.dataset.box,origin:s.instrument,view:s.view,screen:[e.clientX,e.clientY]}
  paper.setPointerCapture(e.pointerId)
}
paper.onpointermove=e=>{
  if(!pan)return
  const [x,y]=coord(e)
  if(pan.port){
    const [a,b]=s.instrument
    $('moving')?.remove()
    $('leads').insertAdjacentHTML('beforeend',`<path id="moving" d="M${a+12+20*ports.indexOf(pan.port)} ${b+39}L${x} ${y}" pointer-events="none" stroke="#046cd0" stroke-width="1.6"/>`)
  }else if(pan.box){
    s.instrument=[pan.origin[0]+x-pan.p[0],pan.origin[1]+y-pan.p[1]];drawSheet()
  }else{
    const [a,b,w,h]=pan.view,k=paper.getScreenCTM().a
    updateView([a+(pan.screen[0]-e.clientX)/k,b+(pan.screen[1]-e.clientY)/k,w,h])
  }
}
paper.onpointerup=e=>{
  if(pan?.port){
    const [x,y]=coord(e)
    const target=Object.keys(points).find(k=>Math.hypot(x-points[k][0],y-points[k][1])<10)
    $('moving')?.remove()
    if(target)connect(target)
  }
  pan=null
}
paper.onpointercancel=()=>{pan=null;selected=null;drawSheet()}
paper.oncontextmenu=e=>{
  const port=e.target.closest('[data-port]')?.dataset.port
  if(port){e.preventDefault();s.wires[port]=null;selected=null;render()}
}
paper.ondblclick=e=>{
  const ref=e.target.closest('[data-edit],[data-ref],[data-value]')?.dataset
  const key=ref?.edit||ref?.ref||ref?.value
  if(['R4','R15'].includes(key)){
    $(key).focus();$(key).select()
    notice(key+' 原图 '+(key==='R4'?20:10)+' kΩ · 1–100 kΩ，改值后由直流工作点重算')
  }
}
paper.addEventListener('wheel',e=>{e.preventDefault();zoom(e.deltaY<0?.82:1.22,coord(e))},{passive:false})
$('drag').ondragstart=e=>e.dataTransfer.setData('text/plain','scope')
paper.ondragover=e=>e.preventDefault()
paper.ondrop=e=>{e.preventDefault();if(e.dataTransfer.getData('text/plain')==='scope')place(...coord(e))}
$('drag').onclick=()=>place(s.view[0]+5,s.view[1]+5)
$('hide').onclick=()=>{s.hidden=!s.hidden;selected=null;drawSheet()}
$('home').onclick=()=>updateView([...focusView])
$('full').onclick=()=>updateView([...whole])
$('plus').onclick=()=>zoom(.8)
$('minus').onclick=()=>zoom(1.25)

function plotSignals(){
  const w=plot.clientWidth,h=plot.clientHeight,dpr=devicePixelRatio
  if(w<80||h<50)return
  plot.width=w*dpr;plot.height=h*dpr
  const c=plot.getContext('2d');c.scale(dpr,dpr)
  c.font='12px Consolas,monospace'
  const left=55,right=w-18,top=12,bottom=h-23
  graphArea={left,right}
  const x=t=>left+t/.004*(right-left)
  const refs=available()
  const now=current(), list=[]
  if(now&&s.trace==='all'){
    for(const ref of new Set(refs))list.push([now,channels[ref],colors[names.indexOf(ref)],true])
  }else if(now&&refs.includes(s.trace)){
    records.forEach((r,i)=>{
      if(records.slice(Math.min(i,s.index),Math.max(i,s.index)+1).every(v=>v.edit.model===now.edit.model))list.push([r,channels[s.trace],color(i),i===s.index])
    })
    list.sort((a,b)=>+a[3]-b[3])
  }
  $('channels').replaceChildren()
  const cursor=now?.waveform.rows.reduce((a,b)=>Math.abs(b[0]-s.cursor)<Math.abs(a[0]-s.cursor)?b:a)
  $('time').textContent=cursor?'t = '+fmt(cursor[0]*1000,4)+' ms'+(!active()?' · 历史':''):''
  const tags=s.route==='probe'?names:ports.slice(0,3).map(k=>s.wires[k])
  tags.forEach((ref,i)=>{
    const btn=document.createElement('button')
    const on=ref&&refs.includes(ref)
    btn.className=on?'on':''
    btn.textContent=(s.route==='wire'?ports[i]+' ':'')+(ref||'未接')+(on&&cursor?' '+fmt(cursor[channels[ref]])+' V':'')
    if(s.route==='probe')btn.onclick=()=>{s.probes=on?s.probes.filter(k=>k!==ref):[...s.probes,ref];render()}
    else btn.onclick=()=>{selected=ports[i];s.hidden=false;drawSheet()}
    $('channels').append(btn)
  })
  if(s.route==='wire')$('channels').append('COM '+(s.wires.COM||'未接'))
  let lo=Infinity,hi=-Infinity
  for(const [r,i] of list)for(const row of r.waveform.rows){lo=Math.min(lo,row[i]);hi=Math.max(hi,row[i])}
  if(!list.length){
    c.fillStyle='#bed4df';c.textAlign='center'
    c.fillText(!now?'运行后显示原始样点':s.route==='wire'&&!s.wires.COM?'请将 COM 接到 AGND':'请接入所选测点',w/2,h/2)
    return
  }
  const span=Math.max(.04,hi-lo)
  lo-=span*.14;hi+=span*.14
  const y=v=>bottom-(v-lo)/(hi-lo)*(bottom-top)
  c.strokeStyle='#2a465b';c.fillStyle='#a6c1d4';c.lineWidth=1
  for(let i=0;i<=8;i++){
    const u=x(i*.0005)
    c.beginPath();c.moveTo(u,top);c.lineTo(u,bottom);c.stroke()
    c.textAlign='center'
    if(w>500||i%2===0)c.fillText(i===8?'4 ms':fmt(i/2,1),u,bottom+16)
  }
  for(let i=0;i<=4;i++){
    const v=lo+i*(hi-lo)/4
    c.beginPath();c.moveTo(left,y(v));c.lineTo(right,y(v));c.stroke()
    c.textAlign='right';c.fillText(fmt(v,2)+' V',left-6,y(v)+4)
  }
  if(list.some(l=>l[1]===1)){
    c.fillStyle='#ff94452b'
    for(const t of now.metrics.clipping)c.fillRect(x(t.start),top,x(t.end)-x(t.start),bottom-top)
  }
  for(const [r,i,ink,hot] of list){
    c.strokeStyle=ink;c.globalAlpha=hot?1:.72;c.lineWidth=hot?2:1.6;c.beginPath()
    for(const row of r.waveform.rows)c.lineTo(x(row[0]),y(row[i]))
    c.stroke()
  }
  c.globalAlpha=1;c.strokeStyle='#e3efff99';c.lineWidth=1;c.setLineDash([4,4]);c.beginPath()
  c.moveTo(x(cursor[0]),top);c.lineTo(x(cursor[0]),bottom);c.stroke()
  for(const [,i,ink,hot] of list)if(hot){
    c.beginPath();c.fillStyle=ink;c.arc(x(cursor[0]),y(cursor[i]),4,0,Math.PI*2);c.fill()
  }
}
plot.onclick=e=>{
  if(!graphArea)return
  const {left,right}=graphArea
  s.cursor=.004*Math.min(1,Math.max(0,(e.offsetX-left)/(right-left)));plotSignals()
}
new ResizeObserver(plotSignals).observe(plot)
function render(){
  $('trace').value=s.trace
  for(const route of ['probe','wire'])$(route).classList.toggle('on',s.route===route)
  $('wire').disabled=!s.instrument
  $('undo').disabled=s.index<0||active()&&s.index===0
  $('redo').disabled=s.index+1>=records.length
  $('evidence').disabled=!current()
  $('run').disabled=!sheet||!s.edit.load||records.length>=16||!$('R4').checkValidity()||!$('R15').checkValidity()
  $('save').disabled=!sheet||!Number.isFinite(s.edit.R4)||!Number.isFinite(s.edit.R15)
  document.querySelectorAll('[data-case]').forEach(b=>b.classList.toggle('on',group(s.edit)===b.dataset.case))
  const now=current()
  if(!s.edit.load)notice('待补条件 · TP8 缺失输出负载，暂停计算。下方仍为历史。',true)
  else if(records.length>=16)notice('已达 16 次采集，请保存后重新导入原图。',true)
  else if(!active())notice(now&&s.edit.model!==now.edit.model?'模型已切换，运行后建立独立基准。':'待运行 · 改值后从相同初值求解，保留历史。',!!now)
  else notice('第 '+(s.index+1)+' 次采集 · '+now.waveform.rows.length+' 点 · 末两周期统计')
  $('history').replaceChildren()
  records.forEach((r,i)=>{
    const button=document.createElement('button')
    button.className='record'+(s.index===i?' on':'')
    const e=r.edit
    button.innerHTML=`<i style="background:${color(i)}"></i><b>${i+1} · ${group(e)}${e.model==='test'?' 假设':''}</b><span>${e.R15} / ${e.R4} kΩ</span><span>${fmt(r.metrics.gain_pp)}×</span>`
    button.onclick=()=>switchTo(i)
    $('history').prepend(button)
  })
  const m=now?.metrics
  $('metrics').replaceChildren();$('metrics').title=''
  if(m&&active()){
    const ref=s.trace==='all'?'TP8':s.trace
    const p=now.points[ref]
    if(available().includes(ref)){
      const output=available().includes('TP8')
      const pairs=[[ref+' 峰峰值',fmt(p.vpp)+' V'],['TP8 增益',output?fmt(m.gain_pp)+' ×':'未连接'],[ref+' 均值',fmt(p.mean)+' V'],['TP8 距限幅值',output?fmt(m.headroom*1000,1)+' mV':'未连接']]
      $('metrics').innerHTML='<div class="measure">'+pairs.map(([k,v])=>`<div>${k}<b>${v}</b></div>`).join('')+'</div>'
      $('metrics').title='TP8 理想中心 '+fmt(m.expected_center_V)+' V · 5 脚分压 '+fmt(m.vref)+' V · 余量为引脚距模型限值的最小距离'
    }else $('metrics').textContent='请接通 '+ref+' 和参考端后读数。'
    if(m.clipping.length){
      const t=m.clipping[0],b=document.createElement('button');b.id='clip'
      b.textContent='定位削顶 · '+fmt(t.start*1000)+' – '+fmt(t.end*1000)+' ms ↗'
      b.onclick=()=>{
        setReference(false);highlight=true;s.cursor=t.start;s.view=[...focusView];s.trace='TP8';s.route='probe'
        if(!s.probes.includes('TP8'))s.probes.push('TP8')
        render()
        notice('U5.7 内部限幅 ±'+m.ceiling+' V（假设），串联 12 Ω 后引脚峰值 '+fmt(m.max_V,4)+' V。R4/R8 分压 '+fmt(m.vref)+' V，R15 决定反馈比。',true)
      }
      $('metrics').append(b)
    }
  }else $('metrics').textContent=now?'当前条件无有效读数。图中保留第 '+(s.index+1)+' 次采集。':'先测 A 组，再依次选择 B、C、D。'
  drawSheet();plotSignals()
}
async function run(){
  setReference(false);notice('正在生成网表并计算 4 ms 瞬态…')
  const {record}=await api('run',s.edit)
  history.push(record);records.push(JSON.parse(record));s.index=records.length-1;highlight=false
  render()
}
$('run').onclick=()=>task(run)
$('undo').onclick=()=>switchTo(s.index-(active()?1:0))
$('redo').onclick=()=>switchTo(s.index+1)
$('trace').onchange=()=>{s.trace=$('trace').value;render()}
for(const k of ['R4','R15','load','model'])$(k).oninput=edit
for(const k of ['probe','wire'])$(k).onclick=()=>{selected=null;setRoute(k)}
document.querySelectorAll('[data-case]').forEach(b=>b.onclick=()=>{
  const [r15,r4]=presets[b.dataset.case];$('R15').value=r15;$('R4').value=r4;edit()
})
$('audit').onclick=()=>{
  if(!sheet)return
  const diff=sheet.pins.filter(p=>!p.same)
  show('原图与同工程 PCB 焊盘交叉核对',[
    sheet.name+' / '+sheet.board+' / '+sheet.schematic+' / '+sheet.page,
    'SHA-256 '+sheet.source,'图页 '+sheet.pageId,
    '原生组件 '+sheet.counts.COMPONENT+'（含电源、图框等） · 线段 '+sheet.counts.LINE+' · 注释 '+sheet.counts.TEXT+' · 模块框 '+sheet.counts.RECT,
    '已按 Unique ID 关联测试点。网络按物理端点集合比较，空白焊盘独立处理。',
    '一致 '+(sheet.pins.length-diff.length)+' / '+sheet.pins.length+' 脚。本版经官方 Protel2 网表核对，将 Freq 与 FREQ 归为同网，保留原标注。',
    '官方图页对照 · 165 个已接脚，26 个明确未接脚。U5.2 对应 A 级，U5.1 对应 B 级。',
    '差异 '+(diff.length?'':'无')+diff.map(p=>p.ref+'.'+p.num).join('、'),'',
    '原图注释',...sheet.annotations,'','物理脚  原图网络  →  PCB 位号 / 网络',
    ...sheet.pins.map(p=>(p.same?'✓ ':'? ')+p.ref+'.'+p.num+'  '+p.net+'  →  '+p.pad+' / '+(p.pcb||'空白')),
    '','整图预检（局部实验另行匹配 U5）',...sheet.issues].join('\n'))
}
$('evidence').onclick=()=>{
  const c=current(),m=c.metrics
  show('采集 '+(s.index+1)+' · 有效网表与求解记录',[
    'R15 = Rf · R4 = Rb1 · R8 = Rb0 · R13 = Rin',
    'TP6 = src · TP7 = inter · TP8 = out · 0 = AGND',
    '仅局部模型。U5.7 内部限幅 ±'+m.ceiling+' V，假设输出电阻 12 Ω。',
    '理想中心 '+fmt(m.expected_center_V)+' V · 引脚范围 '+fmt(m.min_V)+' 至 '+fmt(m.max_V)+' V',
    '削顶区间（内部 dom 与 buf 差超过 10 nV，原始采样）',
    ...m.clipping.map(t=>fmt(t.start*1e3,6)+' – '+fmt(t.end*1e3,6)+' ms'),
    '模型 SHA-256 '+c.modelHash,JSON.stringify(c.conditions,null,2),c.netlist,...c.log].join('\n'))
}
$('save').onclick=()=>task(async()=>{
  const blob=await api('save',{history,state:s}),a=document.createElement('a')
  a.href=URL.createObjectURL(blob);a.download='RC-Lab-U5.rclab.zip';a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),5000);notice('已导出工程、图纸快照、原始 CSV、网表、日志和校验清单。')
})
function pick(action){
  const input=$('picker');input.accept=action==='open'?'.zip':'.eprj2';input.value=''
  input.onchange=()=>task(async()=>{
    if(!input.files.length)return
    notice('正在校验并读取文件…')
    const data=await api(action,input.files[0])
    if(action==='open'){
      loadSheet(data.sheet);s=data.state;history=data.history;records=history.map(x=>JSON.parse(x));restore()
      notice('逐点复算通过 '+records.length+' 组 · 最大电压差 '+Math.max(0,...data.diffs.map(d=>d.max_dV))+' V'+(s.edit.load?'':' · 现负载待补'))
    }else{
      loadSheet(data);s=initial();history=[];records=[];restore();await run()
    }
  })
  input.click()
}
$('open').onclick=()=>pick('open')
$('import').onclick=()=>pick('import')
$('R4').required=$('R15').required=true
render()
task(async()=>{loadSheet(await api('sheet'));restore();await run()})
