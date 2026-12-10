"""Fixed topologies for 30 sourced parts; no uploaded deck or identifier is executed."""
import math,re
def _num(text,fallback,unit=''):
 if text is None:return fallback
 if isinstance(text,bool):raise ValueError('参数必须是数值')
 t=str(text).strip().replace('µ','u').replace('μ','u').replace('Ω','')
 if unit and t.lower().endswith(unit):t=t[:-len(unit)]
 m=re.fullmatch(r'([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?)(meg|[pnumkKMG]?)',t)
 if not m:raise ValueError('数值格式错误，示例：1k、2.2u、50')
 v=float(m[1])*{'':1,'p':1e-12,'n':1e-9,'u':1e-6,'m':1e-3,'k':1e3,'K':1e3,'M':1e6,'meg':1e6,'G':1e9}[m[2]]
 if not math.isfinite(v):raise ValueError('数值必须有限')
 return v
def emit(row,index,nodes,value,mode):
 if not isinstance(index,int) or index<1 or index>100000:raise ValueError('元件序号无效')
 n=list(nodes)
 if len(n)!=len(row['pins']) or not all(isinstance(t,str) and re.fullmatch('[A-Za-z0-9_]+',t) for t in n):raise ValueError('模型引脚或节点无效')
 x=row['implementation']; p=row['params']; v=str(value if value is not None else row['value'])
 h='zpa'+str(index)+'x';mid=h+'int';mdl=h+'mod'
 def elem(k,tag,*args):return k+h+tag+' '+' '.join(str(a) for a in args)
 def val(default,lo,hi,unit=''):
  y=_num(v,default,unit)
  if not lo<=y<=hi:raise ValueError(row['mpn']+' 参数超出模型范围')
  return y
 if x in ('r','c'):
  return [elem(x.upper(),'v',*n,val(1,1e-18,1e15,'f' if x=='c' else ''))]
 if x=='pot':
  # Keep both ends finite at exact 0%/100%; 1 micro-ohm floor prevents singular short.
  a,w,b=n;f=val(50,0,100)/100;return [elem('R','a',a,w,max(1e-6,p['r']*f)),elem('R','b',w,b,max(1e-6,p['r']*(1-f)))]
 if x=='array':
  r=val(p['r'],1e-9,1e12)
  return [elem('R',str(k),n[k],n[k+4],r) for k in range(4)]
 if x=='varcap':
  return [elem('C','v',*n,val(18,p['lo'],p['hi'])*1e-12)]
 if x=='cap':
  c=val(p['c'],1e-15,1,'f')
  return ([elem('R','s',n[0],mid,p['r']),elem('C','c',mid,n[1],c)] if p.get('r') else [elem('C','c',*n,c)])
 if x=='ind':
  rvs='V'+h+'i';q=h+'q';u=h+'u'
  # V_L = L_d(i) di/dt. The reference inductor generates L0 di/dt and a
  # series controlled source applies only the measured incremental correction.
  corr=f'-min(.3,max(0,(abs(i({rvs}))-.47)*10))*v({u},{q})'
  return [elem('R','s',n[0],mid,p['r']),f'{rvs} {mid} {u} 0',elem('L','l',u,q,val(p['l'],1e-12,100,'h')),elem('B','sat',q,n[1],'V={'+corr+'}')]
 if x=='coupled':
  # No artificial conductive link across independent windings.
  a,b,c,d=n
  lp='L'+h+'p';ls='L'+h+'s'
  return [elem('R','p',a,h+'a',p['r']),elem('R','s',c,h+'b',p['r']),f'{lp} {h}a {b} {p["l"]:.12g}',f'{ls} {h}b {d} {p["l"]:.12g}',elem('K','couple',lp,ls,p['k'])]
 if x=='bead':
  # |Z(L || R)| at f is z (neglect DCR): choose equal R and XL.
  rr=(p['z']-p['r']/math.sqrt(2))*math.sqrt(2); l=rr/(2*math.pi*p['f'])
  return [elem('R','dc',n[0],mid,p['r']),elem('R','loss',mid,n[1],rr),elem('L','mag',mid,n[1],l)]
 if x in ('diode','zener','tvs'):
  a,k=n
  if x=='diode':
   nfac=p['n'];i=p['i'];rs=p['rs'];is0=i/math.expm1((p['vf']-rs*i)/(nfac*.0258649))
   z=f'is={is0:.13g} n={nfac} rs={rs} tt={p.get("tt",0)}'+(f' bv={p["bv"]} ibv=1e-4' if 'bv'in p else '')
   return [elem('D','d',a,k,mdl),f'.model {mdl} D({z})']
  if x=='zener':
   return [elem('D','d',a,k,mdl),f'.model {mdl} D(is=1e-12 n=1.5 bv={p["bv"]} ibv={p["ibv"]} rs=0.05)']
  rr=(p['vc']-p['bv'])/p['ipp']
  return [elem('D','fw',a,k,mdl),f'.model {mdl} D(is=1e-12 n=1.5 rs=.01)',elem('B','rev',k,a,f'I={{max(v({k},{a})-{p["bv"]},0)/{rr:.12g}}}')]
 if x in ('npn','pnp','darlington','digital'):
  c,b,e=n;t='PNP' if x=='pnp' else 'NPN'
  model=f'.model {mdl} {t}(is={p.get("is",1e-14)} bf={p["bf"]} br={p.get("br",4)} vaf={p.get("vaf",90)} rb={p.get("rb",8)} rc={p.get("rc",.05)} tf={p.get("tf",.6e-9)} tr={p.get("tr",100e-9)})'
  if x=='darlington':
   return [elem('Q','in',c,b,mid,mdl),elem('Q','out',c,mid,e,mdl),elem('R','b1',b,mid,8000),elem('R','b2',mid,e,120),model]
  if x=='digital':
   return [elem('Q','q',c,mid,e,mdl),elem('R','in',b,mid,p['r1']),elem('R','be',mid,e,p['r2']),model]
  return [elem('Q','q',c,b,e,mdl),model]
 if x in ('mosn','mosp'):
  d,g,s=n;vt=p['vt']*(1 if x=='mosn' else -1);kp=1/(p['r']*(p['vr']-p['vt']))
  model=f'.model {mdl} {"NMOS" if x=="mosn" else "PMOS"} (level=1 vto={vt:.8g} kp={kp:.8g} lambda=.002 is=1e-12)'
  return [elem('M','fet',d,g,s,s,mdl,'W=10u L=10u'),model,elem('C','gs',g,s,(p['ci']-p['cr'])*1e-12),elem('C','gd',g,d,p['cr']*1e-12),elem('C','ds',d,s,(p['co']-p['cr'])*1e-12)]
 if x=='jfet':
  d,g,s=n
  return [elem('J','fet',d,g,s,mdl),f'.model {mdl} NJF(vto={p["vto"]} beta={p["idss"]/p["vto"]**2:.8g} lambda=.0002 is=1e-14)']
 if x=='igbt':
  c,g,e=n
  # Smooth gate transition, positive conduction only; convergence-friendly gate leakage.
  on=f'(0.5+0.5*tanh((v({g},{e})-{p["vt"]})/.4))'
  return [elem('B','ce',c,e,f'I={{v({c},{e})*1e-10+{on}*max(v({c},{e})-{p["drop"]},0)/{p["ron"]}}}'),elem('R','ge',g,e,1e10)]
 raise ValueError('未注册模型 '+str(x))

