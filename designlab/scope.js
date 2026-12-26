// Raw vectors are in SI units. Convert only at the instrument boundary.
export const channels = [
  {key:2, name:'OUT', title:'输出电压', unit:'V', scale:1, color:'#ffd263'},
  {key:3, name:'I(R1)', title:'支路电流', unit:'mA', scale:1000, color:'#55dce8'},
  {key:1, name:'IN', title:'输入电压', unit:'V', scale:1, color:'#caadff'},
  {key:4, name:'U(R1)', title:'电阻压降', unit:'V', scale:1, color:'#ff9c89'}
]
export const valueAt = (row,k) => row[channels[k].key]*channels[k].scale
export const fmt = (v,n=4) => Number.isFinite(v) ? String(+v.toFixed(n)) : '—'
export const duration = ms => ms >= 1 ? fmt(ms)+' ms' : fmt(ms*1e3,3)+' µs'
export const divisions = [.0001,.0002,.0005,.001,.002,.005,.01,.02,.05,.1,.2,.5,1,2,5,10,20,50,100,200,500,1000]
export const bases = [.0005,.001,.002,.005,.01,.02,.05,.1,.2,.5,1,2,5,10,20]
const clamp = (x,lo,hi) => Math.max(lo, Math.min(hi,x))

// Find the last right-hand limit at any coincident samples.
function upper(rows,t) {
  let lo=0, hi=rows.length
  while (lo<hi) {
    const i=(hi+lo)>>>1
    if (rows[i][0]<=t+1e-14) lo=i+1
    else hi=i
  }
  return lo
}
export function nearest(rows,ms) {
  if (!rows.length || ms<0 || ms>rows.at(-1)[0]*1000+1e-9) return null
  const t=ms/1000, idx=upper(rows,t)
  if (!idx) return rows[0]
  if (idx===rows.length || t-rows[idx-1][0] <= rows[idx][0]-t) return rows[idx-1]
  return rows[upper(rows, rows[idx][0])-1]
}
export function crossing(a,b,k,level,up) {
  const y=valueAt(a,k), z=valueAt(b,k)
  if (up ? y<level && z>=level : y>level && z<=level)
    return (a[0]+(b[0]-a[0])*(level-y)/(z-y))*1000
  return null
}

// Keep both extrema in chronological order, including one-sample impulses.
export function envelope(rows,x,k) {
  const out=[]
  for (let i=0; i<rows.length;) {
    const px=Math.floor(x(rows[i])), first=i
    let min=i, max=i
    while (++i<rows.length && Math.floor(x(rows[i]))===px) {
      if (valueAt(rows[i],k)<valueAt(rows[min],k)) min=i
      if (valueAt(rows[i],k)>valueAt(rows[max],k)) max=i
    }
    for (const j of new Set([first,Math.min(min,max),Math.max(min,max),i-1])) out.push(rows[j])
  }
  return out
}

export function measure(rows,k,stepTarget=null) {
  let low=Infinity, high=-Infinity, area=0, sq=0
  if (!rows.length) return {}
  let a=rows[0], ya=valueAt(a,k)
  for (const b of rows) {
    const y=valueAt(b,k), dt=b[0]-a[0]
    low=Math.min(low,y); high=Math.max(high,y)
    // Integrate the piecewise linear trace, not the density of adaptive steps.
    area+=dt*(ya+y)/2
    sq+=dt*(ya*ya+ya*y+y*y)/3
    a=b; ya=y
  }
  const span=rows.at(-1)[0]-rows[0][0], swing=high-low
  const result={pp:swing, min:low, max:high}
  if (span>0) Object.assign(result,{mean:area/span, rms:Math.sqrt(sq/span)})
  if (swing<1e-10) return result
  const start=stepTarget===null ? low : 0
  const height=stepTarget===null ? swing : stepTarget
  let riseStart=null, first=null, last, periods=0
  for (let i=1; i<rows.length; i++) {
    const a=rows[i-1], b=rows[i]
    const mid=crossing(a,b,k,low+swing*.5,true)
    if (mid!==null) {
      if (first===null) first=mid
      else { last=mid; periods++ }
    }
    if (result.rise===undefined && height>0) {
      const begin=crossing(a,b,k,start+.1*height,true)
      if (begin!==null) riseStart=begin
      const end=crossing(a,b,k,start+.9*height,true)
      if (end!==null && riseStart!==null) result.rise=end-riseStart
    }
  }
  if (periods && last>first) result.hz=1000*periods/(last-first)
  return result
}

