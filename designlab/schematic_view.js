'use strict';
// The workbench and static results use the same symbol, label and physical wire geometry.
// RC_NAME_POSITION_V1. Presentation-only; no conductor split or connectivity change.
function rcNamePosition(o,k){
 const v=o?.labelLayout?.[k];return v&&[v.dx,v.dy].every(x=>Number.isFinite(x)&&Math.abs(x)<=200000)&&['start','middle','end'].includes(v.align)?v:null;
}
function rcPlaceName(n,pos,cx,cy){if(!n||!pos)return;n.setAttribute('x',cx+pos.dx);n.setAttribute('y',cy+pos.dy);n.setAttribute('text-anchor',pos.align);}

function rcNativeVisibleLabels(labels,wires,flipY=false){
 const fn=q=>q?.sourceId!=null&&typeof q.name==='string'&&Number.isFinite(q.x)&&Number.isFinite(q.y);
 const scope=q=>JSON.stringify(q.instance||[q.pageId||'']);
 const isSupply=q=>q.kind==='power'||q.kind==='ground';
 const priority=q=>isSupply(q)?3:q.kind==='port'?2:1;
 const pts=point=>[+point[0],(flipY?-1:1)*point[1]];
 const dist=(a,b)=>Math.abs(a[0]-b[0])+Math.abs(a[1]-b[1]);
 const on=(p,a,b)=>p[0]>=Math.min(a[0],b[0])&&p[0]<=Math.max(a[0],b[0])&&p[1]>=Math.min(a[1],b[1])&&p[1]<=Math.max(a[1],b[1])&&Math.abs((p[0]-a[0])*(b[1]-a[1])-(p[1]-a[1])*(b[0]-a[0]))<1e-7;
 const segments=(wires||[]).filter(w=>w?.a?.length===2&&w?.b?.length===2).map(w=>[pts(w.a),pts(w.b),w.net||'',w]);
 const groups=new Map,removed=new Set;
 for(const q of labels||[]){
  if(!fn(q))continue;
  const key=JSON.stringify([scope(q),q.name]);
  if(!groups.has(key))groups.set(key,[]);
  groups.get(key).push(q);
 }
 function localWire(q,s){
  const a=[q.x,q.y],b=[s.x,s.y],left=Math.min(a[0],b[0])-4,right=Math.max(a[0],b[0])+4,top=Math.min(a[1],b[1])-4,bottom=Math.max(a[1],b[1])+4;
  const near=segments.filter(([u,v,name,w])=>{
   if(name&&name!==q.name)return false;
   if((q.instance||q.pageId)&&(w.instance||w.pageId)&&scope(w)!==scope(q))return false;
   return Math.max(u[0],v[0])>=left&&Math.min(u[0],v[0])<=right&&Math.max(u[1],v[1])>=top&&Math.min(u[1],v[1])<=bottom;
  });
  const visited=new Set,queue=[];
  for(let i=0;i<near.length;i++)if(on(a,near[i][0],near[i][1])){visited.add(i);queue.push(i);}
  while(queue.length){
   const [u,v]=near[queue.pop()];
   if(on(b,u,v))return true;
   for(let i=0;i<near.length;i++){
    if(visited.has(i))continue;
    const [c,d]=near[i];
    // A crossing is connected only if at least one proper segment endpoint touches it.
    if([u,v].some(p=>on(p,c,d))||[c,d].some(p=>on(p,u,v))){visited.add(i);queue.push(i);}
   }
  }
  return false;
 }
 for(const group of groups.values()){
  // The parser exposes both a native wire-name attribute and a separate supply mark.
  // Choose one visual annotation. Do not alter the document or topology used by simulation.
  const chosen=[];
  for(const q of [...group].sort((a,b)=>priority(b)-priority(a))){
   const duplicate=chosen.some(s=>{
    if(q.x===s.x&&q.y===s.y)return true;
    if(!isSupply(s)||q.kind!=='net')return false;
    const width=Math.max(24,Math.min(82,11+q.name.length*6));
    if(Math.abs(q.y-s.y)>14||dist([q.x,q.y],[s.x,s.y])>width)return false;
    return localWire(q,s);
   });
   if(duplicate)removed.add(q);else chosen.push(q);
  }
 }
 return (labels||[]).filter(q=>!removed.has(q));
}


