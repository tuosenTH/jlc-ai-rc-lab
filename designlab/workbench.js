'use strict';
const $=id=>document.getElementById(id), all=(sel,base=document)=>Array.from(base.querySelectorAll(sel));
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const show=(id,markup)=>{$(id).innerHTML=markup};
const note=(s,cls='notice')=>`<div class="${cls}">${esc(s)}</div>`;
const details=(title,body,opened=false)=>`<details ${opened?'open':''}><summary>${esc(title)}</summary>${body}</details>`;
const pre=v=>`<pre>${esc(typeof v==='string'?v:JSON.stringify(v,null,2))}</pre>`;
const table=(titles,body)=>`<div class="scroll"><table><thead><tr>${titles.map(x=>`<th>${esc(x)}</th>`).join('')}</tr></thead><tbody>${body.map(row=>'<tr>'+row.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')}</tbody></table></div>`;
const num=(v,n=5)=>typeof v==='number'?(Number.isFinite(v)?Number(v.toPrecision(n)).toString():'—'):String(v??'—');
const safeLink=(u,title)=>/^https:\/\/[a-z0-9.-]+\//i.test(u||'')?`<a href="${esc(u)}" target="_blank" rel="noreferrer noopener">${esc(title)} ↗</a>`:'';
const statusNames={missing:'缺模型',unknown:'型号待确认',reviewed:'已审核',bound:'已有模型',terminal:'外部端子',assembly:'核对装配',pending_pins:'脚序待确认'};
const results={prepared:'有试算草稿',awaiting_review:'待本人审核',blocked:'绑定受阻',default:'仅默认演示',nominal:'原图标称值',unavailable:'资料不足',found:'已找到候选',family:'仅有系列资料',not_found:'未找到可用资料',network:'部分站点未能访问',offline:'本机未命中',conflict:'来源或型号待核对',hit:'命中',miss:'无匹配',ambiguous:'不唯一',restricted:'访问受限',unconfirmed:'未确认'};
const query=new URLSearchParams(location.search);
let project=query.get('project'),study=null,ctx,part,entry=null,activePath='find',filter='missing',draft=null,seq=0,tab='review',busy=0,reportCache={},pinSeq=0;
const sourceQueue=new Map();let searching=false,stopSearch=false;
const buffers=new Map(), byId=id=>ctx.instances.find(x=>x.id===id);
function message(text){$('progress').textContent=text}
function error(e){$('error').hidden=!e;$('error').textContent=e?.message||e||''}
async function api(action,data={}){
 const h={'Content-Type':'application/json','X-RC-Lab':'design'};
 if(data.ai===true)data.configured=$('profile').value==='configured';
 if(action==='study_save')h['X-RC-Study']='confirm';
 if(['decide','undo'].includes(action))h['X-RC-Review']='confirm';
 const res=await fetch('/design/'+action,{method:'POST',headers:h,body:JSON.stringify({project,...data})});
 const obj=await res.json();
 if(!res.ok||obj.error)throw Error(obj.error||'任务未完成');
 return obj;
}
function task(fn,progress='处理中…'){
 return async function(...args){
  if(this?.disabled)return;
  const btn=this instanceof HTMLButtonElement?this:null;
  error('');message(progress);busy++;syncApproval();
  if(btn)btn.disabled=true;
  try{await fn(...args);if($('progress').textContent===progress)message('已更新')}
  catch(e){error(e);message('操作未完成')}
  finally{busy--;if(btn)btn.disabled=false;syncApproval()}
 };
}
function download(name,value,type='application/json'){
 const url=URL.createObjectURL(new Blob([typeof value==='string'?value:JSON.stringify(value,null,2)],{type}));
 const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),3000);
}
function press(group,key,value){
 all('button['+key+']',group).forEach(b=>b.setAttribute('aria-pressed',b.getAttribute(key)===value));
}
function paintList(){
 if(tab==='static'&&dcSidebar){dcSidebar.paint();return}
 if(!ctx)return;
 const s=$('filter').value.trim().toUpperCase();
 let rows=ctx.instances.filter(r=>(filter==='all'||filter==='reviewed'&&r.state==='reviewed'||filter==='missing'&&['missing','unknown','pending_pins','assembly'].includes(r.state))&&
   [r.ref,r.identity.mpn,r.identity.sku,r.value,...r.nets].join(' ').toUpperCase().includes(s));
 $('counts').textContent=`${ctx.missing_current} 项缺口，${Object.keys(ctx.bindings).length} 项已审核，共 ${ctx.instances.length} 项`;
 show('parts',rows.map(r=>`<button data-part="${esc(r.id)}" aria-pressed="${part?.id===r.id}" class="part"><strong>${esc(r.ref)}</strong><span title="${esc(r.identity.mpn)}">${esc(r.identity.mpn||r.value||'未知型号')}<small>${esc(statusNames[r.state])}${reportCache[r.id]?' · '+esc(results[reportCache[r.id]]):''}</small></span></button>`).join('')||note('当前筛选没有匹配的元件。可切换到全部。'));
 all('[data-part]').forEach(b=>b.onclick=task(()=>choosePart(b.dataset.part),'读取元件资料…'));
}
function setFilter(f){if(tab==='static'&&dcSidebar){dcSidebar.filter(f);return}filter=f;press($('filters'),'data-filter',f);paintList()}
function path(name){
 if(activePath!==name)invalid();
 activePath=name;press($('paths'),'data-path',name);
 for(const k of ['find','upload','manual','replace'])$(k+'Path').hidden=k!==name;
 if(name==='manual'&&entry?.vendor)useEntry(null);
 if(name==='manual'&&entry?.grade==='default'){
  const values=currentValues(),edited=all('[data-param]').filter(el=>el.dataset.user==='yes').map(el=>el.dataset.param);
  useEntry(null,values);
  for(const el of all('[data-param]'))if(edited.includes(el.dataset.param))el.dataset.user='yes';
 }
 if(name==='replace'&&entry&&!$('substitute').value)useEntry(null);
 if(name==='replace'&&entry&&!entry.id)useEntry(null);
}
async function refresh(preferred){
 const data=await api('context');ctx=data;
 for(const id of ctx.prepared_ids||[])reportCache[id]='prepared';
 $('projectName').textContent=(query.get('project')?'原理图副本':query.get('tab')==='static'?'静态仿真示例':'缺模型演示')+' / '+(typeof ctx.sheet==='string'?ctx.sheet:'已导入原理图')+' · '+(ctx.source||ctx.design).slice(0,10);
 show('kind',Object.entries(ctx.types).map(([k,t])=>`<option value="${k}">${esc(t.title)} · ${k}</option>`).join(''));
 if(!ctx.missing_current)setFilter('all');
 const selected=byId(preferred)||ctx.instances.find(r=>['missing','pending_pins','unknown'].includes(r.state))||ctx.instances[0];
 if(!selected)throw Error('所选图纸没有可检查元件。请重新选择图纸组。');
 if(query.get('tab')==='static'&&!part){part=selected;paintList()}
 else await choosePart(selected.id);
 indexGaps().catch(e=>{$('indexed').textContent=e.message});
}
async function indexGaps(){
 let pos=0,total=ctx.groups.length;
 while(pos<total){
  const b=await api('batch',{offset:pos,limit:60});
  for(const item of b.items)for(const id of item.ids)if(!sourceQueue.has(id)&&!ctx.prepared_ids?.includes(id))reportCache[id]=item.status;
  pos+=b.items.length;if(!b.items.length)break;
  $('indexed').textContent=`已查本机索引 ${pos} / ${total} 组`;
 }
 paintList();
}
function invalid(){
 formRevision++;draft=null;$('signPanel').hidden=true;$('ack').checked=false;$('save').checked=false;
 $('testState').textContent='待试算';$('testState').className='badge wait';
 show('trialPanel','<div class="empty">参数或目标已更新。生成候选后可查看试算曲线、原始网表和参数来源。</div>');
 syncApproval();
}
function readForm(){
 const params={};
 for(const el of all('[data-param]')){
  if(el.value.trim()===''||!el.validity.valid)throw Error('请检查参数范围与数值');
  if(el.dataset.user==='yes'||Number(el.value)!==Number(el.dataset.origin))params[el.dataset.param]=Number(el.value);
 }
 return params;
}
function currentValues(){
 return Object.fromEntries(all('[data-param]').map(el=>[el.dataset.param,el.value]));
}
function remember(){
 if(!part)return;
 buffers.set(part.id,{feature:$('feature').value,text:$('sourceText').value,substitute:$('substitute').value,
  resolution:$('resolution').value,kind:$('kind').value,values:currentValues(),entry,path:activePath,
  edited:all('[data-param]').filter(el=>el.dataset.user==='yes').map(el=>el.dataset.param),
  picks:Object.fromEntries(all('[data-param][data-choice]').map(el=>[el.dataset.param,el.dataset.choice]))});
}
async function choosePart(id){
 if($('partTitle').dataset.initialized)remember();
 $('partTitle').dataset.initialized='1';
 const token=++seq;
 part=byId(id);entry=null;invalid();paintList();
 $('partTitle').textContent=part.ref+' · '+(part.identity.mpn||part.value||'未知型号');
 $('partState').textContent=statusNames[part.state];
 $('identity').textContent=[part.identity.manufacturer,part.identity.package,part.identity.sku,ctx.page_names?.[part.page]].filter(Boolean).join(' / ')||'缺少完整封装或制造商信息';
 $('locate').disabled=!window.opener;
 $('file').value='';
 const buf=buffers.get(id);
 for(const [k,v] of Object.entries({feature:buf?.feature,sourceText:buf?.text,substitute:buf?.substitute,resolution:buf?.resolution}))$(k).value=v||'';
 for(const k of ['findResults','uploadResults','replaceResults','specialResult','batch','currentModel','evidence'])show(k,'');
 if(ctx.bindings[id]){
  show('currentModel',note('当前副本使用版本 '+ctx.bindings[id].slice(0,14)+'，重新试算不会覆盖它。','ok')+'<button id="undo">撤销该版本</button>');
  $('undo').onclick=task(()=>undo(ctx.bindings[id]));
 }
 $('kind').value=buf?.kind||part.kind;
 path(buf?.path||'find');
 useEntry(buf?.entry||null,buf?.values);
 for(const el of all('[data-param]'))if(buf?.edited?.includes(el.dataset.param)){
  el.dataset.user='yes';
  if(Object.hasOwn(buf?.picks||{},el.dataset.param))el.dataset.choice=buf.picks[el.dataset.param];
 }
 if(tab!=='review')await go('review');
 const r=sourceQueue.get(id)||await api('find',{part:id,restore:true});
 if(seq!==token)return;
 if(r.restored){
  sourceQueue.set(id,r);
  reportCache[id]=r.prepared.grade==='default'?'default':r.prepared.status;
  const pos=$('parts').scrollTop;paintList();$('parts').scrollTop=pos;
 }
 renderSources(r,'findResults');
 if(!buf&&!entry&&activePath==='find'&&r.entries.length&&!all('[data-param]').some(el=>el.dataset.user)&&$('kind').value===part.kind){
  if(r.prepared&&r.prepared.part===id)await loadPrepared(r.prepared.version,false);
  else useEntry(r.entries[0]);
 }
 if(token!==seq)return;
 message('来源和引脚可核对，试算不会修改工程');
}
function researchPanel(r){
 if(!r)return '';
 const state={reused:'复用已审核版本',no_identifier:'没有可公开检索的型号',error:'本次未完成',located:'已定位原文片段',leads:'有来源待核对',not_found:'未找到匹配来源'};
 const labels={typ:'典型',nominal:'标称',test:'测试条件',min:'下限',max:'上限',range:'范围',unknown:'性质待核'};
 let text=`<div class="research"><div class="line"><b>AI 联网补模</b><span class="badge">${esc(state[r.state]||r.state)}</span></div>`;
 if(r.receipt)text+=`<p>${esc(r.receipt.requested_model)} · 轻度 · ${r.receipt.searches} 次网页操作 · ${r.sources.length} 个来源${r.cached?' · 复用 24 小时内的检索':''}</p>`;
 if(r.message)text+=note(r.message,'problem');
 if(r.scope)text+='<p>AI 建议范围　'+esc(r.scope)+'</p>';
 if(r.alternate)text+=note('已补查其他公开来源 · '+r.alternate.receipt.searches+' 次网页操作。');
 if(r.reread)text+=note('已另行复读 '+r.reread.excerpts+' 行公开手册。'+(r.reread.missing||''));
 for(const s of r.sources){
  const link=safeLink(s.url,(s.brand||'来源')+' · '+(s.mpn||'待核型号'));
  const identity=s.identity_hit?'已定位型号或公开料号':'身份待核';
  const source=s.download==='ok'?identity:s.detail||'没有可代入的原文参数';
  text+='<div class="researchSource">'+link+'<small>'+esc(source)+'</small>';
  if(s.product_link)text+='<p>'+safeLink(s.product_link.url,'核对公开料号')+' · '+esc(s.product_link.sku+' → '+s.product_link.mpn)+'</p>';
  if(s.corroboration)text+='<p>'+safeLink(s.corroboration.url,'在关联公开手册中交叉核对')+' · '+(s.corroboration.identity_hit?'已定位型号':'待核型号')+'</p>';
  if(s.facts.length){
   const rows=s.facts.map(x=>{
    const point=x.location;
    const title=ctx.types[r.kind]?.fields[x.key]?.label||x.key;
    const column=x.table_column?' · 列坐标已核对':'';
    const correction=x.corrected_from?'（由 '+x.corrected_from+' 修订）':'';
    return [esc(title)+'<br><small>'+esc((labels[x.column]||'待核')+column)+'</small>',esc(x.token+correction),
            x.rejected?esc(x.rejected):point?esc('第 '+point.page+' 页 · '+point.first+'–'+point.last+' 行'):'原文待核'];
   });
   text+=table(['字段','资料值','核对结果'],rows);
   text+=details('工况和原文',s.facts.map(x=>x.rejected?'':`<p><b>${esc(x.token)}</b>　${esc(x.condition)}<br>${esc(x.location?.quote||x.quote)}<br><small>${esc(x.location?'已定位原文片段，仍需核对表头与适用列。':'AI 提供的摘录，尚未复核。')}</small></p>`).join(''));
  }
  text+='</div>';
 }
 if(r.receipt)text+=details('检索回执与查询范围',pre({query:r.query,searched_at:r.searched_at,...r.receipt,alternate:r.alternate?.receipt,reread:r.reread?.receipt}));
 return text+'</div>';
}
function renderSources(report,id){
 let html='';
 if(id==='findResults')$('searchStatus').textContent=(results[report.status]||report.status)+(report.cached?' · 本机缓存':'')+'。'+report.impact;
 else html+=note(results[report.status]||report.status);
 const product=report.catalog_product;
 if(product?.mpn&&report.log.some(l=>l.source==='型号核对'&&l.state==='conflict')){
  html+=note('原图与商城的型号不一致，暂不自动替换。','critical')+
   table(['原图标注','商城型号','公开料号'],[[esc(report.query.mpn||'未注明'),esc(product.mpn),safeLink(product.url,product.sku)||esc(product.sku)]]);
 }
 if(report.restored)html+=note('已恢复本机未处理的试算草稿。资料可能更新，可重新检索。');
 if(report.draft_error)html+=note(report.draft_error,'problem');
 if(report.prepared){
  const v=report.prepared,label=v.grade==='default'?'类别默认演示':v.fixture_only?'局部台架':'试算草稿';
  html+=note(label+' '+v.version.slice(0,12)+' · '+(v.passed?'求解完成':'数值复核未通过')+' · '+(v.status==='blocked'?'绑定受阻':'待本人审核'),v.status==='blocked'?'problem':'ok')+
    '<button class="plain" data-draft>载入草稿并重新试算</button>';
 }
 if(report.pin_proof?.state==='error')html+=note(report.pin_proof.message,'problem');
 if(report.assembly)html+=note('已根据封装与功能生成组合草稿，原有局部模型保留在来源列表。');
 html+=researchPanel(report.research);
 if(report.scanned)html+=details('扫描件 · 需手动核对的原页',note(report.scanned.warning,'problem')+
     safeLink(report.scanned.url,'查看公开图纸')+report.scanned.rows.map(r=>'<p>第 '+r.page+' 页第 '+r.line+' 行　'+esc(r.quote)+'</p>').join(''),true);
 if(report.next_steps?.length)html+=details('补齐资料的三种方式',report.next_steps.map((s,i)=>'<button class="plain remedy" data-remedy="'+['upload','manual','replace'][i]+'">'+esc(s)+'</button>').join(''),true);
 if(report.attempts?.length)html+=details('未通过的候选',pre(report.attempts));
 html+=report.gaps.map(s=>note(s,'problem')).join('');
 if(report.warnings.length)html+=details('跨来源核对 · '+report.warnings.length,report.warnings.map(s=>note(s,'problem')).join(''),report.warnings.length<=2);
 html+=report.entries.map((v,i)=>`<button class="choice" data-entry="${i}"><span>${esc(v.mpn||'待核型号')}<small>${esc(v.source)} · ${esc(ctx.types[v.kind]?.title)}</small></span><span>选用</span></button>`).join('');
 if(report.manufacturer_links?.length)html+=details('原厂模型目录 · '+report.manufacturer_links.length+' 条',report.manufacturer_links.map(v=>'<p>'+esc(v.manufacturer+' · '+v.title)+' '+safeLink(v.url,'来源')+' '+safeLink(v.download,'厂商文件')+'<br>'+esc(v.identity==='other_brand'?'厂家不同，不可直接采用。':v.identity==='series'?'仅匹配系列。':'型号名命中，脚序与版本仍需确认。')+'</p>').join(''));
 html+=details('检索记录 · '+report.log.length+' 项',report.log.map(l=>`<p><b>${esc(l.source)} · ${esc(results[l.state]||l.state)}</b><br>${esc(l.detail)}<br><small>${esc(l.time)}</small></p>`).join(''));
 show(id,html);
 all('[data-remedy]',$(id)).forEach(b=>b.onclick=()=>{path(b.dataset.remedy);$(b.dataset.remedy+'Path').scrollIntoView({block:'nearest'})});
 const view=$(id).querySelector('[data-draft]');
 if(view)view.onclick=task(()=>loadPrepared(report.prepared.version,true),'载入并复核草稿…');
 all('[data-entry]',$(id)).forEach(b=>b.onclick=()=>{useEntry(report.entries[+b.dataset.entry]);error('')});
}
function useEntry(ev,restore){
 entry=ev;invalid();
 if(ev)$('kind').value=ev.kind;
 if(ev?.feature?.text&&!$('feature').value.trim())$('feature').value=ev.feature.text;
 const t=ctx.types[$('kind').value];
 let html=ev?note('当前采用 '+ev.source+' · '+(ev.mpn||part.identity.mpn),'ok'):'';
 if(ev){
  html+=[...ev.conflicts||[]].map(t=>note(t,'problem')).join('');
  if(ev.warnings?.length)html+=details('来源限制 · '+ev.warnings.length,ev.warnings.map(t=>note(t,'problem')).join(''),ev.warnings.length<=2);
  if(activePath==='replace'||ev.mpn&&ev.mpn!==part.identity.mpn)
   html+=table(['核对项','原件','候选'],[['型号',esc(part.identity.mpn),esc(ev.mpn||'待核')],['封装',esc(part.identity.package||'未知'),esc(ev.package||'未知')],['制造商',esc(part.identity.manufacturer||'未知'),esc(ev.manufacturer||'未知')]]);
  html+=safeLink(ev.url,'查看公开来源')+' '+safeLink(ev.pdf,'打开手册')+' '+safeLink(ev.corroboration?.url,'查看交叉核对手册');
  if(ev.feedback||ev.shunt_network||ev.programming)html+=details('原图外围参数',pre(ev.feedback||ev.shunt_network||ev.programming),true);
  if(ev.verified_rows)html+=details('手册页码、原文和拟合用途',pre(ev.verified_rows),true);
  if(ev.rows&&Object.keys(ev.rows).length)html+=details('原文与工况',Object.values(ev.rows).flat().map(r=>`<p>第 ${r.page} 页 · 第 ${r.line} 行　<b>${esc(r.token)}</b><br>${esc(r.quote)}</p>`).join(''));
  html+=details('证据、摘要与 AI 记录',pre(ev));
 }
 show('evidence',html);
 show('packageSummary',assemblyPanel(ev));
 $('resolutionLabel').hidden=!ev?.conflicts?.length&&!ev?.identity_conflict&&$('kind').value!=='DIODE_ARRAY';
 $('scope').textContent=t.scope+(t.fixture_only?' 本类别仅开放独立台架。':'');
 const needsCheck=new Set([...(ev?.bound_fields||[]),...(ev?.unlocated_fields||[]),...(ev?.conflict_fields||[])]);
 let inputs=Object.entries(t.fields).map(([k,f])=>{
  const base=Number(num(ev?.params?.[k]??f.default,13)),v=restore?.[k]??base;
  return [esc(f.label)+'<br><small>'+esc(f.unit||'无量纲')+'</small>',esc(num(f.default)),esc(ev?.params?.[k]!==undefined?num(ev.params[k],7)+(ev.assumed?.includes(k)?' *':''):'—'),
    `<input type="number" data-param="${k}" data-origin="${base}" aria-label="${esc(f.label)}" min="${f.min}" max="${f.max}" step="${f.integer?'1':'any'}" value="${esc(v)}">`+(needsCheck.has(k)?`<button class="plain fieldAck" data-ack-field="${k}">已核对此值</button>`:'')];
 });
 show('params',ev?.vendor?note('原厂子电路按下载原件试算。可切换到填写参数，建立可编辑等效版本。'):table(['字段','默认','资料','试算值'],inputs));
 all('[data-param]').forEach(el=>el.oninput=()=>{el.dataset.user='yes';delete el.dataset.choice;el.closest('td').className='edited';invalid()});
 all('[data-ack-field]').forEach(b=>b.onclick=()=>{
  const input=b.closest('td').querySelector('input');
  if(!input.value.trim()||!input.validity.valid){input.reportValidity();return}
  input.oninput();b.textContent='已核对';b.disabled=true;
 });
 parameterChoices(ev);
 refreshPins().catch(error);
}
function pinAudit(plan,ev){
 const audit=plan.audit,proof=ev?.pin_proof;
 if(!audit)return '';
 const labels={row:'原文行',matched:'名称同脚',symbol:'待查手册',columns:'需核对列',group:'仅确认同组',
               board_check:'板图差异',conflict:'不一致',document:'手册建议'};
 const body=audit.rows.map(p=>{
  const m=p.manual,where=m?'第 '+m.page+' 页 · '+m.line+' 行':'';
  return [esc(p.number),esc(p.symbol)+(p.no_wire?'<br><small>图中留空</small>':''),
   m?esc(m.name)+'<br>'+safeLink(proof?.url?proof.url+'#page='+m.page:'',where):'—',
   esc(p.net)+'<br><small>焊盘　'+esc(p.board||'无独立记录')+'</small>',esc(labels[p.state]||p.state)];
 });
 return details('引脚核对 · '+audit.matched+' / '+audit.total+' 脚名称与原文一致',
   (proof?.package?note('手册封装建议　'+proof.package+'。请核对订货后缀和脚位图。'):'')+
   (proof?.message?note(proof.message):'')+table(['脚号','符号','手册','网络与板图','核对'],body)+
   [...audit.issues,...audit.warnings,...(proof?.rejected||[])].map(x=>note(x,'problem')).join('')+
   (proof?.receipt?details('公开手册、页码及回执',safeLink(proof.url,'打开手册')+pre(proof)):''),
   !!audit.issues.length);
}
function assemblyPanel(ev){
 const a=ev?.assembly,proof=ev?.pin_proof;
 if(!a&&!proof?.blocks?.length)return '';
 let s='';
 if(a){
  s+='<section class="assembly"><h3>封装内的功能</h3>'+a.blocks.map(b=>
   `<div class="unit"><b>${esc(b.label)}</b><small>${esc(b.basis)} · ${esc(b.elements.join(' / '))}</small></div>`).join('');
  if(a.incomplete.length)s+=note('以下端口只参与局部电气试算，功能尚未完整实现。'+a.incomplete.join('、'),'problem');
  if(a.bench_fields.length)s+=note('仅在外部台架使用，绑定时由原图提供。'+a.bench_fields.map(k=>ctx.types[ev.kind].fields[k]?.label||k).join('、'));
  if(ev.network?.origins?.length)s+=note('AI 建议的附加负载　'+ev.network.origins.map(x=>x.port+'（'+x.number+' 脚）').join('、')+
    (ev.kind==='SENSOR_BUS9'?'。含输入阻抗、假设电容及有依据的开漏开关。':'。可将附加电容设为 0 关闭。'));
  s+='</section>';
 }
 if(proof?.blocks?.length)s+=details('AI 功能建议与手册依据 · '+proof.blocks.length+' 项',
    note('以下为资料解释，已实现的功能以组合模型及网表为准。')+
    proof.blocks.map(b=>'<p><b>'+esc(b.name)+'</b>　'+esc(b.description)+'<br><small>'+esc(b.pins.join('、'))+' 脚 · 第 '+esc(b.page)+' 页，第 '+esc(b.line)+' 行　'+esc(b.quote)+'</small></p>').join('')+
    note(proof.limitations||'暂未核对完整功能。','problem'));
 return s;
}
function parameterChoices(ev){
 const options=Object.entries(ev?.recommendations||{});
 show('recommendations','');
 if(!options.length||ev.vendor)return;
 const cards=options.map(([k,r])=>{
  const rows=r.choices.map((x,i)=>[esc(x.display),esc(x.source)+'<br><small>'+esc(x.reason.join('、'))+
     (x.condition?'<br>'+esc(x.condition):'')+'</small>'+(x.application_gap?note(x.application_gap,'problem'):'')+'<br>'+safeLink(x.url,x.page?'第 '+x.page+' 页':'来源')+
     (x.revision?'<br><small>资料指纹 '+esc(x.revision.slice(0,10))+'</small>':''),
     `<button class="plain select-value" data-field="${esc(k)}" data-index="${i}">填入试算</button>`]);
  return details(r.label+' · '+r.mode+' '+r.choices[0].display,
    (r.coupled.length?note('请同时核对相同工况的对应参数。'+r.coupled.join('、'),'problem'):'')+table(['候选值','来源和适用条件',''],rows),r.conflict);
 }).join('');
 show('recommendations','<h3>参数选择依据</h3>'+note('仅填入当前草稿。修改后请核对脚序、工作条件和差异依据，再重新试算。')+cards);
 for(const button of all('.select-value',$('recommendations')))button.onclick=()=>{
  const k=button.dataset.field,option=ev.recommendations[k].choices[+button.dataset.index];
  const input=all('[data-param]').find(x=>x.dataset.param===k);
  if(!input)return;
  input.value=String(option.value);input.dispatchEvent(new Event('input',{bubbles:true}));
  input.dataset.choice=button.dataset.index;
  message('已填入 '+ev.recommendations[k].label+' '+option.display+'，尚未重测。');
 };
}
async function refreshPins(){
 const n=++pinSeq,kind=$('kind').value;
 const plan=await api('pins',{part:part.id,kind,evidence:entry?.id,replacement:activePath==='replace'?$('substitute').value:''});
 if(n!==pinSeq)return;
 const inputs=plan.ports.map(role=>{
  const chosen=entry?.mapping?.[role]||plan.suggested[role];
  return [esc(role),`<select data-role="${role}" aria-label="端口 ${role}"><option value="">请选择</option>${Object.values(plan.physical).map(p=>`<option value="${esc(p.number)}" ${p.number===chosen?'selected':''}>${esc(p.number+' · '+p.role+' · '+p.net+(p.nc?' (NC)':''))}</option>`).join('')}</select>`];
 });
 show('pins','<h3>端口与符号引脚</h3>'+pinAudit(plan,entry)+table(['模型端口','物理脚 · 符号名 · 网络'],inputs)+plan.warnings.map(s=>note(s)).join('')+plan.problems.map(s=>note(s,'problem')).join('')+
  details('焊盘与原图坐标',table(['脚号','焊盘','原图坐标'],Object.values(plan.physical).map(p=>[esc(p.number),esc(p.pad||'待核对'),esc((p.position||[]).join(', '))]))));
 all('[data-role]').forEach(el=>el.onchange=invalid);
 const same=ctx.instances.filter(r=>r.key===part.key&&r.state===part.state);
 show('batch',same.length>1?details('逐项确认作用范围 · '+same.length+' 个同身份实例',same.map(r=>`<label class="check"><input type="checkbox" data-scope="${esc(r.id)}" ${r.id===part.id?'checked disabled':''}>${esc(r.ref+' · '+r.nets.join(' / '))}</label>`).join('')):'');
 all('[data-scope]').forEach(el=>el.onchange=invalid);
}

