"""Bring public evidence, raw schematic values and explicit assumptions into the same review flow."""
from hashlib import sha256
import math
import re

from . import citations,web_reader
from .evidence import now,unit_text,numeric
from .inventory import identity,infer,norm,digest
from .templates import TYPES,parameters

# Bounds are separate test scenarios. A supply rating is never an operating point.
BOUND_KEYS={'ron','r','rw','rout','vth','vf','drop','ref','cold','cin','rin','dcr','esr','cj','threshold'}
PAIR_TYPES={'D','SCHOTTKY','LED','DIODE_ARRAY','ZENER','TVS'}
TRUSTED_COLUMNS={'typ','nominal'}
EXTREME=r'absolute\s+max|绝对最大|极限额定|最大额定|耐压|破坏电压|maximum ratings'
MISSING={
    'LDO':['固定输出电压','负载对应压差','限流值'],'LDO_EN':['输出电压','使能极性及门限','限流值与压差'],
    'CONN':['针脚对应关系','单触点接触电阻','配对端或外部负载'],'SW':['触点接法','常开或常闭状态','接触电阻'],
    'D':['同一工况的正向电压和电流','额外独立工作点'],'LED':['颜色及型号','正向电压及测试电流'],
    'RAIL_LOAD':['同一电源域、同一模式下的供电电压及电流'],'MCU':['供电条件','输入电容或输入阻抗','需要运行的固件及外设条件'],
    'OP':['增益带宽积','压摆率','供电和负载范围'],'XTAL':['标称频率','ESR','运动电容或等效参数'],
    'REG_FB':['反馈基准','反馈上下臂实际阻值'],'JUMPER':['是否装配','是否允许连接两个电源域','闭合电阻'],
    'BEAD':['指定频点的阻抗','直流电阻'],'MODULE':['准确型号及厂商','模块功能','需要验证的端口与工况'],
    'PUMP':['电荷泵变换比例','指定条件下的输出电阻','飞跨电容及频率'],
}


def missing_for(kind):
    return MISSING.get(kind) or [v['label']+(' / '+v['unit'] if v['unit'] else '') for v in TYPES[kind]['fields'].values()][:4]


def instructions(kind):
    needs='、'.join(missing_for(kind))
    return [f'上传同型号手册、参数表或截图，优先提供{needs}。',f'在“填写参数”中核对{needs}，修改后重新试算。',
            '在“替代件”中输入完整型号或 C 料号，核对引脚、工作范围与外围差异。']


def short(text,n=180):
    return ' '.join(text.split())[:n] if isinstance(text,str) else ''


def same_part(a,b):
    return bool(a and b and norm(a)==norm(b))


def same_value(a,b):
    return math.isclose(a,b,rel_tol=1e-6,abs_tol=1e-18)


def schematic_value(part):
    """A board value is a design input, not a manufacturer specification."""
    kind=infer(part)
    raw=unit_text(part.get('value','')).strip()
    if not raw or norm(raw) in ('NC','DNP','DNI','N/C'):
        return None
    vals={}
    warnings=[]
    if kind=='BEAD':
        m=re.fullmatch(r'(\d+(?:\.\d+)?)\s*([kK]?)\s*(?:R|Ω)?\s+(\d+(?:\.\d+)?)\s*([kKM]?)\s*[Hh][Zz]',raw)
        if m:
            kind='FERRITE_Z'
            vals={'z':float(m[1])*(1000 if m[2] else 1),'freq':numeric(m[3]+m[4]+'Hz','Hz')}
    elif kind=='R' and len(part['nets'])==2:
        m=re.fullmatch(r'(\d+(?:\.\d+)?)\s*([kKMmu]?)\s*(?:[RrΩ]|[Oo]hms?)?(?:\s+[±]?\d+(?:\.\d+)?%)?',raw)
        if m and float(m[1])>0:
            vals={'r':numeric(m[1]+m[2]+'Ω','Ω')}
    elif kind in ('C','L') and len(part['nets'])==2:
        unit='H' if kind=='L' else 'F'
        if re.fullmatch(r'\d+(?:\.\d+)?\s*[umnp]?['+unit+unit.lower()+']',raw):
            vals={kind.lower():numeric(raw[:-1]+unit,unit)}
    elif kind=='XTAL' and re.fullmatch(r'\d+(\.\d+)?\s*[kKM]?[hH][zZ]',raw):
        kind='XTAL_F'
        vals={'freq':numeric(raw[:-2]+'Hz','Hz')}
    if not vals:
        return None
    parameters(kind,vals)
    return dict(kind=kind,source='原理图标称值',mpn=identity(part)['mpn'],params=vals,grade='schematic',
        rows={k:[dict(page='原图',line='Value',quote=raw,token=raw,key=k,value=v,column='nominal')] for k,v in vals.items()},
        warnings=['只使用原图标称值，未验证厂商型号、容差和寄生参数。',*warnings],conflicts=[])


def lead(source,public,folder,refresh,catalog_product=None):
    url=citations.link(source.get('url'))
    if not url:
        return None,{},b''
    facts=source.get('facts') if isinstance(source.get('facts'),list) else []
    name=short(source.get('mpn'),85)
    match=source.get('match')
    if match not in ('exact','series','equivalent','other'):
        match='other'
    info=dict(url=url,mpn=name,brand=short(source.get('brand'),70),claim=match,located=False,
              identity_hit=None,download='no_facts',facts=[],time=now())
    doc={};raw=b''
    if facts and match!='other':
        try:
            raw=citations.material(url,folder,refresh)
            doc=citations.parse(raw,[x.get('page') for x in facts[:5] if isinstance(x,dict)])
            hit=citations.product_match(public.get('mpn') or public.get('sku'),doc)
            if (not hit and catalog_product and public.get('sku') and catalog_product.get('sku')==public['sku']
                    and same_part(catalog_product.get('mpn'),name)):
                # Generic schematic labels (e.g. LEDs) often carry a real SKU but no orderable MPN.
                mapped=citations.product_match(name,doc)
                if mapped:
                    info['product_link']=catalog_product
                    hit=mapped
            info.update(download='ok',sha256=sha256(raw).hexdigest(),identity_hit=hit)
        except Exception as exc:
            info.update(download='unavailable',detail=str(exc)[:140] if isinstance(exc,ValueError) else '暂时未能读取原文。')
    return info,doc,raw


