"""Read a single EasyEDA Pro V2 schematic from an uploaded SQLite database."""
import base64
from collections import defaultdict
import gzip
import io
import json
import math
import re
import sqlite3
from pathlib import Path

MODEL_ROLES = {
    **dict.fromkeys(('1N4148W','BAT54','1N4007','1N5819'), ('A','K')),
    **dict.fromkeys(('MMBT3904','MMBT3906'), ('C','B','E')),
}
# Fixed educational models; none represents a specific manufacturer MPN.
EDUCATIONAL_MODELS={
    'GENERIC-SI-DIODE':('D','D',('A','K'),'教学硅二极管：用于整流和开断示例，无具体厂商型号或反向恢复数据。'),
    'GENERIC-NPN-1':('Q','NPN',('C','B','E'),'教学硅 NPN：用于放大、截止和饱和示例，无具体厂商型号。'),
    'GENERIC-PNP-1':('Q','PNP',('C','B','E'),'教学硅 PNP：用于共射放大示例，无具体厂商型号。'),
    'GENERIC-OPAMP-1':('U','OPAMP',('POS','NEG','VP','VN','OUT'),
        '教学通用运放：单电源、单极点、约 1 MHz GBW，输出近电源轨限幅；不代表原厂模型。'),
    'GENERIC-COMP-1':('U','COMP',('POS','NEG','VP','VN','OUT'),
        '教学通用推挽比较器：高低电平跟随电源轨，过零平滑；不模拟内部滞回、延时或功耗。'),
    'GENERIC-NMOS-1':('M','NMOS',('D','G','S','B'),
        '教学通用 NMOS：四端 SPICE LEVEL=1，阈值约 +1 V；不代表原厂模型。'),
    'GENERIC-PMOS-1':('M','PMOS',('D','G','S','B'),
        '教学通用 PMOS：四端 SPICE LEVEL=1，阈值约 −1 V；不代表原厂模型。'),
}
_catalog_file=Path(__file__).resolve().parent/'models'/'catalog.json'
CATALOG=json.loads(_catalog_file.read_text('utf8')) if _catalog_file.is_file() else {}
def model_roles(name):
    if name in EDUCATIONAL_MODELS:return EDUCATIONAL_MODELS[name][2]
    if name in CATALOG:return ('A','K') if CATALOG[name]['type']=='D' else ('C','B','E')
    return MODEL_ROLES.get(name,())

def model_kind(name):
    if name in EDUCATIONAL_MODELS:return EDUCATIONAL_MODELS[name][0]
    kind=model_roles(name)
    return 'D' if kind==('A','K') else 'Q' if kind==('C','B','E') else None

def model_card_path(name):
    return _catalog_file.parent/(name+'.lib')


def model_available(name):
    return (name in EDUCATIONAL_MODELS or bool(CATALOG.get(name, {}).get('card'))
            or name in MODEL_ROLES and model_card_path(name).is_file())


PIN_ROLE = {'ANODE':'A','CATHODE':'K','COLLECTOR':'C','BASE':'B','EMITTER':'E',
            'DRAIN':'D','GATE':'G','SOURCE':'S','BULK':'B','BODY':'B',
            'IN+':'POS','IN-':'NEG','V+':'VP','V-':'VN','VCC':'VP','VEE':'VN','VDD':'VP','VSS':'VN',
            'NONINV':'POS','INV':'NEG','OUTPUT':'OUT'}

MAX_RECORD_BYTES = 8_000_000
MAX_PROJECT_RECORD_BYTES = 64 * 1024 * 1024


def records(raw, *, charge=None):
    if not isinstance(raw,str):
        raise ValueError('工程记录格式无效')
    if raw.startswith('base64'):
        with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(raw[6:], validate=True))) as stream:
            data = stream.read(MAX_RECORD_BYTES+1)
        size=len(data)
        if size>MAX_RECORD_BYTES:raise ValueError('图纸记录数据过大')
        raw = data.decode('utf-8-sig')
    else:
        size=len(raw.encode('utf8'))
    if size>MAX_RECORD_BYTES:raise ValueError('图纸记录数据过大')
    if charge:charge(size)
    return [json.loads(line) for line in raw.splitlines() if line.strip()]

def attributes(rows):
    result = defaultdict(dict)
    for row in rows:
        if row[0] == 'ATTR':
            result[row[2]][row[3]] = row[4]
    return result