const colors=['#00786f','#bd552a','#315db4','#804b94','#506874','#a3224c','#317eab','#474e2c'];
function graphPlot(element,wave){
 if(!wave?.rows?.length){element.textContent='该工况没有时域或扫描曲线。';return}
 const {columns,rows}=wave;
 const W=610,H=270,L=70,R=14,T=17,B=33;
 let lo=Infinity,hi=-Infinity;
 const xmin=rows[0][0],xmax=rows.at(-1)[0],count=Math.min(columns.length,9);
 for(const r of rows)for(let j=1;j<count;j++){lo=Math.min(lo,r[j]);hi=Math.max(hi,r[j])}
 if(!Number.isFinite(lo+hi+xmin+xmax)){element.textContent='采样包含非法值，图形已停用。';return}
 const pad=Math.max((hi-lo)*.09,1e-9);hi+=pad;lo-=pad;
 const X=x=>L+(x-xmin)/(xmax-xmin||1)*(W-L-R),Y=y=>T+(hi-y)/(hi-lo)*(H-T-B);
 let fig=`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(columns.join('，'))}"><rect x="${L}" y="${T}" width="${W-L-R}" height="${H-T-B}" fill="#f5f9fa"/>`;
 for(let i=0;i<=4;i++){
  let x=xmin+i*(xmax-xmin)/4,y=lo+i*(hi-lo)/4;
  if(Math.abs(x)<Math.abs(xmax-xmin)*1e-12)x=0;
  fig+=`<path d="M${L} ${Y(y)}H${W-R} M${X(x)} ${T}V${H-B}" fill="none" stroke="#cfdde2"/><g fill="#4a6576" font-size="13"><text x="${L-7}" y="${Y(y)+4}" text-anchor="end">${num(y,4)}</text><text x="${X(x)}" y="${H-9}" text-anchor="${i===4?'end':i===0?'start':'middle'}">${num(x,4)}</text></g>`;
 }
 for(let j=1;j<count;j++){
  let path='';
  const stride=Math.ceil(rows.length/1400);
  for(let i=0;i<rows.length;i+=stride){
   let min=i,max=i;
   for(let n=i+1;n<Math.min(rows.length,i+stride);n++){
    if(rows[n][j]<rows[min][j])min=n;if(rows[n][j]>rows[max][j])max=n;
   }
   for(const ix of new Set([i,Math.min(min,max),Math.max(min,max),Math.min(rows.length-1,i+stride-1)])){
    path+=(path?'L':'M')+X(rows[ix][0]).toFixed(3)+' '+Y(rows[ix][j]).toFixed(3);
   }
  }
  fig+=`<path d="${path}" fill="none" stroke="${colors[j-1]}" stroke-width="1.9" stroke-linejoin="round"/>`;
 }
 fig+=`<path class="cursor" d="M0 ${T}V${H-B}" stroke="#1b374b" stroke-dasharray="4 2"/></svg>`;
 element.innerHTML=`<div class="legend">${columns.slice(1,count).map((c,i)=>`<span style="--trace:${colors[i]}">${esc(c)}</span>`).join('')}</div>`+fig+
   `<input type="range" min="0" max="${rows.length-1}" aria-label="原始采样游标"><output></output>`;
 const slider=element.querySelector('input'),svg=element.querySelector('svg');
 function marker(idx){
  slider.value=idx;const row=rows[idx];
  element.querySelector('.cursor').setAttribute('transform','translate('+X(row[0])+',0)');
  element.querySelector('output').textContent=columns.slice(0,count).map((c,i)=>c+' '+num(row[i],6)).join('　');
  element.dispatchEvent(new CustomEvent('sample',{detail:{idx,row,columns}}));
 }
 slider.oninput=()=>marker(+slider.value);
 svg.onpointermove=e=>{
  const box=svg.getBoundingClientRect(),x=xmin+((e.clientX-box.left)*W/box.width-L)/(W-L-R)*(xmax-xmin);
  let lo=0,hi=rows.length-1;
  while(lo<hi){const mid=(lo+hi)>>1;if(rows[mid][0]<x)lo=mid+1;else hi=mid}
  marker(lo);
 };
 marker(Math.floor(rows.length/2));
}
function syncApproval(){
 $('preview').disabled=busy>0;
 $('approve').disabled=!draft||draft.status!=='awaiting_review'||!$('ack').checked||busy>0;
}
const accuracyLabels={deviation:'未通过手册或数值复核',incomplete:'有工况未能验证',checked_points:'通过所列独立点',reference:'仅典型值对照',self_check:'仅模型自检',solver_only:'仅求解完成'};
function conditionReport(items,title='工作状态提示'){
 if(!items?.length)return '';
 return '<section class="working"><h3>'+esc(title)+'</h3>'+items.map(f=>{
  const level={critical:'超限',high:'不满足',review:'需复核',info:'状态',unknown:'依据不足'}[f.severity]||'提示';
  const cls=f.severity==='critical'||f.severity==='high'?'critical':f.severity==='review'?'problem':'notice';
  const windows=(f.windows||[]).slice(0,4).map(pair=>pair.map(v=>num(v,5)).join(' – ')+' '+f.axis_unit).join('、');
  return `<div class="${cls}"><b>${esc(f.refs.join('、')+' · '+level)}</b>　${esc(f.reason)}
   <p>${esc(f.fix)}</p>${f.axis_unit!=='point'&&windows?'<small>触发采样区间　'+esc(windows)+(f.window_count>4?' 等':'')+'</small>':''}
   <small>${esc([f.scope,f.basis].filter(Boolean).join(' · '))} ${safeLink(f.source,'来源')}</small>
   ${f.measurement?details('端口、原始读数和判据',pre({terminals:f.terminals,measurement:f.measurement,requirements:f.user_conditions})):''}</div>`;
 }).join('')+'</section>';
}
function accuracyPanel(result){
 const q=result.accuracy;
 if(!q)return '';
 return '<div class="working"><h3>模型精度复核</h3>'+note((accuracyLabels[q.status]||q.status)+'。'+q.advice,
    q.status==='deviation'?'critical':q.status==='incomplete'?'problem':'notice')+
   (result.checks||[]).filter(t=>t.note).map(t=>'<p>'+esc(t.name+'　'+t.note)+' '+safeLink(t.criteria?.source,'依据')+'</p>').join('')+
   '<p class="hint">本次未自动调整参数。工作状态与模型精度分别判定。</p><button class="plain" id="qualityHistory">对照同型号已有版本</button><div id="qualityRows"></div></div>';
}
function renderDraft(d,historical=false){
 const v=d.draft,c=d.result.case;
 draft=historical?null:d;
 $('testState').textContent=historical?'历史快照':v.blocked.length?'绑定受阻':'待审核';
 $('testState').className='badge'+(v.blocked.length?' wait':'');
 show('trialPanel',`<p>${esc(v.refs.join('、'))} / ${esc(ctx.types[v.kind].title)} / ${d.version.slice(0,12)}</p>`+
  v.blocked.map(s=>note(s,'critical')).join('')+
  conditionReport(d.result.operating,'原图支路工作状态')+accuracyPanel(d.result)+
  '<div class="plot" id="trialWave"></div>'+note(d.result.qualification)+
  (v.warnings.length?details('假设、工况和待核对项 · '+v.warnings.length,v.warnings.map(s=>note(s,'problem')).join(''),v.warnings.length<4):'')+
  (d.result.checks?.length?table(['复核项目','结果','判定'],d.result.checks.map(t=>[esc(t.name),t.observed==null?'—':num(t.observed,7)+' '+esc(t.unit),t.unavailable?'未验证':t.reference_only?'仅对照':t.passed?'通过':'未通过']))+details('独立工况、判据与网表',pre(d.result.checks)):'')+
  table(['本次参数','采用值','来源'],Object.entries(v.params).map(([k,n])=>[esc(ctx.types[v.kind].fields[k]?.label||k),esc(num(n,8)+' '+(ctx.types[v.kind].fields[k]?.unit||'')),esc(v.sources[k])]))+
  details('逐脚映射与受影响网络',pre(v.plans))+details('派生量与台架测量',pre({derived:v.model.derived,metrics:c.metrics}))+
  details('模型与试算网表',pre(v.model.lib.join('\n'))+pre(c.netlist))+details('求解器记录',pre(c.log))+
  (d.result.comparison?details('同台架三个模型对照',table(['模型','截止频率 / Hz','最大直流偏差 / V'],d.result.comparison.cases.map(x=>[esc(x.name),num(x.metrics.cutoff_Hz),num(x.metrics.max_error_V)])),true):'')+
  `<div class="row"><button id="saveModel">导出模型</button><button id="saveTest">下载试算记录</button></div>`);
 if($('qualityHistory'))$('qualityHistory').onclick=task(async()=>{
  const pid=part.id,box=$('qualityRows');
  const past=await api('quality',{part:pid});
  if(part.id!==pid||box!==$('qualityRows'))return;
  const actions={approve:'曾批准',reject:'曾驳回',defer:'曾暂缓',rollback:'已撤销绑定'};
  box.innerHTML=note(past.scope)+table(['版本','最近审核','复核结论','记录'],past.history.map(v=>[
    esc(v.version.slice(0,10)+' · '+v.kind+(v.replacement?' · 替代 '+v.replacement:'')),
    esc((actions[v.last_decision]||'尚无决定')+(v.in_library?' · 个人库':''))+(v.note?'<p>'+esc(v.note)+'</p>':''),
    esc(accuracyLabels[v.accuracy.status]||v.accuracy.status)+(v.blocked?'<p>绑定受阻</p>':''),
    details('参数及问题',pre({参数:v.params,未通过:v.accuracy.failed,未验证:v.accuracy.unavailable,工况提示:v.findings}))]));
 });
 graphPlot($('trialWave'),c.waveform);
 if(d.result.circuit){
  const circuit=d.result.circuit,ctxPart=circuit.context;
  const box=document.createElement('section');box.className='assembly';box.id='packageCircuit';
  box.innerHTML='<h3>原图支路试算</h3>'+note(circuit.scope)+
    '<p>'+ctxPart.components.map(x=>esc(x.ref+' '+x.value+(x.changed?' → '+num(x.applied)+' '+({L:'H',C:'F',R:'Ω'})[x.device]:''))).join(' · ')+'</p>'+
    '<div id="circuitWave" class="plot"></div>'+
    ctxPart.assumptions.map(x=>note(x,'problem')).join('')+
    details('引脚与外接元件、未纳入支路和网表',pre(ctxPart)+pre(circuit.netlist))+
    '<button type="button" id="exportSlice">下载支路网表</button>';
  $('trialWave').after(box);graphPlot($('circuitWave'),circuit.waveform);
  $('exportSlice').onclick=()=>download('local-'+d.version.slice(0,12)+'.cir',circuit.netlist+'\n','text/plain');
 }
 for(const t of d.result.checks||[]){
  if(!t.waveform?.rows?.length)continue;
  const mount=document.createElement('div');
  mount.className='plot';mount.id=$('checkWave')?'checkWave-'+d.result.checks.indexOf(t):'checkWave';
  const title=document.createElement('h3');title.textContent=t.name+' · '+num(t.observed,7)+' '+t.unit;
  $('trialWave').after(title,mount);
  const data={...t.waveform};
  if(data.columns[0]==='frequency_Hz'&&data.rows.every(row=>row[0]>0&&row[1]>0)){
   data.rows=data.rows.map(([hz,v])=>[Math.log10(hz),20*Math.log10(v)]);
   data.columns=['log10(频率 / Hz)','增益 / dB'];
  }
  graphPlot(mount,data);
 }
 $('saveModel').onclick=()=>download('rc-'+d.version.slice(0,12)+'.lib',v.model.lib.join('\n')+'\n','text/plain');
 $('saveTest').onclick=()=>download('trial-'+d.version.slice(0,12)+'.json',d);
 $('signPanel').hidden=historical;$('reviewNote').value='';$('ack').checked=false;$('ack').disabled=!!v.blocked.length;
 $('save').disabled=!!v.replacement||!!v.model.vendor||!v.identity.package||!v.identity.manufacturer;
 $('save').checked=false;
 $('signTarget').textContent='仅应用到 '+v.refs.join('、')+'，历史版本与原设计保留。';
 syncApproval();
}
async function preview(){
 const token=seq,values=readForm(),kind=$('kind').value;
 const ids=all('[data-scope]:checked').map(x=>x.dataset.scope);
 const mapping=Object.fromEntries(all('[data-role]').map(x=>[x.dataset.role,x.value]));
 const selected_options=Object.fromEntries(all('[data-param][data-choice]').map(el=>[el.dataset.param,+el.dataset.choice]));
 const request={kind,part:part.id,params:values,selected_options,ids:ids.length?ids:[part.id],evidence:entry?.id,
  feature:$('feature').value,resolution:$('resolution').value,mapping:Object.keys(mapping).length?mapping:undefined};
 if(activePath==='replace'&&!entry?.id){
  if(!$('substitute').value.trim())throw Error('请填写替代件型号。');
  request.replacement=$('substitute').value.trim();
 }
 invalid();const revision=formRevision;
 const d=await api('preview',request);
 if(seq!==token||revision!==formRevision)return;
 renderDraft(d);message('独立试算结束，工程绑定尚未改变');
 if(innerWidth<901)$('trialPanel').scrollIntoView({block:'start'});
}
function onMutation(r){
 if(window.opener)window.opener.postMessage({bound:r.bound},location.origin);
 ctx={...ctx,...r.context};sourceQueue.clear();reportCache={};part=byId(part.id);paintList();
}
async function decide(decision){
 if(!draft)throw Error('请先生成当前版本。');
 const d=draft,token=seq;
 if(decision==='approve'&&(!$('ack').checked||d.status!=='awaiting_review'))throw Error('请先核对完整版本。');
 const r=await api('decide',{decision,version:d.version,ids:d.draft.ids,ack:$('ack').checked?d.version:'',
  expected:ctx.current,save:$('save').checked,note:$('reviewNote').value.trim()});
 onMutation(r);
 if(seq!==token)return;
 invalid();
 if(decision==='approve'){await choosePart(part.id);message('已绑定仿真副本，受影响的旧波形需复跑。')}
 else message(decision==='defer'?'已暂缓，工程未变化':'已驳回，工程未变化');
}
async function undo(version){
 const r=await api('undo',{version,expected:ctx.current});onMutation(r);
 await choosePart(part.id);message('已撤销该版本，旧报告仍可查阅。');
}
function readBase64(file){
 return new Promise((resolve,reject)=>{const r=new FileReader();r.onerror=()=>reject(Error('文件读取失败'));r.onload=()=>resolve(r.result.split(',')[1]);r.readAsDataURL(file)});
}
async function find(query='',online=true,refresh=false,ai=$('ai').checked){
 const token=seq,revision=formRevision;
 const r=await api('prepare',{part:part.id,online,query,refresh,ai,pin_ai:ai&&online&&!query&&$('pinAI').checked});
 if(!query&&seq===token){
  sourceQueue.set(part.id,r);
  reportCache[part.id]=r.prepared?.grade==='default'?'default':r.prepared?.status||r.status;
  const pos=$('parts').scrollTop;paintList();$('parts').scrollTop=pos;
 }
 if(token!==seq)return;
 renderSources(r,query?'replaceResults':'findResults');
 if(revision!==formRevision)return;
 if(r.prepared&&!all('[data-param]').some(el=>el.dataset.user)&&!$('feature').value.trim()){
  await loadPrepared(r.prepared.version,false);
 }else if(r.entries.length&&(!entry||query))useEntry(r.entries[0]);
 message(results[r.status]||r.status);
}
async function upload(){
 const file=$('file').files[0],token=seq;
 if(file&&file.size>16*1024*1024)throw Error('单份资料上限 16 MiB');
 const doc=await api('upload',{part:part.id,kind:$('kind').value,text:$('sourceText').value,
  file:file?await readBase64(file):null,name:file?.name,ai:$('ai').checked});
 if(seq!==token)return;
 show('uploadResults',note('已读取 '+Object.keys(doc.params).length+' 个可代入参数。其余字段保留模板假设。'));
 useEntry(doc);
}
async function go(name){
 if(tab==='static'&&name!=='static'){
  dcGeneration++;dcClearOverlay();dcSidebar?.dispose();dcSidebar=null;
  paintList()
 }
 tab=name;press(document.querySelector('nav'),'data-tab',name);
 for(const el of all('article'))el.hidden=el.id!==name;
 if(name==='review'&&part&&!$('partTitle').dataset.initialized){await choosePart(part.id)}
 if(name==='history'){
  ctx=await api('context');
  show('history','<h1>版本与审核记录</h1><p>记录按原工程摘要和图纸组区分。历史报告保留当时的证据和参数。</p><div class="paper">'+table(['时间','操作','范围','版本',''],ctx.history.map(row=>[
   esc(new Date(row.time).toLocaleString()),esc(({approve:'批准',reject:'驳回',rollback:'撤销',defer:'暂缓',preview:'试算'})[row.action]||row.action),
   esc(row.scope.map(id=>byId(id)?.ref||id).join('、')),esc(row.version.slice(0,12))+(row.details?.reason?'<p>'+esc(row.details.reason)+'</p>':''),`<button data-read="${row.version}" data-first="${esc(row.scope[0])}">查看</button>`]))+'</div>');
  all('[data-read]').forEach(b=>b.onclick=task(async()=>{const v=await api('history',{version:b.dataset.read});await choosePart(b.dataset.first);renderDraft(v,true);
    const restore=document.createElement('button');restore.textContent='以此版本重新试算';
    restore.onclick=task(()=>loadPrepared(b.dataset.read,true),'复核历史版本…');$('trialPanel').append(restore)}));
 }
 if(name!=='static'&&dcMatrix){dcMatrix.dispose();dcMatrix=null}
 if(name==='static')await renderStatic();
 if(name==='audit')await renderAudit();
 if(name==='experiments')await renderExperiments();
}
let formRevision=0;
for(const event of ['input','change'])$('review').addEventListener(event,e=>{
 if(e.target.closest('.edit')&&e.target.id!=='ai'){invalid()}
});
$('ack').onchange=syncApproval;
$('approve').onclick=()=>{
 if(!draft)return;
 $('confirmMessage').textContent='版本 '+draft.version.slice(0,16)+' 将用于 '+draft.draft.refs.join('、')+'。'+($('save').checked?'同时加入个人库。':'不写入个人库。');
 $('confirm').returnValue='cancel';$('confirm').showModal();
};
$('confirm').onclose=task(async()=>{if($('confirm').returnValue==='ok')await decide('approve')},'记录审核结果…');
$('reject').onclick=task(()=>decide('reject'));
$('defer').onclick=task(()=>decide('defer'));
$('preview').onclick=task(preview,'生成版本并运行 ngspice…');
$('kind').onchange=()=>useEntry(null);
$('filter').oninput=paintList;
$('research').onclick=task(()=>find('',true,false,true),'正在查找原厂资料、核对引文和试算…');
$('online').onclick=task(()=>find(),'读取公开资料…');
$('requery').onclick=task(()=>find('',true,true,$('ai').checked||!!sourceQueue.get(part.id)?.research),'更新公开资料…');
$('extract').onclick=task(upload,'提取原文和参数…');
for(const k of ['Local','Online'])$('replace'+k).onclick=task(()=>{
 const s=$('substitute').value.trim();if(!s)throw Error('请填写替代件的完整型号或 C 料号。');
 return find(s,k==='Online');
},'查询替代件…');
$('substitute').oninput=()=>{if(activePath==='replace')useEntry(null)};
$('resetModel').onclick=()=>useEntry(null);
$('clear').onclick=()=>useEntry(entry);
$('analyzeFeature').onclick=task(async()=>{
 const f=await api('feature',{feature:$('feature').value,ai:$('ai').checked});
 show('specialResult',note(f.title)+f.questions.map(q=>note('待确认 · '+q,'problem')).join('')+(f.ai?details('AI 回执',pre(f.ai)):''));
 if(f.suggested_kind&&f.suggested_kind!==$('kind').value){
  const b=document.createElement('button');b.textContent='切换到'+ctx.types[f.suggested_kind].title;
  b.onclick=()=>{$('kind').value=f.suggested_kind;useEntry(null);b.remove()};$('specialResult').append(b);
 }
 for(const [k,v] of Object.entries(f.changes)){const el=document.querySelector('[data-param="'+k+'"]');if(el){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}))}}
},'分析特性和所需证据…');
$('refresh').onclick=task(()=>tab==='static'?renderStatic():refresh(part?.id),'检查当前版本…');
$('export').onclick=task(async()=>download('RC-Lab-reviews.json',await api('report')));
$('locate').onclick=()=>{window.opener?.postMessage({locate:part.id,project},location.origin);window.opener?.focus()};
all('[data-filter]').forEach(b=>b.onclick=()=>setFilter(b.dataset.filter));
all('[data-path]').forEach(b=>b.onclick=()=>path(b.dataset.path));
all('[data-tab]').forEach(b=>b.onclick=task(()=>go(b.dataset.tab)));
window.addEventListener('hashchange',()=>{
 const id=new URLSearchParams(location.hash.slice(1)).get('study');
 if(id!==(study?.id||null))location.reload()
});
async function init(){
 const links=new URLSearchParams(location.hash.slice(1));
 if(links.has('study')){
  if(project||query.get('tab')!=='static')throw Error('请从本机复算项目页打开已保存的副本。');
  document.body.classList.add('studyMode');
  const out=await api('study_open',{id:links.get('study')});
  project=out.project;study=out.study;
  document.title=study.title+' · RC Lab';
  $('projectName').textContent=study.title+'　/　保存时的图纸副本　'+study.revision.slice(0,10);
  $('export').hidden=true;
  for(const el of all('[data-tab]'))el.hidden=el.dataset.tab!=='static';
  await go('static');return
 }
 if(!project){project=(await api(query.get('tab')==='static'?'static_demo':'demo',{example:query.get('example')})).project}
 await refresh(query.get('part'));
 const requested=query.get('tab');
 if(['static','audit','experiments','history'].includes(requested))await go(requested);
}
task(init,'打开设计验证…')();