def fact_row(fact,kind,doc):
    if not isinstance(fact,dict):
        raise ValueError('记录格式不符')
    key=short(fact.get('key'),30)
    field=TYPES[kind]['fields'].get(key)
    if not field:
        raise ValueError('字段与模型类型不符')
    token=short(fact.get('token'),48)
    column=short(fact.get('column'),15)
    raw=short(fact.get('quote'),320)
    condition=short(fact.get('condition'),215)
    page=fact.get('page')
    if type(page)!=int or not 0<=page<=10000:
        raise ValueError('页码无效')
    if column not in ('typ','nominal','min','max','test','unknown','range'):
        raise ValueError('数值性质不明')
    rating=raw+' '+re.sub(r'(?:非|不是|并非|并不是)绝对最大额定值','',condition)
    if re.search(EXTREME,rating,re.I):
        raise ValueError('极限额定值不能代入正常模型')
    if not raw or not token or not citations.has_token(raw,token):
        raise ValueError('引文与数值或单位不符')
    value=citations.token_value(token,field['unit'])
    if kind=='PMOS' and key=='vth':
        value=abs(value)
    parameters(kind,{key:value})
    if kind=='CONN' and key=='r' and (not re.search(r'接触电阻|接触阻抗|接觸電阻|contact.{0,65}?(?:resistance|impedance)',raw+' '+condition,re.I)
            or re.search(r'characteristic impedance|特性阻抗|阻抗匹配',raw,re.I)):
        raise ValueError('连接器只接受单触点电阻，不能将标称特性阻抗代入接触电阻。')
    if key=='target' and kind in ('PMIC','BUCK','BOOST','CHARGE') and re.search(
              r'example|application|adjustable|反馈分压|可调|示例|参考电路',raw+' '+condition,re.I):
        raise ValueError('应用示例或可调范围不能充当固定输出')
    if key in ('c','l') and kind in ('XTAL','XTAL_F','CER') and not re.search(r'motional|运动电容|运动电感|动态电容',raw,re.I):
        raise ValueError('不能用负载电容替代运动电容')
    if key in ('closed','side','open','active','enabled','trip') and field['integer']:
        raise ValueError('接线和状态须由用户确认')
    if key=='vdd' and column not in ('nominal','typ','test'):
        raise ValueError('不能将供电范围端点用作工作电压')
    if key in ('limit','iq') and kind!='RAIL_LOAD' and re.search(r'sleep|shutdown|standby|休眠|待机|关断',raw+' '+condition,re.I):
        raise ValueError('该电流只适用于待机或关断模式')
    point=citations.locate(doc,dict(key=key,quote=raw,page=page,token=token),field) if doc else None
    return dict(key=key,token=token,quote=raw,page=page,line=(point or {}).get('line','待核'),
                column=column,unit=field['unit'],value=value,condition=condition,location=point)


def bjt_gain_band(rows):
    # A -40 part can carry a different hFE range than the ungraded device at the same bias.
    # Only pair bounds explicitly labeled at the same current and collector voltage.
    def bias(row):
        text=citations.clean(row['quote']).replace('_','')
        ic=re.search(r'\bIC\s*=\s*([-+]?\d+(?:\.\d+)?\s*[munµu]?A)\b',text,re.I)
        vce=re.search(r'\bVCE\s*=\s*([-+]?\d+(?:\.\d+)?\s*[m]?V)\b',text,re.I)
        if not ic or not vce:
            return None
        try:
            return numeric(ic[1],'A'),numeric(vce[1],'V')
        except ValueError:
            return None
    pairs=[]
    for lo in rows.get('beta',[]):
        if lo['column']!='min' or not bias(lo):
            continue
        for hi in rows['beta']:
            if (hi['column']!='max' or lo['page']!=hi['page'] or lo['value']>=hi['value'] or bias(lo)!=bias(hi)
                or lo['condition']!=hi['condition'] and lo['quote']!=hi['quote']
                or not citations.has_token(lo['quote'],hi['token']) or not citations.has_token(hi['quote'],lo['token'])):
                continue
            ic,vce=bias(lo)
            if not (0<abs(ic)<50 and 0<abs(vce)<500):
                continue
            pairs.append(dict(lower=lo,upper=hi,current_A=ic,vce_V=vce))
    if not pairs:
        return None
    points={(p['current_A'],p['vce_V'],p['lower']['value'],p['upper']['value']) for p in pairs}
    return pairs[0] if len(points)==1 else None


def select_values(kind,rows):
    """Keep paired measurements together. Upper/lower bounds are separately labelled stress scenarios."""
    chosen={};assumed=[];conflicts=[];bound=[]
    for key,items in rows.items():
        candidates=[r for r in items if r['column'] in TRUSTED_COLUMNS or
                    (r['column']=='test' and key in ('current','vdd','freq','iq'))]
        if not candidates and key in BOUND_KEYS:
            candidates=[r for r in items if r['column'] in ('min','max')]
            if len(candidates)>1 and {r['column'] for r in candidates}=={'min','max'}:
                candidates=[r for r in candidates if r['column']=='max']
            if candidates:
                bound.append(key)
        if not candidates:
            continue
        if len({r['value'] for r in candidates})>1:
            conflicts.append(key+' 存在多组工况或不同数值，请选择适用列。')
            continue
        chosen[key]=next((r for r in candidates if r['location']),candidates[0])
    if kind in ('Q','PNP') and 'beta' not in chosen:
        pair=bjt_gain_band(rows)
        if pair:
            chosen['beta']=pair['lower']
            bound.append('beta')
    if kind in PAIR_TYPES:
        a,b=chosen.get('vf'),chosen.get('current')
        if a or b:
            if not (a and b and (a['quote']==b['quote'] or
                         (a['page']==b['page'] and citations.has_token(a['quote'],b['token'])))):
                for k in ('vf','current'):
                    chosen.pop(k,None)
                conflicts.append('压降与测试电流未在同一工作点配对，未代入。')
    if kind=='RAIL_LOAD':
        a,b=chosen.get('vdd'),chosen.get('iq')
        if b and not a and b.get('location') and b['column'] in TRUSTED_COLUMNS:
            conflicts.append('资料只给出该模式的工作电流，未明确同一工作点的电压。电压只能作为待确认的仿真假设。')
        elif not a or not b or not (a['quote']==b['quote'] or citations.has_token(b['quote'],a['token']) or
                    (a['page']==b['page'] and a['page']>0 and a['condition'] and
                     (a['condition']==b['condition'] or citations.has_token(b['condition'],a['token'])))):
            chosen={}
            conflicts.append('缺少同一工作状态和电源域的一对电压、电流。')
    if kind=='REG_FB' and 'vref' not in chosen:
        chosen={}
    if kind in ('XTAL_F','FERRITE_Z') and 'freq' not in chosen:
        chosen={}
    return chosen,conflicts,[k for k in bound if k in chosen]


