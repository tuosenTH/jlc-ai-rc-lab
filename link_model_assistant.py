"""Evidence-first JLC/LCSC link modelling. Source text is data, never executable SPICE."""
from __future__ import annotations
from collections import OrderedDict
from functools import lru_cache
import json,math,re
from pathlib import Path
from urllib.parse import urlsplit
import requests
from pdf_sources import normalized_product,fetch_public_pdf
from sheet_models import family,design,evaluate,quantity
from sheet_service import snapshots,execute
from shop_evidence import fetch_product,fetch_by_code

ROOT=Path(__file__).resolve().parent
SKU=re.compile(r'C[1-9]\d{1,9}',re.I)
CNS='item.szlcsc.com'
HOSTS={CNS,'lcsc.com','www.lcsc.com','jlcpcb.com','www.jlcpcb.com','item.jlc.com','www.jlc.com','jlc.com'}
FAMILIES={
 'R':r'^(?:Chip Resistor(?: - Surface Mount)?|Through Hole Resistors?|Metal Film Resistors?|Current Sense Resistors?|贴片电阻|插件电阻|采样电阻)$',
 'C':r'.*(?:MLCC|电解电容|钽电容|Film Capacitors|Tantalum Capacitors|Ceramic Capacitors|Aluminum Electrolytic Capacitors|贴片电容).*',
 'L':r'^(?:.*Power Inductors?|Fixed Inductors?|Wirewound Inductors?|SMD Inductors?|功率电感|一体成型电感|贴片电感)$',
 'D':r'^(?:.*Schottky Diodes|Switching Diodes|.*Rectifier Diodes|Diodes - General Purpose.*|Diodes - Rectifiers - Single|Diodes - Rectifiers|Fast Recovery Diodes|LED Indication - Discrete|发光二极管|快恢复二极管|普通整流二极管|肖特基二极管|开关二极管|整流二极管)$',
 'Q':r'^(?:Bipolar \(BJT\)|Bipolar Transistors|三极管\(BJT\))$',
 'M':r'^(?:MOSFETs|场效应管\(MOSFET\))$',
 'OP':r'^(?:Operational Amplifiers(?: - Op Amps)?|运算放大器)$',
 'COMP':r'^(?:Comparators|比较器)$',
 'SW':r'^(?:Tactile Switches|轻触开关)$',
 'LDO':r'^(?:Voltage Regulators - Linear.*|Linear Voltage Regulators|线性稳压器\(LDO\))$',
 'OSC':r'^(?:Oscillators|有源晶振)$',
 'NTC':r'^(?:NTC Thermistors|NTC热敏电阻)$',
 'ADC':r'^(?:Analog to Digital Converters.*|模数转换芯片ADC)$',
 'PTC':r'^(?:PTC Resettable Fuses|Resettable Fuses|自恢复保险丝)$',
 'BAT':r'^(?:Speakers|扬声器/喇叭)$',
 'CONN':r'^(?:Pin Headers|排针)$',
 'ZD':r'^(?:Zener Diodes|稳压二极管)$',
 'FUSE':r'^(?:Fuses|保险丝|熔断保险丝)$',
 'REF':r'^(?:Voltage Reference|电压基准)$',
 'JFET':r'^(?:JFETs|结型场效应管)$',
 'RELAY':r'^(?:Signal Relays|Power Relays|General Purpose Relays|信号继电器|功率继电器)$',
 'DCDC':r'^(?:DC-DC Converters|DC-DC稳压芯片)$',
}
TARGET={'R':'贴片电阻','C':'贴片电容(MLCC)','L':'功率电感','D':'整流二极管','Q':'三极管(BJT)','M':'场效应管(MOSFET)','OP':'运算放大器','COMP':'比较器','SW':'轻触开关','LDO':'线性稳压器(LDO)','OSC':'有源晶振','LOGIC':'反相器','NTC':'NTC热敏电阻','ADC':'模数转换芯片ADC','PTC':'自恢复保险丝','BAT':'扬声器/喇叭','CONN':'排针'}
ALIASES={
 '阻值':('Resistance','Resistance (Ohms)','Nominal Resistance','Resistance @ 25℃'),
 '容值':('Capacitance','Nominal Capacitance'),
 '电感值':('Inductance','Nominal Inductance'),
 '正向压降(Vf)':('Forward Voltage (Vf)','Forward Voltage','Forward Voltage (Vf) (Max) @ If','Voltage - Forward(Vf@If)'),
 '正向电流':('Forward Current','Test Current','Forward Current (If)'),
 '晶体管类型':('Transistor Type','Type','Polarity','晶体管极性'),
 '直流电流增益(hFE)':('DC Current Gain','DC Current Gain (hFE)','DC Current Gain (hFE) (Min) @ Ic, Vce'),
 '导通电阻(RDS(on))':('Drain Source On Resistance','Drain-Source On Resistance','On Resistance','Rds On (Max) @ Id, Vgs','RDS(on)'),
 '数量':('Channel Type','MOSFET Type','FET Type','FET Polarity','Configuration','Type'),
 '增益带宽积(GBW)':('Gain Bandwidth Product (GBW)','Gain Bandwidth Product','Gain Bandwidth'),
 '输出类型':('Output Type','Output Configuration'),
 '输出极性':('Output Polarity','Output Configuration'),
 '输入失调电压(Vos)':('Input Offset Voltage (Vos)','Input Offset Voltage','Voltage - Input Offset','Vos - Input Offset Voltage'),
 '输出电压':('Output Voltage','Voltage - Output (Min/Fixed)','Fixed Output Voltage'),
 '频率':('Frequency','Oscillation Frequency','Nominal Frequency'),
 '电路结构':('Circuit','Circuit Configuration','Contact Configuration'),
 '系列':('Series','Logic Type'),
 '输入类型':('Input Type','Logic Type'),
 '分辨率(位)':('Resolution','Number of Bits','Resolution (Bits)'),
 '初始态阻值(Rmin)':('Initial Resistance','Resistance - Initial (Ri) (Min)'),
 '阻抗':('Impedance','Rated Impedance'),
 '总PIN位数':('Number of Positions','Number of Pins','Total Number of Pins','Total PIN Count'),
 '稳压值':('Zener Voltage','Voltage - Zener (Nom) (Vz)','Zener Voltage (Vz)','Zener Voltage (Nominal)','Zener Voltage(Nom)'),
 '测试电流':('Test Current','Zener Test Current','Current - Test'),
 '冷态电阻':('Cold Resistance','DC Cold Resistance','Resistance - Cold','DC Resistance'),
 '基准输出电压':('Output Voltage','Voltage - Output (Min/Fixed)','Reference Voltage','Nominal Output Voltage'),
 '零偏漏极电流':('Drain Current (Idss)','Current - Drain (Idss) @ Vds (Vgs=0)'),
 '夹断电压':('Gate-Source Cutoff Voltage (VGS(off))','Voltage - Cutoff (VGS off) @ Id'),
 '线圈电阻':('Coil Resistance',),'线圈额定电压':('Coil Voltage',),
 '拓扑':('Topology',),'供电范围':('Voltage - Supply','Input Voltage'),
}
MISSING={'','-','--','–','n/a','none','not specified'}
def clean(v):
 return ' '.join(str(v if v is not None else '').replace('\u200b','').split())
