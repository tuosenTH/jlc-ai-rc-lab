"""Identified, bounded current references and portable, explicitly user-supplied load records."""
from hashlib import sha256
import base64
import re

from .inventory import identity, digest, target
from .static_loads import MODES, milliamps, option
from .static_plan import LOADS


def usb_state(model, state):
    """Map an explicitly characterized state to rail and upstream current, all in A."""
    from .scenario_timeline import number, require
    require(model, 'rail_V', 'bus_V', 'conversion', 'modes')
    rail = number(model['rail_V'], 'rail_V', positive=True)
    bus = number(model['bus_V'], 'bus_V', positive=True)
    require(model['modes'], state)
    row = model['modes'][state]
    components = ('phy_A','cpu_A','dma_A','peripheral_A','external_A')
    require(row, *components)
    currents = {k:number(row[k], k, 0) for k in components}
    total = sum(currents[k] for k in components[:-1])
    kind = model['conversion']
    if kind == 'buck' and rail <= bus:
        eta = number(model.get('efficiency'), 'efficiency', high=1, positive=True)
        upstream = total*rail/(bus*eta)
    elif kind == 'ldo' and rail <= bus:
        upstream = total+number(model.get('iq_A'), 'iq_A', 0)
    elif kind == 'self':
        upstream = 0.
    elif kind == 'direct' and rail == bus:
        upstream = total
    else:
        raise ValueError('USB 供电结构或电压不支持')
    return currents | dict(rail_A=total, bus_A=upstream+currents['external_A'])

# SKU, package, physical pins, control pin indices (one based), valid supply range,
# low/high input levels, data sheet revision, page of thresholds and file fingerprint.
TI = {
    'TPS22918DBVR': ('C131941','SOT-23-6','VIN GND ON CT QOD VOUT',[3],(1,5.5),(.5,1),
        'SLVSD76C',4,'766d8364c068a616f89506ab8bc777162d8716edc8a6a5d939ebdf4ed2aeb046'),
    'TLV62569DBVR': ('C141836','SOT-23-5','EN GND SW VIN FB',[1],(2.5,5.5),(.4,1.2),
        'Rev C',4,'09b7433e90311c1814d60cae392ea1f18cd93f4a355d7d6c10ca41187af9f93f'),
    'SN74AHCT1G125DBVR': ('C7484','SOT-23-5','OE# A GND Y VP',[1],(4.5,5.5),(.8,2),
        'SCLS378P',4,'564b239f73ff629f960832fa7e1c64f6a651eea28f64115ecefcdb7af22ca416'),
    'SN74LVC541APWR': ('C113281','TSSOP-20','OE1# A1 A2 A3 A4 A5 A6 A7 A8 GND Y8 Y7 Y6 Y5 Y4 Y3 Y2 Y1 OE2# VP',
        [1,19],(2.7,3.6),(.8,2),'Rev O',6,'1341bf46dbe37ed3dd3a83767c09a607e760baba6ab541e69708d5c282b08f71'),
    'TPS2552DBVR': ('C46506','SOT-23-6','IN GND EN FAULT ILIM OUT',[3],(2.5,6.5),(.66,1.1),
        'SLVS841G',5,'b6a2d18ce02fb21eafcc7e1f1d8c4d69074cac38fad44d496682f3393f26445e'),
    'TPS25820DSSR': ('C2863322','WSON-12-EP(2X3)','IN IN CHG EN FAULT# SINK# POL# REF CC1 GND CC2 OUT GND',
        [4],(4.5,5.5),(.8,2),'SLVSE24C',4,'76b5dd11522e9c6dd49b416f9ae28006a545eda2149f1d7cfb3ea1c52c345ae9'),
    'TPS61023DRLR': ('C919459','SOT-563-6','FB EN VIN GND SW VOUT',[2],(1.8,5.5),(.35,1.2),
        'SLVSF14B',5,'7eab2b80493cb384f63e5fee8b70f5d33950c63b17fd2f37e66c01fa44a9eaf7'),
}