const states={pass:'通过',fail:'未通过',blocked:'阻断',review:'需复核',measured:'已测量',insufficient:'证据不足',attention:'有提示'};
const labels={series_ohm:'限流电阻 / Ω',minimum_mA:'设计要求的最低电流 / mA',purpose:'预期用途',load_mA:'要求负载 / mA',enable:'使能状态',return_V:'本地地脚电压 / V',bus_V:'总线检测脚电压 / V',cycles:'稳态周期数',start:'起频 / Hz',stop:'终频 / Hz',dc_start:'扫描起点 / V',dc_stop:'扫描终点 / V',threshold_fraction:'复位释放比例',drive_ohm:'驱动电阻 / Ω',vf:'正向压降 / V',rmse_V:'允许 RMSE / V',align_s:'仅显示对齐 / s',return_model:'回流依据',pad_pF:'附加焊盘负载 / pF',work_mA:'工作 / mA',peak_mA:'跃变后 / mA',vin_V:'电源输入 / V',output_ohm:'输出内阻 / Ω',
 code:'滑臂码值',load_A:'初始负载 / A',after_A:'跃变后 / A',dcr_ohm:'绕组电阻 / Ω',esr_ohm:'电容 ESR / Ω',headroom_V:'输出余量 / V',protocol:'协议',address:'写地址',rate:'时钟或波特率',fault:'异常注入',data:'数据字节',source_ohm:'源内阻 / Ω',phase:'采样相位 / 周期',steps:'指令预算',trace_steps:'记录前 N 条',clock_Hz:'时钟 / Hz',pin:'GPIO 断点',pc_break:'地址断点 / 十进制',r_ohm:'电阻 / Ω',c_F:'电容 / F',switch_s:'切换时刻 / s',end_s:'终点 / s',step_s:'最大步长 / s',after_V:'切换后电压 / V',
 seed:'随机种子',samples:'样本数',replay_index:'重放编号',correlation:'相关系数',c_pF:'总电容 / pF',supply_V:'电源 / V',ron_ohm:'下拉导通 / Ω',temp_C:'温度 / °C',
 r_pct:'电阻误差 / %',c_pct:'电容误差 / %',r_ppm:'电阻温漂 / ppm',c_ppm:'电容温漂 / ppm',rise_ns:'上升上限 / ns',sink_mA:'灌电流上限 / mA',low_V:'低电平上限 / V',distribution:'分布',
 input_V:'输入电压 / V',amplitude_V:'幅度 / V',initial_V:'初始电压 / V',probe_pF:'探头电容 / pF',probe_ohm:'探头电阻 / Ω',load_ohm:'负载 / Ω',
 hz:'频率 / Hz',bias_V:'偏置 / V',wave:'输入波形',models:'模型版本',coupling:'输入耦合',scale:'量程'};
