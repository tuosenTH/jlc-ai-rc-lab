"""Combine exported DC reviews and their existing trial results into one offline report."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'designlab'


def create(files, output):
    cases = []
    for path in files:
        data = json.loads(path.read_text('utf-8-sig'))
        if not isinstance(data, dict) or not {'counts', 'findings', 'scenario', 'rails', 'missing', 'warnings'} <= data.keys():
            raise ValueError(path.name + ' 缺少审查记录，请使用“导出审查记录”取得 JSON。')
        cases.append(dict(name=path.stem, result=data))
    if not cases:
        raise ValueError('请至少选择一份审查记录。')
    payload = json.dumps(cases, ensure_ascii=False, allow_nan=False, separators=(',', ':')).replace('<', r'\u003c')
    css = (ROOT / 'workbench.css').read_text('utf8')
    js = (ROOT / 'static_review.js').read_text('utf8')
    html = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>RC Lab · 电路审查与修改对比</title><style>""" + css + """
body{max-width:1220px;margin:32px auto;padding:0 24px 30px}
#intro{margin:10px 0 22px}#intro small{color:var(--teal);letter-spacing:.06em;font-weight:650}
#intro h1{margin:6px 0;font-size:26px}
#pages{display:grid;grid-template-columns:241px minmax(0,1fr);align-items:start;gap:20px}
#cases{display:grid;gap:6px;position:sticky;top:12px}
#cases button{text-align:left;padding:10px 12px;display:grid;color:var(--ink);gap:3px;border:1px solid var(--line)}
#cases button[aria-pressed=true]{background:#154454;border-color:#154454;color:white}
#cases button[aria-pressed=true] small{color:#c4e9e7}
#cases small{font-weight:400}#preview{min-width:0}
#preview .paper{margin:0}
#context{padding:13px 16px;margin-bottom:10px;background:#e1efee;color:#104849;border-radius:6px}
#context p{margin:5px 0 0;color:#30575a;font-size:13px}
#context p:empty{display:none}
.revEntry .row:empty{display:none}
@media(max-width:810px){body{margin:16px auto;padding:0 10px}#pages{display:block}#cases{position:static;grid-template-columns:repeat(2,minmax(0,1fr));margin-bottom:12px}#intro h1{font-size:22px}#cases button{padding:8px;overflow-wrap:anywhere;font-size:13px}}
@media print{#cases{display:none}#pages{display:block}.revCompare{break-inside:avoid}}
</style></head><body>
<div id="intro"><small>RC LAB　/　NGSPICE　/　离线复验</small><h1>电路审查与修改对比</h1>
<p>选择场景查看接线依据和试算记录。以下均为简化直流仿真，原工程未改动。离线页面只展示已有记录。</p></div>
<div id="pages"><div id="cases" aria-label="选择场景"></div>
<div id="preview"><div id="context"><b id="title"></b><p id="description"></p></div><div id="report"></div></div></div>
<script type="application/json" id="records">""" + payload + """</script>
<script>""" + js + """
const cases=JSON.parse(document.getElementById('records').textContent);
const menu=document.getElementById('cases'),holder=document.getElementById('report');
for(const item of cases){
 const b=document.createElement('button'), meta=document.createElement('small'),r=item.result;
 b.textContent=item.name;
 meta.textContent=[r.solved?'已求解':'求解受阻',r.counts.risk+' 项风险',Object.keys(r.trials||{}).length+' 项对比'].join(' · ');
 b.append(meta);menu.append(b);
 b.onclick=()=>{
  for(const other of menu.children)other.setAttribute('aria-pressed',String(other===b));
  document.getElementById('title').textContent=item.name;
  document.getElementById('description').textContent=r.description||'';
  RCReview.render(holder,r);
  if(window.innerWidth<=810&&document.activeElement===b)document.getElementById('context').scrollIntoView({block:'start'})
 }
}
menu.firstChild.click()
</script></body></html>"""
    output.write_text(html, encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    create(args.files, args.out)