def magnitude(value, kind):
    text = str(value).strip().replace('μ','u').replace('µ','u').replace(' ','')
    # Accept common EDA engineering notations without treating NC/DNP as a value.
    if kind=='C':
        text=re.sub(r'([UNP])(?=[fF]?$)',lambda m:m[1].lower(),text)
    if kind=='R':
        text=re.sub(r'^(\d+)[Rr](\d+)(?:Ω)?$',r'\1.\2',text)
    suffix = r'(?:Ω|[Rr]|[Oo]hm[s]?)?' if kind == 'R' else r'[Ff]?'
    m = re.fullmatch(r'(\d+(?:\.\d*)?|\.\d+)([eE][+-]?\d+)?(meg|[GgMkKmunpf]?)'+suffix,text)
    if not m:
        raise ValueError('无法识别元件值 '+str(value))
    scale = {'':1,'G':1e9,'g':1e9,'M':1e6,'meg':1e6,'k':1e3,'K':1e3,'m':.001,'u':1e-6,'n':1e-9,'p':1e-12,'f':1e-15}
    result = float(m[1]+(m[2] or ''))*scale[m[3]]
    if not math.isfinite(result) or result <= 0:
        raise ValueError('元件值必须为有限正数')
    return result

class Connections:
    def __init__(self):
        self.parent = {}
    def root(self, p):
        self.parent.setdefault(p,p)
        while p != self.parent[p]:
            self.parent[p] = self.parent[self.parent[p]]
            p = self.parent[p]
        return p
    def join(self, a,b):
        self.parent[self.root(a)] = self.root(b)

def transform(x,y,instance):
    angle = math.radians(instance[5] or 0)
    rx=x*math.cos(angle)-y*math.sin(angle)
    ry=x*math.sin(angle)+y*math.cos(angle)
    if instance[6]:
        rx = -rx
    return (round(instance[3]+rx,5),round(instance[4]+ry,5))