def pins_confirmed(part, numbers, *, check_names=False):
    """When native pin evidence exists, do not silently override its NC markers."""
    from .inventory import norm
    if part.get('pending_roles') or any(
            v != part['ref']+' 类型 UNSUPPORTED 尚未接入求解器' for v in part.get('unresolved', [])):
        return False
    native = (part.get('sourceMetadata') or {}).get('pins')
    if native is None:
        return True
    if not isinstance(native,list) or any(not isinstance(p,dict) for p in native):
        return False
    by_num = {str(p.get('number')):p for p in native}
    roles = dict(identity(part)['pins'])
    if len(by_num)!=len(native):
        return False
    for n in numbers:
        if n not in by_num or by_num[n].get('nc') or n not in roles:
            return False
        if check_names:
            name = norm(by_num[n].get('name'))
            if name != roles[n] and not (roles[n]=='VP' and name=='VCC'):
                return False
    return True


def ti_sheet(part):
    i = identity(part)
    spec = TI.get(i['mpn'])
    if not spec or part.get('pending_roles') or (part.get('review') or {}).get('replacement'):
        return None
    sku, package, roles, controls, limits, levels, version, page, fingerprint = spec
    pins = [[str(k),role] for k,role in enumerate(roles.split(),1)]
    if (i['manufacturer'].split('(')[0] not in ('TI','TEXAS INSTRUMENTS','德州仪器')
            or i['sku'] and i['sku'] != sku or i['package'] and i['package'] != package
            or i['pins'] != pins or len(part['nets']) != len(pins)
            or len(part['pin_numbers']) != len(pins) or len(part['pin_roles']) != len(pins)):
        return None
    required = {n for n,role in pins if role in ('IN','VIN','VP','GND','CHG','REF','ILIM')}
    required.update(str(n) for n in controls)
    if not pins_confirmed(part,required,check_names=True):
        return None
    for role in ('IN','GND'):
        if len({net for (_,r),net in zip(pins,part['nets']) if r==role})>1:
            return None
    code = re.sub('(DBVR|PWR|DSSR|DRLR)$','',i['mpn']).lower()
    return dict(url='https://www.ti.com/lit/ds/symlink/'+code+'.pdf', version=version, sha256=fingerprint,
                controls=controls, supply_V=limits, levels=levels, page=page, code=code,
                active_low=code in ('sn74ahct1g125','sn74lvc541a','tps2552'),
                control_max_V=6.5 if code=='tps2552' else 5.5)


def ti_options(part):
    sheet = ti_sheet(part)
    if not sheet:
        return []
    result = []
    def add(mode,label,page,volts,condition,typ,maximum,control=None,**limits):
        for column,value in [('typ',typ),('max',maximum)]:
            if value is None:
                continue
            row = option(mode,label,str(value)+' µA',column,condition,sheet['url'],page,
                test_v=volts,version=sheet['version'],sha256=sheet['sha256'],partial=True,
                required_control_V=control,ti_conditions=True,source='TI 手册 · 芯片自身',**limits,
                caution='仅芯片自身静态分量。须核对输入与输出条件，未模拟开关通路、转换损耗或动态负载。')
            row['key'] = 'local-'+digest([identity(part),row])[:24]
            result.append(row)
    code = sheet['code']
    if code == 'tps22918':
        for vin,iq,mx,off in [(5,8.7,16,4.5),(3.3,8.3,15,3.5)]:
            add('idle',f'{vin} V 导通空载',5,vin,'ON = 5 V，输出空载。典型值 25 °C。',iq,mx,5)
            add('sleep',f'{vin} V 关断',5,vin,'ON 和 VOUT 均为 0 V。典型值 25 °C。',.5,off,0,output_V=0)
    elif code == 'tlv62569':
        add('idle','停止开关时的静态电流',4,5,'结温 25 °C，未开关。未包含负载转换电流。',35,None)
        add('sleep','关断',4,5,'结温 25 °C，EN = 0 V。',.1,2,0)
    elif code == 'sn74ahct1g125':
        add('idle','静态空载，25 °C',5,5.5,'输入均为 VCC 或地，IO = 0，25 °C。',None,1)
        add('idle','静态空载，全温列',5,5.5,'输入均为 VCC 或地，IO = 0，−40 至 125 °C。',None,10)
    elif code == 'sn74lvc541a':
        add('idle','静态空载',7,3.6,'输入均为 VCC 或地，IO = 0，−40 至 85 °C。',None,10)
    elif code == 'tps2552':
        add('sleep','关断空载',7,6.5,'EN 为高电平，OUT 空载，FAULT 上拉 10 kΩ。',.1,1,6.5)
        for k,typ,mx in [(20,120,150),(210,100,130)]:
            add('idle',f'导通空载 · {k} kΩ',7,6.5,f'EN 接地，OUT 空载，ILIM {k} kΩ，FAULT 上拉 10 kΩ。',
                typ,mx,0,resistor=('ILIM',k*1000))
    elif code == 'tps25820':
        base = dict(resistor=('REF',100000),supply_range_V=(4.5,5.5))
        cond = 'IN 4.5–5.5 V，REF 100 kΩ，典型值 25 °C。'
        add('sleep','关闭',7,None,cond+'EN 接地，CHG 接 IN，结温 −40 至 85 °C。',None,1,0,chg_V='IN',**base)
        add('idle','CC 开路',7,None,cond+'EN、CHG 接 IN，结温 −40 至 85 °C。',1,4,'IN',chg_V='IN',**base)
        for label,low,high in [('电子标记线缆',(232,275),(332,380)),('普通线缆',(210,250),(310,355))]:
            for chg,(typ,mx) in [(0,low),('IN',high)]:
                add('active',f'已接收电端 · {label} · CHG 接'+('地' if chg==0 else '输入'),7,None,
                    cond+'EN 接 IN，包含 CC 流入 Rd 的电流，VBUS 负载另计。',typ,mx,'IN',chg_V=chg,**base)
    # TPS61023 has separate VIN and VOUT currents. Do not add them on one supply.
    return result


