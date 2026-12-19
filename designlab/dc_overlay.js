'use strict';
/* All annotations are derived from solved data. They never create wires, meters or model edits. */
window.RCOverlay=(()=>{
 const ns='http://www.w3.org/2000/svg';
 const colors={voltage:'#63dbff',current:'#8cf2c1',power:'#f8d58d',critical:'#ff8890',high:'#ff8890',review:'#ffcb77',unknown:'#bdc8d1',focus:'#fff6c4'};
 const states={unknown:'电位未定',sat:'饱和',active:'放大',off:'关断 / 释放',low:'下拉',uncertain:'临界待核',forward:'正向导通',reverse:'反向钳位',regulate:'分流调节'};
 const pageKey=p=>JSON.stringify(p.instance||[p.pageId||'']);
 const short=n=>String(n).replace(/^s_[a-f0-9]{24,}:/i,'');
 const read=(v,unit)=>!Number.isFinite(v)?'待定':(Math.abs(v)<1e-8?0:Number(v.toPrecision(5)))+' '+unit;
 const voltage=v=>read(v,'V');
 const amps=v=>Math.abs(v)>=1e-8&&Math.abs(v)<.1?read(v*1000,'µA'):read(v,'mA');
 const watts=v=>Number.isFinite(v)&&Math.abs(v)<1e-6?'≈ 0 mW':Number.isFinite(v)&&Math.abs(v)<.1?read(v*1000,'µW'):read(v,'mW');
 function make(tag,attrs={},text,parent){
  const n=document.createElementNS(ns,tag);
  for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);
  if(text!=null)n.textContent=text;
  parent?.append(n);return n
 }
 function html(tag,text,parent,cls){
  const n=document.createElement(tag);if(cls)n.className=cls;
  if(text!=null)n.textContent=text;
  parent?.append(n);return n
 }
 const position=p=>[p.x,-p.y];
 const pinXY=(p,i)=>[p.pins[i][0],-p.pins[i][1]];
 const stateText=p=>states[p.dc.state]||(p.dc.stage?'理想输出':p.dc.missing?(p.dc.flow.length?'仅部分支路':'未计入'):p.dc.flow.length?'已计入':p.kind==='C'?'直流开路':'无工作点');
 const magnitude=p=>Math.max(0,...p.dc.flow.map(x=>Math.abs(x.mA)),Math.abs(p.dc.stage?.mA||0));
 const rank=p=>p.dc.level==='critical'||p.dc.level==='high'?100:p.dc.level==='review'?80:magnitude(p)>1e-7?65:p.dc.stage?60:p.dc.missing?30:p.dc.flow.length?10:0;
 function description(p,settings){
  const dc=p.dc,pieces=[p.ref];
  const flow=dc.flow;
  if(dc.stage&&settings.current)pieces.push('输出 '+amps(dc.stage.mA));
  else if(flow.length===1&&settings.current)pieces.push(amps(flow[0].mA));
  else if(flow.length>1&&settings.current)pieces.push(flow.length+' 支路');
  if(settings.power&&dc.loss!=null)pieces.push(watts(dc.loss));
  if(settings.state){
   if(dc.state)pieces.push(states[dc.state]||dc.state);
   else if(dc.missing)pieces.push(dc.flow.length?'部分':'未计入');
   if(dc.level==='high'||dc.level==='critical')pieces.push('异常');
   else if(dc.level==='review')pieces.push('复核');
  }
  return pieces.length>1?pieces.join(' · '):''
 }
 function annotations(svg,result,pick){
  const data=result.drawing,byId=new Map(data.parts.map(p=>[p.id,p]));
  const settings={voltage:true,current:true,power:true,state:true};
  let visible=data,selected={},disposed=false,frame=0;
  const schedule=()=>{if(!frame&&!disposed)frame=requestAnimationFrame(()=>{frame=0;paint()})};
  const ro=new ResizeObserver(schedule);ro.observe(svg);
  const mo=new MutationObserver(schedule);mo.observe(svg,{attributes:true,attributeFilter:['viewBox']});
  function clear(){svg.querySelector('[data-dc-overlay]')?.remove()}
  function paint(){
   clear();if(disposed||!svg.isConnected)return;
   const ctm=svg.getScreenCTM(),client=svg.getBoundingClientRect();
   if(!ctm||ctm.a<=0||client.width<10||client.height<10)return;
   const scale=ctm.a,unit=1/scale;
   const left=(client.left-ctm.e)*unit,top=(client.top-ctm.f)*unit;
   const badNets=new Set(result.rails.filter(r=>result.alerts.some(a=>!a.id&&['critical','high'].includes(a.severity)&&(a.ref===r.net||a.ref.endsWith(' '+r.net)))).map(r=>r.net));
   const layer=make('g',{'data-dc-overlay':data.stamp,'pointer-events':'none'},null,svg);
   const markers=make('g',{},null,layer);
   const labels=make('g',{},null,layer);
   const screen=([x,y])=>[(x-left)*scale,(y-top)*scale];
   const view=([x,y])=>x>=-5&&x<=client.width+5&&y>=-5&&y<=client.height+5;
   const shown=(visible.parts||[]).map(p=>byId.get(p.id)).filter(Boolean);
   const obstacles=shown.map(p=>screen(position(p))).filter(view).map(([x,y])=>[x-15,y-11,x+15,y+11]);
   const collision=(r,t)=>r[0]<t[2]+3&&r[2]+3>t[0]&&r[1]<t[3]+3&&r[3]+3>t[1];
   const byNet=new Map();
   function offer(n,pt,priority){
    if(!Number.isFinite(result.volts[n])||!view(screen(pt)))return;
    const old=byNet.get(n);
    if(!old||old.priority<priority)byNet.set(n,{pt,priority})
   }
   const links=visible.wires||[];
   for(const w of links){
    const [x,y]=w.a,[a,b]=w.b;
    offer(w.net,[(x+a)/2,-(y+b)/2],Math.hypot(x-a,y-b));
    if(w.net===selected.net){
     make('line',{x1:x,y1:-y,x2:a,y2:-b,stroke:colors.voltage,'stroke-width':4*unit,'stroke-linecap':'round',opacity:.8},null,markers)
    }
   }
   for(const p of shown)p.nets.forEach((n,i)=>offer(n,pinXY(p,i),p.id===selected.id?100000:0));
   const occupied=[];
   function badge(pt,text,tone,kind,key,force=false){
    const [x,y]=screen(pt);
    if(!text||!view([x,y])||occupied.length>180)return;
    const width=Math.min(client.width-10,Math.max(50,Array.from(text).reduce((a,b)=>a+(/[\u3000-\uffff]/.test(b)?12:7),16)));
    const height=22;
    const offsets=kind==='net'?[[9,-29],[9,8],[-width-9,-29],[-width-9,9],[-width/2,-34],[-width/2,14]]:
       [[-width/2,26],[-width/2,-51],[21,-11],[-width-21,-11],[-width/2,46],[-width/2,-73]];
    let best,score=Infinity;
    for(const [dx,dy] of offsets){
     const l=Math.max(4,Math.min(client.width-width-4,x+dx)),t=Math.max(4,Math.min(client.height-height-4,y+dy));
     const rect=[l,t,l+width,t+height];
     const cost=occupied.filter(z=>collision(rect,z)).length*1000+obstacles.filter(z=>collision(rect,z)).length*12+Math.abs(l-x-dx)+Math.abs(t-y-dy);
     if(cost<score){best=rect;score=cost}if(!score)break
    }
    if(score>=1000||score>=24&&!force)return;
    occupied.push(best);
    const [l,t]=best;
    const keyName=kind==='net'?'data-dc-net':'data-dc-id';
    const g=make('g',{transform:'translate('+(left+l*unit)+' '+(top+t*unit)+') scale('+unit+')',[keyName]:key,
       role:'button',tabindex:0,'aria-label':(kind==='net'?key+' ':'')+text,'pointer-events':'all',cursor:'pointer'},null,labels);
    const c=colors[tone]||colors.current;
    make('path',{d:'M '+(x-l)+' '+(y-t)+' L '+Math.max(2,Math.min(width-2,x-l))+' '+Math.max(0,Math.min(height,y-t)),stroke:c,opacity:.8,'stroke-width':1.2,'pointer-events':'none'},null,g);
    make('circle',{cx:x-l,cy:y-t,r:2.8,fill:c,'pointer-events':'none'},null,g);
    make('rect',{width,height,rx:5,stroke:c,'stroke-width':1,fill:'#102631'},null,g);
    const txt=make('text',{x:width/2,y:15,'font-size':12,'font-family':'Segoe UI,Microsoft YaHei,sans-serif','font-weight':600,'text-anchor':'middle'},text,g);
    txt.style.fill=c;
    if(txt.getComputedTextLength()>width-10){txt.setAttribute('textLength',width-10);txt.setAttribute('lengthAdjust','spacingAndGlyphs')}
    make('title',{},kind==='net'?key+' · '+text:text,g);
    const clicked=e=>{e.stopPropagation();pick(kind,key)};
    g.addEventListener('click',clicked);
    g.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();clicked(e)}})
   }
   const priority=[...shown].sort((a,b)=>Number(b.id===selected.id)-Number(a.id===selected.id)||rank(b)-rank(a)||magnitude(b)-magnitude(a));
   for(const p of priority){
    const [x,y]=position(p);if(!view(screen([x,y])))continue;
    const dc=p.dc,chosen=p.id===selected.id,problem=dc.level==='critical'||dc.level==='high';
    if(chosen||settings.state&&(problem||dc.level==='review'||dc.missing)){
     const color=problem?colors.high:chosen?colors.focus:dc.missing?colors.unknown:colors.review;
     make('circle',{cx:x,cy:y,r:Math.max(10*unit,Math.min(23*unit,17)),fill:color,'fill-opacity':.11,stroke:color,'stroke-width':1.7*unit,'stroke-dasharray':dc.missing?4*unit+' '+3*unit:'none','data-dc-ring':p.id},null,markers)
    }
    if(settings.current)for(const f of dc.flow){
     if(!f.arrow)continue;
     const [i,j]=f.arrow;
     if(!p.pins[i]||!p.pins[j])continue;
     const [a,b]=pinXY(p,i),[u,v]=pinXY(p,j);
     const two=p.pins.length===2;
     const dx=(two?u:x)-a,dy=(two?v:y)-b,len=Math.hypot(dx,dy);
     if(len*scale<18)continue;
     const dist=two?len*.27:Math.min(len*.22,9*unit);
     const t=make('g',{transform:'translate('+(a+dx*dist/len)+' '+(b+dy*dist/len)+') rotate('+Math.atan2(dy,dx)*180/Math.PI+') scale('+unit+')','data-dc-direction':p.id,'data-from-net':f.start,'data-to-net':f.end},null,markers);
     make('path',{d:'M -6 -4 L 5 0 -6 4 Z',fill:colors.current,stroke:'#112a2e','stroke-width':1},null,t)
    }
   }
   const addPart=p=>{
    const tone=['critical','high','review'].includes(p.dc.level)?p.dc.level:p.dc.missing?'unknown':settings.current?'current':'power';
    badge(position(p),description(p,settings),tone,'id',p.id,p.id===selected.id)
   };
   if(selected.id&&priority[0]?.id===selected.id)addPart(priority[0]);
   if(settings.voltage){
    const entries=[...byNet].sort(([a,x],[b,y])=>Number(b===selected.net)-Number(a===selected.net)||y.priority-x.priority);
    for(const [n,{pt}] of entries){
     const title=n===result.scenario.ground?short(n)+' · 0 V':voltage(result.volts[n]);
     badge(pt,(badNets.has(n)?(result.alerts.some(a=>a.code==='supply_sink'&&a.net===n)?'反灌 · ':'风险 · '):'')+title,badNets.has(n)?'high':'voltage','net',n,n===selected.net||badNets.has(n))
    }
   }
   for(const p of priority)if(p.id!==selected.id&&rank(p)>0&&(magnitude(p)>1e-7||p.dc.level||p.dc.state||p.dc.missing||p.dc.stage||shown.length<14))addPart(p)
  }
  const click=e=>{
   const group=e.target.closest('[data-instance-id]'),wire=e.target.closest('[data-meter-net]');
   if(!group&&!wire)return;
   if(e.altKey||svg.hasAttribute('data-dc-readonly')){
    e.preventDefault();e.stopImmediatePropagation();pick(group?'id':'net',group?.dataset.instanceId||wire?.dataset.meterNet)
   }
  };
  svg.addEventListener('click',click,true);
  return {settings,update(g,choice={}){visible=g;selected=choice;schedule()},schedule,
   dispose(){disposed=true;cancelAnimationFrame(frame);mo.disconnect();ro.disconnect();svg.removeEventListener('click',click,true);clear()}}
 }


 function inspect(panel,result,choice,focus){
  panel.replaceChildren();
  const data=result.drawing,net=choice.net;
  const card=(heading,body,cls='')=>{
   const row=html('div',null,panel,'dcFact '+cls);html('small',heading,row);html('div',body,row);return row
  };
  if(net!=null){
   html('h3',short(net),panel);card('节点电压',voltage(result.volts[net])+'　相对 '+result.scenario.ground);
   if(net!==short(net))card('原始网络',net);
   const rail=result.rails.find(a=>a.net===net);
   if(rail)card('边界源 · 已计入',amps(rail.mA)+' / '+watts(rail.mW));
   if(rail?.series_ohm)card('外部信号','开路 '+voltage(rail.open_V)+'　源内阻 '+rail.series_ohm+' Ω　损耗 '+watts(rail.series_mW));
   for(const a of result.alerts.filter(a=>!a.id&&(a.ref===net||a.ref.endsWith(' '+net))))card('电源提示',a.reason,a.severity);
   const rows=result.flows.filter(f=>f.a===net||f.b===net);
   html('h4','相连的已求解支路 · '+rows.length,panel);
   for(const f of rows){
    const i=f.a===net?f.mA:-f.mA;
    const title=f.ref+'　'+(Math.abs(i)<1e-8?'近零':i>0?'流出':'流入')+' '+amps(Math.abs(i));
    const b=html('button',title,panel,'dcJump');b.onclick=()=>focus('id',f.id)
   }
   if(!rows.length)card('提示','没有可分配的支路电流。');
   return
  }
  const p=data.parts.find(x=>x.id===choice.id);
  if(!p){html('h3','选择元件或导线',panel);card('读图提示','点击标注查看引脚电压、功耗和依据。放大密集区域可看到更多读数。');return}
  const r=result.applied.find(x=>x.id===p.id),dc=p.dc;
  html('h3',p.ref+' · '+(p.model_label||p.value||r.function),panel);
  const intent=result.purposes?.find(x=>x.id===p.id);
  if(intent){
   card((intent.source==='user'?'指定用途':'推测用途')+' · '+intent.title,(intent.expect!=='auto'?'本次预期'+intent.goal+'。':'')+intent.reason+(intent.fix?' '+intent.fix:''),intent.status==='mismatch'?'high':intent.status==='review'?'review':'');
   card('识别依据',intent.evidence.join(' '));
   const measurement=intent.values;
   if(measurement?.formula)card('反馈关系',measurement.formula+'，Vin = '+voltage(measurement.input_V)+'，V+ = '+voltage(measurement.reference_V));
   if(measurement?.chain_ideal_V!=null)card('两级对照','第一级输入 '+voltage(measurement.follower_input_V)+'，假设跟随增益为 1。两级偏差只作对照。');
   if(measurement?.tolerance_V!=null)card('本次容差',voltage(measurement.tolerance_V)+'（取 1 mV 与理想值绝对值的 1% 中较大者）');
  }
  card(dc.group_name,stateText(p)+(dc.loss==null?'':'　'+watts(dc.loss)));
  for(const w of dc.alerts.filter(w=>!intent||!w.code?.startsWith('purpose_')))card(({high:'不满足',critical:'超限',review:'复核',unknown:'依据不足',info:'提示'})[w.severity]||'提示',w.reason+(w.fix?' '+w.fix:''),w.severity);
  if(dc.missing)card(dc.flow.length?'其余支路未计入':'未计入',dc.missing.reason,'unknown');
  const protection=result.arrays?.find(a=>a.id===p.id);
  if(protection)for(const j of protection.junctions){
   const title=j.key+'　'+short(j.a)+' → '+short(j.k);
   card(title,j.mA==null?'直流参考未知':(j.state==='forward'?'导通　':'截止　')+voltage(j.VAK_V)+'　'+amps(j.mA),j.mA==null?'unknown':'')
  }
  if(dc.stage)card('稳压输出 · 已计入',voltage(dc.stage.volts)+'　'+amps(dc.stage.mA)+'　'+watts(dc.stage.mW));
  for(const f of dc.flow){
   card((states[f.label]||f.label||'支路')+'　'+short(f.start)+' → '+short(f.end),amps(f.mA)+'　'+watts(f.mW));
   if(r.kind==='R'&&r.value>0){
    const dv=result.volts[f.start]-result.volts[f.end];
    card('欧姆定律与耗散','I = '+voltage(dv)+' ÷ '+read(r.value,'Ω')+' = '+amps(f.mA)+'　P = ΔV × I = '+watts(f.mW))
   }
  }
  if(['Q','PNP'].includes(r.kind)&&dc.state){
   const p=r.params;
   card('工作区依据','β = '+p.beta+'，VBE = '+voltage(p.vbe)+'，VCE(sat) = '+voltage(p.sat)+'。'+(dc.state==='active'?'放大区按 IC = β × IB 计算。':dc.state==='sat'?'饱和区由外围限制集电极电流。':'请核对基极偏置。'))
  }
  if(r.source)card('采用依据',r.source);
  if(r.edited?.length)card('场景改值',r.edited.map(k=>k+' = '+r.params[k]).join('，'));
  if(r.current_evidence)card('手册工况',r.current_evidence.condition);
  if(dc.stage?.margin_mA!=null)card('电流余量 · 已计入',amps(dc.stage.margin_mA),dc.stage.margin_mA<0?'high':'');
  if(dc.stage?.notes?.length)card('供电条件',dc.stage.notes.join('。'));
  const link=r.current_evidence?.url||r.datasheet||dc.alerts.find(a=>a.source)?.source;
  if(/^https:\/\/[a-z0-9.-]+\//i.test(link||'')){const a=html('a','打开手册 ↗',panel);a.href=link;a.target='_blank';a.rel='noopener noreferrer'}
  html('h4','引脚电压 · '+result.scenario.ground+' 为参考',panel);
  p.nets.forEach((n,i)=>{
   const b=html('button',null,panel,'dcJump');
   html('span',[p.pin_numbers?.[i],p.pin_roles?.[i],short(n)].filter(Boolean).join(' · '),b);
   html('b',voltage(result.volts[n]),b);b.title=n;b.onclick=()=>focus('net',n)
  })
 }
 function mount(host,result,edit){
  const data=result.drawing;
  if(!data?.parts.length){html('p','缺少可定位的原图坐标，仍可查看下方表格。',host);return}
  const groups=new Map(),pages=new Map(),parts=new Map(data.parts.map(p=>[p.id,p]));
  for(const p of data.parts){
   const k=pageKey(p);
   if(!pages.has(k))pages.set(k,{title:data.editorPageNames[p.pageId]||'图纸 '+(pages.size+1),parts:[],wires:[]});
   pages.get(k).parts.push(p);
   if(!groups.has(p.dc.group))groups.set(p.dc.group,p.dc.group_name)
  }
  for(const w of data.wires)pages.get(pageKey(w))?.wires.push(w);
  host.classList.add('dcDrawing');
  const tools=html('div',null,host,'dcTools');
  const button=(title,fn,parent=tools)=>{const b=html('button',title,parent);b.type='button';b.onclick=fn;return b};
  const selector=(label,records)=>{
   const node=html('select',null,tools);node.setAttribute('aria-label',label);
   for(const [k,v] of records)node.add(new Option(v,k));return node
  };
  const page=selector('静态图纸',[...pages].map(([k,v])=>[k,v.title]));
  const group=selector('静态功能区',[['','整页'],...groups]);
  const refs=new Map();for(const p of data.parts)refs.set(p.ref,(refs.get(p.ref)||0)+1);
  const locator=selector('定位静态元件',[['','定位位号…'],...data.parts.map(p=>[p.id,p.ref+(refs.get(p.ref)>1?'（脚 '+p.pin_numbers.join('/')+'）':'')+' · '+p.dc.group_name+' · '+(p.value||'')])]);
  const filters=html('div',null,host,'dcLayers');
  const body=html('div',null,host,'dcCanvas');
  const canvas=html('div',null,body,'dcViewport');
  const svg=make('svg',{'data-dc-readonly':'',tabindex:0},null,canvas);
  const panel=html('div',null,body,'dcInspector');
  const foot=html('small','蓝色为节点电压，箭头指向常规电流方向。未计入和未求解项不可视为零。滚轮缩放，按住拖动。',host,'dcFoot');
  if(data.unplaced.length)foot.textContent+='　'+data.unplaced.length+' 个实例缺少有效坐标。';
  let visible=null,choice={},initial,drag=null;
  const view=annotations(svg,result,choose);
  const bounds=()=>{const b=svg.viewBox.baseVal;return [b.x,b.y,b.width,b.height]};
  const setBox=b=>svg.setAttribute('viewBox',b.join(' '));
  function fit(list){
   if(!list.length)return;
   const pts=list.flatMap(p=>[position(p),...p.pins.map((_,i)=>pinXY(p,i))]);
   const xs=pts.map(a=>a[0]),ys=pts.map(a=>a[1]),l=Math.min(...xs),t=Math.min(...ys),r=Math.max(...xs),b=Math.max(...ys);
   const pad=Math.max(44,Math.max(r-l,b-t)*.10);
   const width=Math.max(280,r-l+pad*2),height=Math.max(180,b-t+pad*2);
   setBox([(l+r-width)/2,(b+t-height)/2,width,height])
  }
  function draw(){
   const pg=pages.get(page.value);
   visible={...data,parts:pg.parts,wires:pg.wires,sheet:pg.title};
   if(pages.size>1)visible.editorDrawing=null;
   const drawn=rcRenderSheet(svg,visible,{select:n=>choose('net',n)});
   initial=drawn.box;
   svg.style.background=drawn.paper;
   svg.querySelectorAll('[data-instance-id]').forEach(el=>{el.style.cursor='pointer'});
   view.update(visible,choice)
  }
  function choose(kind,key,zoom=false){
   choice={[kind]:key};
   if(kind==='id'){
    const p=parts.get(key);if(!p)return;
    if(page.value!==pageKey(p)){page.value=pageKey(p);draw();zoom=true}
    locator.value=key;
    if(zoom)fit([p])
   }else locator.value='';
   view.update(visible,choice);
   inspect(panel,result,choice,(t,id)=>choose(t,id,true));
   if(kind==='id'&&edit)button('查看或修改场景参数',async()=>{if(document.fullscreenElement===host)await document.exitFullscreen();edit(key)},panel).className='dcEdit';
   panel.scrollTop=0
  }
  page.onchange=()=>{choice={};group.value='';locator.value='';draw();inspect(panel,result,choice,choose)};
  group.onchange=()=>{
   const list=data.parts.filter(p=>p.dc.group===group.value);
   if(!list.length){setBox(initial);return}
   const p=list.sort((a,b)=>rank(b)-rank(a))[0];
   choose('id',p.id);fit(list.filter(x=>pageKey(x)===page.value))
  };
  locator.onchange=()=>{if(locator.value){group.value='';choose('id',locator.value,true)}};
  function zoom(f,x=.5,y=.5){
   const [a,b,w,h]=bounds();if(w*f<32||w*f>1e5)return;
   setBox([a+w*x*(1-f),b+h*y*(1-f),w*f,h*f])
  }
  button('−',()=>zoom(1.25)).setAttribute('aria-label','缩小静态原理图');
  button('＋',()=>zoom(.8)).setAttribute('aria-label','放大静态原理图');
  button('适合页面',()=>{group.value='';setBox(initial)});
  button('全屏',async function(){if(document.fullscreenElement===host)await document.exitFullscreen();else await host.requestFullscreen()});
  for(const [k,title] of Object.entries({voltage:'电压',current:'电流与方向',power:'功耗',state:'状态与异常'})){
   const w=html('label',null,filters),input=html('input',null,w);input.type='checkbox';input.checked=true;input.dataset.dcLayer=k;
   w.append(document.createTextNode(title));input.onchange=()=>{view.settings[k]=input.checked;view.schedule()}
  }
  const issues=data.parts.filter(p=>['high','critical','review'].includes(p.dc.level));let cursor=0;
  if(issues.length)button('定位提示 · '+issues.length,()=>choose('id',issues[cursor++%issues.length].id,true),filters);
  svg.addEventListener('wheel',e=>{
   const pt=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
   const [a,b,w,h]=bounds();zoom(e.deltaY>0?1.2:1/1.2,(pt.x-a)/w,(pt.y-b)/h);e.preventDefault()
  },{passive:false});
  svg.addEventListener('pointerdown',e=>{
   if(e.target.closest('[data-dc-id],[data-dc-net]')||e.button!==0)return;
   drag={x:e.clientX,y:e.clientY,b:bounds(),scale:svg.getScreenCTM().a}
  });
  svg.addEventListener('pointermove',e=>{
   if(!drag||!(e.buttons&1))return;
   const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
   if(Math.hypot(dx,dy)<4)return;
   svg.setPointerCapture(e.pointerId);
   const [x,y,w,h]=drag.b;setBox([x-dx/drag.scale,y-dy/drag.scale,w,h])
  });
  for(const k of ['pointerup','pointercancel','lostpointercapture'])svg.addEventListener(k,()=>drag=null);
  const chosenRoles=new Set((result.purposes||[]).filter(x=>x.source==='user'||x.expect!=='auto').map(x=>x.id));
  const ordering=p=>rank(p)>=100?100:chosenRoles.has(p.id)?95:rank(p);
  const first=[...data.parts].sort((a,b)=>ordering(b)-ordering(a)||Number(chosenRoles.has(b.id))-Number(chosenRoles.has(a.id))||magnitude(b)-magnitude(a))[0];
  page.value=pageKey(first);draw();choose('id',first.id);
  if(!data.demo&&visible.parts.length>18){
   group.value=first.dc.group;
   fit(visible.parts.filter(p=>p.dc.group===group.value))
  }
  return {dispose:view.dispose,locate:id=>choose('id',id,true)}
 }


 function home(svg,getGraph){
  let view=null,payload=null,owner=null,visible=null,choice={},version=0;
  const bar=html('div',null,null,'rcOverlayBar'),panel=html('div',null,null,'rcOverlayDetails');
  const sheet=svg.closest('.sheet');
  sheet.before(bar);sheet.after(panel);
  bar.style.cssText='display:none;align-items:center;gap:10px;flex-wrap:wrap;background:#123147;color:#e5fffb;padding:6px 10px;font:13px/1.5 system-ui';
  panel.style.cssText='display:none;max-height:168px;overflow:auto;padding:8px 12px;background:#f1faf8;color:#1c3942;font:13px/1.5 system-ui';
  const heading=html('strong','静态工作点',bar);
  const info=html('span','点击读数查看详情 · Alt + 点击元件或导线',bar);
  const hide=html('button','清除标注',bar);hide.type='button';
  const collapse=html('button','收起详情',bar);collapse.type='button';
  collapse.onclick=()=>panel.style.display='none';
  function clear(){
   version++;view?.dispose();view=null;payload=null;owner=null;choice={};visible=null;
   bar.style.display=panel.style.display='none';panel.replaceChildren()
  }
  hide.onclick=clear;
  function choose(kind,key){
   if(!payload)return;
   const p=kind==='id'&&getGraph()?.parts.find(x=>x.id===key);
   if(p&&!visible.parts.some(v=>v.id===key)){
    const picker=document.getElementById('editorSheetSelect');
    if(picker){picker.value=pageKey(p);picker.dispatchEvent(new Event('change'))}
   }
   choice={[kind]:key};view.update(visible,choice);
   inspect(panel,payload,choice,choose);panel.style.display='block';panel.scrollTop=0
  }
  function redraw(g){visible=g;if(view&&g.project===getGraph()?.project)view.update(g,choice)}
  async function apply(source,project,result){
   const g=getGraph(),d=result?.drawing;
   if(!g||g.project!==project||!d||d.demo||g.source_sha256!==d.source)return false;
   const ticket=++version;
   const res=await fetch('/design/static_plan',{method:'POST',headers:{'X-RC-Lab':'design','Content-Type':'application/json'},body:JSON.stringify({project})});
   const meta=await res.json();
   if(ticket!==version||getGraph()!==g||meta.revision!==d.revision||d.revision!==result.scenario.revision)return false;
   if(Array.from(document.querySelectorAll('#values input[data-part]')).some(el=>{
    const p=g.parts.find(x=>x.id===el.dataset.part);return p&&String((p.kind==='CONTACT'||p.model_label&&!['R','C'].includes(p.kind))?p.model_setting||'':p.value??'')!==el.value
   }))return false;
   clear();owner=source;payload=structuredClone(result);
   const page=document.getElementById('editorSheetSelect')?.value;
   visible=!page?g:{...g,parts:g.parts.filter(p=>pageKey(p)===page),wires:g.wires.filter(w=>pageKey(w)===page)};
   view=annotations(svg,payload,choose);view.update(visible);
   heading.textContent='静态场景 · '+d.stamp.slice(0,8);
   const overrides=result.applied.filter(r=>r.kind==='R'&&r.edited?.includes('ohm'));
   info.textContent=(result.complete?'已计算选区':'局部结果，负载或条件不完整')+(overrides.length?' · 场景电阻与原图分开显示，已修改 '+overrides.length+' 件':'')+' · Alt + 点击查看元件或导线';
   bar.style.display='flex';return true
  }
  return {apply,redraw,clear,invalidate(source){if(owner===source)clear();else version++}}
 }
 return {mount,home}
})();