def parse_project(data):
    if len(data)>32*1024*1024 or not data.startswith(b'SQLite format 3\0'):
        raise ValueError('请选择 32 MB 以内的 V2 SQLite .eprj 文件')
    db=sqlite3.connect(':memory:')
    try:
        db.deserialize(data)
        db.execute('pragma trusted_schema=off')
        db.execute('pragma query_only=on')
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,32*1024*1024)
        sql_steps=25000
        remaining=MAX_PROJECT_RECORD_BYTES

        def progress():
            nonlocal sql_steps
            sql_steps-=1
            return sql_steps<=0

        def charge(size):
            nonlocal remaining
            remaining-=size
            if remaining<0:raise ValueError('工程图纸及符号解压总量超限')

        db.set_progress_handler(progress,1000)
        db.set_authorizer(lambda action,*_: sqlite3.SQLITE_OK
                          if action in (sqlite3.SQLITE_SELECT,sqlite3.SQLITE_READ) else sqlite3.SQLITE_DENY)
        tables=dict(db.execute("select name,type from sqlite_schema"))
        if any(tables.get(n)!='table' for n in ('documents','components','attributes')):
            raise ValueError('文件缺少 V2 工程数据表')
        docs=db.execute('select display_title,dataStr from documents where docType=1 limit 2').fetchall()
        if len(docs)!=1:
            raise ValueError('首版支持单张原理图，请提供单页工程')
        rows=records(docs[0][1],charge=charge); attrs=attributes(rows)
        if not rows or rows[0][:2]!=['DOCTYPE','SCH']:
            raise ValueError('无法识别 V2 图页记录')
        links=Connections(); wires=[]; named=defaultdict(list); power_named=defaultdict(list); parts=[]; issues=[]
        if any(row[0] in ('BUS','BUSENTRY') for row in rows):
            issues.append('图页包含总线或总线入口，超出当前连接模型范围')
        for row in rows:
            if row[0]!='WIRE':
                continue
            label=attrs[row[1]].get('NET')
            for path in row[2]:
                coords=list(zip(path[::2],path[1::2]))
                for a,b in zip(coords,coords[1:]):
                    links.join(a,b); wires.append((a,b))
                if coords and label:
                    named[str(label)].append(coords[0])
        cache={}
        for inst in rows:
            if inst[0]!='COMPONENT':
                continue
            att=attrs[inst[1]]
            dev=dict(db.execute('select key,value from attributes where device_uuid=?',(att.get('Device'),)))
            info=dev|att
            sid=info.get('Symbol')
            if sid not in cache:
                entry=db.execute('select docType,dataStr from components where uuid=?',(sid,)).fetchone()
                cache[sid]=(entry[0],records(entry[1],charge=charge)) if entry else (0,[])
            dtype,sym=cache[sid]
            if dtype==20:
                continue
            pinlist=[]; numbers=[]; roles=[]; active=True
            pin_attributes=attributes(sym)
            for rec in sym:
                if rec[0]=='PART':
                    active=not inst[2] or rec[1]==inst[2]
                if rec[0]=='PIN' and active:
                    p=transform(rec[4],rec[5],inst)
                    links.root(p);pinlist.append(p)
                    numbers.append(str(attrs.get(inst[1]+rec[1],{}).get('NUMBER') or pin_attributes[rec[1]].get('NUMBER','')))
                    role=str(attrs.get(inst[1]+rec[1],{}).get('NAME') or pin_attributes[rec[1]].get('NAME','')).strip().upper()
                    roles.append(PIN_ROLE.get(role,role))
            ref=str(info.get('Designator') or inst[1])
            if dtype==18 and len(pinlist)==1:
                net=info.get('Global Net Name') or info.get('Name')
                if net:
                    named[str(net)].append(pinlist[0]);power_named[str(net)].append(pinlist[0])
                else: issues.append(ref+' 电源符号缺少网络名')
                continue
            kind=ref[:1].upper()
            issue_begin=len(issues)
            devrow=db.execute('select title from devices where uuid=?',(att.get('Device'),)).fetchone() if tables.get('devices')=='table' else None
            identities=[str(v).strip() for v in [*[info.get(k) for k in ('Manufacturer Part','Manufacturer Part Number','型号','Value','Name')],devrow[0] if devrow else None,inst[2].rsplit('.',1)[0]] if v]
            sku=next((str(v).upper() for key,v in info.items() if re.search(r'lcsc|supplier part|立创|供应商编号',key,re.I) and re.fullmatch(r'C\d+',str(v),re.I)),None)
            pending_roles=[]
            val=next((str(info[k]) for k in ('Value','Resistance','Capacitance','阻值','容值','电阻','电容') if info.get(k)), '')
            if kind in ('D','Q','U','M'):
                model=next((v.upper() for v in identities if model_kind(v.upper())==kind),None)
                required=model_roles(model)
                if not model:
                    issues.append(ref+' 缺少该器件类型的受支持模型')
                elif len(roles)!=len(required):
                    issues.append(ref+' 引脚数量与模型不匹配')
                elif sorted(roles)!=sorted(required):
                    val=model
                    pending_roles=list(required)
                else:
                    order=[roles.index(r) for r in required]
                    pinlist=[pinlist[i] for i in order];numbers=[numbers[i] for i in order]
                    roles=list(required);val=model
                if model and not model_available(model):
                    issues.append(f'{ref} 已识别 {model}，当前安装缺少对应仿真模型')
            elif kind not in ('R','C') or len(pinlist)!=2 or not re.fullmatch(r'[RC]\d+[A-Za-z]?',ref,re.I):
                kind='?';issues.append(ref+' 缺少已支持的二端元件模型')
            else:
                try:magnitude(val,kind)
                except ValueError:issues.append(ref+' 缺少可识别的标称值')
            generic=EDUCATIONAL_MODELS.get(val) if model_kind(val)==kind else None
            model_type=generic[1] if generic else CATALOG.get(val,{}).get('type','')
            parts.append(dict(id=inst[1],ref=ref,kind=kind,value=val,pins=pinlist,pin_numbers=numbers,pin_roles=roles,pending_roles=pending_roles,model_type=model_type,x=inst[3],y=inst[4]))
            parts[-1].update(identities=identities,sku=sku,unresolved=issues[issue_begin:])
            if generic:parts[-1]['model_scope']=generic[3]
        if not parts: raise ValueError('工程中没有可读取的元件')
        if len(wires)*len(links.parent)>4_000_000: raise ValueError('图纸超出首版规模')
        # Endpoints and pins can land on segment interiors. A bare crossing has no endpoint.
        points=list(links.parent)
        for a,b in wires:
            for p in points:
                if min(a[0],b[0])<=p[0]<=max(a[0],b[0]) and min(a[1],b[1])<=p[1]<=max(a[1],b[1]):
                    if abs((p[0]-a[0])*(b[1]-a[1])-(p[1]-a[1])*(b[0]-a[0]))<1e-6:
                        links.join(a,p)
        labels={}
        for name,ps in named.items():
            for p in ps: links.join(ps[0],p)
        for name,ps in named.items():
            root=links.root(ps[0])
            if root in labels and labels[root]!=name: issues.append('同一导体有冲突的网络名 '+name)
            labels[root]=name
        for i,p in enumerate(points):
            root=links.root(p)
            if root not in labels:
                label=f'N_auto_{i+1}'
                while label in labels.values(): label+='_'
                labels[root]=label
        for p in parts: p['nets']=[labels[links.root(k)] for k in p['pins']]
        return dict(sheet=docs[0][0],parts=parts,nets=sorted(labels.values()),issues=issues,
                    wires=[dict(a=a,b=b,net=labels[links.root(a)]) for a,b in wires],
                    wire_named_anchors={net:list(dict.fromkeys(ps)) for net,ps in named.items()},
                    wire_power_anchors={net:list(dict.fromkeys(ps)) for net,ps in power_named.items()})
    finally:
        db.close()