const choices={regulate:'持续稳压',clamp:'过压钳位',on:'使能有效',off:'预期关闭',pulse:'脉冲',unconfirmed:'未确认，暂停判定',ideal_plane:'假设理想连续参考面',none:'正常帧',negative:'错误应答或数据',timeout:'超时',timing:'时序偏差',uniform:'均匀',normal:'正态，容差对应 3σ',corners:'仅角点',ideal:'独立理想试验',approved:'使用已审核版本',sin:'正弦波',square:'方波',ac:'交流耦合',dc:'直流耦合',direct:'直通',attenuated:'衰减'};
const titles={threshold_time_s:'阈值交点 / s',current_mA:'电流 / mA',power_mW:'电阻功耗 / mW',forward_V:'正向压降 / V',rmse_V:'原始 RMSE / V',aligned_rmse_V:'对齐后 RMSE / V',model_tau_s:'拟合 τ / s',observed_tau_s:'1/e 交点 / s',power_W:'电功率 / W',rms_V:'有效值 / V',clip:'削顶',min_V:'最低 / V',max_V:'最高 / V',mean_V:'周期平均 / V',ripple_V:'纹波 / V',recovery_s:'恢复 / s',peak_current_A:'电感峰值 / A',timer_frequency_Hz:'原程序返回 / Hz',display_text:'屏幕接口',bit_errors:'差异位数',actual_rate_Hz:'实际采样 / S/s',rise_s:'上升时间 / s',low_V:'低电平 / V',sink_A:'灌电流 / A',time_s:'暂停时刻 / s',r_ohm:'上拉 / Ω',c_pF:'总电容 / pF',rising:'上升沿数',falling:'下降沿数',frequency_Hz:'同向边沿频率 / Hz',min_adc_V:'ADC 最低 / V',max_adc_V:'ADC 最高 / V',
 min_pin_V:'比较器最低 / V',max_pin_V:'比较器最高 / V',cutoff_Hz:'截止频率 / Hz',last_V:'末值 / V',expected_V:'理论稳态 / V',initial_V:'初值 / V',
 max_difference_V:'最大差值 / V',width_V:'滞回宽度 / V',upper_V:'上阈值 / V',lower_V:'下阈值 / V',final_V:'末值 / V',
 maximum:'最大值',minimum:'最小值',offset_V:'直流偏置 / V',slope:'拟合斜率',stable:'判定稳定',tau_s:'时间常数 / s',output_V:'输出 / V',
 continuous:'逐周期双边沿',common_mode_warning:'共模需核对',current_A:'电流 / A',energy_J:'能量 / J',max_residual_V:'最大偏差 / V'};
