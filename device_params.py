"""Typed, per-instance local simulation parameters. No arbitrary SPICE accepted."""
import math,re
from functools import lru_cache
from circuit import CATALOG,EDUCATIONAL_MODELS,magnitude
def row(label,unit,lo,hi,default=None):return (label,unit,lo,hi,default)
BF=row('BF 正向电流增益','',1,5000,None)
IS=row('IS 饱和电流','A',1e-30,1e-3,None)
VAF=row('VAF Early 电压','V',.001,1e5,None)
bjt={'bf':BF,'is':IS,'vaf':VAF,'br':row('BR 反向电流增益','',.001,500,None),'rb':row('RB 基极串联电阻','Ω',0,1e7,None),'rc':row('RC 集电极串联电阻','Ω',0,1e7,None),'re':row('RE 发射极串联电阻','Ω',0,1e7,None),'tf':row('TF 正向渡越时间','s',0,1,None),'tr':row('TR 反向渡越时间','s',0,1,None),'cje':row('CJE 基极–发射极零偏结电容','F',0,1e-3,None),'cjc':row('CJC 基极–集电极零偏结电容','F',0,1e-3,None),'ikf':row('IKF 正向增益滚降电流','A',1e-9,1e4,None)}
diode={'is':IS,'n':row('N 理想因子','',.1,10,None),'rs':row('RS 串联电阻','Ω',0,1e7,None),'cjo':row('CJO 零偏结电容','F',0,1,None),'tt':row('TT 电荷存储时间项','s',0,10,None),'bv':row('BV 反向击穿电压','V',.01,1e6,None),'ibv':row('IBV 击穿参考电流','A',1e-12,1e4,None)}
def defaults(fields,ds):
 return {k:(*fields[k][:4],v) for k,v in ds.items()}
L=row('单绕组电感','H',1e-12,100,None)
DCR=row('直流/串联电阻','Ω',0,1e6,None)
MOS={'vt':row('阈值（绝对值）','V',0,100,None),'r':row('参考驱动下导通电阻','Ω',1e-5,1e4,None),'vr':row('参考栅源电压（绝对值）','V',.01,100,None),'ci':row('Ciss 输入电容','pF',0,1e7,None),'co':row('Coss 输出电容','pF',0,1e7,None),'cr':row('Crss 反向传输电容','pF',0,1e7,None)}
CRYSTAL={'f':row('标称负载谐振频率','Hz',1,1e9,None),'rm':row('运动支路电阻','Ω',.001,1e8,None),'cm':row('运动支路电容','F',1e-18,1e-6,None),'c0':row('并联电容','F',0,1e-6,None),'cl':row('等效负载电容','F',1e-18,1e-3,None)}
STOCK={
 'pot':{'r':row('电位器总阻值','Ω',1e-6,1e12,None)},
 'cap':{'r':row('ESR 串联电阻','Ω',0,1e6,None)},
 'ind':{'r':DCR},
 'coupled':{'l':L,'r':DCR,'k':row('耦合系数 K','',0,.999999,None)},
 'bead':{'r':DCR,'z':row('参考频点阻抗','Ω',.001,1e8,None),'f':row('参考频率','Hz',1,1e10,None)},
 'diode':{'vf':row('参考正向压降','V',.01,10,None),'i':row('参考正向电流','A',1e-8,100,None),**{k:diode[k] for k in ('n','rs','bv','tt')}},
 'zener':{k:diode[k] for k in ('bv','ibv')},
 'tvs':{'bv':diode['bv'],'vc':row('钳位电压','V',.01,1e6,None),'ipp':row('峰值参考电流','A',1e-6,1e4,None)},
 'mosn':MOS,'mosp':MOS,
 'jfet':{'idss':row('IDSS 零偏漏极电流','A',1e-9,100,None),'vto':row('VGS(off) 截止电压','V',-100,-.01,None)},
 'igbt':{'vt':MOS['vt'],'drop':row('导通压降模型常数','V',0,100,None),'ron':MOS['r']},
 'op':{'gbw':row('增益带宽 GBW','Hz',1,1e9,None),'sr':row('压摆率','V/s',1,1e12,None),'head':row('正电源轨摆幅余量','V',0,50,None)},
 'cmp':{'hys':row('总迟滞','V',0,3,None)},'xtal':CRYSTAL,'cer':CRYSTAL}