export function eventText(e) {
  const labels={r_ohm:['R1',.001,'kΩ'], freq_Hz:['频率',1,'Hz'], input_V:['幅值',1,'V']}
  return Object.keys(e.new).map(key=>{
    if (key==='enabled') return e.new[key]?'接通信号':'输入接地'
    const [name,m,unit]=labels[key]
    return name+' '+fmt(e.old[key]*m)+' → '+fmt(e.new[key]*m)+' '+unit
      +(key==='freq_Hz' ? (e.change.phase==='reset'?' · 相位归零':' · 相位连续') : '')
  }).join('，')
}

export function defaultView() {
  return {visible:[true,true,false,false], div:[0,0,0,0], offset:[0,0,0,0], base:.5,
    left:0, follow:true, cursor:[1,3], meter:0, cursorChan:0, triggerChan:0, edge:'up', threshold:.5, pre:.25}
}
export function readView(saved) {
  const v=defaultView()
  if (!saved || typeof saved!=='object') return v
  const ok=(x,min,max)=>Number.isFinite(x) && x>=min && x<=max
  for (const k of ['visible','div','offset','cursor']) {
    const vals=saved[k]
    if (!Array.isArray(vals) || vals.length!==v[k].length) continue
    if (vals.every(x=>k==='visible'?typeof x==='boolean':k==='div'?x===0||divisions.includes(x):
      k==='offset'?ok(x,-4,4):ok(x,0,100))) v[k]=vals.slice()
  }
  if (!v.visible.some(Boolean)) v.visible[0]=true
  for (const key of ['meter','cursorChan','triggerChan']) if ([0,1,2,3].includes(saved[key])) v[key]=saved[key]
  if (bases.includes(saved.base)) v.base=saved.base
  if (typeof saved.follow==='boolean') v.follow=saved.follow
  if (saved.edge==='down') v.edge='down'
  if (ok(saved.left,0,100)) v.left=saved.left
  if (ok(saved.threshold,-10000,10000)) v.threshold=saved.threshold
  if ([.1,.25,.5,.75].includes(saved.pre)) v.pre=saved.pre
  return v
}

function windowRows(rows,left,right,margin=false) {
  let lo=upper(rows,left/1000-2e-14), hi=upper(rows,right/1000)
  if (margin) { lo=Math.max(0,lo-1); hi++ }
  return rows.slice(lo,hi)
}
function scale(rows,k,v) {
  let low=0, high=0
  for (const row of rows) {
    low=Math.min(low,valueAt(row,k)); high=Math.max(high,valueAt(row,k))
  }
  const needed=(high-low)/6
  const div=v.div[k] || (needed<1e-10 ? .2 : divisions.find(d=>d>=needed) || divisions.at(-1))
  const center=low===0 && high>0 ? 3 : high===0 && low<0 ? -3 : Math.round((high+low)/(2*div))
  return {div, top:div*((v.div[k]?0:center)+4-v.offset[k])}
}

