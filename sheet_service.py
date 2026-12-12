"""Source lookup, evidence preview, explicit candidate binding and local test fixtures."""
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

from sheet_models import design,evaluate,family
ROOT=Path(__file__).resolve().parent
LAB=ROOT/'datasheet_lab'
def saved_dir():return Path(os.environ.get('RC_LAB_GENERATED_DIR',str(ROOT/'generated_models')))
def snapshots():
    try:
        source=(LAB/'sources.json').read_text('utf8')
    except FileNotFoundError:
        source=(ROOT/'model_lab_samples.json').read_text('utf8')
    return json.loads(source)

def require_bindable_evidence(result):
    spec=result['spec']
    if spec.get('lab_only'):
        raise ValueError('本模型仅用于独立台架，尚未完成物理封装映射')
    if not result['check']['passed'] or spec.get('conflict'):
        raise ValueError('存在证据冲突或测试未通过')
    evidence=spec.get('pdf_evidence') or []
    if spec['kind'] in ('D','Q') and evidence and any(
            row.get('temperature_C')!=25 or row.get('column')!=('max' if spec['kind']=='D' else 'range')
            or not row.get('table_header') for row in evidence):
        raise ValueError('旧版手册模型缺少列或温度证据，请重新核对 PDF')


def save_local(result):
    require_bindable_evidence(result)
    code=result['product']['code']
    manual=result['product'].get('manual_only') is True
    pattern=r'PDF_[A-F0-9]{16}' if manual else r'C\d+'
    if not re.fullmatch(pattern,code):raise ValueError('无效型号标识')
    if manual:result={'manual_record':result['manual_record']}
    folder=saved_dir();folder.mkdir(exist_ok=True,parents=True)
    tmp=folder/(code+'-'+uuid.uuid4().hex+'.tmp');target=folder/(code+'.json')
    tmp.write_text(json.dumps(result,ensure_ascii=False,indent=1),'utf8');tmp.replace(target)

def restore_local(graph):
    loaded={}
    copied=False
    for part in graph['parts']:
        sku=part.get('sku')
        if not part.get('unresolved') or not sku or not re.fullmatch(r'C\d+',sku):continue
        if sku not in loaded:
            path=saved_dir()/(sku+'.json')
            try:loaded[sku]=json.loads(path.read_text('utf8'))
            except (OSError,ValueError):loaded[sku]=None
        if loaded[sku] is None:continue
        if not copied:
            graph=copy.deepcopy(graph)
            copied=True
        try:_bind(graph,part['id'],loaded[sku])
        except (ValueError,KeyError,TypeError):pass
    return graph

def lookup(query):
    query=str(query).strip()
    if re.fullmatch(r'https://item\.szlcsc\.com/\d+\.html',query):
        from shop_evidence import fetch_product
        return fetch_product(query)
    found=[p for p in snapshots() if query.upper() in (p['code'],p['mpn'].upper())]
    if len(found)==1:return found[0]
    if len(found)>1:raise ValueError('多个品牌或封装匹配，请选择立创料号')
    if re.fullmatch(r'C\d+',query,re.I):
        from shop_evidence import fetch_by_code
        return fetch_by_code(query.upper())
    raise ValueError('当前索引未定位该型号，请粘贴对应立创商城商品页，或输入立创 C 料号')

def execute(p,ai=False,pdf=None):
    if ai:
        from model_reader import evidence_build
        spec,review=evidence_build(p)
    else:
        spec=design(p);review={'model':'未调用','decision':'直接按来源参数构建'}
    if pdf is not None:
        from pdf_fit import refine
        spec,test=refine(p,spec,pdf)
        if ai:
            from model_reader import choose
            citations=[f"p{q['page']} {q['quote']}" for q in spec['pdf_evidence']]
            review['pdf_reading']=choose('找出 '+p['mpn']+' 的'+('10 mA 正向压降' if spec['kind']=='D' else '有明确偏置条件的电流增益范围'),citations)
    else:test=evaluate(spec)
    if p['code']=='C2836082' and pdf is None:spec['conflict']='商城 hFE 与同料号手册给出的 50 mA 条件范围不同，请用 PDF 重新拟合'
    if p['code']=='C111205' and pdf is None:spec['conflict']='商城单点模型在 PDF 10 mA 留出点超限，请用 PDF 重新拟合'
    return {'product':p,'spec':spec,'check':test,'reader':review}

