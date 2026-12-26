const $=id=>document.getElementById(id)
const fmt=(x,n=2)=>Number.isFinite(x)?x.toFixed(n):'—'
const ma=x=>Number((1000*x).toFixed(7))
const exp=x=>Number.isFinite(x)?x.toExponential(2):'—'
const names={pass:'通过',fail:'越界',unknown:'待核实',error:'求解中止'}
const fields={
 common:[['vin','输入 / V'],['ambient','环境 / °C'],['wire','公共串阻 / Ω'],['aux','U2 负载 / mA',1000],
         ['idle','U1 待机 / mA',1000],['load','U1 切换后 / mA',1000]],
 timing:[['rise','上电 / ms',1000],['event','负载切换 / s'],['duration','总时长 / s'],['step','长时步长 / s']],
 limits:[['theta','U1 热阻 / K/W'],['aux_theta','U2 热阻 / K/W'],['capacity','U1 热容 / J/K'],['aux_capacity','U2 热容 / J/K'],
         ['minimum','U1 下限 / V'],['aux_min','U2 下限 / V'],['limit','U1 上限 / °C'],['aux_limit','U2 上限 / °C']],
 coeffs:[['dropout','压差 / mV',1000],['iq','静态 / mA',1000],['imax','限流 / mA',1000],
         ['dv','压差增量 mV/K',1000],['diq','静态增幅 %/K',100],['dlim','限流降幅 %/K',100]],
 range:[['start','起点 mA',1000],['stop','终点 mA',1000],['intervals','分段数']]
}
let defaults,run,busy=false,dirty=true,gridDirty=false,view='all',selected=0,windowX,hover
const plot=$('graph')
const ctx=plot.getContext('2d')
function makeFields(){
 for(const [parent,list] of Object.entries(fields)){
  for(const [key,label,scale=1] of list){
   const [min,max]=defaults.bounds[key]|| (key==='intervals'?[1,16]:defaults.bounds.load)
   const help=Number((min*scale).toPrecision(10))+' ~ '+Number((max*scale).toPrecision(10))
   $(parent).insertAdjacentHTML('beforeend',`<label>${label}<input title="${help}" placeholder="待补" id="${key}" type="number" step="any" min="${min*scale}" max="${max*scale}"></label>`)
  }
 }
}
function fill(p,g){
 for(const [parent,list] of Object.entries(fields)){
  if(parent==='range'&&!g)continue
  for(const [k,,scale=1] of list){
   const val=(parent==='range'?g:p)[k]
   $(k).value=val==null?'':Number((val*scale).toPrecision(13))
  }
 }
 $('embedded').checked=p.embedded
 if(g)for(const k of ['inputs','temperatures'])$(k).value=g[k].join(', ')
}
function read(grid){
 const out=grid?{}:{embedded:$('embedded').checked}
 for(const [parent,list] of Object.entries(fields)){
  if((parent==='range')!==grid)continue
  for(const [k,label,scale=1] of list){
   if(!$(k).validity.valid)throw Error(label+' 超出范围 '+$(k).title)
   out[k]=$(k).value===''?null:Number($(k).value)/scale
  }
 }
 if(grid)for(const k of ['inputs','temperatures']){
  if(!$(k).value.trim())throw Error('请填写输入和环境序列')
  out[k]=$(k).value.trim().split(/[,，\s]+/).map(Number)
  if(!out[k].every(Number.isFinite))throw Error('序列中含无效数字')
 }
 return out
}
async function api(action,data){
 const response=await fetch('/power/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-RC-Lab':'power'},body:JSON.stringify(data)})
 const result=await response.json()
 if(!response.ok)throw Error(result.error||'请求失败')
 return result
}
function message(s,warn=false){
 $('message').textContent=s
 $('message').className=warn?'warn':''
}
function locks(){
 document.querySelectorAll('aside button, aside input, #open, #matrix button, #points button').forEach(e=>e.disabled=busy)
 $('csv').disabled=busy||dirty||!run
 $('save').disabled=busy||dirty||!run||gridDirty
 $('gridCSV').disabled=busy||gridDirty||!run?.scan
}
async function task(label,fn){
 if(busy)return
 busy=true;locks();message(label)
 try{await fn()}catch(e){message(e.message,true)}
 finally{busy=false;locks()}
}
function mark(gridOnly){
 if(!gridOnly)dirty=true
 gridDirty=true
 $('results').hidden=true
 $('badge').textContent=dirty?'上次结果 · 待重算':$('badge').textContent
 if(dirty)$('badge').className='unknown'
 message(dirty?'参数已修改。图中保留上次结果，运行后更新。':'扫描条件已更改，请重新扫描。',true)
 locks()
}
document.querySelector('.controls').addEventListener('input',e=>mark(['inputs','temperatures','start','stop','intervals'].includes(e.target.id)))
document.querySelectorAll('[data-load]').forEach(b=>b.onclick=()=>{$('load').value=b.dataset.load;mark(false)})
function show(result,index){
 if(index===undefined){
  const p=result.params
  const i=result.scan?.groups.findIndex(g=>g.vin===p.vin&&g.ambient===p.ambient&&g.points.some(x=>x.load===p.load))
  index=i>=0?i:0
 }
 run=result;dirty=false;gridDirty=false;selected=index;hover=undefined
 const {params:p,result:r,check:c,scan:s}=run
 fill(p,s?.spec)
 const last=r.rows.at(-1)
 $('badge').textContent=(r.mode==='steady'?'仅稳态 · ':'')+names[r.status]
 $('badge').className=r.status
 const rail=(m,i)=>`<div><b>U${i+1}　${i?'1.8':'3.3'} V</b>　${m.limited?'限流':m.dropout?'掉压':r.status==='error'?'已中止':'输出'}
 <strong>${fmt(m.low_V,3)} V　${fmt(m.peak_C,2)} °C</strong>
 <small>${r.mode==='steady'?'稳态电压 / 结温':'最低电压 / 峰值结温'} · 裕量 ${fmt(m.margin_C,3)} K</small></div>`
 $('rails').innerHTML=`<div><b>VIN　${p.vin} V · ${p.ambient} °C</b><strong>${fmt(last?.[2],3)} V　${fmt(last?.[3]*1000,1)} mA</strong>
 <small>末点母线 / 输入电流 · U1 设定 ${ma(p.load)} mA</small></div>`+r.metrics.map(rail).join('')
 const details=r.reasons.map(reason=>{
  const i=reason.startsWith('U1')?0:1,m=r.metrics[i]
  const low=reason.includes('欠压')
  const value=low?fmt(m.low_V,5)+' V < '+(i?p.aux_min:p.minimum)+' V':
    fmt(m.peak_C,4)+' °C ≥ '+(i?p.aux_limit:p.limit)+' °C'
  return reason+' · '+value
 })
 $('notice').textContent=[r.error,...r.notes,...details,c?.error].filter(Boolean).join('　')
 const energy=r.energy
 $('evidence').textContent=[
  '模型版本 '+run.version+'。最大迭代 '+r.iterations+' 次，最大功率残差 '+exp(r.residual_W)+' W。',
  energy?'能量（J）　输入 '+fmt(energy.input_J,6)+'，线损 '+fmt(energy.wire_J,6)+'，LDO 损耗 '+fmt(energy.chip_J,6)+'，负载 '+fmt(energy.load_J,6)+'，电容储能 '+exp(energy.cap_J)+'，后向欧拉数值耗散 '+exp(energy.numerical_J)+'，残差 '+exp(energy.residual_J)+'。':'',
  ...r.metrics.map((m,i)=>'U'+(i+1)+' 电压裕量 '+fmt(m.margin_V==null?null:m.margin_V*1000,3)+' mV，最低电压时刻 '+fmt(m.low_s,6)+' s，结温峰值时刻 '+fmt(m.peak_s,6)+' s，首次达 90% '+fmt(m.t90_s==null?null:m.t90_s*1000,3)+' ms。')
 ].join(' ')
 $('stats').textContent=r.rows.length+' 个样点　'+(c?'半步长'+(c.stable?'一致':'待核实')+'　最大 ΔV '+fmt(c.delta_V*1000,3)+' mV　ΔT '+fmt(c.delta_C,5)+' °C':'未进行半步长对照')+'　功率残差 '+exp(r.residual_W)+' W'
 $('results').hidden=false
 $('gridCSV').hidden=!s
 $('count').textContent=s?'· '+s.count+' 点 / '+s.unresolved+' 点待核实':''
 renderMatrix()
 draw()
 message('合成算例 · 非实测　'+(r.mode==='steady'?'稳态复核':r.status==='error'?'仅保留有效区间':'0–'+p.duration+' s · '+p.event+' s 切换负载')+'　'+(s?'边界限于当前网格，点击数值查看波形。':'电压自 50 ms 起判定，结温按全程峰值判定。'),r.status==='error')
}
function cell(g,i){
 const x=run.scan.groups[g].points[i]
 return `<button class="${x.status}" data-group="${g}" data-idx="${i}" title="${names[x.status]} · 查看波形">${ma(x.load)}</button>`
}
function renderMatrix(){
 const s=run.scan
 $('points').replaceChildren()
 if(!s){
  $('matrix').innerHTML='<p>点击「扫描边界」，逐组查看最后通过点、相邻越界点和原因。</p>'
  return
 }
 let html='<table><thead><tr><th>输入</th><th>环境</th><th>最后通过 mA</th><th>首个越界 mA</th><th>区间 mA</th><th>越界原因</th><th>样点</th></tr></thead><tbody>'
 for(const [j,g] of s.groups.entries()){
  const pts=g.points
  const before=`<tr><td>${g.vin} V</td><td>${g.ambient} °C</td>`
  const after=`<td><button data-expand="${j}">${pts.length} 点 ▾</button></td></tr>`
  if(!g.edges.length){
   const type=pts.every(x=>x.status==='pass')?'所有采样点通过':pts.every(x=>x.status==='fail')?'所有采样点越界':'存在未判定点'
   html+=before+'<td colspan="4">'+type+'，未找到相邻边界</td>'+after
  }
  for(const e of g.edges){
   const forward=pts[e.left].status==='pass'
   const a=forward?e.left:e.right,b=forward?e.right:e.left
   const note=forward?'':'反向过界 · '
   html+=before+`<td>${cell(j,a)}</td><td>${cell(j,b)}</td><td>${fmt(e.width_A*1000,3)}${e.width_A>s.tolerance_A+1e-12?' 未细化':''}</td><td>${note}${pts[b].reasons.join('、')}</td>`+after
  }
 }
 $('matrix').innerHTML=html+'</tbody></table>'
 expand(selected)
}
function expand(index){
 selected=index
 const g=run.scan.groups[index]
 $('points').innerHTML=`<b>${g.vin} V · ${g.ambient} °C</b>　U1 / mA　`+g.points.map((_,i)=>cell(index,i)).join('')
 document.querySelectorAll('[data-group]').forEach(btn=>{
  const group=run.scan.groups[btn.dataset.group]
  const x=group.points[btn.dataset.idx]
  btn.classList.toggle('chosen',run.params.vin===group.vin&&run.params.ambient===group.ambient&&run.params.load===x.load)
  btn.title=names[x.status]+' '+[x.error,...x.notes,...x.reasons].filter(Boolean).join(' ')
  if(['error','unknown'].includes(x.status))btn.textContent+=' ?'
 })
}
$('results').onclick=e=>{
 const {group,idx,expand:which}=e.target.dataset
 if(which!==undefined)expand(Number(which))
 if(group===undefined)return
 task('按所选边界点重算…',async()=>{
  const g=run.scan.groups[group],pt=g.points[idx]
  const params={...run.params,vin:g.vin,ambient:g.ambient,load:pt.load}
  const data=await api('run',{params})
  data.scan=run.scan
  show(data,Number(group))
  document.querySelector('#readings').scrollIntoView({block:'start'})
 })
}
function calculate(scan=false){
 task(scan?'正在逐点求解并细化边界，每点复核半步长…':'求解双路电源与热网络…',async()=>{
  const params=read(false)
  const data=await api('run',{params})
  if(scan)data.scan=await api('scan',{params,grid:read(true)})
  show(data)
  if(scan)$('results').scrollIntoView({block:'nearest'})
 })
}
$('run').onclick=()=>calculate()
$('scan').onclick=()=>calculate(true)
$('reset').onclick=()=>{fill(defaults.params,defaults.grid);setView('all');calculate()}
function download(filename,content,type){
 const a=document.createElement('a')
 a.download=filename;a.href=URL.createObjectURL(new Blob([content],{type}))
 a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000)
}
function csv(filename,rows){
 download(filename,'\uFEFF'+rows.map(row=>row.join(',')).join('\r\n'),'text/csv')
}
$('csv').onclick=()=>csv('RC-Lab-双路原始波形.csv',[run.result.columns,...run.result.rows])
$('gridCSV').onclick=()=>csv('RC-Lab-边界扫描.csv',[
 ['vin_V','ambient_C','nominal_A','status','U1_min_V','U1_peak_C','U2_min_V','U2_peak_C','residual_W','delta_V','delta_C','reason','trace_sha256'],
 ...run.scan.groups.flatMap(g=>g.points.map(x=>[g.vin,g.ambient,x.load,x.status,...x.metrics.flatMap(m=>[m.low_V,m.peak_C]),x.residual_W,x.check?.delta_V,x.check?.delta_C,[x.error,...x.notes,...x.reasons].filter(Boolean).join(' ').replaceAll(',','，'),x.trace_sha256]))])
