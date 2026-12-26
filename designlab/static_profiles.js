'use strict';
// The editor owns a list of deep snapshots. It never writes to a drawing or the model store.
const RCProfiles=(()=>{
 const copy=v=>JSON.parse(JSON.stringify(v));
 const stable=v=>JSON.stringify(v,(key,x)=>x&&typeof x==='object'&&!Array.isArray(x)?
  Object.fromEntries(Object.keys(x).sort().map(k=>[k,x[k]])):x);
 const metricTypes={
  node_V:['节点电压 / V','net'],rail_mA:['边界电流 / mA','net'],margin_mA:['电流余量 / mA','net'],
  input_mW:['外部供电功率 / mW',''],load_V:['负载端电压 / V','id'],part_mW:['支路净功率 / mW','id'],
  clamp_mA:['最大单结钳位电流 / mA','net'],branch_mA:['单支路电流幅值 / mA','id'],gpio_mA:['主动驱动电流幅值 / mA','pin']
 };
 const options=(rows,v)=>rows.map(([k,t])=>`<option value="${esc(k)}" ${k===v?'selected':''}>${esc(t)}</option>`).join('');
 const caption=(q,d)=>{
  const labels=q.sources.map(s=>s.net+' '+num(s.volts)+' V'+(s.series_ohm?' / '+num(s.series_ohm)+' Ω':''));
  const names=new Map(d.items.map(p=>[p.id,p.ref]));
  for(const [id,p] of Object.entries(q.edits||{})){
   if(p.open)labels.push(names.get(id)+' 开路');
   for(const [k,v] of Object.entries(p.params||{}))labels.push(names.get(id)+' '+(d.labels[k]||k)+' '+num(v,7))
  }
  for(const [k,v] of Object.entries(q.gpio||{})){
   const pin=d.gpio_pins.find(p=>p.key===k);
   if(pin)labels.push(pin.ref+' '+pin.role+' '+d.gpio_modes[v.mode])
  }
  return labels.join('　·　')
 };
 function mount(host,{d,key,get,load,focus,valid,loads,example,protect,selectExample,regulation,network,study}){
  const storage='rc.matrix.v1.'+key,rev=d.revision;
  let cases=[],targets=[],generation=0,axes=[],dirtyDraft=false,searchTicket=null,compareTicket=null;
  let restored=false,open=example;
  try{
   const old=JSON.parse(localStorage.getItem(storage));
   if(old?.revision===rev&&Array.isArray(old.cases)&&Array.isArray(old.targets)){
    cases=old.cases;targets=old.targets;restored=true;open=old.open??open
   }
  }catch{}
  let startMeter=study?query.get('meter'):null,ldoStart=study?query.get('ldo'):regulation?'U1':null;
  let networkStart=network||!!(study&&['network','window'].includes(query.get('view')));
  function runNetwork(auto=false){
   if(cases.length<2)return;
   const input={matrix:{revision:rev,cases:copy(cases),targets:copy(targets)}};
   if(auto===true&&query.get('view')==='window')RCWindow.open(d,input);
   else RCNetwork.open(d,input,focus)
  }
  const hasReg=typeof RCRegulation!=='undefined'&&d.ldos?.some(v=>v.sheet);
  function runReg(ref){
   if(!hasReg||cases.length<2)return;
   RCRegulation.open(d,{matrix:{revision:rev,cases:copy(cases),targets:copy(targets)}},
     ref?{ref,column:query.get('corner'),mode:query.get('view')}:{})
  }
  function openMeter(r,side){
   const focus_resistor=r.format==='rc-lab-static-selection-v1'?r.search.id:r.change?.resistor;
   RCMeter.open(d,{matrix:RCMeter.matrix(r),focus_resistor},side)
  }
  function meterLink(r,auto){
   if(auto&&networkStart&&!startMeter){
    networkStart=false;
    runNetwork(true);
    return
   }
   if(auto&&hasReg&&ldoStart&&!startMeter){
    const ref=ldoStart;ldoStart=null;runReg(ref)
   }
   if(auto&&['before','after'].includes(startMeter)&&typeof RCMeter!=='undefined'){
    const side=startMeter;startMeter=null;openMeter(r,side)
   }
  }
  const original=study?.request,cloneDraft=restored&&study?{cases:copy(cases),targets:copy(targets)}:null;
  const previous=cloneDraft&&stable([cloneDraft.cases,cloneDraft.targets])!==stable([original.cases,original.targets])?cloneDraft:null;
  if(study){cases=copy(original.cases);targets=copy(original.targets);open=false}
  host.innerHTML=`<section class="paper mxSetup">
   <div class="line"><div><h2>多工况对比 <span class="mxCount" data-mx-count></span></h2>
    <p>保存电源、负载、GPIO 和预期，比较同一改动在不同条件下的效果。</p></div>
    <div class="row">${hasReg?'<button data-mx-reg>稳压与压差</button>':''}<button data-mx-network>多路供电</button><button data-mx-edit>管理工况</button><button data-mx-choose aria-expanded="false">标准电阻选值</button><button class="primary" data-mx-run>运行全部工况</button></div></div>
   <div data-mx-prior class="studyPrior" ${previous?'':'hidden'}>上次编辑的工况清单与保存版本不同。<button data-mx-restore>载入上次草稿</button></div>
   <div data-mx-editor ${open?'':'hidden'}>
    <div class="mxDraft">
     <div class="mxLabel">保存当前设置</div>
     <div class="row"><input data-mx-name placeholder="例如，待机" maxlength="64" aria-label="工况名称">
      <button data-mx-add>加入当前工况</button>
      <button class="plain" data-mx-import>导入对比记录</button><input data-mx-file type="file" hidden accept=".json,application/json">
     </div>
     <div class="mxLabel">批量生成</div><div class="row">
      <button data-mx-sweep>参数扫描</button><button data-mx-modes>按手册模式生成</button>
      ${d.probes?.length?'<button data-mx-protection>输入保护检查</button>':''}
      ${d.demo?'<a href="/design?tab=static&example=protection" target="_blank" rel="noopener">体验输入钳位 ↗</a>':''}
      ${d.demo?'<a href="/design?tab=static&example=regulation" target="_blank" rel="noopener">体验稳压与压差 ↗</a>':''}
      ${d.demo?'<a href="/design?tab=static&example=network" target="_blank" rel="noopener">体验多路供电 ↗</a>':''}
      ${d.network_demo?'<button data-mx-network-demo>载入双路示例</button>':''}
      ${d.regulation_demo?'<button data-mx-reg-demo>载入稳压示例</button>':''}
      ${d.demo?'<button data-mx-demo>加载四工况示例</button>':''}
     </div></div>
    <small>批量生成以当前设置为起点。手册模式只补入唯一且无待核提示的典型值，保留手填负载。上电后的工作点不含启动浪涌。</small>
    <div data-mx-sweeper class="mxSweeper" hidden></div>
    <div data-mx-cases></div>
    <div class="line"><h3>读数要求</h3><button class="plain" data-mx-add-target>＋ 添加要求</button></div>
    <div data-mx-target-list></div>
    <small>上下限含端点，只需填写一侧。电源电流按供电方向为正，多支路器件的单支路电流不作猜测。</small>
    <div class="line mxFooter"><small data-mx-local></small><button class="plain" data-mx-clear>清空列表</button></div>
   </div>
   <div data-mx-resistor class="mxSweeper" hidden></div>
   <div data-mx-status role="status" aria-live="polite"></div>
   </section><div data-mx-selection></div><div data-mx-result></div>
   <dialog data-mx-pin class="studyDialog" aria-labelledby="pinTitle"><form method="dialog">
     <h2 id="pinTitle">保存为本机复算项目</h2><p data-mx-about></p>
     <label>项目名称<input data-mx-title required maxlength="72" autocomplete="off"></label>
     <label>说明（可选）<input data-mx-description maxlength="520" autocomplete="off"></label>
     <small>将在这台电脑的项目库保存解析后的图纸、位号、网络和本次计算条件。本机项目页可查看。不会保存登录信息或自动读取原文件。重开时重新计算。</small>
     <div data-mx-saved role="status" aria-live="polite"></div>
     <div class="row"><button type="button" data-mx-close-save>关闭</button><button value="save" data-mx-save class="primary">保存到本机</button></div>
   </form></dialog>`;
  const el=s=>host.querySelector('[data-mx-'+s+']'),result=el('result');
  const alive=seq=>seq===generation&&valid()&&host.isConnected;
  let pendingStudy=null,saveSequence=0;
  const pin=r=>{
   const selection=r.format==='rc-lab-static-selection-v1';
   pendingStudy=selection?copy(r.request):{...RCMatrix.replay(r),...(r.trial?{trial:r.trial}:{}),...(r.selection?{selection:r.selection}:{})};
   const kind=selection?r.ref+' 选值':r.change?'工况与试算':'工况对比';
   el('title').value=(study?.title||((d.demo||d.protection_demo?'教学电路':$('projectName').textContent.split(' / ')[1]?.split(' · ')[0]||'原理图')+' · '+kind)).slice(0,72);
   el('description').value=study?.description||'';
   el('about').textContent=d.items.length+' 个器件，'+pendingStudy.cases.length+' 个工况，'+pendingStudy.targets.length+' 项读数要求。'+(r.change?r.change.label:'');
   el('saved').replaceChildren();el('save').disabled=false;
   el('title').readOnly=el('description').readOnly=false;
   el('pin').showModal();el('title').select()
  };
  el('close-save').onclick=()=>el('pin').close();
  el('pin').querySelector('form').onsubmit=async event=>{
   event.preventDefault();
   if(!pendingStudy||el('save').disabled)return;
   const seq=++saveSequence;
   el('save').disabled=true;el('title').readOnly=el('description').readOnly=true;el('saved').textContent='正在核对图纸和工况…';
   try{
    const item=await api('study_save',{title:el('title').value,description:el('description').value,request:pendingStudy});
    if(!valid()||seq!==saveSequence||!el('pin').open)return;
    const a=document.createElement('a');a.href='/studies#view='+item.id;a.textContent='查看项目';a.target='_blank';a.rel='noopener';
    el('saved').replaceChildren(item.new?'已保存。':item.archived?'相同副本已在归档中。':'相同副本已保存。',a);
    el('save').textContent='已保存'
   }catch(e){
    if(seq===saveSequence&&valid()){el('saved').textContent=e.message;el('save').disabled=false;el('title').readOnly=el('description').readOnly=false}
   }
  };
  el('pin').onclose=()=>{saveSequence++;pendingStudy=null;el('save').textContent='保存到本机'};
  el('restore').onclick=()=>{
   if(previous&&loadDraft(previous,true)){el('prior').hidden=true;openSearch(false)}
  };
  let preservePrior=Boolean(previous);
  const local=()=>{
   if(preservePrior){
    el('local').textContent='上次编辑的清单仍保留。修改本次工况时会更新本机草稿。';return
   }
   try{
    localStorage.setItem(storage,JSON.stringify({revision:rev,cases,targets,open:!el('editor').hidden}));
    el('local').textContent='工况副本已保存在本机浏览器，按图纸版本区分。'
   }catch{el('local').textContent='浏览器存储已满或不可用，工况仅保留在当前页面。'}
  };
  function invalidate(msg='工况已更新，请重新运行。'){
   preservePrior=false;el('prior').hidden=true;
   generation++;RCMatrix.dispose(result);result.replaceChildren();selectionOut.replaceChildren();estimateSearch();
   el('status').textContent=msg;el('status').className='mxMessage';
   el('run').disabled=cases.length<2;el('count').textContent=cases.length+' / 16';local()
  }
  function toggle(show){
   el('editor').hidden=!show;el('edit').textContent=show?'收起设置':'管理工况';
   el('edit').setAttribute('aria-expanded',String(show));local()
  }
  function showError(e){
   el('status').className='mxAlert';el('status').textContent=e.message||'操作未完成。'
  }
  const invoke=fn=>async function(...args){
   const button=this?.tagName==='BUTTON'?this:null;
   if(button?.disabled)return;
   if(button)button.disabled=true;
   const ticket=generation;
   try{await fn(...args)}catch(e){if(valid()&&host.isConnected&&(generation===ticket||button?.isConnected))showError(e)}
   finally{if(button&&button.isConnected)button.disabled=button===el('run')&&cases.length<2}
  };
  function showCases(){
   el('network').disabled=cases.length<2;
   if(hasReg)el('reg').disabled=cases.length<2;
   el('count').textContent=cases.length+' / 16';el('run').disabled=cases.length<2;
   el('clear').disabled=!cases.length&&!targets.length;el('add').disabled=cases.length>=16;
   el('cases').innerHTML=cases.length?cases.map((c,i)=>`<div class="mxDraftCase" data-index="${i}">
    <label><span>${String(i+1).padStart(2,'0')}</span><input data-rename maxlength="64" value="${esc(c.name)}" aria-label="第 ${i+1} 组名称"></label>
    <details><summary>${esc(caption(c.scenario,d)||'查看设置')}</summary>${c.notes?.map(n=>note(n)).join('')||''}${pre(c.scenario)}</details>
    <div class="row"><button class="plain" data-load-case>载入</button><button class="plain" data-replace-case>用当前值替换</button><button class="plain" data-remove-case>移除</button></div></div>`).join(''):
    '<p class="mxEmptyList">尚无工况。可保存两组以上设置，也可以选择参数扫描。</p>';
   for(const row of el('cases').querySelectorAll('[data-index]')){
    const i=+row.dataset.index,c=cases[i];
    row.querySelector('[data-rename]').oninput=e=>{c.name=e.target.value;invalidate()};
    row.querySelector('[data-load-case]').onclick=()=>load(c.scenario);
    row.querySelector('[data-replace-case]').onclick=()=>{
     if(!confirm('用当前设置替换“'+c.name+'”的副本？'))return;
     c.scenario=copy(get());c.notes=[];showCases();invalidate()
    };
    row.querySelector('[data-remove-case]').onclick=()=>{cases.splice(i,1);showCases();invalidate()}
   }
  }
  const choices=(type,metric)=>{
   if(metric==='clamp_mA')return [...new Set(d.items.flatMap(r=>r.array?.paths.map(p=>p.mid)||[]))].map(n=>[n,n]);
   if(type==='net')return d.nets.map(n=>[n,n]);
   if(type==='id')return d.items.map(p=>[p.id,p.ref+' · '+(p.mpn||p.function)+' · '+p.nets.slice(0,2).join(' / ')]);
   if(type==='pin')return d.gpio_pins.map(p=>[p.key,p.ref+' / '+p.role+' · '+p.net]);
   return []
  };
  function showTargets(){
   el('add-target').disabled=targets.length>=12;el('clear').disabled=!cases.length&&!targets.length;
   el('target-list').innerHTML=targets.map((t,i)=>{
    const type=metricTypes[t.metric][1],values=choices(type,t.metric);
    return `<div class="mxTarget" data-index="${i}">
     <select data-metric aria-label="第 ${i+1} 项读数类型">${options(Object.entries(metricTypes).filter(([k,v])=>(v[1]!=='pin'||d.gpio_pins.length)&&(k!=='clamp_mA'||choices('net',k).length)).map(([k,v])=>[k,v[0]]),t.metric)}</select>
     ${type?`<select data-object aria-label="第 ${i+1} 项读数对象">${options(values,t[type])}</select>`:'<span>已选独立电源</span>'}
     <input data-min type="number" step="any" placeholder="下限" aria-label="第 ${i+1} 项下限" value="${esc(t.min??'')}">
     <input data-max type="number" step="any" placeholder="上限" aria-label="第 ${i+1} 项上限" value="${esc(t.max??'')}">
     <button class="plain" data-drop>移除</button></div>`
   }).join('');
   for(const row of el('target-list').querySelectorAll('[data-index]')){
    const i=+row.dataset.index,t=targets[i];
    row.querySelector('[data-metric]').onchange=e=>{
     const metric=e.target.value,type=metricTypes[metric][1];
     targets[i]={metric,...(type?{[type]:choices(type,metric)[0][0]}:{})};showTargets();invalidate()
    };
    const obj=row.querySelector('[data-object]');
    if(obj)obj.onchange=()=>{t[metricTypes[t.metric][1]]=obj.value;invalidate()};
    for(const k of ['min','max'])row.querySelector('[data-'+k+']').oninput=e=>{
     if(e.target.value==='')delete t[k];else t[k]=Number(e.target.value);invalidate()
    };
    row.querySelector('[data-drop]').onclick=()=>{targets.splice(i,1);showTargets();invalidate()}
   }
  }
  function loadDraft(p,replaceTargets=false){
   if((cases.length||replaceTargets&&targets.length)&&!confirm('替换这 '+cases.length+' 组工况副本'+(replaceTargets?'和读数要求':'')+'？原理图和单个场景保持不变。'))return false;
   cases=copy(p.cases);
   if(replaceTargets)targets=copy(p.targets||[]);
   el('sweeper').hidden=true;
   showCases();showTargets();toggle(true);invalidate('已生成工况副本，核对设置后可运行全部工况。');return true
  }
  async function generate(mode,extra={},auto=false){
   const seq=++generation;
   const p=await api('static_profiles',{revision:rev,mode,...(['demo','regulation','network'].includes(mode)?{}:{scenario:copy(get())}),...extra});
   if(!alive(seq))return;
   if(loadDraft(p,['demo','protection','regulation','network'].includes(mode))&&auto){toggle(false);await run(null,true)}
  }
  const probeDefaults=()=>({probe:d.probes[0].key,values:[0,3.3,5,-1.2],series_ohm:1000,limit_mA:1,include_float:true});
  function buildProtection(){
   const box=el('sweeper');box.hidden=false;
   box.innerHTML=`<div class="line"><b>输入保护检查</b><button class="plain" data-close-sweep>收起</button></div>
    <p>选定测试位置，在副本中接入带内阻的外部信号。关联 GPIO 未指定时暂按高阻。已主动驱动的端口会停止生成。</p>
    <div class="mxProbeOptions"><label>保护端与外接位置<select data-probe>${options(d.probes.map(p=>[p.key,p.label]),d.probes[0].key)}</select></label>
    <label>开路电压 / V，逗号分隔<input type="text" data-stimulus value="0, 3.3, 5, -1.2"></label>
    <label>信号源内阻 / Ω<input type="number" min="0.001" step="any" value="1000" data-impedance></label>
    <label>单结限值 / mA<input type="number" min="0.000001" step="any" data-cap placeholder="未指定" value="${d.protection_demo?'1':''}"></label>
    <label><input type="checkbox" data-float checked> 加入断开外部驱动</label></div>
    <small>预填电压、内阻和示例限值仅供试算。电压与已选供电范围对比，不替代芯片耐压检查。请核对连接器和串阻后再运行。</small>
    <div class="row"><button class="primary" data-make-probes>生成保护工况和读数要求</button></div>`;
   const val=selector=>box.querySelector('[data-'+selector+']');
   val('close-sweep').onclick=()=>box.hidden=true;
   val('make-probes').onclick=invoke(async()=>{
    const list=val('stimulus').value.trim().split(/[,，、\s]+/).filter(Boolean);
    if(!list.length||list.some(v=>!isNumber(v)))throw Error('请按伏特填写有效的开路电压。');
    const cap=val('cap').value;
    if(!val('impedance').value||!val('impedance').checkValidity()||!val('cap').checkValidity())throw Error('请核对源内阻和单结电流限值。');
    await generate('protection',{probe:val('probe').value,values:list.map(Number),series_ohm:+val('impedance').value,
      limit_mA:cap===''?null:+cap,include_float:val('float').checked})
   })
  }
  const isNumber=v=>/^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(v)&&Number.isFinite(Number(v));
  function axisChoices(){
   const groups=[],q=get();
   const push=(label,items)=>{if(items.length)groups.push({label,items})};
   push('电源与信号',q.sources.filter(s=>s.net).map(s=>({kind:'source',target:s.net,title:s.net+' · 电压 / V',placeholder:'例如 3.0, 3.3, 3.6'})));
   push('外部信号内阻',q.sources.filter(s=>s.net&&s.role==='signal'&&!s.owner).map(s=>({kind:'source_ohm',target:s.net,title:s.net+' · 内阻 / Ω',placeholder:'例如 50, 1000, 10000'})));
   const params=[],chips=[];
   for(const r of d.items){
    const p=q.edits?.[r.id];
    if(p?.open)continue;
    for(const param of Object.keys(p?.load?{load_mA:null}:r.params)){
     if(param==='load_mA'&&!p?.load&&(!r.ports.supply||!r.ports.return||r.ports.supply===r.ports.return))continue;
     const label=r.ref+' · '+(d.labels[param]||param);
     const states=d.options[param]?.map(v=>[v,{on:'导通 / 有效',off:'关闭',unknown:'未指定'}[v]]);
     const value=p?.params?.[param]??r.params[param];
     params.push({kind:'param',target:r.id,param,title:label,states,placeholder:value==null?'按标注单位输入，逗号分隔':'当前 '+value+'，输入至少两个值'})
    }
    const entry=loads.get(r.id),opts=entry?.options.filter(x=>!entry.binding||x.binding);
    if(!p?.load&&opts?.length>=2)chips.push({kind:'evidence',target:r.id,title:r.ref+' · '+r.mpn,states:opts.map(x=>[x.key,x.label+' · '+x.token+' · '+({avg_typ:'典型平均值之和',avg_max:'最大平均值之和',typ:'典型值',max:'上限',lower:'区间低端',upper:'区间高端',ref:'参考值'}[x.column]||x.column)+(x.caution?'（待核）':'')])})
   }
   push('芯片手册工况',chips);
   push('芯片耗流与器件参数',params);
   push('GPIO 状态',d.gpio_pins.filter(p=>!p.input_only).map(p=>({kind:'gpio',target:p.key,title:p.ref+' · '+p.role+' → '+p.net,states:Object.entries(d.gpio_modes)})));
   return groups
  }
  function buildSweep(){
   const groups=axisChoices(),list=groups.flatMap(g=>g.items);
   if(!list.length)throw Error('没有可扫描的边界源或器件参数，请先设置场景。');
   const menu=groups.map(g=>`<optgroup label="${esc(g.label)}">${g.items.map(item=>`<option value="${list.indexOf(item)}">${esc(item.title)}</option>`).join('')}</optgroup>`).join('');
   const host=el('sweeper');host.hidden=false;
   host.innerHTML=`<div class="line"><b>参数扫描</b><button class="plain" data-close-sweep>收起</button></div>
    <p>单项或两项取值组合，最多 16 组。按显示单位填数值，用逗号分开。手填电流会移除该项原有的手册标记。</p>
    ${[0,1].map(i=>`<div class="mxAxis"><select aria-label="扫描条件 ${i+1}">${i?'<option value="">不添加第二项</option>':''}${menu}</select><div></div></div>`).join('')}
    <div class="row"><button data-sweep-go>生成工况清单</button><small data-size></small></div>`;
   axes=[...host.querySelectorAll('.mxAxis')].map(row=>{
    const pick=row.querySelector('select'),box=row.querySelector('div');
    function draw(){
     const item=pick.value===''?null:list[+pick.value];
     box.innerHTML=!item?'':item.states?item.states.map(([value,title])=>`<label><input type="checkbox" value="${esc(value)}"> ${esc(title)}</label>`).join(''):
      `<input type="text" data-nums placeholder="${esc(item.placeholder)}" aria-label="${esc(item.title)} 扫描取值">`
    }
    function read(){
     if(pick.value==='')return null;
     const item=list[+pick.value],{kind,target,param}=item;
     const nums=box.querySelector('[data-nums]');
     const values=nums?nums.value.trim().split(/[,，、\s]+/).filter(Boolean).map(v=>/^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(v)?Number(v):NaN):
      [...box.querySelectorAll('input:checked')].map(n=>n.value);
     return {kind,target,param,values}
    }
    pick.onchange=()=>{draw();estimate()};box.oninput=()=>estimate();draw();return read
   });
   function estimate(){
    const a=axes.map(get=>get()).filter(Boolean),count=a.reduce((n,x)=>n*x.values.length,1);
    host.querySelector('[data-size]').textContent='组合 '+count+' / 16 组'
   }
   estimate();host.querySelector('[data-close-sweep]').onclick=()=>host.hidden=true;
   host.querySelector('[data-sweep-go]').onclick=invoke(async()=>{
    const chosen=axes.map(get=>get()).filter(Boolean);
    if(chosen.some(a=>a.values.length<2||a.values.some(x=>typeof x==='number'&&!Number.isFinite(x))))throw Error('每项至少选择两个状态，或填写两个有效数值。');
    await generate('sweep',{axes:chosen})
   })
  }
  const isResistor=p=>p.kind==='R'&&p.value>0&&new Set(p.nets).size===2;
  const resistors=d.items.filter(isResistor);
  const selector=el('resistor'),selectionOut=el('selection');
  const defaultConfig=id=>{
   const p=resistors.find(r=>r.id===id)||resistors[0];if(!p)return null;
   const v=cases[0]?.scenario?.edits?.[p.id]?.params?.ohm??p.value;
   const bounds=d.demo&&p.id==='R4'?[1000,3300]:d.demo&&p.id==='R3'?[1e4,1.5e5]:[v/3,v*3];
   return {id:p.id,series:'E24',min_ohm:Math.max(.1,+bounds[0].toPrecision(9)),max_ohm:Math.min(1e9,+bounds[1].toPrecision(9)),tolerance_pct:5,order:'nearest'}
  };
  const readSelect=()=>{
   const read=k=>selector.querySelector('[data-res-'+k+']').value;
   const numeric=k=>read(k)===''?null:Number(read(k));
   return {id:read('part'),series:read('series'),min_ohm:numeric('min'),max_ohm:numeric('max'),tolerance_pct:numeric('tol'),order:read('order')}
  };
  const saveConfig=cfg=>{try{localStorage.setItem(storage+'.search',JSON.stringify(cfg))}catch{}};
  function renderConfig(cfg){
   if(!resistors.length){el('choose').hidden=true;return}
   if(!cfg||!resistors.some(p=>p.id===cfg.id))cfg=defaultConfig(selectExample?'R4':null);
   const fields=resistors.map(r=>[r.id,r.ref+' · '+r.value+' Ω · '+r.nets.join(' / ')]);
   selector.innerHTML=`<div class="line"><h3>跨工况选标准电阻</h3><button class="plain" data-res-close>收起</button></div>
    <p>只在副本中改一只电阻，逐组检查电流、功耗、读数要求和预期工作区。容差大于零时另算正、负偏差端点。</p>
    ${selectExample?'<p class="selHint">示例要求 Q1 饱和，R4 支路至少 1.5 mA，3V3 不超过 17 mA，VLOAD 在 3.15 至 3.35 V 之间。可切换到 R3 对照。</p>':''}
    <div class="selFields"><label>原图电阻<select data-res-part>${options(fields,cfg.id)}</select></label>
     <label>系列<select data-res-series>${options([['E24','E24'],['E12','E12']],cfg.series)}</select></label>
     <label>下限 / Ω<input type="number" min="0.1" max="1000000000" step="any" data-res-min value="${esc(cfg.min_ohm)}"></label>
     <label>上限 / Ω<input type="number" min="0.1" max="1000000000" step="any" data-res-max value="${esc(cfg.max_ohm)}"></label>
     <label>容差 / ±%<input type="number" min="0" max="50" step="any" data-res-tol value="${esc(cfg.tolerance_pct)}"></label>
     <label>优先方式<select data-res-order>${options([['nearest','改动最小'],['coolest','最大功耗最低'],['largest','阻值最大'],['smallest','阻值最小']],cfg.order)}</select></label></div>
    <div class="line"><small data-res-estimate></small><div class="row">
    ${d.demo?'<button class="plain" data-res-demo>载入选值示例</button>':''}
    <button class="primary" data-res-run>筛选标准阻值</button></div></div>`;
   const pick=k=>selector.querySelector('[data-res-'+k+']');
   pick('close').onclick=()=>{selector.hidden=true;el('choose').setAttribute('aria-expanded','false')};
   pick('part').onchange=()=>{
    const bounds=defaultConfig(pick('part').value);pick('min').value=bounds.min_ohm;pick('max').value=bounds.max_ohm;estimateSearch()
   };
   selector.oninput=()=>{
    if(selectionOut.childElementCount||searchTicket===generation)invalidate('选值条件变化，请重新筛选。');
    else estimateSearch()
   };
   pick('run').onclick=invoke(()=>runSearch(readSelect()));
   if(pick('demo'))pick('demo').onclick=invoke(loadSelection);
   estimateSearch()
  }
  function estimateSearch(){
   if(!selector.querySelector('[data-res-estimate]'))return;
   const cfg=readSelect(),digits=[10,11,12,13,15,16,18,20,22,24,27,30,33,36,39,43,47,51,56,62,68,75,82,91];
   let n=0;for(let power=-2;power<=8;power++)for(let i=0;i<digits.length;i++){
    if(cfg.series==='E12'&&i%2)continue;
    const v=+(digits[i]*10**power).toPrecision(9);if(v>=cfg.min_ohm&&v<=cfg.max_ohm)n++
   }
   const steps=n*cases.length*(cfg.tolerance_pct?3:1);
   selector.querySelector('[data-res-estimate]').textContent=cases.length<2?'请先保存至少两个工况。':n+' 个标准值 × '+cases.length+' 个工况 × '+(cfg.tolerance_pct?3:1)+' 个偏差点，共 '+steps+' 点。'+(steps>1536||n>64?'请缩小范围。':'')
  }
  function openSearch(state){
   selector.hidden=!state;el('choose').setAttribute('aria-expanded',String(state));if(state)estimateSearch()
  }
  async function loadSelection(){
   const seq=++generation;
   const p=await api('static_profiles',{revision:rev,mode:'demo'});
   if(!alive(seq))return;
   p.targets.push({metric:'branch_mA',id:'R4',min:1.5});
   p.targets.push({metric:'margin_mA',net:'3V3',min:0});
   if(!loadDraft(p,true))return;
   toggle(false);renderConfig(defaultConfig('R4'));openSearch(true);await runSearch(readSelect(),null,true)
  }
  async function runSearch(cfg,packet=null,auto=false){
   const seq=++generation,q=packet||{revision:rev,cases:copy(cases),targets:copy(targets)};
   searchTicket=seq;
   el('status').className='mxMessage';el('status').textContent='正在逐组求解标称值和容差点…';
   if(!packet){RCMatrix.dispose(result);result.replaceChildren();selectionOut.replaceChildren()}
   try{
    const r=await api('static_select',{revision:rev,cases:q.cases,targets:q.targets,search:cfg});
    if(!alive(seq))return;
    if(packet){
     if(!auto){preservePrior=false;el('prior').hidden=true}
     cases=copy(r.request.cases);targets=copy(r.request.targets);showCases();showTargets();local();
     renderConfig(r.search);openSearch(true);RCMatrix.dispose(result);result.replaceChildren()
    }
    saveConfig(r.search);
    el('status').textContent='已核对 '+r.summary.candidates+' 个标准值、'+r.summary.total+' 个工作点。'+(dirtyDraft?'当前编辑区另有修改，结果仅对已保存工况有效。':'');
    RCMatrix.render(selectionOut,r,{
     meter:typeof RCMeter==='undefined'?null:openMeter,
     pin,compare:proof=>run(null,false,null,proof),
     resetComparison:()=>{
      if(compareTicket!==generation)return;
      generation++;RCMatrix.dispose(result);result.replaceChildren();el('run').disabled=cases.length<2;
      el('status').className='mxMessage';el('status').textContent='已切换阻值或偏差点，点“对照原工况复算”可查看该点的副本。'
     },
     html:invoke(x=>RCMatrix.portable(x,$('projectName').textContent))
    });
    meterLink(r,auto);
    if(!auto)selectionOut.scrollIntoView({block:'start'})
   }catch(e){if(alive(seq))showError(e)}
   finally{if(searchTicket===seq)searchTicket=null;if(alive(seq))el('run').disabled=cases.length<2}
  }
  el('choose').onclick=()=>{openSearch(selector.hidden);if(!selector.hidden)selector.scrollIntoView({block:'nearest'})};
  let oldConfig=null;try{oldConfig=JSON.parse(localStorage.getItem(storage+'.search'))}catch{}
  renderConfig(oldConfig);
  async function run(chosen=null,auto=false,packet=null,proof=null){
   const seq=++generation;
   const input=packet||{revision:rev,cases:copy(cases),targets:copy(targets)};
   if(proof){input.selection=proof;compareTicket=seq;RCMatrix.dispose(result);result.replaceChildren()}
   if(chosen)input.trial={batch:chosen.batch,name:chosen.name,finding:chosen.finding};
   el('status').className='mxMessage';el('status').textContent=chosen||proof?'正在对每个工况应用同一项改动…':'正在逐组审查并求解工作点…';
   el('run').disabled=true;
   try{
    let r=await api('static_matrix',{...input,drawings:true});
    if(!alive(seq))return;
    if(auto&&!packet&&r.choices.length===1){
     const {batch,name,finding}=r.choices[0];
     r=await api('static_matrix',{...input,trial:{batch,name,finding},drawings:true});
     if(!alive(seq))return
    }
    if(packet){
     if(!auto){preservePrior=false;el('prior').hidden=true}
     cases=copy(input.cases);targets=copy(input.targets);showCases();showTargets();local();selectionOut.replaceChildren();estimateSearch()
    }
    el('status').textContent='已按清单复算 '+r.cases.length+' 组。'+(dirtyDraft?'当前编辑区另有修改，未保存到这些副本。':'');
    RCMatrix.render(result,r,{
     meter:typeof RCMeter==='undefined'?null:openMeter,
     load,focus,pin,trial:invoke(x=>run(x)),html:invoke(x=>RCMatrix.portable(x,$('projectName').textContent))
    });
    meterLink(r,auto);
    if(!auto)result.scrollIntoView({block:'start'})
   }catch(e){
    if(alive(seq)){
     showError(e);
     if(auto&&packet&&(input.trial||input.selection))el('status').append(' 可点“运行全部工况”仅复算原工况，再选择新的改动。')
    }
   }
   finally{if(alive(seq))el('run').disabled=cases.length<2}
  }
  el('edit').onclick=()=>toggle(el('editor').hidden);
  el('add').onclick=invoke(()=>{
   const q=get();
   if(!q.ground||!q.sources.length||q.sources.some(s=>!s.net||s.volts==null))throw Error('请先确认参考地、边界网络和电压。');
   const name=el('name').value.trim()||'工况 '+(cases.length+1);
   if(cases.some(c=>c.name.trim()===name))throw Error('请填写不同的工况名。');
   cases.push({name,scenario:copy(q),notes:[]});el('name').value='';showCases();invalidate()
  });
  el('add-target').onclick=()=>{targets.push({metric:'node_V',net:get().sources[0]?.net||d.nets[0]});showTargets();invalidate()};
  el('clear').onclick=()=>{if(confirm('清空工况副本和读数要求？不会修改单个场景或原图。')){cases=[];targets=[];showCases();showTargets();invalidate('已清空工况清单。')}};
  el('sweep').onclick=invoke(buildSweep);el('modes').onclick=invoke(()=>generate('modes'));
  if(el('protection'))el('protection').onclick=invoke(buildProtection);
  if(el('demo'))el('demo').onclick=invoke(()=>generate('demo'));
  el('network').onclick=runNetwork;
  if(el('network-demo'))el('network-demo').onclick=invoke(()=>generate('network'));
  if(el('reg-demo'))el('reg-demo').onclick=invoke(()=>generate('regulation'));
  el('run').onclick=()=>run();
  if(hasReg)el('reg').onclick=()=>runReg();
  el('import').onclick=()=>el('file').click();
  el('file').onchange=invoke(async()=>{
   const file=el('file').files[0];el('file').value='';if(!file)return;
   if(file.size>64*1024*1024)throw Error('记录大于 64 MB，请分批导入。');
   const seq=generation;
   const data=JSON.parse((await file.text()).replace(/^\ufeff/,''));
   if(!alive(seq))return;
   const search=data?.format==='rc-lab-static-selection-v1';
   if((!search&&data?.format!=='rc-lab-static-matrix-v1')||data.revision!==rev)throw Error('请导入同一图纸版本的工况或选值 JSON 记录。');
   const p=search?data.request:RCMatrix.replay(data);
   if(!p||p.revision!==rev||!Array.isArray(p.cases)||!Array.isArray(p.targets))throw Error('记录的图纸版本、工况或读数要求不完整。');
   if(cases.length&&!confirm('替换工况清单并重新计算？只读取原工况和要求，不采用文件中的读数。'))return;
   if(search)await runSearch(p.search,p);else await run(null,false,p)
  });
  showCases();showTargets();toggle(open);
  if(study&&networkStart){
   // A power check uses the original case list without running a resistor search or trial.
   networkStart=false;
   if(original.search)renderConfig(original.search);
   el('status').textContent='已载入原工况，多路供电未叠加试算或选值。';
   runNetwork(true)
  }
  else if(study){
   if(original.search){
    renderConfig(original.search);openSearch(true);runSearch(original.search,copy(original),true)
   }else run(null,true,copy(original))
  }
  else if(network&&!restored)invoke(()=>generate('network',{},true))();
  else if(network&&cases.length>=2)run(null,true);
  else if(regulation&&!restored)invoke(()=>generate('regulation',{},true))();
  else if(regulation&&cases.length>=2)run(null,true);
  else if(selectExample&&!restored)invoke(loadSelection)();
  else if(selectExample&&cases.length>=2){openSearch(true);runSearch(readSelect(),null,true)}
  else if(protect&&!restored)invoke(()=>generate('protection',probeDefaults(),true))();
  else if(protect&&cases.length>=2)run();
  else if(example&&!restored)invoke(()=>generate('demo',{},true))();
  else if(example&&cases.length>=2)run(null,true);
  return {
   changed(loaded=false){
    dirtyDraft=!loaded;el('sweeper').hidden=true;
    if(cases.length)el('status').textContent=loaded?'已载入单个场景。工况清单和对比结果保持不变。':'当前设置已修改。清单和结果仍对应已保存的工况副本。'
   },
   dispose(){generation++;RCMatrix.dispose(result)}
  }
 }
 return {mount}
})();
