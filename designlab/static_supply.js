'use strict';
// Scenario-only supply audit. All voltages and evidence in the report come from the local worker.
const RCSupply=(()=>{
 const labels={included:'已计入',partial:'部分计入',inactive:'未接入',missing:'缺资料',ready:'可补入',
  blocked:'已停算',unbound:'供电对待核',open:'指定开路',review:'条件待核'};
 function warning(ports,scenario,datum,definitions){
  const pos=ports?.supply,ret=ports?.return;
  if(!pos||!ret||pos===ret)return '请先核对供电端和回流端。';
  if(ret!==scenario.ground)return '回流脚未直连参考地，需核对压降。';
  const sources=scenario.sources.filter(s=>s.net===pos),s=sources[0];
  if(sources.length!==1)return '供电脚未唯一对应直连边界源，需核对串阻、开关和稳压输出。';
  if(s.role==='signal'||s.series_ohm)return '此处是信号源或带有内阻，无法确认芯片端电压。';
  if(!Number.isFinite(s.volts)||s.volts<=0)return '请确认正向供电电压。';
  const regulator=s.owner&&definitions.items.find(r=>r.id===s.owner);
  if(regulator?.divider&&!s.manual&&regulator.divider.some(id=>scenario.edits[id]?.params?.ohm!=null))
   return '反馈阻值有改动，请重新核对输出电压。';
  if(datum?.test_V!=null&&Math.abs(s.volts-datum.test_V)>1e-6)
   return '当前供电 '+num(s.volts)+' V 与手册测试电压 '+num(datum.test_V)+' V 不一致。';
  return ''
 }
 function proofTerms(x){
  if(!x?.components_mA)return '';
  return '<small class="supTerms">'+Object.entries(x.components_mA).map(([rail,val])=>esc(rail)+' '+num(val)+' mA').join(' ＋ ')+
   ' → '+num(x.mA)+' mA · 分项之和</small>'
 }
 function fmt(x,unit=''){return x==null?'待核':esc(num(x,7)+unit)}
 function jump(x){return `<button class="plain" data-sup-go="${esc(x.id)}">${esc(x.ref)}</button>`}
 function pathMarkup(net,paths){
  if(!net)return '未确定';
  return esc(net)+(paths.length?paths.map(p=>p.steps.length?
   '<small>'+p.steps.map(x=>' → '+jump(x)+' ('+fmt(x.ohm,' Ω')+') → '+esc(x.net)).join('')+'</small>':' <small>直连边界</small>').join(''):' <small>未追溯到边界</small>')
 }
 function domains(d){
  if(!d.domains)return '';
  const cell=(s,key)=>s.typ_mA[key]==null?'未列':fmt(s.typ_mA[key])+' / '+fmt(s.max_mA[key]);
  return '<h3>分轨耗流</h3><p>每格依次为典型平均值和最大平均值，单位 mA。未列项不参与折算。</p>'+
   table(['原厂工况','DVDD','IOVDD','USB_VDD'],d.domains.map(s=>[esc(s.label),cell(s,'DVDD'),cell(s,'IOVDD'),cell(s,'USB_VDD')]))
 }
 function bypass(d){
  if(!d.bypass)return '';
  return '<h3>稳压器旁路电容</h3>'+d.bypass.map(c=>{
   const matched=c.caps.filter(v=>v.pcb_match).length;
   return `<section class="supCheck"><b>${esc(c.role)} · ${esc(c.pin)} 脚 · ${esc(c.net)}</b>
   <p>${c.caps.length?c.caps.map(x=>jump(x)+' '+esc(x.value)).join('　'):'未找到直连电容'}</p>
   <small>${c.pad_matches?'芯片焊盘同网，电容焊盘及标称相符 '+matched+' / '+c.caps.length+'。':'芯片焊盘未核实。'}</small>
   ${note(c.note,c.found?'notice':'problem')}${safeLink(c.url,'原厂图 20 · PDF 第 155 页')}</section>`
  }).join('')
 }
 function resistor(r){return r?jump(r)+' '+fmt(r.ohm,' Ω')+' · '+esc(r.net):'未确认'}
 function shunt(d){
  const s=d.shunt;if(!s)return '';
  return '<h3>并联稳压支路 · 条件估算</h3><p>VDD 供电串阻 '+resistor(s.series)+'　VBUS 检测串阻 '+resistor(s.sense)+'</p>'+
   (s.samples.length?'<p>输入 '+fmt(s.input_V,' V')+'。按（输入电压 − VDD）÷ 供电串阻计算，各点独立。</p>'+
    table(['假设 VDD / V','串阻电流 / mA','串阻功耗 / mW'],s.samples.map(x=>[fmt(x.vdd_V),fmt(x.resistor_mA),fmt(x.resistor_mW)])):'')+
   (s.reason?note(s.reason,'problem'):'')+note(s.note)
 }
 function card(r,expand){
  const d=r.detail,doc=d.sheet;
  return `<details class="supItem" data-sup-id="${esc(r.id)}" ${expand?'open':''}><summary><span><b>${esc(r.ref)}　${esc(r.mpn)}</b>
   <small>${esc(r.module)}</small></span><span>${esc(r.supply||'待核')} → ${esc(r.return_net||'待核')}</span>
   <span>${r.included_mA!=null?fmt(r.included_mA,' mA'):'—'}</span><span class="badge ${['ready','included'].includes(r.state)?'':'wait'}">${esc(labels[r.state])}</span></summary>
   <div class="supBody"><div class="supPaths"><div>供电　${pathMarkup(r.supply,r.feeds)}</div><div>回流　${pathMarkup(r.return_net,r.returns)}</div></div>
   <p>设置值　${fmt(r.configured_mA,' mA')}　　求解结果　${r.included_mA==null?'未计入':fmt(r.included_mA,' mA')}　　负载端　${fmt(r.volts,' V')}</p>
   ${r.reason?note(r.reason,r.state==='open'?'notice':'problem'):''}
   ${r.suggested?note('可补入 '+r.suggested.label+' · '+r.suggested.token+'。'+r.suggested.condition):''}
   ${r.evidence?'<p>'+esc(r.evidence.label+' · '+r.evidence.token+'　'+r.evidence.condition)+' '+safeLink(r.evidence.url,'手册')+'</p>'+proofTerms(r.evidence)+
    (r.evidence.caution?note(r.evidence.caution,'problem'):''):''}
   ${doc?`<p>${safeLink(doc.url,doc.title+' · PDF 第 '+doc.page+' 页')}</p>
    <div class="supPins">${Object.entries(d.pins).map(([label,net])=>'<span>'+esc(label)+'　'+esc(net)+'</span>').join('')}</div>`:''}
   ${d.prog?'<p>PROG 对地电阻　'+resistor(d.prog)+'</p>':''}
   ${(d.notes||[]).map(n=>'<p>'+esc(n)+'</p>').join('')}${domains(d)}${bypass(d)}${shunt(d)}
   <div class="row"><button data-sup-choice="${esc(r.id)}">查看耗流选项</button>${jump(r)} <small>打开器件参数</small></div></div></details>`
 }
 function render(holder,r,focus,choose){
  const c=r.counts;
  holder.innerHTML=`<div class="supReport"><div class="line"><h3>供电核对</h3><button data-sup-save>导出核对记录</button></div>
   <div class="supTotals"><span>芯片负载 <b>${c.total}</b></span><span>有手册候选 <b>${c.evidence}</b></span>
   <span>本次计入 <b>${c.included}</b> ${c.partial?'<small>含 '+c.partial+' 件分项估算</small>':''}</span><span>可补入 <b>${c.ready}</b></span></div>
   ${r.blocked?note('本次停算。'+r.blocked,'critical'):''}<p>${esc(r.scope)}</p>
   <div class="supTools"><input type="search" aria-label="按位号、网络或模块过滤供电" placeholder="位号、网络或模块">
   <select aria-label="按耗流覆盖筛选"><option value="all">全部负载</option><option value="gap">未计入或部分计入</option>
   <option value="ready">可补入</option><option value="doc">有接线核查</option><option value="included">已计入</option></select></div>
   <div data-sup-rows></div></div>`;
  const bin=holder.querySelector('[data-sup-rows]'),filter=holder.querySelector('input'),mode=holder.querySelector('select');
  function draw(){
   const word=filter.value.trim().toUpperCase();
   const rows=r.rows.filter(x=>[x.ref,x.mpn,x.module,x.supply,x.return_net,...Object.entries(x.detail.pins||{}).flat(),
     ...(x.detail.bypass||[]).flatMap(c=>c.caps.map(p=>p.ref)),x.detail.prog?.ref,x.detail.shunt?.series?.ref,x.detail.shunt?.sense?.ref].join(' ').toUpperCase().includes(word)&&
    (mode.value==='all'||mode.value==='doc'&&x.detail.sheet||mode.value==='gap'&&(x.included_mA==null||x.state==='partial')||
     mode.value==='ready'&&x.state==='ready'||mode.value==='included'&&x.included_mA!=null));
   bin.innerHTML=rows.map(x=>card(x,rows.length===1)).join('')||note('没有符合条件的负载。');
   all('[data-sup-go]',bin).forEach(b=>b.onclick=()=>focus(b.dataset.supGo));
   all('[data-sup-choice]',bin).forEach(b=>b.onclick=()=>choose(b.dataset.supChoice))
  }
  filter.oninput=mode.onchange=draw;draw();
  holder.querySelector('[data-sup-save]').onclick=()=>download('RC-Lab-supply-'+r.scenario_key.slice(0,10)+'.json',r)
 }
 return {warning,proofTerms,render}
})();