def binding_preview(graph, part_id, result):
    """Use the actual bind checks on a copy. Never persist, change the board or run a solver."""
    if graph is None:
        return {'status':'expired','reason':'原工程已关闭或会话已过期。回到工作台重新导入，再从该元件进入。'}
    try:
        trial=apply_candidate(graph,part_id,result)
    except ValueError as exc:
        return {'status':'blocked','reason':str(exc)}
    part=next(p for p in trial['parts'] if p['id']==part_id)
    preview = {'status':'needs_pins' if part.get('pending_roles') else 'ready',
               'ref':part['ref'], 'roles':part.get('pending_roles',[])}
    if preview['status']=='ready':
        matches = matching_parts(graph, part_id, result)
        if len(matches)>1:
            preview['batch'] = {
                'refs':[p['ref'] for p in matches],
                'revision':batch_revision(graph, matches),
                'pins':dict(zip(part['pin_numbers'],part['pin_roles'])),
                'sku':part['sku'],
                'package':part['sourceMetadata']['package'],
            }
    return preview


def matching_parts(graph, part_id, result):
    """Only unbound D/Q instances with the same physical pin mapping can share a card."""
    spec=result['spec']
    if spec['kind'] not in ('D','Q') or spec.get('lab_only'):
        return []
    target=next((p for p in graph['parts'] if p['id']==part_id),None)
    if target is None:
        return []

    def signature(part):
        meta=part.get('sourceMetadata') or {}
        if not part.get('unresolved') or part.get('generated') or part.get('pending_roles'):
            return None
        if part['kind'] not in ('UNSUPPORTED',spec['kind']):
            return None
        identity=(part.get('sku'),meta.get('manufacturer'),meta.get('mpn'),meta.get('package'))
        if not all(identity) or meta.get('sku')!=identity[0]:
            return None
        numbers=part['pin_numbers']
        roles=part['pin_roles']
        if len(numbers)!=len(set(numbers)) or not all(numbers) or len(numbers)!=len(roles):
            return None
        if sorted(roles)!=sorted(spec['ports']) or len(part['nets'])!=len(roles):
            return None
        physical=meta.get('pins',[])
        if len(physical)!=len(numbers) or any(pin.get('nc') for pin in physical):
            return None
        if any(pin.get('number')!=number for pin,number in zip(physical,numbers)):
            return None
        if not re.fullmatch(r'C[1-9]\d*',identity[0]):
            return None
        return identity,sorted(zip(numbers,roles))

    expected=signature(target)
    if not expected:
        return []
    return [p for p in graph['parts'] if signature(p)==expected]


