"""Cross-check displayed schematic values against supplier metadata, without editing either."""
import math
import re

from circuit import magnitude
from .evidence import numeric,unit_text

PATTERNS={
 'R':r'(?:\d+(?:\.\d+)?|\.\d+)\s*[GMKkmunp]?\s*(?:Ω|[Oo]hms?|[rR])',
 'C':r'(?:\d+(?:\.\d+)?|\.\d+)\s*[munp]?\s*[fF]\b',
 'L':r'(?:\d+(?:\.\d+)?|\.\d+)\s*[munp]?\s*[hH]\b',
 'OSC':r'(?:\d+(?:\.\d+)?|\.\d+)\s*[GMKk]?\s*[Hh][Zz]\b'}
UNITS={'R':'Ω','C':'F','L':'H','OSC':'Hz'}


def value(s,kind):
    s=unit_text(str(s or '')).strip()
    if kind in ('R','C'):
        if kind=='R' and re.fullmatch(r'0+(?:\.0+)?\s*[RrΩ]?',s):
            return 0.
        return magnitude(s,kind)
    if kind=='L':
        return numeric(re.sub('[hH]$','H',s),'H')
    return numeric(re.sub('[hH][zZ]$','Hz',s),'Hz')


def parse_display(p):
    displayed=unit_text(p.get('value','')).strip()
    if p['kind'] in ('R','C','L'):
        kind=p['kind']
    elif re.fullmatch(PATTERNS['OSC'],displayed):
        kind='OSC'
    elif re.fullmatch(PATTERNS['L'],displayed) and len(p['nets'])==2:
        kind='L'
    elif re.fullmatch(PATTERNS['R'],displayed) and len(p['nets'])==2:
        kind='R'
    else:
        return None
    try:
        return kind,value(displayed,kind)
    except (ValueError,TypeError,OverflowError):
        return None


def compare(g):
    rows=[]
    board=g.get('board_evidence',{}).get('components',{})
    for p in g['parts']:
        pair=parse_display(p)
        if not pair:
            continue
        kind,actual=pair
        meta=p.get('sourceMetadata') or {}
        desc=unit_text(meta.get('description') or '')
        proofs=[]
        hit=re.match(r'^\s*('+PATTERNS[kind]+')',desc)
        if hit:
            proofs.append(dict(value=hit[1],source='原图器件说明',level=meta.get('provenance',{}).get('description','unknown')))
        item=board.get(p['ref'])
        if item and item.get('value') and (item.get('mpn') or item.get('source')=='instance'):
            proofs.append(dict(value=item['value'],source='板上关联器件',level=item.get('source','unknown')))
        sources=[]
        for info in proofs:
            try:
                converted=value(info['value'],kind)
            except (ValueError,TypeError,OverflowError):
                continue
            if math.isclose(converted,actual,rel_tol=1e-6,abs_tol=1e-20):
                continue
            sources.append(info|dict(numeric=converted))
        if not sources:
            continue
        rows.append(dict(id=p['id'],ref=p['ref'],kind=kind,nominal=p['value'],numeric=actual,unit=UNITS[kind],
           mpn=meta.get('mpn'),sku=p.get('sku'),manufacturer=meta.get('manufacturer'),
           board=item,alternatives=sources,nets=p['nets'],page=p.get('pageId'),
           classification='instance' if any(s.get('level')=='instance' for s in sources) else 'library',
           ratio=sources[0]['numeric']/actual if actual else None))
    return rows


def alternative_map(g):
    return {x['id']:x for x in compare(g) if len({v['numeric'] for v in x['alternatives']})==1}


def compare_cases(g,params):
    from .measurements import wave
    from chip_models import positive
    entries=compare(g)
    if not entries:
        raise ValueError('当前工程没有可复核的标称值差异')
    rows=[];cases=[]
    reference=positive(params.get('supply_V',3.3),.1,30)
    cap=positive(params.get('c_pF',12),.1,1e4)
    source=positive(params.get('source_ohm',50),.1,1e5)
    for x in entries:
        a=x['numeric'];b=x['alternatives'][0]['numeric']
        if not min(a,b)>0:
            continue
        if x['kind']=='R':
            val=lambda r:math.log(9)*(source+r)*cap*1e-12
            metric='固定电容，10–90% 上升时间 / s'
        elif x['kind']=='C':
            val=lambda c:source*c
            metric='固定源阻抗，时间常数 / s'
        elif x['kind']=='L':
            val=lambda l:reference/l
            metric='给定端电压，初始电流斜率 / A/s'
        else:
            val=lambda hz:1/hz
            metric='标称振荡周期 / s'
        rows.append(dict(ref=x['ref'],id=x['id'],metric=metric,nominal=val(a),alternative=val(b),
                         before=x['nominal'],after=x['alternatives'][0]['value'],ratio=val(b)/val(a)))
    # One fixed electrical comparison per distinct R/C pair. Only the named value changes.
    tested=set()
    for x in entries:
        if x['kind'] not in ('R','C') or len(cases)>=12:
            continue
        a=x['numeric'];b=x['alternatives'][0]['numeric']
        if (x['kind'],a,b) in tested or min(a,b)<=0:
            continue
        tested.add((x['kind'],a,b))
        for val,label in [(a,'原图'),(b,'待核型号')]:
            r,c=(source+val,cap*1e-12) if x['kind']=='R' else (source,val)
            tau=r*c
            case=wave([f'Vdrive src 0 {reference}',f'R1 src out {r:.14g}',f'C1 out 0 {c:.14g} IC=0'],
                      {'out':'output_V'},7*tau,tau/100,initial=True,name=x['ref']+' · '+label)
            case['metrics'].update(tau_s=tau,r_ohm=r,c_F=c)
            cases.append(case)
    return dict(title='同一位号的参数差异复核',status='review',task=params,alternatives_by_part=entries,comparisons=rows,
                cases=cases,diagnosis=f'找到 {len(entries)} 个实例的图纸数值与关联资料不同。未自动调整模型、装配或 BOM。',
                scope=['默认复跑使用图纸标称值。关联器件库的默认属性不等于实际焊接值。请依据采购单、BOM 和实测确认。',
                'R/C 对比使用固定源阻抗、供电与电容的独立等效台架。没有把元件间的趋势对比当作整机结果。'])
