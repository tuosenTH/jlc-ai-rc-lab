'use strict';
const $=id=>document.getElementById(id);
const pretty=v=>JSON.stringify(v,null,2);
const fmt=(n,p=5)=>n==null?'待定':Number(n.toFixed(p)).toString();
const numeric=(a,b)=>a.localeCompare(b,'en',{numeric:true});
const clear=el=>el.replaceChildren();
let project=new URLSearchParams(location.hash.slice(1)).get('project'), inv, report, running=false;

function add(root,tag,text,cls){
 const el=document.createElement(tag);
 if(text!=null)el.textContent=text;
 if(cls)el.className=cls;
 root.append(el);return el
}
function table(root,titles,rows){
 const tb=add(add(root,'div',null,'scroll'),'table');
 const head=add(add(tb,'thead'),'tr');
 for(const t of titles)add(head,'th',t);
 const body=add(tb,'tbody');
 for(const row of rows){
  const tr=add(body,'tr');
  for(const value of row){
   const cell=add(tr,'td');
   if(value instanceof Node)cell.append(value);else cell.textContent=value??'—'
  }
 }
}
async function post(name,body={}){
 const res=await fetch('/design/'+name,{method:'POST',headers:{'Content-Type':'application/json','X-RC-Lab':'design'},body:JSON.stringify(body)});
 const data=await res.json();
 if(!res.ok||data.error)throw Error(data.error||'请求未完成');
 return data
}
async function task(fn){
 if(running)return;
 running=true;$('msg').textContent='正在读取…';
 const lock=()=>document.querySelectorAll('button,select,input,textarea').forEach(el=>el.disabled=running);
 lock();
 try{await fn();$('msg').textContent=''}
 catch(err){$('msg').textContent=err.message;$('msg').scrollIntoView({block:'nearest'})}
 finally{running=false;lock();$('save').disabled=!report;$('restore').disabled=!inv}
}
function invalidate(){
 report=null;$('result').hidden=true;$('save').disabled=true;
 if(!running)$('msg').textContent='工况有变化，请重新求解。'
}
function edit(cfg){
 invalidate();
 const box=$('quick');clear(box);
 const sync=()=>{$('cfg').value=pretty(cfg);invalidate()};
 function control(root,name,obj,key,options,step){
  const label=add(root,'label',name);
  const el=add(label,options?'select':'input');
  el.setAttribute('aria-label',name);
  if(options)for(const [id,title] of Object.entries(options))el.add(new Option(title,id));
  else{el.type='number';el.step=step||'any';el.min=0}
  el.value=obj[key];
  el.oninput=()=>{obj[key]=options?el.value:el.valueAsNumber;sync()}
 }
 for(const k of Object.keys(cfg.sources))control(box,k+' / V',cfg.sources,k,null,.1);
 if(!Object.keys(cfg.sources).length)add(box,'p','请在完整工况中填入电源网络和电压。');
 const kinds=new Set(Object.values(inv.models).map(m=>m.kind));
 if(kinds.has('module'))control(box,'模组 / mA',cfg,'module_mA');
 if(kinds.has('buck'))control(box,'降压效率 0–1',cfg,'efficiency',null,.01);
 if(kinds.has('pixel'))control(box,'灯亮度 0–1',cfg,'pixel',null,.05);
 if(kinds.has('hub'))control(box,'集线器',cfg,'hub',{no_device_mA:'无下游设备',one_fs_mA:'1 个全速',one_hs_mA:'1 个高速',four_hs_mA:'4 个高速'});
 if(kinds.has('ptc'))control(box,'保险丝',cfg,'ptc',{rmin:'Rmin',r1max:'R1max'});
 for(const key of Object.keys(cfg.gpio))control(box,key,cfg.gpio,key,{H:'高',L:'低',Z:'高阻'});
 add(box,'p','闭合开关 · '+(cfg.closed.join('、')||'无'));
 $('advanced').open=!Object.keys(inv.presets).length;
 sync()
}
function showModels(){
 const box=$('list');clear(box);
 const all=Object.entries(inv.models);
 const bad=inv.devices.filter(d=>d.errors.length||inv.models[d.key].kind==='unknown');
 $('coverage').textContent=inv.instances+' 个符号 · '+inv.devices.length+' 个识别位号 · '+all.length+' 种模型身份 · '+bad.length+' 个待补或冲突';
 for(const [key,m] of all){
  const devs=inv.devices.filter(d=>d.key===key),d=devs[0];
  const section=add(box,'details'), title=add(section,'summary',d.mpn||'未知型号');
  add(title,'span',devs.map(d=>d.ref).sort(numeric).join('、')+'　'+m.origin);
  add(section,'p',[d.manufacturer,d.package,d.sku].filter(Boolean).join(' · '));
  add(section,'p',m.description);
  if(m.ai)add(section,'p','第 '+m.ai.page+' 页'+(m.ai.ocr?' · OCR':'')+' · '+m.ai.evidence);
  if(m.url&&m.url.startsWith('https://')){
   const link=add(section,'a','打开公开手册 ↗');link.href=m.url;link.target='_blank';link.rel='noopener noreferrer'
  }
  add(section,'p',m.sha256?'SHA-256 · '+m.sha256:'缺少手册指纹');
  if(m.model||m.params)add(section,'pre',pretty(m.model||m.params));
  for(const dev of devs){
   if(dev.errors.length){section.open=true;add(section,'p',dev.ref+' '+dev.errors.join('、'))}
   const detail=add(section,'details');
   add(detail,'summary',dev.ref+' · '+dev.units+' 个符号 · '+Object.keys(dev.pins).length+' 脚');
   table(detail,['脚号','符号名','网络'],Object.keys(dev.pins).sort(numeric).map(k=>[k,dev.pins[k],dev.nc.includes(k)?'NC':dev.nets[k]]))
  }
 }
 const local=project.startsWith('study:')||!!inv.presets.active;
 $('extract').hidden=local||!all.length;
 $('onlineHint').textContent=local?'当前电路可离线复算。导入原图可重新查手册和调用 AI。':'已匹配本地模型。在线提取仅使用公开型号、料号和手册页，需本机 AI 登录。'
}
function pinTable(){
 const q=$('filter').value.toUpperCase();
 clear($('pinTable'));
 table($('pinTable'),['位号','脚号','名称','网络','状态','V','驱动 mA'],report.pins.filter(p=>[p.ref,p.role,p.net].some(v=>v.toUpperCase().includes(q)))
 .map(p=>[p.ref,p.pin,p.role,p.state==='NC'?'—':p.net,p.state,p.state==='NC'?'—':fmt(p.V,6),p.mA==null?'—':fmt(p.mA)]))
}
function render(r){
 report=r;$('result').hidden=false;$('save').disabled=false;
 $('badge').textContent=r.steps+' 次迭代 · 部分行为已建模';
 const n=r.nodes;
 for(const k of ['summary','path','warnings','states','currents','unresolved','nets'])clear($(k));
 function card(label,v){add(add($('summary'),'div',label,'card'),'b',v)}
 for(const [net,ma] of Object.entries(r.source_mA))card(net+' 输入估算',fmt(ma,2)+' mA');
 for(const net of new Set([...r.converters.map(c=>c.net),...Object.keys(r.config.loads_mA),...(inv.presets.active?['OUT']:[])]))card(net,n[net]==null?'待定':fmt(n[net],4)+' V');
 const nc=new Set(r.pins.filter(p=>p.state==='NC').map(p=>p.net));
 $('scope').textContent='求得 '+(Object.keys(n).length-r.unknown.length)+' 个网络电位，另有 '+r.unknown.filter(k=>!nc.has(k)).length+' 个非 NC 网络待定。高阻端由外围决定，待定值不能按 0 V 处理。';
 for(const w of r.warnings)add($('warnings'),'div',w);
 for(const k of [...new Set(r.pins.filter(p=>p.mA!=null).map(p=>p.net))].slice(0,8))
  add(add($('path'),'div',k),'b',n[k]==null?'待定':fmt(n[k],5)+' V');
 const rows=inv.devices.slice().sort((a,b)=>numeric(a.ref,b.ref)).map(d=>[d.ref,d.mpn,r.states[d.ref]||'见引脚或支路']);
 table($('states'),['位号','器件','行为与限制'],rows);
 $('pinTitle').textContent='逐脚结果 · '+r.pins.length+' 脚（含 NC）';
 $('filter').value='';pinTable();
 const current=$('currents');
 if(r.converters.length)table(current,['位号','电源轨','输入 mA','输出 mA','损耗 mW'],r.converters.map(c=>[c.ref,c.net,fmt(c.in_mA),fmt(c.out_mA),fmt(c.loss_mW)]));
 table(current,['耗流项','网络','mA'],r.loads.map(([ref,net,ma])=>[ref,net,fmt(ma)]));
 table(current,['支路','起点','终点','Ω','mA'],r.branches.map(b=>[b.ref,b.a,b.b,b.ohm,fmt(b.mA)]));
 add($('unresolved'),'p','未计入 · '+(r.omitted.join('，')||'无'));
 add($('unresolved'),'p',r.passive.join('，'));
 table($('nets'),['网络','电压 / V'],Object.keys(n).sort(numeric).map(k=>[k,fmt(n[k],6)]))
}
const run=cfg=>post('board_run',{project,revision:inv.revision,models:inv.modelRevision,config:cfg});
function choose(k){
 $('cases').value=k;edit(structuredClone(inv.presets[k]?.config||inv.defaults))
}
async function scan(auto=true){
 invalidate();inv=null;
 $('form').hidden=true;$('comparison').hidden=true;$('extract').hidden=true;
 clear($('list'));$('coverage').textContent='';$('log').textContent='';
 $('sheet').textContent='整板直流联合仿真';$('caption').textContent='请导入原图或选择复算项目。';
 if(!project)return;
 history.replaceState(null,'','/board#project='+encodeURIComponent(project));
 $('pins').href='/pins#project='+encodeURIComponent(project);
 inv=await post('board_scan',{project});
 $('sheet').textContent=(inv.sheet||'原理图')+' · 整板联算';
 $('caption').textContent=inv.pages.join(' / ')+'　·　图纸指纹 '+inv.revision.slice(0,12);
 $('form').hidden=false;
 showModels();clear($('cases'));
 for(const [id,s] of Object.entries(inv.presets))$('cases').add(new Option(s.label,id));
 $('cases').add(new Option('自定义输入','custom'));
 $('batch').hidden=!inv.presets.idle;
 const k=inv.presets.active?'active':'custom';
 choose(k);
 if(auto&&inv.presets.active)render(await run(inv.presets.active.config))
}
$('cases').onchange=()=>choose($('cases').value);
$('cfg').oninput=()=>{invalidate();clear($('quick'));$('cases').value='custom'};
$('run').onclick=()=>task(async()=>{
 invalidate();const cfg=JSON.parse($('cfg').value);
 const r=await run(cfg);edit(structuredClone(r.config));render(r)
});
$('batch').onclick=()=>task(async()=>{
 const rows=[];clear($('matrix'));$('comparison').hidden=true;
 for(const [id,s] of Object.entries(inv.presets)){
  $('msg').textContent='正在复算 · '+s.label;
  const r=await run(s.config),b=document.createElement('button');
  b.textContent=s.label;b.onclick=()=>{choose(id);render(r);$('msg').textContent=''};
  rows.push([b,fmt(r.source_mA.VIN,3),fmt(r.nodes.OUT,5),fmt(r.nodes.RETURN,5)])
 }
 table($('matrix'),['工况','VIN 输入 / mA','OUT / V','RETURN / V'],rows);$('comparison').hidden=false
});
$('filter').oninput=()=>{if(report)pinTable()};
$('goModels').onclick=()=>$('models').scrollIntoView({block:'start'});
$('save').onclick=()=>{
 const record={format:'rc-board-dc-1',sheet:inv.sheet,source:inv.source,models:inv.models,report};
 const link=document.createElement('a');link.download='RC-Lab-整板联算.json';
 link.href=URL.createObjectURL(new Blob([pretty(record)],{type:'application/json'}));link.click();setTimeout(()=>URL.revokeObjectURL(link.href),2000)
};
$('restore').onclick=()=>$('record').click();
$('record').onchange=event=>task(async()=>{
 const f=event.target.files[0];event.target.value='';if(!f)return;
 const data=JSON.parse(await f.text());
 if(data.format!=='rc-board-dc-1'||data.report.revision!==inv.revision||data.report.models!==inv.modelRevision)throw Error('记录与当前图纸或模型不匹配');
 invalidate();const r=await run(data.report.config);$('cases').value='custom';edit(structuredClone(r.config));render(r)
});
$('open').onclick=()=>$('file').click();
$('file').onchange=event=>task(async()=>{
 const f=event.target.files[0];event.target.value='';if(!f)return;
 const g=await importVersionedFile(f);
 project=g.project;$('library').selectedIndex=-1;await scan()
});
$('listLocal').onclick=()=>task(async()=>{
 const menu=$('library'),options=[];
 let offset=0;
 do{
  const data=await post('study_list',{offset});
  for(const item of data.items)if(!item.archived)options.push(new Option(item.title,'study:'+item.id));
  offset+=data.items.length+data.skipped;
  if(!data.items.length||offset>=data.total)break
 }while(offset<1000);
 menu.options.length=1;
 for(const option of options)menu.add(option);
 menu.value=inv?.presets.active?'':project;
 $('listLocal').textContent=options.length?'刷新本机项目列表':'暂无本机项目 · 刷新'
});
$('library').onchange=()=>task(async()=>{
 project=$('library').value||(await post('static_demo',{example:'board'})).project;
 await scan()
});
$('extract').onclick=()=>task(async()=>{
 const targets=Object.keys(inv.models).map(k=>inv.devices.find(d=>d.key===k)).filter(d=>!d.errors);
 if(!confirm('逐一查询以下公开型号和料号，将公开手册选页发给 AI，可能消耗额度。工程图纸与网络保留在本机。\n'+targets.map(d=>d.mpn+' '+d.sku).join('\n')))return;
 const logs=[],cfg=$('cfg').value;
 invalidate();$('comparison').hidden=true;
 for(const d of targets){
  $('msg').textContent='提取 '+(logs.length+1)+' / '+targets.length+' · '+d.mpn;
  try{
   const data=await post('board_extract',{project,revision:inv.revision,key:d.key,online:true,ai:true,consent:true});
   logs.push(d.mpn+' · '+(data.result.lookupError||data.result.origin))
  }catch(e){logs.push(d.mpn+' · '+e.message)}
  $('log').textContent=logs.join('\n')
 }
 await scan(false);$('log').textContent=logs.join('\n');$('cases').value='custom';edit(JSON.parse(cfg))
});
task(async()=>{
 $('library').add(new Option('教学示例 · 负载开关',''));
 if(!project)project=(await post('static_demo',{example:'board'})).project;
 else $('library').selectedIndex=-1;
 await scan()
});
