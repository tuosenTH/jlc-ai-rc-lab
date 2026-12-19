'use strict';
// The same renderer is used by the live workbench and portable, non-executing trial records.
const RCReview=(()=>{
 const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const fmt=x=>typeof x==='number'&&Number.isFinite(x)?String(Math.abs(x)<1e-8?0:Number(x.toPrecision(6))):'—';
 const pre=x=>`<pre>${esc(typeof x==='string'?x:JSON.stringify(x,null,2))}</pre>`;
 const detail=(name,html)=>`<details><summary>${esc(name)}</summary>${html}</details>`;
 const severity={critical:'超出限制',high:'风险',review:'需复核',unknown:'依据不足'};
 const metrics={VCE_V:'VCE / V',IB_mA:'基极电流 / mA',IC_mA:'集电极电流 / mA',IF_mA:'正向电流 / mA',
  VAK_V:'A 对 K / V',IZ_mA:'稳压电流 / mA',VKA_V:'K 对 A / V',resistor_mW:'电阻耗散 / mW',
  node_V:'节点电压 / V',output_V:'输出 / V',plus_V:'同相端 / V',minus_V:'反相端 / V'};
 const list=items=>items.map(x=>`<p><b>${esc(x.ref)}</b>　${esc(x.reason)}</p>`).join('');
 function comparison(t){
  const a=t.before,b=t.after;
  const values=[...new Set([...Object.keys(a.values),...Object.keys(b.values)])];
  const rows=[['工作状态',a.state,b.state]];
  for(const key of values)if(metrics[key])rows.push([metrics[key],fmt(a.values[key]),fmt(b.values[key])]);
  for(const rail of new Set([...a.rails,...b.rails].map(x=>x.net))){
   rows.push([rail+' 供电电流 / mA',...[a,b].map(p=>fmt(p.rails.find(x=>x.net===rail)?.mA))])
  }
  const raw=p=>p.solved?pre(p.node_map)+pre(p.netlist):pre(p.blocked);
  return `<div class="revCompare">
   <div class="line"><b>修改前后 · ngspice</b><strong class="${t.target_met&&!t.added.length?'revMet':'revWatch'}">${esc(t.summary)}</strong></div>
   <p>${esc(t.change.basis)}</p>
   <div class="scroll"><table><thead><tr><th>对比项</th><th>原场景</th><th>试算副本</th></tr></thead><tbody>${rows.map(row=>'<tr>'+row.map(v=>'<td>'+esc(v)+'</td>').join('')+'</tr>').join('')}</tbody></table></div>
   ${a.blocked?'<p>原场景未求解　'+esc(a.blocked)+'</p>':''}
   ${b.blocked?'<p>试算受阻　'+esc(b.blocked)+'</p>':''}
   ${t.added.length?'<div class="problem"><b>新增或变化的风险</b>'+list(t.added)+'</div>':''}
   ${t.remaining.length?detail('试算后仍有 '+t.remaining.length+' 项提示',list(t.remaining)):''}
   ${t.missing.length?detail('试算后未计入 '+t.missing.length+' 件',list(t.missing)):''}
   ${detail('查看两次网表与节点映射','<h3>原场景</h3>'+raw(a)+'<h3>试算副本</h3>'+raw(b))}
   <small>${esc(t.scope)}</small></div>`
 }
 function protection(report){
  const signals=(report.rails||[]).filter(a=>a.series_ohm>0);
  const parts=[...(report.arrays||[])];
  if(!parts.length&&!signals.length)return '';
  const count=a=>a.junctions.filter(x=>x.state==='forward').length;
  parts.sort((a,b)=>count(b)-count(a)||b.known-a.known);
  const states={off:'截止',forward:'正向导通',unknown:'无读数'};
  const on=parts.reduce((s,a)=>s+count(a),0),known=parts.reduce((s,a)=>s+a.known,0);
  const list=parts.map(a=>{
   const link=/^https:\/\/[a-z0-9.-]+\//i.test(a.sheet.url)?`<a href="${esc(a.sheet.url)}" target="_blank" rel="noreferrer noopener">手册第 1 页 ↗</a>`:'';
   const title=`${a.ref}　${a.sku}　·　${count(a)} 结导通　·　${a.known} / 4 有读数`;
   return `<details ${count(a)?'open':''}><summary>${esc(title)}</summary>
    <p>${esc(a.sheet.maker)} BAV99S　${link}　<span>假设 VF ${fmt(a.params.vf)} V，导通电阻 ${fmt(a.params.ron)} Ω</span></p>
    <div class="scroll"><table><thead><tr><th>引脚</th><th>阳极 → 阴极</th><th>状态</th><th>VAK / V</th><th>电流 / mA</th><th>功耗 / mW</th></tr></thead>
    <tbody>${a.junctions.map(d=>`<tr class="${d.state==='forward'?'dcForward':d.state==='unknown'?'dcUnknown':''}"><td>${esc(d.key)}</td>
     <td>${esc(d.a)} → ${esc(d.k)}</td><td>${esc(states[d.state])}</td><td>${fmt(d.VAK_V)}</td><td>${fmt(d.mA)}</td><td>${fmt(d.mW)}</td></tr>`).join('')}</tbody></table></div>
    <small>已计算支路功耗 ${fmt(a.mW)} mW${a.known<4?'，缺少部分支路，不能作为整件功耗':''}。${esc(a.scope)}</small>
    </details>`
  }).join('');
  return `<section class="dcClamp">${signals.map(a=>`<h3>外部信号 · ${esc(a.net)}</h3>
   <div class="dcSourcesRead"><span>开路 ${fmt(a.open_V)} V</span><span>端电压 ${fmt(a.volts)} V</span><span>内阻 ${fmt(a.series_ohm)} Ω</span>
   <span>电流 ${fmt(a.mA)} mA</span><span>内阻损耗 ${fmt(a.series_mW)} mW</span><span>端口功率 ${fmt(a.mW)} mW</span></div>`).join('')}
   ${parts.length?`<h3>保护二极管 · ${on} 结导通</h3><small>${known} / ${4*parts.length} 个结可判定。没有直流参考的端子保留未知。</small>${list}`:''}</section>`
 }
 function render(holder,report,ops={}){
  const c=report.counts,live=Boolean(ops.trial);
  const readings=report.rails.length?report.rails.map(r=>r.net+'　'+fmt(r.volts)+' V').join('　·　'):'';
  const refs=report.refs||{};
  const pins=(report.gpio||[]).map(p=>{
   const bounds=report.scenario.logic?.[p.key];
   const level=p.volts==null?'电位未知':fmt(p.volts)+' V';
   return [p.ref+' / '+p.role,p.state,level,p.active?fmt(p.mA)+' mA':'无主动驱动',
    bounds?'VIL ≤ '+fmt(bounds.vil)+' V，VIH ≥ '+fmt(bounds.vih)+' V':''].filter(Boolean).join('　·　')
  });
  const jump=(id,ref)=>ops.focus&&id?`<button class="plain" data-rev-jump="${esc(id)}">${esc(ref)} ↗</button>`:`<b>${esc(ref)}</b>`;
  function row(f){
   const t=Object.hasOwn(report.trials||{},f.key)?report.trials[f.key]:null;
   const ai=Object.hasOwn(report.advice||{},f.key)?report.advice[f.key]:null;
   const source=/^https:\/\/[a-z0-9.-]+\//i.test(f.source)?`<a href="${esc(f.source)}" target="_blank" rel="noreferrer noopener">查看依据 ↗</a>`:'';
   return `<div class="revEntry rev-${esc(f.severity)}" data-finding="${esc(f.key)}">
    <div class="revTitle"><span>${esc(severity[f.severity])}</span>${jump(f.id,f.ref)}
    ${f.ids.filter(id=>id!==f.id).map(id=>jump(id,refs[id]||id)).join('')}
    <small>${esc(f.origin)}${f.net?'　·　'+esc(f.net):''}</small></div>
    <div class="revReason">${esc(f.reason)}</div>
    ${f.fix?'<p>'+esc(f.fix)+'</p>':''}
    ${f.basis?'<small>'+esc(f.basis)+' '+source+'</small>':''}
    <div class="row">${f.trial?`<b>${esc(f.trial.label)}</b>${live?'<button class="revTest" data-try>试算并对比</button>':''}`:''}
    ${ops.ai&&f.ai?'<button class="plain" data-ai-check>AI 复核建议</button>':''}</div>
    <div data-reply>${ai?advice(ai):''}</div><div data-outcome>${t?comparison(t):''}</div>
   </div>`
  }
  const findings=report.findings.filter(x=>x.severity!=='unknown'),gaps=report.findings.filter(x=>x.severity==='unknown');
  const empty=report.solved?'在可判定的直流条件中未触发明确风险。此结果仅覆盖已选支路。':'本次只完成可用的连接检查，无法判定工作点。';
  holder.innerHTML=`<section class="paper revReport">
   <div class="line"><h2>电路审查</h2><div class="row"><span class="badge ${report.solved?'':'wait'}">${report.solved?'直流工作点已求解':'求解受阻 · 保留连接检查'}</span>${ops.save?'<button data-rev-save>导出审查记录</button>':''}</div></div>
   <div class="revCounts"><span><b>${esc(c.risk)}</b> 风险</span><span><b>${esc(c.review)}</b> 需复核</span><span><b>${esc(c.unknown)}</b> 依据不足</span><span><b>${esc(c.missing)}</b> 未计入</span></div>
   ${readings?'<p>'+esc(readings)+'</p>':''}
   ${pins.length?'<div class="revPins">'+pins.map(p=>'<p>'+esc(p)+'</p>').join('')+'</div>':''}
   ${protection(report)}
   ${report.floating?.length?'<p>缺少直流参考，已保留未知　'+report.floating.map(esc).join('、')+'</p>':''}
   ${report.warnings.length?detail('原图电气检查 · '+report.warnings.length+' 项需核实',report.warnings.map(x=>'<p>'+esc(x)+'</p>').join('')):''}
   ${report.blocked?'<div class="problem">'+esc(report.blocked)+'</div>':''}
   <small>${esc(report.scope)}${ops.ai?' AI 复核仅发送预设的匿名现象和候选建议，使用所选服务。':''}</small>
   ${findings.map(row).join('')||'<p>'+esc(empty)+'</p>'}
   ${gaps.length?detail('依据不足 · '+gaps.length+' 项',gaps.map(row).join('')):''}
   ${report.missing.length?detail('未计入的元件 · '+report.missing.length,report.missing.map(r=>'<div class="revMissing">'+jump(r.id,r.ref)+'　'+esc(r.reason)+'</div>').join('')):''}
   ${detail('本次场景与边界条件',pre(report.scenario))}
  </section>`;
  const save=holder.querySelector('[data-rev-save]');
  if(save)save.onclick=()=>ops.save(report);
  for(const btn of holder.querySelectorAll('[data-rev-jump]'))btn.onclick=()=>ops.focus(btn.dataset.revJump);
  for(const el of holder.querySelectorAll('[data-finding]')){
   const key=el.dataset.finding;
   function connect(selector,out,method,render,field,progress){
    const btn=el.querySelector(selector),target=el.querySelector(out);
    if(!btn)return;
    btn.onclick=async()=>{
     btn.disabled=true;target.textContent=progress;
     try{
      const res=await method(key);
      if(!el.isConnected||res.finding!==key||!ops.valid())return;
      report[field]??={};report[field][key]=res;
      target.innerHTML=render(res);
      if(field==='trials')target.scrollIntoView({block:'nearest'})
     }catch(e){target.innerHTML='<div class="problem">'+esc(e.message)+'</div>'}
     finally{btn.disabled=false}
    }
   }
   connect('[data-try]','[data-outcome]',ops.trial,comparison,'trials','正在复算原场景和单项改动…');
   connect('[data-ai-check]','[data-reply]',ops.ai,advice,'advice','正在核对匿名现象…')
  }
 }
 function advice(ai){
  return '<div class="notice">AI 复核　'+esc(ai.advice||'现有信息不足，未选择建议。')+detail('请求回执',pre(ai.receipt))+'</div>'
 }
 return {render,protection}
})();