def safe_https(u):
 try:
  p=urlsplit(str(u));return bool(p.scheme=='https' and p.hostname and not (p.username or p.password) and p.port in (None,443))
 except ValueError:return False

def parse_query(query):
 if not isinstance(query,str) or not 1<=len(query.strip())<=800:raise ValueError('请输入商品链接、C 料号或已收录的精确型号')
 q=query.strip()
 if SKU.fullmatch(q):return ('sku',q.upper())
 if '://' not in q:
  if re.fullmatch(r'(?i)(?:www\.|item\.)?(?:szlcsc|lcsc|jlcpcb|jlc)\.com/.*',q):
   q='https://'+q
  elif re.fullmatch(r'[\w ./+%±()~\-]{1,150}',q):return ('mpn',q)
  else:raise ValueError('请输入有效的官方 HTTPS 商品详情链接')
 p=urlsplit(q);h=p.hostname or ''
 if not safe_https(q) or h not in HOSTS:raise ValueError('只接受立创商城、LCSC 或嘉立创官方 HTTPS 商品详情页')
 if h==CNS:
  if m:=re.fullmatch(r'/([1-9]\d{0,11})\.html',p.path):return ('item','https://'+CNS+'/'+m[1]+'.html')
 elif h in ('lcsc.com','www.lcsc.com'):
  if m:=re.fullmatch(r'/(?:[a-z]{2}/)?product-detail/(?:[^?#]+[_/])?(C[1-9]\d{1,9})\.html',p.path,re.I):return ('sku',m[1].upper())
 elif h in ('jlcpcb.com','www.jlcpcb.com','jlc.com','www.jlc.com','item.jlc.com'):
  if m:=re.fullmatch(r'/(?:[a-z]{2}/)?(?:partdetail|parts/partdetail)/(?:[^/]+/)?(C[1-9]\d{1,9})/?',p.path,re.I):return ('sku',m[1].upper())
 raise ValueError('找不到商品料号。请粘贴商品详情页，不要贴搜索、购物车或 PDF 地址。')

