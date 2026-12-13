"""Locate AI-cited values independently. Finding text is not a check of silicon or of all table columns."""
from hashlib import sha256
import os
from pathlib import Path
import re
import tempfile
import time
import unicodedata
from urllib.parse import unquote,urlsplit,urlunsplit

from .evidence import NUMBER,unit_text,numeric,LABELS
from .inventory import norm

# Only fixed public documentation hosts. Network requests never follow redirects to a supplied location.
HOSTS=set("""
www.ti.com www.ti.com.cn www.analog.com www.microchip.com ww1.microchip.com www.st.com www.nxp.com
www.onsemi.com assets.nexperia.com www.nexperia.com www.diodes.com www.vishay.com www.infineon.com
www.monolithicpower.com www.aosmd.com www.alpsalpine.com tech.alpsalpine.com
www.lcsc.com datasheet.lcsc.com atta.lcsc.com atta.szlcsc.com item.szlcsc.com jlcpcb.com
jlc-prod-smt.oss-eu-central-1.aliyuncs.com www.mouser.com www.digikey.com media.digikey.com
www.everest-semi.com dl.espressif.com documentation.espressif.com www.espressif.com docs.espressif.com
datasheets.raspberrypi.com pip-assets.raspberrypi.com www.raspberrypi.com www.wch.cn www.wch-ic.com wch-ic.com
www.sensirion.com sensirion.com www.winbond.com www.epsondevice.com www5.epsondevice.com download.epsondevice.com
www.ckswitches.com components.omron.com omronfs.omron.com www.kinghelm.net www.kinghelm.com.cn
www.electrokit.com ftpmirror.your.org aitendo3.sakura.ne.jp community.nxp.com www.ic112.com en.krhro.com
www.nyang-tech.com robu-prod-media.s3.ap-south-1.amazonaws.com www.winbond-electronics.com
static.datasheets.com www.xinglight.cn www.helloxkb.com www.cjiang.com.cn uploadcdn.oneyac.com uelectronics.com
www.slkoric.com www.microne.com.cn www.jscj-elec.com www.hgsemi.com.cn www.lrc.cn
www.yxc.hk www.injoinic.com www.lucki.com.cn www.hottechsemi.com www.lgesemi.com
www.hxymos.com www.taiwansemi.com www.belling.com.cn www.jiepei.com www.murata.com
www.silergy.com www.nisshinbo-microdevices.co.jp www.holtek.com www.alldatasheet.com
""".split())
MAX_BYTES=16<<20
LABELS_EXTRA={
    'beta':r'h[_ ]?FE|DC current gain|直流电流增益|电流放大倍数',
    'rin':r'input (?:resistance|impedance)|effective impedance|\bRIN\b|输入阻抗|输入电阻',
    'cin':r'input (?:pin )?capacitance|input is capacitive|\bCIN\b|输入电容|引脚电容|pin capacitance|I/?O capacitance',
    'target':r'output voltage|输出电压|稳压输出|\bvout\b|并联稳压|充电电压|浮充.*电压|充电终止电压',
    'gain':r'open.loop (?:voltage )?gain|\baol\b|开环增益',
    'ron':r'contact resistance|接触电阻|接触阻抗|on.resistance|导通电阻',
    'r':r'contact.{0,65}?resistance|接触电阻|接触阻抗|output resistance|输出电阻|\bresistance\b|阻值|阻抗|impedance|ESR|RAB',
    'vref':r'FB Pin Voltage|voltage reference|reference voltage|feedback (?:reference |threshold )?voltage|\bvref\b|基准电压|反馈电压',
    'current':r'forward (?:voltage|current)|正向电流|正向压降|正向电压|\bi\s*f\b|\bi\s*f\s*=',
    'iq':r'总电源电流|Measuring|充电模式|backup current|(?:supply|operating|quiescent|active|standby|read|current consumption|power)[\w -]{0,15}current|\bi(?:dd|cc|q)\b|current consumption|工作电流|静态电流|耗电电流|电源电流',
    'vdd':r'backup current|\bV(?:DD|CC|IN|S)\b|supply voltage|供电电压|工作电压|输入电压',
    'ref':r'input range|full.scale|输入范围|量程',
    'rf':r'feedback (?:resistor|resistance)|\brf\b|反馈电阻',
    'rw':r'wiper resistance|滑动端电阻|滑臂电阻',
    'cj':r'junction capacitance|total capacitance|diode capacitance|结电容',
    'cold':r'initial resistance|cold resistance|初始电阻|冷态电阻',
    'c0':r'shunt capacitance|静态电容|并联电容',
    'vth':r'gate.source threshold|threshold voltage|vgs\s*\(th\)|开启电压|阈值电压',
    'bits':r'resolution|分辨率|[0-9]+\s*.?bit',
    'gbw':r'gain.bandwidth|GBW|GBWP|增益带宽',
    'freq':r'frequency|频率|MHz|kHz',
}


