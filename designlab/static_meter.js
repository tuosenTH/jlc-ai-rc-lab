'use strict';
// Each dialog takes an immutable snapshot. No readings are persisted without an explicit export.
const RCMeter=(()=>{
 const copy=x=>structuredClone(x);
 const fmt=x=>x==null?'—':num(x,8);
 const short=n=>String(n||'').replace(/^s_[0-9a-f]{24,}:/i,'');
 function matrix(r){
  if(r.format==='rc-lab-static-selection-v1'){
   const {revision,cases,targets}=r.request;
   return {revision,cases,targets}
  }
  return {...RCMatrix.replay(r),...(r.trial?{trial:r.trial}:{}),...(r.selection?{selection:r.selection}:{})}
 }
 function open(d,context,initialSide='before',initialCase=null){
  const input=copy(context),single=!!input.scenario,hasAfter=!!(input.matrix?.trial||input.matrix?.selection);
  const box=document.createElement('dialog');
  box.className='meterDialog';box.setAttribute('aria-labelledby','dcMeterHeading');
  let data=null,drawing=null,seq=0,edited=false,hasResult=false,working=false,side=input.models?'network':input.regulation?'ldo':single?'single':hasAfter&&initialSide==='after'?'after':'before',custom=false;
  const sources=[...new Set((single?[input.scenario]:input.matrix.cases.map(c=>c.scenario)).flatMap(q=>q.sources.map(s=>s.net)))];
  const resistance=d.items.filter(x=>x.kind==='R'&&x.nets[0]!==x.nets[1]);
  const nets=d.nets.map(n=>[n,n]),origin=input.scan?input.scan.points+' 个扫描点':single?'单个场景':input.matrix.cases.length+' 个工况';
  const $m=s=>box.querySelector('[data-meter-'+s+']');
  box.innerHTML=`<div class="meterHead"><div><small>RC LAB　/　直流工作点　·　${esc(origin)}</small>
   <h2 id="dcMeterHeading">测点与实测对照</h2></div><button data-meter-close>关闭</button></div>
   <div class="meterBody">
   <div class="meterTop"><label>对照版本<select data-meter-side ${hasAfter?'':'disabled'}>${input.models?'<option value="network">多路供电</option>':input.regulation?'<option value="ldo">压差模型</option>':single?'<option value="single">当前场景</option>':
    '<option value="before">原工况</option>'+(hasAfter?'<option value="after">试算副本</option>':'')}</select></label>
    <button data-meter-adjust aria-expanded="false">选择测点</button><button data-meter-template>下载空白 CSV</button>
    <button data-meter-import>导入读数</button><input data-meter-file type="file" hidden accept=".csv,.json,text/csv,application/json"></div>
   <div data-meter-hint class="hint"></div>
   <div data-meter-config class="meterConfig" hidden>
    <div class="line"><h3>测点清单</h3><button data-meter-default class="plain">恢复推荐测点</button></div>
    <div data-meter-probes></div>
    <div class="row"><button data-meter-add>＋ 增加测点</button><button class="primary" data-meter-apply>按清单重新生成</button><button data-meter-cancel>取消</button></div>
   </div>
   <div data-meter-info></div>
   <div data-meter-inputs class="meterInputs">
    <label>读数来源<select data-meter-origin><option value="blank">尚无读数</option><option value="bench">实物记录</option><option value="exercise">软件演练</option></select></label>
    <label>来源说明（实物必填）<input data-meter-source maxlength="180" placeholder="仪器、记录编号或采集条件"></label>
    <button data-meter-calc class="primary">核对读数</button>
   </div>
   ${input.models?`<div class="pnLoopInput" data-meter-loop-setting hidden>
     <label>三项电压互校 · 绝对限值<input data-meter-loop-limit maxlength="80" placeholder="例 5 mV，留空只列差值"></label>
     <small>输入对地 − 输出对地 − 端间直读。无单位时按 V，三项都录入后点“核对读数”。</small>
    </div>`:''}
   <div data-meter-error role="alert" hidden></div>
   <div data-meter-progress role="status" aria-live="polite"></div>
   <div data-meter-summary></div>
   <div class="pnMeterCase" data-meter-case-filter hidden>
    <label>查看工况<select data-meter-case-select></select></label>
    <small>按工况查看互校和测点。上方统计、核对和文件导出始终包含全部工况。</small>
   </div>
   <div data-meter-loops></div>
   <div data-meter-filter class="meterFilter">
    <input aria-label="筛选工况与测点" data-meter-find type="search" placeholder="搜索工况、位号或网络">
    <select aria-label="筛选测点判读" data-meter-result-select><option value="all">全部测点</option>
     <option value="outside">偏差超限</option><option value="pending">尚未填写</option><option value="no_model">无仿真值</option>
     <option value="unrated">需设容差</option><option value="inside">偏差在限内</option></select>
   </div>
   <div data-meter-table></div>
   <div data-meter-foot></div>
   </div><div class="meterActions"><span data-meter-state>正在准备测点…</span><div class="row"><button data-meter-raw>保存回填表</button>
    <button data-meter-results>导出对照 CSV</button><button data-meter-json>导出完整记录</button></div></div>`;
  $m('side').value=side;
  document.body.append(box);
  box.showModal();
  const hasEntries=()=>all('[data-value]',box).some(node=>node.value.trim());
  const mayReplace=()=>!edited||!hasEntries()||confirm('当前读数尚未导出完整记录。继续将替换这些输入，确认继续？');
  function close(){if(mayReplace())box.close()}
  box.oncancel=e=>{e.preventDefault();close()};
  function protect(e){if(edited&&hasEntries()){e.preventDefault();e.returnValue=''}}
  window.addEventListener('beforeunload',protect);
  box.onclose=()=>{seq++;window.removeEventListener('beforeunload',protect);box.remove()};
  $m('close').onclick=close;
  function error(text){
   const e=$m('error');e.hidden=!text;e.className='critical';e.textContent=text||'';
   if(text)e.scrollIntoView({block:'nearest'})
  }
  function enable(){
   if($m('loop-limit'))$m('loop-limit').disabled=working;
   if($m('loop-download'))$m('loop-download').disabled=working||!hasResult;
   for(const n of ['template','adjust','import','calc','default','apply','add','side'])$m(n).disabled=working||!data||n==='side'&&!hasAfter||n==='add'&&custom?.length>=16;
   for(const n of ['raw','results','json'])$m(n).disabled=working||!data||!hasResult;
   for(const el of all('[data-meter-inputs] input,[data-meter-inputs] select,[data-meter-table] input,[data-meter-config] select',box))el.disabled=working
  }
  function stale(){
   if(!data)return;
   if(hasResult){
    hasResult=false;$m('summary').replaceChildren();$m('loops').replaceChildren();
    for(const cell of all('[data-reading-out]',box))cell.textContent='待核对';
    $m('result-select').value='all';$m('result-select').disabled=true;filter()
   }
   edited=true;error('');$m('progress').textContent='';
   $m('state').textContent='录入已变化，请重新核对。';enable()
  }
  function matchesCase(row){
   const id=$m('case-select').value;
   return id===''||row.case_index===Number(id)
  }
  function filter(){
   if(!data)return;
   const word=$m('find').value.trim().toUpperCase(),mode=$m('result-select').value;
   let shown=0;
   for(const tr of all('[data-reading-id]',box)){
    const r=data.rows[+tr.dataset.idx],pending=!tr.querySelector('[data-value="reading"]').value.trim();
    tr.hidden=!(matchesCase(r)&&[r.case,r.label,r.a,r.b,r.contact_a?.label,r.contact_b?.label,...r.pads_a,...r.pads_b].join(' ').toUpperCase().includes(word)&&
     (mode==='all'||mode==='pending'&&pending||mode==='no_model'&&r.model==null||mode==='unrated'&&
       ['absolute_needed','unrated'].includes(r.verdict)||mode===r.verdict));
    if(!tr.hidden)shown++
   }
   $m('foot').textContent='显示 '+shown+' / '+data.rows.length+' 个测点。筛选只改变显示，核对和导出保留全部行。'
  }
  function records(){
   return all('[data-reading-id]',box).map(tr=>({id:tr.dataset.readingId,
    ...Object.fromEntries(all('[data-value]',tr).map(el=>[el.dataset.value,el.value]))}))
  }
  function inputs(row,index){
   const cell=(name,label,hint,len=80)=>`<input data-value="${name}" autocomplete="off" spellcheck="false" maxlength="${len}"
     aria-label="${esc((index+1)+' '+row.case+' '+row.label+' '+label)}" placeholder="${esc(hint)}" value="${esc(row.raw[name])}">`;
   const mark=`<strong class="meterMark meter-${row.verdict}">${esc(row.status)}</strong>`;
   const position=(n,p)=>esc(short(n))+(p.length?' <b>'+esc(p.join('、'))+'</b>':'');
   const pairs=[row.contact_a,row.contact_b].filter(Boolean);
   const pins=pairs.map(x=>x.label).join(' → ');
   const placed=pairs.some(p=>drawing?.terminals.some(c=>p.id===c.id&&p.index===c.index));
   return `<tr data-reading-id="${esc(row.id)}" data-idx="${index}">
    <td data-caption="工况"><strong>${esc(row.case)}</strong><small>${esc(row.side_label)} · ${index+1}</small></td>
    <td data-caption="测点" title="${esc(row.a+' → '+row.b)}"><b>${esc(row.label)} / ${esc(row.unit)}</b>
     <small>${position(row.a,row.pads_a)} → ${position(row.b,row.pads_b)}</small>
     ${placed?'<button class="plain" data-probe-map="'+index+'">图上定位　'+esc(pins)+'</button>':'<small>'+esc(pins?pins+' · 无图纸坐标':'原图脚号待核')+'</small>'}
     ${row.reason?details(row.model==null?'读数缺失原因':'适用范围',esc(row.reason)):''}</td>
    <td data-caption="仿真值"><b>${fmt(row.model)}</b><small>${esc(row.unit)}</small></td>
    <td data-caption="录入值">${cell('reading','录入值',row.unit)}${cell('note','备注','备注',200)}</td>
    <td data-caption="容差">${cell('absolute','绝对容差','绝对 / '+row.unit)}${cell('relative','相对容差','相对 / %')}</td>
    <td data-reading-out data-caption="差值与判读">${mark}${row.delta==null?'':`<small>差 ${fmt(row.delta)} ${esc(row.unit)}<br>相对 ${row.percent==null?'—':fmt(row.percent)+'%'}${row.allowed==null?'':'<br>允许 ±'+fmt(row.allowed)+' '+esc(row.unit)}</small>`}</td>
    </tr>`
  }
  function loopPanel(r,opened=null){
   const loops=r.loops;
   if(!loops)return;
   $m('loop-setting').hidden=!loops.rows.length;
   $m('loop-limit').value=loops.tolerance;
   const selected=loops.rows.filter(matchesCase);
   $m('loops').replaceChildren();
   if(!selected.length)return;
   const done=selected.filter(x=>x.residual_V!=null).length;
   const count=verdict=>selected.filter(x=>x.verdict===verdict).length;
   const text='三项电压互校　已填齐 '+done+' / '+selected.length+'　超限 '+count('outside')+'　缺测点 '+count('missing');
   const volts=x=>x==null?'—':num(x,8)+' V';
   const rows=selected.map(x=>{
    const missing=x.missing.map(([a,b])=>short(a)+' − '+short(b)).join('、');
    const end=`<b class="meter-${x.verdict}">${esc(x.status)}</b>${missing?'<br>'+esc(missing):''}`;
    return [esc(x.case),esc(x.ref),...x.terms.map(t=>volts(t.volts)),x.residual_V==null?'—':num(x.residual_V*1000,8)+' mV',end]
   });
   $m('loops').innerHTML=details(text,note(loops.scope)+
    `<button data-meter-loop-download>导出互校 CSV</button>`+
    table(['工况','位号','输入对地','输出对地','端间直读','差值','互校结果'],rows),opened??(done>0));
   $m('loop-download').onclick=()=>csv('loop_csv','-电压互校')
  }
  function paint(r,keepFilter=false){
   const choice=$m('case-select');
   if(!data&&r.side==='network'&&r.cases.length>1){
    choice.innerHTML='<option value="">全部工况</option>'+r.cases.map((c,i)=>
     `<option value="${i}">${esc(c.name)}${c.solved?'':' · 停算'}</option>`).join('');
    if(Number.isInteger(initialCase)&&r.cases[initialCase])choice.value=String(initialCase);
    $m('case-filter').hidden=false
   }
   data=r;side=r.side;
   loopPanel(r);
   $m('side').value=side;$m('origin').value=r.origin;$m('source').value=r.source;
   $m('hint').textContent=r.probes.length+' 项 × '+r.cases.length+' 个工况　'+r.sheet+'　'+(r.change?.label||'');
   if(single&&!input.scan&&['ldo','network'].includes(r.side)){
    const supplies=r.cases[0].sources.filter(s=>!s.owner&&s.role!=='signal');
    $m('hint').textContent+='　'+supplies.map(s=>short(s.net)+' '+num(s.volts,9)+' V').join('、')
   }
   $m('info').innerHTML=`<p>电压为正端减负端，电流沿箭头方向为正。可填 3280 mV 或 450 µA，留空表示未测。导入有读数的 CSV 前请先选择来源。</p>
    ${r.side==='network'?note('当前按'+r.change.label+'重算。停算工况的仿真值留空，可记录读数。更换模型清单后需重新下载空表。','problem'):''}
    ${r.side==='ldo'?note('当前按'+r.change.label+'重算。手册范围外和未接通的工况没有参考值。','problem'):''}
    ${r.side==='after'?note('当前对照试算副本。'+r.change.label+'。核对实物是否也做了相同改动，测点位号取自原图。','problem'):''}
    ${r.rows.some(x=>x.partial)?note('部分工作点含未建模支路或待核条件，边界电流仅覆盖已建模支路。','problem'):''}
    ${details('填写与判读说明',note(r.scope)+'<p>只填写模板最后四列，允许调整行序或删去未测的行。锁定列用于匹配图纸、工况和端点。'
     +'读数仅在本机对照。离开前请导出完整记录，再次导入会按当前图纸重新计算。原工况和试算副本使用不同编号。</p>')}
    ${r.cases.some(c=>!c.solved)?note('有 '+r.cases.filter(c=>!c.solved).length+' 个工况未求解，保留录入位置和原因。','problem'):''}`;
   const c=r.counts;
   $m('summary').innerHTML=`<div class="meterCounts"><span class="meterOrigin ${r.origin}">${esc(r.origin_label)}</span>
    <span>已填 <b>${c.filled} / ${c.total}</b></span><span>偏差在限内 <b>${c.inside}</b></span>
    <span class="${c.outside?'meter-outside':''}">超限 <b>${c.outside}</b></span><span>需设容差 <b>${c.unrated+c.absolute_needed}</b></span>
    <span>无仿真值 <b>${c.no_model}</b></span></div>${c.omitted?note('回填表缺少 '+c.omitted+' 行，按未填保留。','problem'):''}`;
   $m('table').innerHTML=`<div class="meterGrid"><table><thead><tr><th>工况</th><th>测点与方向</th><th>仿真值</th><th>录入值和备注</th><th>绝对与相对容差</th><th>差值与判读</th></tr></thead>
    <tbody>${r.rows.map(inputs).join('')}</tbody></table></div>`;
   $m('table').oninput=stale;
   $m('table').onclick=e=>{
    const trigger=e.target.closest('[data-probe-map]');
    if(!trigger||working)return;
    try{RCProbeMap.open(drawing,data,data.rows[+trigger.dataset.probeMap])}
    catch(e){error('原理图定位未完成。'+e.message)}
   };
   if(!keepFilter){$m('find').value='';$m('result-select').value='all'}
   $m('result-select').disabled=false;
   $m('state').textContent=r.origin==='blank'?'空白测点表 · 未录入读数':r.origin_label+' · 未写入原图或项目库';
   hasResult=true;config(false);filter()
  }
  function config(opened){
   $m('config').hidden=!opened;$m('adjust').setAttribute('aria-expanded',String(opened));
   if(opened){custom=copy(data.probes);drawProbes()}
  }
  function drawProbes(){
   const kindOptions=[['voltage','端间电压'],['rail','边界电流'],...(resistance.length?[['resistor','电阻支路电流']]:[])];
   const select=(items,field,value,index,label)=>`<select aria-label="第 ${index+1} 项${label}" data-property="${field}">${items.map(([id,title])=>`<option value="${esc(id)}" ${id===value?'selected':''}>${esc(title)}</option>`).join('')}</select>`;
   $m('probes').innerHTML=custom.map((p,i)=>`<div class="meterProbe" data-probe="${i}">${select(kindOptions,'kind',p.kind,i,'测量类型')}
    <div>${p.kind==='voltage'?select(nets,'a',p.a,i,'正端')+'<span>→</span>'+select(nets,'b',p.b,i,'负端'):
      p.kind==='rail'?select(sources.map(n=>[n,'边界源 → '+n]),'net',p.net,i,'边界源'):
      select(resistance.map(r=>[r.id,r.ref+'　'+r.nets.join(' → ')]),'id',p.id,i,'电阻')}</div>
      <button class="plain" data-remove-probe aria-label="移除第 ${i+1} 个测点">移除</button></div>`).join('');
   for(const el of all('[data-probe]',box)){
    const i=+el.dataset.probe;
    for(const field of all('[data-property]',el))field.onchange=()=>{
     const k=field.dataset.property;
     if(k==='kind'){custom[i]=preset(field.value);drawProbes()}else custom[i][k]=field.value
    };
    el.querySelector('[data-remove-probe]').onclick=()=>{custom.splice(i,1);drawProbes()}
   }
   $m('add').disabled=custom.length>=16
  }
  function preset(kind){
   const ground=data?.cases[0]?.ground||d.ground||d.nets[0];
   return kind==='rail'?{kind,net:sources[0]}:kind==='resistor'?{kind,id:resistance[0]?.id}:
    {kind,a:d.nets.find(n=>n!==ground&&!custom.some(p=>p.kind==='voltage'&&p.a===n&&p.b===ground))||sources[0],b:ground}
  }
  async function send(q,reason,keep=false){
   if(working)return;
   const ticket=++seq,valid=()=>ticket===seq&&box.isConnected;
   working=true;enable();error('');$m('progress').textContent='按当前图纸重新计算，核对测点与单位…';
   try{
    const locate=!drawing||!keep;
    const loop=side==='network'?{loop_tolerance:$m('loop-limit').value}:{};
    const r=await api('static_meter',{...input,side,...loop,...q,locate});
    if(!valid())return;
    if(locate){drawing=r.drawing;delete r.drawing}
    paint(r,keep);edited=!!(r.counts.filled||r.rows.some(x=>Object.values(x.raw).some(Boolean)));
    $m('progress').textContent=reason;
    if(!keep)box.querySelector('.meterBody').scrollTop=0;
   }catch(e){if(valid()){$m('side').value=side;$m('progress').textContent='';error(e.message)}}
   finally{if(valid()){working=false;enable();if(custom&&custom.length>=16)$m('add').disabled=true}}
  }
  $m('origin').onchange=$m('source').oninput=stale;
  if($m('loop-limit'))$m('loop-limit').oninput=stale;
  $m('find').oninput=$m('result-select').onchange=filter;
  $m('case-select').onchange=()=>{
   if(hasResult)loopPanel(data,$m('loops').querySelector('details')?.open);
   filter()
  };
  $m('side').onchange=()=>{if(mayReplace())send({side:$m('side').value},'已切换对照版本。');else $m('side').value=side};
  $m('adjust').onclick=()=>config($m('config').hidden);
  $m('cancel').onclick=()=>config(false);
  $m('apply').onclick=()=>{if(mayReplace())send({probes:custom},'已重新生成测点清单。')};
  $m('default').onclick=()=>{if(mayReplace())send({},'已恢复推荐测点。')};
  $m('add').onclick=()=>{if(custom.length<16){custom.push(preset('voltage'));drawProbes()}};
  $m('calc').onclick=()=>send({probes:data.probes,sheet:data.sheet,records:records(),origin:$m('origin').value,source:$m('source').value},'已按全部行核对读数。',true);
  const name=()=>data.sheet.slice(0,15)+'-'+data.side;
  const csv=(key,suffix)=>download(name()+suffix+'.csv',data[key],'text/csv;charset=utf-8');
  $m('template').onclick=()=>csv('template_csv','-空白测点');
  $m('raw').onclick=()=>csv('readings_csv','-回填表');
  $m('results').onclick=()=>csv('report_csv','-对照结果');
  $m('json').onclick=()=>{
   const {template_csv,report_csv,readings_csv,loop_csv,...out}=data;
   download(name()+'-对照记录.json',out);
   edited=false;$m('state').textContent='已生成完整记录，包含测点和读数来源。'
  };
  $m('import').onclick=()=>$m('file').click();
  $m('file').onchange=async()=>{
   const file=$m('file').files[0];$m('file').value='';if(!file||!mayReplace())return;
   const ticket=seq;
   try{
    const jsonFile=/\.json$/i.test(file.name);
    if(file.size>(jsonFile?8:1)*1024*1024)throw Error('请导入 1 MiB 以内的 UTF-8 CSV 或 8 MiB 以内的完整记录 JSON。');
    const text=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer());
    if(!box.isConnected||ticket!==seq||working)return;
    if(jsonFile){
     const r=JSON.parse(text.replace(/^\ufeff/,''));
     if(r.format!=='rc-lab-dc-readings-v1'||r.revision!==d.revision||!Array.isArray(r.probes)||!Array.isArray(r.rows)||
        typeof r.sheet!=='string'||r.side!==side)throw Error('请使用当前图纸、同一工况版本的测点记录。');
     const expected=r.probes.length*(input.scan?.points??(single?1:input.matrix.cases.length));
     if(r.rows.length!==expected||r.rows.some(x=>!x||typeof x.id!=='string'||
      !['reading','absolute','relative','note'].every(k=>typeof x.raw?.[k]==='string')))throw Error('完整记录缺少测点行或原始输入，请核对文件。');
     const rows=r.rows.map(x=>({id:x.id,reading:x.raw.reading,absolute:x.raw.absolute,relative:x.raw.relative,note:x.raw.note}));
     await send({sheet:r.sheet,probes:r.probes,records:rows,origin:r.origin,source:r.source,
      ...(side==='network'?{loop_tolerance:r.loops?.tolerance??''}:{})},'已读取文件标注的来源和原始输入，所有仿真值和判读均已重新生成。')
    }else{
     await send({sheet:data.sheet,probes:data.probes,csv:text,origin:$m('origin').value,source:$m('source').value},'已按清单编号和测点编号匹配回填表。')
    }
   }catch(e){error(e.message||'请检查文件编码和表格内容。')}
  };
  send({},'已建立空白表，仿真值仅供对照。');
 }
 return {open,matrix}
})();