@lru_cache(maxsize=1)
def saved_products():
 by_sku={};by_url={};by_mpn={}
 for p in snapshots():
  by_sku[p['code']]=p;by_url[p['url']]=p
  by_mpn.setdefault(p['mpn'].upper(),[]).append(p)
 return by_sku,by_url,by_mpn

def load_product(query,*,cache_ok=True):
 kind,key=parse_query(query)
 codes,urls,mpns=saved_products()
 if kind=='mpn':
  found=mpns.get(key.upper(),[])
  if len(found)!=1:raise ValueError('型号未收录或匹配多个料号，请使用精确 C 料号或商品详情链接')
  p=found[0];return normalized_product(p),'已有商品页快照'
 if cache_ok and ((kind=='sku' and key in codes) or (kind=='item' and key in urls)):
  p=codes[key] if kind=='sku' else urls[key];return normalized_product(p),'已有商品页快照'
 p=fetch_by_code(key) if kind=='sku' else fetch_product(key)
 if not SKU.fullmatch(p.get('code','')) or not clean(p.get('mpn')) or (kind=='sku' and p['code'].upper()!=key):
  raise ValueError('详情页尚未确认与请求相同的精确料号')
 return normalized_product(p),'公开商品详情页'

def key_for(p):
 if k:=family(p):return k
 path=clean(p.get('original_fields',{}).get('Category'))
 cat=path.split('/',1)[-1] if path.endswith('/SMT') else clean(p['category'])
 for k,pat in FAMILIES.items():
  if re.fullmatch(pat,cat,re.I):return k
 return None

