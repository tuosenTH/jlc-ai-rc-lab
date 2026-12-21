'use strict';
// The same renderer runs in the workbench and in a completely offline export.
const RCLdoSweep=(()=>{
 const columns={typ:'典型值',max:'最大值列'};
 const state={regulated:'维持标称',knee:'稳压拐点',dropout:'退出稳压',blocked:'停算'};
 const short=v=>String(v||'').replace(/^s_[0-9a-f]{24,}:/i,'');
 const format=(v,u='',n=7)=>Number.isFinite(v)?num(v,n)+(u?' '+u:''):'—';
 const keys=['nominal','percent98','minimum'];
 const metrics={out_V:'输出电压 / V',output_mA:'负载电流 / mA',margin_mV:'稳压余量 / mV',
   path_mV:'供电路径压降 / mV',loss_mW:'器件耗散 / mW'};
 const lineColor=col=>col==='typ'?'#007a72':'#974603';
 const option=(v,name)=>`<option value="${esc(v)}">${esc(name)}</option>`;
 const getCases=input=>input.matrix?.cases||[{name:'当前场景',scenario:input.scenario}];
 function form(host,input,device){
  const cases=getCases(input);
  const inputs=[...new Set(cases.flatMap(c=>c.scenario.sources
    .filter(s=>!s.owner&&s.role!=='signal'&&s.net!==c.scenario.ground).map(s=>s.net)))];
  const plan=inputs.length===1?inputs[0]:inputs.includes(device.ports.supply)?device.ports.supply:'';
  const limits=(input.matrix?.targets||[]).filter(t=>t.metric==='node_V'&&t.net===device.ports.out&&Number.isFinite(t.min));
  const target=device.sheet.target_V;
  const min=limits.length?Math.max(...limits.map(t=>t.min)):Number((.98*target).toPrecision(8));
  const field=(id,name,value)=>`<label>${name}<input type="number" step="any" min="0" max="1000" data-scan-${id} value="${num(value,9)}"></label>`;
  host.innerHTML=`<div class="sweepInputs">
    <label>外部电源<select data-scan-source>${inputs.length===1?'':option('',inputs.length?'请选择电源':'未设外部电源')}
    ${inputs.map(net=>option(net,short(net))).join('')}</select></label>
    ${field('low','起点 / V',target-.3)}${field('high','终点 / V',target+.3)}
    ${field('minimum','输出下限 / V',min)}
    <label>等距点数<input data-scan-count type="number" min="3" max="101" step="1" value="25"></label>
   </div><div class="sweepTop"><p>${limits.length?'下限取自该输出的工况要求，多个下限取较高值。':'未找到输出下限，预填标称输出的 98%，可自行调整。'}
    仅替换副本中的供电电压，门限附近自动加密。</p>
    <button data-scan-open>导入扫描记录并复算</button><input data-scan-file type="file" hidden accept=".json,application/json"></div>`;
  const fieldEl=k=>host.querySelector('[data-scan-'+k+']');
  fieldEl('source').value=plan;
  fieldEl('open').onclick=()=>fieldEl('file').click();
  return ()=>{
   const source=fieldEl('source').value;
   if(!source)throw Error(inputs.length?'请选择要扫描的外部电源。':'工况中尚未设置外部电源，请先补充供电条件。');
   const read=k=>fieldEl(k).valueAsNumber;
   const cfg={source,low_V:read('low'),high_V:read('high'),minimum_V:read('minimum'),points:read('count')};
   if(!['low','high','minimum','count'].every(k=>fieldEl(k).value&&fieldEl(k).checkValidity())
       ||cfg.low_V<1e-6||cfg.high_V-cfg.low_V<.001-1e-12)
    throw Error('请填写正向扫描区间，跨度至少 1 mV。输出下限须非负，等距点数为 3 至 101 的整数。');
   return cfg
  }
 }
 function replay(record,input,list,revision){
  const request=record?.request,model=request?.model,cfg=request?.scan;
  if(record?.format!=='rc-lab-ldo-sweep-v1'||record.revision!==revision||request?.mode!=='sweep')
   throw Error('请使用当前图纸版本导出的扫描 JSON。');
  const stable=x=>JSON.stringify(x,(_,v)=>v&&typeof v==='object'&&!Array.isArray(v)?
    Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
  const context=q=>q.matrix?{matrix:{...q.matrix,cases:q.matrix.cases.map(c=>({notes:[],...c}))}}:{scenario:q.scenario};
  if(stable(context(request))!==stable(context(input)))throw Error('原工况或读数要求与记录不同。请先打开对应的复算项目。');
  const device=list.find(d=>d.id===model?.part);
  if(!device?.sheet||!(device.sheet.columns.includes(model.column)||model.column==='both'&&device.sheet.columns.includes('max')))
   throw Error('该稳压器或手册列不可用，请核对图纸和型号。');
  if(!cfg||typeof cfg.source!=='string'||!['low_V','high_V','minimum_V','points'].every(k=>Number.isFinite(cfg[k])))
   throw Error('扫描设置不完整，请重新导出。');
  return {device,column:model.column,cfg}
 }
 function pointRequest(r,s,p){
  const source=r.request.scan.source;
  const base=getCases(r.request)[r.groups[s.group].indices[0]].scenario;
  const scenario=structuredClone(base);
  const hits=scenario.sources.filter(v=>v.net===source&&!v.owner&&v.role!=='signal');
  if(!p.solved||hits.length!==1)throw Error('此点没有可复算的正向工作点。');
  hits[0].volts=p.source_V;
  return {scenario,model:{part:r.device.id,column:s.column}}
 }
 function csv(r){
  const quote=v=>{
   if(v==null)return '';
   if(typeof v==='number')return String(v);
   const s=String(v);
   return '"'+(/^[\s\uFEFF]*[=+\-@]/.test(s)?"'":'')+s.replaceAll('"','""')+'"'
  };
  const rows=[['图纸版本','输入摘要','位号','供电网络','组号','原工况名（电压已替换）','压差列','采样','电源 / V',
    'VIN / V','VOUT / V','Iout / mA','Iin / mA','电源电流 / mA','路径压降 / mV','模型压差 / mV','稳压余量 / mV',
    '耗散 / mW','输出下限 / V','状态','达到标称','达到标称 98%','达到输出下限','最大 KCL 残差 / A',
    '原图风险项','本路缺项','说明','停算原因',...r.targets.map(t=>t.label+' / '+t.unit)]];
  for(const s of r.series)for(const p of s.points){
   rows.push([r.revision,r.fingerprint,r.device.ref,r.request.scan.source,s.group+1,r.groups[s.group].names.join('、'),
    columns[s.column],p.kind==='grid'?'等距':'加密',p.source_V,p.vin_V,p.out_V,p.output_mA,p.input_mA,p.source_mA,
    p.path_mV,p.drop_mV,p.margin_mV,p.loss_mW,r.request.scan.minimum_V,state[p.state],
    ...keys.map(k=>p.solved?(p.meets[k]?'是':'否'):''),
    p.kcl_A,p.risk,p.missing_refs?.join('、'),p.cautions?.join(' '),p.blocked,...r.targets.map((t,i)=>p.checks?.[i]?.value)])
  }
  return '\uFEFF'+rows.map(row=>row.map(quote).join(',')).join('\r\n')+'\r\n'
 }
 function interval(e){
  return `${e.rising?'':'↓ '}${e.low_V.toFixed(6)} – ${e.high_V.toFixed(6)}${e.refined?'':'（粗）'}`
 }
 function gateText(t){
  if(t.edges.length===1)return interval(t.edges[0]);
  return ({above:'采样点均达到',below:'采样点均不足',multiple:t.edges.length+' 处变化',
           gaps:'部分停算，未定位',unknown:'无有效点'})[t.status]
 }
 function plot(host,r,s,metric,move){
  const cfg=r.request.scan,siblings=r.series.filter(v=>v.group===s.group);
  const points=siblings.flatMap(a=>a.points.filter(v=>v.solved));
  const svg=host.querySelector('svg');
  if(!points.length){
   svg.hidden=true;svg.style.display='none';svg.replaceChildren();svg.onclick=null;
   host.querySelector('[data-scan-empty]').hidden=false;
   return ()=>{}
  }
  svg.hidden=false;svg.style.display='';host.querySelector('[data-scan-empty]').hidden=true;
  const W=host.clientWidth<500?450:780,H=W===450?270:290,L=67,R=34,T=35,B=48;
  const target=r.device.sheet.target_V;
  const levels=metric==='out_V'?[[cfg.minimum_V,'下限'],[.98*target,'98%']]:metric==='margin_mV'?[[0,'稳压拐点']]:[];
  const values=points.map(p=>p[metric]);
  let lo=Math.min(...values),hi=Math.max(...values);
  const pad=Math.max((hi-lo)*.15,metric==='out_V'?.01:Math.abs(hi)*.015,.001);
  lo-=pad;hi+=pad;
  const x=v=>L+(v-cfg.low_V)/(cfg.high_V-cfg.low_V)*(W-L-R);
  const y=v=>H-B-(v-lo)/(hi-lo)*(H-T-B);
  const mark=(x1,y1,x2,y2,cls='')=>`<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" class="${cls}"/>`;
  const text=(a,b,v,anchor='middle')=>`<text x="${a}" y="${b}" text-anchor="${anchor}">${esc(v)}</text>`;
  const labels=[];
  for(let i=0;i<=4;i++){
   const xv=cfg.low_V+(cfg.high_V-cfg.low_V)*i/4,yv=lo+(hi-lo)*i/4;
   labels.push(mark(x(xv),T,x(xv),H-B),mark(L,y(yv),W-R,y(yv)),
     text(x(xv),H-B+22,num(xv,7)),text(L-8,y(yv)+5,num(yv,5),'end'))
  }
  const path=series=>{
   const color=lineColor(series.column);
   let d='',pen=false,circles='';
   for(const p of series.points){
    if(!p.solved){pen=false;continue}
    const a=x(p.source_V).toFixed(3),b=y(p[metric]).toFixed(3);
    d+=(pen?'L':'M')+a+' '+b;pen=true;
    if(p.kind==='grid'||series.points.length===1)circles+=`<circle cx="${a}" cy="${b}" r="${series===s?2.4:1.7}" fill="${color}"/>`
   }
   return `<g opacity="${series===s?1:.7}"><path data-scan-line="${series.column}" d="${d}" stroke="${color}" stroke-width="${series===s?2.8:1.9}" ${series.column==='max'?'stroke-dasharray="7 4"':''} fill="none"/>${circles}</g>`
  };
  const holes=s.points.filter(p=>!p.solved).map(p=>mark(x(p.source_V),H-B-4,x(p.source_V),H-B+4,'hole')).join('');
  svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
  svg.setAttribute('aria-label',short(cfg.source)+' 电压与'+metrics[metric]+'的关系');
  svg.innerHTML=`${text(L,17,metrics[metric],'start')}${labels.join('')}${text(W-R,H-2,'外部电源 / V','end')}
   ${levels.filter(([v])=>lo<=v&&v<=hi).map(([v,label])=>mark(L,y(v),W-R,y(v),label==='下限'?'cut':'ref')).join('')}
   ${siblings.filter(b=>b!==s).concat(s).map(path).join('')}${holes}
   ${mark(0,T,0,H-B,'reader')}<circle data-dot r="6.2" fill="${lineColor(s.column)}" stroke="white" stroke-width="2"/>`;
  svg.onclick=e=>{
   const m=svg.getScreenCTM();if(!m)return;
   const a=new DOMPoint(e.clientX,e.clientY).matrixTransform(m.inverse()).x;
   let j=0;
   for(let i=1;i<s.points.length;i++)if(Math.abs(x(s.points[i].source_V)-a)<Math.abs(x(s.points[j].source_V)-a))j=i;
   move(j)
  };
  const bar=svg.querySelector('.reader'),dot=svg.querySelector('[data-dot]');
  return i=>{
   const p=s.points[i],cx=x(p.source_V);
   for(const attr of ['x1','x2'])bar.setAttribute(attr,cx);
   dot.style.display=p.solved?'':'none';
   if(p.solved){dot.setAttribute('cx',cx);dot.setAttribute('cy',y(p[metric]))}
  }
 }
 function shared(r,gates){
  const gate=r.common.minimum;
  if(r.series.length<2)return '';
  const name=i=>`第 ${r.series[i].group+1} 组 · ${columns[r.series[i].column]}`;
  const volts=v=>v.toFixed(6)+' V';
  const grid=keys.map((k,j)=>{
   const event=r.common[k];
   if(!event.checks)return `<p><b>${gates[j]}</b>　${esc(event.reason)}</p>`;
   const heads=['工况与手册列',volts(event.low_V)+' 时的输出',volts(event.high_V)+' 时的输出'];
   const value=(v,ok)=>`${format(v,'V',8)}　${ok?'达到':'不足'}`;
   return `<p><b>${gates[j]}</b></p>`+table(heads,event.checks.map(t=>[
    name(t.series),value(t.low_out_V,t.low_met),value(t.high_out_V,t.high_met)]))
  }).join('');
  const warn=r.counts.risk?'部分工作点存在原图风险，请结合单点提示核对。':'';
  const summary=gate.checks?
   `<b>${esc(short(r.request.scan.source))}　${volts(gate.low_V)} – ${volts(gate.high_V)}</b>
    <span>输出下限 ${num(r.request.scan.minimum_V)} V</span>
    <p>低端仍有 ${gate.limiting.map(name).join('、')} 未达到，升至高端时 ${r.series.length} 条曲线均达到。只核对已建模支路的输出电压。${warn}</p>`:
   `<b>各组共同下限</b><span>${num(r.request.scan.minimum_V)} V</span><p>${esc(gate.reason)}</p>`;
  return `<div class="sweepShared" data-scan-common>${summary}
   ${details('查看各组在相同电源电压下的读数',grid+
    `<p>复用已算出的端点，另外复算 ${r.counts.confirmations} 个点。各条件只核对区间两端，不能排除采样间的反向变化。</p>`)}</div>`
 }
 function render(host,r,onSelect){
  const {scan}=r.request,c=r.counts,rail=short(scan.source),target=r.device.sheet.target_V;
  const gates=[`标称 ${num(target)} V`,`98% · ${num(.98*target)} V`,`下限 ${num(scan.minimum_V)} V`];
  const row=(s,i)=>{
   const names=r.groups[s.group].names;
   return `<div class="sweepRow" data-scan-row="${i}">
     <button class="scanChoose" data-scan-pick="${i}"><b>第 ${s.group+1} 组 · ${columns[s.column]}</b>
       <span>${esc(names[0])}${names.length>1?' 等 '+names.length+' 个工况':''}</span></button>
     ${keys.map((k,j)=>`<button data-scan-gate="${i}-${k}" aria-label="${esc('第 '+(s.group+1)+' 组'+columns[s.column]+'，'+gates[j]+'，'+gateText(s.gates[k]))}"><span>${gates[j]}</span>${gateText(s.gates[k])}</button>`).join('')}
     <span class="${s.blocked?'scanWarn':''}">${s.solved} / ${s.points.length}${s.limited?' · 粗区间':''}</span>
    </div>`
  };
  host.innerHTML=`<section class="sweepResult">
    <div class="sweepTop"><div><h3>${esc(rail)} 的电压门限区间 · V</h3>
    <p>${c.cases} 个工况合并为 ${c.groups} 组，${c.grid} 个等距点，${c.extra} 个加密点。${c.blocked?c.blocked+' 个点停算。':''}原工况名中的电压已替换。</p></div>
    <button data-scan-csv>导出逐点 CSV</button></div>
    ${shared(r,gates)}
    <div class="sweepOverview">
     <div class="sweepRow sweepHeader"><span>原工况与手册列</span>${gates.map(t=>`<span>${t}</span>`).join('')}<span>有效点 / 总数</span></div>
     ${r.series.map(row).join('')}
    </div>
    <p class="scanHint">点击区间查看两端读数。区间表示电源由低到高时相邻点的变化，↓ 表示从达到变为不足。加密区间宽度最多 ${num(r.resolution_V*1000)} mV，粗区间除外。停算处断开。</p>
    <div class="sweepSplit">
     <div class="sweepGraph">
      <div class="sweepTop"><h3 data-scan-title></h3><select aria-label="纵轴读数" data-scan-metric>${Object.entries(metrics).map(a=>option(...a)).join('')}</select></div>
      <div data-scan-legend></div><div data-scan-plot>
        <svg role="img" class="sweepPlot"></svg><div data-scan-empty hidden>当前组没有有效读数，请查看停算原因。</div></div>
      <div class="sweepSlider"><button aria-label="上一采样点" data-scan-prev>−</button>
       <input type="range" min="0" step="1" aria-label="沿供电电压查看采样点" data-scan-slider>
       <button aria-label="下一采样点" data-scan-next>＋</button></div>
      <div data-scan-edges></div>
     </div>
     <div class="ldoCase sweepCase" aria-live="polite" data-scan-point></div>
    </div>
    <div data-scan-context></div>
    <p class="ldoScope">${esc(r.scope)}</p>
   </section>`;
  const $=k=>host.querySelector('[data-scan-'+k+']');
  $('csv').onclick=()=>download('RC-Lab-sweep-'+r.fingerprint.slice(0,10)+'.csv',csv(r),'text/csv;charset=utf-8');
  const slider=$('slider'),metric=$('metric'),graph=$('plot');
  let active=0,index=0,cursor=()=>{};
  function move(i){
   const s=r.series[active],p=s.points[i];
   index=i;slider.value=i;cursor(i);
   $('prev').disabled=i===0;$('next').disabled=i===s.points.length-1;
   const lead=rail+' '+format(p.source_V,'V',9);
   slider.setAttribute('aria-valuetext',lead+'，'+(p.solved?format(p[metric.value],metrics[metric.value].split(' / ')[1]):'停算'));
   const facts=[['芯片 VIN',format(p.vin_V,'V')],['输入路径压降',format(p.path_mV,'mV')],
     ['负载电流',format(p.output_mA,'mA')],['静态电流',p.iq_mA==null?'未计':format(p.iq_mA*1000,'µA')],
     ['模型压差',format(p.drop_mV,'mV')],['稳压余量',format(p.margin_mV,'mV')],
     ['器件耗散',format(p.loss_mW,'mW')],['外部电源电流',format(p.source_mA,'mA')]];
   if(p.enable_V!=null)facts.push(['使能端',format(p.enable_V,'V')]);
   if(p.source_margin_mA!=null)facts.push(['外部电流余量',format(p.source_margin_mA,'mA')]);
   const outside=p.solved?r.targets.map((t,j)=>`${t.label}　${format(p.checks[j].value,t.unit)}　${({inside:'范围内',outside:'越界',unknown:'无读数'})[p.checks[j].status]}`):[];
   const info=p.solved?`<div class="sweepValue">${format(p.out_V,'V',8)} <span>${p.meets.minimum?'达到':'低于'} ${num(scan.minimum_V)} V</span></div>
     <dl class="ldoFacts">${facts.map(([a,b])=>`<div><dt>${a}</dt><dd>${b}</dd></div>`).join('')}</dl>
     ${p.cautions.map(x=>`<p>${esc(x)}</p>`).join('')}
     ${p.missing_refs.length?`<p class="scanWarn">本路未计入 ${esc(p.missing_refs.join('、'))}</p>`:''}
     ${outside.length?details('原工况的读数要求',outside.map(v=>'<p>'+esc(v)+'</p>').join('')):''}
     ${p.risk?details('原图风险 '+p.risk+' 项'+(p.risk>p.alerts.length?'（列出前五项）':''),p.alerts.map(v=>`<p>${esc(v.ref)}　${esc(v.reason)}</p>`).join('')):''}
     <button data-scan-request>下载本点复算输入</button>`:note(p.blocked,'problem');
   $('point').innerHTML=`<div class="sweepTop"><h3>${esc(lead)}</h3><b>${state[p.state]}</b></div>
     <p>${columns[s.column]} · 第 ${i+1} / ${s.points.length} 点 · ${p.kind==='grid'?'等距采样':'门限加密'}</p>${info}`;
   if(p.solved)$('request').onclick=()=>download('RC-Lab-sweep-point-'+s.column+'-'+(s.group+1)+'-'+(i+1)+'.json',pointRequest(r,s,p));
   for(const b of host.querySelectorAll('[data-edge-point]'))b.setAttribute('aria-pressed',String(+b.dataset.edgePoint===i));
   onSelect?.(s,p)
  }
  function redraw(){
   const s=r.series[active];
   $('legend').innerHTML=r.series.filter(v=>v.group===s.group).map(v=>`<span class="legend-${v.column}">${columns[v.column]}</span>`).join('')+
    (metric.value==='out_V'?`<span class="legend-min">下限 ${num(scan.minimum_V)} V</span><span class="legend-ref">98% · ${num(.98*target)} V</span>`:'')+
    (s.blocked?'<span class="scanWarn">有停算点</span>':'');
   cursor=plot(graph,r,s,metric.value,move);
   move(index)
  }
  function pick(i,key,scroll=false){
   active=i;const s=r.series[i];
   for(const a of host.querySelectorAll('[data-scan-row]')){
    const selected=+a.dataset.scanRow===i;
    a.classList.toggle('isActive',selected);
    a.querySelector('[data-scan-pick]').setAttribute('aria-pressed',String(selected))
   }
   $('title').textContent='第 '+(s.group+1)+' 组 · '+columns[s.column];
   const edges=keys.flatMap((k,j)=>s.gates[k].edges.map(e=>{
    const point=n=>`<button data-edge-point="${n}">${format(s.points[n].source_V,'V',9)}</button>`;
    return `<div><span>${gates[j]}${e.refined?'':' · 粗区间'}</span>${point(e.left)}<span>${e.rising?'↗':'↘'}</span>${point(e.right)}</div>`
   }));
   $('edges').innerHTML=edges.length?edges.join(''):'<p>所选列没有相邻有效点跨过门限。</p>';
   for(const a of host.querySelectorAll('[data-edge-point]'))a.onclick=()=>move(+a.dataset.edgePoint);
   const group=r.groups[s.group],cases=getCases(r.request);
   const notes=group.indices.map(j=>`<p><b>${esc(cases[j].name)}</b>　${esc((cases[j].notes||[]).join(' '))}</p>`).join('');
   $('context').innerHTML=details('第 '+(s.group+1)+' 组的原工况与假设',notes)+
    (s.blocked?details('停算记录 · '+s.blocked+' 点',s.points.filter(p=>!p.solved).map(p=>`<p>${format(p.source_V,'V',9)}　${esc(p.blocked)}</p>`).join('')):'');
   slider.max=s.points.length-1;
   const edge=s.gates[key||'minimum'].edges[0];
   index=edge?(edge.rising?edge.right:edge.left):Math.max(0,s.points.findIndex(p=>p.solved));
   redraw();
   if(scroll)host.querySelector('.sweepSplit').scrollIntoView({block:'nearest'})
  }
  slider.oninput=()=>move(+slider.value);
  $('prev').onclick=()=>move(index-1);$('next').onclick=()=>move(index+1);
  metric.onchange=redraw;
  for(const b of host.querySelectorAll('[data-scan-pick]'))b.onclick=()=>pick(+b.dataset.scanPick,null,true);
  for(const b of host.querySelectorAll('[data-scan-gate]'))b.onclick=()=>{
   const [i,k]=b.dataset.scanGate.split('-');pick(+i,k,true)
  };
  pick(Math.max(0,r.series.findIndex(s=>s.solved)));
  const observer=new ResizeObserver(()=>{
   if(!graph.isConnected){observer.disconnect();return}
   const view=graph.querySelector('svg').viewBox.baseVal.width;
   if(view&&view!==(graph.clientWidth<500?450:780))redraw()
  });
  observer.observe(graph)
 }
 return {form,replay,render,pointRequest,csv}
})();