// A locator operates only on the parsed schematic. No board positions or modified traces are inferred.
const RCProbeMap=(()=>{
 const pageKey=p=>JSON.stringify(p.instance||[p.pageId||'']);
 const same=(a,b)=>a?.id===b?.id&&a?.index===b?.index;
 const svgNS='http://www.w3.org/2000/svg';
 function open(drawing,report,row){
  if(!drawing?.parts?.length)throw Error('此图纸没有可用的引脚坐标。');
  const byId=new Map(drawing.parts.map(p=>[p.id,p]));
  const probe=report.probes[row.probe_index],rail=probe.kind==='rail',voltage=probe.kind==='voltage';
  const terminal=(net,preferred,index)=>{
   const list=drawing.terminals.filter(c=>c.net===net&&byId.get(c.id)?.nets[c.index]===net&&
      (probe.kind!=='resistor'||probe.id===c.id));
   const picked=list.find(c=>same(c,preferred))||null;
   return {index,net,list,picked,sign:rail?'I':voltage?index?'−':'+':index?'B':'A',color:index?'#62ddff':'#ffba69'}
  };
  const endpoints=[...(rail?[]:[terminal(row.a,row.contact_a,0)]),terminal(row.b,row.contact_b,1)];
  const any=endpoints.find(e=>e.picked);
  if(!any)throw Error('此测点的图脚缺少可核对的坐标，可按表中网络和图脚继续查找。');
  const sheetOf=c=>pageKey(byId.get(c.id));
  const pageOrder=[...new Set(drawing.parts.map(pageKey))];
  const pageName=c=>{
   const name=drawing.editorPageNames?.[byId.get(c.id).pageId];
   return name|| (pageOrder.length>1?'图页 '+(pageOrder.indexOf(sheetOf(c))+1)+' / '+pageOrder.length:drawing.sheet)
  };
  const title=c=>c.label+(c.testpoint?' · 测试点':'')+'　'+pageName(c);
  const panel=document.createElement('dialog');panel.className='meterMap';panel.setAttribute('aria-labelledby','meterMapTitle');
  const tone=report.change?'试算条件为“'+report.change.label+'”。图中仅显示原图同网位置，改线后的器件脚位不作推断。':
     '位置来自原理图网络和引脚，装配及板上位置需另行核对。';
  const mode=rail?'仅标出边界网络，电流正向为边界源向网络供电。':voltage?'电压按橙色正端减蓝色负端计算。':'支路电流正向为橙色 A 端到蓝色 B 端。';
  panel.innerHTML=`<div class="meterHead"><div><small>原理图定位　/　${esc(row.case)} · ${esc(row.side_label)}</small>
   <h2 id="meterMapTitle">${esc(row.label)}　${row.model==null?'无仿真值':esc(num(row.model,8))+' '+esc(row.unit)}</h2></div><button data-map-close>返回测点表</button></div>
   <div class="mapBody"><div class="mapPins">${endpoints.map(e=>`<label><b><span class="pin-${e.index}">${e.sign}</span> ${esc(e.net)}</b>
    <select data-map-end="${e.index}" ${!e.list.length?'disabled':''}><option value="" ${e.picked?'':'selected'} disabled>缺少对应图脚坐标</option>
     ${e.list.map((c,k)=>`<option value="${k}" ${same(c,e.picked)?'selected':''}>${esc(title(c))}</option>`).join('')}</select></label>`).join('')}</div>
    <div class="mapTools"><div class="row">${endpoints.map(e=>`<button data-map-focus="${e.index}">定位 ${e.sign}</button>`).join('')}
    <button data-map-both ${rail?'hidden':''}>同看两端</button><button data-map-fit>整页</button>
    <button data-map-minus aria-label="缩小原理图">−</button><button data-map-plus aria-label="放大原理图">＋</button></div>
    <span role="status" data-map-status></span></div>
    <svg class="meterCanvas" tabindex="0"></svg>
    <div class="mapNotes">${esc(mode+tone)} 可拖动、按方向键平移或用加减号缩放。切换同网图脚仅改变定位视图。</div>
   </div>`;
  const get=name=>panel.querySelector('[data-map-'+name+']'),svg=panel.querySelector('svg');
  let active=any,current='',bounds=[],view=[],drag=null,observer=null;
  document.body.append(panel);panel.showModal();
  get('close').onclick=()=>panel.close();
  panel.onclose=()=>{observer?.disconnect();panel.remove()};
  const pos=e=>{const p=byId.get(e.picked.id),xy=p.pins[e.picked.index];return [xy[0],-xy[1]]};
  const onPage=()=>endpoints.filter(e=>e.picked&&sheetOf(e.picked)===current);
  const together=()=>endpoints.length===2&&endpoints.every(e=>e.picked)&&sheetOf(endpoints[0].picked)===sheetOf(endpoints[1].picked);
  function marks(){
   svg.querySelector('[data-map-markers]')?.remove();
   const scale=svg.getScreenCTM()?.a;if(!scale)return;
   function make(tag,parent,attrs,text){
    const node=document.createElementNS(svgNS,tag);
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,String(v));
    if(text)node.textContent=text;
    parent.append(node);return node
   }
   const layer=make('g',svg,{'data-map-markers':'','pointer-events':'none'});
   for(const e of onPage()){
    const [x,y]=pos(e),key=e.picked.label;
    const body=make('g',layer,{transform:'translate('+x+' '+y+') scale('+(1/scale)+')',
        'data-map-anchor':key,'data-map-net':e.net,'data-map-index':e.index});
    const dx=e.index?-27:27,dy=e.index?27:-27;
    make('circle',body,{cx:0,cy:0,r:8,fill:'#172225',stroke:e.color,'stroke-width':2.6});
    make('circle',body,{cx:0,cy:0,r:3,fill:e.color});
    make('line',body,{x1:dx*.24,y1:dy*.24,x2:dx,y2:dy,stroke:e.color,'stroke-width':2});
    make('circle',body,{cx:dx,cy:dy,r:11,fill:e.color,stroke:'#0c2026','stroke-width':1.5});
    make('text',body,{x:dx,y:dy+5,'text-anchor':'middle','font-size':15,'font-family':'Arial','font-weight':700,fill:'#102733'},e.sign);
    make('title',body,{},key+' · '+e.net)
   }
  }
  function set(q){view=q;svg.setAttribute('viewBox',q.join(' '));marks()}
  function draw(e,allPins=false){
   if(!e?.picked)return;
   active=e;
   const which=sheetOf(e.picked);
   if(which!==current){
    current=which;
    const parts=drawing.parts.filter(p=>pageKey(p)===which),wires=drawing.wires.filter(w=>pageKey(w)===which);
    const page={...drawing,parts,wires,sheet:pageName(e.picked)};
    if(parts.length!==drawing.parts.length)page.editorDrawing=null;
    bounds=rcRenderSheet(svg,page).box;
    const pattern=svg.querySelector('pattern#sheetDots');
    if(pattern){
     pattern.id='meterMapGrid';svg.querySelector('[data-layer=grid]').setAttribute('fill','url(#meterMapGrid)')
    }
    for(const n of all('[data-net-id]',svg)){
     const pin=endpoints.find(x=>x.net===n.dataset.netId);
     if(pin){n.setAttribute('stroke',pin.color);n.setAttribute('stroke-width',2.5);n.dataset.mapWire=pin.index}
    }
   }
   const show=allPins&&together()?onPage():[e];
   const xs=show.map(x=>pos(x)[0]),ys=show.map(x=>pos(x)[1]),minX=Math.min(...xs),minY=Math.min(...ys);
   const w=Math.max(...xs)-minX,h=Math.max(...ys)-minY;
   const ratio=svg.clientWidth/Math.max(svg.clientHeight,1);
   const width=Math.max(230,w+145,(h+135)*Math.max(.25,ratio)),height=width/Math.max(.25,ratio);
   set([minX+(w-width)/2,minY+(h-height)/2,width,height]);
   get('both').disabled=!together();
   const multi=endpoints.every(v=>v.picked)&&!rail&&!together();
   get('status').textContent=(multi?'两端分属不同图页，请分别定位。 ':'')+pageName(e.picked)+'　'+onPage().map(p=>p.sign+' '+p.picked.label).join('　');
  }
  for(const e of endpoints){
   const select=panel.querySelector('[data-map-end="'+e.index+'"]'),go=panel.querySelector('[data-map-focus="'+e.index+'"]');
   go.disabled=!e.picked;go.onclick=()=>draw(e);
   select.onchange=()=>{e.picked=e.list[+select.value];go.disabled=!e.picked;draw(e,true)}
  }
  const pan=(from,dx,dy)=>{const [x,y,w,h]=from;set([x+dx,y+dy,w,h])};
  const zoom=f=>{
   const [x,y,w,h]=view;
   if(w*f<52||w*f>Math.max(1500,bounds[2]*2)&&f>1)return;
   set([x+w*(1-f)/2,y+h*(1-f)/2,w*f,h*f])
  };
  get('minus').onclick=()=>zoom(1.25);get('plus').onclick=()=>zoom(.8);
  get('both').onclick=()=>draw(active,true);get('fit').onclick=()=>set(bounds);
  svg.onpointerdown=e=>{
   if(e.button!==0||!e.isPrimary)return;
   svg.setPointerCapture(e.pointerId);drag={x:e.clientX,y:e.clientY,id:e.pointerId,box:view,scale:svg.getScreenCTM().a}
  };
  svg.onpointermove=e=>{if(drag?.id===e.pointerId)pan(drag.box,(drag.x-e.clientX)/drag.scale,(drag.y-e.clientY)/drag.scale)};
  svg.onpointerup=svg.onpointercancel=svg.onlostpointercapture=e=>{if(drag?.id===e.pointerId)drag=null};
  svg.onkeydown=e=>{
   const [,,w,h]=view,d={ArrowLeft:[-w/7,0],ArrowRight:[w/7,0],ArrowUp:[0,-h/7],ArrowDown:[0,h/7]}[e.key];
   if(d)pan(view,...d);
   else if(e.key==='Home')set(bounds);
   else if(['=','+','-'].includes(e.key))zoom(e.key==='-'?1.25:.8);
   else return;
   e.preventDefault()
  };
  try{
   draw(any,true);
   observer=new ResizeObserver(marks);observer.observe(svg)
  }catch(err){panel.close();throw err}
 }
 return {open}
})();