export class Scope {
  constructor(canvas,readPoint) {
    this.canvas=canvas
    this.ctx=canvas.getContext('2d')
    this.readPoint=readPoint
    this.v=defaultView()
    this.trigger=null
    this.showCursors=false
    this.hover=null
    this.activeMs=0
    const msAt=e=>{
      const x=e.clientX-canvas.getBoundingClientRect().left
      return clamp(this.v.left+(x-this.x0)/this.width*this.span,0,this.activeMs)
    }
    let drag
    canvas.onpointerdown=e=>{
      const ms=msAt(e)
      drag={x:e.clientX, left:this.v.left, which:Math.abs(ms-this.v.cursor[0])<Math.abs(ms-this.v.cursor[1])?0:1}
      canvas.setPointerCapture(e.pointerId)
      if (this.showCursors) canvas.onpointermove(e)
    }
    canvas.onpointermove=e=>{
      if (!this.width) return
      this.hover=msAt(e)
      if (drag) {
        if (this.showCursors) this.v.cursor[drag.which]=+this.hover.toFixed(6)
        else {
          this.v.left=clamp(drag.left-(e.clientX-drag.x)/this.width*this.span,0,Math.max(0,this.activeMs-this.span))
          this.v.follow=false
        }
      }
      this.redraw()
    }
    canvas.onlostpointercapture=()=>{drag=null}
    canvas.onpointerleave=()=>{this.hover=null; this.redraw()}
  }
  get span(){return this.v.base*6}
  fit(ms) {
    this.v.base=bases.find(x=>x*6>=ms-1e-10) || bases.at(-1)
    this.v.left=0
    this.v.follow=true
  }
  draw(job,ref) {
    if (!job?.rows.length) return
    const v=this.v, canvas=this.canvas, ctx=this.ctx
    const {width:w,height:h}=canvas.getBoundingClientRect(), dpr=window.devicePixelRatio||1
    if (w<120 || h<80) return
    if (canvas.width!==Math.round(w*dpr)||canvas.height!==Math.round(h*dpr)) {
      canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr)
    }
    ctx.setTransform(dpr,0,0,dpr,0,0)
    ctx.clearRect(0,0,w,h)
    const now=this.activeMs=job.now_ns/1e6
    if (v.follow) v.left=Math.max(0,now-this.span)
    const left=v.left, right=left+this.span
    const narrow=w<560, x0=this.x0=narrow?41:60, y0=21
    const width=this.width=w-2*x0, height=h-y0-30
    const X=ms=>x0+(ms-left)*width/this.span
    const Y=i=>y0+height*i/8
    const x=row=>X(row[0]*1e3)
    const active=channels.map((c,k)=>k).filter(k=>v.visible[k])
    const frame=windowRows(job.rows,left,right,true)
    const reference=ref?windowRows(ref.rows,left,right,true):[]
    const scales=channels.map((c,k)=>scale(reference.length?frame.concat(reference):frame,k,v))
    const mapY=(val,k)=>Y((scales[k].top-val)/scales[k].div)
    const line=(ax,ay,bx,by,color,dash=[])=>{
      ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=1;ctx.setLineDash(dash)
      ctx.moveTo(ax,ay);ctx.lineTo(bx,by);ctx.stroke()
    }
    const text=(s,px,py,color,align='center',size=narrow?10:12)=>{
      ctx.font=size+'px Consolas,"Microsoft YaHei UI",monospace';ctx.textAlign=align;ctx.fillStyle=color
      ctx.fillText(s,px,py)
    }
    for (let i=0;i<=30;i++) {
      const xx=x0+i*width/30
      line(xx,y0,xx,Y(8),i%5?'#21384b':'#365369',i%5?[1,4]:[])
      if (!(i%5) && (!narrow || i%10===0)) {
        const t=left+i*v.base/5
        text(fmt(v.base<.1?t*1e3:t,4),xx,Y(8)+19,'#b1c8da')
      }
    }
    text(v.base<.1?'µs':'ms',w-9,Y(8)+19,'#c1d3e0','right')
    for (let i=0;i<=8;i++) {
      line(x0,Y(i),x0+width,Y(i),'#365369')
      if (i<8) line(x0,Y(i+.5),x0+width,Y(i+.5),'#21384b',[1,4])
      for (const [j,k] of active.slice(0,2).entries()) {
        const val=scales[k].top-i*scales[k].div
        const pos=j?x0+width+8:x0-8
        if (i%2===0||height>=215) text(fmt(val),pos,Y(i)+4,channels[k].color,j?'left':'right')
        if (i===0) text(channels[k].unit,pos,y0-9,channels[k].color,j?'left':'right')
        if (Math.abs(val)<1e-12) line(x0,Y(i),x0+width,Y(i),'#668198',[4,5])
      }
    }
    ctx.save()
    ctx.beginPath();ctx.rect(x0,y0-1,width,height+2);ctx.clip()
    const trace=(rows,k,dashed)=>{
      if (!rows.length) return
      ctx.strokeStyle=channels[k].color;ctx.lineWidth=dashed?1.5:2.2;ctx.lineJoin='round'
      ctx.globalAlpha=dashed ? .63 : 1
      ctx.setLineDash(dashed?[6,4]:[]);ctx.beginPath()
      for (const row of rows.length>width*2?envelope(rows,x,k):rows)
        ctx.lineTo(x(row),mapY(valueAt(row,k),k))
      ctx.stroke();ctx.globalAlpha=1
    }
    if (ref) for (const k of active) trace(reference,k,true)
    for (const k of active) trace(frame,k,false)
    if (this.trigger) {
      const trig=this.trigger
      line(x0,mapY(trig.level,trig.k),x0+width,mapY(trig.level,trig.k),'#f8aaba',[6,5])
      if (trig.hit!==null) line(X(trig.hit),y0,X(trig.hit),Y(8),'#f8aaba')
    }
    ctx.restore()
    const events=job.events.filter(e=>e.at_ns/1e6>=left && e.at_ns/1e6<=right)
    let last=-Infinity
    for (const e of events) {
      const xx=X(e.at_ns/1e6)
      if (xx-last<5) continue
      last=xx
      line(xx,y0,xx,Y(8),'#c3cede99',[3,4])
    }
    const e=events.at(-1)
    if (e && !this.showCursors) {
      const xx=X(e.at_ns/1e6)
      const label=duration(e.at_ns/1e6)+'  '+eventText(e)
      text(label.length>32?duration(e.at_ns/1e6):label,clamp(xx,x0+Math.min(width/2,90),x0+width-Math.min(width/2,90)),14,'#cfdfeb')
    }
    if (this.showCursors) for (const [i,t] of v.cursor.entries()) {
      if (t<left || t>right || t>now) continue
      line(X(t),y0,X(t),Y(8),'#e4eefc',[6,3])
      text('AB'[i],X(t),14,'white')
    }
    const row=this.hover===null || this.hover<left || this.hover>right ? null : nearest(job.rows,this.hover)
    if (row) {
      line(x(row),y0,x(row),Y(8),'#8aa5bd')
      for (const k of active) {
        const yy=mapY(valueAt(row,k),k)
        if (yy<y0 || yy>Y(8)) continue
        ctx.fillStyle=channels[k].color;ctx.beginPath();ctx.arc(x(row),yy,3.6,0,Math.PI*2);ctx.fill()
      }
      this.readPoint.textContent=duration(row[0]*1000)+'  '+active.slice(0,2).map(k=>fmt(valueAt(row,k))+' '+channels[k].unit).join('  ')
    } else {
      this.readPoint.textContent=active.slice(0,2).map(k=>fmt(scales[k].div)+' '+channels[k].unit+'/格').join('  ')
    }
    const step=job.settings.kind==='RC' && job.settings.source==='step' && v.meter===0 &&
      !job.events.some(e=>'enabled' in e.change || 'input_V' in e.change)
    return measure(windowRows(job.rows,left,right),v.meter,step?job.settings.input_V:null)
  }
}
