"""Generate bounded SPICE models from user-confirmed rows of a local datasheet."""
import hashlib
import math
import re

from sheet_models import FAMILIES, SCALE, design, evaluate

MPN = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.()+/ -]{2,79}')
NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
FIELDS = {
    'R': [('value', '标称电阻', 'Ω', r'resistance|resistor|阻值|电阻', 1e-6, 1e12)],
    'C': [('value', '标称电容', 'F', r'capacitance|电容|容值', 1e-15, 10)],
    'L': [('value', '标称电感', 'H', r'inductance|电感', 1e-12, 100)],
    'D': [
        ('vf', '正向压降 Vf', 'V', r'\bVf\b|forward voltage|正向压降', .05, 3),
        ('if', '正向测试电流 If', 'A', r'\bIf\b|forward (?:voltage|current)|正向', 1e-9, 150),
        ('temp', '工作点温度，典型值或最大值由你确认', '°C', r'temperature|temp\b|°|℃|\bT[aj]\b|温度', -55, 175),
    ],
    'Q': [
        ('polarity', '管型', 'NPN/PNP', r'\b(?:NPN|PNP)\b', 0, 0),
        ('gain', '正向电流增益 hFE', '', r'\bhfe\b|current gain|增益', 1, 5000),
        ('vce', '测试偏置 VCE（保留正负号）', 'V', r'\bvce\b|current gain|增益', -100, 100),
        ('ic', '测试集电极电流 IC（保留正负号）', 'A', r'\bic\b|current gain|增益', -10, 10),
        ('temp', '测试温度', '°C', r'temperature|temp\b|°|℃|\bT[aj]\b|温度', -55, 175),
    ],
    'M': [
        ('channel', '单管沟道', 'N/P', r'\b[NP][ -]CHANNEL\b|[NP]沟道', 0, 0),
        ('ron', '导通电阻 RDS(on)', 'Ω', r'RDS|on.resistance|导通电阻', 1e-6, 100),
        ('vgs', 'RDS(on) 的测试栅压 VGS（保留正负号）', 'V', r'\bVGS\b|RDS|gate.source|导通', -40, 40),
    ],
    'OP': [('gbw', '增益带宽 GBW', 'Hz', r'GBW|gain.bandwidth|增益带宽', 10, 1e10)],
}


def normalized(text):
    return text.replace('µ','u').replace('μ','u').replace('Ω','Ω').replace('−','-').replace('℃','°C')


def units(unit):
    if unit == 'Ω':
        return r'(?:Ω|ohms?)'
    if unit == '°C':
        return r'(?:°\s*)?C'
    return re.escape(unit)


def numbers_from(text, unit):
    text = normalized(text)
    prefix = r'[GMKkmunpf]?' if unit not in ('','°C') else ''
    unit_pattern = units(unit)
    pattern = rf'(?<![\w.+-])({NUMBER})\s*({prefix})\s*({unit_pattern})(?![\w.])'
    for match in re.finditer(pattern,text,re.I if unit in ('Ω','°C') else 0):
        number,scale,_ = match.groups()
        factor=1e-15 if scale=='f' else SCALE.get(scale)
        if factor is not None:
            yield float(number)*factor,match[0].strip()