const severityNames={critical:'超出额定',high:'高风险',review:'建议复核',unknown:'证据不足',info:'连接依据'};
const locationButton=(id,text='定位')=>id?`<button class="plain" data-jump="${esc(id)}">${esc(text)}</button>`:'';
function connectLocations(root){
 all('[data-jump]',root).forEach(b=>b.onclick=task(async()=>{
  const id=b.dataset.jump;
  if(window.opener){window.opener.postMessage({project,locate:id,net:b.dataset.net},location.origin);window.opener.focus()}
  else await choosePart(id);
 }));
}
async function renderAudit(){
 show('audit','<h1>模块与风险</h1><p>正在追踪供电、反馈和信号路径…</p>');
 const a=await api('audit');
 const finding=f=>{
  const ref=f.part&&byId(f.part)?f.part:ctx.instances.find(p=>f.refs.includes(p.ref))?.id;
  const cls={critical:'critical',high:'problem',review:'problem',unknown:'notice',info:'ok'}[f.severity];
  return `<div class="${cls}"><div class="line"><strong>${esc(severityNames[f.severity])}　${esc(f.refs.join('、'))}</strong>${locationButton(ref)}</div>${esc(f.reason)}<br>${esc(f.fix)} ${safeLink(f.source,'查阅依据')}${f.measurement||f.path||f.ports||f.values?details('测量与连接证据',pre(f.measurement||f.path||f.ports||f.values)):''}</div>`;
 };
 let html='<div class="lead"><div><h1>模块与风险</h1><p>'+esc(a.scope)+'</p></div></div>';
 const regions=a.current_operating||a.operating;
 if(regions?.findings?.length){
  const known=regions.findings.filter(x=>x.severity!=='unknown'),unknown=regions.findings.filter(x=>x.severity==='unknown');
  html+='<section class="paper"><h2>器件工作条件</h2><p>网络名只用于标称预检。需要供电波形和支路电流才能复核实际工作区。</p>'+
    conditionReport(known,'需要复核的工作条件')+details('缺少供电或手册证据 · '+unknown.length+' 项',unknown.map(finding).join(''))+
    '<div class="row"><button data-test="operating/zener">稳压管工作点</button><button data-test="operating/ldo">LDO 压差</button><button data-test="operating/chip">芯片供电</button></div></section>';
 }
 if(a.value_conflicts?.length)html+=details('标称值与来源不一致 · '+a.value_conflicts.length+' 个实例',table(['位号','图纸标称','关联资料','来源层级','订货型号'],a.value_conflicts.map(x=>[locationButton(x.id,x.ref),esc(x.nominal),esc(x.alternatives[0].value),x.classification==='instance'?'实例描述':'器件库默认',esc(x.mpn||'未提供')]))+'<button data-test="consistency">对比不同取值</button>',false);
 if(a.board)html+=note('PCB 交叉核对 · '+a.board.pads+' 个焊盘，'+a.board.segments+' 段走线，'+a.board.vias+' 个过孔。');
 if(a.quarantine)html+=details('未确认的线段与受影响网络',pre(a.quarantine));
 const alerts=a.findings.filter(f=>['critical','high'].includes(f.severity));
 const missing=a.findings.filter(f=>f.severity==='unknown');
 const extra=a.findings.filter(f=>['review','info'].includes(f.severity));
 html+=`<div class="paper"><h2>设计预检</h2><p>${alerts.length} 条重点提示，${missing.length} 项需补证据。${a.parts.length} 个实例中，已解释 ${a.coverage.explained||0} 个，部分解释 ${a.coverage.partial||0} 个，待归类 ${a.coverage.unknown||0} 个。</p>`;
 const general=rows=>rows.filter(f=>!f.axis_unit).map(finding).join('');
 html+=general(alerts)+general(extra)+details('其他待补证据 · '+missing.filter(f=>!f.axis_unit).length+' 项',general(missing));
 if(a.after_review?.length)html+=details('仿真副本新增提示',a.after_review.map(finding).join(''),true);
 html+='</div><div class="paper"><h2>按电气连接识别的模块</h2>';
 for(const m of a.groups){
  html+=details(m.id+'　'+m.title+'　'+m.refs.join('、'),`<p>${esc(m.purpose)} ${esc(m.theory)}</p>`+
   table(['输入与控制','输出','参考端'],[[esc(m.inputs.join(' / ')||'待确认'),esc(m.outputs.join(' / ')||'待确认'),esc(m.reference||'见引脚表')]])+
   m.unknown.map(s=>note(s)).join('')+
   `<div class="row"><button ${m.task?'':'hidden'} data-test="${esc(m.task+'/'+m.id)}">试算此模块</button>${m.refs.map(ref=>locationButton(ctx.instances.find(p=>p.ref===ref)?.id,ref)).join('')}</div>`,a.groups.length<5);
 }
 if(!a.groups.length)html+=note('未识别到可独立求解的支路。下方可逐个查看实例用途与端口。');
 html+='</div><div class="paper"><h2>元件用途与未归类项</h2>'+
  table(['元件','网络','作用','关联模块'],a.parts.map(p=>[locationButton(p.id,p.ref)+'<br>'+esc(p.value),esc(p.nets.join(' / ')),
     esc(p.description),esc(p.modules.join('、')||({partial:'部分解释',unknown:'待归类'})[p.level])]))+'</div>';
 show('audit',html);connectLocations($('audit'));
 all('[data-test]').forEach(b=>b.onclick=task(async()=>{
  await go('experiments');
  if(tasksList.some(t=>t.key===b.dataset.test))selectTask(b.dataset.test);
  else message('该模块在专用界面运行，请从列表选择可用任务。');
 }));
}
let tasksList=[],runs=[],activeTest=null,runVersion=null,caseSequence=0;
function fieldMarkup(k,v){
 const title=esc(labels[k]||k);
 if(Array.isArray(v))return `<label>${title}<select data-condition="${k}">${v.map(opt=>`<option value="${esc(opt)}">${esc(choices[opt]||opt)}</option>`).join('')}</select></label>`;
 return `<label>${title}<input data-condition="${esc(k)}" type="number" step="any" value="${esc(v)}"></label>`;
}
function selectTask(key){
 const selected=tasksList.find(t=>t.key===key);if(!selected)return;
 activeTest=selected;$('testKey').value=key;$('runTask').disabled=false;
 $('taskDesc').textContent=selected.description;
 show('conditions',Object.entries(selected.fields).map(([k,v])=>fieldMarkup(k,v)).join(''));
 show('testExtras','');
 show('testResult','');
 if(selected.probes)show('taskProbes',Object.entries(selected.probes).map(([k,n])=>{
    const p=ctx.instances.find(x=>x.nets.includes(n));
    return `<button data-jump="${esc(p?.id)}" data-net="${esc(n)}" class="plain">${esc(k+' · '+n)}</button>`;
 }).join(''));
 else show('taskProbes','');
 connectLocations($('taskProbes'));
 customize(selected);
}
function customize(selected){
 if(selected.mode==='continuous')livePanel();
 if(selected.mode==='calibrate')calibrationPanel();
 if(selected.mode==='cut')cutPanel();
 if(['original','firmware','gd32'].includes(selected.mode))firmwarePanel(selected.mode);
}
function collect(){
 const params={};
 for(const input of all('[data-condition]')){
  if(input.value===''&&input.dataset.condition!=='supply')throw Error('请填全测试条件。');
  params[input.dataset.condition]=input.type==='number'?Number(input.value):input.value;
 }
 return params;
}
async function renderExperiments(){
 show('experiments','<h1>功能验证</h1><p>正在读取原理图可用任务…</p>');
 const data=await api('experiments');
 tasksList=data.tasks;runs=data.runs;
 show('experiments',`<div class="lead"><div><h1>功能验证</h1><p>每次试算保存工况、原始采样、网表和模型版本。局部结果单独判定。</p></div></div>
 <div class="paper"><div class="line"><h2>从问题生成测试计划</h2></div>
 <div class="row"><input id="goal" style="flex:1;min-width:180px" aria-label="设计问题" maxlength="1200" placeholder="例如，为什么有波形却测不到频率？"><button id="propose">生成计划</button></div>
 <label class="check"><input type="checkbox" id="planAI">用 Astra 轻度选择优先项，只发送问题、任务名称和关联位号，沿用审核页所选服务。</label>
 <div id="planList"></div></div>
 <div class="paper"><div class="line"><h2>选择检查任务</h2><button id="previous">历史波形</button></div>
 <label><select id="testKey" aria-label="检查任务">${['design','custom','fixture','calibration'].map(cat=>{
 const list=tasksList.filter(t=>t.category===cat);
 return !list.length?'':`<optgroup label="${({design:'本工程可提取的电路',custom:'按原图选择',fixture:'独立对照台架',calibration:'实测校准'})[cat]}">${list.map(t=>`<option value="${esc(t.key)}">${esc(t.title)}</option>`).join('')}</optgroup>`;
 }).join('')}</select></label>
 <p id="taskDesc"></p><div id="taskProbes" class="row"></div><div class="fields" id="conditions"></div>
 <div id="testExtras"></div><div class="row"><button id="runTask" class="primary">运行验证</button><span class="hint">任务使用独立仿真副本</span></div></div>
 <div id="testResult"></div>`);
 $('propose').onclick=task(proposePlan,'按拓扑生成待确认的测试步骤…');
 $('testKey').onchange=e=>selectTask(e.target.value);
 $('runTask').onclick=task(async()=>{
  const key=activeTest.key,params=collect();
  await specify(key,params);
  const result=await api('run',{key,params});
  if(activeTest.key!==key)return;
  runs.unshift(result.record);await renderRun(result);
 },'正在运行验证并保存原始采样…');
 $('previous').onclick=()=>{
  show('testResult','<div class="paper"><h2>历史波形</h2>'+(runs.length?table(['时间','任务','判定','绑定版本',''],runs.map(r=>[esc(new Date(r.time).toLocaleString()),esc(r.title),esc(states[r.status]||r.status),
    r.revision===ctx.current?'当前':'已变化',`<button data-run="${r.id}">打开</button>`])):note('暂无历史试算。'))+'</div>');
  attachCompare($('testResult'));
  all('[data-run]').forEach(b=>b.onclick=task(async()=>renderRun(await api('result',{run:b.dataset.run}))));
 };
 const preset=query.get('test');
 selectTask(tasksList.some(t=>t.key===preset)?preset:tasksList[0]?.key);
}
async function specify(key,params){
 if(key==='cut'){
  if(!boundary)throw Error('请先核对所选实例和边界。');
  Object.assign(params,{ids:boundary.ids,revision:boundary.revision,open_confirmed:$('openConfirmed').checked});
 }else if(key==='calibrate'){
  for(const field of ['fit','validation','extra']){
   if(!measurements[field]&&field!=='extra')throw Error('请分别读取拟合与验收 CSV。');
   if(measurements[field])params[field]=measurements[field].id;
  }
 }else if(key.startsWith('gd32/')){
  if(!firmwareInfo||firmwareInfo.format!=='AXF')throw Error('请先选择作者 V2.0 的 AXF 文件并核对版本。');
 }else if(key==='firmware'||key.startsWith('original/')){
  if(!firmwareInfo)throw Error('请先选择并核对固件。');
  if(key.startsWith('original/')){
   if(!firmwareInfo.is_exlink||!firmwareInfo.rom_available)throw Error('需要核实过的原始 UF2 与本机 B1 ROM。');
  }else Object.assign(params,{target:'RP2040',format:firmwareInfo.format.toLowerCase(),sha256:firmwareInfo.sha256,
    bootrom:firmwareInfo.rom_available,base:firmwareInfo.segments[0]?.address});
 }
}
function metricsTable(obj){
 return table(['测量项','数值'],Object.entries(obj).filter(([k])=>titles[k]).map(([k,v])=>[esc(titles[k]),esc(typeof v==='boolean'?v?'是':'否':num(v,8))]));
}
async function drawCase(id,index){
 const ticket=++caseSequence;
 const c=await api('result',{run:id,case:index});
 if(ticket!==caseSequence||!$('caseData'))return;
 $('caseSelect').value=String(index);
 show('caseData',(c.waveform?'<div class="plot" id="experimentWave"></div>':'')+metricsTable(c.metrics||{})+
  details('测量、设置与有效时窗',pre(c.metrics)+pre(c.settings||{}))+details('生成的网表与求解器记录',pre(c.netlist)+pre(c.log||[]))+
  '<div class="row"><button id="caseFile">下载此工况</button>'+(c.waveform?'<button id="rawCsv">原始 CSV</button>':'')+'</div>');
 if(c.waveform){
  graphPlot($('experimentWave'),c.waveform);
  $('rawCsv').onclick=()=>download(id+'-'+index+'.csv',[c.waveform.columns,...c.waveform.rows].map(row=>row.join(',')).join('\n'),'text/csv');
 }
 $('caseFile').onclick=()=>download(id+'-'+index+'.json',c);
}
async function renderRun(r){
 const rid=r.record.id;runVersion=rid;
 const checkRows=(r.checks||[]).map(x=>{
  const status=x.status||(x.stable===false?'blocked':x.stable?'pass':'measured');
  return [esc((x.id||'')+' '+(x.name||'')),`<span class="badge ${status==='pass'?'':'wait'}">${esc(states[status]||status)}</span>`,
   esc(x.detail||('最大偏差 '+num(x.max_difference_V)+' V')),x.cases?.length?`<button class="plain" data-case="${x.cases.at(-1)}">看波形</button>`:'—'];
 });
 const stale=r.record.revision!==ctx.current?note('这是历史版本。当前模型或工程已改变，请在新版本下复验。','problem'):'';
 const cases=r.cases||[];
 let html=`<div class="paper"><div class="line"><h2>${esc(r.title)}</h2><span class="badge">${esc(states[r.status]||r.status)}</span></div>${stale}<p>${esc(r.diagnosis)}</p>`;
 html+=conditionReport(r.operating,'当前工况');
 if(r.load_rails?.length)html+='<h3>负载侧供电 · 动态负载</h3>'+table(['位号与引脚','供电及回流','仿真范围 / V','推荐范围 / V'],r.load_rails.map(x=>[
  esc(x.ref+' · '+x.domain),esc(x.net+' / '+x.ground),esc(num(x.min_V,5)+' – '+num(x.max_V,5)),
  esc((x.lower_V??'待查')+' – '+(x.upper_V??'待查'))+' '+safeLink(x.source,'手册')]));
 if(r.sweep_findings?.length)html+=details('完整扫描期间的其他状态 · '+r.sweep_findings.length+' 项',conditionReport(r.sweep_findings,'扫描点提示'));
 if(r.checked)html+=details('本次检查条件和依据',pre(r.checked));
 html+=(r.scope||[]).map(s=>note(s,'problem')).join('');
 if(checkRows.length)html+=table(['项目','结论','依据',''],checkRows);
 html+=(r.stress_findings||[]).map(f=>note(f.refs.join('、')+' · '+f.reason+' '+f.fix,f.severity==='critical'?'critical':'problem')).join('');
 html+=specialReport(r);
 const rest={...r};delete rest.cases;delete rest.checks;
 if(rest.firmware)delete rest.firmware;
 if(rest.samples?.length>64)rest.samples='完整样本在下载的原始记录内。';
 html+=details('来源、网络与复跑条件',pre(rest))+'<div class="row"><button id="runFile">下载完整记录</button><button id="rerun">按原工况复跑</button></div></div>';
 if(cases.length)html+=`<div class="paper" id="casePanel"><h2>测点与原始采样</h2><label><select id="caseSelect" aria-label="工况波形">${cases.map((c,i)=>`<option value="${i}">${esc(c.name||'工况 '+(i+1))} · ${c.samples} 点</option>`).join('')}</select></label><div id="caseData"></div></div>`;
 html+=`<div class="paper"><h2>追问这次运行</h2><label>工程问题<input id="question" placeholder="例如，为什么能看到波形却测不到频率？"></label>
  <label class="check"><input id="useAstra" type="checkbox">用 Astra 轻度排序，沿用模型审核页选择的提供方，只发送问题及测量摘要</label>
  <button id="questionRun">查看证据</button><div id="answer"></div></div>`;
 show('testResult',html);
 attachCompare($('testResult'));
 $('runFile').onclick=task(async()=>download(rid+'.json',await api('result',{run:rid,full:true})));
 $('rerun').onclick=task(async()=>{const again=await api('run',{key:r.record.key,params:r.record.params});runs.unshift(again.record);await renderRun(again)},'按原工况复跑…');
 $('questionRun').onclick=task(async()=>{
  const d=await api('diagnosis',{run:rid,question:$('question').value,ai:$('useAstra').checked});
  show('answer',note(d.diagnosis)+details('候选证据与 AI 回执',pre(d)));
 },'整理运行证据…');
 if(cases.length){
  $('caseSelect').onchange=task(e=>drawCase(rid,+e.target.value));
  all('[data-case]').forEach(b=>b.onclick=task(async()=>{await drawCase(rid,+b.dataset.case);$('casePanel').scrollIntoView()}));
  await drawCase(rid,0);
 }
}
function specialReport(r){
 if(r.counterfactual)return details('滞回差异的单变量试验',note('只在诊断副本中改变参考串阻。该试验不会覆盖原图或原判定。')+
   table(['工况','参考等效阻抗 / Ω','解析滞回 / mV'],[['原图',num(r.counterfactual.original.reference_ohm),num(1000*r.counterfactual.original.width_V)],
    ['近零串阻',num(r.counterfactual.alternative.reference_ohm),num(1000*r.counterfactual.alternative.width_V)]]),true);
 if(r.comparisons)return details('同位号方案对照',table(['位号','原值','待核值','比较量','原图','另一取值'],r.comparisons.map(x=>[esc(x.ref),esc(x.before),esc(x.after),esc(x.metric),num(x.nominal,6),num(x.alternative,6)])),true);
 if(r.totals)return details('提取的铜段和互连参数',pre(r.totals),true);
 if(r.codes)return details('逐个数控码值与越界原因',table(['码值','下臂 / Ω','设定 / V','输出 / V','结果'],
   r.codes.map(x=>[x.code,num(x.lower_ohm),num(x.requested_V),num(x.output_V),esc(x.reason.join('，')||'可试算')])));
 if(r.components)return details('来自原图的滤波网络',pre(r.components),true);
 if(r.firmware)return firmwareReport(r.firmware);
 if(r.alternatives){
  const list=r.alternatives.slice(0,10),count=r.counts;
  return '<h3>统计与选型</h3>'+note('通过 '+count.pass+'，超限 '+count.fail+'，阻断 '+count.blocked+'。'+
    (r.confidence_95?'95% 区间 '+r.confidence_95.map(n=>num(n*100,4)+'%').join(' – '):'仅展示角点。'))+
    (list.length?table(['候选 / Ω','最慢上升 / ns','最大灌电流 / mA','最高低电平 / V','最差裕量'],list.map(d=>[num(d.r_ohm),num(d.worst_rise_ns),num(d.worst_sink_mA),num(d.worst_low_V),num(d.worst_margin*100)+'%'])):'')+
    details('选中样本与超限原因',pre(r.selected),true);
 }
 return r.events?details(r.record.key==='fault'?'首个异常节点与区分试验':'输入事件',pre(r.events),true):'';
}

