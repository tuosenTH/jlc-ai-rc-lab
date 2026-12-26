'use strict';
// The same renderer drives the live dialog and a self-contained offline record.
const RCNetwork=(()=>{
 const format='rc-lab-power-network-v1';
 const label={typ:'典型值',max:'最大值列',ideal:'原边界',external:'外部电源',signal:'信号'};
 const short=v=>String(v??'').replace(/^s_[0-9a-f]{24,}:/i,'');
 const h=esc;
 const unit=(x,u,n=5)=>Number.isFinite(x)?num(Math.abs(x)<1e-10?0:x,n)+' '+u:'—';
 const v=x=>unit(x,'V',6), ma=x=>unit(x,'mA',6), mw=x=>unit(x,'mW',6), mv=x=>unit(x,'mV',6);
 const list=xs=>xs.map(x=>h(short(x))).join('、');
 const badge=(name,kind='')=>`<span class="pnFlag pn-${kind}">${h(name)}</span>`;
 const kv=(key,value,cls='')=>`<div class="${cls}"><dt>${h(key)}</dt><dd>${h(value)}</dd></div>`;
 const title=c=>c.solved?(c.budget.over.length?'电流超限':c.point.counts.outside?'读数越界':
    c.budget.reverse.length?'反灌':c.point.counts.risk?'需排查':c.budget.dropout.length?'退出稳压':
    c.point.counts.unread||c.point.counts.unknown||c.point.missing.length||c.budget.unresolved.length?'有待核项':'已求解'):'停算';
 const level=c=>!c.solved?'skip':c.point.counts.risk||c.point.counts.outside||c.budget.over.length||c.budget.reverse.length?'danger':
   c.budget.dropout.length||c.point.counts.unread||c.point.counts.unknown||c.point.missing.length||c.budget.unresolved.length?'warn':'ok';
 const prior=(c,s)=>c.baseline?.stages.find(b=>b.net===s.net);
 const prefix=r=>'RC-Lab-power-'+r.fingerprint.slice(0,10);
 const scenarios=r=>r.request.matrix?.cases.map(c=>c.scenario)||[r.request.scenario];
 const context=r=>r.request.matrix?{matrix:r.request.matrix}:{scenario:r.request.scenario};
 function csv(r){
  function cell(x){
   if(typeof x==='number')return String(x);
   let s=String(x??'').replace(/[\x00-\x1f\x7f]/g,' ');
   if(/^[\s\ufeff]*[=+\-@']/.test(s))s="'"+s;
   return '"'+s.replaceAll('"','""')+'"'
  }
  const headers=['工况','状态','网络','来源','模型','上游路径','原边界 V','复算 V','输出 mA','电流上限 mA','已计余量 mA',
   '端口 mW','输入 V','输入 mA','器件耗散 mW','路径压降 mV','模型压差 mV','稳压余量 mV','状态或停算原因','未计入','条件提示','工况外部供电 mW','读数越界数','缺读数','记录指纹','扫描基准','扫描网络','扫描 V','已设项检查','越界或待核'];
  const rows=[headers];
  for(const [i,c] of r.cases.entries()){
   const sample=r.grid?.samples[i];
   const fields=[r.grid?.base,r.grid?.source,sample?.source_V,sample?decision[sample.status]:'',
    sample?[...sample.failures,...sample.unknown,...sample.cautions].join(' / '):''];
   if(!c.solved){
    const line=Array(headers.length).fill('');line[0]=c.name;line[1]='停算';line[18]=c.blocked;
    line[headers.indexOf('记录指纹')]=r.fingerprint;line.splice(-fields.length,fields.length,...fields);rows.push(line);continue
   }
   for(const s of c.point.stages){
    const d=c.devices[s.id];
    rows.push([c.name,title(c),s.net,s.ref,label[s.basis],s.path.join(' → '),prior(c,s)?.volts,s.volts,s.mA,
     s.limit_mA,s.margin_mA,s.mW,s.input_V,s.input_mA,s.loss_mW,s.path_mV,d?.drop_mV,d?.margin_mV,
     s.state,s.missing_refs.join('、'),[...s.notes,...(d?.cautions||[])].join(' '),c.point.input_mW,
     c.point.counts.outside,c.point.counts.unread,r.fingerprint,...fields])
   }
  }
  return '\ufeff'+rows.map(row=>row.map(cell).join(',')).join('\r\n')+'\r\n'
 }
 function caseInputs(r,i){
  if(r.grid)return short(r.grid.source)+' '+v(r.cases[i].source_V);
  const q=scenarios(r)[i];
  return q.sources.filter(s=>!s.owner&&s.role!=='signal').map(s=>short(s.net)+' '+v(s.volts)).join(' · ')||'未设置外部供电'
 }
 function sources(r){
  return r.devices.map(item=>{
   const s=item.sheet,choice=r.request.models.find(x=>x.part===item.id);
   return `<div class="pnProof"><b>${h(item.ref)} · ${h(item.mpn)}　${h(label[choice.column])}</b>　
    ${safeLink(s.url,'手册 '+s.version+' · 第 '+s.table+' 页')}
    <p>${h(s.manufacturer)}　${h(s.package)}　${s.temperature_C} °C　${s.points.map(p=>ma(p.mA)+' → '+mv(p[choice.column+'_mV'])).join('　')}</p>
    <small>输入工作范围 ${v(s.vin_min_V)} 至 ${v(s.vin_max_V)}。${s.enable_high_V?'测试条件为 CE 接 VIN。':''}静态电流沿用工况设置。<br>SHA-256　${h(s.sha256)}</small></div>`
  }).join('')
 }
 function checks(r,c){
  if(!r.targets.length)return '';
  return `<section class="pnBlock"><h3>读数要求</h3><div class="pnChecks">${r.targets.map((t,i)=>{
   const x=c.point.checks[i],a=c.baseline.checks[i],s=t.spec;
   const range=[s.min!=null?'≥ '+unit(s.min,t.unit):'',s.max!=null?'≤ '+unit(s.max,t.unit):''].filter(Boolean).join('　');
   return `<div><div><b>${h(short(t.label))}</b><small>${h(range)} · 原值 ${h(unit(a.value,t.unit))}</small></div>
    <strong>${h(unit(x.value,t.unit,7))}</strong>${x.status==='inside'?badge('范围内','ok'):x.status==='outside'?badge('越界','danger'):badge('无读数','skip')}</div>`
  }).join('')}</div></section>`
 }
 function stageInfo(c,s){
  const d=c.devices[s.id],base=prior(c,s);
  const notes=[...new Set([...s.notes,...(d?.cautions||[])])];
  const fields=[kv('原边界电压',v(base?.volts)),kv('复算电压',v(s.volts)),kv('端口电流',ma(s.mA)),
   kv('端口功率',mw(s.mW)),kv('电流上限',ma(s.limit_mA)),kv('已计电流余量',ma(s.margin_mA),s.margin_mA< -1e-6?'pnRed':'')];
  if(s.id)fields.push(kv('输入电压',v(s.input_V)),kv('输入电流',ma(s.input_mA)),kv('上游路径压降',mv(s.path_mV)),kv('器件耗散',mw(s.loss_mW)));
  if(d){
   fields.push(kv('模型压差',mv(d.drop_mV)),kv('稳压余量',mv(d.margin_mV),d.margin_mV<-.0001?'pnAmber':''),
    kv('静态电流',d.iq_mA==null?'未计入':unit(d.iq_mA*1000,'µA')),kv('手册电流点',d.bracket_mA.join('–')+' mA'));
   if(d.enable_V!=null)fields.push(kv('使能电压',v(d.enable_V)))
  }
  if(s.role==='signal')fields.push(kv('开路电压',v(s.open_V)),kv('源内阻',unit(s.series_ohm,'Ω')),kv('内阻耗散',mw(s.series_mW)));
  return `<div class="pnStage">
   <div class="pnLine"><h3>${h(s.ref)} · ${h(short(s.net))}</h3><span>${s.path.map(n=>h(short(n))).join(' → ')}</span></div>
   <dl>${fields.join('')}</dl>
   ${s.missing_refs.length?`<p class="pnAmber">本路未计入　${list(s.missing_refs)}</p>`:''}
   ${notes.map(t=>`<p>${h(t)}</p>`).join('')}
   ${Object.keys(s.modules).length?details('端口电流按模块拆分',Object.entries(s.modules).map(([k,x])=>`<div class="pnLine"><span>${h(k)}</span><b>${ma(x)}</b></div>`).join('')):''}
   <small title="${h(s.net)}">${h(s.net)}${s.input?'　·　输入 '+h(s.input):''}</small></div>`
 }
 function stageRow(c,s,i){
  const d=c.devices[s.id],alert=s.margin_mA< -1e-6||s.mW< -1e-6&&s.role!=='signal';
  const pct=s.limit_mA&&s.margin_mA!=null?100*Math.abs(s.mA)/s.limit_mA:null;
  const color=alert?'danger':d?.state==='dropout'?'warn':s.missing_refs.length||s.basis==='ideal'?'skip':'ok';
  const status=alert?(s.mW< -1e-6?'反灌':'电流超限'):s.state||label[s.basis];
  return `<button type="button" class="pnRail" data-pn-rail="${i}" aria-pressed="false">
    <span class="pnName" style="--depth:${Math.min(4,s.path.length-1)}" title="${h(s.path.join(' → '))}">
     ${s.path.length>1?'<i aria-hidden="true"></i>':''}<span><b>${h(short(s.net))}</b><small>${h(s.id?s.ref+' · '+label[s.basis]:s.ref)}</small></span></span>
    <span><b>${v(s.volts)}</b><small>${s.id?'输入 '+v(s.input_V):mw(s.mW)}</small></span>
    <span class="pnCurrent"><b>${ma(s.mA)}</b>${pct==null?'<small>余量未定</small>':
    `<span class="pnBar pn-${color}" title="已计电流占上限 ${num(pct,4)}%"><i style="width:${Math.min(100,pct)}%"></i></span>`}</span>
    <span>${badge(status,color)}<small>${d?mv(d.margin_mV):s.missing_refs.length?'缺 '+s.missing_refs.length+' 项':s.margin_mA==null?'':'余 '+ma(s.margin_mA)}</small></span>
   </button>`
 }
 function balance(c){
  const b=c.budget,p=c.point;
  return details('功率分配与残差',`<dl>${kv('外部供电',mw(p.input_mW))}${kv('外部信号',mw(p.signal_mW))}
   ${kv('支路净吸收',mw(b.branch_mW))}${kv('稳压级总耗散',mw(b.conversion_mW))}${kv('功率残差',mw(b.residual_mW))}
   ${kv('最大边界电流残差',unit(p.kcl_A*1e9,'nA'))}</dl>
   <p>外部供电与信号的端口功率之和，减去支路净吸收及稳压级耗散，得到残差。上游回算电流不重复计入，信号源内阻在边界外。缺少回算时残差留空。</p>`)
 }
 function diagnostic(c,locate){
  const p=c.point;
  const rows=p.findings.map(f=>`<li>${badge(({critical:'严重',high:'风险',review:'复核',unknown:'待核',info:'提示'})[f.severity]||'提示',
   ['critical','high'].includes(f.severity)?'danger':'skip')} <b>${h(f.ref)}</b>　${h(f.reason)}${f.fix?'<small>'+h(f.fix)+'</small>':''}</li>`);
  const gaps=p.missing.map((m,i)=>`<li><b>${h(m.ref)}</b>　${h(m.reason)}
   ${locate?`<button data-pn-locate="${i}">在单场景编辑区定位</button>`:''}</li>`);
  const notes=[...p.warnings,...c.notes].map(n=>`<p>${h(n)}</p>`).join('');
  return `<div class="pnExtras">
   ${p.opened.length?`<p>工况指定开路　${list(p.opened)}</p>`:''}
   ${gaps.length?details('本工况未计入的支路 · '+gaps.length,'<ul>'+gaps.join('')+'</ul>'):''}
   ${rows.length?details('审查提示 · '+rows.length,'<ul>'+rows.join('')+'</ul>'):''}
   ${balance(c)}
   ${notes?details('工况备注与图纸提示',notes):''}
   ${details('网表与节点映射',`<button type="button" data-pn-deck>下载本工况网表</button><pre>${h(p.netlist)}</pre>
     <pre>${h(JSON.stringify(p.node_map,null,2))}</pre>`)}
   </div>`
 }
 const decision={inside:'已设项范围内',outside:'越界',unknown:'待核',blocked:'停算'};
 function gridView(r){
  if(!r.grid)return '';
  const {samples,source,base,spans,counts,scope}=r.grid;
  const nets=[...new Set([...r.devices.map(x=>x.ports.out),
   ...r.targets.filter(x=>x.spec.metric==='node_V').map(x=>x.spec.net),
   ...r.cases.flatMap(c=>c.point?.stages.filter(s=>s.id).map(s=>s.net)||[])])];
  const button=(i,text,cls,tip,net=-1)=>`<button data-pn-sample="${i}" data-pn-node="${net}" class="pnSample pn-${cls}" title="${h(tip)}"
   aria-label="${h(v(samples[i].source_V)+' '+(net>=0?short(nets[net]):'')+' '+text+' '+tip)}" aria-pressed="false">${h(text)}</button>`;
  const head=text=>`<span title="${h(text)}">${h(short(text))}</span>`;
  const axis=samples.map(x=>button(x.index,num(x.source_V,8),'axis',short(source)+' / V')).join('');
  const rows=nets.map((n,j)=>{
   const tests=r.targets.map((t,id)=>t.spec.metric==='node_V'&&t.spec.net===n?id:-1).filter(id=>id>=0);
   return head(n)+r.cases.map((c,i)=>{
    const value=c.point?.volts[n],known=Number.isFinite(value);
    const statuses=tests.map(id=>c.point?.checks[id]?.status);
    const state=!known?'blocked':statuses.includes('outside')?'outside':statuses.includes('unknown')?'unknown':tests.length?'inside':'plain';
    return button(i,known?num(value,6):'—',state,known?v(value)+' · '+(decision[state]||'未设电压要求'):c.blocked||'无读数',j)
   }).join('')
  }).join('');
  const combined=samples.map(x=>button(x.index,x.status==='inside'?'范围内':decision[x.status],x.status,
    [...x.failures,...x.unknown,...x.cautions].map(short).join('、')||decision[x.status])).join('');
  return `<section class="pnGrid"><div class="pnLine"><h3>${h(short(source))} 扫描　·　${h(base)}</h3>
    <span>${counts.inside} 点在已设范围内　${counts.outside} 越界　${counts.unknown} 待核　${counts.blocked} 停算</span></div>
    <div class="pnMatrix" tabindex="0" aria-label="多路电源扫描，可横向滚动"><div style="--samples:${samples.length}">
     ${head(short(source)+' / V')}${axis}${rows}${head('全部已设项')}${combined}</div></div>
    <p>${spans.length?'已设项均在范围内的采样点　'+spans.map(s=>s.end===s.start?v(s.low_V):
       v(s.low_V)+' 至 '+v(s.high_V)+'（'+(s.end-s.start+1)+' 点）').join('、'):'没有可列出的共同满足点。'}</p>
    <small>输出电压单位为 V。点击格子核对该点。${h(scope)}</small></section>`
 }
 function scanControls(box,scenarios,names,invalidate){
  const find=k=>box.querySelector('[data-pn-'+k+']');
  const fields=find('scanner'),toggle=find('toggle'),base=find('base'),net=find('source');
  const sources=i=>scenarios[i].sources.filter(s=>s.net&&!s.owner&&s.role!=='signal'&&s.net!==scenarios[i].ground);
  base.innerHTML=names.map((n,i)=>`<option value="${i}" ${sources(i).length?'':'disabled'}>${h(n)}</option>`).join('');
  const first=scenarios.findIndex((q,i)=>sources(i).length);
  if(first<0)find('toggle-row').hidden=true;
  function limits(){
   const vals=scenarios.flatMap((q,i)=>sources(i).filter(s=>s.net===net.value).map(s=>s.volts))
    .filter(x=>Number.isFinite(x)&&x>0);
   const nominal=sources(+base.value).find(s=>s.net===net.value)?.volts;
   const lo=Math.min(...vals),hi=Math.max(...vals);
   find('low').value=hi-lo>=.001?lo:nominal>0?num(nominal*.95,8):'';
   find('high').value=hi-lo>=.001?hi:nominal>0?num(nominal*1.05,8):''
  }
  function options(){
   net.innerHTML=sources(+base.value).map(s=>`<option value="${h(s.net)}">${h(short(s.net))}</option>`).join('');
   limits()
  }
  if(first>=0){base.value=String(first);options()}
  function restore(scan){
   toggle.checked=!!scan;fields.hidden=!scan;
   if(!scan)return;
   base.value=String(scan.case_index);options();net.value=scan.source;
   find('low').value=scan.low_V;find('high').value=scan.high_V;find('points').value=scan.points
  }
  function read(){
   if(!toggle.checked)return null;
   const s={source:net.value,case_index:+base.value,low_V:find('low').valueAsNumber,
    high_V:find('high').valueAsNumber,points:find('points').valueAsNumber};
   if(!valid(s))throw Error('请选择外部电源、正向起止电压（相差至少 1 mV）和 3–16 个采样点。');
   return s
  }
  function valid(s){
   return s&&Object.keys(s).length===5&&Number.isInteger(s.case_index)&&s.case_index>=0&&s.case_index<scenarios.length&&
    sources(s.case_index).some(a=>a.net===s.source)&&Number.isInteger(s.points)&&s.points>=3&&s.points<=16&&
    Number.isFinite(s.low_V)&&Number.isFinite(s.high_V)&&s.low_V>=.000001&&s.high_V<=1000&&s.high_V-s.low_V>=.001-1e-12
  }
  toggle.onchange=()=>{fields.hidden=!toggle.checked;invalidate()};
  base.onchange=()=>{options();invalidate()};net.onchange=()=>{limits();invalidate()};
  for(const el of fields.querySelectorAll('input'))el.oninput=invalidate;
  return {restore,read,valid}
 }
 function render(root,r,locate=null,meter=null){
  const {counts:c,worst:w}=r;
  const metric=(label,key,fmt)=>{
   const x=w[key];
   if(!x)return `<div><small>${label}</small><b>—</b><small>无可比读数</small></div>`;
   const i=r.cases.findIndex(row=>row.name===x.case);
   return `<button data-pn-jump="${i}" data-key="${key}"><small>${label}</small><b class="${x.value<0&&key!=='peak_mW'?'pnRed':''}">${fmt(x.value)}</b>
     <small>${h(x.case)}${x.net?' · '+h(short(x.net)):''} ↗</small></button>`
  };
  root.innerHTML=`<div class="pnSummary">
   <div><small>已求解工况</small><b>${c.solved} <em>/ ${c.total}</em></b><small>${c.blocked} 停算 · ${c.outside} 读数越界</small></div>
   ${metric('最大外部供电功率','peak_mW',mw)}${metric('最小电流余量','current_mA',ma)}${metric('最小稳压余量','headroom_mV',mv)}
   </div>
   ${gridView(r)}<div class="pnColumns">
    <div class="pnList"><div class="pnLine"><h3>工况</h3><small>仅汇总已求解项</small></div>
    <div class="pnButtons">${r.cases.map((row,i)=>`<button data-pn-case="${i}" aria-pressed="false">
      <span><b>${h(row.name)}</b><small>${h(caseInputs(r,i))}</small></span>${badge(title(row),level(row))}</button>`).join('')}</div>
    ${r.gaps.length?details('跨工况未计入 · '+r.gaps.length, r.gaps.map(x=>`<div class="pnGap"><b>${h(x.ref)} · ${x.cases.length} 组</b><p>${h(x.reason)}</p>
      <small>${list(x.nets)||'未归属电源轨'}</small><div>${x.cases.map(name=>`<button data-pn-jump="${r.cases.findIndex(v=>v.name===name)}">${h(name)}</button>`).join('')}</div></div>`).join('')):''}
    </div><div class="pnFocus" data-pn-focus></div>
   </div><div class="pnFoot">
    <p>${h(r.scope)}</p>
    ${r.devices.length?details('手册与模型依据 · '+r.devices.length,sources(r)):''}
    <small>图纸 ${h(r.revision.slice(0,12))}　·　输入与模型指纹 ${h(r.fingerprint)}</small>
   </div>`;
  const pane=root.querySelector('[data-pn-focus]');
  pane.onclick=e=>{
   const button=e.target.closest('[data-pn-case-meter]');
   if(button&&meter)meter(+button.dataset.pnCaseMeter)
  };
  const samples=root.querySelectorAll('[data-pn-sample]');
  for(const btn of samples)btn.onclick=()=>{
   const i=+btn.dataset.pnSample,idx=+btn.dataset.pnNode;
   const name=idx<0?null:btn.parentNode.querySelectorAll(':scope > span')[idx+1]?.title;
   show(i,name);
   if(root.clientWidth<880)pane.scrollIntoView({block:'start'})
  };
  function show(i,net=null){
   for(const b of root.querySelectorAll('[data-pn-case]'))b.setAttribute('aria-pressed',String(+b.dataset.pnCase===i));
   for(const btn of samples)btn.setAttribute('aria-pressed',String(+btn.dataset.pnSample===i));
   const current=root.querySelector('[data-pn-case][aria-pressed="true"]');
   if(current.parentElement.scrollWidth>current.parentElement.clientWidth){
    current.parentElement.scrollLeft=current.offsetLeft-current.parentElement.offsetLeft-3
   }
   if(current.parentElement.scrollHeight>current.parentElement.clientHeight){
    current.parentElement.scrollTop=Math.max(0,current.offsetTop-current.parentElement.clientHeight/2+current.offsetHeight/2)
   }
   const row=r.cases[i],p=row.point,b=row.budget;
   const head=`<div class="pnLine pnHeading"><h3>${h(row.name)}</h3>
    <span>${h(caseInputs(r,i))}　${badge(title(row),level(row))}</span>
    ${meter&&r.cases.length>1?`<button data-pn-case-meter="${i}">本工况测点</button>`:''}</div>`;
   if(!row.solved){
    const diag=row.baseline?.stages?.length?details('原边界读数，仅供排查',table(['网络','来源','电压','已计电流'],row.baseline.stages.map(s=>[h(short(s.net)),h(s.ref),v(s.volts),ma(s.mA)]))):'';
    pane.innerHTML=head+`<div class="pnBlocked"><b>本工况未得到有效结果</b>
      <p>${h(row.blocked)}</p><p>${r.devices.length?'请核对使能、输入与负载范围。若要单独检查其他支路，在模型设置中将受阻器件切回原边界再复算。':'请核对原工况的参考地、供电及驱动关系。'}</p></div>${diag}
      ${row.notes.map(n=>`<p>${h(n)}</p>`).join('')}`;
    return
   }
   const sample=r.grid?.samples[i];
   const warnings=[
    ...(sample?[...sample.failures,...sample.unknown].map(x=>h(short(x))):[]),
    b.ideal.length?'保留原边界　'+list(b.ideal):'',
    b.unresolved.length?'上游回算缺失　'+list(b.unresolved):'',
    !p.roots.length?'未设置外部供电，无法汇总输入功率。':'',
    b.reverse.length?'反向吸收功率　'+list(b.reverse):'',
    p.missing.length?'未计入 '+p.missing.length+' 项支路':'',
    p.counts.unread?'缺 '+p.counts.unread+' 项读数':'',
    p.counts.risk?'审查提示含 '+p.counts.risk+' 项风险':''
   ].filter(Boolean);
   pane.innerHTML=head+`${warnings.length?`<div class="pnCaveat">${warnings.join('　·　')}</div>`:''}
    <div class="pnTree"><div class="pnRail pnLabels"><span>供电路径</span><span>电压</span><span>电流 / 占用</span><span>状态 / 余量</span></div>
     ${p.stages.map((s,j)=>stageRow(row,s,j)).join('')}</div>
    ${checks(r,row)}<div data-pn-info></div>${diagnostic(row,locate)}`;
   for(const btn of pane.querySelectorAll('[data-pn-locate]'))btn.onclick=()=>locate(p.missing[+btn.dataset.pnLocate].id);
   const pick=j=>{
    for(const btn of pane.querySelectorAll('[data-pn-rail]'))btn.setAttribute('aria-pressed',String(+btn.dataset.pnRail===j));
    pane.querySelector('[data-pn-info]').innerHTML=stageInfo(row,p.stages[j])
   };
   const selected=p.stages.findIndex(s=>s.net===net);
   let first=selected;
   if(first<0)first=p.stages.findIndex(s=>b.over.includes(s.net)||b.reverse.includes(s.net));
   if(first<0)first=p.stages.findIndex(s=>row.devices[s.id]?.state==='dropout');
   if(first<0)first=p.stages.findIndex(s=>s.id&&row.devices[s.id]);
   for(const btn of pane.querySelectorAll('[data-pn-rail]'))btn.onclick=()=>pick(+btn.dataset.pnRail);
   if(p.stages.length)pick(Math.max(0,first));
   pane.querySelector('[data-pn-deck]').onclick=()=>download(prefix(r)+'-'+(i+1)+'.cir',p.netlist,'text/plain')
  }
  for(const b of root.querySelectorAll('[data-pn-case],[data-pn-jump]'))b.onclick=()=>{
   show(+(b.dataset.pnCase??b.dataset.pnJump),w[b.dataset.key]?.net);
   if(root.clientWidth<880||b.hasAttribute('data-pn-jump'))pane.scrollIntoView({block:'start'})
  };
  let initial=r.cases.findIndex(x=>x.solved&&x.point.counts.outside);
  if(initial<0)initial=r.cases.findIndex(x=>x.solved&&x.budget.dropout.length);
  if(initial<0)initial=r.cases.findIndex(x=>x.solved);
  show(Math.max(0,initial))
 }
 function actions(){
  return '<button data-pn-csv>导出 CSV</button><button data-pn-json>导出 JSON</button>'
 }
 function exports(box,r){
  box.querySelector('[data-pn-csv]').onclick=()=>download(prefix(r)+'.csv',csv(r),'text/csv;charset=utf-8');
  box.querySelector('[data-pn-json]').onclick=()=>download(prefix(r)+'.json',r)
 }
 function archive(root,r){
  root.innerHTML=`<div class="pnHeader"><div><small>RC LAB　/　离线仿真记录</small><h1>多路供电联算</h1></div><div class="pnTools">${actions()}</div></div>
   <div class="pnInner"><div class="pnModelNote">${r.devices.map((s,i)=>h(s.ref)+' · '+label[r.request.models[i].column]).join('　 /　 ')||'仅核对原边界'}　·　直流仿真，未经实测</div>
    <div data-pn-report></div></div>`;
  render(root.querySelector('[data-pn-report]'),r);exports(root,r)
 }
 async function portable(r){
  const assets=['/design.css','/power-network.css','/workbench-format.js','/power-network.js'];
  const [base,css,helpers,js]=await Promise.all(assets.map(async url=>{
   const res=await fetch(url);if(!res.ok)throw Error('无法读取本机报告资源。');return res.text()
  }));
  const encoded=JSON.stringify(r).replaceAll('<','\\u003c');
  const html=`<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
   <meta name="viewport" content="width=device-width, initial-scale=1">
   <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
   <title>多路供电联算 · RC Lab</title><style>${base}\n${css}</style></head><body>
    <div id="power" class="pnPanel pnArchive"></div><script type="application/json" id="data">${encoded}<\/script>
    <script>${helpers}\n${js}\nRCNetwork.archive(document.getElementById('power'),JSON.parse(document.getElementById('data').textContent));<\/script>
   </body></html>`;
  download(prefix(r)+'.html',html,'text/html;charset=utf-8')
 }
 function stable(x){
  if(Array.isArray(x))return x.map(stable);
  if(x&&typeof x==='object')return Object.fromEntries(Object.keys(x).sort().map(k=>[k,stable(x[k])]));
  return x
 }
 function open(d,input,focus=null){
  const snapshot=structuredClone(input);
  const scenarios=snapshot.matrix?.cases.map(c=>c.scenario)||[snapshot.scenario];
  const ids=new Set(scenarios.flatMap(q=>q.sources.map(s=>s.owner)).filter(Boolean));
  const options=d.ldos.filter(s=>ids.has(s.id)),available=options.filter(s=>s.sheet);
  const box=document.createElement('dialog');
  box.className='pnPanel';box.setAttribute('aria-labelledby','pnTitle');
  const el=k=>box.querySelector('[data-pn-'+k+']');
  box.innerHTML=`<div class="pnHeader"><div><small>RC LAB　/　直流分析　·　${scenarios.length} 个工况</small>
     <h2 id="pnTitle">多路供电联算</h2></div><div class="pnTools">
     <button data-pn-window>多工况电压对照</button>
     <button data-pn-import>导入记录并复算</button><input hidden data-pn-file type="file" accept=".json,application/json">
     <button class="pnClose" data-pn-close aria-label="关闭多路供电">×</button></div></div>
    <div class="pnInner"><div class="pnSettings">
     <div class="pnChoices">${options.length?options.map((s,i)=>`<label><span title="${h(s.mpn+' · '+s.ports.out)}">${h(s.ref)} · ${h(short(s.ports.out))}</span>
       <select aria-label="${h(s.ref)} 压差列" data-pn-model="${i}" ${s.sheet?'':'disabled'}>
        <option value="">保留原边界</option>${s.sheet?.columns.map(k=>`<option value="${k}" ${available.length<=8&&k==='typ'?'selected':''}>${label[k]}</option>`).join('')||''}
       </select></label>`).join(''):'<span>本组未接入可选的线性稳压输出，按原边界核对供电。</span>'}</div>
     <button data-pn-run class="primary">重新计算</button>
     </div>
     <div data-pn-toggle-row class="pnToggle">
      <label><input type="checkbox" data-pn-toggle>按外部电源扫描</label>
      <div class="pnScanFields" data-pn-scanner hidden>
       <label>基准工况<select data-pn-base></select></label>
       <label>外部电源<select data-pn-source></select></label>
       <label>起点 / V<input data-pn-low type="number" step="any"></label>
       <label>终点 / V<input data-pn-high type="number" step="any"></label>
       <label>点数<input data-pn-points type="number" min="3" max="16" value="13"></label>
       <small>仅改变选定工况的外部电压，保留负载与已设要求。起止电压是可编辑建议，点击“重新计算”后生效。</small>
      </div>
     </div>
     <div class="pnModelNote">${options.filter(s=>!s.sheet).map(s=>h(s.ref+' '+s.reason)+'　').join('')}
       ${available.length?'仅所选输出使用手册压差。其他输出按原工况，最多选 8 颗。':''}${snapshot.matrix?'使用工况清单，不叠加试算或选值。':'使用打开窗口时的单个场景。'}</div>
     <div data-pn-state role="status" aria-live="polite"></div>
     <div data-pn-error role="alert" hidden></div>
     <div data-pn-report></div></div>
    <div class="pnBottom"><small>直流仿真 · 未经实测</small><div class="pnTools">
     ${actions()}<button data-pn-html>离线报告</button><button data-pn-meter class="primary">测点与实测对照</button></div></div>`;
  let result=null,ticket=0;
  const selectors=[...box.querySelectorAll('[data-pn-model]')];
  const buttons=[...box.querySelectorAll('.pnBottom button')];
  const scan=scanControls(box,scenarios,snapshot.matrix?.cases.map(c=>c.name)||['当前场景'],invalidate);
  function message(text=''){el('error').textContent=text;el('error').hidden=!text}
  function busy(working){
   for(const s of selectors)s.disabled=working||!options[+s.dataset.pnModel].sheet;
   for(const s of box.querySelectorAll('.pnToggle input,.pnToggle select'))s.disabled=working;
   el('window').disabled=el('run').disabled=el('import').disabled=working;
   for(const btn of buttons)btn.disabled=working||!result
  }
  function invalidate(){
   ticket++;result=null;busy(false);message();el('report').replaceChildren();
   el('state').textContent='设置已变更。点“重新计算”生成当前结果。'
  }
  async function run(imported=false){
   const models=selectors.filter(s=>s.value).map(s=>({part:options[+s.dataset.pnModel].id,column:s.value}));
   const seq=++ticket;
   result=null;busy(true);message();el('report').replaceChildren();
   el('state').textContent='正在逐工况复算供电路径与负载…';
   try{
    const axis=scan.read();
    const r=await api('static_regulation',{...snapshot,mode:'network',models,...(axis?{scan:axis}:{})});
    if(seq!==ticket||!box.isConnected)return;
    if(r.format!==format||r.revision!==d.revision)throw Error('当前图纸已变更，请重新打开。');
    render(el('report'),r,focus?pid=>{box.close();focus(pid)}:null,openSheet);
    exports(box,r);result=r;
    el('state').textContent=imported?'已读入模型选择，图纸、工况与读数均在本机重新核对。':'';
    box.querySelector('.pnInner').scrollTop=0
   }catch(e){
    if(seq===ticket){el('state').textContent='';message(e.message)}
   }finally{if(seq===ticket)busy(false)}
  }
  el('window').onclick=()=>{
   const models=selectors.filter(s=>s.value).map(s=>({part:options[+s.dataset.pnModel].id,column:s.value}));
   RCWindow.open(d,snapshot,models,result?.request.scan)
  };
  el('close').onclick=()=>box.close();
  box.onclose=()=>{ticket++;box.remove()};
  for(const s of selectors)s.onchange=invalidate;
  el('run').onclick=()=>run();
  function openSheet(index=null){
   if(!result)return;
   const {models,scan}=result.request;
   RCMeter.open(d,{...snapshot,models,...(scan?{scan}:{})},'network',index)
  }
  el('meter').onclick=()=>openSheet();
  el('html').onclick=async()=>{
   if(!result)return;
   const seq=ticket;busy(true);message();
   try{await portable(result)}catch(e){message(e.message)}finally{if(seq===ticket)busy(false)}
  };
  el('import').onclick=()=>el('file').click();
  el('file').onchange=async()=>{
   const file=el('file').files[0];el('file').value='';if(!file)return;
   const seq=ticket;
   try{
    if(file.size>64*1024*1024)throw Error('记录超过 64 MiB，请分批导入。');
    const record=JSON.parse((await file.text()).replace(/^\ufeff/,''));
    if(seq!==ticket||!box.isConnected)return;
    if(record?.format!==format||record.revision!==d.revision||record.request?.mode!=='network'||
       !Array.isArray(record.request.models))throw Error('请选择当前图纸的多路供电 JSON 记录。');
    const expected=result?context(result):snapshot;
    if(JSON.stringify(stable(context(record)))!==JSON.stringify(stable(expected)))
     throw Error('工况与记录不同，请打开对应的原工况或复算项目。当前设置已保留。');
    const choices=new Map();
    for(const m of record.request.models){
     if(!m||Object.keys(m).length!==2||choices.has(m.part)||!available.find(s=>s.id===m.part)?.sheet.columns.includes(m.column))
      throw Error('记录中的稳压器或手册列无效。');
     choices.set(m.part,m.column)
    }
    if(choices.size>8)throw Error('每次最多可选择 8 颗稳压器。');
    if(Object.hasOwn(record.request,'scan')&&!scan.valid(record.request.scan))throw Error('扫描参数与当前基准工况不符。');
    scan.restore(record.request.scan);
    for(const s of selectors)s.value=choices.get(options[+s.dataset.pnModel].id)||'';
    await run(true)
   }catch(e){message(e.message||'请检查记录格式。')}
  };
  document.body.append(box);box.showModal();run()
 }
 return {open,archive}
})();