def flash_options(part):
    """Winbond Rev D, printed p. 61 (PDF 62). No implied SPI or power-down state."""
    i = identity(part)
    roles = 'CS# DO IO2 GND DI CLK IO3 VP'.split()
    if (i['mpn']!='W25Q128JVSIQ' or i['sku']!='C97521'
            or i['manufacturer'].split('(')[0].strip()!='WINBOND'
            or i['package'] not in ('','SOIC-8','SOIC-8-208MIL','SOP-8-208MIL')
            or i['pins']!=[[str(k),r] for k,r in enumerate(roles,1)]
            or len(part['nets'])!=8 or part['nets'][3]==part['nets'][7]
            or not pins_confirmed(part,('1','4','8'))):
        return []
    url='https://www.part-elec.com/datasheet/winbond/W25Q128JVSIQ.pdf'
    rows=[]
    def add(mode,label,token,column,condition):
        row=option(mode,label,token,column,condition,url,62,source='Winbond W25Q128JV · Rev D 第 61 页',
                   caution='需确认片选、固件指令、总线状态和工作电压。',supply_range_V=(2.7,3.6))
        row['key']='local-'+digest([i,row])[:24]
        rows.append(row)
    for mode,label,typ,mx in [('idle','待机 ICC1',10,60),('sleep','掉电指令 ICC2',1,20)]:
        for column,value in [('typ',typ),('max',mx)]:
            add(mode,label,f'{value} µA',column,'/CS 接 VCC，各输入为地或 VCC。')
    for mhz,mx in [(50,15),(80,18),(104,20)]:
        add('active',f'{mhz} MHz 读取 ICC3',f'{mx} mA','max','DO 开路，时钟在 0.1 至 0.9 VCC 间变化。')
    return rows


def condition_gaps(part, row, item, volts, rows):
    """Compare electrical test conditions to the actual point, independently of logic state."""
    issues = []
    ports = row['ports']
    reference = volts.get(ports.get('return'))
    def relative(net):
        if reference is not None and net in volts:
            return volts[net]-reference
    def describe(value):
        return '未知' if value is None else f'{value:.6g} V'
    power = relative(ports.get('supply'))
    if item.get('test_V') is not None and (power is None or abs(power-item['test_V'])>1e-6):
        issues.append(f"芯片端电压为 {describe(power)}，手册测试电压为 {item['test_V']:g} V。")
    if item.get('supply_range_V'):
        lo,hi = item['supply_range_V']
        if power is None or not lo-1e-8<=power<=hi+1e-8:
            issues.append(f'输入电压为 {describe(power)}，需在 {lo:g}–{hi:g} V 内。')
    if not item.get('ti_conditions'):
        return issues
    doc = ti_sheet(part)
    if not doc:
        return issues+['器件身份与工作条件待核。']
    roles = dict(zip(part['pin_roles'],part['nets']))
    control = part['pin_roles'][doc['controls'][0]-1]
    for name,field in [(control,'required_control_V'),('CHG','chg_V'),('VOUT','output_V')]:
        target = item.get(field)
        if target is None:
            continue
        value = relative(roles.get(name))
        required = power if target=='IN' else target
        if value is None or required is None or abs(value-required)>1e-6:
            expected = '应与 IN 等电位' if target=='IN' else f'应为 {target:g} V'
            prefix = '控制脚与手册测试条件不符，' if name==control else ''
            issues.append(f'{prefix}{name} 电压为 {describe(value)}，测试时{expected}。')
    if 'resistor' in item:
        role,ohms = item['resistor']
        net = roles.get(role)
        parts = [r for r in rows.values() if r['id']!=row['id'] and net in r['nets'] and r['kind'] not in ('open','C')]
        if (not net or len(parts)!=1 or parts[0]['kind']!='R' or ports.get('return') not in parts[0]['nets']
                or parts[0]['params']['ohm'] != ohms):
            issues.append(f'未确认 {role} 经单个 {ohms/1000:g} kΩ 电阻接参考端。')
    return issues


