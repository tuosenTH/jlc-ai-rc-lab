"""Apply original drafting-workspace UI styling to a prepared RC Lab index."""
import argparse
from pathlib import Path
parser=argparse.ArgumentParser()
parser.add_argument('base',type=Path)
parser.add_argument('output',type=Path)
a=parser.parse_args()
s=a.base.read_text(encoding='utf-8-sig')
def rep(old,new):
 global s
 if s.count(old)!=1:raise RuntimeError((old,s.count(old)))
 s=s.replace(old,new,1)

rep('</style></head>', '''/* Drafting workspace */
[hidden]{display:none!important}
body{background:#14191c}
header{background:#1b2125;border-bottom-color:#30393e}
header>div{height:44px;max-width:none;padding:0 18px;gap:12px}
header strong{font-size:17px;letter-spacing:.04em}
header span{font-size:13px;color:#e2e9e8}
header small{margin-left:auto;font:12px Consolas,monospace}
main{max-width:none;padding:0 12px}
.bar{margin:0 -12px 10px;padding:7px 12px;background:#1e262a;border-bottom:1px solid #344045;gap:7px 8px}
.bar button,.bar select,.toolbar button,.toolbar select{min-height:30px;padding:4px 9px;font-size:12px}
.bar a{font-size:12px;padding:0 3px;text-decoration:none}
#status{font-size:12px;min-height:0;margin-left:auto}
.layout{grid-template-columns:210px minmax(0,1fr) 286px;gap:8px}
.layout[data-nav="off"]{grid-template-columns:minmax(0,1fr) 286px}
section,aside,.projectPane,details.readout{padding:0;border:1px solid #344045;border-radius:5px;background:#1b2327;margin:0 0 8px}
.projectPane{overflow:hidden;color:#c9d4d5}
.panelBar,.workspace .heading{min-height:38px;display:flex;align-items:center;flex-wrap:wrap;gap:6px 9px;
 padding:5px 10px;margin:0;border-bottom:1px solid #344045;background:#242d32}
.panelBar h2,.workspace .heading h2{font-size:13px;font-weight:650;margin:0}
.workspace .heading .actions label{margin:0}
.workspace .heading .actions select{margin:0}
.workspace .sheet{margin:0;border-radius:0 0 4px 4px}
.workspace .sheet svg:not(.wired-sheet){height:clamp(290px,41vw,560px)}
.workspace .sheet svg.wired-sheet{height:clamp(340px,39vw,475px)!important}
.workspace .sheet svg{touch-action:none}
#stageJump:not([hidden]){display:flex;gap:4px;align-items:center;overflow-x:auto;white-space:nowrap;padding:4px 8px;border-bottom:1px solid #344045;background:#20282c}
#stageJump button{font-size:11px;padding:3px 7px;flex:none;color:#c1d4d0}
#stageJump button[aria-current="true"]{color:#b8f4df;border-color:#548c7f;background:#2b4240}
.canvasFoot{padding:5px 10px;color:#aab9b8;background:#20282c;font-size:11px;border-top:1px solid #344045}
#projectState{padding:8px 10px;font-size:12px;line-height:1.55;overflow-wrap:anywhere;min-height:49px}
#projectState small{display:block}
#sampleTree{padding:0 5px 8px}
#sampleTree details{border:0;margin:2px 0}
#sampleTree summary{padding:6px 5px;font-size:12px;font-weight:650}
#sampleTree button{display:block;text-align:left;width:100%;border:1px solid transparent;border-radius:3px;background:none;
 color:#cfdbd8;font-size:12px;padding:5px 7px 5px 14px}
#sampleTree button:hover{background:#29383c;color:#eef5f3}
#sampleTree button[aria-current="true"]{border-color:#466862;background:#29403d;color:#c7f1e2}
aside{padding:12px}
aside .panelBar{margin:0 -12px 10px}
#runDock{margin:-12px -12px 7px;padding:10px 12px 8px;border-radius:5px 5px 0 0;top:0}
aside h2{font-size:13px}aside input,aside select{min-width:0;min-height:31px;padding:4px 6px;font-size:12px}
#outArea #legend,#outArea #cursor{padding:0 10px 5px}
#outArea .heading output{font-size:13px}
#outArea #plot{height:232px}
details.readout summary{padding:8px 10px}
details.readout pre{padding:0 10px 8px}
.sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
@media(max-width:1120px){.layout{grid-template-columns:168px minmax(0,1fr) 252px}.layout[data-nav="off"]{grid-template-columns:minmax(0,1fr) 252px}}
@media(max-width:900px){.layout{grid-template-columns:minmax(0,1fr) 235px}.layout[data-nav="off"]{grid-template-columns:minmax(0,1fr) 235px}.projectPane{grid-column:1/-1}#sampleTree details{display:inline-block;vertical-align:top;min-width:140px}#status{margin-left:0}}
@media(max-width:660px){main{padding:0 7px}.bar{margin:0 -7px 8px;padding:6px 7px}.layout,.layout[data-nav="off"]{display:flex;flex-direction:column}.layout>*{width:100%}header>div{padding:0 9px}.workspace .sheet svg.wired-sheet{height:325px!important}#runDock{top:0}}
</style></head>''')
rep('<span>原理图仿真工作台</span>','<span>仿真工作台</span>')
rep('<h1>电路仿真工作台</h1><p id="modelIntro">导入电路，设置激励，查看真实求解波形。第一次遇到缺模型？ <button id="demoMissing">试走一遍：给 D1 补模型</button>　<a href="/model-lab" target="_blank" rel="noopener">单独测试一个料号</a></p>','<h1 class="sr-only">电路仿真工作台</h1>')
rep('<div class="bar"><button id="pick">','<div class="bar" aria-label="工作台工具栏"><button id="toggleNav" type="button" aria-controls="projectPane" aria-expanded="true">工程面板</button><button id="pick">')
rep('</optgroup></select><small id="status"', '</optgroup></select><button id="demoMissing" type="button">缺模型演示</button><a href="/model-lab" target="_blank" rel="noopener">模型实验室</a><small id="status"')
rep('<div class="layout"><div><section>', '''<div class="layout" id="workspaceLayout"><nav id="projectPane" class="projectPane" aria-label="工程"><div class="panelBar"><h2>工程</h2></div><div id="projectState">未打开图纸<small>从下方选样例，或导入 .eprj</small></div><div id="sampleTree"></div></nav><div class="workspace"><section>''')
rep('<div class="actions"><label>点击走线设置', '''<div class="actions toolbar"><button id="viewMinus" type="button" aria-label="缩小原理图" disabled>−</button><button id="viewPlus" type="button" aria-label="放大原理图" disabled>＋</button><button id="viewFit" type="button" disabled>适合画布</button><label>走线指定''')
rep('<svg id="schematic" aria-label="仿真原理图"></svg></div></section>','<svg id="schematic" aria-label="仿真原理图"></svg></div><div class="canvasFoot">滚轮缩放 · 按住鼠标中键拖动画布 · 双击恢复视图</div></section>')
rep('</div></div><div class="sheet">','</div></div><div id="stageJump" class="toolbar" hidden aria-label="原理图分区"></div><div class="sheet">')
rep('<section><div class="heading"><h2 id="chartTitle">','<section id="outArea"><div class="heading"><h2 id="chartTitle">')
rep('<details><summary>本次仿真网表与求解日志','<details class="readout"><summary>网表与求解日志')
rep("<h2>测试条件</h2>","<div class=\"panelBar\"><h2>仿真设置</h2></div>")
rep("pan.append(clone);let factor=1;", """pan.append(clone);let factor=1,panDrag=null;
     for(const event of ['mousedown','auxclick'])pan.addEventListener(event,e=>{if(e.button===1)e.preventDefault()});
     pan.addEventListener('pointerdown',e=>{
       if(e.button!==1)return;e.preventDefault();pan.setPointerCapture(e.pointerId);
       panDrag={id:e.pointerId,x:e.clientX,y:e.clientY,left:pan.scrollLeft,top:pan.scrollTop};pan.style.cursor='grabbing';
     });
     pan.addEventListener('pointermove',e=>{
       if(panDrag?.id===e.pointerId){pan.scrollLeft=panDrag.left+panDrag.x-e.clientX;pan.scrollTop=panDrag.top+panDrag.y-e.clientY}
     });
     for(const event of ['pointerup','pointercancel','lostpointercapture'])pan.addEventListener(event,e=>{
       if(panDrag?.id===e.pointerId){panDrag=null;pan.style.removeProperty('cursor')}
     });""")