def scrutinize(result,public,folder=None,refresh=False,secondary=None,catalog_product=None):
    """Never execute AI-generated SPICE. Compile only the selected typed fields against local recipes."""
    proposal=result['proposal']
    kind=proposal['kind']
    audit=dict(kind=kind,receipt=result['receipt'],cached=result.get('cached',False),searched_at=result.get('searched_at'),
               scope=short(proposal.get('scope')),missing=short(proposal.get('missing')),query=public,sources=[])
    entries=[]
    for src in proposal.get('sources',[])[:2]:
        if not isinstance(src,dict):
            continue
        info,doc,raw=lead(src,public,folder,refresh,catalog_product)
        if not info:
            continue
        audit['sources'].append(info)
        hits={}
        if not isinstance(src.get('facts'),list):
            continue
        for f in src['facts'][:5]:
            try:
                row=fact_row(f,kind,doc)
                if not row['location'] and secondary and secondary['url']!=info['url']:
                    checked=citations.locate(secondary['doc'],row|dict(page=0),TYPES[kind]['fields'][row['key']])
                    if checked:
                        row.update(location=checked,line=checked['line'],page=checked['page'],cited_page=f.get('page'),
                                   corroboration=dict(url=secondary['url'],sha256=secondary['sha256']))
                        info['corroboration']=dict(url=secondary['url'],sha256=secondary['sha256'],
                            identity_hit=citations.product_match(public.get('mpn') or public.get('sku'),secondary['doc']))
                if row['location']:
                    raw_basis=citations.material(secondary['url'],folder) if row.get('corroboration') else raw
                    column=citations.table_column(raw_basis,row,TYPES[kind]['fields'][row['key']])
                    if column:
                        row['table_column']=column
                        if column['column']!=row['column']:
                            row['claimed_column']=row['column']
                            row['column']=column['column']
                hits.setdefault(row['key'],[]).append(row)
                info['facts'].append(row)
                table=row.get('table_column') or {}
                # If a claimed typical is actually a bound, preserve it and recover the adjacent explicit typical.
                if (row.get('claimed_column')=='typ' and row['column'] in ('min','max') and
                        'typ' in table.get('cells',{}) and row['key'] not in ('vdd','current')):
                    typ=table['cells']['typ']+re.sub(r'^'+citations.NUMBER,'',citations.clean(row['token']))
                    new_value=citations.token_value(typ,row['unit'])
                    parameters(kind,{row['key']:new_value})
                    if citations.has_token(row['location']['quote'],typ):
                        fixed=row|dict(column='typ',value=new_value,token=typ,corrected_from=row['token'],
                                       quote=row['location']['quote'],condition=re.split(r'最大值|最小值|上限|下限|MAX\b|MIN\b',
                                         row['condition'],flags=re.I)[0]+'。按同一行的典型列修订，未据此推断上限。')
                        hits[row['key']].append(fixed)
                        info['facts'].append(fixed)
            except (ValueError,TypeError,ArithmeticError) as exc:
                info['facts'].append(dict(rejected=str(exc)[:105],key=short(f.get('key'),30) if isinstance(f,dict) else '',
                     token=short(f.get('token'),48) if isinstance(f,dict) else ''))
        if info['claim']=='other':
            continue
        selected,conflicts,bound=select_values(kind,hits)
        if not selected:
            if conflicts:
                info['gaps']=conflicts
            continue
        model_kind=kind
        if kind in ('PMIC','LDO','LDO_EN','REF') and 'target' in selected:
            regulator_text=' '.join(str(selected['target'].get(k,'')) for k in ('quote','condition','location'))
            if re.search(r'并联稳压|shunt regulator|shunt regulated',regulator_text,re.I):
                model_kind='VDD_SHUNT'
                selected={'target':selected['target']}
                bound=[key for key in bound if key=='target']
        if kind=='MONITOR' and 'ref' in selected and 'bits' in selected:
            ref=selected['ref']
            line=citations.clean((ref.get('location') or {}).get('quote',''))
            if ref['column']=='max' and re.search(r'shunt.*input range|分流.*输入范围',line,re.I) and re.search(r'[-−]\s*\d',line):
                # A bipolar range is a converter scale, not a typical operating voltage.
                model_kind='SIGNED_ADC'
                bound=[key for key in bound if key!='ref']
        params={k:v['value'] for k,v in selected.items()}
        beta_band=None
        if kind in ('Q','PNP') and 'beta' in bound:
            pair=bjt_gain_band(hits)
            beta_band=dict(minimum=pair['lower']['value'],maximum=pair['upper']['value'],
                   current_A=pair['current_A'],vce_V=pair['vce_V'],page=pair['lower']['page'],
                   located=bool(pair['lower']['location'] and pair['upper']['location']))
            if not beta_band['located']:
                selected['beta']=selected['beta']|dict(location=None)
        located=[k for k,v in selected.items() if v['location']]
        info['located']=bool(located)
        proof=info.get('corroboration',{})
        covers_part=all((proof if row.get('corroboration') else info).get('identity_hit') for row in selected.values())
        selected_family=info['claim']=='series'
        exact=bool(covers_part and info['claim']=='exact' and (
            same_part(info['mpn'],public['mpn']) if public.get('mpn') else public.get('sku')))
        if any(row.get('corroboration') for row in selected.values()):
            info['uses_alternate']=True
        family=not exact
        missing=sorted(set(selected)-set(located))
        grade='ai_located' if not missing and exact else 'ai_partial' if located else 'ai_lead'
        warnings=['AI 建议仅覆盖所列工作点。已定位只表示原文找到型号、参数或表格片段，仍需核对表头、温度和订货后缀。']
        if audit['scope']:
            warnings.append('AI 建议范围 · '+audit['scope'])
        if beta_band:
            warnings.append(f"同一工作点的 hFE 范围为 {beta_band['minimum']:g} 到 {beta_band['maximum']:g}，"
                 f"测试条件为 VCE={beta_band['vce_V']:g} V、IC={beta_band['current_A']:g} A。"
                 '低端用作初始试算，高低两端用于演示分散性。SPICE 的 BF 仅近似直流增益。')
        if missing:
            conflicts.append('以下数值未能在可读取的原文中重新定位，仅作待核线索。'+'、'.join(missing))
        if family:
            conflicts.append('手册中出现订货型号，但参数仅适用于系列或泛用工况，需核对型号行及封装。'
                if covers_part and selected_family else '尚未在引用文件中核对完整订货型号或公开料号，请核对系列、厂商及封装。')
        if bound:
            conflicts.append('以下字段使用边界工况，不能当作典型值。'+'、'.join(bound))
        for k,row in selected.items():
            if row.get('corrected_from') or row.get('claimed_column') and row['claimed_column']!='unknown':
                conflicts.append(k+' 的 AI 列标注和 PDF 坐标不一致，已按表头位置修正，请人工核对。')
        if audit['missing']:
            warnings.append('待补资料 · '+audit['missing'])
        # Big MOSFET and diode sweeps use an explicit prior. Never silently turn a fit into another measurement.
        assumed=[]
        if kind in PAIR_TYPES and 'vf' in params and 'current' in params and 'rs' not in params:
            params['rs']=min(.2,.1*params['vf']/params['current'])
            assumed.append('rs')
            warnings.append('串联电阻按单点初值估算，不能据此推断其他电流、温度或开关速度。')
        try:
            parameters(model_kind,params)
        except ValueError as exc:
            info['gaps']=[str(exc)]
            continue
        entries.append(dict(source={'ai_located':'AI 检索 · 已定位原文','ai_partial':'AI 检索 · 待核型号或缺行',
                   'ai_lead':'AI 检索 · 原文待核'}[grade],grade=grade,mpn=info['mpn'] or public.get('mpn'),
            kind=model_kind,params=params,manufacturer=info['brand'],url=info['url'],sha256=info.get('sha256'),
            family_only=family,conflicts=conflicts,warnings=warnings,rows=hits,confirmed_fields=located,
            unlocated_fields=missing,bound_fields=bound,assumed=assumed,ai_receipt=result['receipt'],
            gain_band=beta_band,rail_notes=rail_references(doc,info['mpn']) if model_kind=='VDD_SHUNT' else {},
            conflict_fields=[k for k,r in selected.items() if r.get('corrected_from') or
                (r.get('claimed_column') and r['claimed_column']!='unknown')],
            identity_hit=info.get('identity_hit'),product_link=info.get('product_link'),corroboration=proof,claimed_match=info['claim'],source_query=public))
    return audit,entries