def link(url):
    """Return a printable public HTTPS URL or no link. Reject credentials, tracking and unpublished paths."""
    if not isinstance(url,str) or len(url)>620 or re.search(r'[\s\\\x00-\x1f]',url):
        return ''
    try:
        u=urlsplit(url)
        if (u.scheme!='https' or not u.hostname or u.username is not None or u.password is not None or
                u.port not in (443,None) or not re.fullmatch(r'[a-z0-9.-]+\.[a-z]{2,16}',u.hostname) or
                '..' in unquote(u.path) or unquote(u.path).startswith('//') or re.search(r'[\\\x00-\x1f]',unquote(u.path))):
            return ''
        return urlunsplit(('https',u.hostname,u.path,'',''))
    except ValueError:
        return ''


def downloadable(url):
    u=urlsplit(link(url))
    if u.hostname not in HOSTS:
        return False
    return bool(u.path.lower().endswith('.pdf') or
                (u.hostname=='en.krhro.com' and re.fullmatch(r'/Product-Details/\d+\.html',u.path)) or
                (u.hostname=='item.szlcsc.com' and re.fullmatch(r'/\d+.html',u.path)) or
                (u.hostname=='www.lcsc.com' and re.fullmatch(r'/(?:\w+/)?product-detail/[^/]+\.html',u.path)) or
                (u.hostname=='www.ti.com' and re.fullmatch(r'/product/(?:[a-z]{2}-[a-z]{2}/)?[a-zA-Z0-9._-]+',u.path)) or
                (u.hostname=='www.monolithicpower.com' and re.fullmatch(r'/en/documentview/productdocument/index/(?:version/\d+/)?(?:document_type/[^/]+/)?(?:lang/en/)?(?:sku/[A-Za-z0-9-]+/)?(?:document_id/\d+/?)?',u.path)) or
                (u.hostname=='jlcpcb.com' and re.fullmatch(r'/partdetail/(?:[0-9A-Za-z_+.-]+/)?C\d+',u.path)))


def download(url):
    import requests
    url=link(url)
    if not downloadable(url):
        raise ValueError('该来源仅供人工查看，未开放自动读取。')
    start=time.monotonic()
    with requests.get(url,timeout=(4,9),stream=True,allow_redirects=False) as response:
        if response.status_code in (401,403):
            raise ValueError('来源限制访问。可补交有权使用的原件。')
        if response.status_code!=200:
            raise ValueError('原文没有直接返回，HTTP '+str(response.status_code))
        data=bytearray()
        for block in response.iter_content(65536):
            data.extend(block)
            if len(data)>MAX_BYTES or time.monotonic()-start>20:
                raise ValueError('资料超过本机下载的大小或时间限制。')
    if url.lower().endswith('.pdf') and not data.startswith(b'%PDF-'):
        raise ValueError('来源没有返回手册原件。')
    return bytes(data)


def material(url,folder=None,refresh=False):
    url=link(url)
    if not downloadable(url):
        raise ValueError('该来源请手动核对，未自动读取。')
    if folder is None:
        return download(url)
    root=Path(folder)/'public-documents'
    root.mkdir(parents=True,exist_ok=True)
    path=root/sha256(url.encode()).hexdigest()
    if not refresh and path.is_file() and 0<path.stat().st_size<=MAX_BYTES and time.time()-path.stat().st_mtime<86400:
        return path.read_bytes()
    data=download(url)
    with tempfile.NamedTemporaryFile(dir=root,delete=False) as fp:
        fp.write(data)
    os.replace(fp.name,path)
    return data


