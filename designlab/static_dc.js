'use strict';
// The static view owns only its scenario. Model approval and original netlists are out of scope.
const dcOrigins={frame:'原图分区',title:'原图标题推断',overlap:'边界待核',hierarchy:'层次图纸',auto:'自动补分',user:'手动分区'};
const dcStates={unknown:'电位未定',uncertain:'临界待核',sat:'饱和',active:'放大',off:'关断 / 释放',low:'下拉',forward:'正向导通',reverse:'反向钳位',regulate:'分流调节'};
let dcGeneration=0,dcOverlay=null,dcMatrix=null,dcSidebar=null;
function dcNavigation(d,scenario,focus,loads){
 let mode='all',selected='',lastSearch=$('filter').value;
 const titles={missing:'待补充',reviewed:'有规则',all:'全部'};
 const idle={missing:'待处理',reviewed:'已审核',all:'全部'};
 const switchTitles=names=>all('[data-filter]',$('filters')).forEach(b=>b.textContent=names[b.dataset.filter]);
 function summary(r){
  const e=scenario.edits?.[r.id]||{},p={...r.params,...e.params};
  if(e.open)return {title:'指定开路',missing:false};
  if(e.load)return {title:'手填负载',missing:!e.load[0]||!e.load[1]||p.load_mA==null};
  if(r.kind==='unknown')return {title:'功能或引脚待核',missing:true};
  if('load_mA' in p&&((!r.ports.supply&&!loads.get(r.id)?.options.some(x=>x.key===e.current_key&&x.binding))||!r.ports.return||p.load_mA==null))return {title:'耗流待填',missing:true};
  if(p.state==='unknown'||p.enable==='unknown')return {title:'状态待定',missing:true};
  if(r.kind==='ZENER'&&p.vz==null)return {title:'稳压值待填',missing:true};
  return {title:r.function,missing:false}
 }
 function paint(){
  const search=$('filter').value.trim().toUpperCase(),allRows=d.items.map(r=>({r,...summary(r)}));
  const rows=allRows.filter(({r,missing,title})=>(mode==='all'||(mode==='missing')===missing)
   &&[r.ref,r.mpn,r.group_name,title,...r.nets].join(' ').toUpperCase().includes(search));
  press($('filters'),'data-filter',mode);
  $('counts').textContent='静态规则 · '+allRows.filter(x=>x.missing).length+' 项待补充，共 '+allRows.length+' 项';
  $('indexed').textContent='按简化规则分类，点击位号可编辑。';
  $('batchSearch').hidden=true;
  show('parts',rows.map(({r,title})=>`<button class="part" data-dc-nav="${esc(r.id)}" aria-pressed="${selected===r.id}"><strong>${esc(r.ref)}</strong><span>${esc(r.mpn||r.function)}<small>${esc(title)}</small></span></button>`).join('')||note('没有匹配元件。'));
  all('[data-dc-nav]',$('parts')).forEach(b=>b.onclick=()=>{selected=b.dataset.dcNav;press($('parts'),'data-dc-nav',selected);focus(selected)})
 }
 $('filter').value='';switchTitles(titles);paint();
 return {paint,filter:f=>{mode=f;paint()},dispose(){
  $('filter').value=lastSearch;switchTitles(idle);$('batchSearch').hidden=false;
  $('indexed').textContent='模型审核 · 本机资料索引';
  press($('filters'),'data-filter',filter)
 }}
}
function dcClearOverlay(){
 dcOverlay?.dispose();dcOverlay=null;
 try{window.opener?.rcDCHome?.invalidate(window)}catch{}
}
async function renderStatic(loaded=null){
 dcMatrix?.dispose();dcMatrix=null;dcSidebar?.dispose();dcSidebar=null;
 dcClearOverlay();
 const ticket=++dcGeneration;
 const d=await api('static_plan');

 if(ticket!==dcGeneration||tab!=='static')return;
 const reviewExample=!study&&d.demo&&query.get('example')==='review';
 const matrixExample=!study&&d.demo&&query.get('example')==='matrix';
 const selectExample=!study&&d.demo&&query.get('example')==='selection';
 const protectExample=!study&&d.protection_demo&&query.get('example')==='protection';
 const networkExample=!study&&d.network_demo&&query.get('example')==='network';
 const regulationExample=!study&&d.regulation_demo&&query.get('example')==='regulation';
 const box=$('static'),key='rc.dc.v1.'+d.revision+(study?'.study.'+study.id:reviewExample?'.review':matrixExample?'.matrix':selectExample?'.selection':'');
 let scenario={revision:d.revision,ground:d.ground||'',edits:{},sources:d.sources.slice(0,1).map(s=>({...s}))};
 if(!study&&query.get('example')==='coverage')scenario.sources=structuredClone(d.sources);
 if(d.demo)scenario.edits.U2={params:{load_mA:8}};
 if(d.protection_demo)scenario.edits.J1={open:true};
 if(d.regulation_demo)scenario.sources.push({net:'BAT',volts:3.4});
 if(d.network_demo){
  scenario.sources=[{net:'BAT',volts:3.4,limit_mA:260},...d.sources.filter(s=>s.owner)];
  scenario.edits={U1:{params:{iq_mA:.0016}},U2:{params:{iq_mA:.0016}}}
 }
 let restored=false;
 try{const saved=JSON.parse(localStorage.getItem(key));if(saved?.revision===d.revision){scenario=saved;restored=true}}catch{}
 if(study&&!restored)scenario=structuredClone(study.request.cases[0].scenario);
 if(loaded?.revision===d.revision){scenario=structuredClone(loaded);restored=true}
 scenario.edits??={};scenario.gpio??={};scenario.purposes??={};scenario.logic??={};
 if(reviewExample&&!restored)scenario.purposes.Q1={role:'switch',expect:'on'};
 // Fragment stays local. Carry only explicit boundaries, never the schematic or other edits.
 $('pinLab').onclick=()=>{
  const base='/pins#project='+encodeURIComponent(project);
  const {revision,ground,sources,gpio}=scenario;
  $('pinLab').href=tab==='static'?base+'&static='+encodeURIComponent(JSON.stringify({revision,ground,sources,gpio})):base
 };
 const selectedKeys=Object.fromEntries(Object.entries(scenario.edits).filter(([,e])=>e.current_key?.startsWith('web-')).map(([id,e])=>[id,e.current_key]));
 const loadCatalog=await api('static_loads',{revision:d.revision,mode:'active',selected:selectedKeys});
 if(ticket!==dcGeneration||tab!=='static')return;
 let active='',result=null,epoch=0,compareSeq=0,reviewSeq=0,supplySeq=0,coverageSeq=0;
 const names=new Map(d.items.map(r=>[r.id,r.ref]));
 const options=(values,current)=>values.map(n=>`<option value="${esc(n)}" ${n===current?'selected':''}>${esc(n)}</option>`).join('');
 const edits=id=>Object.hasOwn(scenario.edits,id)?scenario.edits[id]:{};
 const patch=(id,edit)=>{scenario.edits={...scenario.edits,[id]:{...edits(id),...edit}};dirty()};
 const count=()=>Object.entries(d.origins).map(([k,v])=>dcOrigins[k]+' '+v+' 件').join('　');
 function dirty(loaded=false){
  if(!loaded&&$('dcEditorState'))$('dcEditorState').textContent='单个场景有本机修改，工况清单和图纸副本未改变。';
  coverageSeq++;show('dcCoverageReport','');
  dcMatrix?.changed(loaded);dcSidebar?.paint();dcClearOverlay();epoch++;compareSeq++;reviewSeq++;supplySeq++;show('dcSupplyReport','');show('dcReviewResult','');show('dcComparison','');result=null;$('dcExport').disabled=true;
  if($('dcLoadRows')?.childElementCount)queueMicrotask(currentPanel);
  show('dcResult',note('场景已更改，重新求解后查看结果。'));
  try{localStorage.setItem(key,JSON.stringify(scenario));$('dcSaving').textContent='已保存在本机浏览器 · 仅该图纸版本'}catch{$('dcSaving').textContent='仅当前页面保留'}
 }
 show('static',`<div class="lead"><div><h1>简化静态仿真</h1><p>按原图分区查看直流负载。切换分组不会切断跨区连接。</p></div>
 <div class="row"><button id="dcCoverage">模型补全</button><button id="dcReviewTop" class="primary">审查电路</button><button id="dcReset">重置场景</button><button id="dcExport" disabled>导出结果</button></div></div>
 ${study?`<div class="studyInfo"><div class="line"><b>${esc(study.title)}</b><a href="/studies#view=${esc(study.id)}">回到项目预览</a></div>
 <p>${esc(study.description)}</p><small>按本机保存的图纸和工况复算。原文件后续更改不会自动更新到这个副本。<span id="dcEditorState">单个场景编辑区${restored?'使用本机草稿':'初始载入第一组工况'}。</span></small></div>`:''}
 <div id="dcCoverageReport" aria-live="polite"></div>
 <div id="dcMatrix"></div>
 <section class="paper" id="dcBoundary"><div class="line"><h2>电源与信号边界</h2><label>参考地 <select id="dcGround">${options(['',...d.nets],scenario.ground)}</select></label></div>
 <p>电源按理想电压源计算，反馈分压按场景阻值重算，手动电压优先。外部信号可填开路电压和源内阻，内阻为 0 Ω 时按理想源计算。</p>
 <div id="dcStages"></div><div id="dcSources"></div><div class="row"><button id="dcAdd">＋ 添加边界源</button><small id="dcSaving">${restored?'已恢复本机场景':d.demo?'独立示例 · U2 假设 8 mA，可修改':'网络名与模板仅是建议，运行前请核对'}</small></div>
 <details id="dcPurposes"><summary id="dcPurposeInfo">用途与预期</summary>
 <p>本地按原图连接推测用途。可指定本次要求，修改用途只影响判读，不改变网表、负载和驱动。需要改变电平时请设置 GPIO 或电源。</p>
 <small class="dcOnline">AI 复核仅发送器件类别和匿名连接特征。建议需手动采用，无法读取作者的真实意图。</small>
 <div id="dcPurposeRows"></div></details>
 <details id="dcGPIO"><summary id="dcPinSummary">GPIO 静态状态</summary>
 <p>按引脚选择高、低、高阻或开漏。推挽高通过输出电阻接到 I/O 电源，拉低接到地。10 Ω 仅为场景假设。请先添加对应 I/O 电源。芯片自身耗流请排除已单独建模的外围负载。</p>
 <input id="dcPinFilter" type="search" placeholder="搜索 GPIO、位号或网络" aria-label="过滤 GPIO">
 <div id="dcPinRows"></div></details>
 <details id="dcCurrents" open><summary id="dcLoadSummary">芯片耗流</summary>
 <div class="line"><label>建议场景 <select id="dcMode"><option value="active">工作</option><option value="idle">待机</option><option value="sleep">低功耗</option></select></label>
 <div class="row"><button id="dcInspectSupply">核对供电与缺项</button>
 <button id="dcApplyLoads" disabled>仅填入未设置的建议</button></div></div>
 <p>切换场景只更新建议。批量填入仅限供电对与直连边界相符且有唯一典型值的空白项。已填值保留。点击位号可手填，运行时只计算接入所选电源的支路。</p>
 <small class="dcOnline">联网查找会向所选 Codex 服务发送公开型号、厂商和料号并读取公开手册，可能消耗额度。AI 候选需逐项核对。</small>
 <div id="dcSupplyReport" aria-live="polite"></div><div id="dcLoadRows"></div><div id="dcComparison"></div></details>
 <details id="dcCriteria"><summary>审查条件 · LED 限流与接收门限</summary>
 <p>留空时只检查已知条件。LED 上限适用于本场景的指示灯，有原图电流额定值时取较小值。接收门限按与 GPIO 共地计算，仅用于审查。</p>
 <div class="row"><label>LED 正向电流上限 / mA<input id="dcLedLimit" type="number" min="0" step="any" placeholder="未指定" value="${esc(scenario.led_limit_mA??'')}"></label></div>
 <div id="dcLogic"></div></details>
 <div class="dcAction"><span>${esc(count())}</span><div class="row">${d.demo&&!reviewExample?'<a href="/design?tab=static&example=review" target="_blank" rel="noopener">体验 Q1 开关审查 ↗</a>':''}${d.ldos?.some(x=>x.sheet)?'<button id="dcLDO">稳压与压差</button>':''}<button id="dcNetwork">多路供电</button><button id="dcMeter">测点与实测对照</button><button id="dcReview">审查电路</button><button id="dcRun" class="primary">求解直流工作点</button></div></div></section>
 <div id="dcReviewResult" aria-live="polite"></div>
 <div id="dcResult" aria-live="polite"></div>
 <section class="paper"><div class="line"><h2>分区与器件假设</h2><input id="dcFind" type="search" placeholder="筛选位号、型号或分区" aria-label="筛选静态元件"></div>
 <p>原图框优先，标题推断和自动补分可修正。编辑模块名可移动元件，同名手动分组会合并。未提供参数的负载列入缺口。</p>
 ${!d.origins.frame&&!d.origins.hierarchy?note('未读取到明确分区。按原图标题、引脚和网络建议归属，请核对。'):''}<div id="dcGroups"></div><div id="dcRows"></div></section>`);
 const aiRoles=new Map();
 const purposeNames={consistent:'与预期一致',mismatch:'不满足预期',review:'建议复核',unknown:'依据不足',observed:'仅记录状态'};
 const purposeRef=x=>{
  const part=d.items.find(r=>r.id===x.id);
  const same=d.purposes.filter(r=>r.ref===x.ref);
  return x.ref+(same.length>1?' · 单元 '+(same.findIndex(r=>r.id===x.id)+1)+' / '+shortNet(part.ports.out):'')
 };
 function shortNet(n){return String(n||'').replace(/^s_[a-f0-9]{24,}:/i,'')}
 function purposePanel(){
  $('dcPurposes').hidden=!d.purposes.length;
  const count=d.purposes.filter(x=>x.suggested!=='unknown').length;
  $('dcPurposeInfo').textContent='用途与预期 · '+count+' 项有连接线索，'+(d.purposes.length-count)+' 项待确认';
  const saved=$('dcPurposeRows').scrollTop;
  show('dcPurposeRows',d.purposes.map(x=>{
   const v=scenario.purposes[x.id]||{},role=v.role||'auto',chosen=role==='auto'?x.suggested:role;
   const goals=x.expected[chosen]||{},ai=aiRoles.get(x.id);
   return `<div class="dcPurposeRow" data-purpose-id="${esc(x.id)}">
    <div><button class="plain" data-role-jump>${esc(purposeRef(x))}</button><small>${esc(x.group)}</small></div>
    <div><label>用途<select data-role-use aria-label="${esc(purposeRef(x))} 用途">
     <option value="auto">自动 · ${esc(x.label)}</option>
     ${Object.entries(x.choices).map(([key,name])=>`<option value="${key}" ${role===key?'selected':''}>${esc(name)}</option>`).join('')}</select></label>
     <label>本次预期<select data-role-goal aria-label="${esc(purposeRef(x))} 本次预期" ${Object.keys(goals).length?'':'disabled'}>
     <option value="auto">${Object.keys(goals).length?'未指定指令':'按用途核对'}</option>
     ${Object.entries(goals).map(([key,name])=>`<option value="${key}" ${v.expect===key?'selected':''}>${esc(name)}</option>`).join('')}</select></label></div>
    <div><p>${esc(x.evidence.join(' '))}</p>
    ${ai?note('AI 建议 · '+ai.label+(ai.role!==x.suggested?'。与本地推断不同，请核对。':'。'))+details('AI 回执',pre(ai.receipt)):''}
    <button class="plain" data-check-role>AI 复核用途</button>
    ${ai&&ai.role!=='unknown'?'<button data-take-role>使用此建议</button>':''}</div></div>`
  }).join(''));
  $('dcPurposeRows').scrollTop=saved;
  all('[data-purpose-id]',box).forEach(el=>{
   const id=el.dataset.purposeId;
   el.querySelector('[data-role-jump]').onclick=()=>focus(id);
   function set(role,expect){
    if(role==='auto'&&expect==='auto')delete scenario.purposes[id];
    else scenario.purposes={...scenario.purposes,[id]:{role,expect}};
    dirty();purposePanel()
   }
   const select=el.querySelector('[data-role-use]');
   select.onchange=()=>set(select.value,'auto');
   el.querySelector('[data-role-goal]').onchange=e=>set(select.value,e.target.value);
   el.querySelector('[data-check-role]').onclick=task(async()=>{
    const r=await api('static_purpose',{ai:true,id,revision:d.revision});
    if(ticket!==dcGeneration||r.revision!==d.revision)return;
    aiRoles.set(id,r);purposePanel()
   },'按匿名连接特征复核用途…');
   const use=el.querySelector('[data-take-role]');
   if(use)use.onclick=()=>set(aiRoles.get(id).role,'auto')
  })
 }
 function purposeReport(v,jump){
  const order={mismatch:0,review:1,consistent:2,observed:3,unknown:4};
  const rows=[...(v.purposes||[])].sort((x,y)=>order[x.status]-order[y.status]);
  if(!rows.length)return '';
  const issues=rows.filter(x=>['review','mismatch'].includes(x.status)).length;
  return details('设计意图与工作点 · '+issues+' 项需复核，'+rows.filter(x=>x.status==='unknown').length+' 项依据不足',
   table(['位号','用途及来源','预期 / 实际','工作点判读'],rows.map(x=>[
    jump({...x,ref:purposeRef(x)}),esc(x.title)+'<br><small>'+esc(x.source==='user'?'用户指定':'本地推断')+'</small>',
    esc(x.goal+' / '+x.actual),`<b class="dcVerdict-${x.status}">${esc(purposeNames[x.status])}</b>　${esc(x.reason)}`+
    details('连接依据与数值',x.evidence.map(s=>note(s)).join('')+pre(x.values)+(x.fix?note(x.fix,'problem'):''))])),issues>0)
 }
 purposePanel();


 function drawPowerPlan(){
  const label=n=>n?.replace(/^s_[a-f0-9]{24,}:/i,'')||'未确定';
  const stageRows=d.stages.map(s=>{
   const source=d.sources.find(r=>r.owner===s.id);
   const added=scenario.sources.some(a=>a.owner===s.id);
   const upstream=d.sources.find(a=>a.net===s.supply);
   const toAdd=added?upstream:source;
   const available=toAdd&&!scenario.sources.some(a=>a.net===toAdd.net);
   return [esc(s.ref+' · '+s.kind),esc(label(s.supply)+' → '+label(s.out)),esc(s.target==null?'待填':num(s.target)+' V'),
    esc(s.enable?label(s.enable):'未识别'),available?`<button class="plain" data-add-stage="${d.sources.indexOf(toAdd)}">${added?'加入上游':'加入输出'}</button>`:esc(added?'已选中':'核对边界')]
  });
  show('dcStages',stageRows.length?table(['器件','输入 → 输出','初始目标','使能网络','操作'],stageRows)+
   '<small>来自原图的候选供电关系。仅选输出可先算负载需求，同时接入上游后可检查输入余量。请核对以网络名推测的电压。</small>':'');
  all('[data-add-stage]',box).forEach(b=>b.onclick=()=>{scenario.sources.push({...d.sources[+b.dataset.addStage]});sources();dirty()})
 }
 $('dcLedLimit').oninput=e=>{
  if(e.target.value==='')delete scenario.led_limit_mA;else scenario.led_limit_mA=Number(e.target.value);
  dirty()
 };
 function drawLogic(){
  const selected=d.gpio_pins.filter(p=>Object.hasOwn(scenario.gpio,p.key));
  show('dcLogic',selected.length?table(['接收端对应信号','VIL 上限 / V','VIH 下限 / V'],selected.map(p=>[
   esc(p.ref+' / '+p.role+' · '+p.net),...['vil','vih'].map(k=>
    `<input type="number" step="any" data-logic="${k}" data-pin="${esc(p.key)}" aria-label="${esc(p.role+' '+k.toUpperCase())}" placeholder="未指定" value="${esc(scenario.logic[p.key]?.[k]??'')}">`)
  ])):'<small>选择 GPIO 静态状态后，可在此填写对应的接收端门限。</small>');
  all('[data-logic]',box).forEach(el=>el.oninput=()=>{
   const k=el.dataset.pin,rec=scenario.logic[k]??={};
   if(el.value==='')delete rec[el.dataset.logic];else rec[el.dataset.logic]=Number(el.value);
   if(!Object.keys(rec).length)delete scenario.logic[k];
   dirty()
  })
 }
 function drawPins(){
  drawLogic();
  const panel=$('dcGPIO');
  if(!d.gpio_pins.length){panel.hidden=true;return}
  const q=$('dcPinFilter').value.toUpperCase();
  const visible=d.gpio_pins.filter(p=>[p.ref,p.net,p.role].join(' ').toUpperCase().includes(q));
  $('dcPinSummary').textContent='GPIO 静态状态 · 已设置 '+Object.keys(scenario.gpio).length+' / '+d.gpio_pins.length+' 脚';
  show('dcPinRows',table(['位号 / 脚号','引脚 → 网络','I/O 电源','状态','输出电阻 / Ω','限值 / mA'],visible.map(p=>{
   const sel=scenario.gpio[p.key]||{},active=sel.mode&&!['z','release'].includes(sel.mode);
   return [esc(p.ref+' / '+p.number),esc(p.role+' → '+p.net)+(p.board_hint?'<br><small>按开发板引脚名推断</small>':''),
    esc(p.supply||'待核对'),`<select aria-label="${esc(p.ref+' '+p.role)}" data-pin-mode="${p.key}"><option value="">未设置</option>${Object.entries(d.gpio_modes).filter(([k])=>!p.input_only||k==='z').map(([k,v])=>`<option value="${k}" ${sel.mode===k?'selected':''}>${esc(v)}</option>`).join('')}</select>`,
    `<input aria-label="${esc(p.role)} 输出电阻" data-pin-ohm="${p.key}" type="number" min=".001" step="any" value="${esc(sel.ohm??10)}" ${active?'':'disabled'}>`,
    `<input aria-label="${esc(p.role)} 电流限值" data-pin-limit="${p.key}" type="number" min="0" step="any" placeholder="未知" value="${esc(sel.limit_mA??'')}" ${active?'':'disabled'}>`]
  })));
  all('[data-pin-mode]',panel).forEach(el=>el.onchange=()=>{
   const k=el.dataset.pinMode;
   if(!el.value){delete scenario.gpio[k];delete scenario.logic[k]}else scenario.gpio[k]={ohm:10,...scenario.gpio[k],mode:el.value};
   dirty();drawPins()
  });
  for(const [attr,key] of [['data-pin-ohm','ohm'],['data-pin-limit','limit_mA']]){
   all('['+attr+']',panel).forEach(el=>el.oninput=()=>{const rec=scenario.gpio[el.getAttribute(attr)];rec[key]=el.value===''?null:Number(el.value);dirty()})
  }
 }
 function renderBudget(v,fmt){
  const tree=v.power_tree;
  if(!tree)return '';
  const short=n=>{const text=n.replace(/^s_[a-f0-9]{24,}:/i,'');return text!==n&&d.nets.includes(text)?text+'（局部 '+n.slice(2,8)+'）':text};
  const head=tree.input_mW==null?'尚未指定外部电源':fmt(tree.input_mW)+' mW · 外部电源已计入功率';
  const stageTable=table(['供电路径','来源','电流 / mA','限值 / mA','余量 / mA','该级损耗 / mW','状态'],tree.stages.map(s=>{
   const attr=s.margin_mA<0?' class="dcOver"':'';
   const notes=[...s.notes];
   if(s.margin_mA<0)notes.unshift('超过电流上限 '+fmt(-s.margin_mA)+' mA');
   if(s.input)notes.push('输入 '+s.input+'　'+(s.input_V==null?'电压未知':fmt(s.input_V)+' V')+'，回算 '+(s.input_mA==null?'待核':fmt(s.input_mA)+' mA'));
   if(s.missing_ids.length)notes.push('关联缺口　'+s.missing_ids.map(id=>names.get(id)).join('、'));
   return [esc(s.path.map(short).join(' → ')),esc(s.ref),fmt(s.mA),fmt(s.limit_mA??undefined),
    `<b${attr}>${s.margin_mA==null?'—':fmt(s.margin_mA)}</b>`,s.loss_mW==null?'—':fmt(s.loss_mW),
    notes.length?details((s.margin_mA<0?'超限 · ':'')+'核对 '+notes.length+' 项',notes.map(x=>note(x)).join(''),s.margin_mA<0):'已计算']
  }));
  return '<h3>电源树与电流预算</h3><p><b>'+esc(head)+'</b>　'+(tree.partial?'仅供局部估算':'当前场景')+'</p>'+stageTable+
   '<small>'+esc(tree.scope)+'</small>'+
   (v.gpio.length?'<h3>GPIO 端口工作点</h3>'+table(['端口','模式','网络','节点 / V','驱动电流 / mA','输出级损耗 / mW'],v.gpio.map(p=>[esc(p.ref+' · '+p.role),esc(p.state),esc(p.net),p.volts==null?'浮空或未求解':fmt(p.volts),fmt(p.mA),fmt(p.loss_mW)]))+'<small>正值表示高电平向外供电，或低电平吸收电流。高阻和开漏释放不强制节点电平。</small>':'')
 }


 function sources(){
  drawPowerPlan();
  show('dcSources',scenario.sources.map((s,i)=>`<div class="dcSource"><label>输出网络<select data-net="${i}">${options(['',...d.nets],s.net)}</select></label>
  <label>${s.role==='signal'?'开路电压':'电压'} / V<input type="number" step="any" data-volts="${i}" value="${esc(s.volts??'')}"></label>
  <label>边界用途<select data-source-role="${i}" ${s.owner?'disabled':''}><option value="power">电源</option><option value="signal" ${s.role==='signal'?'selected':''}>外部信号</option></select></label>
  <label>电流上限 / mA<input type="number" step="any" min="0" data-source-limit="${i}" placeholder="未指定" value="${esc(s.limit_mA??'')}"></label>
  ${s.role==='signal'?`<label>源内阻 / Ω<input type="number" step="any" min="0" max="1000000000" data-source-ohm="${i}" value="${esc(s.series_ohm??0)}"></label>`:''}
  <span>${esc([names.get(s.owner),s.source||'用户指定'].filter(Boolean).join(' · '))}</span><button class="plain" data-remove="${i}">移除</button></div>`).join(''));
  all('[data-net]',box).forEach(el=>el.onchange=()=>{
   const s=d.sources.find(s=>s.net===el.value);
   scenario.sources[+el.dataset.net]=s?{...s}:{net:el.value,volts:null,owner:''};sources();dirty()
  });
  all('[data-volts]',box).forEach(el=>el.oninput=()=>{const source=scenario.sources[+el.dataset.volts];source.volts=el.value===''?null:Number(el.value);source.source='手动设定';source.manual=true;el.closest('.dcSource').querySelector('span').textContent=[names.get(source.owner),source.source].filter(Boolean).join(' · ');dirty()});
  all('[data-source-role]',box).forEach(el=>el.onchange=()=>{
   const s=scenario.sources[+el.dataset.sourceRole];
   s.role=el.value;if(el.value!=='signal')delete s.series_ohm;
   sources();dirty()
  });
  all('[data-source-ohm]',box).forEach(el=>el.oninput=()=>{
   const s=scenario.sources[+el.dataset.sourceOhm];
   s.series_ohm=el.value===''?null:Number(el.value);dirty()
  });
  all('[data-source-limit]',box).forEach(el=>el.oninput=()=>{scenario.sources[+el.dataset.sourceLimit].limit_mA=el.value===''?null:Number(el.value);dirty()});
  all('[data-remove]',box).forEach(el=>el.onclick=()=>{scenario.sources.splice(+el.dataset.remove,1);sources();dirty()});
 }
 $('dcGround').onchange=e=>{scenario.ground=e.target.value;dirty()};
 $('dcAdd').onclick=()=>{const s=d.sources.find(s=>!scenario.sources.some(v=>v.net===s.net));scenario.sources.push(s?{...s}:{net:'',volts:null,owner:''});sources();dirty()};
 $('dcReset').onclick=()=>{if(confirm('清除当前版本保存在本机的静态场景？')){localStorage.removeItem(key);renderStatic()}};
 const groupOf=r=>edits(r.id).group?'user:'+edits(r.id).group:r.group;
 function populate(){
  const byGroup=new Map(),q=$('dcFind').value.trim().toUpperCase();
  for(const r of d.items){
   const key=groupOf(r),v=byGroup.get(key)||{title:edits(r.id).group||r.group_name,origin:edits(r.id).group?'user':r.origin,n:0};
   v.n++;byGroup.set(key,v)
  }
  if(!byGroup.has(active))active='';
  show('dcGroups',[['',{title:'全部',n:d.items.length}],...byGroup].map(([id,v])=>`<button data-dcg="${esc(id)}" aria-pressed="${id===active}">${esc(v.title)} · ${v.n}</button>`).join(''));
  all('[data-dcg]',box).forEach(b=>b.onclick=()=>{active=b.dataset.dcg;populate()});
  const selected=d.items.filter(r=>(!active||active===groupOf(r))&&[r.ref,r.mpn,...r.nets,byGroup.get(groupOf(r)).title].join(' ').toUpperCase().includes(q));
  show('dcRows',selected.map(r=>{
   const v=byGroup.get(groupOf(r)),e=edits(r.id);
   const current=e.params?.load_mA;
   return `<details class="dcPart" data-dcid="${esc(r.id)}"><summary><b>${esc(r.ref)}</b> ${esc(r.mpn||'型号待核')} <span>${esc(e.open?'指定开路':e.load?'自定负载':r.function)}${current!=null?' · '+esc(current)+' mA':''}</span><small>${esc(v.title+' · '+dcOrigins[v.origin])}</small></summary><div></div></details>`
  }).join('')||note('当前筛选没有元件。'));
  all('[data-dcid]',box).forEach(el=>el.ontoggle=()=>{if(el.open)editor(el.lastElementChild,d.items.find(r=>r.id===el.dataset.dcid))})
 }
 function focus(id){
  active='';$('dcFind').value=names.get(id)||'';populate();
  const el=all('[data-dcid]',box).find(e=>e.dataset.dcid===id);
  if(el){el.open=true;el.querySelector('summary')?.focus({preventScroll:true});el.scrollIntoView({block:'center'})}
 }
 function editor(el,r){
  const e=edits(r.id),params=e.load?{load_mA:null}:r.params;
  const fields=Object.entries(params).map(([k,val])=>{
   const value=e.params?.[k]??val;
   if(k==='load_mA'&&!e.load&&(!r.ports.supply||!r.ports.return||r.ports.supply===r.ports.return))
    return '<label>模式耗流 / mA<small>'+(value==null?'供电对待核。':'当前 '+esc(value)+' mA。')+'选择手册分轨工况，或先指定等效负载的供电与回流端。</small></label>';
   const field=d.options[k]?`<select data-field="${k}">${d.options[k].map(v=>`<option value="${v}" ${v===value?'selected':''}>${({on:'有效 / 导通',off:'关闭',unknown:'未指定'})[v]}</option>`).join('')}</select>`:
    `<input type="number" step="any" data-field="${k}" placeholder="待填写" value="${esc(value??'')}">`;
   return `<label>${esc(d.labels[k]||k)}${field}</label>`
  }).join('');
  el.innerHTML=`<div class="dcInputs"><label>模块名称<input data-group-name maxlength="110" value="${esc(e.group||r.group_name)}"></label>
  <label>处理方式<select data-use><option value="normal">应用简化规则</option><option value="open" ${e.open?'selected':''}>明确开路</option><option value="load" ${e.load?'selected':''}>指定等效负载</option></select></label>
  ${e.load?['供电','回流'].map((s,i)=>`<label>${s}<select data-load="${i}">${options(['',...new Set(r.nets)],e.load[i])}</select></label>`).join(''):''}${e.open?'':fields}</div>
  <p>${esc(r.source)} · ${esc(r.page)}　${safeLink(r.datasheet,'型号资料')}</p>
  <p>${r.array&&!e.open&&!e.load?esc(r.array.paths.map(p=>p.numbers.join('→')+'　'+[p.low,p.mid,p.high].join(' → ')).join('　 /　 '))+'<br><small>'+esc(r.array.scope)+'</small>':esc(Object.entries(r.ports).map(([k,n])=>k+' → '+n).join('　')||r.nets.join(' / '))}</p>
  <div class="row"><button data-back>恢复本件</button><button data-locate ${window.opener?'':'disabled'}>定位原图</button><button data-ai>AI 建议功能</button>
  <small>仅发送型号及引脚角色，使用所选 Codex 服务，不自动替换。</small></div><div data-advice></div>`;
  el.querySelector('[data-group-name]').onchange=ev=>{patch(r.id,{group:ev.target.value.trim()||r.group_name});active='';populate()};
  el.querySelector('[data-use]').onchange=ev=>{
   const mode=ev.target.value;
   scenario.edits={...scenario.edits,[r.id]:{...(e.group?{group:e.group}:{}),...(mode==='open'?{open:true}:mode==='load'?{load:[r.ports.supply||'',r.ports.return||'']}: {})}};
   dirty();focus(r.id)
  };
  all('[data-load]',el).forEach(s=>s.onchange=()=>{const load=[...edits(r.id).load];load[+s.dataset.load]=s.value;delete edits(r.id).load_record;patch(r.id,{load})});
  all('[data-field]',el).forEach(f=>f.oninput=()=>{
   const k=f.dataset.field,ps={...edits(r.id).params};
   if(f.value==='')delete ps[k];else ps[k]=d.options[k]?f.value:Number(f.value);
   if(k==='load_mA'){delete edits(r.id).current_key;delete edits(r.id).load_record;pending.delete(r.id)}
   patch(r.id,{params:ps});
   if(k==='target'){const src=scenario.sources.find(s=>s.owner===r.id);if(src){src.volts=ps[k]??r.params.target;src.manual=true;sources();dirty()}}
   if(k==='load_mA')el.previousElementSibling.querySelector('span').textContent=(edits(r.id).load?'自定负载':r.function)+(ps[k]!=null?' · '+ps[k]+' mA':'')
  });
  el.querySelector('[data-back]').onclick=()=>{delete scenario.purposes[r.id];purposePanel();delete scenario.edits[r.id];const src=scenario.sources.find(s=>s.owner===r.id),original=d.sources.find(s=>s.owner===r.id);if(src&&original){Object.assign(src,original,{manual:false});sources()}dirty();focus(r.id)};
  el.querySelector('[data-locate]').onclick=()=>{window.opener?.postMessage({locate:r.id,project},location.origin);window.opener?.focus()};
  el.querySelector('[data-ai]').onclick=task(async()=>{
   const response=await api('static_advice',{id:r.id,ai:true});
   el.querySelector('[data-advice]').innerHTML=note(response.title?'AI 建议 · '+response.title:'现有证据不足，保留待核。')+details('请求回执',pre(response.receipt))
  },'正在核对芯片功能…')
 }
 function display(v){
  const jump=x=>`<button class="plain" data-jump="${esc(x.id)}">${esc(x.ref)}</button>${v.drawing?.parts.some(p=>p.id===x.id)?`<button class="plain" data-show-on-map="${esc(x.id)}">看图</button>`:''}`;
  const fmt=x=>num(Math.abs(x)<1e-9?0:x,7);
  const report=v.rails.map(a=>`<div class="dcRail"><small>${esc(a.net)}　${fmt(a.volts)} V</small><strong>${!v.complete&&Math.abs(a.mA)<1e-9?'总电流待定':fmt(a.mA)+' mA'}</strong><p>${fmt(a.mA)} mA · ${fmt(a.mW)} mW · 已建模支路${!v.complete?'，总电流待定':''}</p>${Object.entries(a.modules).map(([label,i])=>`<div class="line"><span>${esc(label)}</span><b>${fmt(i)} mA</b></div>`).join('')}</div>`).join('');
  const state=v=>dcStates[v]||v||'';
  show('dcResult',`<section class="paper"><div class="line"><h2>直流工作点 · 已求解</h2><span class="badge ${v.complete?'':'wait'}">${v.complete?'所选范围已计算':'负载或条件不完整'} · ${esc(v.conditions)}</span></div><div class="dcRails">${report}</div>${note(v.scope,v.complete?'notice':'problem')}
  <div class="line"><h3>原理图读数</h3><button id="dcReturnSheet" class="plain" hidden>标到主工作台</button></div>
  <div id="dcDrawing"></div>
  ${v.floating?.length?note('仅经关断支路得到的电位已隐藏　'+v.floating.join('、')):''}
  ${purposeReport(v,jump)}
  ${renderBudget(v,fmt)}
  ${RCReview.protection(v)}
  ${v.alerts.map(a=>note(a.ref+' · '+a.reason+(a.fix?' '+a.fix:''),['critical','high'].includes(a.severity)?'critical':'notice')).join('')}
  ${v.missing.length?details('未计入的器件 · '+v.missing.length,table(['定位','原因'],v.missing.map(x=>[jump(x),esc(x.reason)])),true):''}
  ${v.warnings.length?details('原图电气检查 · '+v.warnings.length,v.warnings.map(x=>note(x,'problem')).join('')):''}
  ${details('模块净吸收功率 · 已建模部分',table(['模块','mW'],Object.entries(v.modules).map(([n,x])=>[esc(n),fmt(x)]))+note('负值表示该模块向外供能。上游回算不重复计入下游功率。'))}
  ${v.loads?.length?'<h3>已计入的芯片负载</h3>'+table(['位号','供电','电流 / mA','依据及条件'],v.loads.map(x=>[jump(x),esc(x.supply+' · '+fmt(x.volts)+' V'),fmt(x.mA),esc(x.source)+(x.evidence?'<br>'+esc(currentData.columns[x.evidence.column]+' · '+x.evidence.condition)+' '+safeLink(x.evidence.url,'手册'):'')])):''}
  <h3>支路电流与功耗</h3>${table(['位号','模块','方向','状态','mA','mW'],v.flows.map(f=>[jump(f),esc(f.module),esc(f.a+' → '+f.b),esc([state(v.states[f.id]),state(f.label)].filter(Boolean).filter((v,i,a)=>a.indexOf(v)===i).join(' · ')),fmt(f.mA),fmt(f.mW)]))}
  ${details('节点电压 · '+Object.keys(v.volts).length,table(['网络','电压 / V'],Object.entries(v.volts).map(([n,x])=>[esc(n),fmt(x)])),true)}
  ${details('原始网表与工作区复算 · '+v.iterations+' 轮',pre(v.netlist)+pre(v.node_map)+pre(v.history))}</section>`);
  try{
   dcOverlay=RCOverlay.mount($('dcDrawing'),v,focus);
   let parentView=null;try{parentView=window.opener?.rcDCHome}catch{}
   if(!study&&parentView&&!window.opener.closed&&!v.drawing?.demo){
    const push=$('dcReturnSheet');push.hidden=false;
    push.onclick=task(async()=>{
     const accepted=await window.opener?.rcDCHome?.apply(window,project,v);
     if(!accepted)throw Error('主工作台已切换工程、修改参数或版本不一致。请恢复原图或重新导入。');
     if(result!==v){dcClearOverlay();return}
     message('读数已标到主工作台，修改场景后会清除。');window.opener.focus()
    },'核对主工作台版本…')
   }
  }catch(e){show('dcDrawing',note('无法绘制该图纸，保留下方数值。'+e.message,'problem'))}
  all('[data-jump]',box).forEach(b=>b.onclick=()=>focus(b.dataset.jump));
  all('[data-show-on-map]',box).forEach(b=>b.onclick=()=>{dcOverlay?.locate(b.dataset.showOnMap);$('dcDrawing').scrollIntoView({block:'center'})});
  $('dcResult').scrollIntoView({block:'start'})
 }
 async function reviewCircuit(){
  const seq=++reviewSeq,valid=()=>seq===reviewSeq&&ticket===dcGeneration&&tab==='static';
  const holder=$('dcReviewResult');
  show('dcReviewResult',note('正在检查接线并求解工作点…'));
  try{
   const report=await api('static_review',{...scenario});
   if(!valid())return;
   RCReview.render(holder,report,{
    focus, valid, trial:finding=>api('static_trial',{...scenario,finding}),
    ai:study?null:finding=>api('static_review_ai',{...scenario,finding,ai:true}),
    save:v=>download('RC-Lab-review-'+d.revision.slice(0,10)+'.json',v)
   });
   holder.scrollIntoView({block:'start'})
  }catch(e){
   if(valid())show('dcReviewResult',note(e.message,'critical'));
   throw e
  }
 }
 $('dcNetwork').onclick=()=>RCNetwork.open(d,{scenario},focus);
 if($('dcLDO'))$('dcLDO').onclick=()=>RCRegulation.open(d,{scenario});
 if(typeof RCMeter==='undefined')$('dcMeter').hidden=true;
 else $('dcMeter').onclick=()=>RCMeter.open(d,{scenario});
 $('dcReview').onclick=$('dcReviewTop').onclick=task(reviewCircuit,'审查连接与直流工作点…');
 $('dcFind').oninput=populate;
 $('dcExport').onclick=()=>{if(result)download('RC-Lab-static-'+d.revision.slice(0,10)+'.json',result)};
 $('dcRun').onclick=task(async()=>{
  dcClearOverlay();const t=++epoch;result=null;$('dcExport').disabled=true;
  show('dcResult',note('ngspice 正在求解…'));
  try{
   const v=await api('static_run',{...scenario,drawing:true});
   if(t!==epoch||dcGeneration!==ticket)return;
   result=v;display(v);$('dcExport').disabled=false
  }catch(e){
   if(t===epoch&&ticket===dcGeneration){
    show('dcResult',note(e.message,'critical')+'<button id="dcCheckBlocked">查看接线与审查建议</button>');
    $('dcCheckBlocked').onclick=$('dcReview').onclick
   }
   throw e
  }
 },'计算直流工作点…');
 $('dcPinFilter').oninput=drawPins;drawPins();sources();populate();
 const currentData=loadCatalog;
 if(ticket!==dcGeneration||tab!=='static')return;
 const loads=new Map(currentData.rows.map(x=>[x.id,x])),pending=new Map();
 const lookupRow=id=>d.items.find(r=>r.id===id);
 const loadBox=$('dcCurrents');
 const modeName=x=>currentData.modes[x.mode]+' · '+x.label+' · '+currentData.columns[x.column];
 function currentPanel(){
  if(!loads.size){loadBox.hidden=true;return}
  const mode=$('dcMode').value;
  let count=0;
  const rowHtml=[];
  for(const [id,entry] of loads){
   const r=lookupRow(id),edit=edits(id),selected=edit.current_key;
   const locked=edit.open||edit.load||edit.params?.load_mA!=null;
   const ports=entry.binding||r.ports,supply=ports.supply,ret=ports.return;
   const coreConflict=entry.binding&&(scenario.ground===ports.core||scenario.sources.some(s=>s.net===ports.core||s.net===supply&&s.role==='signal'));
   const possible=supply&&ret&&supply!==ret&&!edit.open&&!edit.load&&!coreConflict;
   const opts=entry.options;
   const suggested=opts.filter(x=>x.mode===mode&&x.column==='typ'&&!x.caution&&x.mA>0);
   if(!pending.has(id)&&!locked&&possible&&suggested.length===1)pending.set(id,suggested[0].key);
   const key=pending.has(id)?pending.get(id):selected;
   const x=opts.find(o=>o.key===key);
   const present=selected?opts.find(o=>o.key===selected):null;
   const inUse=edit.open?'已指定开路':edit.load?'手动指定供电对':edit.params?.load_mA!=null?
    num(edit.params.load_mA,7)+' mA · '+(present?present.label:selected?'已选联网依据':edit.load_record?'个人参数 · '+edit.load_record.reference:'手填，已保留'):'尚未指定';
   const mismatch=x&&RCSupply.warning(ports,scenario,x,d);
   const boundWarning=coreConflict?'内核网络另有驱动、被选为地或输入为信号，分轨折算已停用。':'';
   const canBatch=!!(x&&!locked&&possible&&suggested.length===1&&suggested[0].key===key&&!mismatch);
   if(canBatch)count++;
   const search=entry.search;
   const proof=x?`<p>${esc(x.token+' = '+num(x.mA,8)+' mA　'+x.condition)} ${safeLink(x.url,'第 '+x.page+' 页')}</p>
    ${RCSupply.proofTerms(x)}${x.caution?note(x.caution,'problem'):''}${mismatch?note(mismatch,'problem'):''}
    ${x.location?details('AI 原文定位与表列',pre({原文:x.location.quote,页:x.page,表列:x.column_check?.column||'未核实',摘要:x.sha256})):''}`:'';
   rowHtml.push(`<div class="loadRow" data-current="${esc(id)}">
    <div><button class="plain" data-open-load>${esc(r.ref+' · '+r.mpn)}</button><small>${esc((supply||'待确认')+' → '+(ret||'待确认'))}</small><small>${esc(inUse)}</small></div>
    <div><select aria-label="${esc(r.ref)} 耗流工况" data-choice-load><option value="">${opts.length?'选择一个工作点':'无匹配的本地工作点'}</option>
     ${opts.map(o=>`<option value="${esc(o.key)}" ${key===o.key?'selected':''}>${esc(modeName(o)+'　'+o.token+(o.location?' · AI':'')+(o.caution?' · 待核':''))}</option>`).join('')}</select>
    ${proof}${boundWarning?note(boundWarning,'problem'):''}${entry.reason?'<small>'+esc(entry.reason)+'</small>':''}
    ${search?details('联网查找 · '+(search.receipt?.searches||0)+' 次网页操作'+(search.cached?' · 缓存':''),search.notes.map(t=>note(t)).join('')+(search.links||[]).map(u=>safeLink(u,'公开手册')).join(' ')+pre(search.receipt||{}),!search.receipt||!search.links?.length):''}</div>
    <div><button data-take-load ${!x||!possible||entry.binding&&!x.binding||key===selected?'disabled':''}>${locked?'替换场景值':canBatch?'采用建议':'核对后采用'}</button>
    ${possible&&opts.length>1?'<button class="plain" data-compare-load>对比工况</button>':''}
    <button class="plain" data-lookup-load>AI 联网查耗流</button></div></div>`)
  }
  show('dcLoadRows',rowHtml.join(''));
  $('dcApplyLoads').textContent='仅填入未设置的建议 · '+count;
  $('dcApplyLoads').disabled=!count;
  $('dcLoadSummary').textContent='芯片耗流 · '+[...loads.values()].filter(v=>v.options.length).length+' / '+loads.size+' 件有候选';
  all('[data-current]',loadBox).forEach(el=>{
   const id=el.dataset.current;
   el.querySelector('[data-open-load]').onclick=()=>focus(id);
   el.querySelector('[data-choice-load]').onchange=ev=>{pending.set(id,ev.target.value);currentPanel()};
   el.querySelector('[data-take-load]').onclick=()=>{
    const x=loads.get(id).options.find(o=>o.key===el.querySelector('select').value);
    if(!x)return;
    const warn=RCSupply.warning(x.binding||lookupRow(id).ports,scenario,x,d);
    if(!confirm(names.get(id)+' · '+modeName(x)+'，将以 '+x.token+' 作为场景假设。'+x.condition+(x.caution||'')+warn+'确认使用？'))return;
    applyLoad(id,x);currentPanel();populate()
   };
   const compare=el.querySelector('[data-compare-load]');
   if(compare)compare.onclick=task(async()=>{
    const seq=++compareSeq,keys=loads.get(id).options.filter(x=>!loads.get(id).binding||x.binding).slice(0,16).map(x=>x.key);
    show('dcComparison','');
    const res=await api('static_compare',{...scenario,id,keys});
    if(seq!==compareSeq||ticket!==dcGeneration)return;
    show('dcComparison','<h3>'+esc(res.ref)+' · 逐工况复算</h3>'+note(res.scope)+
     table(['工况与依据','芯片电流 / mA','芯片端 / V','选中电源的已计入电流','未计入'],res.cases.map(c=>[
       esc(modeName(c.load.evidence))+' '+safeLink(c.load.evidence.url,'手册')+details('条件与限制',esc(c.load.evidence.condition)+c.alerts.map(a=>note(a.reason,'problem')).join('')),
       num(c.load.mA,7),num(c.load.volts,7),c.rails.map(r=>esc(r.net+'　'+num(r.mA,7)+' mA')).join('<br>'),esc(c.missing+' 项')]))+
     '<button id="dcSaveCompare">导出工况对照</button>');
    $('dcSaveCompare').onclick=()=>download('RC-Lab-current-'+d.revision.slice(0,10)+'.json',res);
    $('dcComparison').scrollIntoView({block:'nearest'})
   },'正在逐点复算临时副本…');
   el.querySelector('[data-lookup-load]').onclick=task(async()=>{
    const r=await api('static_loads',{revision:d.revision,id,mode,ai:true,online:true});
    if(dcGeneration!==ticket)return;
    const newer=r.rows[0],old=loads.get(id);
    const options=[...new Map([...old.options,...newer.options].map(x=>[x.key,x])).values()];
    loads.set(id,{...newer,options});currentPanel()
   },'查找公开手册并复核表格…')
  })
 }
 function applyLoad(id,x){
  delete edits(id).load_record;
  patch(id,{current_key:x.key,params:{...edits(id).params,load_mA:x.mA}});pending.delete(id)
 }
 function loadScenario(q,fromList=false){
  const next=structuredClone(q);
  for(const k of ['edits','gpio','purposes','logic'])next[k]??={};
  for(const k of Object.keys(scenario))delete scenario[k];
  Object.assign(scenario,next);
  pending.clear();active='';aiRoles.clear();
  $('dcGround').value=scenario.ground;$('dcLedLimit').value=scenario.led_limit_mA??'';
  $('dcFind').value=$('dcPinFilter').value='';
  purposePanel();drawPins();sources();populate();dirty(fromList);currentPanel()
 }
 async function coverage(word='',previous=null,computed=null){
  const holder=$('dcCoverageReport'),seq=++coverageSeq;
  const valid=()=>ticket===dcGeneration&&tab==='static'&&seq===coverageSeq;
  holder.innerHTML=note('正在核对图纸实例、控制脚与当前场景…');
  try{
   const r=computed||await api('static_coverage',{scenario,mode:$('dcMode').value});
   if(!valid())return;
   async function replace(req,term='',ask=false,restore=false){
    if(!valid())return;
    const next=await api('static_coverage',req);
    if(!valid())return;
    if(ask&&!confirm('已按此图纸重新计算。将替换单个场景的边界和器件设置，工况清单保持不变。\n'+
       next.sheet+' · '+next.scenario.sources.length+' 路边界 · '+next.counts.applied+' 项耗流已计入。'+
       (next.blocked?'\n当前停算 · '+next.blocked:'')+'\n确认载入？'))return;
    $('dcMode').value=next.mode;
    loadScenario(next.scenario);
    await coverage(term,restore?null:r,next)
   }
   RCCoverage.render(holder,r,{scenario,valid,focus,previous,cases:study?.request.cases||[],
    openCase:index=>{
     const q=study.request.cases[index].scenario,modes=new Set();
     for(const [id,edit] of Object.entries(q.edits||{})){
      const mode=edit.load_record?.mode||loads.get(id)?.options.find(v=>v.key===edit.current_key)?.mode;
      if(mode)modes.add(mode)
     }
     return replace({scenario:q,mode:modes.size===1?[...modes][0]:r.mode},'',true)
    },
    pin:(net,pin)=>{
     $('dcGPIO').open=true;$('dcPinFilter').value=net;drawPins();
     const el=all('[data-pin-mode]',$('dcGPIO')).find(v=>v.dataset.pinMode===pin);
     if(el){el.scrollIntoView({block:'center'});el.focus({preventScroll:true})}
    },
    close:()=>{coverageSeq++;holder.replaceChildren()},
    choose:id=>{
     $('dcCurrents').open=true;
     const row=all('[data-current]',loadBox).find(el=>el.dataset.current===id);
     if(row){row.scrollIntoView({block:'center'});row.querySelector('select')?.focus({preventScroll:true})}
     else focus(id)
    },
    mode:async mode=>{$('dcMode').value=mode;$('dcMode').onchange();await coverage()},
    commit:(changes,term='')=>{
     const copy=structuredClone(scenario);
     for(const [id,edit] of changes){
      const item={...edits(id)},params={...item.params,...edit.params};
      delete item.load_record;delete item.current_key;
      copy.edits={...copy.edits,[id]:{...item,...edit,params}}
     }
     return replace({scenario:copy,mode:r.mode},term)
    },
    replay:packet=>replace({replay:packet},'',true),
    undo:()=>replace({scenario:previous.scenario,mode:previous.mode},'',false,true)
   },word);
   holder.scrollIntoView({block:'start'})
  }catch(e){if(valid())holder.innerHTML=note(e.message,'critical');throw e}
 }
 $('dcCoverage').onclick=task(()=>coverage(),'核对模型覆盖…');
 $('dcMode').onchange=()=>{coverageSeq++;show('dcCoverageReport','');pending.clear();supplySeq++;show('dcSupplyReport','');currentPanel()};
 $('dcInspectSupply').onclick=task(async()=>{
  const seq=++supplySeq,holder=$('dcSupplyReport'),valid=()=>seq===supplySeq&&ticket===dcGeneration&&tab==='static';
  holder.innerHTML=note('逐件检查供电路径、手册条件和直流接入状态…');
  try{
   const r=await api('static_supply',{scenario,mode:$('dcMode').value});
   if(!valid())return;
   RCSupply.render(holder,r,focus,id=>{
    const row=all('[data-current]',loadBox).find(el=>el.dataset.current===id);
    if(row){row.scrollIntoView({block:'center'});row.querySelector('select').focus({preventScroll:true})}
    else focus(id)
   });
   holder.scrollIntoView({block:'start'})
  }catch(e){if(valid())holder.innerHTML=note(e.message,'critical');throw e}
 },'核对供电与未计入支路…');
 $('dcApplyLoads').onclick=()=>{
  for(const [id,entry] of loads){
   const m=edits(id),r=lookupRow(id);
   if(m.open||m.load||m.params?.load_mA!=null||!r.ports.supply||!r.ports.return)continue;
   const eligible=entry.options.filter(x=>x.mode===$('dcMode').value&&x.column==='typ'&&!x.caution&&x.mA>0);
   const x=eligible[0];
   if(eligible.length!==1||x.key!==pending.get(id)||RCSupply.warning(r.ports,scenario,x,d))continue;
   applyLoad(id,x)
  }
  populate();currentPanel()
 };
 currentPanel();
 dcSidebar=dcNavigation(d,scenario,focus,loads);
 dcMatrix=RCProfiles.mount($('dcMatrix'),{
  d,key,loads,focus,study,example:matrixExample&&!loaded,selectExample:selectExample&&!loaded,protect:protectExample&&!loaded,regulation:regulationExample&&!loaded,network:networkExample&&!loaded,get:()=>scenario,
  valid:()=>ticket===dcGeneration&&tab==='static',
  load:async q=>{
   if(!confirm('将这个工况载入单个场景编辑区？原图、模型和工况清单保持不变。'))return;
   if(ticket!==dcGeneration)return;
   // Keep the case list, trial, comparison plots and pending browser draft intact.
   loadScenario(q,true);
   if($('dcEditorState'))$('dcEditorState').textContent='单个场景已从工况清单载入，清单和结果未改变。';
   $('dcBoundary')?.scrollIntoView({block:'start'})
  }
 });
 const requestedLdo=query.get('ldo');
 if(!study&&!regulationExample&&!loaded&&requestedLdo&&typeof RCRegulation!=='undefined'&&d.ldos?.some(x=>x.ref===requestedLdo)){
  const context={scenario:structuredClone(scenario)};
  queueMicrotask(()=>RCRegulation.open(d,context,{ref:requestedLdo,column:query.get('corner'),mode:query.get('view')}));
 }
 if(!loaded&&query.get('view')==='coverage')await coverage();
 if(reviewExample&&!loaded)await reviewCircuit()
}
