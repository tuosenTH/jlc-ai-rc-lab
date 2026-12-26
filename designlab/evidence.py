"""Model search with explicit provenance, bounded public requests and typed extraction."""
import base64
from datetime import datetime,timezone
from functools import lru_cache
from hashlib import sha256
import json
import math
from pathlib import Path
import re

from chip_models import LIB
from .inventory import identity,infer,family_name,norm,digest
from .templates import TYPES,parameters


def fingerprint(path_or_bytes):
    """Hash exact input bytes. Only trusted local importers may supply paths."""
    if isinstance(path_or_bytes, (bytes, bytearray, memoryview)):
        return sha256(path_or_bytes).hexdigest()
    h = sha256()
    with Path(path_or_bytes).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def provenance(data, source, conditions, expected=None):
    if any(not isinstance(x, str) or not x.strip() for x in (source, conditions)):
        raise ValueError('须给出文件来源和适用条件')
    actual = fingerprint(data)
    if expected is not None and actual != expected:
        raise ValueError('输入文件 SHA-256 不一致')
    return dict(sha256=actual, source=source, conditions=conditions)

SCALE={'':1,'k':1e3,'K':1e3,'M':1e6,'G':1e9,'m':1e-3,'u':1e-6,'n':1e-9,'p':1e-12,'f':1e-15,'meg':1e6}
NUMBER=r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?'
REMEDIES=['上传资料','填写参数','选择替代件']
FAMILY={'op':'OP','comparator':'COMP','ldo':'LDO','buck':'BUCK','monitor':'MONITOR','rheostat':'POT'}
LABELS={
    'gbw':r'gain.bandwidth|\bgb[wp]\b|增益带宽', 'slew':r'slew rate|压摆率|转换速率',
    'vf':r'forward voltage|正向压降|\bv\s*f\b', 'current':r'forward current|正向电流|\bi\s*f\b',
    'beta':r'\bhfe\b|直流电流增益|电流放大倍数|B值', 'vaf':r'early voltage|厄利电压',
    'vth':r'vgs\(th\)|栅源开启|阈值电压', 'target':r'output voltage|输出电压|稳压输出|\bvout\b',
    'drop':r'dropout|压差', 'limit':r'current limit|限流|最大输出电流',
    'r':r'\bresistance\b|阻值|电阻值|标称阻抗|^阻抗', 'c':r'\bcapacitance\b|容值|电容量',
    'l':r'inductance|电感值', 'esr':r'\besr\b|等效串联电阻', 'dcr':r'\bdcr\b|直流电阻',
    'freq':r'频率|frequency','bits':r'分辨率|resolution','offset':r'input offset voltage|输入失调电压',
    'rout':r'output resistance|输出内阻|输出电阻','iq':r'quiescent current|静态电流',
    'pinch':r'夹断电压|pinch.off','idss':r'零偏漏极电流|IDSS','coil':r'线圈电阻|coil resistance',
    'bv':r'breakdown voltage|反向击穿电压','cold':r'初始态阻值|冷态电阻',
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def unit_text(s):
    return str(s).replace('μ','u').replace('µ','u').replace('−','-').replace('Ω','Ω').replace('℃','°C')


def numeric(s,unit):
    s=unit_text(s).strip()
    unit=unit_text(unit)
    suffix={'Ω':r'(?:Ω|[Oo]hms?)','V/us':r'V\s*/\s*us','bit':r'(?:bits?|位)?'}.get(unit,re.escape(unit))
    m=re.fullmatch(r'('+NUMBER+r')\s*(meg|[GMKkmunpf]?)\s*'+suffix,s)
    if not m:
        raise ValueError('数值或单位不匹配 '+s[:60])
    n=float(m[1])*SCALE[m[2]]
    if not math.isfinite(n):
        raise ValueError('数值不是有限数')
    return n


def extract(kind, lines, *, ai=False):
    fields=TYPES[kind]['fields']
    hits={}
    for page,line,txt in lines:
        txt=unit_text(txt)[:560]
        for key,f in fields.items():
            if kind in ('XTAL','CER') and key in ('c','l') and not re.search(
                    r'motional|运动电容|动态电容|动电感|等效动态',txt,re.I):
                # Load and shunt capacitance are not the series motional capacitance.
                continue
            label=LABELS.get(key,re.escape(f['label']))
            m=re.search(label,txt,re.I)
            if not m:
                continue
            unit=unit_text(f['unit'])
            tail=txt[m.end():].lstrip(' \t=:：()（）')
            suffix={'Ω':r'(?:Ω|[Oo]hms?)','V/us':r'V\s*/\s*us','bit':r'(?:bits?|位)?'}.get(unit,re.escape(unit))
            pattern=r'(?<![.\w])('+NUMBER+r'\s*(?:meg|[GMKkmunpf]?)\s*'+suffix+r')(?![a-zA-Z/])'
            # No guessed columns. An unlabelled vendor table stays a review item.
            candidates=list(re.finditer(pattern,tail))
            if key=='vf' and not candidates:
                candidates=list(re.finditer(pattern,txt))
            for token in candidates[:4]:
                try:
                    v=numeric(token[1],unit)
                    parameters(kind,{key:v})
                except ValueError:
                    continue
                tag=('max' if re.search(r'\bmax\b|最大|上限',txt,re.I) else
                     'min' if re.search(r'\bmin\b|最小|下限',txt,re.I) else
                     'typ' if re.search(r'\btyp(?:ical)?\b|典型',txt,re.I) else 'unclassified')
                mode='shutdown' if re.search(r'shutdown|standby|sleep|关断|休眠|待机',txt,re.I) else 'unspecified'
                before=tail[:token.start()]
                extra_columns=bool(re.search(r'(?<![\w.])'+NUMBER+r'\s{2,}(?:'+NUMBER+r'\s{2,})?$',before))
                design_example=kind in ('BUCK','BOOST','PMIC','CHARGE') and key=='target' and bool(re.search(
                      r'reference design|application|design example|typical circuit|nominal output|example|应用|典型电路|设计示例',txt,re.I))
                row=dict(key=key,value=v,unit=f['unit'],page=page,line=line,quote=txt,token=token[1],
                         column=tag,mode=mode,application_example=design_example,
                         ambiguous=len(candidates)>1 or extra_columns)
                if len(hits.setdefault(key,[]))<12:
                    hits[key].append(row)
    selected={};receipts=[];conflicts=[]
    for key,choices in hits.items():
        explicit=[r for r in choices if not r['ambiguous'] and r['column']=='typ']
        if explicit and len({r['value'] for r in choices})==1:
            choices=explicit
        if len({r['value'] for r in choices})>1 or any(r['ambiguous'] for r in choices):
            conflicts.append(key+' 有多个数值或工况，选择适用列并复核原文。')
            continue
        row=choices[0]
        if any(c['mode']=='shutdown' for c in choices):
            conflicts.append(key+' 含关断、待机或休眠工况，未用作正常工作值。')
            continue
        if any(c['application_example'] for c in choices):
            conflicts.append(key+' 来自应用示例，需核对实际反馈网络和工况。')
            continue
        if row['column'] in ('min','max'):
            conflicts.append(key+' 只有极限值，未作为典型值自动代入。')
            continue
        selected[key]=row['value']
    if ai and hits:
        from astra_reader import choose
        rows=[r for options in hits.values() for r in options][:25]
        receipt=choose('选出最能直接支持'+TYPES[kind]['title']+'建模且工况最明确的一条原文。不要推断未写明的值。',
                       [f"{i+1}. {r['key']} {r['quote'][:210]}" for i,r in enumerate(rows)])
        if receipt.get('selected'):
            i=int(receipt['selected'].split('.')[0])-1
            receipt['suggested']=rows[i]
        receipts.append(receipt)
    return dict(params=selected,rows=hits,conflicts=conflicts,ai=receipts)


def text_lines(text,page=1):
    return [(page,i,line.strip()) for i,line in enumerate(text.splitlines(),1) if line.strip()]


def read_input(data, kind, mpn, *, ai=False):
    from .vendor import preflight
    text=str(data.get('text',''))
    if len(text)>120000:
        raise ValueError('粘贴材料最多 12 万字')
    rows=text_lines(text)
    files=[];warnings=[];spice=None
    if data.get('file'):
        raw=base64.b64decode(data['file'],validate=True)
        if len(raw)>16<<20:
            raise ValueError('单份资料上限 16 MiB')
        ext=str(data.get('name','')).lower().split('.')[-1]
        info=dict(sha256=sha256(raw).hexdigest(),bytes=len(raw),type=ext)
        files.append(info)
        if raw.startswith(b'%PDF-'):
            from .qualification import checked_pdf
            refined=checked_pdf(raw,mpn,kind)
            if refined is not None and not text.strip():
                return refined|dict(files=files,preview=refined['verified_rows'])
            import fitz
            with fitz.open(stream=raw,filetype='pdf') as pdf:
                if pdf.needs_pass:
                    raise ValueError('手册需要密码，请先提供可读取的版本。')
                info['pages']=len(pdf)
                for n in range(min(60,len(pdf))):
                    content=pdf[n].get_text(sort=True)[:65000]
                    if not content.strip() and n<3:
                        try:
                            from .ocr import read_image
                            content=read_image(pdf[n].get_pixmap(dpi=145).tobytes('png'))
                            warnings.append('扫描件 OCR 结果须复核小数点、正负号和单位。')
                        except ValueError as exc:
                            warnings.append(str(exc))
                    rows.extend(text_lines(content,n+1))
                if len(pdf)>60:
                    warnings.append('只提取前 60 页，后续规格页可单独提供。')
        elif ext in ('lib','mod','cir','sp','sub','301'):
            spice=preflight(raw)
            if spice.get('unsupported'):
                warnings.append('原网表未接入。请检查依赖和方言，或改用等效模板。')
        elif ext in ('jpg','jpeg','png','bmp'):
            from .ocr import read_image
            rows.extend(text_lines(read_image(raw)))
            warnings.append('图片使用本机 OCR，数字和单位需逐项确认。')
        elif ext in ('csv','md','txt','tsv'):
            rows.extend(text_lines(raw.decode('utf-8-sig')))
        else:
            raise ValueError('支持 PDF、PNG、JPG、文字表格和 SPICE 模型文件')
    if not rows and spice is None:
        raise ValueError('未读到可识别资料，请补交文字版规格或选择手填参数。')
    matched=bool(mpn and any(re.search(r'(?<![A-Z0-9_.+-])'+re.escape(norm(mpn))+r'(?![A-Z0-9_.+-])',
                                        norm(t)) for _,_,t in rows))
    if not matched and not (spice and spice.get('executable') and family_name(mpn)=='TL072'):
        warnings.append('未检出完整型号，材料只能作为待确认的等效参考。')
    result=extract(kind,rows,ai=ai)
    if spice:
        if spice.get('kind')==kind:
            result['params'].update(spice.get('params',{}))
        elif spice.get('kind'):
            result['conflicts'].append('模型类型与选中类型不同，请重新核查。')
    return result|dict(files=files,text_sha256=sha256(text.encode()).hexdigest(),spice=spice,
                       warnings=list(dict.fromkeys(warnings)),matched=matched,kind=kind,
                       source='用户资料',preview=[dict(page=n,line=i,quote=t[:240]) for n,i,t in rows[:10]])


def library_fields(family):
    p=LIB[family]
    if p['kind']=='op':
        return dict(gbw=p['gbw_MHz']*1e6,slew=p['slew_V_us'],lo=p['assumed_margin_V'][0],hi=p['assumed_margin_V'][1])
    if p['kind']=='comparator':
        return dict(open=1,ron=p['assumed_ron_ohm'])
    if p['kind']=='ldo':
        return dict(target=p['target_V'],drop=p['drop_V'])
    if p['kind']=='buck' and 'target_V' in p:
        return dict(target=p['target_V'])
    if p['kind']=='rheostat':
        return dict(r=p['end_ohm'],rw=p['wiper_ohm'])
    return {}


def source_entry(p,kind):
    attrs=p.get('attrs',{})
    result=extract(kind,[(1,i,f'{k} = {v}') for i,(k,v) in enumerate(attrs.items(),1)])
    fields=result['params']
    if kind in ('D','SCHOTTKY','LED','DIODE_ARRAY'):
        for k,v in attrs.items():
            if '正向压降' in k and '@' in v:
                x,y=v.split('@',1)
                try:
                    fields.update(vf=numeric(x,'V'),current=numeric(y,'A'))
                except ValueError:
                    result['conflicts'].append('无法配对正向压降与工作电流')
    if kind in ('D','DIODE_ARRAY') and fields.get('current',0)>0 and fields.get('vf',0)>0:
        # Allocate at most 10% of the observed voltage to the unmeasured series term.
        # It is a starting prior, never a second observation or a guaranteed limit.
        guess=dict(rs=min(.2,.1*fields['vf']/fields['current']))
        if '肖特基' in str(p.get('category')) or fields['vf']<.5:
            guess['n']=1.15
        fields.update(guess)
        result['assumed']=list(guess)
        result['warnings']=['只取得一个正向工作点，串联电阻和理想因子属于假设。低电流、反向漏电及开关速度须另行验证。']
    if 'PNP' in str(attrs) and kind=='Q':
        kind='PNP'
    if kind=='COMP':
        mode=str(attrs.get('输出类型',''))
        if any(s in mode for s in ('开集','开漏','推挽')):
            fields.update(open=int('推挽' not in mode))
    if kind=='M' and re.search(r'P沟道|P[- ]?Channel',str(attrs),re.I):
        kind='PMOS'
    if kind=='M' and re.search(r'\bP[- ]?MOS',str(attrs),re.I):
        kind='PMOS'
    if kind in ('XTAL','CER'):
        load_cap=next((value for key,value in attrs.items() if re.search(r'Load Capacitance|负载电容',key,re.I)),None)
        if load_cap:
            result['load_capacitance']=load_cap
            result.setdefault('warnings',[]).append('晶体负载电容保留为外部条件，不能代入晶体内部运动电容。')
    if kind in ('M','PMOS'):
        pair=next((str(v) for k,v in attrs.items() if '导通电阻' in k and '@' in str(v)),None)
        if pair:
            try:
                v_r,v_g=pair.split('@',1)
                ron=numeric(v_r,'Ω')
                gs=abs(numeric(v_g,'V'))
                if ron<=0 or gs<=0:
                    raise ValueError()
                fields.update(rd=ron*.5,vth=gs*.25,kp=2/(ron*.75*gs))
                result['assumed']=['rd','vth','kp']
                result['fit_point']=dict(ron_ohm=ron,gate_V=gs)
                result['warnings']=['在给定栅压下用小信号沟道电阻拟合。阈值、跨导及串联电阻的分配是工作假设，不能推出开关损耗。']
            except ValueError:
                result['conflicts'].append('不能确定 RDS(on) 对应的栅压与单位。')
    if kind=='SW':
        desc=str(attrs.get('电路结构',''))
        if '常开' in desc or '常闭' in desc:
            fields['closed']=int('常闭' in desc)
    if kind=='LOGIC':
        result['logic_family']=attrs.get('系列')
        result['warnings']=['系列名只能识别功能，不能给出输入门限或传播延迟。']
    if kind=='CONN':
        # Characteristic impedance of a cable/connector is not the DC contact resistance.
        if 'r' in fields and not any(re.search(r'contact (?:resistance|impedance)|接触电阻|接触阻抗',row['quote'],re.I)
                     for row in result.get('rows',{}).get('r',[])):
            fields.pop('r')
        result['connector_pins']=attrs.get('总PIN位数')
        result['warnings']=['总针数仅作为连接依据，接触电阻需另行确认。']
    if p.get('code') in ('C111205','C2836082'):
        result['conflicts'].append('已有该料号的独立手册反例，不能仅凭商城单点采用。请上传同料号手册并复核。')
    return result|dict(source='商城规格',sku=p.get('code'),mpn=p.get('mpn'),manufacturer=p.get('brand'),
                       package=p.get('package'),url=p.get('url'),pdf=p.get('pdf'),kind=kind,sha256=p.get('sha256'))

@lru_cache(maxsize=1)
def indices():
    from sheet_service import snapshots
    from public_model_archive import archive_index
    from sheet_models import family
    records={}
    for code,row in archive_index().items():
        try:
            attrs={k:v.get('normalized') or v.get('source_value') for k,v in json.loads(row['used_parameters']).items()}
        except (ValueError,TypeError,AttributeError):
            attrs={}
        records[code]=dict(code=code,mpn=row['model'],package=row['package'],brand=row['brand'],
             url=row['product_url'],pdf=row['datasheet'],sha256=row['detail_sha256'],attrs=attrs,kind=row['model_family'])
    for p in snapshots():
        records[p['code']]=dict(p,kind=family(p))
    by_name={}
    for record in records.values():
        by_name.setdefault(norm(record['mpn']),[]).append(record)
    return records,by_name


def resolve(part, *, query='', online=False, saved=None, refresh=False, ai=False):
    from .vendor import fetch,preflight,TI_PARTS
    ident=identity(part)
    original=ident['mpn']
    q=norm(query)
    if q and not re.fullmatch(r'[A-Z0-9][A-Z0-9_./+() -]{0,90}',q):
        raise ValueError('替代件请使用完整型号或公开 C 料号')
    sku=(q if re.fullmatch(r'C\d+',q) else '') if q else ident['sku']
    if not re.fullmatch(r'C[1-9]\d{1,10}',sku):
        sku=''
    mpn=(q if not sku else '') if q else original
    records,by_name=indices()
    entries=[];log=[];gaps=[];warnings=[]
    catalog_product=None
    def event(where,state,detail):
        log.append(dict(source=where,state=state,detail=detail,time=now()))
    if saved and not q:
        entries.append(saved)
        event('个人审核库','hit','型号、封装、脚号与功能一致，需在本工程重新确认。')
    else:
        event('个人审核库','miss','未复用已批准版本')
    if sku in records:
        hits=[records[sku]]
    else:
        hits=by_name.get(mpn,[])
    if not mpn and len(hits)==1:
        mpn=norm(hits[0]['mpn'])
    if len(hits)>1:
        warnings.append('同型号有多个品牌或封装，须按 C 料号选择。')
        event('本机型号索引','ambiguous','、'.join(x['code'] for x in hits[:12]))
    family=family_name(mpn)
    if not q and ident['mpn']=='NS4150C' and infer(part)=='AUDIO_BTL':
        from .power import AMP
        entries.append(dict(source='纳芯威公开规格 · 第 7 页',mpn='NS4150C',kind='AUDIO_BTL',params=dict(rf=240000),
              url=AMP,rows=dict(rf=[dict(page=7,line='9.9',quote='内部等效反馈电阻为 240 kΩ，增益还取决于原图外接输入电阻。',token='240 kΩ')]),
              warnings=['只核对了输入电阻与增益关系，CTRL 门限、输入偏置和输出摆幅需要另行确认。']))
        event('已核对的资料索引','hit','NS4150C · 反馈电阻及增益关系')
    if family in LIB:
        p=LIB[family]
        k='LDO_EN' if p['kind']=='ldo' and infer(part)=='LDO_EN' else FAMILY[p['kind']]
        entries.append(dict(source='带来源的系列行为模板',mpn=family,kind=k,params=library_fields(family),
                            url=p['source'],family_only=True,sha256=digest(p),
                            warnings=['需核对厂家、完整订货号与工作范围。输出余量和导通电阻是模板假设。']))
        event('本机芯片索引','family',family+'，用于初步估算')
    else:
        event('本机芯片索引','miss','未找到对应的芯片行为模型。')
    from .sources import package_matches,supported_pdfs,fetch_official,structured_read
    links=package_matches(mpn,'' if q else ident['manufacturer'])
    if links:
        event('原厂包索引','hit',f'命中 {len(links)} 个厂商条目。仅登记来源，不把目录命中算作模型已验证。')
    network_failed=False
    if family in TI_PARTS and (not ident['manufacturer'] or q or re.match(r'^(?:TI\b|TI\(|TEXAS INSTRUMENTS|德州仪器)',ident['manufacturer'])):
        url=TI_PARTS[family][0]
        if online:
            try:
                check=preflight(fetch(family,refresh))
                event('TI 原厂模型','hit',url)
                entries.append(dict(source='TI 原厂 SPICE',url=url,mpn=family,kind='OP',vendor=family,
                                    params={},sha256=check['sha256'],preflight=check,family_only=True))
            except Exception as e:
                network_failed=True
                event('TI 原厂模型','network',str(e)[:200])
        else:
            event('TI 原厂模型','offline',url+'，联网检索关闭。')
    if online and sku and (not hits or refresh):
        from shop_evidence import fetch_by_code
        try:
            p=fetch_by_code(sku)
            if p['code']!=sku:
                raise ValueError('返回的 C 料号不符')
            if not mpn:
                mpn=norm(p['mpn'])
            hits=[p]
            event('嘉立创商城','hit',p['url'])
        except Exception as e:
            import requests
            network_failed=True
            state='restricted' if isinstance(e,requests.HTTPError) and e.response is not None and e.response.status_code in (401,403) else 'network'
            if isinstance(e,ValueError):
                state='unconfirmed'
            event('嘉立创商城',state,'未取得可核对的商品参数。'+str(e)[:180])
    elif not online:
        event('公开资料','offline','本次只查本机。联网时只按公开料号、已核对的厂商目录或手册链接查询。')
    if len(hits)==1:
        p=hits[0]
        from sheet_models import family as product_family
        if sku and p.get('code')==sku:
            catalog_product=dict(mpn=p.get('mpn'),sku=sku,brand=p.get('brand'),package=p.get('package'),
                                 url=p.get('url'),sha256=p.get('sha256'))
        kind=p.get('kind') or product_family(p) or infer(part)
        if kind=='BAT':
            kind='SPEAKER'
        if kind=='M' and infer(part) in ('PMOS','DUAL_NMOS') and not q:
            kind=infer(part)
        if kind=='D' and infer(part)=='DIODE_ARRAY' and not q:
            kind='DIODE_ARRAY'
        if kind=='D' and (infer(part)=='LED' and not q or re.search(r'发光二极管|light.emitting|LED indication',str(p.get('category')),re.I)):
            kind='LED'
        if kind=='LDO' and infer(part)=='LDO_EN' and not q:
            kind='LDO_EN'
        if kind=='DCDC':
            kind='BOOST' if 'boost' in str(p.get('attrs',{})).lower() else 'BUCK'
        if kind not in TYPES:
            kind=infer(part)
        if norm(p['mpn'])!=mpn or sku and p['code']!=sku:
            warnings.append('工程型号、料号与商品条目冲突，请核查版本。')
            event('型号核对','conflict',str(p.get('mpn')))
        else:
            found=source_entry(p,kind)
            if not q and ident['package'] and p.get('package') and norm(p['package'])!=ident['package']:
                found.setdefault('warnings',[]).append('封装名称不一致，须复核脚距、尺寸和引脚。')
            entries.append(found)
            warnings.extend(found['conflicts'])
            event('商品参数','hit',p['code']+' · '+p['mpn'])
    elif not hits:
        event('商城参数索引','miss','未取得匹配的公开条目。')
    if online:
        from pdf_sources import fetch_public_pdf,HOSTS
        from urllib.parse import urlsplit
        old=(part.get('sourceMetadata') or {}).get('datasheetUrl') if not q else None
        pdf=(hits[0].get('pdf') if len(hits)==1 else None) or old or ''
        u=urlsplit(pdf)
        # Do not follow arbitrary project URLs or send document names to search providers.
        if (u.hostname in HOSTS and not u.query and not u.fragment and
                re.fullmatch(r'/[A-Za-z0-9_./%-]{5,300}\.pdf',u.path,re.I)):
            try:
                raw=fetch_public_pdf({'pdf':pdf})
                kind=entries[0]['kind'] if entries else infer(part)
                proof=read_input(dict(file=base64.b64encode(raw).decode(),name='source.pdf'),kind,mpn,ai=ai)
                proof.update(source='公开手册',url=pdf,mpn=mpn,sha256=sha256(raw).hexdigest())
                if not proof['matched']:
                    proof['family_only']=True
                entries.append(proof)
                event('公开手册','hit' if proof['matched'] else 'family',pdf)
            except Exception as e:
                network_failed=True
                event('公开手册','restricted' if '403' in str(e) else 'network',str(e)[:230])
        else:
            event('公开手册','miss','没有可直接复核的公开 PDF，用户可补交原件。')
    if online and not q and not any(e.get('source')=='公开手册' and e.get('matched') and e.get('params') for e in entries):
        for url in supported_pdfs(ident):
            try:
                raw=fetch_official(url)
                kind=entries[0]['kind'] if entries else infer(part)
                proof=structured_read(raw,ident,kind)
                if not proof:
                    proof=read_input(dict(file=base64.b64encode(raw).decode(),name='official.pdf'),kind,mpn,ai=ai)
                    proof.update(source='原厂公开手册',mpn=mpn,sha256=sha256(raw).hexdigest())
                    proof['family_only']=not proof['matched']
                proof['url']=url
                entries.append(proof)
                event('原厂手册','family' if proof.get('family_only') else 'hit',url)
            except Exception as exc:
                network_failed=True
                event('原厂手册','restricted' if '403' in str(exc) else 'network',str(exc)[:185])
    for entry in entries:
        if any(logitem['state']=='conflict' for logitem in log):
            entry.setdefault('warnings',[]).append('本图纸料号存在型号差异，此候选仅供等效试算。')
            entry['identity_conflict']=True
        if entry.get('conflicts'):
            warnings.extend(x for x in entry['conflicts'] if x not in warnings)
        if entry.get('kind') in ('D','LED','SCHOTTKY') and entry.get('params',{}).get('vf') and not entry.get('params',{}).get('current'):
            entry.setdefault('warnings',[]).append('压降缺少对应电流，只按用户或模板电流做趋势演示。')
    if ai and len(entries)>0:
        from astra_reader import choose
        options=[f"{i+1}. {e['source']} {e.get('mpn') or ''} {e['kind']} {e.get('params',{})}" for i,e in enumerate(entries[:25])]
        receipt=choose('为 '+mpn+' 提出一个可解释的等效模型候选。优先匹配身份和参数来源。',options)
        if receipt.get('selected'):
            i=int(receipt['selected'].split('.')[0])-1
            entries[i]['ai_selection']=receipt
            entries.insert(0,entries.pop(i))
    state=('conflict' if warnings else 'unavailable' if entries and not any(e.get('params') or e.get('vendor') for e in entries) else
           'found' if any(not e.get('family_only') and (e.get('params') or e.get('vendor')) for e in entries) else
           'family' if entries else 'network' if network_failed else 'not_found' if online else 'offline')
    if not entries or state in ('family','conflict'):
        gaps.append('需核对完整型号、物理脚序和当前工况的关键参数。')
    if not entries or not any(e.get('params') or e.get('vendor') for e in entries):
        gaps.append('缺少可直接建立模型的数值，无法验证该器件对应的功能。')
    return dict(status=state,query=dict(mpn=mpn,sku=sku),catalog_product=catalog_product,original=ident,manufacturer_links=links,entries=entries,log=log,gaps=gaps,
                impact='影响 '+part['ref']+' 及相连网络 '+'、'.join(part['nets'][:12]),warnings=warnings,
                remedies=REMEDIES,online=online)


def feature(text, *, ai=False):
    text=str(text).strip()
    if len(text)>900:
        raise ValueError('特殊性质请限制在 900 字内')
    options={'internal':'仅内部内核供电，不创建外供端口','bypass':'端口仅供去耦，不可作为外部电源',
             'external':'固定稳压输出可外供','adjustable':'可调稳压或旁路模式，需反馈和模式信息',
             'ambiguous':'不能确认是否允许外供','open':'开漏或开集电极输出','push':'推挽输出',
             'enable':'具有使能或关断泄放','unsupported':'尚无明确模型特性'}
    rules=[('bypass',r'仅.*去耦|只.*电容|仅.*旁路电容'),('internal',r'仅.*(内核|内部)|只供.*(自己|芯片)|不能外供|不可外供|不对外|仅供内用'),
           ('adjustable',r'可调稳压|旁路模式'),('external',r'外供|对外.*(供电|输出)|外部负载|对外可用'),
           ('ambiguous',r'稳压|LDO'),('open',r'开漏|开集|open.drain'),('push',r'推挽|push.pull'),('enable',r'使能|泄放|放电')]
    key=next((k for k,pat in rules if re.search(pat,text,re.I)),'unsupported')
    receipt=None
    if ai and text:
        from astra_reader import choose
        receipt=choose('仅根据这段用户特性描述分类，不足时选择不能确认。'+text,list(options.values()))
        proposed=next((k for k,v in options.items() if v==receipt.get('selected')),None)
        if proposed and key=='unsupported':
            key=proposed if proposed!='external' else 'ambiguous'
    questions={'external':['外供引脚号','额定输出电压','允许外供电流'],
               'ambiguous':['稳压是否允许对外供电','对应引脚','最大负载'],
               'bypass':['去耦引脚','允许电容范围'],'adjustable':['反馈关系','使能或寄存器配置'],
               'internal':['内核供电条件'],'enable':['使能极性','关断泄放电阻']}.get(key,[])
    return dict(key=key,title=options[key],questions=questions,ai=receipt,text=text,
                suggested_kind={'external':'LDO','open':'COMP','push':'COMP','enable':'LDO_EN'}.get(key),
                changes={'open':{'open':1},'push':{'open':0}}.get(key,{}))