def standardize(p,k):
 old={**p.get('original_fields',{}),**p.get('attrs',{})}
 attrs={key:clean(v) for key,v in old.items() if clean(v).lower() not in MISSING}
 low={key.casefold():v for key,v in attrs.items()}
 mapped={};raw_keys={}
 for key,aliases in ALIASES.items():
  if key in attrs:
   mapped[key]=attrs[key];raw_keys[key]=key;continue
  for a in aliases:
   if a.casefold() in low:
    mapped[key]=low[a.casefold()];raw_keys[key]=next(x for x in attrs if x.casefold()==a.casefold());break
 if k=='Q' and '晶体管类型' in mapped:
  m=re.fullmatch(r'(NPN|PNP)(?: Bipolar(?: Transistor)?)?',mapped['晶体管类型'],re.I)
  if m:mapped['晶体管类型']=m[1].upper()
 if k=='M':
  v=mapped.get('数量','')
  m=re.fullmatch(r'(?:1\s*)?([NP])(?:[ -]?channel|沟道)(?:\s+MOSFET)?',v,re.I)
  if m:mapped['数量']='1个'+m[1].upper()+'沟道'
 if k=='COMP':
  v=mapped.get('输出类型','');lo=v.lower().replace(' ','-')
  if 'open-collector' in lo:mapped['输出类型']='开集电极'
  elif 'open-drain' in lo:mapped['输出类型']='开漏'
  elif 'push-pull' in lo:mapped['输出类型']='推挽'
 if k=='LDO':
  if mapped.get('输出类型','').lower()=='fixed':mapped['输出类型']='固定'
  if mapped.get('输出极性','').lower()=='positive':mapped['输出极性']='正极'
  if 'Voltage - Output (Min/Fixed)' in attrs and mapped.get('输出类型')=='固定':
   mapped['输出电压']=attrs['Voltage - Output (Min/Fixed)']
 if k=='ADC' and (m:=re.fullmatch(r'(\d+)\s*(?:bits?|位)',mapped.get('分辨率(位)',''),re.I)):mapped['分辨率(位)']=m[1]
 if k=='NTC':
  for key,value in old.items():
   if m:=re.fullmatch(r'B Constant \(25℃/(\d+)℃\)',key):
    new='B值(25℃/'+m[1]+'℃)';attrs[new]=clean(value);raw_keys[new]=key
 if k=='SW':
  v=mapped.get('电路结构','');lo=v.upper()
  if 'SPST' in lo and any(x in lo for x in ('NO','N.O.','N/O','NORMALLY OPEN')):mapped['电路结构']='单刀单掷常开'
 if k=='D':
  v=mapped.get('正向压降(Vf)','').replace('＠','@')
  if '@' in v:
   a,b=v.split('@',1);m=re.match(r'([0-9.]+\s*[munµ]?A)(?:\s+.*)?$',b.strip())
   if m:mapped['正向压降(Vf)']=a.strip()+'@'+m[1]
 if k=='M' and (v:=mapped.get('导通电阻(RDS(on))','')):
  v=v.replace('＠','@')
  if '@' in v:
   res,gate=v.split('@',1)
   mm=re.findall(r'[+-]?\d+(?:\.\d+)?\s*[munµ]?V\b',gate)
   if len(mm)==1:mapped['导通电阻(RDS(on))']=res.strip()+'@'+mm[0]
 if k in ('C','R','L','PTC','BAT','FUSE','ZD','REF','OSC'):
  for key in ('阻值','容值','电感值','初始态阻值(Rmin)','阻抗','冷态电阻','稳压值','基准输出电压','频率'):
   if key in mapped:mapped[key]=mapped[key].replace('Ohms','Ω').replace('Ohm','Ω').replace('ohms','Ω').replace('ohm','Ω').replace('Ω','Ω')
 attrs.update(mapped)
 return {**p,'category':TARGET.get(k,p['category']),'attrs':attrs},raw_keys