let activeLive=null;
function livePanel(){
 show('testExtras',`<details open><summary>逐段操作，保持电容状态</summary>
 <p>先设暂停时刻。暂停后可改变输入源，再设置下一时刻继续。十分钟不操作会关闭会话。</p>
 <div class="fields"><label>下一个暂停点 / s<input type="number" id="until" step="any" value=".001"></label>
 <label>续跑电压 / V<input id="nextInput" type="number" step="any" value="0"></label>
 <label>可选触发电压 / V<input type="number" step="any" id="threshold" placeholder="不触发"></label></div>
 <div class="row"><button id="advance">开始并暂停</button><button id="stopLive">结束会话</button></div>
 <div id="liveData"></div></details>`);
 function refreshLive(){
  $('advance').textContent=activeLive?'改源并继续':'开始并暂停';
  $('stopLive').disabled=!activeLive;
  all('[data-condition]').forEach(el=>el.disabled=!!activeLive);
 }
 refreshLive();
 $('stopLive').onclick=task(async()=>{
  if(activeLive)await api('live',{session:activeLive.session,stop:true});
  activeLive=null;refreshLive();show('liveData',note('已结束当前积分。'));
 });
 $('advance').onclick=task(async()=>{
  const until_s=$('until').valueAsNumber;
  if(!Number.isFinite(until_s))throw Error('请填写下一暂停时刻。');
  const p=collect(),request={until_s};
  if(activeLive)Object.assign(request,{session:activeLive.session,serial:activeLive.serial,input_V:$('nextInput').valueAsNumber});
  else request.settings=p;
  if($('threshold').value!=='')request.trigger_V=$('threshold').valueAsNumber;
  let result;
  try{result=await api('live',request)}catch(e){activeLive=null;refreshLive();throw e}
  activeLive=result.done?null:result;
  if(!$('liveData'))return;
  refreshLive();
  $('until').value=result.done?p.switch_s:p.end_s;
  $('threshold').value='';
  show('liveData',note(result.done?'积分已完成。独立事件重放最大偏差 '+num(result.replay_error_V)+' V。':'状态保留在当前 ngspice 进程内。','ok')+
   '<div id="livePlot" class="plot"></div>'+table(['时刻 / s','输入 / V','电容电压 / V','触发'],result.history.map(h=>[num(h.time_s,7),num(h.input_V),num(h.output_V,8),h.triggered?'电压触发':'定时']))+
   details('控制命令与状态记录',pre(result.log)));
  graphPlot($('livePlot'),result.waveform);
  if(result.record)runs.unshift(result.record);
 },'推进同一求解进程…');
}