# Insert UI-only navigation and canvas tools after the existing event bindings.
rep('</script></body>', '''// Local drafting workspace: mirrors the original sample selector and keeps existing simulation actions.
(() => {
 const canvas=$('schematic'), tree=$('sampleTree'), pane=$('projectPane'), layout=$('workspaceLayout');
 function setNav(visible){
  pane.hidden=!visible;layout.dataset.nav=visible?'on':'off';
  $('toggleNav').setAttribute('aria-expanded',String(visible));
 }
 $('toggleNav').onclick=()=>setNav(pane.hidden);
 setNav(!matchMedia('(max-width:900px)').matches);
 function activeSample(key){
  for(const b of tree.querySelectorAll('button'))b.setAttribute('aria-current',String(b.dataset.key===key));
  const current=[...tree.querySelectorAll('button')].find(b=>b.dataset.key===key);
  if(current)current.closest('details').open=true;
 }
 const groups=[...$('demo').querySelectorAll('optgroup')];
 // The most capable group stays at the top of the navigator without moving items in the select.
 groups.reverse().forEach((entry,i)=>{
  const group=document.createElement('details');group.open=i===0;
  const title=document.createElement('summary');title.textContent=entry.label;group.append(title);
  for(const opt of entry.children){
   const btn=document.createElement('button');btn.type='button';btn.textContent=opt.textContent;btn.dataset.key=opt.value;
   btn.onclick=()=>{$('demo').value=opt.value;$('demo').dispatchEvent(new Event('change'))};
   group.append(btn);
  }
  tree.append(group);
 });
 $('demo').addEventListener('change',e=>{if(e.target.value)activeSample(e.target.value)},true);
 let drag=null, fitBox=null;
 const jump=$('stageJump');
 const clearStage=()=>jump.querySelectorAll('button').forEach(b=>b.setAttribute('aria-current','false'));
 function zoom(f){
  clearStage();
  const b=canvas.viewBox.baseVal;
  if(!graph||!b.width||b.width*f<10||b.width*f>50000)return;
  canvas.setAttribute('viewBox',[b.x+b.width*(1-f)/2,b.y+b.height*(1-f)/2,b.width*f,b.height*f].join(' '));
 }
 $('viewMinus').onclick=()=>zoom(1.23);$('viewPlus').onclick=()=>zoom(1/1.23);$('viewFit').onclick=()=>{drawSheet();clearStage()};
 canvas.addEventListener('contextmenu',e=>{if(graph)e.preventDefault()});
 for(const event of ['mousedown','auxclick'])canvas.addEventListener(event,e=>{if(graph&&e.button===1)e.preventDefault()});
 canvas.addEventListener('pointerdown',e=>{
  if(!graph||(e.button!==2&&e.button!==1))return;
  const b=canvas.viewBox.baseVal,m=canvas.getScreenCTM();
  if(!m)return;e.preventDefault();clearStage();canvas.setPointerCapture(e.pointerId);canvas.style.cursor='grabbing';
  drag={id:e.pointerId,px:e.clientX,py:e.clientY,x:b.x,y:b.y,w:b.width,h:b.height,sx:m.a,sy:m.d};
 });
 canvas.addEventListener('pointermove',e=>{if(drag?.id===e.pointerId){
   const d=drag;canvas.setAttribute('viewBox',[d.x-(e.clientX-d.px)/d.sx,d.y-(e.clientY-d.py)/d.sy,d.w,d.h].join(' '));
 }});
 function release(e){if(drag?.id===e.pointerId){drag=null;canvas.style.removeProperty('cursor')}}
 canvas.addEventListener('pointerup',release);canvas.addEventListener('lostpointercapture',release);
 const project=$('projectState');
 function refresh(){
  const disabled=!graph;
  for(const id of ['viewMinus','viewPlus','viewFit'])$(id).disabled=disabled;
  const stages=activeDemo?.headings;
  jump.replaceChildren();jump.hidden=!graph||!stages?.length;
  if(!graph){project.textContent='未打开图纸';activeSample(null);return}
  fitBox=canvas.getAttribute('viewBox')?.split(/ +/).map(Number);
  if(stages?.length&&fitBox?.length===4){
   const [left,top,width,height]=fitBox;
   stages.forEach(([at,name],i)=>{
    const btn=document.createElement('button');btn.type='button';btn.textContent=name;
    btn.setAttribute('aria-current','false');btn.onclick=()=>{
     const end=i+1<stages.length?stages[i+1][0]:left+width;
     const windowWidth=Math.max(440,end-at+56);
     const x=Math.max(left,Math.min(left+width-windowWidth,(at+end-windowWidth)/2));
     clearStage();btn.setAttribute('aria-current','true');
     canvas.setAttribute('viewBox',[x,top,windowWidth,height].join(' '));
    };jump.append(btn)
   });
  }
  project.textContent=$('title').textContent.split(' / ')[0];
  const count=document.createElement('small');count.textContent=graph.parts.length+' 个元件 · '+graph.nets.length+' 个网络';
  project.append(count);
  if(activeDemo?.sampleKey)activeSample(activeDemo.sampleKey);
 }
 new MutationObserver(refresh).observe($('title'),{childList:true});
})();
</script></body>''')
a.output.write_text(s,encoding='utf-8')