def engineering(value,unit):
    if unit in ('Hz','Ω','A','V','F','H') and value:
        for factor,prefix in ((1e9,'G'),(1e6,'M'),(1e3,'k'),(1,''),(.001,'m'),(1e-6,'µ'),(1e-9,'n'),(1e-12,'p')):
            if abs(value)>=factor*.999999999:
                return f'{value/factor:.7g} {prefix}{unit}'
    return f'{value:.7g} {unit}'.strip()


def crosscheck(entries):
    """Show each discrepancy once per quantity, retaining the full source record with each value."""
    compatible=[{'D','SCHOTTKY'},{'LDO','LDO_EN'},{'XTAL_F','OSC'}]
    for one in entries:
        if not one.get('grade','').startswith('ai_') and one.get('grade')!='schematic':
            continue
        for key,value in one.get('params',{}).items():
            if key in one.get('assumed',[]):
                continue
            others=[other for other in entries if (other['kind']==one['kind'] or
                     any({one['kind'],other['kind']}<=s for s in compatible)) and
                     key in other.get('params',{}) and key not in other.get('assumed',[])]
            if not any(not same_value(value,o['params'][key]) for o in others):
                continue
            field=TYPES[one['kind']]['fields'][key]
            groups={}
            for other in others:
                formatted=engineering(other['params'][key],field['unit'])
                groups.setdefault(formatted,[]).append(other['source'])
            message=field['label']+'存在差异。'+'，'.join(v+'（'+'、'.join(dict.fromkeys(labels))+'）' for v,labels in groups.items())+'。'
            for item in others:
                if message not in item.setdefault('conflicts',[]):
                    item['conflicts'].append(message)
                if key not in item.setdefault('conflict_fields',[]):
                    item['conflict_fields'].append(key)


def order(item):
    if item.get('prior'):
        return 0
    if item.get('grade')=='datasheet_formula':
        return 1
    if item.get('grade')=='schematic':
        return 1
    if item.get('grade')=='ai_located':
        return 3 if item.get('bound_fields') else 2
    if item.get('verified_rows') or item.get('vendor'):
        return 4
    if item.get('grade')=='ai_partial':
        if (item.get('gain_band') or {}).get('located'):
            return 4
        if item.get('kind') in PAIR_TYPES and {'vf','current'}<=set(item.get('confirmed_fields',[])):
            return 4
        return 7
    if item.get('grade')=='ai_lead':
        return 8
    if item.get('params'):
        return 5 if not item.get('family_only') else 6
    return 10