def field_values(text, unit):
    if unit == 'NPN/PNP':
        return [(m.upper(),m) for m in re.findall(r'\b(?:NPN|PNP)\b',text,re.I)]
    if unit == 'N/P':
        return [(m.upper(),m.upper()) for m in re.findall(r'\b([NP])[ -]CHANNEL\b|(?<=\b)([NP])沟道',text,re.I)
                for m in [''.join(m)]]
    values=list(numbers_from(text,unit))
    if unit not in ('','°C'):
        # Vendor tables may print a single unit after the last of several columns.
        column=r'(?<![\w.+-])(?:'+NUMBER+r'[ \t]{2,})+('+NUMBER+r')\s*([GMKkmunpf]?)\s*'+units(unit)+r'\s*$'
        match=re.search(column,normalized(text),re.I if unit=='Ω' else 0)
        if match:
            end_value,scale=match.groups()
            factor=1e-15 if scale=='f' else SCALE.get(scale)
            if factor is not None:
                for value in re.findall(NUMBER,normalized(text)[match.start():match.start(1)]):
                    token=value+' '+scale+unit
                    values.append((float(value)*factor,token))
    if unit=='V':
        # Some electrical tables put the unit before the test condition and value.
        row=re.fullmatch(r'\s*Forward voltage\s+V\s*F\s+(mV|V)\s+I\s*F\s*=\s*'+NUMBER+
                         r'\s*[munp]?A\s+('+NUMBER+r')\s*',normalized(text),re.I)
        if row:
            scale=.001 if row[1].lower()=='mv' else 1.
            values.append((float(row[2])*scale,row[2]+' '+('mV' if scale==.001 else 'V')))
    return values


def read_pdf(raw, mpn):
    import fitz
    if not MPN.fullmatch(mpn):
        raise ValueError('请输入手册封面或订货表中的完整厂商型号')
    identity = re.compile(r'(?<![A-Za-z0-9_.+-])'+re.escape(mpn)+r'(?![A-Za-z0-9_.+-])',re.I)
    lines = {}
    pages = set()
    with fitz.open(stream=raw,filetype='pdf') as pdf:
        if pdf.is_encrypted:
            raise ValueError('PDF 受密码保护')
        for page in range(min(25,len(pdf))):
            text = pdf[page].get_text(sort=True)[:65000]
            if identity.search(text):
                pages.add(page+1)
            for index,line in enumerate(text.splitlines(),1):
                if 0 < len(line.strip()) <= 480:
                    lines[f'{page+1}:{index}'] = line.strip()
    if not pages:
        raise ValueError('前 25 页没有可检索的完整型号。请使用同型号的文字版手册。')
    return hashlib.sha256(raw).hexdigest(), sorted(pages), lines


def inspect(raw, request, ai=False):
    mpn,kind = identify(request)
    digest,pages,lines = read_pdf(raw,mpn)
    fields = []
    review={'requested':ai,'called':False,'suggested':0}
    for key,label,unit,pattern,_,_ in FIELDS[kind]:
        matching = []
        fallback = []
        for line_id,text in lines.items():
            values = [token for _,token in field_values(text,unit)]
            if not values:
                continue
            row = {'id':line_id,'quote':text,'values':list(dict.fromkeys(values))}
            if re.search(pattern,text,re.I):
                matching.append(row)
            elif unit:
                fallback.append(row)
        rows = (matching+fallback)[:24]
        suggestion = None
        if ai and matching and 'error' not in review:
            from model_reader import choose
            displayed = [f'第 {row["id"]} 行 {row["quote"]}' for row in matching[:12]]
            try:
                decision = choose(f'{mpn} 的{label}及工况',displayed)
                review.update(called=True,model=decision['model'],revision=decision['revision'],
                              reasoning_effort=decision.get('reasoning_effort'))
                review.setdefault('calls',[]).append(decision.get('codex'))
                if decision['selected'] in displayed:
                    suggestion = matching[displayed.index(decision['selected'])]['id']
                    review['suggested']+=1
            except (ImportError,OSError,ValueError,RuntimeError) as exc:
                review['error']=type(exc).__name__
        fields.append(dict(key=key,label=label,unit=unit,rows=rows,suggested=suggestion))
    return dict(mpn=mpn,kind=kind,pdf_sha256=digest,identity_pages=pages,fields=fields,reader=review)


def identify(request):
    if not isinstance(request,dict):
        raise ValueError('手册请求格式错误')
    mpn,kind = request.get('mpn'),request.get('kind')
    if not isinstance(mpn,str) or not isinstance(kind,str) or kind not in FIELDS:
        raise ValueError('请填写准确的制造商型号并选择器件类型')
    return mpn.strip(),kind