/* Imported rectangular ICs. Geometry-only: never move electrical anchors or edit pin order. */
function rcDrawNativeBox(parent,rows,ref,value,rawBox,bg,fg,drawNC){
 if(rows.length<6||rows.length>256||rows.some(r=>!Number.isFinite(r.x)||!Number.isFinite(r.y)))return null;
 const eps=1e-5,coords=i=>rows.map(r=>r[i]),xs=coords('x'),ys=coords('y'),lo=Math.min,hi=Math.max,edges=[lo(...xs),lo(...ys),hi(...xs),hi(...ys)];
 if(edges[0]===edges[2]||edges[1]===edges[3])return null;
 const project=(r,b)=>[r.y>=b[1]-eps&&r.y<=b[3]+eps&&r.x<=b[0]+eps?b[0]-r.x:Infinity,
  r.x>=b[0]-eps&&r.x<=b[2]+eps&&r.y<=b[1]+eps?b[1]-r.y:Infinity,
  r.y>=b[1]-eps&&r.y<=b[3]+eps&&r.x>=b[2]-eps?r.x-b[2]:Infinity,
  r.x>=b[0]-eps&&r.x<=b[2]+eps&&r.y>=b[3]-eps?r.y-b[3]:Infinity];
 let box=null,sides=null,origin='';
 if(Array.isArray(rawBox)&&rawBox.length===4&&rawBox.every(Number.isFinite)&&rawBox[2]>rawBox[0]&&rawBox[3]>rawBox[1]){
  const ds=rows.map(r=>project(r,rawBox)),span=hi(rawBox[3]-rawBox[1],rawBox[2]-rawBox[0]);
  if(ds.every(d=>lo(...d)<=hi(12,span*.40))){box=rawBox;sides=ds.map(d=>d.indexOf(lo(...d)));origin='native-rect'}
 }
 if(!box){
  const edgesFor=r=>[r.x,r.y,r.x,r.y].map((n,i)=>Math.abs(n-edges[i])<eps),on=rows.map(edgesFor),counts=edges.map((_,i)=>on.filter(t=>t[i]).length);
  if(on.some(a=>!a.some(Boolean)))return null;
  const spans=edges.map((_,i)=>{const a=rows.filter((r,j)=>on[j][i]).map(r=>i%2?r.x:r.y);return a.length?hi(...a)-lo(...a):0}); sides=on.map(a=>[0,1,2,3].filter(i=>a[i]).sort((i,j)=>counts[j]-counts[i]||spans[j]-spans[i])[0]);
  const lanes=[[],[],[],[]];rows.forEach((r,i)=>lanes[sides[i]].push(sides[i]%2?r.x:r.y));
  const gaps=lanes.flatMap(a=>[...new Set(a)].sort((x,y)=>x-y).map((n,i,s)=>i?n-s[i-1]:0).filter(z=>z>eps)).sort((x,y)=>x-y);
  const pitch=gaps.length?gaps[Math.floor((gaps.length-1)/2)]:12;
  let stub=lo(20,hi(3,pitch*.9),(edges[2]-edges[0])*.18,(edges[3]-edges[1])*.18);
  for(let i=0;i<4;i++){const cross=lanes[(i+1)%4].concat(lanes[(i+3)%4]);if(cross.length&&lanes[i].length){const d=i<2?lo(...cross)-edges[i]:edges[i]-hi(...cross);if(d>eps)stub=lo(stub,d);else if(d<-eps)return null}}
  box=edges.map((x,i)=>x+(i<2?1:-1)*(lanes[i].length?stub:-pitch));origin='pin-envelope';
  if(rows.some((r,i)=>!Number.isFinite(project(r,box)[sides[i]])))return null;
 }
 const [l,t,r,b]=box,w=r-l,h=b-t;if(w<10||h<10)return null;
 const bySide=[[],[],[],[]];rows.forEach((q,i)=>bySide[sides[i]].push(sides[i]%2?q.x:q.y));
 const gaps=bySide.flatMap(a=>[...new Set(a)].sort((x,y)=>x-y).map((x,i,s)=>i?x-s[i-1]:0).filter(v=>v>eps));
 const size=lo(12,hi(3,(gaps.length?lo(...gaps):16)*.64),w/6,h/5),cx=(l+r)/2,cy=(t+b)/2;
 const node=(p,tag,a,text)=>{const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v] of Object.entries(a))n.setAttribute(k,v);if(text!=null)n.textContent=text;p.append(n);return n};
 const g=node(parent,'g',{'data-native-ic':origin,'class':'rc-native-ic','pointer-events':'none'}),ink='var(--sch-symbol,'+fg+')';
 node(g,'rect',{x:l,y:t,width:w,height:h,fill:bg,stroke:ink,'stroke-width':1.65,'data-chip-body':''});
 const label=(x,y,txt,anchor,sz,a={},limit)=>{const n=node(g,'text',{x,y,fill:ink,stroke:'none','font-family':'Segoe UI,Arial,sans-serif','font-size':sz,'text-anchor':anchor,...a},txt);if(limit&&String(txt).length*sz*.62>limit){n.setAttribute('textLength',limit);n.setAttribute('lengthAdjust','spacingAndGlyphs')}return n};
 rows.forEach((q,i)=>{const {x,y,num,name,id}=q,s=sides[i],ex=[l,x,r,x][s],ey=[y,t,y,b][s];
  node(g,'line',{x1:x,y1:y,x2:ex,y2:ey,stroke:ink,'stroke-width':1.45,'data-chip-pin-line':id,'data-side':['left','top','right','bottom'][s]});
  if(s===0||s===2){const sg=s===0?1:-1;
   label(ex+sg*3,y+size*.34,name,sg===1?'start':'end',size,{'data-chip-pin-name':id},w*.29);
   label(ex-sg*2,y-2,num,sg===1?'end':'start',size*.86,{'data-chip-pin-number':id});
  }else{const sg=s===1?1:-1,ny=ey+sg*3;
   label(x+size*.3,ny,name,sg===1?'start':'end',size,{transform:'rotate(90 '+(x+size*.3)+' '+ny+')','data-chip-pin-name':id},h*.23);
   const py=ey-sg*2;label(x-2,py,num,sg===1?'start':'end',size*.86,{transform:'rotate(-90 '+(x-2)+' '+py+')','data-chip-pin-number':id});
  }
  if(drawNC&&q.nc)node(g,'path',{d:'M'+(x-3)+' '+(y-3)+' l6 6 m-6 0 l6 -6',fill:'none',stroke:ink,'stroke-width':1.4,'data-chip-nc':id});
 });
 const cap=size*1.29;label(cx,cy-cap*.12,ref,'middle',cap,{'font-weight':670,'data-chip-ref':''},w*.64);
 if(value)label(cx,cy+cap*1.03,value,'middle',size,{'data-chip-value':''},w*.72);
 return box;
}
function rcNativeBoxTransform(box,cx,cy,angle=0,mirror=false){
 if(!Array.isArray(box)||box.length!==4||!box.every(Number.isFinite))return null;
 const v=box.slice(0,2),u=box.slice(2),f=([x,y])=>{if(mirror)x=-x;switch((angle%360+360)%360){case 90:[x,y]=[-y,x];break;case 180:x=-x;y=-y;break;case 270:[x,y]=[y,-x];break;}return [cx+x,cy+y]},a=f(v),b=f(u);return [Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0]),Math.max(a[1],b[1])];
}

