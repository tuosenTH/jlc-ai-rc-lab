"""Allowlisted per-SKU functional ngspice components; never interpolate unchecked user expressions."""
import math,re

def num(value,default,lo,hi):
 if value is None or str(value).strip()=='':return default
 try:t=float(value)
 except (TypeError,ValueError):raise ValueError(f'元件数值应在 {lo:g}～{hi:g} 之间')
 if not math.isfinite(t) or not lo<=t<=hi:raise ValueError(f'元件数值应在 {lo:g}～{hi:g} 之间')
 return t

def emit(row,index,nodes,value,mode):
 k=row['implementation']; n=list(nodes)
 if len(n)!=len(row['pins']):raise ValueError('功能端口数量不符')
 if not all(isinstance(x,str) and re.fullmatch(r'[A-Za-z0-9_]+',x) for x in n):raise ValueError('内部节点不合法')
 if not isinstance(index,int) or index<0:raise ValueError('内部元件编号不合法')
 z='zs'+str(index); a=lambda w:w+z
 E=lambda t,name,*args:' '.join([t+a(name),*(str(x) for x in args)])
 lines=[]
 def resistor(p,q,r,name='r'):lines.append(E('R',name,p,q,r))
 def cap(p,q,c,name='c'):lines.append(E('C',name,p,q,c))
 def B(name,p,q,kind,expr): lines.append(E('B',name,p,q,kind+'='+expr))
 def v(p,q):return f'V({p},{q})'
 def hi(p,vdd,g):return f'({v(p,g)}>0.5*max(0,{v(vdd,g)}))'
 def out(p,ref,vdd,cond,name='out',enable=None,r=12):
  tgt=a('driver'+name);B(name,tgt,ref,'V',f'(({cond}) ? max(0,{v(vdd,ref)}) : 0)')
  if enable is None:resistor(tgt,p,r,'drv'+name)
  else:B('drv'+name,tgt,p,'I',f'{v(tgt,p)}*(({enable}) ? {1/r:g} : 1e-12)')
 def clamp(t,lo,high):return f'min(({high}),max(({lo}),({t})))'
 if k in ('and','nand','inv','trist'):
  if k in ('and','nand'):
   x,y,o,p,g=n;cond=f'({hi(x,p,g)} && {hi(y,p,g)})';out(o,g,p,(cond if k=='and' else '!'+cond))
  elif k=='inv':
   x,o,p,g=n;out(o,g,p,'!'+hi(x,p,g))
  else:
   x,en,o,p,g=n;out(o,g,p,hi(x,p,g),enable='!'+hi(en,p,g),r=20)
 elif k=='dff':
  x,clk,pr,cl,q,qb,p,g=n;m=a('master');s=a('slave')
  # Isolated capacitor memories and bias leak for a deterministic idle DC solution.
  for tgt,inp,phase,ss in [(m,x,'!'+hi(clk,p,g),'m'),(s,m,hi(clk,p,g),'s')]:
   cap(tgt,g,'1p',ss);resistor(tgt,g,'1T',ss)
   freset='!'+hi(cl,p,g);fset='!'+hi(pr,p,g)
   level=f'(({freset}) ? 0 : (({fset}) ? {v(p,g)} : (({hi(inp,p,g)}) ? {v(p,g)} : 0)))'
   enabled=f'(({phase}) || ({freset}) || ({fset}))'
   B('track'+ss,tgt,g,'I',f'({v(tgt,g)}-({level}))*(({enabled}) ? 0.05 : 0)')
  out(q,g,p,hi(s,p,g),'q');out(qb,g,p,'!'+hi(s,p,g),'qb')
 elif k=='ntc':
  x=num(value,25,-40,125);r=47000*math.exp(4050*(1/(273.15+x)-1/298.15));resistor(*n,f'{r:.12g}')
 elif k=='ldr':
  x=num(value,10,0,1e7);r=min(1e6,15000*(max(1e-12,x)/10)**(-.6));resistor(*n,f'{r:.12g}')
 elif k=='photod':
  x=num(value,50,0,50000)*1e-6;an,ka=n
  lines+= [E('D','body',an,ka,a('pdm')),f".model {a('pdm')} D(IS=2n N=1.6)"]
  lines.append(E('I','ph',ka,an,f'{x:.14g}'))
 elif k=='photot':
  x=num(value,50,0,50000)*1e-6;c,e=n
  B('pt',c,e,'I',f'({x:.12g}+1e-9)*tanh(max(0,{v(c,e)})/0.4)');resistor(c,e,'1T')
 elif k=='opto':
  ctr=num(value,1.3,1.3,2.6);an,ka,c,e=n;vled='V'+a('sns');j=a('led')
  lines+=[E('V','sns',an,j,0),E('D','led',j,ka,a('ledmod')),f".model {a('ledmod')} D(IS=3e-13 N=2 RS=1)"]
  B('cout',c,e,'I',f'{ctr:g}*max(0,I({vled}))*tanh(max(0,{v(c,e)})/0.08)');resistor(c,e,'1T')
 elif k=='level':
  x,y,d,pa,pb,g=n;cond=hi(d,pa,g)
  out(y,g,pb,hi(x,pa,g),'ab',cond,20);out(x,g,pa,hi(y,pb,g),'ba','!'+cond,20)
 elif k=='rs485':
  di,de,rn,ro,x,y,p,g=n;tx=hi(de,p,g);out(x,g,p,hi(di,p,g),'a',tx,40);out(y,g,p,'!'+hi(di,p,g),'b',tx,40)
  out(ro,g,p,f'{v(x,y)}>0.2','r','!'+hi(rn,p,g),20)
 elif k=='can':
  tx,rx,h,l,p,io,st,g=n;dom=f'(!{hi(tx,io,g)} && !{hi(st,io,g)})';vb=a('vb')
  B('bias',vb,g,'V','0.5*'+v(p,g))
  for t,sg,nn in ((h,1,'h'),(l,-1,'l')):
   d=a('drive'+nn);B('src'+nn,d,g,'V',f'(0.5+{sg}*0.30)*{v(p,g)}')
   resistor(t,vb,30000,'weak'+nn);B('act'+nn,d,t,'I',f'{v(d,t)}*(({dom}) ? 0.03333333 : 1e-12)')
  out(rx,g,io,f'{v(h,l)}<0.7','rx')
 elif k=='adc':
  i,r,c,g=n;B('code',c,g,'V',clamp(f'floor(4096*{v(i,g)}/max(1e-9,{v(r,g)}))',0,4095))
 elif k=='dac':
  c,p,o,g=n;b=a('dac');B('dac',b,g,'V',f'{v(p,g)}*'+clamp(f'floor({v(c,g)}+0.5)',0,4095)+'/4096');resistor(o,b,1)
 elif k in ('fuse','ptc'):
  p,q=n;c=a('contact');s=a('state');vs='V'+a('sense');lines.append(E('V','sense',p,c,0))
  if mode!='tran':
   resistor(c,q,.05 if k=='fuse' else 1.6)
  elif k=='fuse':
   cap(s,'0',1);resistor(s,'0','1T');isim=f'I({vs})';B('heat','0',s,'I',f'((abs({isim})>4) ? {isim}*{isim}/0.1103 : 0)+10000*max(0,1.8-V({s}))*min(1,max(0,100*(V({s})-1)))')
   B('f',c,q,'I',f'{v(c,q)}*(0.000000001+(1-tanh((V({s})-1)*16))*10)')
  else:
   cap(s,'0',1);resistor(s,'0',1);i=f'I({vs})'
   # Bounded heating term avoids runaway, thermal hold contribution captures hot/cold hysteresis.
   B('thermal','0',s,'I',f'min(20,abs({i}*{v(c,q)})/0.10)')
   B('poly',c,q,'I',f'{v(c,q)}/(1.6+1000*(0.5+0.5*tanh((V({s})-1)*6)))')
 elif k=='mov':
  p,q=n;expo=math.log(50000)/math.log(395/240);vv=v(p,q)
  B('clamp',p,q,'I',f'0.001*sgn({vv})*pow(min(abs({vv})/240,10),{expo:.13g})');cap(p,q,'800p')
 elif k=='esd':
  p,q=n;t=v(p,q);B('esd',p,q,'I',f'({t}/1e10)+sgn({t})*max(0,abs({t})-5.8)/0.84');cap(p,q,'12p')
 elif k=='tvs':
  an,ka=n;vv=v(ka,an);B('tvs',ka,an,'I',f'max(0,{vv}-6.4)/0.04287902');lines+= [E('D','j',an,ka,a('tvd')),f".model {a('tvd')} D(IS=1e-12 N=1.2 RS=0.02)"]
 elif k=='speaker':resistor(*n,8)
 elif k=='motor':
  ll=num(value,.001,1e-8,10);p,q=n;mid=a('mid');resistor(p,mid,f'{3/.085:.12g}');lines.append(E('L','coil',mid,q,f'{ll:.12g}'))
 elif k=='crd':
  p,q=n;vv=v(p,q);B('reg',p,q,'I',f'0.001*tanh(max(0,{vv})/1.547)');lines+=[E('D','rev',q,p,a('crdd')),f".model {a('crdd')} D(IS=1e-12 N=1.4)"]
 elif k=='loadr':resistor(*n,1)
 elif k=='lm334':
  vp,r,vm=n;middle=a('i');sense='V'+a('s');vs=v(vp,vm)
  # Deliver the sense current THROUGH the external set resistor, preserving supply KCL.
  B('set',middle,vm,'V',f'0.064*{clamp(vs,0,1)}')
  lines.append(E('V','s',middle,r,0))
  B('supply',vp,vm,'I',f'1.0578125*max(0,I({sense}))')
  # The supply current not leaving through the set pin returns to MINUS.
 elif k=='terminal':
  # An unconnected connector does not source/sink current; compiler retains only the external nodes.
  pass
 else:raise ValueError('未注册的系统元件')
 return lines