stock_bjt=defaults(bjt,{'is':1e-14,'bf':100,'vaf':90,'br':4,'rb':8,'rc':.05,'tf':.6e-9,'tr':100e-9})
for x in ('npn','pnp','darlington','digital'):STOCK[x]=dict(stock_bjt)
STOCK['digital'].update(r1=row('内置输入电阻','Ω',1e-6,1e9,None),r2=row('内置基极–发射极电阻','Ω',1e-6,1e9,None))
NUM=re.compile(r'([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e[+-]?[0-9]+)?)(meg|[fpnumkgt]?)',re.I)
F={'':1,'f':1e-15,'p':1e-12,'n':1e-9,'u':1e-6,'m':1e-3,'k':1e3,'meg':1e6,'g':1e9,'t':1e12}
ASSIGN=re.compile(r'(?<![a-z0-9_])([a-z][a-z0-9_]*)\s*=\s*('+NUM.pattern+r')(?![a-z0-9_])',re.I)
def number(v):
 if isinstance(v,bool) or not isinstance(v,(str,int,float)):raise ValueError('请输入数字')
 m=NUM.fullmatch(str(v).strip().replace('μ','u').replace('µ','u'))
 if not m:raise ValueError('请输入数字或工程单位，例如 1e-12、100n、2.2k')
 q=float(m[1])*F[m[2].lower()]
 if not math.isfinite(q):raise ValueError('参数必须是有限数字')
 return q
@lru_cache(maxsize=512)
def native_fields(model,kind):
 src=CATALOG.get(model,{}).get('card')
 if src is None and kind in ('D','Q','M'):
  from solver import TEACHING_DECKS
  src=TEACHING_DECKS.get(model,('',[]))[1]
 if not src:return {}
 base=bjt if kind=='Q' else diode if kind=='D' else {'vto':row('VTO 阈值电压','V',-100,100,None),'kp':row('KP 跨导系数','A/V²',1e-12,100,None),'lambda':row('LAMBDA 沟道长度调制','1/V',0,100,None)}
 t=' '.join(x.lstrip('+').strip() for x in src)
 cur={m[1].lower():number(m[2]) for m in ASSIGN.finditer(t)}
 return {k:(*v[:4],cur[k]) for k,v in base.items() if k in cur}
BASIC={
 'pot':('滑臂位置','%',0,100),'array':('每一路阻值','Ω',1e-9,1e12),'varcap':('微调容值','pF',6.5,30),'cap':('容值','F',1e-15,1),'ind':('名义电感','H',1e-12,100),
 'button':('按键状态（0 断开 / 1 按下 / 2 抖动演示）','',0,2),'slide':('拨动位置（0 或 1）','',0,1),
 'ntc':('温度','°C',-40,125),'ldr':('照度','lux',0,1e7),'photod':('光生电流','µA',0,50000),'photot':('光生电流','µA',0,50000),'opto':('CTR 电流传输比（1.3 = 130%）','',1.3,2.6),'motor':('等效电机线圈电感','H',1e-8,10),'TEMP':('温度','°C',-50,150),'EFUSE':('限流值','A',.001,50),'BATTERY':('电压','V',-100,100),'ISOURCE':('电流','A',-50,50),'SIN':('正弦峰值','V',0,100),'PULSE':('脉冲高电平','V',0,100),'ILOAD':('负载电流','A',0,50)}
