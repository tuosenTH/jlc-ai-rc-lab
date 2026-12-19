'use strict';
// Shared by the workbench and standalone, offline results.
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const note=(s,cls='notice')=>`<div class="${cls}">${esc(s)}</div>`;
const details=(title,body,opened=false)=>`<details ${opened?'open':''}><summary>${esc(title)}</summary>${body}</details>`;
const table=(titles,body)=>`<div class="scroll"><table><thead><tr>${titles.map(x=>`<th>${esc(x)}</th>`).join('')}</tr></thead><tbody>${body.map(row=>'<tr>'+row.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')}</tbody></table></div>`;
const num=(v,n=5)=>typeof v==='number'?(Number.isFinite(v)?Number(v.toPrecision(n)).toString():'—'):String(v??'—');
const safeLink=(u,title)=>/^https:\/\/[a-z0-9.-]+\//i.test(u||'')?`<a href="${esc(u)}" target="_blank" rel="noreferrer noopener">${esc(title)} ↗</a>`:'';
function download(name,value,type='application/json'){
 const url=URL.createObjectURL(new Blob([typeof value==='string'?value:JSON.stringify(value,null,2)],{type}));
 const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),3000);
}
