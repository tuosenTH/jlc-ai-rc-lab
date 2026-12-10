"""Compose the RC-Lab advanced-example UI onto the current live index without publishing it."""
import argparse, html, json
from pathlib import Path

p=argparse.ArgumentParser()
p.add_argument("metadata",type=Path)
p.add_argument("output",type=Path)
p.add_argument("--base",type=Path,default=Path("index.html"))
args=p.parse_args()
s=args.base.read_text(encoding="utf-8-sig")
demos=json.loads(args.metadata.read_text(encoding="utf-8-sig"))
for key,row in demos.items():
 row.setdefault('advanced',True)
 row.setdefault('exampleFile',key)
def rep(a,b):
 global s
 if s.count(a)!=1: raise RuntimeError((a,s.count(a)))
 s=s.replace(a,b,1)
options=''.join('<option value="'+html.escape(key,quote=True)+'">'+html.escape(row['title'])+' · '+str(row['count'])+' 件</option>' for key,row in demos.items())
rep('</optgroup></select><small id="status"', '</optgroup><optgroup label="进阶有源电路">'+options+'</optgroup></select><small id="status"')
rep('<p id="sampleNote" class="key" hidden></p>', '<div id="sampleMeta" hidden><p id="sampleNote" class="key" hidden></p><a id="sampleDownload" class="key" download hidden>下载此 .eprj</a></div>')
rep('#sampleNote{margin:-6px 0 15px}', '#sampleMeta:not([hidden]){display:flex;align-items:baseline;gap:6px 16px;flex-wrap:wrap;margin:-6px 0 15px}#sampleNote{margin:0}#sampleDownload{white-space:nowrap}')
rep('const complexDemos=Object.freeze({','const advancedDemos=Object.freeze('+json.dumps(demos,ensure_ascii=False,indent=1).replace('<','\\u003c')+');\nconst complexDemos=Object.freeze({')
rep("const note=$('sampleNote');note.hidden=!sample?.measure;note.textContent=sample?.measure||'';", """const note=$('sampleNote'),download=$('sampleDownload');
 download.hidden=!sample?.exampleFile;
 if(sample?.exampleFile){download.href='/examples/'+encodeURIComponent(sample.exampleFile)+'.eprj';download.download=sample.exampleFile+'.eprj';}
 else{download.removeAttribute('href');download.removeAttribute('download');}
 $('sampleMeta').hidden=!sample?.measure&&!sample?.exampleFile;
 note.hidden=!sample?.measure;note.textContent=sample?.measure||'';""")
rep("const active=g.parts.find(p=>p.kind==='Q'||p.kind==='D');", """const active=g.parts.find(p=>p.kind==='U'||p.kind==='M')||g.parts.find(p=>p.kind==='Q'||p.kind==='D');""")
rep("$('analysis').value=active?'tran':'ac';$('bias').value=active?.kind==='Q'?(active.model_type==='PNP'?4:1):0;", """$('analysis').value=active?'tran':'ac';
 $('bias').value=['U','M'].includes(active?.kind)?2.5:active?.kind==='Q'?(active.model_type==='PNP'?4:1):0;""")
rep("l.textContent=p.ref;let inp=", """const kindName={OPAMP:'运放',COMP:'比较器',NMOS:'N 沟道 MOS 管',PMOS:'P 沟道 MOS 管'}[p.model_type];
 l.textContent=p.ref+(kindName?' · '+kindName:'');let inp=""")
rep("inp.readOnly=['D','Q'].includes(p.kind);", "inp.readOnly=['D','Q','U','M'].includes(p.kind);")
rep("if(p.generated){","""if(kindName&&p.model_scope){const tag=document.createElement('small');tag.textContent=p.model_scope;l.append(tag)}
 if(p.generated){""")
rep("const preset=Object.hasOwn(complexDemos,choice)?complexDemos[choice]:null;", "const preset=Object.hasOwn(advancedDemos,choice)?advancedDemos[choice]:Object.hasOwn(complexDemos,choice)?complexDemos[choice]:null;")
rep("const name=Object.hasOwn(complexDemos,exampleKey)?'wired-'+exampleKey:exampleKey;", "const name=preset?.exampleFile||(Object.hasOwn(complexDemos,exampleKey)?'wired-'+exampleKey:exampleKey);")
rep("const settings=preset||(choice==='BJT-switch'?{settings:{bias:2.5,amplitude:2.5,wave:'pulse'}}:null);", "const settings=preset?{...preset,exampleFile:name,sampleKey:choice}:choice==='BJT-switch'?{settings:{bias:2.5,amplitude:2.5,wave:'pulse'}}:null;")
rep("status('完成 · '+r.samples.length+' 个频点');", "status('完成 · '+r.samples.length+(t.analysis==='ac'?' 个频点':' 个采样点'));")
rep("r.name='#'+(++serial)+' '+t.output+' / '+t.input+' · '+graph.parts.map(p=>p.ref+' '+values[p.id]).join(' · ');", """const changed=graph.parts.filter(p=>p.value!==values[p.id]).map(p=>p.ref+' '+values[p.id]);
 r.name='#'+(++serial)+' '+t.output+' / '+t.input+(changed.length?' · '+changed.slice(0,4).join(' · ')+(changed.length>4?' 等':''):'');""")
rep("r.cutoff===null?'未检出单一低通截止点':r.cutoff.toFixed(2)+' Hz';", "activeDemo?.advanced?acPeak(r.samples):r.cutoff===null?'未检出单一低通截止点':r.cutoff.toFixed(2)+' Hz';")
rep("function rangeText(v){", """function acPeak(rows){
 const peak=rows.reduce((a,b)=>b[1]>a[1]?b:a);
 return '峰值 '+peak[1].toFixed(2)+' dB @ '+peak[0].toPrecision(4)+' Hz';
}
function rangeText(v){""")
rep("const measurements=r.channels.map((c,i)=>c.name+' '+point[i+1].toPrecision(3)+' '+c.unit);", """const hoverIndices=r.channels.length<=14?r.channels.map((_,i)=>i):[...new Set([0,1,...indices])];
  const measurements=hoverIndices.map(i=>{const c=r.channels[i];return c.name+' '+point[i+1].toPrecision(3)+' '+c.unit});""")
rep("graph=g;$('title').textContent=name+' / '+g.sheet;", "graph=g;$('title').textContent=g.sheet.startsWith(name+' · ')?g.sheet:name+' / '+g.sheet;")
rep("modeControls();\n for(const p", "modeControls();drawPlot();\n for(const p")
rep("if(history.length && history.at(-1).analysis && history.at(-1).analysis!=='ac'){drawSignal(s);return}", """if(!history.length){
  s.setAttribute('viewBox','0 0 720 220');
  s.setAttribute('aria-label','尚未生成仿真结果');
  s.append(el('text',{x:360,y:111,fill:'#97aca8','font-size':15,'text-anchor':'middle'},'运行仿真后在此查看结果'));
  return;
 }
 s.setAttribute('aria-label', $('chartTitle').textContent);
 if(history.at(-1).analysis && history.at(-1).analysis!=='ac'){drawSignal(s);return}""")
args.output.write_text(s,encoding='utf-8')