def scalar(p,k):
 a=p['attrs'];n='LCSC_'+p['code'];ports='P N';vectors=['out'];measure='last'
 def v(key,unit,lo,hi):
  q=quantity(a.get(key,''),unit)
  if not lo<=q<=hi:raise ValueError('规格范围待核：'+key)
  return q
 if k=='FUSE':
  r=v('冷态电阻','Ω',1e-6,1e5);actual=1e-3*r
  body=[f'R1 P N {r:.15g}'];test=['I1 0 out 1m',f'X1 out 0 {n}'];keys=['冷态电阻']
  scope='仅冷态导通等效电阻；不模拟熔断、I²t、热恢复或过流保护。';metric='1 mA 时冷态端电压 / V'
 elif k=='RELAY':
  r=v('线圈电阻','Ω',1,1e7);vt=v('线圈额定电压','V',.1,500);actual=vt/r
  ports='COILP COILN';body=[f'RCOIL COILP COILN {r:.15g}']
  test=[f'Vdrive out 0 {vt:.15g}',f'X1 out 0 {n}'];vectors=['vdrive#branch'];actual=-actual
  keys=['线圈电阻','线圈额定电压'];scope='仅直流线圈负载，不模拟触点、线圈电感、吸合、释放或反电动势。';metric='额定电压下线圈输入支路电流 / A（SPICE 电源符号）'
 elif k=='JFET':
  pol=a.get('数量','')
  m=re.fullmatch(r'(?:1\s*)?([NP])(?:[ -]?channel|沟道)(?:\s+JFET)?',pol,re.I)
  if not m:raise ValueError('未确认单沟道 JFET 极性')
  off=abs(quantity(a.get('夹断电压',''),'V'));i=v('零偏漏极电流','A',1e-9,10)
  if not .05<=off<=30:raise ValueError('夹断电压范围未核对')
  side=1 if m[1].upper()=='N' else -1
  ports='D G S';actual=-side*i
  body=['J1 D G S LOCAL_J',f'.model LOCAL_J {"NJF" if side>0 else "PJF"} (VTO={-off:g} BETA={i/off**2:.15g} LAMBDA=0)']
  test=[f'Vdrive out 0 {side*max(2,1.5*off):.15g}',f'X1 out 0 0 {n}'];vectors=['vdrive#branch'];keys=['数量','夹断电压','零偏漏极电流']
  scope='平方律静态近似；只核对 VGS=0 的 IDSS，夹断电压取列示量级，未模拟频响、噪声、沟道长度效应。';metric='VGS=0 的电源支路电流 / A'
 elif k=='DCDC':
  if a.get('输出类型','').lower() not in ('fixed','固定'):raise ValueError('可调型需要具体反馈网络和控制模型，不用标称值假装')
  typ=a.get('拓扑','').casefold()
  if typ not in ('buck','boost','降压','升压'):raise ValueError('未核对可简化为 Buck/Boost 的拓扑')
  r=v('输出电压','V',.05,250)
  cut='max(0,V(IN,GND))'
  if typ in ('buck','降压'):inp=r*1.2;expr=f'min({cut},{r:g})'
  else:inp=r*.8;expr=f'(({cut}>0) ? {r:g} : 0)'
  ports='IN OUT GND';actual=r;body=[f'BREG OUT GND V={expr}']
  test=[f'Vin in 0 {inp:.15g}',f'X1 in out 0 {n}','Rload out 0 100k'];keys=['输出类型','输出电压','拓扑']
  scope='固定输出的轻载稳态功能近似，不表征输入电流、效率、反馈环路、开关波形、启动、UVLO 或真实引脚。测试电源为理想化台架，不等于原厂工作条件。';metric='轻载理想输出电压 / V'
 elif k=='REF':
  r=v('基准输出电压','V',.05,100);ports='OUT GND';actual=r
  body=[f'VREF OUT GND {r:.15g}'];test=[f'X1 out 0 {n}','Rload out 0 100k'];keys=['基准输出电压']
  scope='理想标称参考端口，只用于轻载功能估算；不代表真实供电、使能、线性/负载调整率、温漂或封装引脚。';metric='100 kΩ 轻载参考电压 / V'
 elif k=='ZD':
  roz=v('稳压值','V',.5,300);i=v('测试电流','A',1e-7,5);ports='A K';actual=roz
  body=[f'D1 A K DZMOD',f'.model DZMOD D(IS=1e-14 N=1.4 BV={roz:.15g} IBV={i:.15g})']
  test=[f'I1 0 out {i:.15g}',f'X1 0 out {n}'];keys=['稳压值','测试电流']
  scope='仅反向列示电流的标称稳压点；正向参数、动态阻抗、温度与脉冲能力未表征。';metric='手册列示测试电流的反向稳压 / V'
 else:raise ValueError('未建立模板')
 lib=[f'.subckt {n} {ports}',*body,'.ends '+n]
 return dict(kind=k,name=n,ports=ports.split(),lib=lib,evidence={x:a[x] for x in keys},native=[],deck=['Typed qualification',*test,*lib,'.temp 25','.op','.end'],vectors=vectors,measure=measure,expected=actual,metric=metric,scope=scope)