def augment(store,part,report,*,replacement=False,refresh=False):
    """Enrich a deterministic lookup. This entry point is only called for explicit online + AI use."""
    original=identity(part)
    query=report['query']
    public=web_reader.public_query(query['mpn'],query['sku'],'' if replacement else original['manufacturer'])
    kind=infer(part)
    entries=report['entries']
    def event(state,detail):
        report['log'].append(dict(source='AI 联网检索',state=state,detail=detail,time=now()))
    if any(e.get('prior') for e in entries) and not refresh:
        report['research']=dict(state='reused',sources=[])
        event('hit','已有个人审核版本，跳过外部检索。')
        return report
    secondary=None
    if not replacement:
        if citations.attached_public_link(part):
            try:
                secondary=citations.secondary_material(part,store.folder,refresh)
                report['log'].append(dict(source='工程关联公开手册',state='hit' if secondary.get('doc') else 'unconfirmed',
                                          detail=secondary['url'],time=now()))
                charge=programmed_charge(part,secondary)
                if charge:
                    entries.append(charge)
                if 'ocr' in secondary:
                    report['scanned']=dict(url=secondary['url'],sha256=secondary['sha256'],rows=secondary['ocr'],
                        warning='第 1 页已尝试本机 OCR。请核对数字、小数点和单位。OCR 行不直接代入，也不发送给 AI。')
                    report['log'].append(dict(source='扫描图纸',state='unconfirmed',detail=report['scanned']['warning'],time=now()))
            except Exception as exc:
                report['log'].append(dict(source='工程关联公开手册',state='unconfirmed' if isinstance(exc,ValueError) else 'network',
                    detail=str(exc)[:150] if isinstance(exc,ValueError) else '公开手册暂时无法读取。',time=now()))
        try:
            direct=schematic_value(part)
            if direct:
                entries.append(direct)
                report['log'].append(dict(source='原理图标称值',state='hit',detail='读取实例的标称值，未据此认定厂商规格。',time=now()))
        except (ValueError,ArithmeticError):
            report['warnings'].append('原图标称值无法按本类别单位安全转换。')
    if not public:
        report['research']=dict(state='no_identifier',sources=[])
        event('unconfirmed','没有可单独公开查询的型号或标准 C 料号。未发送工程文本。')
    else:
        try:
            result=web_reader.cached_search(store,public,kind,refresh=refresh)
            if not secondary:
                try:
                    secondary=citations.indexed_material(public,store.folder,refresh)
                    if secondary:
                        report['log'].append(dict(source='补充公开手册索引',state='hit',detail=secondary['url'],time=now()))
                except Exception as exc:
                    report['log'].append(dict(source='补充公开手册索引',state='network',detail=str(exc)[:140] if isinstance(exc,ValueError) else '未能读取公开手册。',time=now()))
            audit,extras=scrutinize(result,public,store.folder,refresh,secondary,report.get('catalog_product'))
            if secondary and not any(e['grade']=='ai_located' and (not e.get('bound_fields') or secondary.get('indexed')) for e in extras):
                try:
                    follow,more=reread(store,public,kind,secondary,refresh=refresh)
                    if follow:
                        audit['reread']={k:follow[k] for k in ('receipt','excerpts','scope','missing','cached')}
                        audit['sources'].extend(follow['sources'])
                        for item in more:
                            if not any(e['kind']==item['kind'] and e['params']==item['params'] and
                                       e.get('bound_fields')==item.get('bound_fields') and e['grade']==item['grade'] for e in extras):
                                extras.append(item)
                        report['log'].append(dict(source='AI 复读工程关联公开手册',state='hit' if more else 'unconfirmed',
                              detail=f"已核对 {follow['excerpts']} 行公开资料，得到 {len(more)} 份建议。",time=now()))
                        if more:
                            audit['missing']=follow['missing']
                            audit['scope']=follow['scope']
                except (ValueError,OSError,RuntimeError) as exc:
                    report['log'].append(dict(source='AI 复读工程关联公开手册',state='network',detail=str(exc)[:145],time=now()))
            if (not secondary or not secondary.get('doc')) and not any(e['confirmed_fields'] for e in extras) and not any(
                    e.get('params') or e.get('vendor') for e in entries):
                try:
                    additional=web_reader.cached_search(store,public,kind,refresh=refresh,alternate=True)
                    more_audit,more=scrutinize(additional,public,store.folder,refresh,catalog_product=report.get('catalog_product'))
                    audit['alternate']={k:more_audit[k] for k in ('receipt','cached','scope','missing','searched_at')}
                    existing={(s['url'],digest(s['facts'])) for s in audit['sources']}
                    audit['sources'].extend(s for s in more_audit['sources'] if (s['url'],digest(s['facts'])) not in existing)
                    for item in more:
                        if not any(e['url']==item['url'] and e['params']==item['params'] for e in extras):
                            extras.append(item)
                    if more and (not audit.get('scope') or any(e['confirmed_fields'] for e in more)):
                        audit['scope']=more_audit['scope']
                        audit['missing']=more_audit['missing']
                    report['log'].append(dict(source='AI 补查其他公开来源',state='hit' if more else 'unconfirmed',
                            detail=f"另执行 {more_audit['receipt']['searches']} 次网页操作，得到 {len(more)} 份建议。",time=now()))
                except (ValueError,OSError,RuntimeError) as exc:
                    report['log'].append(dict(source='AI 补查其他公开来源',state='network',detail=str(exc)[:145],time=now()))
            audit['state']='located' if any(x.get('confirmed_fields') for x in extras) else (
                    'leads' if audit['sources'] else 'not_found')
            report['research']=audit
            entries.extend(extras)
            event('hit' if extras else 'unconfirmed' if audit['sources'] else 'miss',
                f"已执行 {audit['receipt']['searches']} 次网页操作，返回 {len(audit['sources'])} 个来源和 {len(extras)} 份可试算建议。")
        except (ValueError,OSError,RuntimeError) as exc:
            reason=str(exc)[:185]
            report['research']=dict(state='error',message=reason,sources=[])
            event('network',reason)
            report['warnings'].append('本次 AI 联网检索未完成。'+reason+' 保留其他来源及试算入口。')
    if any(x['state']=='conflict' and x['source']=='型号核对' for x in report['log']):
        for entry in entries:
            entry['identity_conflict']=True
    crosscheck(entries)
    entries.sort(key=order)
    candidates=[e for e in entries if e.get('params') or e.get('vendor')]
    audit=report['research']
    report['gaps']=[]
    if candidates:
        top=candidates[0]
        if top.get('conflicts') or top.get('identity_conflict'):
            report['status']='conflict'
        elif top.get('grade')=='schematic':
            report['status']='nominal'
        elif top.get('family_only'):
            report['status']='family'
        else:
            report['status']='found'
        if top.get('grade')=='ai_lead':
            report['gaps'].append('已找到可供复核的参数建议，原文尚未定位。该草稿禁止直接绑定。')
        for e in entries:
            for note in e.get('conflicts',[]):
                if note not in report['warnings']:
                    report['warnings'].append(note)
    else:
        failed=audit['state']=='error' or any(l['state'] in ('restricted','network') for l in report['log'])
        no_id=audit['state']=='no_identifier'
        report['status']='network' if failed else 'unavailable' if entries or audit['sources'] else 'not_found'
        report['gaps'].append('缺少可唯一检索的公开型号或料号。' if no_id else
           '部分来源无法读取，当前没有足够的型号参数。' if failed else
           '已检索但缺少可配对的工作点或可用参数。' if audit['sources'] or entries else '未找到可核对的型号资料。')
    if audit.get('missing'):
        report['gaps'].append('AI 标出的缺口 · '+audit['missing'])
    if not candidates or report['status'] in ('conflict','family','nominal') or audit['state']=='error':
        report['next_steps']=instructions(candidates[0]['kind'] if candidates else audit.get('kind',kind))
    return report