def parse(raw,pages=()):
    """Retain source coordinates. Include orderable-part tables at the end of long PDFs."""
    result={}
    if raw.startswith(b'%PDF-'):
        import fitz
        with fitz.open(stream=raw,filetype='pdf') as doc:
            if doc.needs_pass:
                raise ValueError('手册需要密码，无法自动复核。')
            wanted={n-1 for n in pages if type(n)==int and 1<=n<=len(doc)}
            wanted.update(range(min(65,len(doc))))
            wanted.update(range(max(0,len(doc)-18),len(doc)))
            for i in sorted(wanted):
                contents=doc[i].get_text(sort=True)[:65000]
                result[i+1]=[(k,' '.join(line.split())[:700]) for k,line in enumerate(contents.splitlines(),1) if line.strip()]
    else:
        from bs4 import BeautifulSoup
        html=BeautifulSoup(raw[:4<<20],'html.parser')
        for node in html.select('script,style,iframe,noscript,template'):
            node.decompose()
        result[1]=[(n,s[:700]) for n,s in enumerate(html.stripped_strings,1) if n<=6000]
    if not any(result.values()):
        raise ValueError('原文没有可搜索文字，需提供清晰图片或文字版。')
    return result


def product_match(name,document):
    name=norm(name)
    if len(name)<3:
        return None
    pattern=re.compile(r'(?<![A-Z0-9])'+re.escape(name)+r'(?![A-Z0-9])',re.I)
    for page,rows in document.items():
        for line,text in rows:
            if pattern.search(text):
                return dict(page=page,line=line,quote=text[:170])
    return None


def clean(s):
    return unit_text(unicodedata.normalize('NFKC',str(s))).replace('–','-').replace('—','-').replace('\uf020',' ').replace('\uf06dA','uA')


def token_value(token,unit):
    token=clean(token).strip()
    if unit=='bit':
        token=re.sub(r'(?i)\s*-?\s*bits?$',' bit',token)
    if unit=='V/V' and re.fullmatch(NUMBER+r'\s*V/mV',token):
        return float(token.split('V')[0])*1e3
    if unit=='倍' and re.fullmatch(NUMBER,token):
        return float(token)
    if unit=='Ω':
        token=re.sub(r'(?i)ohms?$','Ω',token)
    return numeric(token,unit)


def label_for(key,field):
    return LABELS_EXTRA.get(key,LABELS.get(key,re.escape(field['label'])))


def normalized(s):
    return re.sub(r'[\s|_:,;()–—−\-≤≥=]','',clean(s)).casefold()


def token_pattern(token):
    token=clean(token).strip()
    match=re.fullmatch('('+NUMBER+r')\s*(.*)',token)
    if not match:
        raise ValueError('未找到可复查的数字和单位')
    num=match[1]
    if not re.search(r'[eE]',num):
        trimmed=num.rstrip('0').rstrip('.') if '.' in num else num
        number=re.escape(trimmed)+(r'0*' if '.' in trimmed else r'(?:\.0+)?')
    else:
        number=re.escape(num)
    unit=match[2].strip()
    expr=re.escape(unit).replace(r'\ ',r'\s*').replace('Ω',r'(?:Ω|[Oo]hms?)')
    if unit.lower() in ('bit','bits','-bit','-bits'):
        expr=r'-?(?i:bits?)'
    return (re.compile(r'(?<![.\d+\-])'+number+r'(?![.\d])'),
            re.compile(r'(?<![a-zA-Z])'+expr+r'(?=MAX\b|MIN\b|TYP\b|[^a-zA-Z/]|$)') if unit else None)


def has_token(quote,token):
    # A tabular unit may be in a different column. Never match 1 mA in 11 mA, or mA as MA.
    n,u=token_pattern(token)
    quote=clean(quote)
    if not n.search(quote) or u is not None and not u.search(quote):
        return False
    # Units adjacent to another value do not justify a mismatched number earlier in the row.
    if u is not None:
        for m in n.finditer(quote):
            rest=quote[m.end():].lstrip()
            if u.match(rest) or not re.match(r'(?:[pnumkKMGT]?)(?:Ω|[Hh][Zz]|[AFV]|[Oo]hms?)(?![a-zA-Z])',rest):
                return True
        return False
    return True


