"""Combine one or more locally exported static results into a single portable annotated drawing."""
import argparse
from pathlib import Path
import json

ROOT=Path(__file__).resolve().parents[1]/'designlab'


def create(files,output):
    cases=[]
    for path in files:
        result=json.loads(path.read_text('utf-8-sig'))
        if not result.get('solved') or not (result.get('drawing') or {}).get('parts'):
            raise ValueError(path.name+' 缺少静态求解结果或图形数据，请重新导出。')
        cases.append(dict(name=path.stem,result=result))
    payload=json.dumps(cases,ensure_ascii=False,allow_nan=False,separators=(',',':')).replace('<',r'\u003c')
    css=(ROOT/'workbench.css').read_text('utf8')
    js='\n'.join((ROOT/k).read_text('utf8') for k in ('schematic_view.js','dc_overlay.js'))
    html="""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>RC Lab · 原理图静态读数</title><style>"""+css+"""
body{max-width:1500px;margin:24px auto;padding:0 20px}h1{margin:6px 0 12px}
#cases{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0}#cases button[aria-pressed=true]{color:white;background:#155363}
#meta{margin:12px 0;background:#fff5e5;border-left:4px solid #b86c20;padding:10px 14px}
.dcCanvas{height:clamp(510px,62vh,830px)}#info{margin-top:12px}
summary{padding:6px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere}
@media(max-width:830px){body{padding:0 10px;margin:14px auto}.dcCanvas{height:580px}}
</style><small>RC LAB　 /　ngspice · 直流工作点　 /　离线记录</small>
<h1>在原理图上查看电压、电流与功耗</h1>
<div id="cases"></div><div id="meta"></div><div id="goals"></div><div id="sheet"></div>
<details id="info"><summary>查看本次假设、未计入器件及网表</summary><pre id="log"></pre></details>
<script type="application/json" id="data">"""+payload+"""</script><script>"""+js+"""
const cases=JSON.parse(document.getElementById('data').textContent);
let view;
const holder=document.getElementById('sheet'), menu=document.getElementById('cases');
for(const item of cases){
 const b=document.createElement('button');b.textContent=item.name;menu.append(b);
 b.onclick=()=>{
  for(const other of menu.children)other.setAttribute('aria-pressed',other===b);
  view?.dispose();holder.replaceChildren();
  const r=item.result;
  const edits=r.applied.filter(p=>p.edited?.length).map(p=>p.ref+' '+p.edited.map(k=>k+'='+p.params[k]).join(' '));
  const inputs=r.rails.map(a=>a.net+' '+Number(a.volts.toPrecision(6))+' V').join('，');
  const gpios=(r.gpio||[]).map(p=>p.ref+' '+p.role+' '+p.state+'，输出电阻假设 '+p.ohm+' Ω'+(p.limit_mA==null?'':'，告警限值 '+p.limit_mA+' mA'));
  const loads=(r.loads||[]).map(p=>p.ref+' 耗流假设 '+p.mA+' mA');
  document.getElementById('meta').textContent=[r.drawing.sheet,inputs,...loads,...gpios,r.missing.length+' 项未计入',r.scope].join('　·　');
  document.getElementById('log').textContent=JSON.stringify({场景:r.scenario,场景改值:edits,用途与预期:r.purposes,提示:r.alerts,未计入:r.missing,电源树:r.power_tree,网络映射:r.node_map},null,2)+'\\n\\n'+r.netlist;
  view=RCOverlay.mount(holder,r);
  const goals=document.getElementById('goals');goals.replaceChildren();
  const statuses={consistent:'符合指定条件',mismatch:'不满足预期',observed:'仅记录状态',review:'需复核',unknown:'依据不足'};
  const items=(r.purposes||[]).filter(x=>x.source==='user'||x.expect!=='auto'||x.status==='mismatch');
  for(const x of items){
   const row=document.createElement('div'),btn=document.createElement('button'),explain=document.createElement('span');
   row.style.cssText='display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:10px 0';
   btn.textContent=x.ref+' · '+x.title+(x.expect!=='auto'?' · '+x.goal:'');
   btn.onclick=()=>view?.locate(x.id);
   explain.textContent=(statuses[x.status]||x.status)+'　'+x.actual+'。'+x.reason;
   explain.style.cssText='flex:1;min-width:190px;color:'+(x.status==='mismatch'?'#a32639':x.status==='consistent'?'#00685a':'#445867');
   row.append(btn,explain);goals.append(row)
  }
 }
}
menu.firstChild.click()
</script></html>"""
    output.write_bytes(html.encode('utf8'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files',nargs='+',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    create(args.files,args.out)
