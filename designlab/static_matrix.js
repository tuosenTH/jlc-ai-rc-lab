'use strict';
// One renderer for local workbench results and self-contained, read-only reports.
const RCMatrix=(()=>{
 const h=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const fmt=v=>typeof v==='number'&&Number.isFinite(v)?String(Math.abs(v)<1e-10?0:+v.toPrecision(6)):'—';
 const delta=(a,b)=>a==null||b==null?'—':(b-a>1e-10?'+':'')+fmt(b-a);
 const status={blocked:'未求解',risk:'存在风险',partial:'待核对',checked:'所查项未越界'};
 const details=(title,body)=>`<details><summary>${h(title)}</summary>${body}</details>`;
 const pre=obj=>'<pre>'+h(typeof obj==='string'?obj:JSON.stringify(obj,null,2))+'</pre>';
 const table=(head,rows)=>`<div class="scroll"><table><thead><tr>${head.map(c=>'<th>'+h(c)+'</th>').join('')}</tr></thead><tbody>${rows.map(r=>'<tr>'+r.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('')}</tbody></table></div>`;
 const badge=kind=>`<span class="mxBadge mx-${h(kind)}">${h(status[kind]||'待核对')}</span>`;
 const sideName=k=>k==='after'?'试算副本':'原工况';
 const sideKeys=r=>r.change?['before','after']:['before'];
 const extremes=(v,u='')=>v?`<b>${fmt(v.value)}${u}</b><small>${h(v.name)}</small>`:'—';
 const range=t=>[t.spec.min!=null?'≥ '+fmt(t.spec.min):'',t.spec.max!=null?'≤ '+fmt(t.spec.max):''].filter(Boolean).join('，')+' '+t.unit;
 const railKey=s=>JSON.stringify([s.net,s.role,s.id]);
 const stage=(p,rail)=>p?.stages.find(s=>railKey(s)===railKey(rail));
 const roles=p=>(p?.roles||[]).filter(x=>x.expect!=='auto'||x.status==='mismatch'||x.status==='review');
 const outcome=p=>p?.outcome??'blocked';
 const viewers=new WeakMap();
 function dispose(root){
  viewers.get(root)?.dispose();viewers.delete(root)
 }
 function save(name,data,mime){
  const url=URL.createObjectURL(new Blob([data],{type:mime}));
  const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),3000)
 }
 function csv(r){
  const rows=[['工况','版本','求解','风险数','读数越界数','未计入数','参考地','外部供电 / mW','边界网络','用途','端电压 / V','电流 / mA','开路电压 / V','内阻 / Ω','内阻损耗 / mW','端口功率 / mW','电流上限 / mA','电流余量 / mA','停算原因',...r.targets.map(t=>t.label+' / '+t.unit)]];
  for(const row of r.cases)for(const key of sideKeys(r)){
   const p=row[key],list=p?.stages.length?p.stages:[{}];
   for(const s of list)rows.push([row.name,sideName(key),p?.solved?'已求解':'未求解',p?.counts.risk,p?.counts.outside,p?.counts.missing,
    p?.scenario.ground,p?.input_mW,s.net,s.role,s.volts,s.mA,s.open_V,s.series_ohm,s.series_mW,s.mW,s.limit_mA,s.margin_mA,p?.blocked||row.trial_blocked||'',...(p?.checks||[]).map(x=>x.value)])
  }
  return csvRows(rows)
 }
 function csvRows(rows){
  const cell=v=>{
   const s=String(v??'').replaceAll('"','""');
   return '"'+(typeof v==='string'&&/^\s*[=+@-]/.test(s)?"'":'')+s+'"'
  };
  return '\ufeff'+rows.map(row=>row.map(cell).join(',')).join('\r\n')+'\r\n'
 }
 function replay(r){
  return {revision:r.revision,targets:r.targets.map(t=>t.spec),cases:r.cases.map(c=>({name:c.name,notes:c.notes,scenario:c.before.scenario}))}
 }
 function render(root,r,ops={}){
  dispose(root);
  if(r.format==='rc-lab-static-selection-v1')return selection(root,r,ops);
  const a=r.summary.before,b=r.summary.after,paired=!!b,sides=sideKeys(r);
  const rails=[...new Map(sides.flatMap(k=>r.summary[k].stages).map(s=>[railKey(s),s])).values()];
  let selected=rails.findIndex(s=>s.margin?.value<0);
  if(selected<0)selected=Math.max(0,rails.findIndex(s=>s.id||s.role==='power'));
  let active=Math.max(0,r.cases.findIndex(c=>r.summary.new_risks?.includes(c.name)||r.summary.lost?.includes(c.name)));
  if(!paired){
   const forward=r.cases.findIndex(c=>c.before.arrays?.some(a=>a.junctions.some(d=>d.state==='forward')));
   if(forward!==-1)active=forward
  }
  let side=paired?'after':'before';
  const stat=(title,key)=>`<div><small>${title}</small><strong>${a[key]}${b?' <span>→</span> '+b[key]:''}</strong><small> / ${a.total} 组</small></div>`;
  const riskNames=r.summary.new_risks||[],lost=r.summary.lost||[];
  const trialText=r.change?`<div class="mxNotice"><b>${h(r.change.label)}</b>　${h(r.change.basis)}</div>`:'';
  root.innerHTML=`<section class="paper mxReport">
   <div class="line"><div><h2>工况对比结果</h2><small>${paired?'原工况 → 同一改动的试算副本':'各工况独立运行 ngspice'}　·　参考地 ${h(r.cases[0].before.scenario.ground)}</small></div>
    <div class="row">${ops.pin?'<button data-pin-study>保存复算项目</button>':''}${ops.meter?'<button data-mx-meter>测点与实测对照</button>':''}<button data-mx-json>导出 JSON</button><button data-mx-csv>导出 CSV</button>${ops.html?'<button data-mx-html>离线报告</button>':''}</div></div>
   <div class="mxStats">${stat('已求解','solved')}${stat('有审查风险','risk')}${stat('读数越界','outside')}${stat('负载有缺口','missing')}</div>
   ${trialText}
   ${riskNames.length?'<div class="mxAlert"><b>新增风险或待核项</b>　'+riskNames.map(h).join('、')+'</div>':''}
   ${lost.length?'<div class="mxAlert"><b>试算受阻或覆盖减少</b>　'+lost.map(h).join('、')+'</div>':''}
   ${ops.trial&&r.choices.length?`<div class="mxTrial"><label>单项改动 <select data-mx-choice>${r.choices.map((x,i)=>`<option value="${i}" ${r.trial?.finding===x.finding?'selected':''}>${h(x.label)}（来自${h(x.name)}）</option>`).join('')}</select></label>
    <button class="primary" data-mx-trial>在全部工况试算</button></div>`:''}
   <div class="mxChartHead"><div><h3>边界电流与余量</h3><small>保留电流方向，负余量表示超限。点击工况可查看依据。</small></div>
   ${rails.length?`<label>查看边界 <select data-mx-rail>${rails.map((s,i)=>`<option value="${i}" ${i===selected?'selected':''}>${h(s.net)} · ${s.role==='signal'?'信号':s.id?'稳压输出':'外部供电'}</option>`).join('')}</select></label>`:''}</div>
   <div data-mx-chart></div>
   <div data-mx-targets></div>
   <div class="mxScope">${h(r.scope)} 数值为空表示未接入、未指定或无法判定。每组的计算范围可能不同。</div>
   <div data-mx-detail></div>
   ${details('复验信息与图纸版本',pre({revision:r.revision,batch:r.batch,summary:r.summary}))}
   </section>`;
  const one=s=>root.querySelector(s);
  function bars(){
   const rail=rails[selected];
   const values=rail?r.cases.flatMap(c=>sides.flatMap(k=>{
    const s=stage(c[k],rail);return s?[s.mA,s.limit_mA].filter(x=>x!=null):[]
   })):[];
   const lo=Math.min(0,...values),hi=Math.max(0,...values),span=hi-lo||1;
   const px=v=>100*(v-lo)/span;
   function bar(p,k){
    const s=rail?stage(p,rail):null;
    if(!s)return '<span class="mxEmpty">'+(p?.solved?'未接入':'未求解')+'</span>';
    const left=px(Math.min(s.mA,0)),width=Math.abs(s.mA)*100/span;
    const over=s.margin_mA!=null&&s.margin_mA<-1e-6;
    return `<div class="mxReading ${over?'mxExceeded':''}"><span class="mxTrack" aria-hidden="true">
       <i class="mxFill ${k==='after'?'mxSecond':''}" style="left:${left}%;width:${width}%"></i>
       <i class="mxZero" style="left:${px(0)}%"></i>
       ${s.limit_mA==null?'':`<i class="mxLimit" style="left:${px(s.limit_mA)}%"></i>`}</span>
       <b>${fmt(s.mA)}</b><span>${s.mW< -1e-6&&s.role!=='signal'?'反灌':fmt(s.margin_mA)}</span></div>`
   }
   one('[data-mx-chart]').innerHTML=`<div class="mxLegend"><span><i></i>原工况</span>${paired?'<span><i class="mxSecond"></i>试算副本</span>':''}${r.cases.some(c=>sides.some(k=>rail&&stage(c[k],rail)?.limit_mA!=null))?'<span class="mxTick">虚线为指定上限</span>':''}</div>
    <div class="mxChart"><div class="mxChartRow mxColumns"><span>工况</span><div class="mxReading"><span>${rail?h(rail.net):'没有已求解边界'}</span><span>电流 / mA</span><span>余量 / mA</span></div><span>审查与读数</span></div>
    ${r.cases.map((row,i)=>`<button class="mxChartRow" data-mx-row="${i}" aria-pressed="${i===active}">
     <span class="mxCaseName">${h(row.name)}</span>
     <span class="mxSeries">${sides.map(k=>bar(row[k],k)).join('')}</span>
     <span class="mxStates">${sides.map(k=>badge(outcome(row[k]))).join('')}</span></button>`).join('')}</div>`;
   for(const el of root.querySelectorAll('[data-mx-row]'))el.onclick=()=>{
    active=+el.dataset.mxRow;
    for(const b of root.querySelectorAll('[data-mx-row]'))b.setAttribute('aria-pressed',String(b===el));
    detail();one('[data-mx-detail]').scrollIntoView({block:'nearest',behavior:'instant'})
   }
  }
  function targets(){
   const rows=[];
   for(const k of sides)for(const [i,t] of r.targets.entries()){
    const v=r.summary[k].targets[i],failed=v.outside.length;
    rows.push([h(t.label)+'<small>'+h(range(t))+'</small>',sideName(k),extremes(v.low),extremes(v.high),
     `<span class="${failed?'mxBad':''}">${extremes(v.worst)}</span>`,
     h(v.samples+' / '+a.total)+(failed?'<small class="mxBad">越界　'+v.outside.map(h).join('、')+'</small>':'')])
   }
   let body=rows.length?'<h3>读数要求</h3>'+table(['读数与要求','版本','最小值','最大值','最小余量','有读数'],rows):'';
   const ranges=sides.flatMap(k=>r.summary[k].stages.map(s=>[h(s.net),sideName(k),extremes(s.low),extremes(s.high),extremes(s.margin),
     h(s.samples+' / '+a.total)+(s.reverse.length?'<small class="mxBad">'+(s.role==='signal'?'端口吸收　':'反灌　')+s.reverse.map(h).join('、')+'</small>':'')]));
   const inputs=sides.flatMap(k=>r.summary[k].inputs.map(s=>[s.roots.map(h).join(' + '),sideName(k),extremes(s.low),extremes(s.high),h(s.samples+' / '+a.total)]));
   if(ranges.length)body+=details('全部电源与信号的范围',table(['边界','版本','最小 / mA','最大 / mA','最小余量 / mA','已计算'],ranges)+
    (inputs.length?'<h3>外部供电功率</h3>'+table(['合计的独立电源','版本','最小 / mW','最大 / mW','已计算'],inputs):'')+
    '<small>仅在相同外部电源组合内比较功率。端口信号和级间回算电流不重复相加。</small>');
   one('[data-mx-targets]').innerHTML=body
  }
  function detail(){
   dispose(root);
   const c=r.cases[active],p=c[side],d=one('[data-mx-detail]');
   const list=c.changes?.added||[];
   const additions=(c.after?.findings||[]).filter(f=>list.includes(f.key));
   const extra=(c.changes?.new_limits||[]).map(i=>'读数越界 · '+r.targets[i].label);
   const summaries=[...additions.map(f=>f.ref+' · '+f.reason),...extra];
   const rows=[];
   function measure(title,get){
    const x=get(c.before),y=c.after?get(c.after):null;
    rows.push([h(title),fmt(x),...(paired?[fmt(y),delta(x,y)]:[])])
   }
   if(c.before.input_mW!=null||c.after?.input_mW!=null)measure('外部供电 / mW',x=>x.input_mW);
   for(const rail of rails){
    if(!stage(c.before,rail)&&!stage(c.after,rail))continue;
    measure(rail.net+' / mA',x=>stage(x,rail)?.mA);
    if(rail.role==='signal'){
     measure(rail.net+' 开路 / V',x=>stage(x,rail)?.open_V);
     measure(rail.net+' 端电压 / V',x=>stage(x,rail)?.volts);
     measure(rail.net+' 内阻损耗 / mW',x=>stage(x,rail)?.series_mW)
    }
    if([stage(c.before,rail),stage(c.after,rail)].some(s=>s?.margin_mA!=null))measure(rail.net+' 余量 / mA',x=>stage(x,rail)?.margin_mA)
   }
   r.targets.forEach((t,i)=>measure(t.label+' / '+t.unit,x=>x.checks[i].value));
   const parts=[...new Map([...roles(c.before),...roles(c.after)].map(q=>[q.id,q])).values()];
   const metrics={IB_mA:'基极电流 / mA',IC_mA:'集电极电流 / mA',IF_mA:'正向电流 / mA',IZ_mA:'稳压电流 / mA',VCE_V:'VCE / V',output_V:'输出 / V'};
   for(const part of parts){
    const role=x=>x?.roles.find(q=>q.id===part.id);
    rows.push([h(part.ref+' · '+part.title),...sides.map(k=>h(role(c[k])?.actual||'—')),...(paired?['']:[])]);
    for(const [m,title] of Object.entries(metrics))if(sides.some(k=>role(c[k])?.values?.[m]!=null))measure(part.ref+' '+title,x=>role(x)?.values?.[m])
   }
   d.innerHTML=`<div class="line mxFocus"><h3>${h(c.name)}</h3>${ops.load?'<button class="plain" data-mx-load>载入原工况编辑 ↗</button>':''}</div>
   ${c.notes.length?'<p>'+c.notes.map(h).join('<br>')+'</p>':''}
   ${summaries.length?'<div class="mxAlert">'+summaries.map(h).join('<br>')+'</div>':''}
   ${c.trial_blocked?'<div class="mxAlert">'+h(c.trial_blocked)+'</div>':''}
   ${rows.length?table(['工作点',...sides.map(sideName),...(paired?['变化量']:[])],rows):''}
   <div class="row mxToggle">${sides.map(k=>`<button data-mx-side="${k}" aria-pressed="${side===k}">${sideName(k)}明细</button>`).join('')}</div>
   ${p?`${p.checks.length?table(['要求','读数','余量','判定'],p.checks.map((x,i)=>[
     h(r.targets[i].label)+'<small>'+h(range(r.targets[i]))+'</small>',fmt(x.value),fmt(x.margin),
     x.status==='unknown'?'未知':x.status==='outside'?'<b class="mxBad">越界</b>':'范围内'])):''}
   ${p.loads.length?details('芯片负载与依据 · '+p.loads.length+' 件',table(['位号','供电','电流 / mA','依据与条件'],p.loads.map(l=>[
      h(l.ref),h(l.supply)+' · '+fmt(l.volts)+' V',fmt(l.mA),h(l.source)+(l.evidence?'<small>'+h(l.evidence.condition)+' '+h(l.evidence.caution)+'</small>':'')]))):''}
   ${p.open_ids.length?'<p>明确按开路处理的实例　'+p.open_ids.map(h).join('、')+'</p>':''}
   <div data-mx-drawing></div>
   <div data-mx-review></div>
   ${p.solved?details('节点、支路与复算网表 · '+p.iterations+' 轮',pre({节点电压_V:p.volts,支路:p.flows,工作区:p.history,节点映射:p.node_map,最大电流残差_A:p.kcl_A})+pre(p.netlist)+pre(p.log)):''}`:'<p>该工况未生成试算副本。</p>'}`;
   for(const btn of d.querySelectorAll('[data-mx-side]'))btn.onclick=()=>{side=btn.dataset.mxSide;detail();d.querySelector('[aria-pressed=true]')?.focus({preventScroll:true})};
   if(ops.load)d.querySelector('[data-mx-load]').onclick=()=>ops.load(c.before.scenario,true);
   if(!p)return;
   const map=d.querySelector('[data-mx-drawing]');
   if(p.annotations&&r.geometry?.parts.length&&window.RCOverlay){
    const drawing={...r.geometry,parts:r.geometry.parts.map(q=>({...q,dc:p.annotations[q.id]}))};
    const view=RCOverlay.mount(map,{...p,drawing,purposes:p.roles},null);
    if(view)viewers.set(root,view)
   }else if(p.solved&&side==='after'&&r.change?.kind!=='resize'){
    map.textContent='连接关系已在副本中改变。为避免把新连接标在旧图上，此处仅提供数值和复算网表。'
   }
   const focus=viewers.has(root)?id=>{viewers.get(root)?.locate(id);map.scrollIntoView({block:'center'})}:ops.focus;
   RCReview.render(d.querySelector('[data-mx-review]'),p,{focus})
  }
  bars();targets();detail();
  const rail=one('[data-mx-rail]');
  if(rail)rail.onchange=()=>{selected=+rail.value;bars()};
  const trial=one('[data-mx-trial]');
  if(trial)trial.onclick=()=>ops.trial(r.choices[+one('[data-mx-choice]').value]);
  const name='RC-Lab-'+r.batch.slice(0,10);
  one('[data-mx-json]').onclick=()=>save(name+'.json',JSON.stringify(r,null,2),'application/json');
  one('[data-mx-csv]').onclick=()=>save(name+'.csv',csv(r),'text/csv;charset=utf-8');
  /* Keep the portable viewer read-only. */
  if(ops.pin)one('[data-pin-study]').onclick=()=>ops.pin(r);
  if(ops.meter)one('[data-mx-meter]').onclick=()=>ops.meter(r);
  if(ops.html)one('[data-mx-html]').onclick=()=>ops.html(r)
 }
 function archive(root,entries){
  root.innerHTML=`<div class="mxArchiveHead"><div><div class="mxOverline">RC LAB　/　NGSPICE　/　离线复验</div><h1>多工况电路审查</h1></div>
   <label>选择记录 <select data-mx-files>${entries.map((e,i)=>`<option value="${i}">${h(e.title)}</option>`).join('')}</select></label></div>
   <div class="mxArchiveNote"></div><div data-mx-result></div>`;
  const pick=root.querySelector('[data-mx-files]');
  function paint(){
   const e=entries[+pick.value];
   root.querySelector('.mxArchiveNote').textContent=e.note||'仅展示已保存的局部直流结果，未连接本机求解服务。';
   render(root.querySelector('[data-mx-result]'),e.data)
  }
  pick.onchange=paint;paint()
 }
 async function portable(result,title){
  const names=['/design.css','/static-review.js','/static-matrix.js','/schematic-view.js','/dc-overlay.js'];
  const [css,review,matrix,schematic,overlay]=await Promise.all(names.map(async n=>{
   const res=await fetch(n);if(!res.ok)throw Error('离线资源读取失败');return res.text()
  }));
  const encoded=JSON.stringify([{title,data:result}]).replaceAll('<','\\u003c');
  const html=`<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
  <title>RC Lab · 多工况电路审查</title><style>${css}</style></head><body><div class="mxArchive" id="archive"></div>
  <script type="application/json" id="records">${encoded}<\/script>
  <script>${schematic}\n${overlay}\n${review}\n${matrix}\nRCMatrix.archive(document.getElementById('archive'),JSON.parse(document.getElementById('records').textContent));<\/script></body></html>`;
  save('RC-Lab-'+(result.key||result.batch).slice(0,10)+'.html',html,'text/html;charset=utf-8')
 }
 const mark={failed:'不满足',met:'所查项满足',partial:'局部满足',blocked:'未求解',unknown:'读数不足'};
 const cornerName={nominal:'标称',low:'负偏差',high:'正偏差'};
 const ohms=x=>x==null?'—':x>=1e6?fmt(x/1e6)+' MΩ':x>=1000?fmt(x/1000)+' kΩ':fmt(x)+' Ω';
 const statusOf=c=>c.qualified?(c.conditional?'partial':'met'):c.nominal_ok?'nominal':c.counts.failed?'failed':c.counts.blocked===c.counts.total?'blocked':'unknown';
 const selectionMark=c=>c.nominal_ok&&!c.qualified?(c.counts.failed?'仅标称满足':'端点待核'):mark[statusOf(c)];
 function selectionCSV(r){
  const rows=[['位号','标称 / Ω','工况','偏差 / %','实际 / Ω','判定','电流幅值 / mA','功耗 / mW','未计入数','阻断原因','待核条件',
      ...r.targets.flatMap(t=>[t.label+' / '+t.unit,t.label+' 余量 / '+t.unit])]];
  for(const c of r.candidates)c.points.forEach((pt,i)=>{
   const p=r.points[i];
   rows.push([r.ref,c.ohm,p.name,p.offset_pct,pt.actual_ohm,mark[pt.state],pt.mA,pt.mW,pt.gaps,
      pt.blockers.map(b=>b.message).join(' / '),(pt.caveats||[]).join(' / '),...pt.values.flatMap((v,j)=>[v,pt.margins[j]])])
  });
  return csvRows(rows)
 }
 function selection(root,r,ops){
  const cfg=r.search,s=r.summary,chosen=r.candidates.find(c=>c.ohm===r.selection?.ohm);
  let picked=chosen||r.candidates.slice().sort((a,b)=>b.counts.accepted-a.counts.accepted||Math.abs(r.old_ohm-a.ohm)-Math.abs(r.old_ohm-b.ohm))[0];
  const result=chosen?chosen.conditional?'所查条件满足，仍有待核项':'所查项在全部采样点满足':r.inconclusive?.length||!r.inconclusive&&(s.blocked||s.unknown)?'有候选缺少读数或未能求解':'每个候选至少有一项已知不满足';
  const peak=(c,key)=>c[key]?fmt(c[key].value):'—';
  const issues=p=>p.blockers.map(t=>h(t.message)).join('<br>')+(p.blocker_count>p.blockers.length?'<small>另有 '+(p.blocker_count-p.blockers.length)+' 项，复算可查看全部。</small>':'');
  const labels=r.targets.map(t=>t.label+' / '+t.unit);
  const pointName=i=>i==null?'—':r.points[i].name+' · '+cornerName[r.points[i].corner];
  const extra=[['branch_mA','mA'],['part_mW','mW']].filter(([metric])=>!r.targets.some(t=>t.spec.metric===metric&&t.spec.id===cfg.id));
  const reasonText=p=>issues(p)||[p.gaps?'未计入 '+fmt(p.gaps)+' 项':'',p.notes?fmt(p.notes)+' 项待核':''].filter(Boolean).join('，')||(p.caveats?.length?'见待核条件':'—');
  const describe=xs=>xs?.length?xs.map(ohms).join('、'):'无';
  const criteria=(r.criteria||[]).map((line,i)=>`<div class="selRule">
    <div><b>${h(labels[i])}</b><small>${h(range(r.targets[i]))}</small></div>
    <div><b>${fmt(line.qualified.length)} 项满足${line.inconclusive.length?'，'+fmt(line.inconclusive.length)+' 项待核':''}</b>
    <div>${describe(line.qualified)}</div></div></div>`);
  const reason=chosen?'按“'+r.order+'”排序，优先列出没有已知缺口的候选。':'默认选中满足点数较多的一项，便于查看阻断原因。';
  const good=r.candidates.filter(c=>c.qualified).map(c=>ohms(c.ohm));
  const head=`<div class="line"><div><h2>标准电阻选值 · ${h(r.ref)}</h2>
       <small>${h(cfg.series)}　·　${ohms(cfg.min_ohm)} 至 ${ohms(cfg.max_ohm)}　·　${cfg.tolerance_pct?'±'+fmt(cfg.tolerance_pct)+'% · 标称与两端':'仅标称值'}　·　${s.total} 个工作点</small></div>
    <div class="row">${ops.pin?'<button data-pin-study>保存选值项目</button>':''}${ops.meter?'<button data-mx-meter>测点与实测对照</button>':''}<button data-sel-json>导出选值 JSON</button><button data-sel-csv>导出逐点 CSV</button>${ops.html?'<button data-sel-html>离线选值报告</button>':''}</div></div>`;
  root.innerHTML=`<section class="paper mxReport selReport">${head}
    <div class="selSummary ${chosen?'':'selNone'}">
     <div><small>原场景 ${ohms(r.old_ohm)}</small><strong>${chosen?ohms(chosen.ohm):'无共同候选'}</strong>
     <span>${h(result)}</span></div>
     <div><b>${s.qualified} / ${s.candidates}</b> 个候选满足所查条件
       <p>${s.nominal_only?'另有 '+fmt(s.nominal_only)+' 个标称值满足，容差端点未通过复核。':''}${h(reason)}</p>
       ${r.conflict.length?'<p><b>需一起复核的工况</b>　'+r.conflict.map(h).join('、')+'</p>':''}
       ${good.length?'<small>可选　'+good.slice(0,8).map(h).join('、')+(good.length>8?' 等 '+good.length+' 项':'')+'</small>':''}
     </div>
    </div>
    ${criteria.length?details('单独看每项读数要求，哪些阻值满足？',criteria.join('')+
      '<small>只统计本项在全部工况和所选偏差点的结果。全部要求还需同时满足用途、电流限制和风险检查。</small>'):''}
    <div class="line"><h3>各个标准值</h3><small>点击阻值查看每个工况和偏差点</small></div>
    <div class="selGrid">${r.candidates.map((c,i)=>`<button data-sel-id="${i}" class="sel-${statusOf(c)}" aria-pressed="${c===picked}">
      <b>${ohms(c.ohm)}</b><span>${selectionMark(c)}</span>
      <i><em style="width:${100*c.counts.accepted/c.counts.total}%"></em></i><small>${c.counts.accepted} / ${c.counts.total} 点</small></button>`).join('')}</div>
    <div data-sel-focus></div>
    ${details('各工况单独筛选的结果',table(['工况','待核数','满足的标称值，包含已设偏差点'],r.cases.map(c=>[h(c.name),fmt(c.inconclusive?.length),describe(c.qualified)]))+
     '<small>多个工况取交集。证据不足的候选也会被排除，不能据此断定实际电路无法满足要求。</small>')}
    ${details('原工况读数与筛选依据',table(['工况','判定',...labels,'未满足或未知原因'],r.baseline.map((p,i)=>[h(r.cases[i].name),mark[p.state],...p.values.map(fmt),reasonText(p)]))+pre(r.request))}
    <div class="mxScope">${h(r.scope)} 已知高风险、读数越界及所需读数缺失都不能通过筛选。局部满足表示仍有未计入支路或待核条件。表中电流为幅值。</div>
   </section>`;
  const one=q=>root.querySelector(q),focus=one('[data-sel-focus]');
  function paint(){
   const c=picked;
   const summary=c.worst.map((w,j)=>[h(labels[j])+'<small>'+h(range(r.targets[j]))+'</small>',fmt(w.margin),h(pointName(w.index)),w.known+' / '+c.points.length]);
   const rows=c.points.map((p,i)=>{
    const col=r.points[i];
    return [h(col.name),cornerName[col.corner]+'<small>'+ohms(p.actual_ohm)+'</small>',
      '<b class="selText-'+h(p.state)+'">'+h(mark[p.state])+'</b>',
      ...p.values.map((v,j)=>'<span class="'+(p.margins[j]!=null&&p.margins[j]<-1e-9?'mxBad':'')+'">'+fmt(v)+'</span>'),
      ...extra.map(([,key])=>fmt(p[key])),reasonText(p)]
   });
   const at=c.first_issue;
   const pending=[...new Set(c.points.flatMap(p=>p.caveats||[]))];
   const replay=ops.compare?`<div class="row"><select data-sel-corner aria-label="副本复算偏差点">
      ${Object.entries(cornerName).filter(([k])=>k==='nominal'||cfg.tolerance_pct).map(([k,title])=>{
      const i=r.points.findIndex(a=>a.corner===k);
      return `<option value="${k}" ${at!=null&&r.points[at].corner===k?'selected':''}>${title}　${ohms(c.points[i].actual_ohm)}</option>`
     }).join('')}</select><button class="primary" data-sel-compare>对照原工况复算</button></div>`:'';
   focus.innerHTML=`<div class="line selFocusHead"><div><h3>${h(r.ref)} · ${ohms(c.ohm)}　${h(selectionMark(c))}</h3>
      <small>有读数点的最大电流 ${peak(c,'peak_mA')} mA　·　最大功耗 ${peak(c,'peak_mW')} mW</small></div>${replay}</div>
    ${at!=null?'<div class="mxAlert"><b>'+h(pointName(at))+'</b>　'+issues(c.points[at])+'</div>':''}
    ${pending.length?details('待核条件与未计入项（节选）','<ul>'+pending.slice(0,12).map(s=>'<li>'+h(s)+'</li>').join('')+'</ul><small>完整清单可在所选偏差点复算后查看。</small>'):''}
    ${summary.length?table(['读数要求','最小余量','发生条件','有读数'],summary):''}
    ${table(['工况','偏差与实值','判定',...labels,...extra.map(([,unit])=>r.ref+' / '+unit),'原因或待核项'],rows)}
    <small>所选值仅用于复算，原工程和已保存工况保持不变。</small>`;
   const b=one('[data-sel-compare]');
   if(b)one('[data-sel-corner]').onchange=()=>ops.resetComparison?.();
   if(b)b.onclick=async()=>{
    b.disabled=true;
    try{await ops.compare({key:r.key,search:cfg,ohm:c.ohm,corner:one('[data-sel-corner]').value})}
    finally{if(b.isConnected)b.disabled=false}
   }
  }
  for(const b of root.querySelectorAll('[data-sel-id]'))b.onclick=()=>{
   if(b.getAttribute('aria-pressed')==='true')return;
   ops.resetComparison?.();picked=r.candidates[+b.dataset.selId];for(const n of root.querySelectorAll('[data-sel-id]'))n.setAttribute('aria-pressed',String(n===b));
   paint();focus.scrollIntoView({block:'nearest'})
  };
  const name='RC-Lab-selection-'+r.key.slice(0,10);
  one('[data-sel-json]').onclick=()=>save(name+'.json',JSON.stringify(r,null,2),'application/json');
  one('[data-sel-csv]').onclick=()=>save(name+'.csv',selectionCSV(r),'text/csv;charset=utf-8');
  if(ops.pin)one('[data-pin-study]').onclick=()=>ops.pin(r);
  if(ops.meter)one('[data-mx-meter]').onclick=()=>ops.meter(r);
  if(ops.html)one('[data-sel-html]').onclick=()=>ops.html(r);
  paint();
  const grid=one('.selGrid'),active=one('[data-sel-id][aria-pressed=true]');
  if(active&&grid.scrollHeight>grid.clientHeight){
   const y=active.getBoundingClientRect().top-grid.getBoundingClientRect().top;
   if(y<0||y+active.offsetHeight>grid.clientHeight)grid.scrollTop+=y-(grid.clientHeight-active.offsetHeight)/2
  }
 }
 return {render,archive,portable,replay,csv,selectionCSV,dispose}
})();