def locate(doc,fact,field):
    """Find the parameter label, token and unit in a tight original-text window. Preserve what matched."""
    key=fact['key']
    label=re.compile(label_for(key,field),re.I)
    token=fact['token']
    quote=normalized(fact['quote'])
    identifiers=set(re.findall(r'(?i)\b(?=[\w-]*[0-9])(?=[\w-]*[a-z])[a-z][a-z0-9-]{3,}\b',fact['quote']))
    identifiers={s.upper() for s in identifiers if not re.fullmatch(r'(?i)[A-Z]{1,2}\d{1,4}',s)}
    number,unit=token_pattern(token)
    page=fact['page']
    best=None
    for pg,lines in doc.items():
        if page>0 and pg!=page:
            continue
        for center,(ln,s) in enumerate(lines):
            if not number.search(clean(s)):
                continue
            for size in range(1,5):
                for start in range(max(0,center-size+1),center+1):
                    window=lines[start:start+size]
                    text=clean(' '.join(t for _,t in window))
                    if unit and not unit.search(text) or not label.search(text):
                        continue
                    literal=len(quote)>=6 and quote in normalized(text)
                    # Prefer the actual test condition over a generic feature or recommended supply.
                    condition=int(key=='vdd' and bool(re.search(r'test conditions?|测试条件|TA\s*=|t\s*=\s*25',text,re.I)))
                    relevant=sum(token in text.upper() for token in identifiers)
                    score=(int(literal),relevant,condition,-size,-abs(center-start-(size-1)/2))
                    if best is None or score>best[0]:
                        best=score,dict(page=pg,line=ln,first=window[0][0],last=window[-1][0],quote=text[:360],
                                        strength='literal' if literal else 'nearby')
                if best and best[0][0] and best[0][-2]==-1:
                    return best[1]
    if best and identifiers and not best[0][1] and not best[0][0]:
        return None
    return best[1] if best else None


def attached_public_link(part):
    """Only fetch recognized public LCSC handbook paths. Never send a private project URL, query or fragment."""
    url=(part.get('sourceMetadata') or {}).get('datasheetUrl') or ''
    if not url or link(url)!=url:
        return ''
    u=urlsplit(url)
    if u.hostname not in ('atta.szlcsc.com','atta.lcsc.com','datasheet.lcsc.com'):
        return ''
    if not re.fullmatch(r'/(?:upload/public/pdf/(?:watermark|source)/\d{8}/(?:C\d+_)?[0-9A-Fa-f_-]{8,100}|datasheet/pdf/[0-9a-fA-F]{32})\.pdf',u.path,re.I):
        return ''
    return url


def scan_page(raw,folder):
    # OCR is a local lead only. No units or decimal points are silently repaired.
    import fitz
    from .ocr import read_image
    root=Path(folder)/'public-documents'
    root.mkdir(parents=True,exist_ok=True)
    cache=root/(sha256(raw).hexdigest()+'.ocr.txt')
    if cache.is_file():
        text=cache.read_text('utf8')[:12000]
    else:
        with fitz.open(stream=raw,filetype='pdf') as doc:
            if doc.needs_pass or not doc.page_count:
                raise ValueError('手册无法打开。')
            page=doc[0]
            size=max(page.rect.width,page.rect.height)
            if not 0<size<1e6:
                raise ValueError('手册页面尺寸无效。')
            scale=min(2.8,3000/size)
            text=read_image(page.get_pixmap(matrix=fitz.Matrix(scale,scale)).tobytes('png'))[:12000]
        cache.write_text(text,'utf8')
    return [dict(page=1,line=i,quote=line[:170]) for i,line in enumerate(text.splitlines(),1)
            if re.search(r'contact|resist|m[Ω0Q]|ohm|[pnu]F|[mk]H[zZ]|ESR|电\s*阻|接\s*触|电\s*流|电\s*压',line,re.I)][:14]