ORIGINS = {'estimate':'估算','measured':'实测录入','manual':'手册录入'}
FORMAT = 'rc-load-v1'


def binding(part,row):
    """Bind the actual supply and return pins, including any joined pin groups."""
    i = identity(part)
    nets = part['nets']
    pos,ret = (row['ports'].get(k) for k in ('supply','return'))
    if (row['kind'] not in LOADS or not pos or not ret or pos == ret or not i['mpn']
            or not nets or len(i['pins']) != len(nets) or len(set(dict(i['pins']))) != len(nets)
            or len(part['pin_roles']) != len(nets) or len(part['pin_numbers']) != len(nets)
            or any(not num.strip() for num,_ in i['pins']) or part.get('pending_roles')
            or (part.get('review') or {}).get('replacement') or pos not in nets or ret not in nets):
        return None
    if not pins_confirmed(part,[num for (num,_), net in zip(i['pins'],nets) if net in (pos,ret)]):
        return None
    return digest([i,[1 if n == pos else -1 if n == ret else 0 for n in nets]])


def record(part,row,value,*,create=False):
    """Validate on every solve. A checksum detects stale fields, it does not certify a reading."""
    from .static_profiles import scenario_digest
    key = binding(part,row)
    if not key:
        raise ValueError('请核对型号、物理脚号和供电对，再保存个人参数。')
    base = dict(format=FORMAT, binding=key,mpn=identity(part)['mpn'])
    fields = {'origin','token','mode','condition','reference','test_V','page','pdf_sha256'}
    if not isinstance(value,dict) or set(value) != (fields if create else fields | set(base) | {'checksum'}):
        raise ValueError('个人参数记录字段不完整。')
    def text(k,size,needed=True):
        v = value[k]
        if (not isinstance(v,str) or len(v)>size or needed and not v.strip()
                or any(ord(x)<32 for x in v)):
            raise ValueError('请填写有效的模式、条件和依据，检查文字长度。')
        return v.strip()
    origin = text('origin',12)
    mode = text('mode',12)
    if origin not in ORIGINS or mode not in MODES:
        raise ValueError('请选择参数来源与模式。')
    token = text('token',32)
    milliamps(token)
    volts = value['test_V']
    if volts is not None and (type(volts) not in (int,float) or not 0 < volts <= 1000):
        raise ValueError('测试电压须为正数，单位 V。')
    if origin != 'estimate' and volts is None:
        raise ValueError('手册或实测记录需要测试电压。')
    page = value['page']
    file_hash = text('pdf_sha256',64,False)
    if origin == 'manual':
        if type(page) is not int or not 1 <= page <= 100000 or file_hash and not re.fullmatch('[a-f0-9]{64}',file_hash):
            raise ValueError('请核对手册页码和文件指纹。')
    elif page is not None or file_hash:
        raise ValueError('非手册记录不应带有页码和 PDF 指纹。')
    result = dict(base,origin=origin,token=token,mode=mode,condition=text('condition',240),
                  reference=text('reference',200),test_V=volts,page=page,pdf_sha256=file_hash)
    result['checksum'] = scenario_digest(result)
    if not create and result != value:
        raise ValueError('记录已变化或型号、脚序、供电对不一致，请重新建立。')
    return result


def personal(part,row,value):
    item = record(part,row,value)
    return option(item['mode'],MODES[item['mode']],item['token'],'ref',item['condition'],'',item['page'] or 1,
                  source='个人参数 · '+ORIGINS[item['origin']],test_v=item['test_V'],personal=item,
                  caution='个人记录仅用于指定条件下的估算，来源和适用性由录入者确认。') | {'url':'','page':item['page']}


