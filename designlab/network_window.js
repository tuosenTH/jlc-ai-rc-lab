'use strict';
// Also embedded in self-contained offline reports. Only live runs use the API.
const RCWindow=(()=>{
 const format='rc-lab-network-window-v1',h=esc;
 const status={inside:'满足',outside:'越界',unknown:'待核',blocked:'停算'};
 const symbol={inside:'✓',outside:'×',unknown:'?',blocked:'—'};
 const col={typ:'典型值',max:'最大值列',ideal:'原边界',external:'外部电源',signal:'信号'};
 const short=s=>String(s??'').replace(/^s_[0-9a-f]{24,}:/i,'');
 const fmt=(x,n=8)=>Number.isFinite(x)?num(x,n):'—';
 const volts=x=>fmt(x,8)+' V';
 const id=r=>'RC-Lab-window-'+r.fingerprint.slice(0,10);
 const modelList=(r,j)=>j?r.request.alternate:r.request.models;
 const group=j=>j?'B':'A';
 function msg(p){
  const issues=p.violations.map(x=>{
   const scale=x.unit==='V'&&x.gap<1;
   return short(x.label)+(x.side==='min'?'低于下限 ':'超过上限 ')+fmt(x.gap*(scale?1000:1),4)+' '+(scale?'mV':x.unit)
  });
  return [...(issues.length?issues:p.failures),...p.unknown].join('、')
 }
 const label=t=>group(t.group)+' · '+t.name;
 const caption=(r,j)=>modelList(r,j).map((m,k)=>r.devices[k].ref+' '+col[m.column]).join('，')||'原边界';
 const modelNote=r=>[0,...(r.request.alternate?[1]:[])].map(j=>group(j)+'　'+caption(r,j)).join('　　 ');
 const spec=t=>[t.spec.min!=null?'≥ '+fmt(t.spec.min)+' '+t.unit:'',t.spec.max!=null?'≤ '+fmt(t.spec.max)+' '+t.unit:''].filter(Boolean).join('，');
 const scanned=(r,i)=>r.coarse.includes(i)?'初始':'补算';
 const mark=s=>`<span class="nwMark nw-${s}">${symbol[s]} ${status[s]}</span>`;
 const heading=p=>p.status==='inside'?'全部满足已设项':p.status==='blocked'?'含停算工况':p.status==='unknown'?'有待核项':'存在越界';
 function csv(r){
  const rows=[['电源','供电 V','采样','共同判断','原工况序号','原工况名','方案','手册列','要求维持稳压','判断','原因','提示','未计入','退出稳压','外部输入 mW',
   '电源轨','来源','依据','输出 V','输出 mA','电流上限 mA','电流余量 mA','稳压余量 mV','输入 V','路径压降 mV','器件耗散 mW',
   ...r.targets.flatMap(t=>[t.label+' / '+t.unit+'（'+spec(t)+'）',t.label+' 判读']),'记录指纹']];
  for(const [i,x] of r.axis.entries())for(const t of r.tracks){
   const p=t.samples[i];
   for(const s of p.stages.length?p.stages:[{}]){
    rows.push([r.request.scan.source,x,scanned(r,i),status[r.common.samples[i].status],t.case_index+1,t.name,group(t.group),
     caption(r,t.group),r.request.scan.regulated?'是':'否',status[p.status],msg(p),p.cautions.join('、'),p.missing.join('、'),p.dropout.join('、'),p.input_mW,
     s.net,s.ref,col[s.basis],s.volts,s.mA,s.limit_mA,s.margin_mA,s.margin_mV,s.input_V,s.path_mV,s.loss_mW,
     ...r.targets.flatMap((t,k)=>[p.checks[k]?.value,status[p.checks[k]?.status]]),r.fingerprint])
   }
  }
  function cell(x){
   if(typeof x==='number')return String(x);
   let s=String(x??'').replace(/[\x00-\x1f\x7f]/g,' ');
   if(/^[\s\ufeff]*[=+\-@']/.test(s))s="'"+s;
   return '"'+s.replaceAll('"','""')+'"'
  }
  return '\ufeff'+rows.map(line=>line.map(cell).join(',')).join('\r\n')+'\r\n'
 }
 function edgeView(r,edges,j=-1){
  return edges.map(e=>{
   const k=e.entering?e.left:e.right;
   const affected=j<0?r.common.samples[k].affected:[j];
   const causes=affected.map(n=>label(r.tracks[n])+' · '+msg(r.tracks[n].samples[k])).join('；');
   const button=i=>`<button data-nw-jump="${i}" data-row="${affected[0]}" class="nw-${i===k?'outside':'inside'}">
    ${i===k?'越界':'满足'} ${volts(r.axis[i])}</button>`;
   return `<div class="nwEdge"><div><b>${e.entering?'进入':'离开'}</b>${button(e.left)}<span>至</span>${button(e.right)}
    <small>间隔 ${fmt(1000*(e.high_V-e.low_V),4)} mV${e.resolved?'':' · 未达精度'}</small></div>
    <p>${h(causes)}</p></div>`
  }).join('')
 }
 function summary(r){
  const c=r.counts,a=r.common,scan=r.request.scan;
  const span=a.spans.map(x=>x.start===x.end?volts(x.low_V):volts(x.low_V)+' 至 '+volts(x.high_V)+'（'+(x.end-x.start+1)+' 点）');
  const unmodeled=Math.max(...r.tracks.flatMap(t=>t.samples.map(p=>p.missing.length)));
  const ideal=[...new Set(r.tracks.flatMap(t=>t.samples.flatMap(p=>p.stages.filter(s=>s.basis==='ideal').map(s=>s.ref))))];
  const warning=[ideal.length?'保留原边界　'+ideal.join('、'):'',unmodeled?'单点最多有 '+unmodeled+' 项支路未计入':''].filter(Boolean).join('。');
  const limits=r.targets.map(t=>short(t.label)+' '+spec(t)).join('　 /　 ');
  return `<div class="nwIntro"><div class="pnLine"><h3>${h(short(scan.source))} · 共同满足的采样点</h3>
   <small>${c.tracks} 组对照，${scan.points} 个初始电压，补算 ${c.extra} 个电压，${c.blocked} 个工作点停算</small></div>
   <p class="nwRange">${span.length?span.join('、'):'未找到共同满足点'}</p>
   <p>${h(modelNote(r))}</p>
   <small>${scan.regulated?'要求所选稳压器维持标称或处于拐点':'允许退出稳压'}，核对已知电流上限${r.targets.length?'及 '+r.targets.length+' 项读数要求':''}。每个输入电压均重算所有组合，不保证点间连续满足。</small>
   ${limits?`<small>${h(limits)}</small>`:''}
   ${warning?`<p class="pnAmber">${h(warning)}。请核对下方单点明细。</p>`:''}
   ${r.limited?`<p class="pnRed">已达到 ${r.max_runs} 个工作点的计算上限。未达精度的区间请缩小范围重算。</p>`:''}
   ${a.counts.blocked||a.counts.unknown?`<p class="pnAmber">有 ${a.counts.blocked} 个输入电压含停算，另有 ${a.counts.unknown} 个待核。这些点不计入共同满足点。</p>`:''}
   ${edgeView(r,a.edges)}
   </div>`
 }
 function matrix(r,j,i){
  const ids=[...new Set([...r.coarse,i])].sort((a,b)=>a-b);
  const row=(t,n)=>{
   const text=n<0?'全部已设项':label(t);
   const cells=ids.map(k=>{
    const p=t.samples[k],info=volts(r.axis[k])+' · '+text+' · '+status[p.status]+(n>=0?' '+msg(p):'');
    return `<button class="nwCell nw-${p.status}" data-nw-jump="${k}" data-row="${n}" title="${h(info)}"
     aria-label="${h(info)}" aria-pressed="${k===i&&n===j}" ${k===i?'data-cursor':''}>${n<0?status[p.status]:symbol[p.status]}</button>`
   });
   return `<span class="nwRow${n===j?' nwChosen':''}">${h(text)}</span>`+cells.join('')
  };
  return `<div class="nwMatrix" role="group" aria-label="初始采样点与选中电压，可横向滚动"><div style="--n:${ids.length}">
   <span class="nwRow">${h(short(r.request.scan.source))} / V</span>${ids.map(k=>`<button class="nwAxis" data-nw-jump="${k}" data-row="-1" title="${volts(r.axis[k])}" ${k===i?'data-cursor':''}>${fmt(r.axis[k],6)}</button>`).join('')}
   ${r.tracks.map(row).join('')}${row(r.common,-1)}</div></div>`
 }
 function point(r,j,i,live){
  const t=r.tracks[j],p=t.samples[i],v=volts(r.axis[i]);
  const checks=p.checks.map((x,k)=>{
   const item=r.targets[k];
   return `<div><span>${h(short(item.label))}　${h(spec(item))}</span><b>${fmt(x.value)} ${h(item.unit)}</b>${mark(x.status)}</div>`
  });
  const rails=p.stages.map(s=>[h(short(s.net)),h(s.ref+' · '+col[s.basis]),fmt(s.volts),fmt(s.mA),fmt(s.margin_mA),
   fmt(s.margin_mV),h(s.state||'—')]);
  const tab=p.stages.length?table(['电源轨','来源','电压 / V','电流 / mA','电流余量 / mA','稳压余量 / mV','稳压状态'],rails):'';
  const extra=[p.missing.length?'未计入 '+p.missing.length+' 项　'+p.missing.join('、'):'',
   ...p.cautions,p.dropout.length?'退出稳压　'+p.dropout.join('、'):''].filter(Boolean);
  return `<section class="nwPoint"><div class="pnLine"><h3>${h(label(t))}　${v} ${mark(p.status)}</h3><div class="pnTools">
   ${p.netlist?'<button data-nw-deck>单点网表</button>':''}${live?'<button class="primary" data-nw-meter>本点测点表</button>':''}</div></div>
   <small>${h(caption(r,t.group))}　·　工况名保留原始标注，本点仅替换 ${h(short(r.request.scan.source))} 为 ${v}。</small>
   ${msg(p)?`<p class="pnRed">${h(msg(p))}</p>`:''}${tab}
   <div class="nwChecks">${checks.join('')}</div>
   ${extra.length?`<p class="pnAmber">${h(extra.join('　·　'))}</p>`:''}
   ${p.netlist?details('查看网表与节点映射',`<pre>${h(p.netlist)}\n${h(JSON.stringify(p.node_map,null,2))}</pre>`):''}
   </section>`
 }
 function compare(r,j,i,net){
  const nets=[...new Set(r.tracks.flatMap(t=>t.samples[i].stages.map(s=>s.net)))];
  const rows=r.tracks.map((t,n)=>{
   const p=t.samples[i],s=p.stages.find(x=>x.net===net);
   const ref=t.group&&r.tracks[n-1].samples[i].stages.find(x=>x.net===net);
   const delta=ref&&s?`<small class="nwDelta">比 A ${fmt((s.volts-ref.volts)*1000,5)} mV</small>`:'';
   return `<button data-nw-jump="${i}" data-row="${n}" aria-pressed="${j===n}">
    <span>${h(label(t))}</span><b>${fmt(s?.volts)}${delta}</b><span>${fmt(s?.mA)}</span>
    ${mark(p.status)}<small>${h(msg(p)||p.cautions.join('、')||'已设项满足')}</small></button>`
  });
  return `<div class="pnLine"><h3>同一电压下的读数</h3>${nets.length?`<label>查看电源轨 <select data-nw-net>${nets.map(n=>`<option value="${h(n)}" ${n===net?'selected':''}>${h(short(n))}</option>`).join('')}</select></label>`:''}</div>
    <div class="nwCompare"><div><span>方案 · 原工况</span><span>电压 / V</span><span>电流 / mA</span><span>已设项</span><span>原因或提示</span></div>
    ${rows.join('')}</div>`
 }
 function evidence(r){
  const sources=r.devices.map(d=>{
   const s=d.sheet;
   return `<p><b>${h(d.ref+' · '+d.mpn)}</b>　${safeLink(s.url,'手册 '+s.version+' · 第 '+s.table+' 页')}　${h(s.package)}　${s.temperature_C} °C</p>
   <small>${h(s.points.map(p=>p.mA+' mA → '+d.sheet.columns.map(k=>col[k]+' '+p[k+'_mV']+' mV').join('，')).join('　'))}</small>
   <small>SHA-256　${h(s.sha256)}</small>`
  });
  return details('工况、判读范围与模型依据',`<p>${h(r.scope)}</p>${sources.join('')}
   <pre>${h(JSON.stringify(r.request,null,2))}</pre>`)
 }
 function render(root,r,openMeter=null){
  root.dispose?.();
  const edge=r.common.edges[0];
  let i=edge?(edge.entering?edge.left:edge.right):r.common.spans[0]?.start??0;
  const selectedRow=k=>{
   const x=r.common.samples[k];
   return x.affected.find(n=>r.tracks[n].samples[k].status===x.status)??x.affected[0]
  };
  let j=selectedRow(i)??0,net=r.devices.at(-1)?.ports.out;
  root.innerHTML=summary(r)+`<div class="nwLegend">初始采样与当前选点　${Object.keys(status).map(mark).join(' ')}<small>点击格子查看读数，逐点切换可见全部补算值。</small></div>
   <div data-nw-matrix></div>
   <div class="nwNav"><strong data-nw-decision></strong><div class="pnTools">
    <button data-nw-step="-1" aria-label="上一个电压">‹</button>
    <select data-nw-voltage aria-label="选择电压">${r.axis.map((v,k)=>`<option value="${k}">${volts(v)} · ${scanned(r,k)}</option>`).join('')}</select>
    <button data-nw-step="1" aria-label="下一个电压">›</button></div></div>
   <div data-nw-compare></div><div data-nw-point></div>
   <div class="pnFoot">${details('各工况的边界与满足点数',r.tracks.map((t,n)=>`<h3>${h(label(t))}　${t.counts.inside} / ${r.axis.length} 满足</h3>
    ${edgeView(r,t.edges,n)||'<small>未找到相邻的有效越界与满足点。</small>'}`).join(''))}
   ${evidence(r)}<p>${h(r.scope)}</p><small>输入与模型指纹　${h(r.fingerprint)}</small></div>`;
  const get=k=>root.querySelector('[data-nw-'+k+']');
  function center(){
   const scroller=root.querySelector('.nwMatrix');
   if(!scroller)return;
   const active=scroller.querySelector('button[aria-pressed=true]');
   const pinned=scroller.querySelector('.nwRow').offsetWidth;
   scroller.scrollLeft=active.offsetLeft+(active.offsetWidth-scroller.clientWidth-pinned)/2;
   scroller.scrollTop=active.offsetTop-scroller.clientHeight/2
  }
  function paint(){
   const target=r.tracks[j].samples[i];
   get('point').replaceChildren();
   const available=r.tracks.flatMap(t=>t.samples[i].stages);
   if(available.length&&!available.some(s=>s.net===net))net=(available.find(s=>s.basis==='typ'||s.basis==='max')||available[0]).net;
   get('matrix').innerHTML=matrix(r,j,i);
   center();
   get('voltage').value=i;
   get('decision').textContent=volts(r.axis[i])+'　'+heading(r.common.samples[i]);
   for(const btn of root.querySelectorAll('[data-nw-step]'))btn.disabled=!r.common.samples[i+Number(btn.dataset.nwStep)];
   get('compare').innerHTML=compare(r,j,i,net);
   if(get('net'))get('net').onchange=e=>{net=e.target.value;paint();get('net').focus({preventScroll:true})};
   get('point').innerHTML=point(r,j,i,!!openMeter);
   if(get('deck'))get('deck').onclick=()=>download(id(r)+'-'+(j+1)+'-'+(i+1)+'.cir',target.netlist,'text/plain');
   if(openMeter)get('meter').onclick=()=>openMeter(r.tracks[j],r.axis[i])
  }
  root.onclick=e=>{
   const btn=e.target.closest('[data-nw-jump],[data-nw-step]');
   if(!btn)return;
   if(btn.hasAttribute('data-nw-step'))i+=Number(btn.dataset.nwStep);
   else{
    i=Number(btn.dataset.nwJump);
    const row=Number(btn.dataset.row);
    j=row<0?(selectedRow(i)??j):row
   }
   const area=btn.closest('.nwCompare,.nwMatrix,.nwEdge')?.className;
   const inFoot=btn.closest('.pnFoot');
   paint();
   if(area==='nwCompare'||area==='nwMatrix'){
    root.querySelector(`.${area} [data-nw-jump="${i}"][data-row="${btn.dataset.row}"]`)?.focus({preventScroll:true})
   }
   if(inFoot||root.clientWidth<680&&area==='nwMatrix')root.querySelector('.nwNav').scrollIntoView({block:'start'})
  };
  get('voltage').onchange=e=>{i=+e.target.value;paint()};
  paint();
  const resize=new ResizeObserver(center);
  resize.observe(get('matrix'));
  window.addEventListener('resize',center);
  root.dispose=()=>{resize.disconnect();window.removeEventListener('resize',center)}
 }
 function actions(){
  return '<button data-nw-csv>逐点 CSV</button><button data-nw-json>导出 JSON</button>'
 }
 function downloads(box,r){
  box.querySelector('[data-nw-csv]').onclick=()=>download(id(r)+'.csv',csv(r),'text/csv;charset=utf-8');
  box.querySelector('[data-nw-json]').onclick=()=>download(id(r)+'.json',r)
 }
 function archive(box,r){
  box.innerHTML=`<div class="pnHeader"><div><small>RC Lab　离线直流仿真 · 未经实测</small><h1>多工况电压对照</h1></div><div class="pnTools">${actions()}</div></div><div class="pnInner" data-nw-report></div>`;
  downloads(box,r);
  render(box.querySelector('[data-nw-report]'),r)
 }
 async function portable(r){
  const [base,css,helpers,js]=await Promise.all(['/design.css','/power-network.css','/workbench-format.js','/network-window.js'].map(async url=>{
   const res=await fetch(url);if(!res.ok)throw Error('无法读取本机报告资源。');return res.text()
  }));
  const encoded=JSON.stringify(r).replaceAll('<','\\u003c');
  const html=`<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
   <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
   <title>多工况电压对照 · RC Lab</title><style>${base}\n${css}</style></head>
   <body><main class="pnPanel pnArchive nwPanel"></main><script type="application/json" id="data">${encoded}<\/script>
   <script>${helpers}\n${js}\nRCWindow.archive(document.querySelector('main'),JSON.parse(document.getElementById('data').textContent));<\/script></body></html>`;
  download(id(r)+'.html',html,'text/html;charset=utf-8')
 }
 function stable(x){
  return JSON.stringify(x,(k,v)=>v&&typeof v==='object'&&!Array.isArray(v)?
   Object.fromEntries(Object.keys(v).sort().map(key=>[key,v[key]])):v)
 }
 function targetText(t,d){
  const units={node_V:'节点电压 V',rail_mA:'电源或信号电流 mA',clamp_mA:'最大单结钳位电流 mA',
   margin_mA:'电流余量 mA',input_mW:'外部输入功率 mW',load_V:'负载端电压 V',
   part_mW:'支路净吸收功率 mW',branch_mA:'单支路电流幅值 mA',gpio_mA:'主动驱动电流幅值 mA'};
  const [name,unit]=(units[t.metric]||'读数').split(' ');
  const target=t.net||d.items.find(p=>p.id===t.id)?.ref||t.pin||t.id||'';
  return short(target)+' '+name+'　'+spec({spec:t,unit})
 }
 function open(d,input,initial,axis){
  const snapshot=structuredClone(input),cases=snapshot.matrix?.cases||[{name:'当前场景',scenario:snapshot.scenario}];
  const ids=new Set(cases.flatMap(c=>c.scenario.sources.map(s=>s.owner)).filter(Boolean));
  const devices=d.ldos.filter(x=>ids.has(x.id)&&x.sheet);
  const sources=c=>c.scenario.sources.filter(s=>!s.owner&&s.net&&s.net!==c.scenario.ground&&(s.role??'power')==='power');
  const nets=[...new Set(cases.flatMap(c=>sources(c).map(s=>s.net)))];
  const box=document.createElement('dialog');
  box.className='pnPanel nwPanel';box.setAttribute('aria-label','多工况电压对照');
  const get=k=>box.querySelector('[data-nw-'+k+']');
  const all=k=>[...box.querySelectorAll('[data-nw-'+k+']')];
  const choices=s=>s.sheet.columns.map(c=>`<option value="${c}">${col[c]}</option>`).join('');
  box.innerHTML=`<div class="pnHeader"><div><small>RC Lab　多路供电联算</small><h2>多工况电压对照</h2></div>
   <div class="pnTools"><button data-nw-import>导入对照并复算</button><input type="file" hidden data-nw-file accept=".json,application/json">
    <button data-nw-close class="pnClose" aria-label="关闭电压对照">×</button></div></div>
   <div class="pnInner"><details class="nwConfig" data-nw-settings open><summary>工况与电源设置</summary>
    <fieldset><legend>参与对照的工况</legend>
     <div class="nwCases">${cases.map((c,i)=>`<label><input data-nw-case type="checkbox" value="${i}">${h(c.name)}</label>`).join('')}</div>
     <small>同一电压下逐一替换各工况的外部电源，负载与已设要求沿用原值。工况与方案组合最多 16 条。</small>
    </fieldset>
    <div class="nwInputs">
     <label>外部电源<select data-nw-source>${nets.map(n=>`<option value="${h(n)}">${h(short(n))}</option>`).join('')}</select></label>
     <label>起点 / V<input type="number" step="any" data-nw-low></label>
     <label>终点 / V<input type="number" step="any" data-nw-high></label>
     <label>初始点数<input type="number" min="3" max="16" value="13" data-nw-count></label>
    </div>
    ${devices.length?`<fieldset><legend>稳压器压差列</legend>
     <label><input type="checkbox" data-nw-both>同时计算方案 B</label>
     <label><input type="checkbox" data-nw-reg>所选稳压器均须维持稳压</label>
     ${devices.map(s=>`<div class="nwModel"><b>${h(s.ref+' · '+short(s.ports.out))}</b>
      <label>A<select data-nw-a><option value="">保留原边界</option>${choices(s)}</select></label>
      <label data-nw-bfield>B<select data-nw-b>${choices(s)}</select></label></div>`).join('')}
     <small>两方案选用同一批器件，可分别指定各自的压差列。未选器件保留原边界。仅检查列出的组合。</small>
    </fieldset>`:'<p>没有可选压差模型，仅核对原边界。</p>'}
    <div class="nwLimits"><b>沿用原工况的读数要求与已知电流上限</b>
     ${(snapshot.matrix?.targets||[]).map(t=>`<small>${h(targetText(t,d))}</small>`).join('')}
     <small>没有读数要求、已知电流上限或稳压要求时，结果标为待核。</small></div>
    <div class="pnLine"><small>相邻有效点在满足与越界之间变化，或两端越界原因完全不同时，补算至间隔不超过 0.1 mV，最多 768 个工作点。<br>仅比较简化直流结果，未实测。</small>
     <button class="primary" data-nw-run>计算共同满足点</button></div></details>
    <div role="status" data-nw-status></div><div role="alert" data-pn-error data-nw-error hidden></div>
    <div data-nw-report></div></div>
   <div class="pnBottom"><small>本机求解 · 不修改原工况</small><div class="pnTools">${actions()}<button data-nw-html>离线报告</button></div></div>`;
  const checks=all('case'),left=all('a'),right=all('b'),both=get('both');
  const demo=!!d.network_demo&&cases.length===5;
  let result=null,ticket=0;
  function models(){
   const a=left.flatMap((s,i)=>s.value?[{part:devices[i].id,column:s.value}]:[]);
   const b=right.flatMap((s,i)=>left[i].value?[{part:devices[i].id,column:s.value}]:[]);
   return {models:a,...(both?.checked?{alternate:b}:{})}
  }
  function populate(first,second){
   devices.forEach((s,i)=>{
    left[i].value=first?.find(m=>m.part===s.id)?.column??(!first&&devices.length<=8?'typ':'');
    right[i].value=second?.find(m=>m.part===s.id)?.column??s.sheet.columns.find(k=>k!==left[i].value)??s.sheet.columns[0]
   });
   if(both)both.checked=!!second
  }
  function limits(){
   const vals=cases.flatMap(c=>sources(c).filter(s=>s.net===get('source').value).map(s=>s.volts)).filter(x=>Number.isFinite(x)&&x>0);
   const a=Math.min(...vals),b=Math.max(...vals);
   get('low').value=demo?3.2:!vals.length?'':b-a>=.001?a:num(.95*a,9);
   get('high').value=demo?3.8:!vals.length?'':b-a>=.001?b:num(1.05*b,9)
  }
  function restore(q){
   const s=q.scan;
   checks.forEach((c,i)=>c.checked=s.case_indices.includes(i));
   get('source').value=s.source;get('low').value=s.low_V;get('high').value=s.high_V;get('count').value=s.points;
   if(get('reg'))get('reg').checked=s.regulated;
   populate(q.models,q.alternate)
  }
  function busy(on){
   for(const el of box.querySelectorAll('.nwConfig input,.nwConfig select,.nwConfig button,[data-nw-import]'))el.disabled=on;
   if(both){
    const canCompare=left.some((s,i)=>s.value&&devices[i].sheet.columns.length>1);
    if(!canCompare)both.checked=false;
    both.disabled=on||!canCompare;
    const any=left.some(s=>s.value);
    if(!any)get('reg').checked=false;
    get('reg').disabled=on||!any
   }
   all('bfield').forEach((f,i)=>{f.hidden=!both.checked||!left[i].value});
   for(const el of box.querySelectorAll('.pnBottom button'))el.disabled=on||!result
  }
  function message(value=''){get('error').textContent=value;get('error').hidden=!value}
  function invalidate(){
   ticket++;result=null;get('report').dispose?.();get('report').replaceChildren();busy(false);message();
   get('status').textContent='设置已修改，请重新计算。'
  }
  function params(){
   const scan={case_indices:checks.filter(x=>x.checked).map(x=>+x.value),source:get('source').value,
    low_V:get('low').valueAsNumber,high_V:get('high').valueAsNumber,points:get('count').valueAsNumber,regulated:!!get('reg')?.checked};
   return {...snapshot,...models(),scan,mode:'window'}
  }
  function meter(r,t,at_V){
   const scan={case_index:t.case_index,source:r.request.scan.source,points:1,at_V};
   RCMeter.open(d,{...snapshot,models:modelList(r,t.group),scan},'network')
  }
  async function run(imported=null){
   const seq=++ticket;
   const q=imported||params();
   busy(true);message();
   get('status').textContent='正在联算各工况，并复核边界两端。较大项目可能需要数十秒…';
   try{
    const r=await api('static_regulation',q);
    if(ticket!==seq||!box.isConnected)return;
    if(r.format!==format||r.revision!==d.revision)throw Error('图纸已变更，请重新打开。');
    if(imported)restore(r.request);
    render(get('report'),r,(t,v)=>meter(r,t,v));downloads(box,r);result=r;
    get('status').textContent=imported?'已从原场景和设置重新求解，未采用文件中的读数。':'';
    get('settings').open=false;box.querySelector('.pnInner').scrollTop=0
   }catch(e){
    if(seq===ticket){get('status').textContent='';message(e.message)}
   }finally{if(seq===ticket)busy(false)}
  }
  function validate(record){
   const q=record?.request,key=snapshot.matrix?'matrix':'scenario';
   if(record?.format!==format||record.revision!==d.revision||q?.mode!=='window'||
      Object.keys(q).some(k=>![key,'mode','scan','models','alternate'].includes(k)))throw Error('请选择本图纸的电压对照 JSON。');
   if(stable(q[key])!==stable(snapshot[key])&&(!result||stable(q[key])!==stable(result.request[key])))
    throw Error('工况与对照记录不同，请打开对应的原工况或项目。');
   for(const list of [q.models,...(Object.hasOwn(q,'alternate')?[q.alternate]:[])]){
    if(!Array.isArray(list)||list.some(m=>!devices.find(d=>d.id===m?.part)?.sheet.columns.includes(m.column)))
     throw Error('记录中的模型与原工况不同。')
   }
   return {...snapshot,mode:'window',models:q.models,...(q.alternate?{alternate:q.alternate}:{}),scan:q.scan}
  }
  populate(initial);
  if(both)both.checked=devices.some((s,i)=>left[i].value&&s.sheet.columns.length>1)&&cases.length<=8;
  checks.forEach((c,i)=>c.checked=axis?i===axis.case_index:!demo||i===0);
  if(axis)get('source').value=axis.source;
  limits();
  if(axis){get('low').value=axis.low_V;get('high').value=axis.high_V;get('count').value=axis.points}
  get('settings').oninput=e=>{
   if(e.target===get('source'))limits();
   const i=left.indexOf(e.target);
   if(i>=0&&left[i].value===right[i].value&&devices[i].sheet.columns.length>1)
    right[i].value=devices[i].sheet.columns.find(k=>k!==left[i].value);
   invalidate()
  };
  get('run').onclick=()=>run();
  get('close').onclick=()=>box.close();
  box.onclose=()=>{ticket++;get('report').dispose?.();box.remove()};
  get('import').onclick=()=>get('file').click();
  get('file').onchange=async()=>{
   const file=get('file').files[0];get('file').value='';if(!file)return;
   const seq=ticket;
   try{
    if(file.size>64*1024*1024)throw Error('导入文件请控制在 64 MiB 以内。');
    const record=JSON.parse((await file.text()).replace(/^\ufeff/,''));
    if(seq===ticket&&box.isConnected)await run(validate(record))
   }catch(e){message(e.message)}
  };
  get('html').onclick=async()=>{
   if(!result)return;
   busy(true);message();
   try{await portable(result)}catch(e){message(e.message)}finally{busy(false)}
  };
  document.body.append(box);box.showModal();busy(false);
  if(demo&&!initial&&devices.length)run()
 }
 return {open,archive}
})();
