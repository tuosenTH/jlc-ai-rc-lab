'use strict';
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.hash.slice(1)).get('project');
const inherited=new URLSearchParams(location.hash.slice(1)).get('static');
if(inherited){
 $('inherited').hidden=false;
 history.replaceState(null,'','/pins#project='+encodeURIComponent(project))
}
const staticInput=()=>inherited&&$('useStatic').checked?JSON.parse(inherited):null;
const fmt=x=>x==null?'—':Number(x.toFixed(6)).toString();
const pretty=obj=>JSON.stringify(obj,null,2);
const clear=el=>el.replaceChildren();
function add(el,tag,text,cls){
 const node=document.createElement(tag);
 if(text!=null)node.textContent=text;
 if(cls)node.className=cls;
 el.append(node);return node
}
let scene,report,draft,parts=[],version=0;
async function post(action,body={}){
 const response=await fetch('/design/pin_'+action,{method:'POST',headers:{'Content-Type':'application/json','X-RC-Lab':'design'},body:JSON.stringify(body)});
 const data=await response.json();
 if(!response.ok||data.error)throw Error(data.error||'服务请求失败');
 return data
}
async function task(fn,wait='正在计算…'){
 const v=++version;
 $('msg').textContent=wait;
 document.querySelectorAll('button,input,textarea,select').forEach(el=>el.disabled=true);
 try{
  await fn();
  if(v===version)$('msg').textContent='';
 }catch(err){$('msg').textContent=err.message;$('msg').scrollIntoView({block:'nearest'})}
 finally{
  document.querySelectorAll('button,input,textarea,select').forEach(el=>el.disabled=false);
  $('save').disabled=!report;$('run').disabled=!scene;
 }
}
function invalidate(){
 report=null;$('result').hidden=true;$('save').disabled=true;
 $('msg').textContent='条件已改变，请重新计算。'
}
function edited(){
 $('run').disabled=false;
 invalidate();$('json').value=pretty(scene)
}
function field(parent,title,value,onChange,kind='text'){
 const label=add(parent,'label',title),input=add(label,'input');
 input.type=kind;input.value=value??'';
 if(kind==='number')input.step='any';
 input.oninput=()=>{onChange(kind==='number'?(input.value===''?null:Number(input.value)):input.value);edited()};
 return input
}
function render(){
 $('controls').hidden=false;$('info').parentElement.hidden=false;
 invalidate();
 for(const key of ['sources','chip','rs','info','netNames'])clear($(key));
 const names=new Set(Object.keys(scene.sources)),out=new Set();
 for(const c of scene.chips){
  const m=c.model;
  for(const n of Object.values(c.nets))names.add(n);
  for(const no of Object.keys(m.outputs))out.add(c.nets[no]);
  add($('chip'),'h3',c.ref+' · '+m.mpn);
  const modes=[...new Set(Object.values(m.outputs).flatMap(r=>(r.rows||[]).map(x=>x[0])).filter(x=>x!=='*'))];
  if(modes.length){
   const select=add(add($('chip'),'label','工作模式'),'select');
   for(const mode of new Set([...modes,c.mode]))select.add(new Option(mode,mode));
   select.value=c.mode;select.onchange=()=>{c.mode=select.value;edited()}
  }
  if(Object.values(m.outputs).some(r=>r.ron_ohm==null))
   field($('chip'),'等效输出内阻假设 · Ω',c.drive_ohm,x=>c.drive_ohm=x,'number');
  add($('info'),'b',c.ref+' · '+m.mpn);
  add($('info'),'p',m.notes);
  add($('info'),'p','供电 '+m.supply.join(' – ')+' V'+(m.levels?'　低 / 高门限 '+m.levels.join(' / ')+' V':'')+(m.limit_mA?'　单脚试算上限 '+m.limit_mA+' mA':''));
  const src=c.source||{};
  if(src.edited)add($('info'),'p','模型已编辑，请重新核对原始依据。');
  const d=add($('info'),'details');add(d,'summary','脚位、判断规则与手册依据');
  add(d,'p',[src.version,src.provider,src.sha256].filter(Boolean).join(' · '));
  if(/^https:\/\/www\.ti\.com\/lit\/ds\/symlink\/[a-z0-9]+\.pdf$/.test(src.url)){
   const a=add(d,'a','打开 TI 手册');a.href=src.url;a.target='_blank';a.rel='noopener'
  }
  for(const [page,text] of m.evidence)add(d,'p','第 '+page+' 页　'+text);
  add(d,'pre',pretty({pins:m.pins,outputs:m.outputs}));
 }
 if(scene.context){
  const x=scene.context;
  add($('info'),'b',x.sheet+' · 局部支路');
  add($('info'),'p',x.scope+'　电源 '+x.supply);
  add($('info'),'p','接入电阻　'+(x.resistors.join('、')||'无'));
  add($('info'),'p','未计入器件　'+(x.omitted.join('、')||'无'))
 }
 scene.resistors.forEach((r,i)=>{
  const div=add($('rs'),'div',null,'branch');
  r.forEach((v,j)=>{
   const input=add(div,'input');
   input.setAttribute('aria-label','电阻 '+(i+1)+' '+['首端网络','末端网络','阻值'][j]);
   if(j<2){names.add(v);input.setAttribute('list','netNames')}
   else {input.type='number';input.step='any'}
   input.value=v;
   input.oninput=()=>{r[j]=j===2?Number(input.value):input.value;edited()};
   if(j<2)input.onchange=()=>render()
  });
  const del=add(div,'button','×');del.title='移除电阻';del.onclick=()=>{scene.resistors.splice(i,1);render()}
 });
 for(const n of names){
  if(!n)continue;
  $('netNames').append(new Option(n,n));
  if(!out.has(n)||Object.hasOwn(scene.sources,n)){
   field($('sources'),n,Object.hasOwn(scene.sources,n)?scene.sources[n]:null,v=>{
    if(v===null)delete scene.sources[n];else Object.defineProperty(scene.sources,n,{value:v,enumerable:true,writable:true,configurable:true})
   },'number')
  }
 }
 $('json').value=pretty(scene)
}
function paint(){
 clear($('summary'));clear($('rows'));
 $('name').textContent=scene.chips.map(c=>c.ref+' · '+c.model.mpn).join(' / ');
 $('badge').textContent=(report.warnings.length?'含待核项':'模型估算')+' · '+report.iterations+' 轮';
 for(const row of report.rows){
  const isOut=row.role==='输出';
  if(isOut){
   const card=add($('summary'),'div',row.ref+' · '+row.name+'　'+row.state,'card');
   add(card,'b',row.volts==null?(row.state==='Z'?'悬空':'待定'):fmt(row.volts)+' V');
   add(card,'span',row.mA==null?'电流待定':fmt(row.mA)+' mA')
  }
  if(!isOut&&$('only').checked)continue;
  const tr=add($('rows'),'tr',null,isOut?'output':'');
  add(tr,'td',row.ref+'.'+row.pin);add(add(tr,'td',row.name),'small',row.net);
  for(const x of [row.role,row.state,fmt(row.volts),fmt(row.mA),row.note])add(tr,'td',x)
 }
 clear($('branches'));$('branchPanel').hidden=!report.branches.length;
 for(const b of report.branches){
  const tr=add($('branches'),'tr');
  for(const v of [b.a,b.b,b.ohm,fmt(b.va),fmt(b.vb),fmt(b.mA)])add(tr,'td',v)
 }
 $('scope').textContent=report.scope;
 $('warnings').textContent=[...report.warnings,...(scene.context?.omitted?.length?['未计入 '+scene.context.omitted.join('、')]:[])].join('　');
 $('result').hidden=false
}
async function run(){
 invalidate();report=await post('solve',{scene});paint()
}
async function load(){
 scene=await post('example',{example:$('examples').value});render();await run()
}
$('only').onchange=()=>report&&paint();
$('examples').onchange=$('load').onclick=()=>task(load);
$('run').onclick=()=>task(async()=>{await run();if(innerWidth<740)$('result').scrollIntoView()});
$('plus').onclick=()=>{const c=scene.chips[0];scene.resistors.push([c.nets[Object.keys(c.model.outputs)[0]],c.nets[c.model.gnd],10000]);render()};
$('json').oninput=()=>{invalidate();$('run').disabled=true;$('msg').textContent='请点击「应用场景并计算」载入 JSON。'};
async function apply(data){
 const answer=await post('solve',{scene:data});scene=data;render();report=answer;paint()
}
$('apply').onclick=()=>task(()=>{
 const data=JSON.parse($('json').value);
 for(const c of data.chips)c.source={...c.source,edited:true};
 return apply(data)
});
$('save').onclick=()=>{
 if(!report)return;
 const link=document.createElement('a');link.download='RC-Lab-pins.json';
 link.href=URL.createObjectURL(new Blob([pretty({format:'pin-study-1',scene,report})],{type:'application/json'}));
 link.click();setTimeout(()=>URL.revokeObjectURL(link.href),2000)
};
$('restore').onclick=()=>$('record').click();
$('record').onchange=()=>task(async()=>{
 const file=$('record').files[0];if(!file)return;
 $('record').value='';
 const data=JSON.parse(await file.text());
 if(data.format!=='pin-study-1')throw Error('不支持此记录');
 await apply(data.scene)
});
function resetDraft(){
 $('draft').hidden=true;$('previewBox').hidden=true;draft=null
}
for(const id of ['pdf','pages','text','mpn'])$(id).oninput=resetDraft;
async function documentData(){
 const file=$('pdf').files[0],text=$('text').value;
 if(file&&text)throw Error('请只选择 PDF 或粘贴文本中的一种');
 if(!file)return {text};
 if(file.size>20*1024**2)throw Error('PDF 超过 20 MiB');
 const pdf=await new Promise((resolve,reject)=>{
  const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);
  reader.onerror=()=>reject(Error('读取文件失败'));reader.readAsDataURL(file)
 });
 const pages=$('pages').value.split(/[,，\s]+/).filter(Boolean).map(Number);
 return {pdf,pages}
}
$('preview').onclick=()=>task(async()=>{
 const preview=await post('pages',await documentData());
 $('excerpt').textContent=pretty(preview.pages);$('previewBox').hidden=false;$('previewBox').open=true
},'正在读取手册…');
$('read').onclick=()=>task(async()=>{
 resetDraft();
 draft=await post('ai',{...await documentData(),mpn:$('mpn').value.trim(),provider:$('provider').value,ai:true,consent:true});
 $('model').value=pretty(draft.model);$('draft').hidden=false;
 $('draft').scrollIntoView({block:'nearest'})
},'AI 正在核对型号、脚表和工作条件…');
function approved(){
 const model=JSON.parse($('model').value);
 return {...draft,model,edited:pretty(model)!==pretty(draft.model)}
}
$('bench').onclick=()=>task(async()=>{
 const {model:m,...source}=approved();
 const nets=Object.fromEntries(Object.entries(m.pins).map(([n,name])=>[n,n+' · '+name]));
 const modes=Object.values(m.outputs).flatMap(x=>x.rows||[]).map(r=>r[0]).filter(x=>x!=='*');
 await apply({chips:[{ref:'U1',model:m,nets,mode:modes[0]||'normal',drive_ohm:25,source}],
 sources:{[nets[m.gnd]]:0,[nets[m.vcc]]:m.supply[0]},resistors:[]})
});
function choose(){
 resetDraft();const part=parts.find(p=>p.id===$('parts').value);
 $('mpn').value=part?.mpn||'';$('bind').hidden=!part?.ready;
 $('generate').open=!part?.ready;
 $('controls').hidden=true;$('result').hidden=true;$('info').parentElement.hidden=true;
 scene=report=null;$('save').disabled=true
}
async function bind(ai){
 const input=await post('bind',{project,static:staticInput(),id:$('parts').value,draft:ai?approved():null});
 scene=input;render();await run()
}
$('bind').onclick=()=>task(()=>bind(false));
$('attach').onclick=()=>task(()=>bind(true));
$('parts').onchange=choose;
$('fromFile').onclick=()=>$('savedModel').click();
$('savedModel').onchange=()=>task(async()=>{
 const file=$('savedModel').files[0];if(!file)return;
 $('savedModel').value='';
 const data=JSON.parse(await file.text());
 if(data.format!=='pin-study-1'||data.scene?.chips?.length!==1)throw Error('请选择单芯片复算记录');
 const c=data.scene.chips[0];
 const input=await post('bind',{project,static:staticInput(),id:$('parts').value,draft:{...c.source,model:c.model},drive_ohm:c.drive_ohm});
 scene=input;scene.chips[0].mode=c.mode;render();await run()
});
task(async()=>{
 if(!project)return load();
 const data=await post('parts',{project});
 $('projectPanel').hidden=false;$('sheet').textContent=data.sheet;
 parts=data.parts.sort((a,b)=>Number(b.ready)-Number(a.ready)||a.ref.localeCompare(b.ref,'en',{numeric:true}));
 for(const p of parts)$('parts').add(new Option((p.ready?'内置 · ':'')+p.ref+' '+p.mpn,p.id));
 if(!parts.length)throw Error('图纸中未找到多脚器件，可使用独立台架。');
 $('attach').hidden=false;choose();
 if(project.startsWith('study:')){
  $('generate').hidden=true;
  $('sheet').textContent+=' · 复算副本只在本机处理。可单独打开引脚仿真建立 AI 模型。'
 }
 if(parts[0].ready)await bind(false)
});