def public_excerpts(document,public,kind):
    """Select bounded table context from public documents only. Never call this with an upload or a project."""
    if not document or not citations.downloadable(document.get('url','')):
        return []
    doc=document['doc']
    preferred=set(web_reader.choices(kind))
    if kind not in ('INTERFACE','MODULE','ASIC','MCU','SENSOR','PMIC','CHARGE'):
        preferred.discard('RAIL_LOAD')
    labels={citations.label_for(k,f) for t in preferred for k,f in TYPES[t]['fields'].items()}
    expressions=[re.compile(label,re.I) for label in sorted(labels)]
    extras=re.compile(r'接[触觸][電电]阻|[电電]源[电電]流|额定电压|充电电压|恒压充电|调节电压|'
        r'绝缘电阻|接触阻抗|contact\s*resistance|float voltage|voltage regulation|supply current|'
        r'working current|current consumption|current draw|normal mode|测量[电電]流|I[DCS][DSC]',re.I)
    whole=public.get('mpn')
    hits={}
    for pg,rows in doc.items():
        for i,(ln,text) in enumerate(rows):
            text=text.replace('\uf06dA','μA').replace('\uf020',' ')
            strong=bool(whole and whole in norm(text))
            match=any(exp.search(text) for exp in expressions) or bool(extras.search(text))
            if not strong and not match:
                continue
            weight=(4 if match else 0)+(2 if strong else 0)+int(bool(re.search(r'\d',text)))
            depth=3 if re.search(r'supply current|current consumption|电源电流|输入电流',text,re.I) else 1
            for pos in range(max(0,i-depth),min(len(rows),i+depth+1)):
                n,line=rows[pos]
                line=line.replace('\uf06dA','μA').replace('\uf020',' ')
                key=(pg,n)
                rank=weight-abs(pos-i)*2
                if re.search(r'测量|Measuring|current consumption|supply current|operating current|接触电阻|并联稳压|浮充|MIN.*TYP.*MAX|最小值.*典型值',line,re.I):
                    rank+=6
                if key not in hits or rank>hits[key][0]:
                    hits[key]=(rank,line[:220])
    ordered=sorted(hits,key=lambda key:(-hits[key][0],key))
    kept=[];length=0
    for key in ordered[:78]:
        line=hits[key][1]
        length+=len(line.encode('utf8'))
        if length>15500:
            break
        kept.append([*key,line])
    return sorted(kept)


def reread(store,public,kind,secondary,*,refresh=False):
    excerpts=public_excerpts(secondary,public,kind)
    if not excerpts:
        return None,[]
    reading=web_reader.cached_search(store,public,kind,refresh=refresh,excerpts=excerpts)
    sources=reading['proposal'].get('sources',[])
    if sources and isinstance(sources[0],dict):
        # The original URL is bound here. A second-pass AI response cannot select another download.
        reading['proposal']['sources']=[sources[0]|dict(url=secondary['url'])]
    else:
        reading['proposal']['sources']=[]
    audit,extras=scrutinize(reading,public,store.folder,False)
    audit['excerpts']=len(excerpts)
    for e in extras:
        e['source']='AI 复读公开手册 · '+('已定位原文' if e['grade']=='ai_located' else '待核对')
    return audit,extras


