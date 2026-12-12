"""Attach bundled, individually tested models only by exact part identity and physical pins."""
from pathlib import Path
from functools import lru_cache
import copy,json,re
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parent
SKU=re.compile(r'C[1-9]\d{2,11}\Z')
JUMPER={'kind':'X','name':'RC0603FR070RL_SHORT','mpn':'RC0603FR-070RL','pin_roles':{'1':'1','2':'2'},'source':'https://www.lcsc.com/product-detail/Chip-Resistor-Surface-Mount_0R-0R-1_C100044.html','scope':'0 Ω 跳线理想连通；未模拟残余电阻、温升或功率额定值。','subckt':['.subckt RC0603FR070RL_SHORT A B','VJ A B 0','.ends RC0603FR070RL_SHORT']}
def key(v):return re.sub(r'\s+',' ',str(v or '').strip()).upper()
def web(v):
 if not isinstance(v,str) or len(v)>900 or any(ord(c)<32 for c in v):return ''
 try:p=urlsplit(v)
 except ValueError:return ''
 if p.scheme!='https' or not p.hostname or p.username or p.password:return ''
 return v
@lru_cache(maxsize=1)
def models():
 p=ROOT/'radio_models.json'
 pairs=json.loads(p.read_text('utf-8-sig')) if p.is_file() else {}
 switch_path=ROOT/'ts3315_model.json'
 switch=json.loads(switch_path.read_text('utf-8-sig')) if switch_path.is_file() else {}
 return {'C100044':JUMPER,**pairs,**({'C412367':switch} if switch else {})}
def bundled(r):
 kind=r['kind'];native=r.get('native',[]);subckt=r.get('subckt',[]);name=r.get('name','')
 if kind=='X' and (not subckt or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{1,55}',name)):
  raise ValueError('缺少已验证的子电路')
 if kind in ('D','Q') and not native:raise ValueError('缺少已验证的模型卡')
 for line in [*native,*subckt]:
  if not isinstance(line,str) or not line.isascii() or not line.strip() or len(line)>1000 or re.search(r'[\n\r\x00;!\\"]',line):
   raise ValueError('本地模型格式无效')
  token=line.strip().split()[0]
  if token.startswith('.') and token.lower() not in ('.model','.subckt','.ends'):raise ValueError('本地模型含不支持的命令')
  if not (token.lower().startswith('.') or re.fullmatch(r'[RLCVDIQMJSGBEFHX][A-Za-z0-9_]+',token,re.I) or token.startswith(('+','*'))):
   raise ValueError('本地模型含不支持的元件行')
 return {'subckt':list(subckt),'native':list(native),'name':name,'scope':r['scope'],
         'url':web(r.get('source')),'pdf':web(r.get('datasheet')),'mpn':r['mpn'],
         'evidence':r.get('evidence',[]),'model_grade':r.get('grade') or '已验证的局部模型'}
def source_info(p):
 raw=p.get('sourceMetadata') or {}
 return {'sku':key(p.get('sku') or raw.get('sku')),'mpn':key(raw.get('mpn') or p.get('model_label')),
         'manufacturer':key(raw.get('manufacturer'))}
def restore_verified(g,*,saved=True):
 # Layout, all terminal connections, and unrelated ERC findings remain untouched.
 from sheet_service import binding_preview,apply_candidate,saved_dir
 for pid in [p['id'] for p in g['parts'] if p.get('unresolved')]:
  p=next(p for p in g['parts'] if p['id']==pid);ident=source_info(p);sku=ident['sku'];mpn=ident['mpn']
  if not SKU.fullmatch(sku):continue
  r=models().get(sku)
  if r and (mpn==key(r['mpn']) or mpn in [key(v) for v in r.get('aliases',[])]):
   # The already verified exact ordering code plus exact manufacturer part number is the match key.
   # Supplier brand strings can be localized aliases, not a basis for substituting another part.
   new=bundled(r);new['sku']=sku
   want=r['pin_roles'];nums=p['pin_numbers']
   if len(set(nums))!=len(nums) or set(nums)!=set(want):continue
   expected=list(r.get('port_order') or r.get('ports') or ({'D':['A','K'],'Q':['C','B','E']}.get(r['kind'])) or want.values())
   if len(set(expected))!=len(nums) or set(expected)!=set(want.values()):continue
   # Refuse explicit contradictory symbol role even when the package pad numbers agree.
   if any(str(role).upper() in set(want.values()) and str(role).upper()!=want[n] for role,n in zip(p['pin_roles'],nums)):continue
   # 0-ohm jumpers short only their two external pads. Avoid stamping a redundant zero-volt branch on the same node.
   special=sku=='C100044' and len(set(p['nets']))==1
   removed=set(p.get('unresolved',[]))
   order=[nums.index(next(n for n,v in want.items() if v==role)) for role in expected]
   for key_ in ('pin_numbers','pins','nets'):p[key_]=[p[key_][j] for j in order]
   meta=p.get('sourceMetadata') or {}
   if len(meta.get('pins',[]))==len(order):meta['pins']=[meta['pins'][j] for j in order]
   p.update(kind='TERMINAL' if special else r['kind'],pin_roles=expected,pending_roles=[],sku=sku,model_label=r['mpn'],value=sku,
            model_type=r.get('model_type') or r['kind'],model_scope=r['scope'],unresolved=[])
   if sku=='C412367':
    new['switch_control']=True
    p['model_setting']='0'
   if not special:p['generated']=new
   p['model_evidence']={'source':new['url'],'datasheet':new['pdf'],'scope':new['scope'],'grade':new['model_grade']}
   g['issues']=[e for e in g.get('issues',[]) if e not in removed]
   g['erc']=[e for e in g.get('erc',[]) if not (e.get('objectId')==p.get('editorId') and e.get('message') in removed)]
  elif saved and mpn:
   path=saved_dir()/(sku+'.json')
   if not path.is_file():continue
   try:
    item=json.loads(path.read_text('utf-8'));prod=item['product']
    if key(prod.get('mpn'))!=mpn:continue
    if binding_preview(g,pid,item).get('status')!='ready':continue
    removed=set(p.get('unresolved',[]));g=apply_candidate(g,pid,item)
    g['erc']=[e for e in g.get('erc',[]) if not (e.get('objectId')==p.get('editorId') and e.get('message') in removed)]
   except (ValueError,KeyError,TypeError,OSError):continue
 from contact_models import resolve_contacts
 return resolve_contacts(g)

