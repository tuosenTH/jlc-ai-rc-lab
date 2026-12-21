'use strict';
// Copy the request at open. Nothing in this window edits the scene or the model library.
const RCRegulation=(()=>{
 const n=(v,p=7)=>v==null?'—':num(v,p);
 const h=v=>esc(v);
 const clean=v=>String(v||'').replace(/^s_[0-9a-f]{24,}:/i,'');
 const opt=(id,text)=>`<option value="${h(id)}">${h(text)}</option>`;
 const columnName=v=>v==='both'?'典型值和最大值列':v==='typ'?'典型值':'最大值列';
 const title=d=>d.ref+' · '+d.mpn;
 const facts=rows=>`<dl class="ldoFacts">${rows.map(([k,v])=>`<div><dt>${h(k)}</dt><dd>${h(v)}</dd></div>`).join('')}</dl>`;
 const unit=(v,u,digits=7)=>v==null?'—':n(v,digits)+' '+u;
 const stable=v=>Math.abs(v)<1e-7?0:v;
 function evidence(d,col){
  const s=d.sheet,q=d.ports;
  if(!s)return note(d.reason,'problem');
  const root=s.url.split('#')[0];
  const pins=Object.entries(s.pins).map(([num,k])=>num+' 脚 '+(k==='nc'?'NC':clean(q[k]))).join('　·　');
  const points=(col==='both'?'典型 / 最大　':'')+s.points.map(x=>h(n(x.mA)+' mA → '+
   (col==='both'?n(x.typ_mV)+' / '+n(x.max_mV):n(x[col+'_mV']))+' mV')).join('　　');
  return `<div class="ldoBasis"><div><strong>${h(title(d))}</strong><span>${h(pins)}</span></div>
   <div>${points}　${safeLink(s.url,'手册 '+s.version+' · 第 '+s.table+' 页')}</div>
   <details><summary>测试条件、适用范围与来源</summary>
    <p>${h(s.manufacturer+'　'+s.package)}　${s.temperature_C} °C，输入和输出电容各 ${s.cap_uF} µF。${s.enable_high_V?'测试时 CE 接 VIN。':''}
    手册在 VIN = ${n(s.target_V+1)} V 时给出典型静态电流 ${s.iq_uA} µA。原图复算沿用工况中的静态电流，空值不补。</p>
    <p>只在手册测试点之间线性插值。按标称输出与 VIN 减压差两者的较小值求解，不模拟限流、温漂和启动。最大值列的插值没有手册保证。</p>
    <p>手册工作输入 ${s.vin_min_V}–${s.vin_max_V} V，绝对上限 ${s.abs_max_V} V，封装耗散绝对上限 ${s.dissipation_mW} mW。这些上限不能作为设计工作点。
     ${safeLink(root+'#page='+s.definition,'98% 定义 · 第 '+s.definition+' 页')}</p>
    <small>资料指纹 SHA-256　${h(s.sha256)}</small></details></div>`
 }
 function chart(host,rows,{xLabel,yLabel,readout,focus=0,threshold=null,markers=[]}){
  const W=650,H=235,L=64,R=22,T=23,B=37;
  const xs=rows.map(r=>r[0]),ys=rows.map(r=>r[1]),x0=Math.min(...xs),x1=Math.max(...xs);
  const hi=Math.max(...ys,...(threshold==null?[]:[threshold])),lo=Math.min(...ys,...(threshold==null?[]:[threshold]));
  const extra=Math.max((hi-lo)*.11,.012),y0=lo-extra,y1=hi+extra;
  const x=v=>L+(v-x0)/Math.max(x1-x0,1e-12)*(W-L-R),y=v=>H-B-(v-y0)/(y1-y0)*(H-T-B);
  const text=(a,b,s,anchor='middle')=>`<text x="${a}" y="${b}" text-anchor="${anchor}">${h(s)}</text>`;
  const line=(a,b,c,d,cls='')=>`<line class="${cls}" x1="${a}" x2="${c}" y1="${b}" y2="${d}"/>`;
  const ticks=Array.from({length:5},(_,i)=>{
   const xv=x0+(x1-x0)*i/4,yv=y0+(y1-y0)*i/4;
   return line(L,y(yv),W-R,y(yv))+text(L-8,y(yv)+4,n(yv,4),'end')+text(x(xv),H-19,n(xv,5))
  }).join('');
  host.innerHTML=`<svg class="ldoPlot" viewBox="0 0 ${W} ${H}" role="img" aria-label="${h(yLabel+' 随 '+xLabel+' 的变化')}">
   ${text(L,13,yLabel,'start')}${ticks}${text(W-R,H-2,xLabel,'end')}
   ${threshold==null?'':line(L,y(threshold),W-R,y(threshold),'threshold')}
   <polyline points="${rows.map(([a,b])=>x(a).toFixed(2)+','+y(b).toFixed(2)).join(' ')}"/>
   ${markers.map(([a,b])=>`<circle class="ldoKnown" cx="${x(a)}" cy="${y(b)}" r="4"/>`).join('')}
   <line class="cursor" y1="${T}" y2="${H-B}"/><circle class="ldoCursor" r="5"/></svg>
   <label class="ldoRead"><input type="range" aria-label="沿图查看各点" min="0" max="${rows.length-1}" value="${focus}"><output></output></label>`;
  const svg=host.querySelector('svg'),slider=host.querySelector('input'),mark=svg.querySelector('.ldoCursor'),bar=svg.querySelector('.cursor');
  const move=index=>{
   const [a,b]=rows[index];slider.value=index;
   mark.setAttribute('cx',x(a));mark.setAttribute('cy',y(b));
   bar.setAttribute('x1',x(a));bar.setAttribute('x2',x(a));
   const label=readout(index);
   host.querySelector('output').textContent=label;slider.setAttribute('aria-valuetext',label)
  };
  slider.oninput=()=>move(+slider.value);
  svg.onclick=e=>{
   const m=svg.getScreenCTM();if(!m)return;
   const at=new DOMPoint(e.clientX,e.clientY).matrixTransform(m.inverse()).x;
   let id=0;
   for(let i=1;i<rows.length;i++)if(Math.abs(x(xs[i])-at)<Math.abs(x(xs[id])-at))id=i;
   move(id)
  };
  move(focus)
 }
 function bench(root,r){
  const sweep=r.sweep.points,s=r.sheet;
  root.innerHTML=`<div class="ldoBench"><section><h3>固定输入，改变负载</h3>
   <p>VIN = ${n(r.volts)} V，步进 5 mA。空心点对应手册测试电流。</p>
   <div data-sweep-chart></div>
   ${sweep.some(v=>v.power_flag)?note('部分点计算耗散已达到封装绝对上限。仅展示方程曲线，不可用作工作条件。','critical'):''}
   <div class="ldoChips">${sweep.map((v,i)=>[10,50,100,150,200].includes(Math.round(v.mA))?
     `<button data-load="${i}"><small>${n(v.mA)} mA</small><b>${n(v.out_V)} V</b></button>`:'').join('')}</div></section>
   <section><h3>固定负载，下扫输入</h3><p>从 ${n(s.target_V+1)} V 起每步降低 2 mV。虚线是初始输出的 98%。</p>
    <div data-vin-chart></div>
    <div class="ldoChips">${r.checks.map((v,i)=>`<button data-cross="${i}"><small>${n(v.mA)} mA</small><b>${n(v.extracted_mV)} mV</b></button>`).join('')}</div></section></div>
    <div class="ldoCheck"></div>
    <p class="ldoScope">${h(r.scope)}</p>`;
  const loadPanel=root.querySelector('[data-sweep-chart]');
  const selected=Math.max(0,sweep.findIndex(v=>Math.round(v.mA)===150));
  chart(loadPanel,sweep.map(v=>[v.mA,v.out_V]),{xLabel:'负载 / mA',yLabel:'输出 / V',focus:selected,
   markers:sweep.filter(p=>p.source==='table').map(v=>[v.mA,v.out_V]),
   readout:i=>n(sweep[i].mA)+' mA　→　'+n(sweep[i].out_V)+' V · '+(sweep[i].source==='table'?'表内电流':'插值')});
  for(const b of root.querySelectorAll('[data-load]'))b.onclick=()=>{
   const input=loadPanel.querySelector('input');input.value=b.dataset.load;input.oninput()
  };
  function show(index){
   const c=r.checks[index],rows=[...c.trace_V].reverse();
   for(const b of root.querySelectorAll('[data-cross]'))b.setAttribute('aria-pressed',String(+b.dataset.cross===index));
   const focus=rows.reduce((best,z,i)=>Math.abs(z[0]-c.crossing_V)<Math.abs(rows[best][0]-c.crossing_V)?i:best,0);
   chart(root.querySelector('[data-vin-chart]'),rows,{xLabel:'输入 / V',yLabel:'输出 / V',focus,threshold:c.threshold_V,
     markers:[[c.crossing_V,c.threshold_V]],readout:i=>'VIN '+n(rows[i][0])+' V　→　VOUT '+n(rows[i][1])+' V'});
   const panel=root.querySelector('.ldoCheck');
   panel.innerHTML=`<div class="line"><h3>${n(c.mA)} mA 的 98% 交点</h3>
      <button data-cross-deck>导出下扫网表</button></div>
     ${facts([['初始输出',unit(c.reference_V,'V')],['98% 输出',unit(c.threshold_V,'V')],['交点输入',unit(c.crossing_V,'V')],
       ['提取压差',unit(c.extracted_mV,'mV')],['手册'+columnName(r.column),unit(c.specification_mV,'mV')],['差值',unit(stable(c.error_mV),'mV')]])}
     <p>交点输入减去 98% 输出得到压差。这里的交点由相邻样本插值得出，图上游标显示最近的实际采样。</p>`;
   panel.querySelector('button').onclick=()=>download('RC-Lab-crossing-'+n(c.mA)+'mA-'+r.column+'.cir',c.netlist,'text/plain')
  }
  for(const b of root.querySelectorAll('[data-cross]'))b.onclick=()=>show(+b.dataset.cross);
  show(0)
 }

 function circuit(root,r,selectedIndex=null,onSelect=null){
  const count=r.counts,p=r.device.ports;
  const badge=c=>`<span class="ldoState ${c.state}">${h(c.state_label)}</span>`;
  const columns=['工况','芯片 VIN','输出电流','模型压差','原输出','复算输出','稳压余量','工作状态'];
  const cell=(v,i)=>`<td data-title="${columns[i]}">${v}</td>`;
  const line=(c,i)=>{
   const a=c.ideal,b=c.coupled;
   return `<tr data-reg-row="${i}">${[`<button data-select="${i}">${h(c.name)}</button>`,
    unit((b||a).vin_V,'V',6),unit((b||a).output_mA,'mA',6),unit(b?.drop_mV,'mV',6),unit(a.out_V,'V',6),
    '<b>'+unit(b?.out_V,'V',6)+'</b>',unit(b?stable(b.margin_mV):null,'mV',6),badge(c)+(b?.below_98?'<small>低于 98%</small>':'')].map(cell).join('')}</tr>`
  };
  root.innerHTML=`<div class="ldoStats"><b>${count.solved} / ${count.total} 个工况已复算</b>
   <span>维持标称　${count.regulated}</span><span>拐点　${count.knee}</span><span>退出稳压　${count.dropout}</span>
   <span>低于 98%　${count.below_98}</span><span>未采用　${count.blocked}</span></div>
   <div class="ldoSplit"><div class="ldoGrid"><table><thead><tr>${columns.map(v=>'<th>'+v+'</th>').join('')}</tr></thead>
   <tbody>${r.cases.map(line).join('')}</tbody></table></div>
   <section class="ldoCase" aria-live="polite"></section></div>
   <p>选择工况查看计算过程。未采用模型的行仅显示原工况的输入、电流和原输出。稳压余量为 VIN 减标称输出再减模型压差。稳压时，实测端间电压 VIN − VOUT 可以大于模型压差。</p>
   <p class="ldoScope">${h(r.scope)}</p>`;
  const pane=root.querySelector('.ldoCase');
  const summary=(names,values)=>table(names,values.map(row=>row.map(v=>h(v))));
  function choose(index){
   onSelect?.(index);
   for(const tr of root.querySelectorAll('[data-reg-row]')){
    const active=+tr.dataset.regRow===index;tr.classList.toggle('isSelected',active);
    tr.querySelector('button').setAttribute('aria-pressed',String(active))
   }
   const c=r.cases[index],a=c.ideal,b=c.coupled;
   const active=b||a,heads=[['上游边界',clean(active.upstream)||'待核'],['输入端',clean(p.supply)],['输出端',clean(p.out)]];
   if(p.enable)heads.push(['CE 电压',unit(active.enable_V,'V')]);
   if(b)heads.push(['输入电流',unit(b.input_mA,'mA')],['静态电流',b.iq_mA==null?'未计':unit(b.iq_mA*1000,'µA')],
      ['器件耗散',unit(b.loss_mW,'mW')]);
   const evidence=b?b.source==='table'?'手册测试电流':'在 '+b.bracket_mA.join('–')+' mA 之间插值':'';
   const checks=r.targets.map((t,j)=>[t.label,unit(c.before.checks[j].value,t.unit),unit(c.after?.checks[j]?.value,t.unit),
    ({inside:'范围内',outside:'越界',unknown:'无读数'})[c.after?.checks[j]?.status]||'未求解']);
   const changes=b?.changes.map(k=>[clean(k.net),n(k.before_V),n(k.after_V)])||[];
   pane.innerHTML=`<div class="line"><h3>${h(c.name)}</h3>${badge(c)}</div>
    ${b?`<div class="ldoValue">${n(b.out_V,8)} V <small>较原输出 ${unit(stable((b.out_V-a.out_V)*1000),'mV')}</small></div>
     <p>${h(evidence)}。压差 ${n(b.drop_mV)} mV，当前输入 ${n(b.vin_V)} V。</p>
     <div class="ldoLevels"><span>标称输出拐点 <b>${unit(b.knee_V,'V')}</b></span><span>98% 交点输入 <b>${unit(b.crossing_V,'V')}</b></span></div>
     <small>按当前输出电流固定计算。98% 对应输出 ${unit(b.threshold_V,'V')}。</small>`:note(c.blocked,'problem')}
    ${facts(heads)}
    ${b?.cautions.map(v=>note(v,'problem')).join('')||''}
    ${b?.missing_refs.length?`<p>本路未计入　${h(b.missing_refs.join('、'))}</p>`:''}
    ${checks.length?details('读数要求',summary(['读数','原工况','复算','结果'],checks),true):''}
    ${changes.length?details('变化的节点（'+changes.length+'）',summary(['网络','原值 / V','复算 / V'],changes)):''}
    ${c.notes.length?details('原工况说明',c.notes.map(v=>'<p>'+h(v)+'</p>').join('')):''}
    ${c.after?.findings.length?details('完整审查提示（'+c.after.findings.length+'）',c.after.findings.map(v=>'<p><b>'+h(v.ref)+'</b>　'+h(v.reason)+'</p>').join('')):''}
    <div class="row">${c.before.netlist?'<button data-base-deck>原工况网表</button>':''}${b?'<button data-model-deck>压差网表</button>':''}</div>`;
   if(pane.querySelector('[data-base-deck]'))pane.querySelector('[data-base-deck]').onclick=()=>download('RC-Lab-ideal-'+(index+1)+'.cir',c.before.netlist,'text/plain');
   if(b)pane.querySelector('[data-model-deck]').onclick=()=>download('RC-Lab-ldo-'+r.change.column+'-'+(index+1)+'.cir',c.after.netlist,'text/plain')
  }
  for(const b of root.querySelectorAll('[data-select]'))b.onclick=()=>{
   choose(+b.dataset.select);
   if(root.clientWidth<950)pane.scrollIntoView({block:'nearest'})
  };
  choose(selectedIndex??Math.max(0,r.cases.findIndex(c=>c.state==='dropout')))
 }
 function compare(container,typ,maximum){
  const target=typ.device.sheet.target_V, threshold=.98*target;
  const rows=typ.cases.map((c,i)=>[c.name,c.coupled?.out_V,maximum.cases[i].coupled?.out_V]);
  const readings=rows.flatMap(row=>row.slice(1)).filter(Number.isFinite);
  const low=Math.min(threshold,...readings), pad=(target-low)*.09;
  const x=v=>100*(v-low+pad)/(target-low+2*pad);
  const marker=(v,cls)=>Number.isFinite(v)?`<i class="${cls}" style="left:${x(v)}%"></i>`:'';
  const marks=rows.map(([name,a,b],index)=>{
   const both=Number.isFinite(a)&&Number.isFinite(b);
   const line=both?`<span style="left:${x(Math.min(a,b))}%;width:${Math.abs(x(a)-x(b))}%"></span>`:'';
   return `<button class="ldoCompareRow" data-jump="${index}" aria-pressed="false">
     <b>${h(name)}</b><span class="ldoScale" aria-hidden="true">${marker(threshold,'cut')}${marker(target,'target')}${line}${marker(a,'typ')}${marker(b,'max')}</span>
     <span>${unit(a,'V',6)}</span><span>${unit(b,'V',6)}</span>
     <span>${both?unit(stable((b-a)*1000),'mV',5):'未比较'}</span></button>`
  });
  container.innerHTML=`<div class="ldoCompare">
    <div class="ldoCompareRow ldoLegend"><b>工况</b><span class="ldoScale">
      <span style="left:${x(threshold)}%">98% · ${n(threshold)} V</span>
      <span style="left:${x(target)}%">${n(target)} V</span></span>
      <span>● 典型值</span><span>◇ 最大值列</span><span>输出差值</span></div>
    ${marks.join('')}</div>
    <p>同一组输入分别求解。差值为最大值列的输出减去典型列的输出。破折号表示该列未取得有效工作点。选择工况可查看下方明细。</p>
    <p>最大值列只在手册测试点有对应规格。点间插值用于估算，未覆盖温度、批次或全部负载。</p>`
 }
 function archive(host,records){
  const first=records[0],isBench=!!first.sweep;
  if(first.format==='rc-lab-ldo-sweep-v1'){
   host.innerHTML=`<div class="ldoArchiveHead"><div><h1>${h(title(first.device))} · 原图电源扫描</h1>
    <p>RC Lab　离线记录　·　图纸 ${h(first.revision.slice(0,12))}　·　条件化直流仿真，未经实测</p></div>
    <button data-json>导出扫描记录</button></div>${evidence(first.device,first.request.model.column)}<div data-content></div>`;
   host.querySelector('[data-json]').onclick=()=>download('RC-Lab-sweep-'+first.fingerprint.slice(0,10)+'.json',first);
   RCLdoSweep.render(host.querySelector('[data-content]'),first);
   return
  }
  const label=isBench?first.ref+' · '+first.sheet.mpn:title(first.device);
  const pair=records.length===2;
  host.innerHTML=`<div class="ldoArchiveHead"><div><h1>${h(label)} · ${isBench?'独立台架':'输出电压复算'}</h1>
   <p>RC Lab　离线记录　·　图纸 ${h(first.revision.slice(0,12))}　·　条件化直流仿真，未经实测</p></div>
   <button data-json>导出当前记录</button></div>
   <div data-compare></div>
   <div class="ldoArchiveTabs">${records.map((r,i)=>`<button data-tab="${i}">${columnName(r.column||r.change.column)}明细</button>`).join('')}</div>
   <div data-basis></div><div data-content></div>`;
  const el=s=>host.querySelector(s);
  if(pair)compare(el('[data-compare]'),...records);
  let index=null;
  const setIndex=i=>{
   index=i;
   for(const row of host.querySelectorAll('[data-jump]'))row.setAttribute('aria-pressed',String(+row.dataset.jump===i))
  };
  function show(i){
   const r=records[i],column=r.column||r.change.column;
   for(const btn of host.querySelectorAll('[data-tab]'))btn.setAttribute('aria-pressed',String(+btn.dataset.tab===i));
   el('[data-json]').onclick=()=>download('RC-Lab-ldo-'+column+'.json',r);
   el('[data-basis]').innerHTML=evidence(isBench?{...r,mpn:r.sheet.mpn,ports:r.ports}:r.device,column);
   const body=el('[data-content]');
   if(isBench)bench(body,r);else circuit(body,r,index,setIndex)
  }
  for(const b of host.querySelectorAll('[data-tab]'))b.onclick=()=>show(+b.dataset.tab);
  for(const row of host.querySelectorAll('[data-jump]'))row.onclick=()=>{
   el('[data-select="'+row.dataset.jump+'"]').click();
   el('.ldoCase').scrollIntoView({block:'nearest'})
  };
  show(0)
 }
 async function portable(result,context){
  const records=[result],isBench=!!result.sweep;
  const sweep=result.format==='rc-lab-ldo-sweep-v1';
  if(!isBench&&!sweep&&result.device.sheet.columns.includes('max')){
   const model={part:result.device.id,column:result.change.column==='typ'?'max':'typ'};
   const other=await api('static_regulation',{...context,model});
   if(other.revision!==result.revision||other.device.id!==model.part||other.change.column!==model.column||
      JSON.stringify(other.device.sheet)!==JSON.stringify(result.device.sheet)||
      JSON.stringify({...other.request,model:null})!==JSON.stringify({...result.request,model:null}))
    throw Error('两列复算条件不同，请重新计算。');
   if(model.column==='max')records.push(other);else records.unshift(other)
  }
  const assets=['/design.css','/workbench-format.js','/static-regulation.js'];
  if(sweep)assets.push('/ldo-sweep.js');
  const [css,...scripts]=await Promise.all(assets.map(async path=>{
   const res=await fetch(path);if(!res.ok)throw Error('离线报告资源未加载，请检查本机服务。');return res.text()
  }));
  const encoded=JSON.stringify(records).replaceAll('<','\\u003c');
  const html=`<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
   <meta name="viewport" content="width=device-width, initial-scale=1">
   <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
   <title>RC Lab · 稳压与压差</title><style>${css}</style></head><body>
   <div id="archive" class="ldoDialog ldoArchive"></div>
   <script id="records" type="application/json">${encoded}<\/script>
   <script>${scripts.join('\n')}\nRCRegulation.archive(document.getElementById('archive'),JSON.parse(document.getElementById('records').textContent));<\/script>
   </body></html>`;
  return {html,name:'RC-Lab-'+(sweep?'sweep-'+result.fingerprint.slice(0,10):isBench?'bench-'+result.column:records.length===2?'compare':result.change.column)+'-'+result.revision.slice(0,10)+'.html'}
 }
 function open(data,context,initial={}){
  const input=structuredClone(context),list=data.ldos||[],isBatch=!!input.matrix;
  if(!list.length)return;
  const scenes=isBatch?input.matrix.cases.map(c=>c.scenario):[input.scenario];
  const active=id=>scenes.some(q=>q.sources.some(s=>s.owner===id));
  const measured=new Set((input.matrix?.targets||[]).filter(t=>t.metric==='node_V').map(t=>t.net));
  const inScope=x=>x.sheet&&active(x.id)&&measured.has(x.ports.out);
  const preferred=list.find(x=>x.ref===initial.ref)
   ||list.find(x=>inScope(x)&&!x.ports.enable)
   ||list.find(inScope)
   ||list.find(x=>x.sheet&&active(x.id)&&!x.ports?.enable)
   ||list.find(x=>x.sheet&&active(x.id))
   ||list.find(x=>x.sheet&&!x.ports?.enable)
   ||list.find(x=>x.sheet)||list[0];
  const box=document.createElement('dialog');box.className='meterDialog ldoDialog';box.setAttribute('aria-labelledby','ldoHeading');
  const el=k=>box.querySelector('[data-ldo-'+k+']');
  const name=isBatch?'原图 · '+scenes.length+' 个工况':'原图 · 当前场景';
  box.innerHTML=`<div class="meterHead"><div><small>RC LAB　/　直流工作点　·　线性稳压器</small>
   <h2 id="ldoHeading">稳压与压差</h2></div><button data-ldo-close>关闭</button></div>
   <div class="meterBody"><div class="ldoControls"><label>稳压器<select data-ldo-part>${list.map(x=>opt(x.id,title(x))).join('')}</select></label>
   <label>计算范围<select data-ldo-mode>${opt('circuit',name)}${opt('sweep','原图电源扫描')}${opt('bench','独立台架')}</select></label>
   <label>压差依据<select data-ldo-column></select></label>
   <label data-ldo-voltage hidden>台架输入 / V<input data-ldo-vin type="number" value="3.4" min="0" max="18" step="any"></label>
   <button data-ldo-go class="primary">重新计算</button></div>
   <div data-ldo-scan hidden></div><div data-ldo-evidence></div><div role="status" data-ldo-progress></div>
   <div data-ldo-view></div></div>
   <div class="meterActions"><span data-ldo-status>独立副本 · 保留原设置</span><div class="row">
    <button data-ldo-meter disabled>按压差模型生成测点</button>
    <button data-ldo-load hidden>负载扫描网表</button><button data-ldo-export disabled>导出 JSON</button>
    <button data-ldo-report disabled>离线报告</button></div></div>`;
  document.body.append(box);box.showModal();
  let seq=0,result=null,readScan=null,selection=null,sample=null,priorColumn='typ',exportId=0;
  el('part').value=preferred.id;
  el('mode').value=['bench','sweep'].includes(initial.mode)?initial.mode:'circuit';
  const device=()=>list.find(x=>x.id===el('part').value);
  const isBench=()=>el('mode').value==='bench';
  const isSweep=()=>el('mode').value==='sweep';
  const reset=()=>{
   seq++;result=selection=sample=null;el('progress').textContent='';el('view').replaceChildren();el('go').disabled=!device().sheet;
   el('report').disabled=el('export').disabled=el('meter').disabled=el('load').disabled=true;
   el('report').textContent=isSweep()?'导出扫描报告':!isBench()&&device().sheet?.columns.includes('max')?'导出双列报告':'离线报告';
   el('voltage').hidden=!isBench();el('load').hidden=!isBench()&&!isSweep();el('meter').hidden=isBench();
   el('scan').hidden=!isSweep()||!device().sheet;
   el('meter').textContent=isSweep()?'本点测点表':'按压差模型生成测点';
   el('load').textContent=isSweep()?'本点网表':'负载扫描网表';
   el('status').textContent=isSweep()?'按实际供电路径逐点求解 · 保留原工况':isBench()?'仅运行台架，未加载原图的外围与负载':'只对照原始工况 · 保留图纸和手填设置'
  };
  function prepare(first=false,modeChanged=false){
   const sheet=device().sheet;
   const options=[...(sheet?.columns||[])];
   if(isSweep()&&options.includes('max'))options.unshift('both');
   const col=first?initial.column:modeChanged?(isSweep()?options[0]:priorColumn):el('column').value;
   el('column').innerHTML=options.map(x=>opt(x,columnName(x))).join('');
   if(options.includes(col))el('column').value=col;
   const unavailable=!!(sheet&&col&&!options.includes(col));
   if(unavailable){
    el('column').insertAdjacentHTML('afterbegin',opt('','请选择压差列'));
    el('column').value='';
   }
   el('column').disabled=!sheet||(!unavailable&&options.length<2);
   if(sheet){el('vin').min=sheet.vin_min_V;el('vin').max=sheet.vin_max_V}
   if(!modeChanged||!readScan)readScan=sheet?RCLdoSweep.form(el('scan'),input,device()):null;
  }
  async function calculate(){
   reset();const cur=++seq,good=()=>cur===seq&&box.open;
   const target=device(),column=el('column').value,benchMode=isBench(),scanMode=isSweep();
   if(!scanMode&&column)priorColumn=column;
   if(target.sheet&&!column){
    el('evidence').innerHTML=note('该型号没有所选压差列。请重新选择手册中可用的列。','problem');
    el('go').disabled=true;
    return;
   }
   el('evidence').innerHTML=scanMode&&target.sheet?details('手册依据 · '+title(target)+' · '+columnName(column),evidence(target,column)):evidence(target,column);
   if(!target.sheet)return;
   el('go').disabled=true;el('progress').textContent=scanMode?'正在逐点复算电压和电流，并缩小门限区间…':benchMode?'正在下扫输入电压并提取 98% 交点…':'正在重算理想工况和压差模型，核对输入电流与各支路…';
   try{
    const q=scanMode?{...input,mode:'sweep',scan:readScan()}:benchMode?{mode:'bench',revision:data.revision,volts:el('vin').valueAsNumber}:input;
    const r=await api('static_regulation',{...q,model:{part:target.id,column}});
    if(!good())return;
    el('progress').textContent='';
    if(scanMode)RCLdoSweep.render(el('view'),r,(s,p)=>{
     if(!good())return;
     exportId++;sample=p;selection=p.solved?RCLdoSweep.pointRequest(r,s,p):null;
     el('meter').disabled=el('load').disabled=!selection;
     el('status').textContent=clean(r.request.scan.source)+' '+unit(p.source_V,'V',9)+' · '+columnName(s.column)+(selection?'':' · 未采用')
    });
    else if(benchMode){bench(el('view'),r);el('load').disabled=false}
    else{circuit(el('view'),r);el('meter').disabled=false}
    result=r;el('report').disabled=el('export').disabled=false;return r
   }catch(e){if(good()){el('progress').textContent='';el('view').innerHTML=note(e.message,'critical')}}
   finally{if(good())el('go').disabled=false}
  }
  box.onclose=()=>{seq++;box.remove()};
  el('close').onclick=()=>box.close();
  el('part').onchange=()=>{prepare();calculate()};
  el('mode').onchange=()=>{prepare(false,true);calculate()};
  el('column').onchange=el('go').onclick=calculate;
  el('scan').oninput=e=>{if(e.target.type!=='file'){reset();el('progress').textContent='扫描设置已更改，请重新计算。'}};
  el('scan').onchange=async e=>{
   const file=e.target.files?.[0];if(!file)return;
   e.target.value='';const token=seq;
   try{
    if(file.size>32*1024*1024)throw Error('扫描记录过大，请使用原始导出的 JSON。');
    const text=await file.text();
    if(!box.open||token!==seq)return;
    const record=JSON.parse(text.replace(/^\uFEFF/,''));
    const {device:target,column,cfg}=RCLdoSweep.replay(record,input,list,data.revision);
    el('part').value=target.id;prepare();el('column').value=column;
    for(const [id,v] of Object.entries({source:cfg.source,low:cfg.low_V,high:cfg.high_V,minimum:cfg.minimum_V,count:cfg.points}))
     el('scan').querySelector('[data-scan-'+id+']').value=v;
    const recalculated=await calculate();
    if(box.open&&recalculated&&result===recalculated)el('progress').textContent=result.fingerprint===record.fingerprint?
      '已核对图纸、原工况和扫描设置，全部读数均由本机重新求解。':'记录摘要不一致，请核对手册和扫描设置。下方为本次重新计算的结果。'
   }catch(err){
    if(box.open&&token===seq)el('progress').textContent=err instanceof SyntaxError?'扫描记录不是有效的 JSON。':err.message
   }
  };
  el('scan').onkeydown=e=>{if(e.key==='Enter'&&e.target.tagName==='INPUT')calculate()};
  el('vin').oninput=()=>{reset();el('progress').textContent='输入已更改，请重新计算。'};
  el('vin').onkeydown=e=>{if(e.key==='Enter')calculate()};
  el('export').onclick=()=>{if(result)download('RC-Lab-ldo-'+el('mode').value+'-'+el('column').value+'.json',result)};
  el('report').onclick=async()=>{
   if(!result)return;
   const cur=seq,good=()=>cur===seq&&box.open,btn=el('report'),caption=btn.textContent;
   btn.disabled=true;btn.textContent='正在生成…';el('progress').textContent='';
   try{
    const file=await portable(result,input);
    if(good())download(file.name,file.html,'text/html;charset=utf-8')
   }catch(e){if(good())el('progress').textContent=e.message}
   finally{if(good()){btn.disabled=false;btn.textContent=caption}}
  };
  el('load').onclick=async()=>{
   if(result?.sweep)return download('RC-Lab-load-'+n(result.volts)+'V-'+result.column+'.cir',result.sweep.netlist,'text/plain');
   if(!selection)return;
   const id=++exportId,cur=seq,good=()=>cur===seq&&id===exportId&&box.open;
   el('load').disabled=true;el('progress').textContent='';
   try{
    const r=await api('static_regulation',selection);
    if(!good())return;
    const c=r.cases[0],v=selection.scenario.sources.find(s=>s.net===result.request.scan.source).volts;
    if(!c.solved)throw Error(c.blocked);
    if(r.revision!==result.revision||JSON.stringify(r.device.sheet)!==JSON.stringify(result.device.sheet)||
       ['vin_V','out_V','output_mA'].some(k=>Math.abs(c.coupled[k]-sample[k])>1e-7))
     throw Error('网表复算与扫描点不一致，请重新扫描。');
    download('RC-Lab-point-'+selection.model.column+'-'+n(v,9)+'V.cir',c.after.netlist,'text/plain')
   }catch(e){if(good())el('progress').textContent=e.message}
   finally{if(good())el('load').disabled=false}
  };
  el('meter').onclick=()=>{
   if(selection)RCMeter.open(data,{scenario:selection.scenario,regulation:selection.model},'ldo');
   else if(result?.request&&!isSweep())RCMeter.open(data,{...input,regulation:result.request.model},'ldo')
  };
  prepare(true);calculate()
 }
 return {open,archive}
})();
