'use strict';
// Keep library entries on this browser origin. The solver also checks each applied copy.
const RCCoverage=(()=>{
 const libraryKey='rc.load.library.v1';
 const modes={active:'工作',idle:'待机',sleep:'低功耗'};
 const origins={estimate:'估算',measured:'实测录入',manual:'手册录入'};
 const filters={gap:'待补与待核',chip:'芯片与电源',control:'控制脚',ready:'可补入',candidate:'有手册候选',missing:'求解器未计入',record:'个人参数',all:'全部实例'};
 const columns={typ:'典型',max:'上限',ref:'参考',lower:'区间低端',upper:'区间高端',avg_typ:'平均典型值之和',avg_max:'平均上限之和'};
 const opts=(labels,value)=>Object.entries(labels).map(([k,v])=>`<option value="${esc(k)}" ${value===k?'selected':''}>${esc(v)}</option>`).join('');
 const fmt=(v,u)=>v==null?'未知':num(v,7)+' '+u;
 function library(){
  const items=JSON.parse(localStorage.getItem(libraryKey)||'[]');
  if(!Array.isArray(items)||items.some(r=>!r||!r.checksum))throw Error('本机个人参数库格式无效。');
  return items
 }
 function save(item){
  const items=library().filter(v=>v.checksum!==item.checksum);
  if(items.length>=256)throw Error('已保存 256 条参数，请先导出并整理旧记录。');
  localStorage.setItem(libraryKey,JSON.stringify([item,...items]))
 }
 function status(x){
  if(x.ignored)return x.origin;
  if(x.ready)return '可补入';
  if(!x.modeled)return '缺模型';
  if(x.omitted)return '未计入';
  if(x.included)return '已计入';
  return x.kind==='C'?'直流开路':'未参与'
 }
 function pinText(x){return x.pins.map(p=>p.pin+' '+p.role+' → '+p.net).join('　')}
 function controls(x,live=false){
  return x.controls.map(p=>{
   const t=p.thresholds;
   const paths=p.paths.map(b=>b.steps.length?b.steps.map(k=>k.ref+' ('+fmt(k.ohm,'Ω')+') → '+k.net).join(' → '):'直连 '+b.net);
   return `<div class="cvControl"><strong>${esc(p.role+' · '+p.net+'　'+fmt(p.volts,'V'))}</strong>
   <p>${esc(p.reason)}</p>
   ${t?`<small>${t.active_low?'低':'高'}有效 · 低 ≤ ${t.low} V，高 ≥ ${t.high} V · 供电 ${fmt(p.supply_V,'V')} · 适用 ${t.exclusive_min?'大于 ':''}${t.supply.join(' 至 ')} V　${safeLink(t.url.split('#')[0]+'#page='+t.page,'门限依据')}</small>`:''}
   <p>${esc(paths.join('　')||'未找到至边界的无源路径')}</p>
   ${p.peers.length?'<small>同网　'+esc(p.peers.map(v=>v.ref+' / '+v.role).join('、'))+'</small>':''}
   ${p.gpio.length?'<p>GPIO　'+esc(p.gpio.map(g=>g.ref+' '+g.role+' · '+({high:'推挽高',low:'推挽低',z:'高阻',od_low:'开漏拉低',release:'开漏释放'}[g.mode]||'未指定')).join('、'))+'</p>':''}
   ${live?p.gpio.map(g=>`<button data-gpio-key="${esc(g.key)}" data-gpio-net="${esc(p.net)}">设置 ${esc(g.ref+' '+g.role)}</button>`).join(''):''}
   ${p.other_nets.length?note('同名独立网络　'+p.other_nets.join('、'),'problem'):''}</div>`
  }).join('')
 }
 function evidence(x){
  const e=x.evidence;
  if(!e)return '';
  const p=e.personal;
  return `<p>${esc(e.source+' · '+e.label+' · '+(p?modes[p.mode]:columns[e.column]||'')+' '+e.token+'　'+e.condition)}
    ${p?esc('　'+p.reference+(p.page?' · 第 '+p.page+' 页':'')):safeLink(e.url,'手册')}
    ${e.test_V!=null?'　测试 '+fmt(e.test_V,'V'):''}</p>
    ${p?.pdf_sha256?'<small>PDF SHA-256 '+esc(p.pdf_sha256)+'</small>':''}`
 }
 function candidates(x,live=false){
  if(!x.options.length)return '';
  const allow=live&&x.supply&&x.return_net&&x.supply!==x.return_net&&x.binding;
  const rows=x.options.map((v,i)=>{
   const gaps=x.option_checks[v.key]||[];
   const title=[modes[v.mode],v.label,(columns[v.column]||v.column)+' '+v.token].join(' · ');
   return `<div class="cvCandidate"><b>${esc(title)}</b>
   <p>${esc(v.condition)} ${safeLink(v.url,'第 '+v.page+' 页')}</p>
   <small>${esc(v.source+(v.version?' · '+v.version:'')+(v.test_V!=null?' · 测试 '+fmt(v.test_V,'V'):''))}</small>
   ${v.caution?'<small>'+esc(v.caution)+'</small>':''}
   ${gaps.map(s=>note(s,'problem')).join('')}
   ${allow&&!v.binding?`<button data-adopt="${i}" ${v.key===x.evidence?.key?'disabled':''}>${v.key===x.evidence?.key?'当前采用':gaps.length?'按假设试算':'选用并复算'}</button>`:''}</div>`
  }).join('');
  return details('本地手册候选 · '+x.options.length,rows)
 }
 function changeSummary(before,r,live=false){
  if(!before)return '';
  const rails=new Map(before.rails.map(v=>[v.net,v]));
  const after=new Map(r.rails.map(v=>[v.net,v]));
  const changes=[];
  for(const net of new Set([...rails.keys(),...after.keys()])){
   const a=rails.get(net),b=after.get(net);
   const delta=a&&b?b.mA-a.mA:null;
   if(a&&b&&Math.abs(delta)<1e-9&&Math.abs(a.volts-b.volts)<1e-9)continue;
   changes.push([esc(net),fmt(a?.mA,'mA'),fmt(b?.mA,'mA'),delta==null?'—':(delta>0?'+':'')+fmt(delta,'mA')])
  }
  const a=before.counts,b=r.counts;
  const ok=before.solved&&r.solved;
  return `<div class="cvDelta" data-delta><div class="line"><strong>本次复算</strong>
    ${live?'<button data-undo>撤回这次更改</button>':''}</div>
   <p>有模型 ${a.modeled} → ${b.modeled}　计入耗流 ${a.applied} → ${b.applied}　未计入 ${before.solved?a.omitted:'—'} → ${r.solved?b.omitted:'—'}</p>
   ${!ok?note('一侧未取得工作点，不比较电流。','problem'):changes.length?table(['变化的边界源','之前','现在','差值'],changes):'已计入的边界电流未变化。'}</div>`
 }
 function summary(r){
  const c=r.counts;
  const pct=c.eligible?(100*c.modeled/c.eligible).toFixed(1)+'%':'—';
  return `<div class="cvMetrics">
   <div><small>全图模型覆盖</small><b>${pct}</b>${c.modeled} / ${c.eligible} 个实例</div>
   <div><small>已计入耗流</small><b>${c.applied} / ${c.loads}</b>仅统计负载模型</div>
   <div><small>控制脚待核</small><b>${c.unresolved} / ${c.controls}</b>按引脚统计</div>
   <div><small>求解器未计入</small><b>${r.solved?c.omitted:'—'}</b>${r.solved?'当前供电范围内':'当前场景停算'}</div>
   </div>${r.blocked?note('停算 · '+r.blocked,'critical'):''}
   <p>${esc(r.sheet)}　·　${c.total} 个实例中，${c.included} 个参与求解，${c.total-c.eligible} 个不计入覆盖率。缺项不能按零耗流处理。</p>
   ${details('统计口径与各页明细',esc(r.scope)+table(['图页','有模型 / 计数','参与求解','已计耗流 / 负载','待核控制脚'],Object.entries(r.pages).map(([k,v])=>[esc(k),v.modeled+' / '+v.eligible,v.included,v.applied+' / '+v.loads,v.unresolved+' / '+v.controls])))}
   ${r.rails.length?details('当前供电读数 · '+r.rails.length+' 路',table(['边界源','电压 / V','电流 / mA','功率 / mW'],r.rails.map(x=>[esc(x.net),num(x.volts,7),num(x.mA,7),num(x.mW,7)]))):''}${r.warnings.length?note(r.warnings.join('　'),'problem'):''}`
 }
 function sheet(r,previous){
  const body=r.rows.map(x=>`<details><summary>${esc([x.ref,x.mpn,x.page,status(x),x.origin,x.actual_mA!=null?fmt(x.actual_mA,'mA'):x.output_mA!=null?'输出 '+fmt(x.output_mA,'mA'):''].join('　'))}</summary>
   <p>${esc(x.function+'　'+pinText(x))}</p>${evidence(x)}${controls(x)}${x.reasons.map(t=>note(t,'problem')).join('')}${candidates(x)}</details>`).join('');
  return `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
   <title>静态模型覆盖 · RC Lab</title><style>body{font:15px/1.65 system-ui;max-width:980px;margin:auto;padding:20px;color:#163348;overflow-wrap:anywhere}
   .cvMetrics{display:flex;flex-wrap:wrap;gap:20px}b{display:block;font-size:24px;color:#08766f}details{border-top:1px solid #ccd9df;padding:12px 0}
   summary{cursor:pointer}.problem,.critical{color:#943c14}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;text-align:left}
   td,th{border-bottom:1px solid #d0dde0;padding:6px;white-space:nowrap}td:first-child{white-space:normal}
   .cvCandidate,.cvDelta{background:#f3f8f8;padding:12px;margin:8px 0}.cvCandidate small{display:block}
   @media(max-width:540px){body{padding:12px}.cvMetrics>div{flex:1 0 43%}}</style><h1>静态模型覆盖 · ${modes[r.mode]}</h1>
   <small>场景 ${esc(r.scenario_key)} · 离线快照，未作实物验证</small>${summary(r)}${changeSummary(previous,r)}${body}</html>`
 }
 function form(x,mode){
  if(!x.binding)return '';
  return `<details class="cvPersonal"><summary>补充或复用耗流参数</summary>
   <p>绑定到当前型号、厂商、封装、脚序与供电对。个人记录只保存在本浏览器，使用后会随工况保存。</p>
   <div class="row"><select aria-label="匹配的个人记录" data-library></select><button data-reuse>应用记录</button>
    <button data-export>导出记录</button><button data-remove>移出本机库</button></div>
   <label>导入匹配记录 <input type="file" accept=".json" data-import></label>
   <details><summary>从本地手册查找耗流</summary><label>文字版 PDF · 最多 12 MiB <input type="file" data-pdf accept=".pdf"></label><div data-hits></div></details>
   <div class="cvFields">
   <label>参数来源<select name="origin">${opts(origins,'estimate')}</select></label>
   <label>模式<select name="mode">${opts(modes,mode)}</select></label>
   <label>耗流与单位<input name="token" maxlength="32" placeholder="如 180 µA"></label>
   <label>测试电压 / V<input name="test_V" type="number" min="0" step="any" placeholder="估算可留空"></label>
   <label data-page hidden>手册页码<input name="page" type="number" min="1"></label>
   <label class="cvWide">工作条件<input name="condition" maxlength="240" placeholder="温度、时钟、外设及负载状态"></label>
   <label class="cvWide">依据或记录编号<input name="reference" maxlength="200" placeholder="手册版本及表号、测量记录或估算依据"></label>
   </div>
   <small data-proof></small><div class="row"><button class="primary" data-create>保存并应用到单个场景</button><button data-store>只保存到本机库</button></div>
   <p data-feedback role="status"></p></details>`
 }
 function card(x,mode,open){
  const current=x.actual_mA!=null?fmt(x.actual_mA,'mA'):x.output_mA!=null?'输出 '+fmt(x.output_mA,'mA'):x.configured_mA!=null?'已填 '+fmt(x.configured_mA,'mA'):'';
  return `<details class="cvItem" ${open?'open':''}><summary><span><b>${esc(x.ref+'　'+x.mpn)}</b>
    <small>${esc(x.page+' · '+x.module)}</small></span><span>${esc(x.origin)}</span><span>${esc(current)}</span>
    <strong class="${!x.modeled||x.omitted?'cvWait':''}">${esc(status(x))}</strong></summary>
   <div class="cvBody"><p>${esc(x.function)}　${esc(pinText(x))}</p>${evidence(x)}${controls(x,true)}
   ${x.reasons.length?'<ul>'+x.reasons.map(t=>'<li>'+esc(t)+'</li>').join('')+'</ul>':''}
   ${x.ready?note('可补入 '+x.ready.label+' · '+x.ready.token+'　'+x.ready.condition):''}
   ${candidates(x,true)}
   <div class="row"><button data-locate>编辑 ${esc(x.ref)}</button>${x.options.length?'<button data-options>选择手册工况</button>':''}</div>
   ${form(x,mode)}</div></details>`
 }
 function attach(panel,x,ctx){
  const find=s=>panel.querySelector(s),get=k=>find('[name="'+k+'"]');
  const feedback=find('[data-feedback]');
  const selected=()=>library().find(i=>i.checksum===find('[data-library]').value&&i.binding===x.binding);
  function refresh(){
   const items=library().filter(i=>i.binding===x.binding);
   find('[data-library]').innerHTML=items.map(i=>`<option value="${esc(i.checksum)}">${esc([origins[i.origin],modes[i.mode],i.token,i.reference].join(' · '))}</option>`).join('')||'<option>暂无匹配记录</option>';
   for(const k of ['reuse','export','remove'])find('[data-'+k+']').disabled=!items.length
  }
  const action=fn=>task(async()=>{
   feedback.textContent='';
   try{await fn()}catch(e){feedback.textContent=e.message;throw e}
  },'核对个人参数…');
  const validate=(record,create=false)=>api('static_record',{id:x.id,scenario:ctx.scenario,record,create});
  async function apply(result){
   if(!ctx.valid()||!panel.isConnected)return;
   const r=result.record;
   if(!confirm(x.ref+' · '+origins[r.origin]+' · '+modes[r.mode]+' '+r.token+'\n'+r.condition+'　'+r.reference+
      (r.test_V==null?'':'　测试 '+r.test_V+' V')+'\n确认用于当前单个场景？会替换此实例的耗流设置。'))return;
   await ctx.commit([[x.id,{load_record:r,params:{load_mA:result.mA}}]],x.ref)
  }
  let hash='';
  get('origin').onchange=()=>{find('[data-page]').hidden=get('origin').value!=='manual'};
  const read=()=>({
   origin:get('origin').value,mode:get('mode').value,token:get('token').value,
   condition:get('condition').value,reference:get('reference').value,
   test_V:get('test_V').value===''?null:Number(get('test_V').value),
   page:get('origin').value==='manual'?Number(get('page').value):null,
   pdf_sha256:get('origin').value==='manual'?hash:''
  });
  for(const k of ['store','create'])find('[data-'+k+']').onclick=action(async()=>{
   const result=await validate(read(),true);
   if(!ctx.valid()||!panel.isConnected)return;
   save(result.record);refresh();feedback.textContent='已保存在本机库。';
   if(k==='create')await apply(result)
  });
  find('[data-reuse]').onclick=action(async()=>apply(await validate(selected())));
  find('[data-export]').onclick=action(async()=>download('RC-Lab-load.json',(await validate(selected())).record));
  find('[data-remove]').onclick=action(async()=>{
   const v=selected();
   if(confirm('从本浏览器移除 '+v.token+' · '+v.reference+'？场景中已采用的副本保留。')){
    localStorage.setItem(libraryKey,JSON.stringify(library().filter(i=>i.checksum!==v.checksum)));refresh()
   }
  });
  find('[data-import]').onchange=action(async()=>{
   const file=find('[data-import]').files[0];if(!file)return;
   if(file.size>32768)throw Error('请选择单条参数记录。');
   const result=await validate(JSON.parse(await file.text()));
   if(!ctx.valid()||!panel.isConnected)return;
   save(result.record);refresh();feedback.textContent='匹配记录已导入，尚未应用。'
  });
  let seq=0;
  find('[data-pdf]').onchange=action(async()=>{
   const file=find('[data-pdf]').files[0],hits=find('[data-hits]'),id=++seq;
   hits.textContent='';hash='';find('[data-proof]').textContent='';
   if(!file)return;
   if(file.size>12*1024*1024)throw Error('请选择 12 MiB 以内的 PDF。');
   const pdf=await new Promise((resolve,reject)=>{
    const reader=new FileReader();reader.onerror=()=>reject(Error('读取失败。'));
    reader.onload=()=>resolve(reader.result.split(',')[1]);reader.readAsDataURL(file)
   });
   const r=await api('static_extract',{id:x.id,pdf});
   if(!ctx.valid()||id!==seq||!panel.isConnected)return;
   hits.innerHTML=note(r.scope)+(r.match?r.rows.length?r.rows.map((v,i)=>`<p><button data-hit="${i}">第 ${v.page} 页 · 引用线索</button> ${esc(v.quote)}</p>`).join(''):note('未定位到耗流行，请核对原表。'):note('未匹配完整型号，请检查手册版本。','problem'));
   if(r.verified.length){
    hits.innerHTML=note('已匹配完整型号、脚序与已核对版本的文件指纹。下列为手册静态分量，需核对使用条件。')+
     r.verified.map((v,i)=>`<p><button data-fact="${i}">引用 ${esc(v.label)} · ${v.column==='max'?'上限':'典型'} ${esc(v.token)}</button> ${esc(v.condition)}</p>`).join('')+hits.innerHTML;
    hits.querySelectorAll('[data-fact]').forEach(b=>b.onclick=()=>{
     const v=r.verified[+b.dataset.fact];hash=r.sha256;
     get('origin').value='manual';get('origin').onchange();
     get('reference').value=x.mpn+' '+v.version+' · '+v.label+' · '+(v.column==='max'?'上限':'典型');
     get('page').value=v.page;get('token').value=v.token;get('mode').value=v.mode;
     get('condition').value=v.condition+' '+v.caution;get('test_V').value=v.test_V;
     find('[data-proof]').textContent='引用已核对的手册行。PDF SHA-256 '+hash
    })
   }
   hits.querySelectorAll('[data-hit]').forEach(b=>b.onclick=()=>{
    const v=r.rows[+b.dataset.hit];hash=r.sha256;
    get('origin').value='manual';get('origin').onchange();
    get('reference').value=file.name.slice(0,155)+' · 第 '+v.page+' 页 · 文字行 '+v.line;
    get('page').value=v.page;get('token').value=v.token||'';
    get('condition').value='';get('test_V').value='';
    if(v.mode)get('mode').value=v.mode;
    find('[data-proof]').textContent='请逐项核对后填写。PDF SHA-256 '+hash
   })
  });
  try{refresh()}catch(e){feedback.textContent='本机库不可用，仍可查看或手动编辑器件。'}
 }
 function render(host,r,ctx,word=''){
  const c=r.counts,ready=r.rows.filter(x=>x.ready);
  host.innerHTML=`<section class="paper cvPanel"><div class="line"><h2>静态模型补全</h2>
   <div class="row"><button data-offline>离线报告</button><button data-json>导出 JSON</button>
   <button data-replay>导入复算</button><input type="file" accept=".json" data-replay-file hidden>
   <button data-close>收起</button></div></div>
   <p data-replay-status role="status" hidden></p>${summary(r)}${changeSummary(ctx.previous,r,true)}
   ${ctx.cases.length?`<div class="cvCase"><label>项目工况<select data-cases>
   ${ctx.cases.map((c,i)=>`<option value="${i}">${esc(c.name)}</option>`).join('')}</select></label>
   <button data-open-case>载入并复算</button><small data-case-notes></small></div>`:''}
   <div class="cvTools"><label>建议模式<select data-mode>${opts(modes,r.mode)}</select></label>
   <label>范围<select data-filter>${opts(filters,word?'all':'gap')}</select></label>
   <label>图页<select data-sheets><option value="">全部图页</option>${Object.entries(r.pages).map(([k,v])=>`<option value="${esc(k)}">${esc(k)} · ${v.modeled}/${v.eligible}</option>`).join('')}</select></label>
   <label>搜索<input type="search" data-search placeholder="位号、型号、网络、引脚" value="${esc(word)}"></label></div>
   <div class="line"><p data-count></p><button data-fill class="primary" ${ready.length?'':'disabled'}>补入全图空白项 · ${c.ready}</button></div>
   <div data-rows></div></section>`;
  const find=s=>host.querySelector(s),bin=find('[data-rows]');
  function draw(){
   const filter=find('[data-filter]').value,term=find('[data-search]').value.trim().toUpperCase(),page=find('[data-sheets]').value;
   const rows=r.rows.filter(x=>(!page||x.page===page)&&
    ({gap:!x.ignored&&(!x.modeled||x.reasons.length),chip:x.chip,control:x.controls.length,record:x.evidence?.personal,all:true,
      ready:x.ready,candidate:x.options.length,missing:x.omitted})[filter]&&
    [x.ref,x.mpn,x.module,x.origin,x.supply,x.return_net,pinText(x),...x.controls.flatMap(p=>[...p.other_nets,...p.peers.map(y=>y.ref)])].join(' ').toUpperCase().includes(term));
   rows.sort((a,b)=>Number(!!b.ready)-Number(!!a.ready)||Number(b.chip)-Number(a.chip)||Number(b.controls.length>0)-Number(a.controls.length>0)||a.ref.localeCompare(b.ref,'zh',{numeric:true}));
   find('[data-count]').textContent='显示 '+rows.length+' / '+c.total+' 个图纸实例';
   bin.innerHTML=rows.map(x=>card(x,r.mode,rows.length===1||x.ref===term)).join('')||note('没有符合条件的实例。');
   [...bin.children].forEach((el,i)=>{
    const x=rows[i];if(!x)return;
    el.querySelector('[data-locate]').onclick=()=>ctx.focus(x.id);
    for(const b of el.querySelectorAll('[data-gpio-key]'))b.onclick=()=>ctx.pin(b.dataset.gpioNet,b.dataset.gpioKey);
    const choose=el.querySelector('[data-options]');
    if(choose)choose.onclick=()=>ctx.choose(x.id);
    for(const button of el.querySelectorAll('[data-adopt]'))button.onclick=task(async()=>{
     const v=x.options[+button.dataset.adopt];
     const conditions=[v.condition,v.caution,...(x.option_checks[v.key]||[])].filter(Boolean);
     if(!ctx.valid()||!confirm([x.ref+' · '+v.label+' · '+(columns[v.column]||v.column)+' '+v.token,
           ...conditions,'作为场景假设替换此实例的耗流并复算？'].join('\n')))return;
     await ctx.commit([[x.id,{current_key:v.key,params:{load_mA:v.mA}}]],x.ref)
    },'按该候选重新计算…');
    const form=el.querySelector('.cvPersonal');
    if(form)attach(form,x,ctx)
   })
  }
  find('[data-mode]').onchange=task(async()=>ctx.mode(find('[data-mode]').value));
  if(ctx.cases.length){
   const cases=find('[data-cases]');
   const key=q=>{
    if(Array.isArray(q))return q.map(key);
    if(!q||typeof q!=='object')return q;
    return Object.fromEntries(Object.keys(q).sort().map(k=>[k,key(q[k])]))
   };
   const normalized=q=>JSON.stringify(key({edits:{},gpio:{},logic:{},purposes:{},...q}));
   const index=ctx.cases.findIndex(c=>normalized(c.scenario)===normalized(r.scenario));
   cases.selectedIndex=Math.max(0,index);
   const showCase=()=>find('[data-case-notes]').textContent=(+cases.value===index?'当前工况 · ':'待载入 · ')+(ctx.cases[+cases.value].notes||[]).join(' ');
   cases.onchange=showCase;showCase();
   find('[data-open-case]').onclick=task(()=>ctx.openCase(+cases.value),'正在从项目载入工况…')
  }
  find('[data-filter]').onchange=find('[data-sheets]').onchange=find('[data-search]').oninput=draw;
  find('[data-close]').onclick=ctx.close;
  find('[data-json]').onclick=()=>download('RC-Lab-coverage.json',r);
  find('[data-offline]').onclick=()=>download('RC-Lab-coverage.html',sheet(r,ctx.previous),'text/html;charset=utf-8');
  if(ctx.previous)find('[data-undo]').onclick=task(ctx.undo,'恢复之前的场景…');
  const file=find('[data-replay-file]'),feedback=find('[data-replay-status]');
  find('[data-replay]').onclick=()=>{file.value='';file.click()};
  file.onchange=task(async()=>{
   const f=file.files[0];if(!f)return;
   feedback.hidden=false;feedback.textContent='正在核对原图与场景输入…';
   try{
    if(f.size>32*1024*1024)throw Error('请使用 32 MiB 以内的模型补全 JSON。');
    const {format,revision,scenario,scenario_key,mode}=JSON.parse(await f.text());
    if(!ctx.valid())return;
    await ctx.replay({format,revision,scenario,scenario_key,mode});
    feedback.hidden=true
   }catch(e){feedback.textContent='未载入，保留原场景。'+e.message}
  },'从输入重新求解…');
  find('[data-fill]').onclick=task(async()=>{
   if(!ctx.valid()||!confirm('将全图以下空白项作为单个场景假设，已有值保留。\n'+ready.map(x=>x.ref+' · '+x.ready.token+' '+x.ready.condition).join('\n')))return;
   await ctx.commit(ready.map(x=>[x.id,{current_key:x.ready.key,params:{load_mA:x.ready.mA}}]))
  });
  draw()
 }
 return {render}
})();
