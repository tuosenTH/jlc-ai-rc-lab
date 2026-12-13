'use strict';
// The static view owns only its scenario. Model approval and original netlists are out of scope.
const dcOrigins={frame:'原图分区',title:'原图标题推断',overlap:'边界待核',hierarchy:'层次图纸',auto:'自动补分',user:'手动分区'};
const dcStates={uncertain:'临界待核',sat:'饱和',active:'放大',off:'关断 / 释放',low:'下拉',forward:'正向导通',reverse:'反向钳位',regulate:'分流调节'};
let dcGeneration=0;
async function renderStatic(){
 const ticket=++dcGeneration;
 const d=await api('static_plan');

 if(ticket!==dcGeneration||tab!=='static')return;
 const box=$('static'),key='rc.dc.v1.'+d.revision;
 let scenario={revision:d.revision,ground:d.ground||'',edits:{},sources:d.sources.slice(0,1).map(s=>({...s}))};
 if(d.demo)scenario.edits.U2={params:{load_mA:8}};
 let restored=false;
 try{const saved=JSON.parse(localStorage.getItem(key));if(saved?.revision===d.revision){scenario=saved;restored=true}}catch{}
 const selectedKeys=Object.fromEntries(Object.entries(scenario.edits).filter(([,e])=>e.current_key?.startsWith('web-')).map(([id,e])=>[id,e.current_key]));
 const loadCatalog=await api('static_loads',{revision:d.revision,mode:'active',selected:selectedKeys});
 if(ticket!==dcGeneration||tab!=='static')return;
 let active='',result=null,epoch=0,compareSeq=0;
 const names=new Map(d.items.map(r=>[r.id,r.ref]));
 const options=(values,current)=>values.map(n=>`<option value="${esc(n)}" ${n===current?'selected':''}>${esc(n)}</option>`).join('');
 const edits=id=>Object.hasOwn(scenario.edits,id)?scenario.edits[id]:{};
 const patch=(id,edit)=>{scenario.edits={...scenario.edits,[id]:{...edits(id),...edit}};dirty()};
 const count=()=>Object.entries(d.origins).map(([k,v])=>dcOrigins[k]+' '+v+' 件').join('　');
 function dirty(){
  epoch++;compareSeq++;show('dcComparison','');result=null;$('dcExport').disabled=true;
  if($('dcLoadRows')?.childElementCount)queueMicrotask(currentPanel);
  show('dcResult',note('场景已更改，重新求解后查看结果。'));
  try{localStorage.setItem(key,JSON.stringify(scenario));$('dcSaving').textContent='已保存在本机浏览器 · 仅该图纸版本'}catch{$('dcSaving').textContent='仅当前页面保留'}
 }
 show('static',`<div class="lead"><div><h1>简化静态仿真</h1><p>按原图分区查看直流负载。切换分组不会切断跨区连接。</p></div>
 <div class="row"><button id="dcReset">重置场景</button><button id="dcExport" disabled>导出结果</button></div></div>
 <section class="paper"><div class="line"><h2>电源与信号边界</h2><label>参考地 <select id="dcGround">${options(['',...d.nets],scenario.ground)}</select></label></div>
 <p>选定的输出按理想电压源计算。分压反馈在求解时按场景阻值重算，手动指定的电压优先。请核对使能和负载。</p>
 <div id="dcSources"></div><div class="row"><button id="dcAdd">＋ 添加边界源</button><small id="dcSaving">${restored?'已恢复本机场景':d.demo?'独立示例 · U2 假设 8 mA，可修改':'网络名与模板仅是建议，运行前请核对'}</small></div>
 <details id="dcCurrents" open><summary id="dcLoadSummary">芯片耗流</summary>
 <div class="line"><label>建议场景 <select id="dcMode"><option value="active">工作</option><option value="idle">待机</option><option value="sleep">低功耗</option></select></label>
 <button id="dcApplyLoads" disabled>仅填入未设置的建议</button></div>
 <p>切换场景只更新建议。批量填入仅限有唯一典型值的空白项，已填值保留。点击位号可手填，运行时只计算接入所选电源的支路。</p>
 <small>联网查找会向所选 Codex 服务发送公开型号、厂商和料号并读取公开手册，可能消耗额度。AI 候选需逐项核对。</small>
 <div id="dcLoadRows"></div><div id="dcComparison"></div></details>
 <div class="dcAction"><span>${esc(count())}</span><button id="dcRun" class="primary">求解直流工作点</button></div></section>
 <div id="dcResult" aria-live="polite"></div>
 <section class="paper"><div class="line"><h2>分区与器件假设</h2><input id="dcFind" type="search" placeholder="筛选位号、型号或分区" aria-label="筛选静态元件"></div>
 <p>原图框优先，标题推断和自动补分可修正。编辑模块名可移动元件，同名手动分组会合并。未提供参数的负载列入缺口。</p>
 ${!d.origins.frame&&!d.origins.hierarchy?note('未读取到明确分区。按原图标题、引脚和网络建议归属，请核对。'):''}<div id="dcGroups"></div><div id="dcRows"></div></section>`);
 function sources(){
  show('dcSources',scenario.sources.map((s,i)=>`<div class="dcSource"><label>输出网络<select data-net="${i}">${options(['',...d.nets],s.net)}</select></label>
  <label>电压 / V<input type="number" step="any" data-volts="${i}" value="${esc(s.volts??'')}"></label>
  <span>${esc([names.get(s.owner),s.source||'用户指定'].filter(Boolean).join(' · '))}</span><button class="plain" data-remove="${i}">移除</button></div>`).join(''));
  all('[data-net]',box).forEach(el=>el.onchange=()=>{
   const s=d.sources.find(s=>s.net===el.value);
   scenario.sources[+el.dataset.net]=s?{...s}:{net:el.value,volts:null,owner:''};sources();dirty()
  });
  all('[data-volts]',box).forEach(el=>el.oninput=()=>{const source=scenario.sources[+el.dataset.volts];source.volts=el.value===''?null:Number(el.value);source.source='手动设定';source.manual=true;el.closest('.dcSource').querySelector('span').textContent=[names.get(source.owner),source.source].filter(Boolean).join(' · ');dirty()});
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
  if(el){el.open=true;el.scrollIntoView({block:'center'})}
 }
 function editor(el,r){
  const e=edits(r.id),params=e.load?{load_mA:null}:r.params;
  const fields=Object.entries(params).map(([k,val])=>{
   const value=e.params?.[k]??val;
   const field=d.options[k]?`<select data-field="${k}">${d.options[k].map(v=>`<option value="${v}" ${v===value?'selected':''}>${({on:'有效 / 导通',off:'关闭',unknown:'未指定'})[v]}</option>`).join('')}</select>`:
    `<input type="number" step="any" data-field="${k}" placeholder="待填写" value="${esc(value??'')}">`;
   return `<label>${esc(d.labels[k]||k)}${field}</label>`
  }).join('');
  el.innerHTML=`<div class="dcInputs"><label>模块名称<input data-group-name maxlength="110" value="${esc(e.group||r.group_name)}"></label>
  <label>处理方式<select data-use><option value="normal">应用简化规则</option><option value="open" ${e.open?'selected':''}>明确开路</option><option value="load" ${e.load?'selected':''}>指定等效负载</option></select></label>
  ${e.load?['供电','回流'].map((s,i)=>`<label>${s}<select data-load="${i}">${options(['',...new Set(r.nets)],e.load[i])}</select></label>`).join(''):''}${e.open?'':fields}</div>
  <p>${esc(r.source)} · ${esc(r.page)}　${safeLink(r.datasheet,'型号资料')}</p>
  <p>${esc(Object.entries(r.ports).map(([k,n])=>k+' → '+n).join('　')||r.nets.join(' / '))}</p>
  <div class="row"><button data-back>恢复本件</button><button data-locate ${window.opener?'':'disabled'}>定位原图</button><button data-ai>AI 建议功能</button>
  <small>仅发送型号及引脚角色，使用所选 Codex 服务，不自动替换。</small></div><div data-advice></div>`;
  el.querySelector('[data-group-name]').onchange=ev=>{patch(r.id,{group:ev.target.value.trim()||r.group_name});active='';populate()};
  el.querySelector('[data-use]').onchange=ev=>{
   const mode=ev.target.value;
   scenario.edits={...scenario.edits,[r.id]:{...(e.group?{group:e.group}:{}),...(mode==='open'?{open:true}:mode==='load'?{load:[r.ports.supply||'',r.ports.return||'']}: {})}};
   dirty();focus(r.id)
  };
  all('[data-load]',el).forEach(s=>s.onchange=()=>{const load=[...edits(r.id).load];load[+s.dataset.load]=s.value;patch(r.id,{load})});
  all('[data-field]',el).forEach(f=>f.oninput=()=>{
   const k=f.dataset.field,ps={...edits(r.id).params};
   if(f.value==='')delete ps[k];else ps[k]=d.options[k]?f.value:Number(f.value);
   if(k==='load_mA'){delete edits(r.id).current_key;pending.delete(r.id)}
   patch(r.id,{params:ps});
   if(k==='target'){const src=scenario.sources.find(s=>s.owner===r.id);if(src){src.volts=ps[k]??r.params.target;src.manual=true;sources();dirty()}}
   if(k==='load_mA')el.previousElementSibling.querySelector('span').textContent=(edits(r.id).load?'自定负载':r.function)+(ps[k]!=null?' · '+ps[k]+' mA':'')
  });
  el.querySelector('[data-back]').onclick=()=>{delete scenario.edits[r.id];const src=scenario.sources.find(s=>s.owner===r.id),original=d.sources.find(s=>s.owner===r.id);if(src&&original){Object.assign(src,original,{manual:false});sources()}dirty();focus(r.id)};
  el.querySelector('[data-locate]').onclick=()=>{window.opener?.postMessage({locate:r.id,project},location.origin);window.opener?.focus()};
  el.querySelector('[data-ai]').onclick=task(async()=>{
   const response=await api('static_advice',{id:r.id,ai:true});
   el.querySelector('[data-advice]').innerHTML=note(response.title?'AI 建议 · '+response.title:'现有证据不足，保留待核。')+details('请求回执',pre(response.receipt))
  },'正在核对芯片功能…')
 }
 function display(v){
  const jump=x=>`<button class="plain" data-jump="${esc(x.id)}">${esc(x.ref)}</button>`;
  const fmt=x=>num(Math.abs(x)<1e-9?0:x,7);
  const report=v.rails.map(a=>`<div class="dcRail"><small>${esc(a.net)}　${fmt(a.volts)} V</small><strong>${!v.complete&&Math.abs(a.mA)<1e-9?'总电流待定':fmt(a.mA)+' mA'}</strong><p>${fmt(a.mA)} mA · ${fmt(a.mW)} mW · 已建模支路${v.missing.length?'，总电流待定':''}</p>${Object.entries(a.modules).map(([label,i])=>`<div class="line"><span>${esc(label)}</span><b>${fmt(i)} mA</b></div>`).join('')}</div>`).join('');
  const state=v=>dcStates[v]||v||'';
  show('dcResult',`<section class="paper"><div class="line"><h2>直流工作点 · 已求解</h2><span class="badge ${v.complete?'':'wait'}">${v.complete?'所选范围已计算':'负载或条件不完整'} · ${esc(v.conditions)}</span></div><div class="dcRails">${report}</div>${note(v.scope,v.complete?'notice':'problem')}
  ${v.alerts.map(a=>note(a.ref+' · '+a.reason+(a.fix?' '+a.fix:''),['critical','high'].includes(a.severity)?'critical':'notice')).join('')}
  ${v.missing.length?details('未计入的器件 · '+v.missing.length,table(['定位','原因'],v.missing.map(x=>[jump(x),esc(x.reason)])),true):''}
  ${v.warnings.length?details('原图电气检查 · '+v.warnings.length,v.warnings.map(x=>note(x,'problem')).join('')):''}
  ${details('模块净吸收功率 · 已建模部分',table(['模块','mW'],Object.entries(v.modules).map(([n,x])=>[esc(n),fmt(x)]))+note('负值表示该模块向外供能。上游回算不重复计入下游功率。'))}
  ${v.loads?.length?'<h3>已计入的芯片负载</h3>'+table(['位号','供电','电流 / mA','依据及条件'],v.loads.map(x=>[jump(x),esc(x.supply+' · '+fmt(x.volts)+' V'),fmt(x.mA),esc(x.source)+(x.evidence?'<br>'+esc(currentData.columns[x.evidence.column]+' · '+x.evidence.condition)+' '+safeLink(x.evidence.url,'手册'):'')])):''}
  <h3>支路电流与功耗</h3>${table(['位号','模块','方向','状态','mA','mW'],v.flows.map(f=>[jump(f),esc(f.module),esc(f.a+' → '+f.b),esc([state(v.states[f.id]),state(f.label)].filter(Boolean).filter((v,i,a)=>a.indexOf(v)===i).join(' · ')),fmt(f.mA),fmt(f.mW)]))}
  ${details('节点电压 · '+Object.keys(v.volts).length,table(['网络','电压 / V'],Object.entries(v.volts).map(([n,x])=>[esc(n),fmt(x)])),true)}
  ${details('原始网表与工作区复算 · '+v.iterations+' 轮',pre(v.netlist)+pre(v.node_map)+pre(v.history))}</section>`);
  all('[data-jump]',box).forEach(b=>b.onclick=()=>focus(b.dataset.jump));
  $('dcResult').scrollIntoView({block:'start'})
 }
 $('dcFind').oninput=populate;
 $('dcExport').onclick=()=>{if(result)download('RC-Lab-static-'+d.revision.slice(0,10)+'.json',result)};
 $('dcRun').onclick=task(async()=>{
  const t=++epoch;result=null;$('dcExport').disabled=true;
  show('dcResult',note('ngspice 正在求解…'));
  try{
   const v=await api('static_run',scenario);
   if(t!==epoch||dcGeneration!==ticket)return;
   result=v;display(v);$('dcExport').disabled=false
  }catch(e){if(t===epoch)show('dcResult',note(e.message,'critical'));throw e}
 },'计算直流工作点…');
 sources();populate()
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
   const supply=r.ports.supply,ret=r.ports.return;
   const possible=supply&&ret&&!edit.open&&!edit.load;
   const opts=entry.options;
   const suggested=opts.filter(x=>x.mode===mode&&x.column==='typ'&&!x.caution&&x.mA>0);
   if(!pending.has(id)&&!locked&&possible&&suggested.length===1)pending.set(id,suggested[0].key);
   const key=pending.has(id)?pending.get(id):selected;
   const x=opts.find(o=>o.key===key);
   const present=selected?opts.find(o=>o.key===selected):null;
   const inUse=edit.open?'已指定开路':edit.load?'手动指定供电对':edit.params?.load_mA!=null?
    num(edit.params.load_mA,7)+' mA · '+(present?present.label:selected?'已选联网依据':'手填，已保留'):'尚未指定';
   const voltage=scenario.sources.find(s=>s.net===supply)?.volts;
   const mismatch=x?.test_V!=null&&voltage!=null&&Math.abs(voltage-x.test_V)>1e-6;
   const canBatch=!!(x&&!locked&&possible&&suggested.length===1&&suggested[0].key===key&&!mismatch);
   if(canBatch)count++;
   const search=entry.search;
   const proof=x?`<p>${esc(x.token+' = '+num(x.mA,8)+' mA　'+x.condition)} ${safeLink(x.url,'第 '+x.page+' 页')}</p>
    ${x.caution?note(x.caution,'problem'):''}${mismatch?note('所选边界电压与手册测试电压不一致，需逐项核对。','problem'):''}
    ${x.location?details('AI 原文定位与表列',pre({原文:x.location.quote,页:x.page,表列:x.column_check?.column||'未核实',摘要:x.sha256})):''}`:'';
   rowHtml.push(`<div class="loadRow" data-current="${esc(id)}">
    <div><button class="plain" data-open-load>${esc(r.ref+' · '+r.mpn)}</button><small>${esc((supply||'待确认')+' → '+(ret||'待确认'))}</small><small>${esc(inUse)}</small></div>
    <div><select aria-label="${esc(r.ref)} 耗流工况" data-choice-load><option value="">${opts.length?'选择一个工作点':'无匹配的本地工作点'}</option>
     ${opts.map(o=>`<option value="${esc(o.key)}" ${key===o.key?'selected':''}>${esc(modeName(o)+'　'+o.token+(o.location?' · AI':'')+(o.caution?' · 待核':''))}</option>`).join('')}</select>
    ${proof}${entry.reason?'<small>'+esc(entry.reason)+'</small>':''}
    ${search?details('联网查找 · '+(search.receipt?.searches||0)+' 次网页操作'+(search.cached?' · 缓存':''),search.notes.map(t=>note(t)).join('')+(search.links||[]).map(u=>safeLink(u,'公开手册')).join(' ')+pre(search.receipt||{}),!search.receipt||!search.links?.length):''}</div>
    <div><button data-take-load ${!x||!possible||key===selected?'disabled':''}>${locked?'替换场景值':canBatch?'采用建议':'核对后采用'}</button>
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
    if(!confirm(names.get(id)+' · '+modeName(x)+'，将以 '+x.token+' 作为场景假设。'+(x.caution||'')+'确认使用？'))return;
    applyLoad(id,x);currentPanel();populate()
   };
   const compare=el.querySelector('[data-compare-load]');
   if(compare)compare.onclick=task(async()=>{
    const seq=++compareSeq,keys=loads.get(id).options.slice(0,10).map(x=>x.key);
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
  patch(id,{current_key:x.key,params:{...edits(id).params,load_mA:x.mA}});pending.delete(id)
 }
 $('dcMode').onchange=()=>{pending.clear();currentPanel()};
 $('dcApplyLoads').onclick=()=>{
  for(const [id,entry] of loads){
   const m=edits(id),r=lookupRow(id),v=scenario.sources.find(s=>s.net===r.ports.supply)?.volts;
   if(m.open||m.load||m.params?.load_mA!=null||!r.ports.supply||!r.ports.return)continue;
   const eligible=entry.options.filter(x=>x.mode===$('dcMode').value&&x.column==='typ'&&!x.caution&&x.mA>0);
   const x=eligible[0];
   if(eligible.length!==1||x.key!==pending.get(id)||(x.test_V!=null&&v!=null&&Math.abs(v-x.test_V)>1e-6))continue;
   applyLoad(id,x)
  }
  populate();currentPanel()
 };
 currentPanel();


}