function rcRenderSheet(s,g,{source=g,regs=[],editorRegionView='',editorHandoffView=null,select=()=>{},output=null,valueFor=p=>p.value}={}){
 const drawing=g.editorDrawing;
 const markLabels=Array.isArray(drawing?.labels)?rcNativeVisibleLabels(drawing.labels,g.wires,true):[], markNotes=Array.isArray(drawing?.notes)?drawing.notes:[];
 const NS='http://www.w3.org/2000/svg', paper='#182023', ink='#d4e3d9', muted='#bdcac8', netColor='#8dacaa',accent='#88e4c1',guide='#bbccc7';
 s.replaceChildren();s.setAttribute('xmlns',NS);s.classList.add('wired-sheet');s.setAttribute('role','img');
 const mk=(tag,a={},parent=s,txt)=>{let n=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(a))n.setAttribute(k,v);if(txt!=null)n.textContent=txt;parent.append(n);return n};
 const L=(p,x1,y1,x2,y2,color=ink,width=1.8)=>mk('line',{x1,y1,x2,y2,stroke:color,'stroke-width':width,'stroke-linecap':'round'},p);
 const P=(p,d,color=ink,width=1.8,fill='none')=>mk('path',{d,stroke:color,'stroke-width':width,fill,'stroke-linecap':'round','stroke-linejoin':'round'},p);
 const txt=(p,x,y,text,size,color,anchor='start',weight=400)=>mk('text',{x,y,'font-family':'Microsoft YaHei,Segoe UI,Arial,sans-serif','font-size':size,fill:color,'text-anchor':anchor,'font-weight':weight,'pointer-events':'none'},p,text);
 const key=(x,y)=>x+','+y, deg=new Map(), pinset=new Set(), ends=new Map(), segs=[],placed=[],parts=[],labels=[];
 for(const p of g.parts)for(const [x,y] of p.pins)pinset.add(key(x,-y));
 for(const [i,w] of g.wires.entries()){let [x,y]=w.a,[u,v]=w.b;y=-y;v=-v;segs.push([x,y,u,v,w.net,i]);for(const [a,b] of [[x,y],[u,v]]){const k=key(a,b);deg.set(k,(deg.get(k)||0)+1);ends.set(k,[a,b,w.net])}}
 const all=[...ends.values(),...regs.flatMap(r=>[[r.x,r.y],[r.x+r.w,r.y+r.h]]),...g.parts.flatMap(p=>[[p.x,-p.y],...p.pins.map(q=>[q[0],-q[1]])])], X=all.map(p=>p[0]),Y=all.map(p=>p[1]),left=Math.min(...X)-47,top=Math.min(...Y)-74,right=Math.max(...X)+52,bottom=Math.max(...Y)+43,box=[left,top,right-left,bottom-top];
 const region=regs.find(q=>q.id===editorRegionView);
 s.setAttribute('viewBox',(region?[region.x-28,region.y-28,region.w+56,region.h+56]:(editorHandoffView||box)).join(' '));s.setAttribute('aria-label',g.sheet.replace(' · 实线版','')+'，逐引脚物理连线图');
 mk('title',{},s,g.sheet);mk('desc',{},s,'实点表示电气连接；跨线处的断口表示不相连。元件标签分别给出位号和数值。');
 const defs=mk('defs'),grid=mk('pattern',{id:'sheetDots',width:14,height:14,patternUnits:'userSpaceOnUse'},defs);
 mk('circle',{cx:1,cy:1,r:1,fill:'#344346'},grid);
 mk('rect',{x:left,y:top,width:box[2],height:box[3],fill:paper,'pointer-events':'none'});
 mk('rect',{x:left,y:top,width:box[2],height:box[3],fill:'url(#sheetDots)','pointer-events':'none','data-layer':'grid'});
 for(const [i,q] of regs.entries()){
   mk('rect',{'data-spec-region':q.id,x:q.x,y:q.y,width:q.w,height:q.h,rx:7,stroke:'#749da1','stroke-opacity':.65,'stroke-dasharray':'9 5',fill:'none','pointer-events':'none'});
   txt(s,q.x+10,q.y+19,q.title,14,accent,'start',680);
 }
 const stages=[
 ['双 T',[[0,'输入'],[180,'双 T 选频网络'],[510,'隔直输出']]],
 ['包络',[[0,'交流输入'],[230,'峰值整流与保持'],[535,'低通输出']]],
 ['两级共射',[[0,'输入耦合'],[180,'第一级 · 共射'],[461,'级间耦合'],[640,'第二级 · 共射'],[879,'输出']]],
 ['对称三段',[[0,'输入与负载'],[235,'正向软限幅'],[605,'反向软限幅']]],
 ['施密特',[[0,'输入滤波与钳位'],[428,'参考电源'],[568,'正反馈与差分对'],[1088,'射极跟随'],[1290,'输出滤波']]],
 ['倍压',[[-110,'输入'],[0,'第 1 级'],[196,'第 2 级'],[338,'第 3 级'],[480,'第 4 级'],[622,'第 5 级'],[764,'第 6 级'],[918,'输出滤波']]]
 , ...[["有源音频带通", [[-35, "偏置与缓冲"], [300, "输入 / 两级有源高通"], [904, "二阶低通 1"], [1224, "二阶低通 2"], [1510, "隔直驱动"]]], ["双比较器窗口报警", [[-80, "输入防护"], [175, "双阈值分压"], [385, "上/下限比较"], [715, "肖特基合并"], [1020, "互补 MOS 输出"]]], ["CMOS 双沿脉冲", [[-145, "输入滤波与 RC 延时"], [500, "NAND 1"], [822, "NAND 2"], [1144, "NAND 3"], [1466, "NAND 4 / 异或"], [1798, "输出驱动"]]]]
 ].find(([t])=>g.sheet.includes(t))?.[1]||[];
 for(let i=0;i<stages.length;i++){const [x,name]=stages[i],to=i+1<stages.length?stages[i+1][0]-20:right-23;L(s,x,top+24,to,top+24,'#465759',1);txt(s,x,top+17,name,10,guide,'start',650)}

 const fg=n=>n===output?accent:netColor;
 const wires=mk('g',{'data-layer':'wires'});
 for(const [x,y,u,v,n,i] of segs){const l=L(wires,x,y,u,v,fg(n),1.7);l.dataset.netId=n;mk('title',{},l,n);
 let hit=L(wires,x,y,u,v,'transparent',10);hit.classList.add('wire');hit.style.cursor='crosshair';hit.dataset.meterNet=n;hit.dataset.wireIndex=source.wires.indexOf(g.wires[i]);hit.onclick=e=>select(n,e,g.wires[i])}
 // Bare interior crossings: a short break in the horizontal line, no junction dot.
 for(const [x,y,u,v,n] of segs){if(x!==u)continue;for(const [a,b,c,d,m] of segs){if(m===n||b!==d||!((x-a)*(x-c)<0&&(b-y)*(b-v)<0))continue;L(s,x-3.5,b,x+3.5,b,paper,3);L(s,x,b-4,x,b+4,fg(n),1.7)}}
 for(const [k,count] of deg){const [x,y,n]=ends.get(k);if(count+(pinset.has(k)?1:0)>=3)mk('circle',{cx:x,cy:y,r:2.8,fill:fg(n),'pointer-events':'none','data-junction':n})}
 for(const [k,count] of deg){if(drawing||count!==1||pinset.has(k))continue;const [x,y,n]=ends.get(k);
   if(n==='GND'){const pg=mk('g',{'data-label-kind':'ground'});for(let i=0;i<3;i++)L(pg,x-8+i*2.5,y+i*3,x+8-i*2.5,y+i*3,ink,1.6);txt(pg,x,y+19,'GND',8,muted,'middle',650);placed.push([x-12,y-2,x+12,y+21]);}
   else if(['IN','OUT','VCC'].includes(n)||(g.editorPageNames&&source.wire_named_anchors?.[n]?.some(q=>q[0]===x&&q[1]===-y))){const pg=mk('g',{'data-label-kind':n==='VCC'?'power':'net'});mk('circle',{cx:x,cy:y,r:3.2,stroke:fg(n),'stroke-width':1.7,fill:paper},pg);txt(pg,x,y-8,n,12,fg(n),'middle',750);placed.push([x-16,y-21,x+16,y+4]);}}
 for(const q of markNotes){if(!Number.isFinite(q?.x)||!Number.isFinite(q?.y)||typeof q.text!=='string')continue;txt(s,q.x,q.y,q.text,12,'#e3ba7e');}
 for(const q of markLabels){
  if(!Number.isFinite(q?.x)||!Number.isFinite(q?.y)||typeof q.name!=='string')continue;
  const {x,y}=q,name=q.name,inkq=fg(name),ls=mk('g',{'data-editor-supplied-label':name,'data-label-kind':q.kind,'data-label-source-id':q.sourceId||'','pointer-events':'none'});
     const place=(dx,dy,align='start',str=name)=>{const pos=rcNamePosition(q,'name'),tx=x+(pos?.dx??dx),ty=y+(pos?.dy??dy),a=pos?.align||align;
    const n=txt(ls,tx,ty,str,10,inkq,a),w=String(str).length*6.5+3,l=tx-(a==='end'?w:a==='middle'?w/2:0);placed.push([l,ty-10,l+w,ty+2]);return n;};
   if(q.kind==='ground'){L(ls,x,y,x,y+8,inkq,1.6);for(let i=0;i<3;i++)L(ls,x-8+i*2.5,y+8+i*3,x+8-i*2.5,y+8+i*3,inkq,1.6);placed.push([x-10,y,x+10,y+17]);place(0,26,'middle',/^(0|GND)$/i.test(name||'')?'GND':name||'GND');}
  else if(q.kind==='power'){P(ls,'M '+x+' '+y+' v -13 m -5 5 5 -5 5 5',inkq,1.6);place(7,-10);}
  else {place(12,-4);}
 }
 for(const p of g.parts){let ps=p.pins.map(([x,y])=>[x,-y]),cx=p.x,cy=-p.y,kind=p.kind;let dense=null;const group=mk('g',{'data-part':p.ref,'data-instance-id':p.id});mk('rect',{x:cx-10,y:cy-9,width:20,height:18,fill:'transparent','pointer-events':'all',class:'param-part-hit'},group);
   if(kind==='U'||kind==='M'){
      group.setAttribute('data-active-family',p.model_type||kind);
      const by=Object.fromEntries(p.pin_roles.map((r,i)=>[r,ps[i]]));
      const clip=(v,lo,hi)=>Math.min(hi,Math.max(lo,v));
      const pair=(role,lx,ly)=>{
        const q=by[role];if(!q)return;const [a,b]=q,x=cx+lx,y=cy+ly;
        const draw=(u,v,w,z)=>{if(u!==w||v!==z)L(group,u,v,w,z).setAttribute('data-component-lead',role)};
        if(a===x||b===y){draw(a,b,x,y);return;}
        if(['VP','VN','D','S'].includes(role)){const mid=(b+y)/2;draw(a,b,a,mid);draw(a,mid,x,mid);draw(x,mid,x,y);}
        else {const mid=(a+x)/2;draw(a,b,mid,b);draw(mid,b,mid,y);draw(mid,y,x,y);}
      };
      const x=cx,y=cy;
      if(kind==='U'){
         P(group,'M '+(x-24)+' '+(y-25)+' L '+(x+23)+' '+y+' '+(x-24)+' '+(y+25)+' Z',ink,1.8,paper);
         const offset=(role,axis,fallback)=>by[role]?by[role][axis]-(axis?cy:cx):fallback;
         const py=clip(offset('POS',1,-18),-22,-8),ny=clip(offset('NEG',1,18),8,22);
         pair('POS',-24,py);pair('NEG',-24,ny);pair('OUT',23,0);
         for(const [role,dir] of [['VP',-1],['VN',1]]){const lx=clip(offset(role,0,-4),-18,14);pair(role,lx,dir*25*(23-lx)/47);}
         const plusY=clip(py,-19,-9),minusY=clip(ny,9,19);
         L(group,x-20,y+plusY,x-13,y+plusY);L(group,x-16.5,y+plusY-3,x-16.5,y+plusY+3);L(group,x-20,y+minusY,x-13,y+minusY);
         if(p.value.includes('COMP'))P(group,'M '+(x-10)+' '+(y-4)+' h 5 v 8 h 6',ink,1.2);
         parts.push([x-25,y-26,x+24,y+26]);
      }else{
         const pmos=p.value.includes('PMOS'),pol=pmos?-1:1;
         pair('G',-6,0);L(group,x-6,y-13,x-6,y+13);
         for(const [a,b] of [[-13,-5],[-3,3],[5,13]])L(group,x,y+a,x,y+b);
         const lane=role=>clip((by[role]?.[0]??(x+16))-x,9,24),src=lane('S'),drn=lane('D');
         pair('B',src,0);L(group,x,y,x+src,y);L(group,x+src,y,x+src,y+11*pol);
         L(group,x,y-11*pol,x+drn,y-11*pol);L(group,x,y+11*pol,x+src,y+11*pol);
         pair('S',src,11*pol);pair('D',drn,-11*pol);
         P(group,pmos?'M '+(x+12)+' '+y+' l -6 -3 v 6 z':'M '+(x+2)+' '+y+' l 6 -3 v 6 z',ink,1.0,ink);
         parts.push([x-9,y-15,x+19,y+15]);
      }
   } else if(kind==='Z'||kind==='TERMINAL'||kind==='CONTACT'||kind==='UNSUPPORTED'||(kind==='X'&&ps.length>2)){
      const meta=p.sourceMetadata;
      dense=rcDrawNativeBox(group,ps.map(([x,y],i)=>{const z=meta?.pins?.[i]||{},id=p.pin_numbers?.[i]??z.id??String(i+1);return {x,y,id,num:z.number??id,name:z.name??p.pin_roles[i]??'',nc:z.nc===true}}),p.ref,p.model_label||p.value,rcNativeBoxTransform(meta?.nativeBodyRect,cx,cy,meta?.nativeBodyRotation,meta?.nativeBodyMirror),paper,ink,true);
      if(dense){parts.push(dense);const hit=group.querySelector('rect.param-part-hit');if(hit){hit.setAttribute('x',dense[0]);hit.setAttribute('y',dense[1]);hit.setAttribute('width',dense[2]-dense[0]);hit.setAttribute('height',dense[3]-dense[1]);}}else{
      const sx=Math.max(16,Math.min(32,Math.max(0,...ps.map(([x])=>Math.abs(x-cx)))-12));
      const sy=Math.max(12,Math.min(90,Math.max(0,...ps.map(([,y])=>Math.abs(y-cy)))));
      mk('rect',{x:cx-sx,y:cy-sy,width:2*sx,height:2*sy,rx:2,fill:paper,stroke:ink},group);
      ps.forEach(([x,y],i)=>{let lx=Math.max(cx-sx,Math.min(cx+sx,x)),ly=Math.max(cy-sy,Math.min(cy+sy,y));if(x!==lx&&y!==ly){const horizontal=Math.abs((x-cx)/sx)>=Math.abs((y-cy)/sy),q=horizontal?[x,ly]:[lx,y];L(group,x,y,...q);L(group,...q,lx,ly)}else L(group,x,y,lx,ly);txt(group,lx+(x<cx?3:-3),ly-3,p.pin_roles[i],6,muted,x<cx?'start':'end')});
      parts.push([cx-sx,cy-sy,cx+sx,cy+sy]);}
   } else if(kind==='Q'){let [c,b,e]=p.symbol_order?p.symbol_order.map(i=>ps[i]):ps;L(group,...b,cx-5,cy);L(group,cx-5,cy-12,cx-5,cy+12,ink,2.6);
     P(group,'M '+(cx-5)+' '+(cy-5)+' L '+c[0]+' '+(cy-14)+' V '+c[1]);P(group,'M '+(cx-5)+' '+(cy+5)+' L '+e[0]+' '+(cy+14)+' V '+e[1]);
     P(group,'M '+(cx+12)+' '+(cy+7.4)+' l 6.4 6.1 -8.8 -.9 z',ink,1.1,ink);parts.push([cx-21,cy-21,cx+21,cy+21]);}
   else{let [a,b]=ps,ang=Math.atan2(b[1]-a[1],b[0]-a[0])*180/Math.PI;group.setAttribute('transform','translate('+cx+' '+cy+') rotate('+ang+')');
     const rad=kind==='C'?2.8:kind==='R'?10:6,cos=Math.cos(ang*Math.PI/180),sin=Math.sin(ang*Math.PI/180);
     // Project each actual imported pin into symbol coordinates, not a fixed 20-unit stub.
     for(const [i,q] of [a,b].entries()){const dx=q[0]-cx,dy=q[1]-cy,px=dx*cos+dy*sin,py=-dx*sin+dy*cos;
       const lead=L(group,px,py,i===0?-rad:rad,0);lead.setAttribute('data-pin-lead',String(p.pin_numbers?.[i]||i+1));}
     if(kind==='R')mk('rect',{x:-10,y:-4.5,width:20,height:9,stroke:ink,'stroke-width':1.7,fill:paper},group);
     else if(kind==='C'){L(group,-2.8,-9,-2.8,9,ink,2.2);L(group,2.8,-9,2.8,9,ink,2.2);}
     else if(kind==='D'){P(group,'M -6 -7 L 6 0 -6 7 Z',ink,1.7,paper);L(group,6,-7,6,7,ink,2)}
     let horiz=a[1]===b[1];parts.push([cx-(horiz?20:10),cy-(horiz?10:20),cx+(horiz?20:10),cy+(horiz?10:20)]);}
      if(p.labelLayout){for(const [f,sel] of [['ref','[data-chip-ref]'],['value','[data-chip-value]']])rcPlaceName(group.querySelector(sel),rcNamePosition(p,f),cx,cy);}
   let value=valueFor(p);
   const tag=({'GENERIC-OPAMP-1':'OP AMP','GENERIC-COMP-1':'COMP','GENERIC-NMOS-1':'NMOS','GENERIC-PMOS-1':'PMOS'})[value]||value;
   if(!dense)labels.push({p,cx,cy,wide:ps[0]?.[1]===ps[1]?.[1],value:p.model_label||tag});mk('title',{},group,p.ref+' '+value);
 }
 function overlaps(a,b,pad=0){return a[0]<b[2]+pad&&a[2]+pad>b[0]&&a[1]<b[3]+pad&&a[3]+pad>b[1]}
 const wireBoxes=segs.map(([x,y,u,v])=>[Math.min(x,u)-1,Math.min(y,v)-1,Math.max(x,u)+1,Math.max(y,v)+1]);
 for(const {p,cx,cy,wide,value} of labels){
    let label=mk('g',{'data-label':p.ref,'data-instance-label':p.id,'pointer-events':'none'}),t1=txt(label,0,0,p.ref,10.5,ink,'middle',750),t2=txt(label,0,12,value,10,muted,'middle',500);
    let bb=label.getBBox(),half=Math.max(10,bb.width/2),rs=13+half;
    let options=wide?[[0,-27],[0,19],[-10,-27],[10,-27],[0,-37],[0,30]]:[[rs,-3],[-rs,-3],[rs,-16],[-rs,-16],[rs,13],[-rs,13],[rs,-28],[-rs,-28]];
    if(p.kind==='U'||p.kind==='M'){
      options=[];
      for(const dy of [-3,-19,13,-32,24,-45,38,-58,52]){
        let edge=p.kind==='U'?30:22;
        for(const dx of [edge+half,-edge-half,edge+half+18,-edge-half-18,0,edge+half+33,-edge-half-33])options.push([dx,dy]);
      }
    }
    if(p.kind==='Q')options=[[rs+12,-6],[-rs-13,-18],[rs+12,7],[rs+12,-21],[-rs-13,8]];
    let best=null;
    for(let j=0;j<options.length;j++){let [dx,dy]=options[j];const x=cx+dx,y=cy+dy,r=[x+bb.x-1,y+bb.y-1,x+bb.x+bb.width+1,y+bb.y+bb.height+1];
       let obs=parts.filter(a=>overlaps(a,r,1)).length,wire=wireBoxes.filter(a=>overlaps(a,r,1)).length,prev=placed.filter(a=>overlaps(a,r,1)).length;
       let score=100*(obs+prev)+28*wire+j/15;if(!best||score<best.score)best={x,y,r,score,obs,wire,prev};}
    label.setAttribute('transform','translate('+best.x+' '+best.y+')');label.setAttribute('data-clear',String(!(best.obs+best.wire+best.prev)));placed.push(best.r);
    for(const [n,f] of [[t1,'ref'],[t2,'value']]){const pos=rcNamePosition(p,f);if(!pos)continue;
      rcPlaceName(n,pos,cx-best.x,cy-best.y);const a=n.getBBox();placed.push([a.x+best.x,a.y+best.y,a.x+best.x+a.width,a.y+best.y+a.height]);}
 }
 return {paper,box};
}