def secondary_material(part,folder,refresh=False):
    url=attached_public_link(part)
    if not url:
        return None
    raw=material(url,folder,refresh)
    try:
        doc=parse(raw)
    except ValueError as exc:
        if '没有可搜索文字' not in str(exc):
            raise
        doc={}
    result=dict(url=url,sha256=sha256(raw).hexdigest(),doc=doc)
    if not doc or (len(doc)==1 and sum(len(t) for _,t in doc.get(1,[]))<750):
        try:
            result['ocr']=scan_page(raw,folder)
        except (ValueError,OSError,RuntimeError):
            result['ocr']=[]
    return result


def indexed_material(public,folder,refresh=False):
    """Additional public links can be registered without changing any model or electrical value."""
    import json
    path=Path(__file__).with_name('public_sources.json')
    for source in json.loads(path.read_text('utf8')) if path.is_file() else []:
        if norm(source['mpn'])!=norm(public['mpn']):
            continue
        if public['brand'] and norm(source['manufacturer'])!=norm(public['brand']):
            continue
        raw=material(source['url'],folder,refresh)
        doc=parse(raw,source.get('pages',[]))
        if not product_match(public['mpn'],doc):
            continue
        return dict(url=source['url'],sha256=sha256(raw).hexdigest(),doc=doc,indexed=True)
    return None


def table_column(raw,row,field):
    """Verify min/typ/max by same-line PDF coordinates. Ambiguous layouts get no inferred column."""
    if not raw.startswith(b'%PDF-') or not row.get('location') or row['column'] not in ('min','typ','max','unknown'):
        return None
    import fitz
    page=row['location']['page']
    label=re.compile(label_for(row['key'],field),re.I)
    token=clean(row['token'])
    number=re.match(NUMBER,token)
    if not number:
        return None
    target=float(number[0])
    with fitz.open(stream=raw,filetype='pdf') as pdf:
        if page<1 or page>len(pdf):
            return None
        words=pdf[page-1].get_text('words',sort=True)[:8000]
    headers={'min':'min','minimum':'min','最小值':'min','最小':'min','typ':'typ','typical':'typ','典型值':'typ',
             '典型':'typ','max':'max','maximum':'max','最大值':'max','最大':'max'}
    labels=[];values=[]
    for x0,y0,x1,y1,text,*_ in words:
        word=clean(text).lower().strip(' .:：')
        cx=(x0+x1)/2;cy=(y0+y1)/2
        if word in headers:
            labels.append((headers[word],cx,cy))
        if re.fullmatch(NUMBER,word) and float(word)==target:
            values.append((cx,cy))
    if not 3<=len(labels)<=120 or len(values)>300:
        return None
    tables=[]
    for mode,xt,yt in labels:
        if mode!='typ':
            continue
        col={name:x for name,x,y in labels if abs(y-yt)<4}
        if set(col)!={'min','typ','max'} or not col['min']<xt<col['max']:
            continue
        distance=min(xt-col['min'],col['max']-xt)
        if distance>12:
            tables.append((yt,col,distance))
    matched=[]
    for x,y in values:
        prior=[t for t in tables if 3<y-t[0]<450]
        if not prior:
            continue
        header,cols,spacing=max(prior,key=lambda t:t[0])
        nearest=min(cols,key=lambda k:abs(cols[k]-x))
        if abs(cols[nearest]-x)>spacing*.24:
            continue
        line=' '.join(w[4] for w in words if abs((w[1]+w[3])/2-y)<4)
        if not label.search(clean(line)) or not has_token(line,token):
            continue
        cells={}
        for column,center in cols.items():
            candidates=[clean(w[4]) for w in words if abs((w[1]+w[3])/2-y)<4 and abs(
                (w[0]+w[2])/2-center)<spacing*.24 and re.fullmatch(NUMBER,clean(w[4]))]
            if len(candidates)==1:
                cells[column]=candidates[0]
        matched.append(dict(column=nearest,page=page,header_y=round(header,2),value_y=round(y,2),
                         value_x=round(x,2),cells=cells,headers={k:round(v,2) for k,v in cols.items()}))
    return matched[0] if len(matched)==1 else None
