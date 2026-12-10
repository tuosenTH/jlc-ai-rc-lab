"""Curated, code-owned analog simulation primitives. No cards from imported projects."""
import math,re
def emit(row,index,nodes,value,mode):
 if not isinstance(index,int) or index<0 or any(not re.fullmatch(r'(?:0|[A-Za-z][A-Za-z0-9_]{0,90})',str(x)) for x in nodes):raise ValueError('仿真内部引脚非法')
 name='a'+str(index)+'_'+row['sku'];roles=[p['role'].lower() for p in row['pins']]
 if len(nodes)!=len(roles):raise ValueError('元件引脚个数不匹配')
 t=row['implementation'];pr=row['params'];libs=[];lines=['.subckt '+name+' '+' '.join(roles)]
 def add(*cards):lines.extend(cards)
 def sw(key,a,b,ctrl,r=1,vt=.5,h=.001):
  add(f'S{key} {a} {b} {ctrl} 0 sm{key}',f'.model sm{key} SW(Ron={r:g} Roff=1e12 Vt={vt:g} Vh={h:g})')
 # Each physical pin gets a numerical leakage path, incl explicitly unused pads.
 # These 10^14-ohm paths are included in all accuracy/scope statements.
 for i,p in enumerate(roles,1):add(f'Rleak{i} {p} 0 1e14')
 if t=='op':
  for a in 'abcd':
   if 'o'+a not in roles:continue
   # gm=2π C fT. 100 dB DC gain; RC implements dominant pole. Anti-windup never loads I/O.
   cv=1e-9;gm=2*math.pi*cv*pr['gbw'];imax=cv*pr['sr'];ro=1e5/gm;head=pr['head']
   add(f'Bgm{a} vn d{a} I={imax:.12g}*tanh(({gm:.12g}/{imax:.12g})*v(p{a},n{a}))',
       f'Rdom{a} d{a} vn {ro:.12g}',f'Cdom{a} d{a} vn 1n',
       f'Bdrv{a} buf{a} vn V=max(0.015,min(v(d{a},vn),max(0.015,v(vp,vn)-{head:g})))',
       f'Btrack{a} vn d{a} I=(v(buf{a},vn)-v(d{a},vn))*{gm:.12g}',f'Rout{a} buf{a} o{a} 12')
 elif t in ('oc','cmp'):
  for a in 'ab':
   if 'o'+a not in roles:continue
   if t=='oc':
    add(f'Boc{a} o{a} vn I=v(o{a},vn)*(1e-12+0.05*(0.5-0.5*tanh(v(p{a},n{a})/0.0002)))')
   else:
    add(f'Ecd{a} cd{a} 0 p{a} n{a} 1',f'Bcn{a} cn{a} 0 V=-v(cd{a})')
    sw(a,'vp','o'+a,'cd'+a,5,0,pr['hys']/2);sw('lo'+a,'o'+a,'vn','cn'+a,5,0,pr['hys']/2)
 elif t=='shunt':
  add('Bsh k a I=max(0,min(0.12,5*(v(ref,a)-2.495)))*max(0,min(1,v(k,a)/0.15))','Rin ref a 2e7')
 elif t=='ref':
  add('Bref refi gnd V=min(2.5,max(0,v(vin,gnd)-0.2))','Rout refi out 0.5')
 elif t in ('button','slide'):
  try:v=float(value)
  except (TypeError,ValueError):v=0
  if v not in (0,1,2) or (t=='slide' and v==2):raise ValueError('开关值应为 0 或 1，按键可用 2 测试抖动')
  if t=='button':
   add('RpadA a1 a2 0.001','RpadB b1 b2 0.001')
   if v==2:
    add('Vact act 0 PWL(0 0 0.999m 0 1m 1 1.199m 1 1.2m 0 1.349m 0 1.35m 1 1.499m 1 1.5m 0 1.749m 0 1.75m 1)')
   else:add('Vact act 0 '+str(int(v)))
   sw('btn','a1','b1','act',.05)
  else:add(f'Rl l com {1e12 if v else .05:g}',f'Rr r com {.05 if v else 1e12:g}')
 elif t=='relay':
  add('Rcoil coila k1 70','Lcoil k1 coilb 0.1','Bact act 0 V=abs(v(coila,k1))','Bneg neg 0 V=3.1-v(act)')
  sw('no','com','no','act',.1,2.8,.3); sw('nc','com','nc','neg',.1,.3,.3)
 elif t=='aspdt':
  add('Bno cono 0 V=v(in,gnd)-0.5*v(vp,gnd)','Bnc conc 0 V=-v(cono)');sw('no','com','no','cono',1,0,0);sw('nc','com','nc','conc',1,0,0)
 elif t=='mux':
  for i in range(8):
   cs=[('>' if i&(1<<j) else '<') for j in range(3)]
   tests=['(v(inh,gnd)<0.5*v(vp,gnd))','(v(vp,gnd)>1)']+[f'(v({nm},gnd){op}0.5*v(vp,gnd))' for nm,op in zip('abc',cs)]
   add(f'Bsel{i} c{i} 0 V='+'*'.join(tests));sw('m'+str(i),'com','x'+str(i),'c'+str(i),150)
 elif t=='ldo':
  add('Breg reg gnd V=max(0,min(3.3,v(vin,gnd)-.04))','Bpass reg pass I=v(reg,pass)/(.03+.35*(v(vin,gnd)<3.7)+abs(v(reg,pass)))','Vsense pass out 0','Rbleed out gnd 1e6','Fdraw vin gnd Vsense 1')
 elif t in ('buck','boost'):
  if mode not in ('tran','transient'):raise ValueError('此开关变换器仅支持瞬态分析，请设置外部 L、D、C 和负载；不提供等效交流环路模型')
  if t=='buck':
   freq=150e3;control='(v(off,gnd)<1.2)*min(.98,max(0,5/max(1,v(vin,gnd))+.35*(5-v(fb,gnd))))'
  else:
   freq=1.2e6;control='(v(en,gnd)>1.2)*min(.9,max(0,.5+2.8*(.6-v(fb,gnd))))'
  period=1/freq
  add(f'Vosc osc 0 PULSE(0 1 0 {period*.999:.14g} {period*.001:.14g} 0 {period:.14g})',
      f'Bgate gate 0 V=(({control})>v(osc) ? 1 : 0)')
  sw('pwm','vin' if t=='buck' else 'sw','sw' if t=='buck' else 'gnd','gate',.15)
 elif t=='pump':
  if mode=='tran':
   add('Vosc ctl 0 PULSE(0 1 0 0.02u 0.02u 49.95u 100u)','Bph2 ph2 0 V=1-v(ctl)')
   for nm,a,b,c in [('p1','vp','cp','ctl'),('n1','cn','gnd','ctl'),('p2','cp','gnd','ph2'),('n2','cn','out','ph2')]:sw(nm,a,b,c,10)
  else:add('Bavg il gnd V=-v(vp,gnd)','Ravg il out 60')
 elif t=='ireg':
  # Servo draws the external set-resistor current from VP rather than inventing charge.
  add('Bdrive si vm V=min(0.0677,max(0,v(vp,vm)-0.7))','Vmeas si set 0','Fdraw vp vm Vmeas 1.06')
 elif t=='timer':
  add('Rtop vp ctrl 5k','Rbot ctrl gnd 10k','Rqhold qs gnd 1e12','Cq qs gnd 10p',
      'Bstate qs gnd I=((v(reset,gnd)<0.6) ? 0.01*v(qs,gnd) : ((v(trig,gnd)<0.5*v(ctrl,gnd)) ? .01*(v(qs,gnd)-1) : ((v(thr,gnd)>v(ctrl,gnd)) ? .01*v(qs,gnd) : 0)))',
      'Bout dval gnd V=min(1,max(0,v(qs,gnd)))*v(vp,gnd)','Rout dval out 20','Bnq nqs 0 V=1-v(qs,gnd)')
  sw('dis','dis','gnd','nqs',5)
 elif t in ('xtal','cer'):
  f,cm,c0,cl=pr['f'],pr['cm'],pr['c0'],pr['cl'];fs=f/math.sqrt(1+cm/(c0+cl));lm=1/((2*math.pi*fs)**2*cm)
  add(f'Rm x1 mm {pr["rm"]:g}',f'Lm mm nn {lm:.14g}',f'Cm nn x2 {cm:.14g}',f'C0 x1 x2 {c0:.14g}')
  if t=='cer':add('Cp1 x1 gnd 15p','Cp2 x2 gnd 15p')
 elif t=='clock':
  add('Vclk ck 0 PULSE(0 1 0 5n 5n 15.253789u 30.517578125u)','Bdrv dval gnd V=v(ck)*v(vp,gnd)','Ben en 0 V=v(oe,gnd)-.5*v(vp,gnd)')
  sw('en','dval','out','en',20,0,0)
 else:raise ValueError('未实现该模拟模型')
 lines.append('.ends '+name)
 return [f'X{index} '+' '.join(nodes)+' '+name]+lines