def feedback_network(graph,part):
    """Consider only an unambiguous passive DC divider at the actual IC's FB pin."""
    from chip_sections import rail
    from circuit import magnitude
    fb=[net for role,net in zip(part.get('pin_roles',[]),part['nets']) if norm(role) in ('FB','VSENSE','VFB','FBK','FEEDBACK')]
    if len(fb)!=1:
        return dict(reason='反馈引脚无法唯一定位，台架分压仅为假设。')
    node=fb[0]
    if rail(node)==0:
        return dict(feedback=node,reason='反馈端直接接地，可能由内部设定或寄存器控制。外部分压台架不能预测本图输出。')
    paths=[];others=[]
    for q in graph['parts']:
        if q['id']==part['id'] or node not in q['nets'] or q['kind']=='TERMINAL':
            continue
        if len(q['nets'])!=2 or q['nets'].count(node)!=1:
            others.append(q['ref'])
            continue
        if q['kind']=='C' or re.fullmatch(r'C\d+',q['ref'],re.I):
            continue
        try:
            if q['kind']!='R' and not re.fullmatch(r'R\d+',q['ref'],re.I):
                raise ValueError()
            ohms=magnitude(q.get('value',''),'R')
            end=next(n for n in q['nets'] if n!=node)
            paths.append(dict(id=q['id'],ref=q['ref'],net=end,ohms=ohms,value=q.get('value')))
        except (ValueError,StopIteration):
            others.append(q['ref'])
    down=[r for r in paths if rail(r['net'])==0]
    up=[r for r in paths if rail(r['net'])!=0]
    if others or len(down)!=1 or len(up)!=1:
        return dict(feedback=node,branches=paths,other=others,
            reason='反馈节点未形成唯一的两电阻分压，需核对跳线、数字电位器和其他支路。台架分压值不能代表原图。')
    return dict(feedback=node,upper=up[0],lower=down[0],output=up[0]['net'])


def contextualize(store,g,part,report):
    """Materialize graph-local evidence only after a reusable public search. Never cache board nets by MPN."""
    if not report.get('research'):
        return
    from .consistency import compare
    discrepancy=next((d for d in compare(g) if d['id']==part['id']),None)
    for item in report['entries']:
        changed=False
        if item['kind']=='PROG_CHARGER':
            prog=programmed_resistor(g,part)
            if prog:
                item['programming']=prog
                item['params']['rprog']=prog['ohms']
                item.setdefault('field_sources',{})['rprog']='原图 '+prog['ref']
                item['warnings'].append(f"按原图 {prog['ref']} {prog['value']} 设定。实际电流还受电源、温度和电池状态影响。")
            else:
                item['warnings'].append('不能唯一定位 PROG 到地电阻，当前设定为演示假设。')
            changed=True
        if item['kind']=='REG_FB' and item.get('params',{}).get('vref'):
            fb=feedback_network(g,part)
            item['feedback']=fb
            if fb.get('reason'):
                item.setdefault('warnings',[]).append(fb['reason'])
            else:
                for key in ('upper','lower'):
                    item['params'][key]=fb[key]['ohms']
                    item.setdefault('field_sources',{})[key]='原图反馈电阻 '+fb[key]['ref']
                output=item['params']['vref']*(1+fb['upper']['ohms']/fb['lower']['ohms'])
                fb['ideal_output_V']=output
                item.setdefault('warnings',[]).append(
                    f"按原图 {fb['upper']['ref']}、{fb['lower']['ref']} 计算，理想空载设定值 {output:.5g} V。需另核输入余量与使能状态。")
            changed=True
        if item['kind']=='RAIL_LOAD' and 'vdd' not in item.get('params',{}):
            from chip_sections import rail
            rails={rail(net) for role,net in zip(part.get('pin_roles',[]),part['nets'])
                   if norm(role) in ('VP','VDD','VCC','VS') and rail(net) is not None and rail(net)>0}
            if len(rails)==1:
                item['params']['vdd']=rails.pop()
                item.setdefault('field_sources',{})['vdd']='原图电源网络标称值 · 待核工况'
                item.setdefault('warnings',[]).append('采用原图标称供电演示该模式的负载，不能证明手册电流在此供电下成立。')
                changed=True
        if item['kind']=='VDD_SHUNT':
            shunt=shunt_network(g,part)
            item['shunt_network']=shunt
            for k in ('rfeed','cap'):
                if shunt.get(k):
                    item['params'][k]=shunt[k]['numeric']
                    item.setdefault('field_sources',{})[k]='原图 '+shunt[k]['ref']
            notes=item.get('rail_notes') or {}
            preferred=notes.get('bypass_cap')
            if preferred and shunt.get('cap') and not same_value(preferred['value'],shunt['cap']['numeric']):
                item.setdefault('warnings',[]).append(
                    f"第 {preferred['page']} 页建议去耦 {preferred['token']}，原图 {shunt['cap']['ref']} 为 {shunt['cap']['value']}。"
                    '上电速度可能变化，需要核对供电时序，不能据此直接认定设计错误。')
            item.setdefault('warnings',[]).append(shunt.get('reason') or
                '识别为内部并联稳压供电端。此模型只吸收电流，不添加外部供电输出，未评估吸收电流限值。')
            changed=True
        if discrepancy and item.get('grade')=='schematic':
            extra=discrepancy['alternatives'][0]
            message=f"原图标称 {discrepancy['nominal']}，{extra['source']}为 {extra['value']}。请核对装配值。"
            item.setdefault('conflicts',[]).append(message)
            item['conflict_fields']=list(item['params'])
            report['warnings'].append(message)
            report['status']='conflict'
            report['next_steps']=instructions(item['kind'])
            changed=True
        if changed:
            proof=store.get('evidence',item['id'])
            proof['entry']={k:v for k,v in item.items() if k!='id'}
            item['id']=store.put('evidence',proof)


def shunt_network(graph,part):
    from circuit import magnitude
    from chip_sections import rail
    vp=[net for role,net in zip(part.get('pin_roles',[]),part['nets']) if norm(role) in ('VP','VDD','VCC')]
    if len(vp)!=1 or rail(vp[0])==0:
        return dict(reason='未能唯一定位内部供电节点，串联电阻和去耦电容仅为台架假设。')
    node=vp[0]
    options={'cap':[],'rfeed':[]}
    others=[]
    for q in graph['parts']:
        if q['id']==part['id'] or node not in q['nets'] or q['kind']=='TERMINAL':
            continue
        try:
            if len(q['nets'])!=2 or q['nets'].count(node)!=1:
                raise ValueError()
            end=next(n for n in q['nets'] if n!=node)
            if (q['kind']=='C' or re.fullmatch(r'C\d+',q['ref'],re.I)) and rail(end)==0:
                key='cap'
            elif (q['kind']=='R' or re.fullmatch(r'R\d+',q['ref'],re.I)) and rail(end)!=0:
                key='rfeed'
            else:
                raise ValueError()
            val=magnitude(q.get('value',''),'C' if key=='cap' else 'R')
            options[key].append(dict(ref=q['ref'],value=q['value'],numeric=val,other=end))
        except (ValueError,StopIteration):
            others.append(q['ref'])
    if others or any(len(v)!=1 for v in options.values()):
        return dict(node=node,other=others,reason='内部稳压节点还有其他支路或缺少唯一的串联电阻和去耦电容，未代入原图数值。')
    return dict(node=node,**{k:v[0] for k,v in options.items()})