$('save').onclick=()=>download('RC-Lab-电源与热.json',JSON.stringify(run),'application/json')
$('open').onclick=()=>$('file').click()
$('file').onchange=()=>{
 const file=$('file').files[0]
 $('file').value=''
 if(!file)return
 task('重新求解并核对全部记录…',async()=>{
  if(file.size>4194304)throw Error('复算文件超过 4 MB')
  const restored=await api('replay',JSON.parse(await file.text()))
  if(!restored.scan)fill(restored.params,defaults.grid)
  show(restored)
  message('复算一致 · 已恢复单点原始波形和 '+(run.scan?.count||0)+' 个扫描点。合成算例，非实测。')
 })
}
const palette=['#5be1c9','#83baff','#ffca70','#ac9af5']
function setView(v){
 view=v;hover=undefined
 document.querySelectorAll('[data-view]').forEach(b=>b.classList.toggle('active',b.dataset.view===v))
 draw()
}
document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>setView(b.dataset.view))
$('plot').onchange=()=>draw()
plot.onpointermove=e=>{
 if(!windowX)return
 const {left,width}=plot.getBoundingClientRect()
 hover=windowX[0]+(windowX[1]-windowX[0])*Math.min(1,Math.max(0,(e.clientX-left-54)/(width-76)))
 draw()
}
plot.onpointerleave=()=>{hover=undefined;draw()}
function draw(){
 if(!run)return
 const r=run.result,p=run.params
 const w=plot.clientWidth,h=plot.clientHeight,d=devicePixelRatio||1
 plot.width=w*d;plot.height=h*d;ctx.scale(d,d)
 ctx.font='12px Consolas, monospace';ctx.textBaseline='middle'
 const text=(x,y,s,c='#abc4d3',align='left')=>{
  ctx.fillStyle=c;ctx.textAlign=align;ctx.fillText(s,x,y)
 }
 const line=(x,y,a,b,c,dashed=false)=>{
  ctx.beginPath();ctx.setLineDash(dashed?[5,4]:[]);ctx.strokeStyle=c;ctx.lineWidth=1
  ctx.moveTo(x,y);ctx.lineTo(a,b);ctx.stroke();ctx.setLineDash([])
 }
 const lo=view==='event'?p.event-.00005:0
 const hi=view==='event'?p.event+.001:view==='start'?p.rise+.002:r.rows.at(-1)?.[0]
 const rows=r.rows.filter(x=>x[0]>=lo&&x[0]<=hi)
 if(r.mode==='steady'||rows.length<2||!(hi>lo)){
  windowX=null;$('cursor').textContent=''
  text(14,h/2,r.mode==='steady'?'缺少热容，仅提供稳态数值。':'所选范围内没有足够的有效样点。')
  return
 }
 windowX=[lo,hi]
 const sample=hover===undefined?rows.at(-1):rows.reduce((a,b)=>Math.abs(b[0]-hover)<Math.abs(a[0]-hover)?b:a)
 const vt=$('plot').value==='vt'
 const axes=vt?[[4,5],[6,7]]:[[10,11],[8,9]]
 const units=vt?['V','°C']:['A','W']
 const labels=vt?['U1','U2','Tj1','Tj2']:['I1','I2','P1','P2']
 const mapped=axes.flat()
 $('cursor').innerHTML='<b>'+fmt(sample[0],7)+' s</b>'+mapped.map((k,i)=>
  `<span style="color:${palette[i]}">● ${labels[i]} ${fmt(sample[k],vt&&i>1?2:4)} ${units[i>>1]}</span>`).join('')
 const x=t=>54+(w-76)*(t-lo)/(hi-lo)
 const height=(h-68)/2
 const ticks=w<540?3:6
 for(let axis=0;axis<2;axis++){
  const keys=axes[axis]
  const values=rows.flatMap(a=>keys.map(k=>a[k])).filter(Number.isFinite)
  const bounds=vt?(axis===0?[p.minimum,p.aux_min]:[p.limit,p.aux_limit]):[]
  const top=15+axis*(height+26),bottom=top+height
  if(!values.length){text(55,top+15,'待补参数');continue}
  const levels=bounds.filter(Number.isFinite)
  const min=Math.min(...values,...levels),max=Math.max(...values,...levels)
  const pad=Math.max((max-min)*.09,vt&&axis===1?1:.005)
  const base=Math.max(min-pad, min<0?min-pad:0)
  const ceil=max+pad
  const y=v=>bottom-height*(v-base)/(ceil-base)
  for(let i=0;i<=4;i++){
   const v=base+i*(ceil-base)/4
   line(54,y(v),w-22,y(v),'#284458')
   text(46,y(v),fmt(v,vt&&axis===1?1:2),'#abc4d3','right')
  }
  text(1,top-11,units[axis],'#dfedf5')
  for(let j=0;j<=ticks;j++){
   const t=lo+j*(hi-lo)/ticks
   line(x(t),top,x(t),bottom,'#284458')
   if(axis===1){
    const label=view==='event'?fmt((t-p.event)*1e6,0)+'µs':view==='start'?fmt(t*1000,1)+'ms':fmt(t,1)+'s'
    text(x(t),bottom+17,label,'#abc4d3',j===ticks?'right':'center')
   }
  }
  const from=axis===0?Math.max(lo,.05):lo
  for(const limit of new Set(levels)){
   if(hi>=from)line(x(from),y(limit),w-22,y(limit),'#f29281',true)
  }
  if(lo<=p.event&&p.event<=hi){
   line(x(p.event),top,x(p.event),bottom,'#89a7b6',true)
   if(!axis)text(Math.min(w-78,Math.max(56,x(p.event)+5)),top-8,'负载切换','#bdd1db')
  }
  for(const [i,k] of keys.entries()){
   if(sample[k]==null)continue
   const c=palette[i+axis*2]
   ctx.strokeStyle=c;ctx.lineWidth=1.9;ctx.beginPath()
   rows.forEach((pt,j)=>j?ctx.lineTo(x(pt[0]),y(pt[k])):ctx.moveTo(x(pt[0]),y(pt[k])))
   ctx.stroke()
   ctx.fillStyle=c;ctx.beginPath();ctx.arc(x(sample[0]),y(sample[k]),3.5,0,2*Math.PI);ctx.fill()
  }
  if(hover!==undefined)line(x(sample[0]),top,x(sample[0]),bottom,'#b0c6d7',true)
 }
}
new ResizeObserver(draw).observe(plot)
task('载入合成算例…',async()=>{
 defaults=await api('default',{})
 makeFields()
 fill(defaults.params,defaults.grid)
 show(await api('run',{params:defaults.params}))
})