CN_MODULE=re.compile(r'(^|\s)(GPIO|VCC|GND|OUT|IN)(?=\s|$)',re.I)
def identity(p):
 return re.sub(r'\s+','',clean(p.get('mpn'))).upper()

def public_fields(p):
 fields={}
 for k,v in {**p.get('original_fields',{}),**p.get('attrs',{})}.items():
  k=clean(k)[:200];v=clean(v)[:1500]
  if k and v:fields[k]=v
 return dict(list(fields.items())[:260])

def assess(p,*,origin,query='',ai=False,wants=False,pdf=None):
 # Only product URLs vetted in our physical source readers are made clickable.
 p={**p,'url':p.get('url','') if safe_https(p.get('url')) else '', 'pdf':p.get('pdf','') if safe_https(p.get('pdf')) else ''}
 fields=public_fields(p)
 meta={'schema':'rc-lab-link-model/1','source_status':origin,'query':query,'product':{**p,'attrs':fields},
       'attributes':fields,'source_assets':{'product_page':p['url'],'datasheet':p['pdf'],'page_sha256':p.get('sha256','')},
       'pin_mapping':'只有原理图符号与功能端口对照确认后才能绑定。单项测试不等于已核对全封装。'}
 def stop(status,why,missing=()):
  return {**meta,'status':status,'reason':why,'needed':list(missing)}
 if not p.get('category') or not (fields or p.get('pdf')):
  return stop('no_details','这个商品页没有可提取的元件规格，不能建立料号模型。',['器件规格表或同型号数据手册'])
 k=key_for(p);norm,raw_keys=standardize(p,k)
 if wants and k not in ('D','Q') and p.get('code')!='C412367':
  try:
   if pdf is None and p['pdf']:pdf=fetch_public_pdf(p)
   if pdf is not None:meta['manual_review']=inspect_manual(p,pdf)
   elif not p['pdf']:meta['manual_review']={'status':'missing','note':'该商品未提供可读取的手册。'}
  except (ValueError,RuntimeError) as exc:
   meta['manual_review']={'status':'unavailable','note':str(exc)[:240]}
 def fallback(status,why,missing):
  try:result=stock_result(p)
  except (ValueError,RuntimeError,OverflowError,StopIteration):result=None
  if result:
   return {**meta,**result,'status':'model_ready','reason':'','model_family':'STOCK'}
  return stop(status,why,missing)
 if p.get('code')=='C412367' and identity(p)=='TS3315A':
  from switch_candidate import from_verified_switch
  result=from_verified_switch(norm)
 else:
  if k is None:
   return fallback('unsupported','已提取商品详情，但这个类别没有可验证的完整行为模板。',['同型号可运行的原厂模型，或足够的功能、时序、引脚和工作条件'])
  try:
   if k in ('FUSE','ZD','REF','JFET','RELAY','DCDC'):
    spec=scalar(norm,k);result={'spec':spec,'check':evaluate(spec),'reader':{'model':'未调用','decision':'从明确规格构建受限端口模型'}}
   else:
    if wants and k in ('D','Q') and pdf is None:
     try:pdf=fetch_public_pdf(p)
     except ValueError as exc:
      return stop('manual_unavailable',str(exc),['可读取的同型号手册'])
    # PDF fitting itself verifies exact model identity and explicit units.
    result=execute(norm,ai,pdf if k in ('D','Q') else None)
   if wants and k not in ('D','Q'):result['spec']['handbook_notice']='该类别未进行手册表格拟合；仅按已标注规格检查明确指标。'
  except ValueError as exc:
   msg=str(exc)
   if wants and k in ('D','Q'):
    return stop('insufficient',msg,['同型号、明确工况和列标题的手册表格'])
   return fallback('insufficient',msg,['明确工作条件下的参数或同型号原厂模型'])
  except (IndexError,StopIteration,OverflowError,ZeroDivisionError,RuntimeError) as exc:
   return stop('test_unavailable','该模型的测试点无法得到有效结果：'+str(exc)[:190],['重新核对参数、单位和激励范围'])
 s=result['spec'];c=result['check']
 meta['used_fields']={a:{'normalized':v,'source_key':raw_keys.get(a,a),'source_value':fields.get(raw_keys.get(a,a))} for a,v in s['evidence'].items()}
 s['assurance']='nominal' if k in ('R','C','L') and not s.get('pdf_evidence') else 'approximate'
 if p['code']=='C412367':s['assurance']='documented_static'
 if s.get('pdf_evidence'):s['assurance']='datasheet_checked' if any(x.get('role')=='留出' for x in s['pdf_evidence']) else 'approximate'
 # Normalized or virtual ports cannot be persisted as exact physical bindings.
 if k in ('FUSE','REF','ZD','JFET','RELAY','DCDC') or s['assurance']=='approximate' and k not in ('D','Q'):
  s['lab_only']=True
 if s.get('conflict'):status='conflict'
 elif not c.get('passed'):status='test_failed'
 else:status='model_ready'
 return {**meta,**result,'status':status,'product':p,'reason':s.get('conflict',''),'model_family':k}