def confirmed_fields(kind, chosen, lines):
    required = {field[0] for field in FIELDS[kind]}
    if not isinstance(chosen,dict) or set(chosen)!=required:
        raise ValueError('请确认每个参数的原文行和值')
    params = {}
    evidence = []
    for key,label,unit,_,minimum,maximum in FIELDS[kind]:
        selected = chosen[key]
        if not isinstance(selected,dict) or not isinstance(selected.get('id'),str) or not isinstance(selected.get('value'),str):
            raise ValueError('参数证据格式错误')
        line_id,token = selected['id'],selected['value']
        text = lines.get(line_id,'')
        options = {original:value for value,original in field_values(text,unit)}
        if token not in options:
            raise ValueError(label+'的值必须来自同一份 PDF 的所选行')
        value = options[token]
        if isinstance(value,float) and not (math.isfinite(value) and minimum<=value<=maximum):
            raise ValueError(label+'超出模型模板的范围')
        params[key] = value
        evidence.append(dict(page=int(line_id.split(':')[0]),line=line_id,quote=text,field=label,value=token))
    return params,evidence


def semiconductor(spec, kind, values, meaning):
    temp = values['temp']
    name = spec['name']
    if kind == 'D':
        vf,i = values['vf'],values['if']
        sat = i/math.expm1(vf/(1.3*8.617333262e-5*(temp+273.15)))
        native = f'.model GENERATED D (IS={sat:.14g} N=1.3 TNOM={temp:g})'
        fixture = [f'Itest 0 out {i:.14g}',f'X1 out 0 {name}']
        body = ['D1 A K localD',native.replace('GENERATED','localD')]
        target,metric = vf,'指定电流下的正向压降 / V'
        scope=f'{temp:g} °C、If={i:g} A、Vf={vf:g} V 的{meaning}单点拟合，N=1.3 为假设；不含反向恢复或结电容。'
    else:
        polarity,gain,ic,vce = (values[k] for k in ('polarity','gain','ic','vce'))
        if not (abs(vce)>=.1 and abs(ic)>=1e-9 and vce*ic>0 and (polarity=='NPN')==(ic>0)):
            raise ValueError('VCE、IC 的符号或偏置与管型不符')
        native=f'.model GENERATED {polarity} (BF={gain:g} IS=1e-15 TNOM={temp:g})'
        fixture=[f'Vbias vcc 0 {vce:g}','Vsense col vcc 0',
                 f'Bservo base 0 V=1e5*(I(Vsense)+{ic:g})',
                 'Vbase b base 0',f'X1 col b 0 {name}',
                 'Bgain out 0 V=abs(I(Vsense)/max(1e-15,abs(I(Vbase))))']
        body=['Q1 C B E localQ',native.replace('GENERATED','localQ')]
        target,metric=gain,'指定偏置下的电流增益 hFE'
        scope=f'{temp:g} °C、VCE={vce:g} V、IC={ic:g} A 的{meaning}增益点模型，IS 为假设；不含饱和及频响特性。'
    lib=[spec['lib'][0],*body,spec['lib'][-1]]
    return spec|dict(lib=lib,native=[native],deck=['Manual analysis',*fixture,*lib,
        f'.temp {temp:g}','.op','.end'],vectors=['out'],measure='last',
        metric=metric,expected=target,scope=scope)


def build(raw, request):
    mpn,kind = identify(request)
    digest,pages,lines = read_pdf(raw,mpn)
    if request.get('confirmed') is not True or digest!=request.get('pdf_sha256'):
        raise ValueError('请重新读取 PDF 并确认型号、表格列及工况')
    selected=request.get('fields')
    params,evidence=confirmed_fields(kind,selected,lines)
    record=dict(mpn=mpn,kind=kind,pdf_sha256=digest,identity_pages=pages,fields=selected,
                lines={entry['line']:entry['quote'] for entry in evidence},meaning=request.get('meaning'))
    return compile_record(record,params,evidence)


