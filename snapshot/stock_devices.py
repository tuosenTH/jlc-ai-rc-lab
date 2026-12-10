"""Stock model adapters. Only bundled, verified entries are executable."""
from __future__ import annotations
from functools import lru_cache
from importlib import import_module
from math import isfinite
from pathlib import Path
import json,re
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parent
GROUP={**dict.fromkeys(range(1,7),'passives'),**dict.fromkeys(range(7,12),'analog'),**dict.fromkeys(range(12,18),'system')}
NAMES={1:'电阻',2:'电容',3:'磁性元件',4:'二极管',5:'双极型晶体管',6:'场效应与功率管',7:'运算放大器',8:'比较器与基准',9:'开关与机电',10:'电源管理',11:'定时与振荡',12:'数字逻辑',13:'传感与光电',14:'接口与转换',15:'保护',16:'电源、激励与负载',17:'连接与测量'}
STOCK_ID=re.compile(r'C[1-9][0-9]{1,9}')
VIRT_ID=re.compile(r'VIRTUAL-[A-Z0-9-]{1,40}')
NODE=re.compile(r'n[0-9]+|0|(?:da|amm)[0-9]+(?:p[0-9]+)?')
ELEMENT=re.compile(r'[RCLVDIQMZJSGBEFHKXWAY][a-zA-Z0-9_]+',re.I)
ALLOWED_DIRECTIVES={'.model','.subckt','.ends','.param','.func'}
def one(v,limit=400):
 if not isinstance(v,str) or not v.strip() or len(v)>limit or any(ord(x)<32 or ord(x)==127 for x in v):
  raise ValueError(f'无效料号库字段：{v!r}')
 return v.strip()
def official(s):
 p=urlsplit(one(s,900));h=(p.hostname or '').lower()
 if p.scheme!='https' or not any(h==d or h.endswith('.'+d) for d in ('lcsc.com','szlcsc.com','jlc.com','jlcpcb.com')):
  raise ValueError('采购来源须为立创官方域名')
 return s
def normalize(raw):
 cat=int(raw['category'])
 if cat not in GROUP:raise ValueError('未知元件分类')
 sku=raw.get('sku') or '';kind=one(raw['kind'],4).upper()
 model=str(raw.get('model') or '');key=sku or model
 virt=not sku
 if not ((VIRT_ID.fullmatch(key) if virt else STOCK_ID.fullmatch(key))):raise ValueError('料号格式无效')
 if kind not in {'R','C','D','Q','M','U','Z'}:raise ValueError('无效仿真类别')
 if kind=='Z' and model!=key:raise ValueError('扩展模型必须以唯一料号为键：'+key)
 pp=[];ids=set()
 for p in raw['pins']:
  q=str(p['id']);one(q,20)
  if q in ids:raise ValueError(key+' 引脚编号重复')
  ids.add(q);dx,dy=(float(p[k]) for k in ('dx','dy'))
  if not all(isfinite(x) and abs(x)<=1000 for x in (dx,dy)):raise ValueError('无效符号坐标')
  pp.append(dict(id=q,role=one(str(p['role']),32).upper(),dx=dx,dy=dy))
 if not 1<=len(pp)<=48:raise ValueError('无效引脚数')
 attrs={**(raw.get('props') or {})};title=one(raw['title'],110)
 attrs.update(sku=sku,package=str(raw.get('package') or attrs.get('package') or ''),symbolName=title,
  family=NAMES[cat],symbolShape=attrs.get('symbolShape') or ('box' if kind=='Z' else 'standard'))
 row=dict(raw,category=cat,sku=sku,stockId=key,name=one(raw.get('mpn') or title,100),title=title,kind=kind,model=model,
  value=one(str(raw.get('value') or model or ''),100),pins=pp,
  prefix=one(raw.get('prefix') or kind,12),family=NAMES[cat],props=attrs,
  source=official(raw['source']) if not virt else None,scope=one(raw['scope'],2000),
  behavior=[one(x,600) for x in raw.get('behavior',[])],status='虚拟仿真对象' if virt else '立创料号 · '+one(raw.get('evidence') or 'behavioral',60))
 if not row['behavior']:raise ValueError(key+' 未标示仿真范围')
 if not virt:row['name']+=' · '+sku
 return row
def normalize_list(raw):
 if isinstance(raw,dict):raw=raw.get('items') or raw.get('catalog') or list(raw.values())
 out={}
 for x in raw:
  r=normalize(x);key=r['stockId']
  if key in out:raise ValueError('料号重复 '+key)
  out[key]=r
 return out
@lru_cache(maxsize=1)
def registry():
 p=ROOT/'stock_catalog.json'
 if not p.is_file():return {}
 return normalize_list(json.loads(p.read_text('utf-8-sig')))
def stock_catalog():
 # Internal model parameters and adapter implementation are intentionally not exposed.
 keys=('category','sku','stockId','name','title','kind','model','value','prefix','family','status','pins','props','scope','behavior','source','datasheet','evidence','mpn','package')
 return [{k:v for k,v in r.items() if k in keys} for r in registry().values()]
def stamp(part,index,nodes,value,mode):
 key=part['value']
 row=registry().get(key)
 if row is None or row['kind']!='Z':
  raise ValueError('没有受信任的已安装仿真模型 '+key)
 if len(nodes)!=len(row['pins']) or not all(NODE.fullmatch(n) for n in nodes):
  raise ValueError('料号仿真引脚定义不匹配 '+key)
 if mode not in ('ac','tran','dc'):raise ValueError('分析方式不支持')
 # The extension receives validated terminal indices and immutable bundled constants.
 # Its displayed value does not grant direct SPICE expression access.
 if value!=row['value'] and (not isinstance(value,str) or len(value)>100 or not re.fullmatch(r'[0-9A-Za-z .+µμΩ°%−-]*',value)):
  raise ValueError(key+'：元件参数需为模型说明中的数值')
 if not value:value=row['value'] if row['value']!=key else ''
 if part.get('sim_params'):
  from device_params import validate_model
  checked=validate_model(part,part['sim_params'])
  row={**row,'params':{**(row.get('params') or {}),**checked}}
 mod=import_module('model_'+(GROUP[row['category']] if row['sku'] else 'virtual'))
 lines=mod.emit(row,index,tuple(nodes),value,mode)
 if row.get('implementation')=='terminal' and lines==[]:return []
 if not isinstance(lines,(tuple,list)) or not 1<=len(lines)<=300:raise ValueError(key+' 模型无有效电路')
 for line in lines:
  if not isinstance(line,str) or not 0<len(line)<=2000 or not line.isascii() or re.search(r'[\r\n\x00;\\"]',line):
   raise ValueError(key+' 的模型含不支持的表达式')
  line=line.strip()
  label=line.split()[0].lower()
  if line.startswith(('*','+')):continue
  if label not in ALLOWED_DIRECTIVES and not ELEMENT.fullmatch(label):
   raise ValueError(key+' 的模型含未许可的指令')
 return list(lines)