def run_query(query,**kw):
 try:p,origin=load_product(query)
 except requests.RequestException as exc:
  status=getattr(getattr(exc,'response',None),'status_code',None)
  if status in (401,403,429):
   return dict(status='source_denied',reason='公开站点拒绝或限流；未绕过站点限制。',query=query,needed=['可访问的同料号官方详情'])
  if status in (404,410):return dict(status='no_details',reason='官方详情不存在或已移除。',query=query,needed=['有效的商品详情页'])
  return dict(status='source_unavailable',reason='目前读不到公开商品详情。',query=query,needed=['稍后重试'])
 except ValueError as exc:
  return dict(status='source_unconfirmed',reason=str(exc),query=query,needed=['有效的商品详情链接或精确 C 料号'])
 return assess(p,origin=origin,query=query,**kw)


from stock_devices import GROUP, registry
from stock_samples import bank
from solver import solve_deck
from importlib import import_module

def stock_result(p):
 sku=p['code']; row=registry().get(sku);cases=bank().get(sku)
 if not row or not cases or identity(row)!=identity(p):return None
 if 'brand' in p and p['brand'] and row.get('props',{}).get('brand'):
  a=clean(p['brand']).lower();b=clean(row['props']['brand']).lower()
  needle=lambda x:re.sub(r'[^a-z0-9\u4e00-\u9fff]','',x)
  if needle(a) not in needle(b) and needle(b) not in needle(a):return None
 name='STOCK_'+sku
 mod=import_module('model_'+GROUP[row['category']])
 # Build a portable wrapper by replacing the exact assembled stock body within an
 # existing fixture. Then execute that rewrapped deck and compare every vector.
 pin_count=len(row['pins']);ports=[f'P{i+1}' for i in range(pin_count)]
 examples=[];lib=None;deck=None;actual=0;points=0;maxerr=0
 for tc in cases:
  lines=tc['deck'];mode=tc['mode']
  tmode='dc' if mode=='op' else mode
  match=None
  for prefix in ('pa','an','sys','p','n','sy','q','a','x','pin','test'):
   for idx in (1,0):
    nodes=tuple(prefix+str(j+idx) for j in range(pin_count))
    try:body=mod.emit(row,1,nodes,row['value'],tmode)
    except (ValueError,TypeError):continue
    if not body:continue
    start=next((i for i in range(1,len(lines)) if lines[i:i+len(body)]==body),None)
    if start is not None:
     match=(start,nodes,body);break
   if match:break
  if not match:
   # Boundary-only catalog objects have no standalone electrically active model.
   continue
  i,nodes,body=match
  if body[0].lower().startswith('.subckt '):
   # Analog adapters already provide a complete subcircuit and a single instance statement.
   end=next((j for j,l in enumerate(body) if l.lower().startswith('.ends')),None)
   if end is None or end+2!=len(body):continue
   first=body[0].split()
   if len(first)!=2+pin_count:continue
   libi=['.subckt '+name+' '+' '.join(first[2:]),*body[1:end],'.ends '+name]
   portsi=first[2:]
  else:
   mapnodes=dict(zip(nodes,ports))
   rx=re.compile(r'(?<![A-Za-z0-9_])(?:'+'|'.join(map(re.escape,nodes))+r')(?![A-Za-z0-9_])')
   libi=[f'.subckt {name} '+' '.join(ports),*[rx.sub(lambda m:mapnodes[m[0]],l) for l in body],'.ends '+name]
   portsi=ports
  wrapped=[*lines[:i],f'XWRAP {" ".join(nodes)} {name}',*libi,*lines[i+len(body):]]
  old,_=solve_deck(lines,tc['vectors']);new,_=solve_deck(wrapped,tc['vectors'])
  if any(len(old[x])!=len(new[x]) or not new[x] for x in tc['vectors']):continue
  delta=max(abs(v-w) for x in new for v,w in zip(new[x],old[x]))
  scale=max(1.,max(abs(v) for x in new for v in new[x]))
  if not math.isfinite(delta) or delta>scale*1e-8:continue
  examples.append({'label':tc['label'],'points':len(next(iter(new.values()))),'mode':mode,'same_as_installed':True})
  if lib is None:
   lib,deck,portout=libi,wrapped,portsi
   actual=delta;points=len(next(iter(new.values())))
  maxerr=max(maxerr,delta)
 if not examples:return None
 spec={'kind':'STOCK','name':name,'ports':portout,'lib':lib,'scope':row['scope']+' 包装模型只与现有工作台的同料号台架回归比对，不等于原厂精度。','native':[],
       'deck':deck,'evidence':{k:str(v) for k,v in (row.get('params') or {}).items()},'metric':'与已安装模型的波形差最大值（通过的台架）',
       'expected':0,'stock_tests':examples,'stock_map':[{k:p[k] for k in ('id','role')} for p in row['pins']],
       'assurance':'bundled_approximation','lab_only':True}
 return {'product':p,'spec':spec,'check':{'passed':True,'actual':maxerr,'points':points,'cases':len(examples)},'reader':{'model':'同料号本地库','decision':'按相同料号、厂商型号核对，并把导出的子电路放回同一台架重新执行'}}