def reuse(query):
    import json
    from sheet_service import saved_dir
    if not isinstance(query,str) or not MPN.fullmatch(query.strip()):
        raise ValueError('请输入已保存的厂商型号或模型编号')
    query=query.strip().upper()
    folder=saved_dir()
    matches=[]
    paths=[folder/(query+'.json')] if re.fullmatch(r'PDF_[A-F0-9]{16}',query) else folder.glob('PDF_*.json')
    for path in paths:
        try:
            with path.open(encoding='utf8') as stream:
                raw=stream.read(65537)
            if len(raw)>65536:continue
            record=json.loads(raw)['manual_record']
            if query in (path.stem,str(record['mpn']).upper()):
                matches.append((path,record))
        except (OSError,ValueError,KeyError,TypeError):
            continue
    if not matches:
        raise ValueError('本机还没有该型号的手册模型')
    if len(matches)>1:
        raise ValueError('该型号有多份模型，请输入模型编号：'+'、'.join(path.stem for path,_ in matches[:6]))
    path,record=matches[0]
    _,kind=identify(record)
    params,evidence=confirmed_fields(kind,record['fields'],record['lines'])
    result=compile_record(record,params,evidence)
    if path.stem!=result['product']['code']:
        raise ValueError('已保存模型的标识与证据版本不符')
    return result


def compile_record(record,params,evidence):
    mpn,kind=identify(record)
    digest=record['pdf_sha256']
    pages=record['identity_pages']
    if not MPN.fullmatch(mpn) or not re.fullmatch(r'[a-f0-9]{64}',digest):
        raise ValueError('手册来源标识无效')
    meaning=record['meaning']
    if meaning not in ('典型值','最大值','最小值','标称值'):
        raise ValueError('请确认所选参数是标称、典型、最大或最小值')
    if kind in ('R','C','L') and meaning!='标称值':
        raise ValueError('R/C/L 模型需要标称值')
    attrs = {}
    fmt=lambda key,unit: f'{params[key]:.14g}{unit}'
    if kind in ('R','C','L'):
        key,unit={'R':('阻值','Ω'),'C':('容值','F'),'L':('电感值','H')}[kind]
        attrs[key]=fmt('value',unit)
    elif kind=='D':
        attrs['正向压降(Vf)']=fmt('vf','V')+'@'+fmt('if','A')
    elif kind=='Q':
        attrs.update({'晶体管类型':params['polarity'],'直流电流增益(hFE)':fmt('gain','')})
    elif kind=='M':
        vgs=params['vgs']
        if not (abs(vgs)>=.1 and (vgs>0)==(params['channel']=='N')):
            raise ValueError('测试栅压极性与沟道不符')
        attrs.update({'数量':'1个'+params['channel']+'沟道','导通电阻(RDS(on))':fmt('ron','Ω')+'@'+fmt('vgs','V')})
    else:
        attrs['增益带宽积(GBW)']=fmt('gbw','Hz')
    import json
    version=json.dumps([mpn.upper(),digest,kind,params,record['fields'],meaning],sort_keys=True,ensure_ascii=True)
    code='PDF_'+hashlib.sha256(version.encode()).hexdigest()[:16].upper()
    product=dict(code=code,mpn=mpn,url='',pdf='',sha256=digest,brand='',manual_only=True,attrs=attrs,
                 category=FAMILIES[kind][0])
    spec=design(product)
    if kind in ('D','Q'):
        spec=semiconductor(spec,kind,params,meaning)
    check=evaluate(spec)
    spec.update(assurance='manual_parameter_check',lab_only=kind in ('M','OP'),
                manual_evidence=evidence,pdf_sha256=digest,identity_pages=pages,meaning=meaning)
    if kind in ('R','C','L'):
        spec['nominal_value']=params['value']
    if kind=='M':
        spec['scope']+='；手册列类型：'+meaning
    return dict(status='model_ready' if check['passed'] else 'test_failed',product=product,
                spec=spec,check=check,source_status='本地数据手册',manual_record=record,
                reader={'model':'手册参数确认','decision':'使用选定的原文行和单位生成模板，复跑所列工作点'})