let firmwareInfo=null;
function firmwarePanel(mode){
 firmwareInfo=null;
 const gd=mode==='gd32',original=mode==='original';
 show('testExtras',`<div class="notice">${gd?'仅接受作者 GD32E230 V2.0 的 Oscilloscope.axf。':original?'原始八通道协议只用于已核对的 pico_sdk_sigrok.uf2。':'RP2040 入口测试。需要明确目标架构，原始 BIN 还需指定 Flash 基址。'}
 ${(gd||original)?esc(gd?"从 Oscilloscope-V2.0 / Project / Objects 获取。":"从 firmware / 逻辑分析仪固件上位机 获取。"):""} ${gd?safeLink('https://gitee.com/chen11232/GD32E230-Oscilloscope/tree/401d0f1073e0d6db86db17363c8e2bf8849db462/Oscilloscope-V2.0','作者参考代码'):original?safeLink('https://github.com/physicsexpert/Exlink_Tool/tree/88a6e710e0d1a12d1f56185e48b6f1435d02341b/firmware','作者参考固件'):''}</div>
 <label>本机固件<input type="file" id="imageFile" accept="${gd?'.axf':original?'.uf2':'.elf,.uf2,.bin'}"></label>
 ${gd?'':`<label ${original?'hidden':''}>BIN 基地址<select id="base"><option value="">未指定</option><option value="268435456">0x10000000</option><option value="268435712">0x10000100</option></select></label>
 <label class="check"><input type="checkbox" id="rom">如本机尚未缓存，允许从 rp2040js 的公开仓库读取固定版本 B1 ROM 并核对摘要。</label>`}
 <button id="inspectFirmware">核对并缓存固件</button><div id="firmwareInfo"></div>`);
 $('imageFile').onchange=()=>{firmwareInfo=null;show('firmwareInfo','')};
 $('inspectFirmware').onclick=task(async()=>{
  const f=$('imageFile').files[0];
  if(!f||f.size>8*1024*1024)throw Error('请选择不超过 8 MiB 的程序映像。');
  const spec=await api('firmware',{file:await readBase64(f),name:f.name,target:gd?'GD32E230':'RP2040',
   base:Number($('base')?.value)||null,rom_download:!!$('rom')?.checked});
  firmwareInfo=spec;
  show('firmwareInfo',note(spec.target+' / '+spec.format+' · 入口 0x'+spec.entry.toString(16)+' · SHA-256 '+spec.sha256,'ok')+
    note(spec.boot)+details('装载段、复位向量和目标信息',pre(spec)));
 },'核对固件摘要、架构与地址…');
}
function firmwareReport(f){
 let html='<h3>程序与接口</h3>';
 if(f.image)html+=note(f.image.format+' · '+f.image.sha256+' · '+f.executed+' 条指令');
 if(f.capture?.host){
  const x=f.capture;
  html+=note(x.identifier+' · '+num(x.actual_rate_Hz)+' S/s · '+x.bit_errors+' 个差异位',x.status==='pass'?'ok':'problem');
  html+=details('逐字节对比',table(['序号','外部码型','GPIO','DMA','USB'],x.host.map((h,i)=>[i,x.expected[i],x.port[i],x.buffer[i],h])));
 }
 if(f.uart_text)html+=details('原程序串口输出',pre(f.uart_text),true);
 if(f.wrap)html+=note('回卷试验 · 期望 1000 Hz，原程序 '+f.wrap.actual_Hz+' Hz，显示 '+f.wrap.display,'problem');
 if(f.readback)html+=details('捕获值、绘图步进与暂停状态',pre(f.readback));
 if(f.readback?.[0]?.scales?.length)html+='<h3>显示例程生成的波形点</h3>'+f.readback[0].scales.map(s=>'<p>步进 '+s.step+'，读取 '+s.adc_read_count+' 个样本。</p><svg viewBox="0 0 400 105" aria-label="屏幕波形"><rect width="400" height="105" fill="#17384a"/><polyline stroke="#69dec8" stroke-width="1.6" fill="none" points="'+s.points.map((p,i)=>i*4+','+p).join(' ')+'"/></svg>').join('');
 if(f.breaks)html+=details('输入边沿与寄存器',pre(f.breaks));
 if(f.steps)html+=details('逐条指令与寄存器',pre(f.steps));
 if(f.warnings?.length)html+=details('未覆盖的外设访问 · '+f.warnings.length+' 种',pre(f.warnings),true);
 return html;
}

let measurements={};
function calibrationPanel(){
 measurements={};
 const items={fit:'第一组 · 拟合',validation:'第二组 · 独立验证',extra:'第三组 · 可选变更工况',logic:'逻辑事件 · 单独查看'};
 show('testExtras',`<div class="fields"><label>测点<input id="measureNode" value="Vcap"></label><label>参考端<input id="measureRef" value="GND"></label></div>`+
  Object.entries(items).map(([k,t])=>details(t,`<label>UTF-8 或 GB18030 文件<input type="file" accept=".csv,.txt,.tsv" id="csv-${k}"></label>
  <label>采集条件<input id="condition-${k}" placeholder="例如，25 °C，不接 LED，220 Ω"></label>
  <div class="fields"><label>时间单位<select id="tu-${k}"><option>ms</option><option>s</option><option>us</option><option>ns</option></select></label>
  <label>幅度单位<select id="vu-${k}">${k==='logic'?'<option>logic</option>':'<option>V</option><option>mV</option><option>uV</option>'}</select></label>
  <label>探头换算倍数<input type="number" id="scale-${k}" step="any" value="1"></label>
  <label>时间列，从 1 起<input id="xcol-${k}" type="number" value="1"></label>
  <label>测量列，从 1 起<input id="ycol-${k}" type="number" value="2"></label></div>
  <div class="fields"><label>带宽 / Hz<input type="number" id="bw-${k}" placeholder="未知"></label>
  <label>探头 / Ω<input type="number" id="res-${k}" placeholder="未知"></label>
  <label>探头 / pF<input type="number" id="pf-${k}" placeholder="未知"></label>
  <label>温度 / °C<input type="number" id="temp-${k}" placeholder="未知"></label></div>
  <button data-measurement="${k}">读取并核对</button><div id="measurement-${k}"></div>`,k==='fit'||k==='validation')).join(''));
 all('[data-measurement]').forEach(button=>{
  const k=button.dataset.measurement;
  for(const element of all('input,select',button.closest('details'))){
   element.onchange=()=>{delete measurements[k];show('measurement-'+k,'')};
  }
  button.onclick=task(async()=>{
   const file=$('csv-'+k).files[0];if(!file||file.size>4*1024*1024)throw Error('请选择 4 MiB 以内的测量文件。');
   const val=key=>$(key+'-'+k).value,optional=key=>val(key)===''?null:Number(val(key));
   const meta={node:$('measureNode').value,reference:$('measureRef').value,condition:val('condition'),
    time_unit:val('tu'),value_unit:val('vu'),attenuation:+val('scale'),time_column:+val('xcol')-1,column:+val('ycol')-1,
    bandwidth_Hz:optional('bw'),probe_ohm:optional('res'),probe_pF:optional('pf'),temperature_C:optional('temp')};
   const r=await api('measurement',{meta,file:await readBase64(file)});
   measurements[k]=r;
   show('measurement-'+k,note(r.samples+' 个采样，按中位间隔约 '+num(r.median_rate_Hz)+' Hz。'+(r.nonuniform?'时间间隔不均匀。':''),'ok')+
    (r.events?note('边沿 '+r.events.edges+' 次，同向边沿频率 '+num(r.events.frequency_Hz)+' Hz。'):'')+details('原始记录摘要、预览和缺失条件',pre(r)));
  },'读取原始测量…');
 });
 for(const id of ['measureNode','measureRef'])$(id).oninput=()=>{
  measurements={};for(const k of Object.keys(items))show('measurement-'+k,'');
 };
}