def programmed_charge(part,document):
    """Use an explicit programming equation. Image-only equations require a reviewed document fingerprint."""
    if not document or not {'PROG','BAT'}<=set(map(norm,part.get('pin_roles',[]))):
        return None
    doc=document['doc']
    mpn=identity(part)['mpn']
    if not citations.product_match(mpn,doc):
        return None
    lines=[(pg,n,s) for pg,rows in doc.items() for n,s in rows]
    coefficient=None
    for pg,n,line in lines:
        hit=re.search(r'\bI(?:BAT|CHG)\s*=\s*(\d{1,5}(?:\.\d+)?)\s*V\s*/\s*RPROG\b',line,re.I)
        if hit and not re.search('tSS|start|启动|time|0 to',line,re.I):
            coefficient=(pg,n,line,float(hit[1]))
            break
    limits=[]
    if (document['sha256']=='18d90a1ce6a4750f411d08c4e3f1612039384a493b3100696a49b752da5ce009'
            and mpn.rstrip('.')=='LTH7R'):
        # S&CIC1679 V1.2, p.3. The actual formula is a raster diagram, not a machine-readable line.
        coefficient=(3,'图表','恒流设定公式，电阻使用 Ω，电流使用 A。',1000.)
        limits=[dict(kind='programmed_current',resistance_ohm=r,min_A=lo,max_A=hi,page=3,vin_V=5.,
                     independent=True,condition='恒流段，结温 25 °C，测试时将 PROG 电阻切换至手册工作点。')
                for r,lo,hi in [(2000,.465,.535),(10000,.09,.13)]]
    target=None
    for pg,n,line in lines:
        hit=re.search(r'(?:充电电压固定在|固定浮充电压[为是]?|fixed (?:float|charge) voltage (?:of )?)\s*(\d+\.\d+)\s*V',line,re.I)
        if hit:
            target=(pg,n,line,float(hit[1]))
            break
    if not coefficient or not target:
        return None
    values=dict(kprog=coefficient[3],target=target[3])
    parameters('PROG_CHARGER',values)
    rows={key:[dict(page=pg,line=ln,quote=txt[:165],token=engineering(value,'V'),value=value,column='nominal')]
          for key,(pg,ln,txt,value) in [('kprog',coefficient),('target',target)]}
    return dict(kind='PROG_CHARGER',source='公开手册 · 充电设定公式',grade='datasheet_formula',
        mpn=mpn,url=document['url'],sha256=document['sha256'],params=values,rows=rows,limits=limits,
        confirmed_fields=list(values),conflicts=[],warnings=['按手册设定公式建模。充电电流随 PROG 外接电阻改变，手册示例不固定代入。'])


def programmed_resistor(g,part):
    from chip_sections import rail
    from circuit import magnitude
    pins=[net for role,net in zip(part['pin_roles'],part['nets']) if norm(role)=='PROG']
    if len(pins)!=1 or rail(pins[0])==0:
        return None
    neighbors=[q for q in g['parts'] if q['id']!=part['id'] and pins[0] in q['nets'] and q['kind']!='TERMINAL']
    if len(neighbors)!=1:
        return None
    resistor=neighbors[0]
    if (len(resistor['nets'])!=2 or not any(rail(s)==0 for s in resistor['nets']) or
            not (resistor['kind']=='R' or re.fullmatch(r'R\d+',resistor['ref'],re.I))):
        return None
    try:
        ohms=magnitude(resistor['value'],'R')
        parameters('PROG_CHARGER',dict(rprog=ohms))
    except (ValueError,TypeError,KeyError):
        return None
    return dict(ref=resistor['ref'],value=resistor['value'],ohms=ohms)


def rail_references(doc,mpn):
    """Read only the matching chip's pin description and its own POR table, never a neighboring variant."""
    if not mpn:
        return {}
    target=re.compile(r'(?<![A-Za-z0-9])'+re.escape(mpn)+r'(?![A-Za-z0-9])',re.I)
    caps=[];thresholds=[]
    for pg,rows in doc.items():
        group=None
        for line,text in rows:
            if re.search(r'引脚功能说明|芯片电气参数|pin (?:functions|description)|electrical characteristics',text,re.I):
                group=bool(target.search(text))
                continue
            if group is not True:
                continue
            cap=re.search(r'\bVDD\b.*?(?:外接|external)\s*(\d+(?:\.\d+)?\s*[uμµn]F)\s*(?:退耦|去耦|旁路|decoupl|bypass)',text,re.I)
            if cap and not re.search(r'输出端|output pin',text,re.I):
                try:
                    val=numeric(cap[1][:-1]+'F','F')
                except ValueError:
                    continue
                if 1e-12<val<1:
                    caps.append(dict(value=val,page=pg,line=line,quote=text[:145],token=cap[1]))
            hit=re.search(r'(?:上电复位的电压门限|电源复位门限|power.on reset threshold)\s+'
                          r'([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s*V\b',text,re.I)
            if hit:
                try:
                    lo,typ,hi=map(float,hit.groups())
                except ValueError:
                    continue
                if 0<lo<=typ<=hi<100:
                    thresholds.append(dict(min=lo,value=typ,max=hi,page=pg,line=line,quote=text[:155],token=hit[2]+' V'))
    return {k:items[0] for k,items in [('bypass_cap',caps),('power_on_reset',thresholds)] if len(items)==1}
