'use strict';
(()=>{
 const el=id=>document.getElementById(id),all=s=>[...document.querySelectorAll(s)];
 const h=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const labels={matrix:'工况对比',comparison:'副本试算',selection:'电阻选值'};
 const short=n=>String(n||'').replace(/^s_[a-f0-9]{24,}:/i,'');
 const date=n=>new Date(n).toLocaleString('zh-CN',{year:'numeric',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
 const ohm=v=>v>=1e6?(v/1e6)+' MΩ':v>=1e3?(v/1e3)+' kΩ':v+' Ω';
 const range=t=>[t.spec.min!=null?'≥ '+t.spec.min:'',t.spec.max!=null?'≤ '+t.spec.max:''].filter(Boolean).join('，')+' '+t.unit;
 const runIcon='<svg viewBox="0 0 18 18" aria-hidden="true"><path d="M4 2.5L15 9L4 15.5Z" stroke-linejoin="round"/></svg>';
 let rows=[],selected='',mode='all',ticket=0,refreshTicket=0,locate=null;
 const pane=el('detail');
 async function api(action,data={},save=false){
  const headers={'Content-Type':'application/json','X-RC-Lab':'design'};
  if(save)headers['X-RC-Study']='confirm';
  const response=await fetch('/design/'+action,{method:'POST',headers,body:JSON.stringify(data)});
  const result=await response.json();
  if(!response.ok||result.error)throw Error(result.error||'无法读取本机复算项目。');
  return result
 }
 function alertPane(text){
  pane.setAttribute('aria-busy','false');
  pane.innerHTML=`<div class="welcome"><h2>未能打开项目</h2><p class="problem">${h(text)}</p><a href="/">重新导入图纸</a></div>`
 }
 function empty(){
  ticket++;selected='';locate=null;pane.setAttribute('aria-busy','false');
  const filtered=rows.length>0&&mode!=='archive';
  pane.innerHTML=`<div class="welcome"><h2>${mode==='archive'?'归档中没有匹配项':filtered?'没有找到对应的复算项目':'从一张原理图开始'}</h2>
   <p>${filtered?'换一个位号或项目名称，也可以切换到“全部”。':mode==='archive'?'归档只会收起本机条目，项目和图纸仍会保留。':'在静态仿真中保存两组工况，运行并保存结果所用的条件。以后可以从这里重新计算。'}</p>
   <div class="row"><a class="launch" href="/design?tab=static&example=selection">${runIcon}试用电阻选值</a><a href="/">导入自己的工程</a></div></div>`
 }
 const visible=()=>{
  const word=el('filter').value.trim().toLocaleLowerCase();
  return rows.filter(r=>(mode==='archive'?r.archived:!r.archived&&(mode==='all'||(mode==='matrix'?r.mode!=='selection':r.mode===mode)))&&
   r.searchText.includes(word))
 };
 function list(prefer=selected,force=false){
  for(const b of all('[data-filter]'))b.setAttribute('aria-pressed',String(b.dataset.filter===mode));
  const candidates=visible();
  el('count').textContent=`${candidates.length} 个${mode==='archive'?'已归档':''}项目`;
  const next=candidates.find(r=>r.id===prefer)||candidates[0];
  el('list').innerHTML=candidates.map(r=>`<button class="item" data-study="${h(r.id)}" aria-current="${next?.id===r.id}">
   <strong>${h(r.title)}</strong><small><span>${h(labels[r.mode])}</span><span>${h(r.count)} 个工况</span>
   <span>${r.demo?'教学电路':h(r.parts)+' 件'}</span></small></button>`).join('')||'<div class="center">没有匹配的项目</div>';
  for(const b of all('[data-study]'))b.onclick=()=>open(b.dataset.study,true);
  if(!next)return empty();
  if(force||next.id!==selected)open(next.id);
  else locate?.(el('filter').value);
  const mark=el('list').querySelector('[aria-current=true]');
  if(mark){
   const listBox=el('list').getBoundingClientRect(),item=mark.getBoundingClientRect();
   if(item.top<listBox.top||item.bottom>listBox.bottom)el('list').scrollTop+=item.top-listBox.top-5
  }
 }
 async function refresh(prefer=selected){
  const seq=++refreshTicket;
  el('refresh').disabled=true;
  try{
   const loaded=[];let offset=0,skipped=0;
   do{
    const v=await api('study_list',{offset});
    if(seq!==refreshTicket)return;
    for(const item of v.items){
     const terms=v.index?.[item.revision];
     const searchText=[item.title,item.sheet,item.description,item.ref,item.focus_ref,
       ...terms?.refs||[],...terms?.nets||[]].join(' ').toLocaleLowerCase();
     loaded.push({...item,searchText})
    }
    skipped+=v.skipped;
    offset+=v.items.length+v.skipped;
    if(offset>=v.total||!v.items.length&&!v.skipped)break
   }while(offset<=1000000);
   rows=loaded;
   if(rows.find(x=>x.id===prefer)?.archived)mode='archive';
   list(prefer,true);
   if(skipped)el('count').textContent+='，另有 '+skipped+' 条记录损坏'
  }catch(e){if(seq===refreshTicket)alertPane(e.message)}
  finally{if(seq===refreshTicket)el('refresh').disabled=false}
 }
 function renderDrawing(data,focus){
  const host=el('drawing');
  if(!data.parts.length){host.innerHTML='<div class="noData">此副本没有可用的图纸坐标，仍可复算工况和网表。</div>';return}
  const pageKey=p=>JSON.stringify(p.instance||[p.pageId||'']);
  const pages=new Map();
  for(const p of data.parts){
   const id=pageKey(p);
   if(!pages.has(id))pages.set(id,{label:data.editorPageNames?.[p.pageId]||'图纸 '+(pages.size+1),parts:[],wires:[]});
   pages.get(id).parts.push(p)
  }
  for(const w of data.wires)pages.get(pageKey(w))?.wires.push(w);
  const entries=[...pages.values()];
  let current=Math.max(0,entries.findIndex(pg=>pg.parts.some(p=>p.id===focus)));
  host.innerHTML=`<div class="sheetTools"><div><b>图纸预览</b>
    <select id="sheet" aria-label="预览页" ${pages.size===1?'hidden':''}>${entries.map((p,i)=>`<option value="${i}">${h(p.label)}</option>`).join('')}</select></div>
    <div><input id="needle" type="search" placeholder="位号或网络" aria-label="在图纸中定位位号或网络" autocomplete="off" list="suggest">
    <datalist id="suggest">${[...new Set(data.parts.flatMap(p=>[p.ref,...p.nets.map(short)]))].filter(Boolean).sort().map(x=>`<option value="${h(x)}"></option>`).join('')}</datalist>
    <button id="seek">查找</button><button id="center">定位元件</button><button id="fit">整页</button>
    <button id="smaller" aria-label="缩小预览">−</button><button id="bigger" aria-label="放大预览">＋</button></div></div>
    <svg id="canvas" class="sheetCanvas" tabindex="0" aria-label="原理图，可拖动或按方向键平移，按加减号缩放，按 Home 显示整页"></svg><div id="sheetMeta" class="sheetMeta" role="status"></div>`;
  const svg=el('canvas'),meta=el('sheetMeta');
  el('sheet').value=String(current);
  let bounds=[],box=[],chosen=null;
  const setBox=x=>{box=x;svg.setAttribute('viewBox',x.join(' '))};
  const zoom=(f,anchor)=>{
   const [x,y,w,h]=box;
   if(w*f>Math.max(bounds[2]*1.5,1200)||w*f<55)return;
   const a=anchor||{x:x+w/2,y:y+h/2};
   setBox([a.x+(x-a.x)*f,a.y+(y-a.y)*f,w*f,h*f])
  };
  const pan=(from,dx,dy)=>{
   const [x,y,w,h]=from,[a,b,u,v]=bounds;
   setBox([Math.min(a+u-w*.1,Math.max(a-w*.9,x+dx)),Math.min(b+v-h*.1,Math.max(b-h*.9,y+dy)),w,h])
  };
  let drag=null,swallow=false;
  svg.onpointerdown=e=>{
   if(!e.isPrimary||e.button!==0)return;
   const matrix=svg.getScreenCTM();
   if(!matrix)return;
   swallow=false;drag={id:e.pointerId,x:e.clientX,y:e.clientY,from:box,scale:matrix.a}
  };
  svg.onpointermove=e=>{
   if(!drag||e.pointerId!==drag.id)return;
   const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
   if(!swallow&&Math.hypot(dx,dy)<5)return;
   if(!swallow){swallow=true;svg.setPointerCapture(e.pointerId);svg.classList.add('moving')}
   pan(drag.from,-dx/drag.scale,-dy/drag.scale)
  };
  svg.onpointerup=svg.onpointercancel=svg.onlostpointercapture=e=>{
   if(drag&&e.pointerId===drag.id){drag=null;svg.classList.remove('moving')}
  };
  svg.addEventListener('click',e=>{if(swallow){e.stopImmediatePropagation();swallow=false}},true);
  svg.addEventListener('wheel',e=>{
   if(!e.ctrlKey)return;
   e.preventDefault();
   const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
   zoom(e.deltaY>0?1.16:1/1.16,p)
  },{passive:false});
  svg.onkeydown=e=>{
   const x=box[2]/8,y=box[3]/8;
   const move={ArrowUp:[0,-y],ArrowDown:[0,y],ArrowLeft:[-x,0],ArrowRight:[x,0]}[e.key];
   if(move)pan(box,...move);
   else if(e.key==='Home')setBox(bounds);
   else if(['=','+','-'].includes(e.key))zoom(e.key==='-'?1.3:1/1.3);
   else return;
   e.preventDefault()
  };
  function mark(net){
   for(const line of svg.querySelectorAll('[data-net-id]'))line.classList.toggle('onNet',Boolean(net)&&line.dataset.netId===net)
  }
  function select(p,move=true){
   chosen=p;el('center').disabled=!p;mark(null);
   for(const g of svg.querySelectorAll('[data-instance-id],[data-instance-label]')){
    g.classList.toggle('chosen',Boolean(p&&(g.dataset.instanceId===p.id||g.dataset.instanceLabel===p.id)))
   }
   if(!p){meta.textContent='选择图中元件可查看位号和所属网络。';return}
   const nets=[...new Set(p.nets.map(short))];
   meta.innerHTML=`<b>${h(p.ref)}</b><span>${h(p.value||p.model_label||'')}</span><span>${h(nets.slice(0,5).join(' / '))}${nets.length>5?' 等 '+nets.length+' 个网络':''}</span>`;
   if(move){
    const xs=p.pins.map(v=>v[0]),ys=p.pins.map(v=>-v[1]);
    const w=Math.max(345,(Math.max(...xs)-Math.min(...xs))*2.2);
    const ht=Math.max(192,(Math.max(...ys)-Math.min(...ys))*1.65);
    const ratio=Math.max(.75,svg.getBoundingClientRect().width/(svg.getBoundingClientRect().height||242));
    const width=Math.min(bounds[2],Math.max(w,ht*ratio)),height=Math.min(bounds[3],Math.max(ht,w/ratio));
    setBox([Math.min(bounds[0]+bounds[2]-width,Math.max(bounds[0],p.x-width/2)),
      Math.min(bounds[1]+bounds[3]-height,Math.max(bounds[1],-p.y-height/2)),width,height])
   }
  }
  function draw(){
   const pg=entries[current];
   const obj={...data,sheet:pg.label,parts:pg.parts,wires:pg.wires};
   if(pages.size>1)obj.editorDrawing=null;
   bounds=rcRenderSheet(svg,obj,{select:net=>{mark(net);meta.textContent='网络　'+short(net)}}).box;
   setBox(bounds);const p=pg.parts.find(x=>x.id===focus);select(p,Boolean(p&&pg.parts.length>8));
   for(const g of svg.querySelectorAll('[data-instance-id]')){
    const part=pg.parts.find(x=>x.id===g.dataset.instanceId);
    g.onclick=()=>select(part)
   }
  }
  let last='',matches=[],hit=0;
  function seek(value,explicit=false){
   const word=value.trim().toLocaleLowerCase();
   if(!word){last='';el('needle').value='';el('seek').textContent='查找';return}
   if(word!==last){
    const eq=x=>short(x).toLocaleLowerCase()===word;
    matches=data.parts.filter(p=>eq(p.ref));
    if(!matches.length)matches=data.parts.filter(p=>p.nets.some(eq));
    if(!matches.length&&explicit)matches=data.parts.filter(p=>[p.ref,...p.nets].some(x=>short(x).toLocaleLowerCase().includes(word)));
    hit=0;last=matches.length?word:''
   }else if(explicit&&matches.length)hit=(hit+1)%matches.length;
   if(!matches.length){
    if(explicit){meta.textContent='图纸中未找到“'+value+'”，可输入位号或网络名。';el('seek').textContent='查找'}
    return
   }
   const part=matches[hit],index=entries.findIndex(pg=>pg.parts.includes(part));
   if(current!==index){current=index;el('sheet').value=String(index);draw()}
   el('needle').value=value;select(part);
   const net=part.nets.find(n=>short(n).toLocaleLowerCase()===word);
   if(net)mark(net);
   el('seek').textContent=matches.length>1?'下一处 '+(hit+1)+'/'+matches.length:'查找'
  }
  el('needle').oninput=()=>{last='';el('seek').textContent='查找'};
  el('needle').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();seek(el('needle').value,true)}};
  el('seek').onclick=()=>seek(el('needle').value,true);
  el('sheet').onchange=()=>{current=+el('sheet').value;seek('');draw()};
  el('center').onclick=()=>select(chosen);
  el('fit').onclick=()=>setBox(bounds);el('smaller').onclick=()=>zoom(1.3);el('bigger').onclick=()=>zoom(1/1.3);
  draw();locate=seek;seek(el('filter').value)
 }
 function render(v,seq){
  const s=v.study,cfg=v.search||v.selection?.search;
  const isDemo=s.demo||!s.source;
  const rules=v.targets.map(t=>`<div class="rule"><strong>${h(t.label)}</strong><span>${h(range(t))}</span></div>`).join('');
  const check=cfg?`<div class="rule"><strong>${h(s.ref)}　${h(cfg.series)} 系列</strong>
     <span>${h(ohm(cfg.min_ohm))} 至 ${h(ohm(cfg.max_ohm))}</span>
     <small>${v.selection?'复算 '+h(ohm(v.selection.ohm))+' 的'+({low:'负偏差',high:'正偏差',nominal:'标称值'})[v.selection.corner]:cfg.tolerance_pct?'标称与 ±'+h(cfg.tolerance_pct)+'% 两端':'仅标称值'}</small></div>`:'';
  const scenes=v.cases.map(c=>`<div class="scenario"><strong>${h(c.name)}</strong>
    <span>${c.sources.map(src=>h(short(src.net))+'　'+h(src.volts==null?'待填':src.volts+' V')+(src.series_ohm?' / '+h(ohm(src.series_ohm)):'')).join('<br>')}</span>
    ${c.notes.length?`<details><summary>工况说明</summary><ul>${c.notes.map(n=>`<li>${h(n)}</li>`).join('')}</ul></details>`:''}</div>`).join('');
  pane.innerHTML=`<div class="heading"><div><h2>${h(s.title)}</h2>
   <div class="eyeline">${h(labels[s.mode])}　/　${s.demo?'教学电路':h(s.sheet||'原理图副本')}　/　${h(s.parts)} 个器件</div></div>
   <div class="studyLaunchers"><a class="studyMeter" data-study-coverage href="/design?tab=static&view=coverage#study=${h(s.id)}">模型补全</a><a class="studyMeter" data-study-network href="/design?tab=static&view=network#study=${h(s.id)}">多路供电</a><a class="studyMeter" data-study-window href="/design?tab=static&view=window#study=${h(s.id)}">电压对照</a>${v.ldos?.length?`<a class="studyMeter" href="/design?tab=static&ldo=${encodeURIComponent(v.ldos[0])}#study=${h(s.id)}">稳压与压差</a>
    <a class="studyMeter" data-study-sweep href="/design?tab=static&ldo=${encodeURIComponent(v.ldos[0])}&view=sweep#study=${h(s.id)}">电源扫描</a>`:''}<a class="studyMeter" href="/design?tab=static&meter=before#study=${h(s.id)}">测点表</a>
    <a id="openStudy" class="launch" href="/design?tab=static#study=${h(s.id)}">${runIcon}打开并复算</a></div></div>
   <p class="intro">${h(s.description||'将重新求解保存时的直流工况。可在副本中调整参数再另存。')}</p>
   <div class="drawing" id="drawing"></div>
   <div class="infoGrid"><section class="infoBlock"><h3>复算条件</h3>${check}${rules||'<p>按各工况指定的用途、门限和电流限制检查。</p>'}</section>
    <section class="infoBlock"><h3>已保存的工况（${v.cases.length}）</h3>${scenes}</section></div>
   <div class="storage"><div class="facts"><div>保存于 ${h(date(s.created))}　图纸版本 ${h(s.revision.slice(0,10))}</div>
    <div class="row">${isDemo?'':'<button id="checkFile">核对原文件</button><input type="file" id="source" hidden>'}
     <button id="archive">${s.archived?'恢复项目':'移到归档'}</button></div></div>
    <p class="footnote">${isDemo?'教学电路使用设定的器件参数。':'仅使用保存时的解析副本。未跟踪原文件后续变更。'} 仿真读数仍需结合器件资料和实物复核。</p>
    <div id="checkResult" role="status"></div></div>`;
  try{renderDrawing(v.layout,s.focus)}catch(e){el('drawing').innerHTML='<div class="noData">未能绘制预览。仍可打开工况复核计算。</div>'}
  el('archive').onclick=async()=>{
   const button=el('archive');button.disabled=true;
   try{
    await api('study_archive',{id:s.id,archived:!s.archived},true);
    if(seq!==ticket)return;
    mode=s.archived?'all':'archive';await refresh(s.id)
   }catch(e){if(seq===ticket){el('checkResult').textContent=e.message;button.disabled=false}}
  };
  if(!isDemo){
   const input=el('source'),msg=el('checkResult');let comparison=0;
   el('checkFile').onclick=()=>input.click();
   input.onchange=async()=>{
    const file=input.files[0];input.value='';if(!file)return;
    const nonce=++comparison;msg.className='';msg.textContent='正在本机浏览器核对文件…';
    try{
     if(file.size>96*1024*1024)throw Error('文件超过 96 MiB，请核对原始工程或归档。');
     const digest=await crypto.subtle.digest('SHA-256',await file.arrayBuffer());
     if(seq!==ticket||nonce!==comparison)return;
     const matches=[...new Uint8Array(digest)].map(b=>b.toString(16).padStart(2,'0')).join('')===s.source;
     msg.className=matches?'':'problem';
     msg.textContent=matches?'文件内容与保存时的源文件摘要相符。没有上传或替换文件。':'所选文件与保存的源摘要不同。多文件工程可能使用组合摘要。如需分析新版本，请重新导入。'
    }catch(e){if(seq===ticket&&nonce===comparison){msg.className='problem';msg.textContent=e.message}}
   }
  }
 }
 async function open(id,jump=false){
  const seq=++ticket;selected=id;locate=null;
  for(const b of all('[data-study]'))b.setAttribute('aria-current',String(b.dataset.study===id));
  history.replaceState(null,'','#view='+id);
  pane.setAttribute('aria-busy','true');pane.textContent='读取图纸和工况…';
  try{
   const v=await api('study_peek',{id});
   if(seq!==ticket)return;
   render(v,seq);pane.setAttribute('aria-busy','false');
   if(jump&&innerWidth<=800)pane.scrollIntoView({block:'start'})
  }catch(e){if(seq===ticket)alertPane(e.message)}
 }
 for(const b of all('[data-filter]'))b.onclick=()=>{mode=b.dataset.filter;list()};
 el('filter').oninput=()=>list();
 el('help').onclick=()=>el('guide').showModal();
 el('refresh').onclick=()=>refresh();
 const linked=()=>new URLSearchParams(location.hash.slice(1)).get('view')||'';
 window.addEventListener('hashchange',()=>{
  const id=linked();if(id===selected)return;
  el('filter').value='';mode='all';refresh(id)
 });
 refresh(linked())
})();