async function proposePlan(){
 const result=await api('plan',{question:$('goal').value,ai:$('planAI').checked});
 const recorded=[];
 let content=note(result.message);
 for(const [i,step] of result.steps.entries()){
  content+=`<section class="planStep"><div class="line"><h3>${i+1}　${esc(step.name)}</h3><span id="planState${i}" class="badge">待执行</span></div><p>${esc(step.hypothesis)} ${esc(step.distinguish)}</p><p class="hint">${esc(step.scope)}</p>`+
   details('核对或修改工况',`<textarea id="planArgs${i}" aria-label="测试条件 ${i+1}" style="min-height:114px;font-family:Consolas,monospace">${esc(JSON.stringify(step.params,null,2))}</textarea>`+
    (Object.keys(step.probes).length?pre(step.probes):''))+
   `<div id="planSummary${i}"></div><button data-step="${i}">执行这一步</button></section>`;
 }
 if(result.receipt)content+=details('AI 选择与回执',pre(result.receipt));
 if(result.steps.length)content+='<div class="row" style="margin-top:14px"><button id="runAll" class="primary">按顺序运行全部步骤</button><button id="planExport">导出计划和结果索引</button></div>';
 show('planList',content);
 if(!result.steps.length)return;
 async function runOne(i){
  let params;
  try{params=JSON.parse($('planArgs'+i).value)}catch{throw Error('测试条件需要有效 JSON。请检查第 '+(i+1)+' 步。')}
  $('planState'+i).textContent='运行中';
  let r;
  try{r=await api('step',{id:result.id,index:i,params})}catch(e){$('planState'+i).textContent='阻断';show('planSummary'+i,note(e.message,'critical'));throw e}
  $('planState'+i).textContent=states[r.status]||r.status;
  recorded[i]=r.record;runs.unshift(r.record);
  show('planSummary'+i,note(r.diagnosis,r.status==='fail'?'problem':'notice')+`<button class="plain" id="openStep${i}">查看此步的原始波形</button>`);
  $('openStep'+i).onclick=task(async()=>{await renderRun(r);$('testResult').scrollIntoView()});
  return r;
 }
 all('[data-step]').forEach(b=>b.onclick=task(async()=>{await renderRun(await runOne(+b.dataset.step))},'运行选定步骤…'));
 $('runAll').onclick=task(async()=>{
  let last,failures=[];
  for(const [i,item] of result.steps.entries()){
   message('正在检查 '+(i+1)+' / '+result.steps.length+' · '+item.name);
   try{last=await runOne(i)}catch(e){failures.push(item.name+' · '+e.message)}
  }
  if(last)await renderRun(last);
  if(failures.length)error(failures.join('。'));
  message('已记录各步骤的独立判定。');
 },'开始验证…');
 $('planExport').onclick=()=>download('design-plan.json',{plan:result,executed:recorded});
}
function attachCompare(root){
 if(runs.length<2)return;
 const div=document.createElement('div');div.className='paper';
 div.innerHTML='<h2>对比两次试算</h2><p>选择同一任务的两次记录。原始测点在相同坐标轴显示，差值仅限重叠时窗。</p>'+
 `<div class="fields">${['a','b'].map((side,i)=>`<label>${i===0?'原工况':'新工况'}<select id="cmp-${side}">${runs.map((v,j)=>`<option value="${esc(v.id)}" ${j===1-i?'selected':''}>${esc(new Date(v.time).toLocaleTimeString()+' · '+v.title)}</option>`).join('')}</select></label>`).join('')}</div>
 <button id="compareRuns">叠加曲线与差值</button><div id="comparison"></div>`;
 root.append(div);
 $('compareRuns').onclick=task(async()=>{
  const a=$('cmp-a').value,b=$('cmp-b').value;
  if(a===b)throw Error('请选择两次不同的运行。');
  const cmp=await api('compare',{a,b});
  show('comparison',note(cmp.probe+' · 最大绝对差 '+num(cmp.max_difference,7)+'。'+cmp.scope)+
    '<div class="plot" id="overlay"></div>'+table(['参数或绑定','原值','新值'],cmp.changes.map(v=>[esc(v.key),esc(v.before??'—'),esc(v.after??'—')]))+
    details('原始判据与新旧指标',pre({...cmp,waveform:undefined})));
  graphPlot($('overlay'),cmp.waveform);
 },'读取两次独立波形…');
}

$('batchSearch').onclick=()=>{
 if(searching){stopSearch=true;message('当前型号结束后将暂停检索');return}
 const pending=ctx.groups.flat().filter(id=>!ctx.bindings[id]);
 const done=pending.filter(id=>ctx.prepared_ids?.includes(id)||sourceQueue.get(id)?.prepared).length;
 $('batchCount').textContent='当前有 '+pending.length+' 个待核对位号，其中 '+done+' 个已有草稿。共用公开查询，按位号分别核对原图外围并试算。检索不会批准或改动工程。';
 $('batchDialog').returnValue='cancel';$('batchDialog').showModal();
};
$('batchDialog').onclose=async()=>{
 if($('batchDialog').returnValue!=='ok'||searching)return;
 searching=true;stopSearch=false;
 const old=$('batchSearch').textContent;
 $('batchSearch').textContent='暂停检索';
 const pending=ctx.groups.flat().filter(id=>!ctx.bindings[id]&&(!$('onlyUnprepared').checked||
     !ctx.prepared_ids?.includes(id)&&!sourceQueue.get(id)?.prepared));
 let n=0,failed=0,located=0,demos=0,ready=0,checked=0;
 const ai=$('batchAI').checked;
 try{
  for(const id of pending){
   if(stopSearch)break;
   if(ctx.bindings[id])continue;
   n++;
   const item=byId(id);
   $('batchStatus').textContent=`${n} / ${pending.length}　${item.ref}`;
   try{
    const d=await api('prepare',{part:id,online:true,ai,pin_ai:ai&&$('batchPins').checked});
    if(d.research?.state==='located')located++;
    if(d.research?.state==='error')failed++;
    if(d.prepared?.grade==='default')demos++;
    if(d.prepared?.status==='awaiting_review')ready++;
    if(d.prepared?.passed)checked++;
    sourceQueue.set(id,d);
    reportCache[id]=d.prepared?.grade==='default'?'default':d.prepared?.status||d.status;
    if(id===part.id){
     renderSources(d,'findResults');
     message('已更新检索结果。当前参数保留，选用候选后再试算。');
    }
   }catch(e){failed++;reportCache[id]='network';error(e)}
   const pos=$('parts').scrollTop;paintList();$('parts').scrollTop=pos;
  }
 }finally{
  $('batchStatus').textContent=pending.length?`${stopSearch?'已暂停':'检索结束'} · ${n} 个位号中 ${located} 项定位原文，${checked} 项试算通过，含 ${demos} 项默认演示，${ready} 项可送审。${failed} 项请求异常。`:'当前范围没有待检索的位号。';
  $('batchSearch').textContent=old;searching=false;
 }
};

async function loadPrepared(version,retest){
 const token=seq;
 const revision=formRevision;
 const v=await api('history',{version});
 if(seq!==token||revision!==formRevision)return;
 const old=v.draft;
 if(!old.ids.includes(part.id)&&JSON.stringify(old.identity)!==JSON.stringify(part.identity)){
  throw Error('当前元件与草稿的身份不同，请重新查找。');
 }
 const ev=v.entry?.id?v.entry:null;
 if(retest)path(old.replacement?'replace':old.evidence?'find':'manual');
 $('kind').value=old.kind;
 $('feature').value=old.feature?.text||'';$('resolution').value=old.resolution||'';
 $('substitute').value=old.replacement||'';
 useEntry(ev,old.params);
 const inputs=all('[data-param]');
 for(const el of inputs)if(Object.hasOwn(old.requested||{},el.dataset.param)){
  el.dataset.user='yes';
  if(Object.hasOwn(old.selected_options||{},el.dataset.param)){
   el.dataset.choice=String(old.selected_options[el.dataset.param]);
   el.value=String(old.requested[el.dataset.param]);
  }
 }
 const id=part.id,readyRevision=formRevision;
 const map=old.plans[id]?.mapping||old.plans[old.ids[0]]?.mapping;
 await refreshPins();
 if(token!==seq||formRevision!==readyRevision)return;
 for(const el of all('[data-role]'))el.value=map[el.dataset.role]||'';
 if(!v.result.accuracy&&!retest){
  renderDraft(v,true);message('这是精度复核升级前的历史草稿，请载入并重新试算。');return;
 }
 if(retest||old.current!==ctx.current||!old.ids.includes(id)){
  const result=await api('preview',{part:id,kind:old.kind,params:old.requested||{},selected_options:old.selected_options||{},evidence:old.evidence,
      feature:old.feature?.text||'',resolution:old.resolution||'',mapping:map,replacement:old.replacement||undefined});
  if(seq===token&&readyRevision===formRevision)renderDraft(result);
 }else{
  v.status=old.blocked.length?'blocked':'awaiting_review';
  renderDraft(v);
 }
}

let boundary=null;
function cutPanel(){
 boundary=null;
 const supported=ctx.instances.filter(p=>p.state==='bound'||p.state==='reviewed');
 const options=ctx.instances.map(p=>`<label class="check" data-cut-row="${esc(p.id)}"><input type="checkbox" data-cut="${esc(p.id)}" ${supported.includes(p)&&ctx.instances.length<=10?'checked':''}><span>${esc(p.ref+'　'+(p.value||p.identity.mpn||'')+'　'+statusNames[p.state])}<small>${esc(p.nets.join(' / '))}</small></span></label>`).join('');
 show('testExtras',`<div class="row"><input style="flex:1;min-width:140px" id="cutFilter" type="search" placeholder="按位号或网络筛选"><button id="checkAll">选中可见项</button><button id="clearAll">清空</button><span class="badge" id="cutSelected"></span></div>
 <div id="cutList">${options}</div><button id="checkCut">核对连接与开路边界</button><div id="cutBoundary"></div>`);
 function invalidate(){
  boundary=null;show('cutBoundary','');
  $('cutSelected').textContent='已选 '+all('[data-cut]:checked').length+' 个实例';
  $('runTask').disabled=true;
 }
 invalidate();
 $('cutList').onchange=invalidate;
 $('cutFilter').oninput=()=>{
  const query=$('cutFilter').value.trim().toUpperCase();
  for(const label of all('[data-cut-row]'))label.hidden=!label.textContent.toUpperCase().includes(query);
 };
 $('checkAll').onclick=()=>{for(const el of all('[data-cut-row]:not([hidden]) input'))el.checked=true;invalidate()};
 $('clearAll').onclick=()=>{for(const el of all('[data-cut]'))el.checked=false;invalidate()};
 $('checkCut').onclick=task(async()=>{
  const ids=all('[data-cut]:checked').map(el=>el.dataset.cut);
  const result=await api('boundary',{ids});
  if(JSON.stringify(ids)!==JSON.stringify(all('[data-cut]:checked').map(el=>el.dataset.cut)))return;
  boundary=result;
  const list=result.nets;
  const select=(name,label,favorite,optional=false)=>`<label>${label}<select data-condition="${name}">${optional?'<option value="">不额外供电</option>':''}${list.map(k=>`<option value="${esc(k)}" ${k===favorite?'selected':''}>${esc(k)}</option>`).join('')}</select></label>`;
  const terms=Object.entries(result.open_pins);
  const msg=result.blocked.map(t=>note(t,'critical')).join('')+
     (terms.length?details('外部开路 · '+terms.length+' 个边界网络',table(['网络','未纳入的端口'],terms.map(([k,v])=>[esc(k),esc(v.join('、'))])),true):note('未找到其他相连的外部元件。','ok'))+
     details('本次使用的模型版本',pre(result.review_versions));
  const ground=list.find(k=>/^(GND|AGND|DGND|0)$/i.test(k));
  const active=list.filter(n=>n!==ground);
  show('cutBoundary',msg+`<label class="check"><input id="openConfirmed" type="checkbox" ${terms.length?'':'checked'}>已核对边界，未选中的外部支路按开路处理</label><div class="fields">${select('input','外接输入',active.find(k=>/^IN$/i.test(k))||active[0])}${select('output','测量节点',active.find(k=>/^OUT$/i.test(k))||active.at(-1))}${select('ground','参考地',ground)}${select('supply','独立供电','',true)}${fieldMarkup('supply_V',5)}
   <label>分析类型<select id="cutAnalysis" data-condition="analysis"><option value="tran">瞬态</option><option value="ac">交流扫频</option><option value="dc">直流扫描</option></select></label></div><div id="cutFields" class="fields"></div>`);
  function fields(){
   const current=$('cutAnalysis').value;
   const fields=current==='tran'?{wave:['sin','pulse'],hz:1000,cycles:4,amplitude_V:1,bias_V:0}:current==='ac'?{start:10,stop:100000}:{dc_start:0,dc_stop:5};
   show('cutFields',Object.entries(fields).map(([k,v])=>fieldMarkup(k,v)).join(''));
  }
  $('cutAnalysis').onchange=fields;fields();
  $('runTask').disabled=!!result.blocked.length;
 },'逐一检查连接…');
}