def spec(part):
 kind=part.get('kind');model=str(part.get('model') or part.get('value') or '')
 basic=('阻值','Ω',1e-9,1e15) if kind=='R' else ('容值','F',1e-18,1) if kind=='C' else None
 if part.get('generated'):
  return (('按键状态（0 松开 / 1 按下）','',0,1),{},None) if kind=='X' and model=='C412367' else (None,{},None)
 if kind=='Z':
  from stock_devices import registry
  r=registry().get(model)
  if not r:return None,{},None
  impl=r['implementation'];pr=r.get('params') or {};merged={}
  for k,x in STOCK.get(impl,{}).items():
   d=pr.get(k,x[4])
   if d is not None:merged[k]=(*x[:4],d)
  return BASIC.get(impl),merged,r
 if kind in ('D','Q','M','U'):
  from circuit import EDUCATIONAL_MODELS
  from dynamic_models import FIELDS
  if model in EDUCATIONAL_MODELS and EDUCATIONAL_MODELS[model][0]==kind and model!='GENERIC-COMP-1':
   fields=native_fields(model,kind) if kind!='U' else {}
   return None,fields|FIELDS[kind],None
  if kind!='U':return None,native_fields(model,kind),None
 return basic,{},None
def validate_model(part,payload):
 if payload is None:return {}
 if not isinstance(payload,dict) or len(payload)>20:raise ValueError('元件模型参数应为至多 20 个字段')
 _,fields,r=spec(part);out={}
 for k,v in payload.items():
  if k not in fields:raise ValueError('当前型号不支持参数 '+str(k))
  name,unit,lo,hi,_=fields[k];v=number(v)
  if not lo<=v<=hi:raise ValueError(f'{name} 需在 {lo:g} 到 {hi:g} {unit} 之间')
  out[k]=v
 if part.get('kind')=='M' and out.get('crss',0)>min(out.get('ciss',0),out.get('coss',0)):
  raise ValueError('Crss 不得超过 Ciss 或 Coss，请同时填写三项电容')
 if r and out:
  d={k:v[4] for k,v in fields.items()}|out;k=r['implementation']
  if k in ('mosn','mosp') and (d['vr']<=d['vt'] or d['cr']>min(d['ci'],d['co'])):raise ValueError('参考栅压应大于阈值，Crss 不能超过 Ciss 或 Coss')
  if k=='tvs' and d['vc']<=d['bv']:raise ValueError('钳位电压必须大于击穿电压')
  if k=='diode' and d['vf']<=d['i']*d['rs']:raise ValueError('参考正向压降必须大于电流乘串联电阻')
  if k=='bead' and d['z']<=d['r']/math.sqrt(2):raise ValueError('参考阻抗过低，不能拟合磁珠模型')
 return out
def validate_value(part,v):
 basic,_,r=spec(part)
 if not basic:raise ValueError('当前元件没有独立可改的常用数值')
 label,unit,lo,hi=basic;k=part['kind'];impl=(r or {}).get('implementation')
 original=str(v).strip()
 if k in ('R','C'): val=magnitude(original,k)
 elif impl in ('array','cap','ind'):
  t=original.replace('Ω','')
  if impl=='cap' and t.lower().endswith('f'):t=t[:-1]
  if impl=='ind' and t.lower().endswith('h'):t=t[:-1]
  val=number(t)
 else:val=number(original)
 if not lo<=val<=hi:raise ValueError(f'{label} 需在 {lo:g} 到 {hi:g} {unit} 之间')
 if (impl in ('button','slide') or k=='X') and val!=int(val):raise ValueError('开关状态必须填整数')
 return original if k in ('R','C') else f'{val:.15g}'
def describe(part):
 basic,fields,r=spec(part)
 display=lambda label,unit,lo,hi,default=None:{'label':label,'unit':unit,'minimum':lo,'maximum':hi,'default':default}
 return {'basic':display(*basic) if basic else None,'model':{k:display(*v) for k,v in fields.items()},'scope':(r or {}).get('scope','')}
def amend_card(card,overrides):
 if not overrides:return card
 line=' '.join([card[0],*[l.lstrip('+').strip() for l in card[1:]]])
 found=set()
 def change(m):
  k=m[1].lower()
  if k not in overrides:return m[0]
  found.add(k);return f'{m[1]}={overrides[k]:.15g}'
 line=ASSIGN.sub(change,line)
 if set(overrides)!=found:raise ValueError('所选参数不在当前模型卡中')
 return [line]