def batch_revision(graph, matches):
    version=graph.get('simulation_sha256') or graph.get('source_sha256')
    payload=json.dumps([version,[p['id'] for p in matches]],ensure_ascii=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def apply_matching(graph, part_id, result, revision):
    matches=matching_parts(graph, part_id, result)
    if len(matches)<2 or revision!=batch_revision(graph,matches):
        raise ValueError('工程或候选范围已变化，请重新生成绑定预览')
    updated=copy.deepcopy(graph)
    for part in matches:
        _bind(updated,part['id'],result)
    return updated,[part['ref'] for part in matches]


def apply_candidate(graph,part_id,result):
    return _bind(copy.deepcopy(graph),part_id,result)


def _bind(g,part_id,result):
    s=result['spec'];prod=result['product']
    require_bindable_evidence(result)
    index=next((i for i,p in enumerate(g['parts']) if p['id']==part_id),None)
    if index is None:raise ValueError('工程元件不存在')
    part=copy.deepcopy(g['parts'][index])
    manual=prod.get('manual_only') is True
    kind=s['kind']
    original_kind=part['kind']
    if part.get('value') and not part.get('unresolved') and not part.get('generated'):
        raise ValueError('该元件已有绑定')
    if original_kind in ('R','C') and (not manual or original_kind!=kind):
        raise ValueError('该元件已有绑定')
    if manual and original_kind in ('R','C','D','Q','M','L','U') and kind!=original_kind:
        raise ValueError('手册器件类型与图纸符号不一致')
    keys=part.get('identities',[])
    expected=(part.get('sourceMetadata') or {}).get('mpn')
    normalize=lambda v:re.sub(r'[\s]+',' ',re.sub(r'\(RANGE:[^)]*\)$','',str(v or '').strip(),flags=re.I)).upper()
    if manual:
        identified=[expected] if expected else keys
        if normalize(prod['mpn']) not in {normalize(v) for v in identified if v}:
            raise ValueError('手册型号与图纸厂商型号不一致，请先核对原理图元件属性')
    else:
        if part.get('sku') and prod['code']!=part['sku']:raise ValueError('立创料号与实例不符')
        if expected and normalize(prod.get('mpn'))!=normalize(expected):
            raise ValueError('图纸厂商型号与商品页不一致，不能绑定模型')
        if not part.get('sku') and prod['mpn'].upper() not in (str(x).upper() for x in keys):
            raise ValueError('元件型号与商品不符')
    if s['kind'] in ('ADC','NTC','SW','OP','OSC','CONN','LOGIC') or (s['kind']=='COMP' and prod['attrs'].get('比较器数') not in ('1','单路')):
        raise ValueError('此模型有归一化端口、虚拟端口或通道简化，请在专用测试台使用。尚未核对封装映射')
    required=s['ports']
    if len(required)!=len(part['nets']):raise ValueError('元件引脚数与候选模型不符')
    if s.get('switch_control'):
        pins=s['pin_roles']
        actual=dict(zip(part['pin_numbers'],part['pin_roles']))
        if actual!=pins:raise ValueError('开关焊盘编号或功能脚位与已核对的型号不同，不能绑定')
    passive=manual and kind in ('R','C','L')
    part['kind']=kind if kind in ('D','Q') or passive and kind in ('R','C') else 'X'
    part['value']=str(s['nominal_value']) if passive and kind in ('R','C') else prod['code']
    part['model_type']=s['native'][0].split()[2] if s['native'] else 'SUBCKT'
    part['generated']={'subckt':s['lib'],'native':s['native'],'name':s['name'],'scope':s['scope'],
                       'sku':prod['code'],'mpn':prod['mpn'],'url':prod['url'],'pdf':prod['pdf'],'evidence':s['evidence'],
                       'pdf_evidence':s.get('pdf_evidence',[]),'pdf_sha256':s.get('pdf_sha256'),'manual_evidence':s.get('manual_evidence',[]),'evidence_sha256':prod['sha256']}
    if s.get('switch_control'):
        part['generated']['switch_control']=True
        part.update(model_label=prod['mpn'],model_setting='0',model_scope=s['scope'])
    if passive:
        part['pending_roles']=[]
    elif sorted(part['pin_roles'])==sorted(required):
        order=[part['pin_roles'].index(r) for r in required]
        for key in ('pin_roles','pins','pin_numbers','nets'):part[key]=[part[key][i] for i in order]
        meta=part.get('sourceMetadata')
        if meta and len(meta.get('pins',[]))==len(order):meta['pins']=[meta['pins'][i] for i in order]
        part['pending_roles']=[]
    else:part['pending_roles']=required
    g['issues']=[m for m in g['issues'] if m not in part['unresolved']]
    removed=set(part['unresolved'])
    g['erc']=[e for e in g.get('erc',[]) if not (e.get('objectId')==part.get('editorId') and e.get('message') in removed)]
    part['unresolved']=[]
    g['parts'][index]=part
    return g