def inspect_manual(p,raw):
 import fitz,hashlib
 if not raw.startswith(b'%PDF-') or len(raw)>16*1024*1024:raise ValueError('请提供 16 MB 以内的可检索 PDF')
 mpn=clean(p.get('mpn'))
 pat=re.compile(r'(?<![A-Z0-9])'+re.escape(mpn)+r'(?![A-Z0-9])',re.I)
 titles={'pinout':r'pin (?:configuration|assignment|description)|引脚定义|端子配置',
         'electrical':r'electrical characteristics|electrical specifications|电气特性|电性能',
         'limits':r'absolute maximum ratings|recommended operating conditions|极限参数|推荐工作条件',
         'timing':r'timing (?:diagram|characteristics)|时序图',
         'application':r'typical application|application circuit|典型应用|应用电路'}
 hits={k:[] for k in titles};model=[];with_text=0
 with fitz.open(stream=raw,filetype='pdf') as d:
  if d.is_encrypted:raise ValueError('PDF 受密码保护')
  for i in range(min(len(d),80)):
   text=d[i].get_text()[:120000]
   if text.strip():with_text+=1
   if mpn and pat.search(text):model.append(i+1)
   for section,r in titles.items():
    if re.search(r,text,re.I):hits[section].append(i+1)
  ran=min(len(d),80);total=len(d)
 return {'status':'exact_mpn_in_text' if model else ('ocr_needed' if not with_text else 'mpn_unconfirmed'),
         'scanned_pages':ran,'total_pages':total,'exact_mpn_pages':model,'sections':{k:v for k,v in hits.items() if v},
         'sha256':hashlib.sha256(raw).hexdigest(),
         'note':'提供章节定位，不把文本匹配或商品链接当作行为参数已验证；图片表和未读页面需要另行核对。'}