def make_record(g,req,store=None):
    from .static_dc import prepare_rows
    scenario = req.get('scenario')
    if not isinstance(scenario,dict):
        raise ValueError('请提供当前场景。')
    part = target(g,req.get('id'))
    data,rows,ground = prepare_rows(g,scenario,store)
    row = rows[part['id']]
    if set(row['nets']).intersection(g.get('quarantine',{}).get('nets',[])):
        raise ValueError('含待核连线，不能绑定个人参数。')
    result = record(part,row,req.get('record'),create=req.get('create') is True)
    return dict(record=result,mA=milliamps(result['token']))


def extract(g,req):
    """Return text leads only. Never interpret a split table or adopt a mode implicitly."""
    from .citations import parse, product_match
    part = target(g,req.get('id'))
    mpn = identity(part)['mpn']
    payload = req.get('pdf')
    if not isinstance(payload,str) or len(payload)>16*1024*1024:
        raise ValueError('请选择不超过 12 MiB 的文字版 PDF。')
    try:
        raw = base64.b64decode(payload,validate=True)
        if not raw.startswith(b'%PDF-'):
            raise ValueError
        pages = parse(raw)
    except Exception as exc:
        raise ValueError('无法读取手册，请检查 PDF、密码和文字层。') from exc
    match = product_match(mpn,pages)
    fingerprint = sha256(raw).hexdigest()
    from .static_supply import USB_PACKAGES, sheet as supply_sheet
    from .static_loads import catalog
    sheet = ti_sheet(part) or (supply_sheet(part) if mpn in USB_PACKAGES else None)
    verified = []
    if match and sheet and fingerprint==sheet['sha256']:
        verified = [dict(item,version=sheet.get('version') or sheet.get('title')) for item in catalog(part)
                    if item.get('sha256')==fingerprint]
    hits = []
    if match:
        label = re.compile(r'\b(?:I(?:Q|CC|DD|SD|STB|SLP)\d*|(?:supply|shutdown|sleep|standby|quiescent|operating|active)\s+current)\b|(?:静态|工作|待机|睡眠|供电|关断)电流',re.I)
        reject = re.compile(r'output current|leakage|absolute maximum|sink current|ΔI|∆I|输出电流|漏电|绝对最大',re.I)
        for page,lines in pages.items():
            for line,quote in lines:
                if not label.search(quote) or reject.search(quote) or len(hits)>=40:
                    continue
                tokens = re.findall(r'(?<![\w.+\-±])\d+(?:\.\d+)?\s*(?:nA|uA|μA|µA|mA|A)(?![\w/])',quote)
                # Preserve a row with several columns for review without guessing its typical value.
                if re.search(r'\d\s+\d+(?:\.\d+)?\s*(?:nA|uA|μA|µA|mA|A)\b',quote):
                    tokens = []
                # An output-current condition may be the only inline ampere value.
                if (re.search(r'\bI\s*_?(?:OUT|O|L|LOAD|LED|SINK|IN\s*RUSH)\d*\b|负载电流|空载|输出端|[≥≤<>±~]|(?:\d|\.)\s*(?:[-–—至/,，]|to)\s*\d',quote,re.I)
                        or re.search(r'\b(?:max(?:imum)?|min(?:imum)?)\b|最大|最小',quote,re.I)):
                    tokens = []
                if tokens:
                    try:
                        if not milliamps(tokens[0]):
                            tokens = []
                    except ValueError:
                        tokens = []
                modes = set()
                for mode,pattern in [('idle','standby|quiescent|待机|静态'),('sleep','sleep|shutdown|关断|睡眠'),
                                     ('active','operating|active|工作')]:
                    if re.search(r'(?<![a-z])(?:'+pattern+r')(?![a-z])',quote,re.I):
                        modes.add(mode)
                hits.append(dict(page=page,line=line,quote=quote,mode=next(iter(modes)) if len(modes)==1 else None,
                                 token=tokens[0] if len(tokens)==1 else None))
    return dict(mpn=mpn,match=match,rows=hits,verified=verified,sha256=fingerprint,pages=len(pages),
                scope='仅检索前 65 页及末 18 页文字。需核对型号、模式、列、温度、电压和单位。没有自动采用。')
