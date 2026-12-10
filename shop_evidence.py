"""Read public LCSC product specifications and keep traceable, field-level evidence."""
import hashlib
import re
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

def fetch_product(url):
    if not re.fullmatch(r'https://item\.szlcsc\.com/\d+\.html',url):
        raise ValueError('请输入立创商城商品页 https://item.szlcsc.com/数字.html')
    response=requests.get(url,timeout=(6,16),allow_redirects=False)
    response.raise_for_status()
    return parse_product(response.content,url)

def parse_product(raw,url):
    soup=BeautifulSoup(raw,'html.parser')
    meta={dt.get_text(strip=True):dt.find_next_sibling('dd').get_text(' ',strip=True) for dt in soup.select('dt') if dt.find_next_sibling('dd')}
    attrs={}
    for row in soup.select('table tr'):
        cells=row.select('td')
        if len(cells)>=2:attrs[cells[-2].get_text(' ',strip=True)]=cells[-1].get_text(' ',strip=True)
    if not re.fullmatch(r'C\d+',meta.get('商品编号','')) or not attrs.get('商品目录'):
        raise ValueError('公开页面缺少料号或参数表')
    txt=raw.decode('utf8','replace').replace('\\"','"')
    pdf=re.search(r'https://atta\.szlcsc\.com/upload/public/pdf/[^"<>?\s\\]+?\.pdf',txt,re.I)
    related=list(dict.fromkeys(re.findall(r'https://item\.szlcsc\.com/(\d+)\.html',txt)))
    return dict(mpn=meta['商品型号'],code=meta['商品编号'],brand=meta.get('品牌名称',''),
                package=meta.get('商品封装',''),category=attrs.pop('商品目录'),attrs=attrs,
                url=url,pdf=pdf[0] if pdf else '',sha256=hashlib.sha256(raw).hexdigest(),related=related)

def fetch_by_code(code):
    """Public JLC product page by C number when a Chinese shop snapshot is unavailable."""
    if not re.fullmatch(r'C\d+',code):raise ValueError('无效料号')
    url='https://jlcpcb.com/partdetail/'+code
    r=requests.get(url,timeout=(6,16));r.raise_for_status()
    soup=BeautifulSoup(r.content,'html.parser')
    title=soup.title.get_text(strip=True).split(' | ') if soup.title else []
    if len(title)<3 or code not in soup.get_text(' ',strip=True):raise ValueError('未找到可确认的嘉立创公开商品页')
    rows={}
    for tr in soup.select('table tr'):
        cells=tr.select('td')
        if len(cells)>=2:rows[cells[-2].get_text(' ',strip=True)]=cells[-1].get_text(' ',strip=True)
    names={'Bipolar (BJT)':'三极管(BJT)','Schottky Diodes':'肖特基二极管','Switching Diodes':'开关二极管',
           'Chip Resistor - Surface Mount':'贴片电阻','Power Inductors':'功率电感','Operational Amplifiers':'运算放大器',
           'Comparators':'比较器','MOSFETs':'场效应管(MOSFET)','Multilayer Ceramic Capacitors MLCC - SMD/SMT':'贴片电容(MLCC)'}
    aliases={'DC Current Gain':'直流电流增益(hFE)','type':'晶体管类型','Transistor Type':'晶体管类型',
             'Inductance':'电感值','Resistance':'阻值','Capacitance':'容值','Forward Voltage (Vf)':'正向压降(Vf)',
             'Forward Voltage':'正向压降(Vf)','Gain Bandwidth Product (GBW)':'增益带宽积(GBW)','Output Type':'输出类型'}
    cat=rows.get('Category','').split('/')[-1]
    pdf=next((a['href'].split('?')[0] for a in soup.select('a[href]') if '.pdf' in a['href'].lower() and a['href'].startswith('https://')),'')
    return dict(mpn=title[0],code=code,brand=title[1],category=names.get(cat,cat),package=rows.get('Package',''),url=url,pdf=pdf,
                sha256=hashlib.sha256(r.content).hexdigest(),attrs={aliases.get(k,k):v for k,v in rows.items()},original_fields=rows)
