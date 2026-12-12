"""Resolve public manufacturer catalog links and safe per-part searches. Never send a board dump."""
from functools import lru_cache
import csv
import re
from pathlib import Path
from hashlib import sha256

from .inventory import norm,family_name

ROOT=Path(__file__).resolve().parents[1]
TI_NAMES=('TL07','LM39','LM33','LM29','LM32','LM35','LM11','LM25','LMP77','NE55','OPA','INA','TPS','TLV')
REFERENCE={
    'HGSEMI':{'LM393':'https://www.hgsemi.com.cn/upload/pdf/LM393_LM293%28%E4%B8%AD%E6%96%87%29%20202309.pdf'},
}
FAMILIES={'op':'OP','comparator':'COMP','ldo':'LDO','buck':'BUCK','monitor':'MONITOR','rheostat':'POT'}


@lru_cache(maxsize=1)
def catalog():
    path=ROOT/'model-library'/'vendor-index'/'packages.csv'
    if not path.exists():
        return []
    with path.open(encoding='utf-8-sig',newline='') as file:
        return [dict(manufacturer=r['厂家'],title=r['原厂标题或型号/范围'],format=r['检出模型格式'],
                     url=r['来源页'],download=r['公开直链'],sha256=r['SHA256'],license=r['公开归档状态'])
                for r in csv.DictReader(file)]


def package_matches(mpn,brand):
    name=norm(mpn)
    family=family_name(name)
    if not 4<=len(name)<=70 or not re.search('[A-Z]',name) or not re.search('[0-9]',name):
        return []
    answers=[]
    for item in catalog():
        title=item['title']+' '+item['url'].split('/')[-1]
        def match(token):
            return bool(re.search(r'(?<![a-zA-Z0-9])'+re.escape(token)+r'(?![a-zA-Z0-9])',title,re.I))
        if match(name) or match(family):
            if item['manufacturer']=='TI' and brand and not norm(brand).startswith(('TI(','TEXAS INSTRUMENTS','TI','德州仪器')):
                status='other_brand'
            else:
                status='exact_name' if match(name) else 'series'
            answers.append(item|dict(identity=status))
    return answers


def supported_pdfs(ident):
    from chip_models import LIB
    family=family_name(ident['mpn'])
    brand=ident['manufacturer']
    for company,items in REFERENCE.items():
        if company in brand and family in items:
            return [items[family]]
    if family in LIB and family.startswith(TI_NAMES) and (not brand or re.match(r'^(TI\b|TI\(|TEXAS INSTRUMENTS|德州仪器)',brand)):
        return ['https://www.ti.com/lit/ds/symlink/'+family.lower()+'.pdf']
    return []


def fetch_official(url):
    import requests
    # Built-in product links alone can select a source. A project cannot supply a host or route.
    from chip_models import LIB
    permitted={v for row in REFERENCE.values() for v in row.values()}|{
        'https://www.ti.com/lit/ds/symlink/'+name.lower()+'.pdf' for name in LIB if name.startswith(TI_NAMES)}
    if url not in permitted:
        raise ValueError('不支持此厂商手册地址')
    with requests.get(url,timeout=(5,12),stream=True,allow_redirects=False) as r:
        if r.status_code in (301,302,307,308):
            raise ValueError('原厂页面返回重定向，请手动核对最新的公开手册。')
        r.raise_for_status()
        buffer=bytearray()
        for chunk in r.iter_content(65536):
            buffer.extend(chunk)
            if len(buffer)>16<<20:
                raise ValueError('厂商资料超过本机分析上限。')
    raw=bytes(buffer)
    if not raw.startswith(b'%PDF-'):
        raise ValueError('厂商返回的内容不是可检索手册。')
    return raw


def structured_read(raw,part,kind):
    """Keep VCC conditions beside a range. Never extrapolate to other supplies."""
    import fitz
    digest=sha256(raw).hexdigest()
    if kind=='COMP' and family_name(part['mpn'])=='LM393' and 'HGSEMI' in part['manufacturer']:
        with fitz.open(stream=raw,filetype='pdf') as doc:
            if len(doc)<4:
                return None
            for pg in range(min(len(doc),8)):
                text=doc[pg].get_text(sort=True)[:65000]
                for n,line in enumerate(text.splitlines(),1):
                    cleaned=re.sub(r'[\s\u3000]','',line).replace('−','-')
                    if 'VICR' in cleaned.upper() and re.search(r'5VTO30V',cleaned.upper()) and 'VCC-1.5V' in cleaned.upper():
                        return dict(source='原厂手册 · 带条件范围',sha256=digest,mpn='LM393',family_only=True,
                            kind='COMP',params={'open':1},conditions=dict(supply_min_V=5,supply_max_V=30,common_mode_headroom_V=1.5),
                            rows={'VICR':[dict(page=pg+1,line=n,quote=line.strip()[:350],token='VCC − 1.5 V')]},
                            warnings=['VICR 仅按手册列出的 5–30 V 供电范围核对。型号后缀和低压条件仍待确认。'])
    return None
