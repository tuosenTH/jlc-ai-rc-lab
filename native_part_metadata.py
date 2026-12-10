"""Display-only provenance recovered from a native EasyEDA schematic.

No requests, DNS, model installation, simulator execution, or source writes.
Electrical roles are not derived from these display fields.
"""
from collections.abc import Mapping
import re
from urllib.parse import urlsplit, urlunsplit

SKU = re.compile(r'C[1-9][0-9]{0,9}\Z')
URL_MAX = 1024
PART_FIELDS = {
    'sku': ('Supplier Part','LCSC Part','LCSC Part #','LCSC Part Number','立创编号','立创商城编号','供应商编号'),
    'mpn': ('Manufacturer Part','Manufacturer Part Number','Mfr Part Number','MPN','厂家型号','制造商型号','型号'),
    'manufacturer': ('Manufacturer','Mfr','制造商','生产厂家','品牌'),
    'supplier': ('Supplier','供应商'),
    'package': ('Supplier Footprint','Package','封装'),
    'description': ('LCSC Part Name','Description','描述'),
}
PART_URL_KEYS = ('Supplier URL','Product URL','Product Link','Part Link','LCSC URL','LCSC Link','link','购买链接','商品链接')
DATASHEET_KEYS = ('Datasheet','Data Sheet','Datasheet URL','数据手册','规格书')
PRODUCT_HOSTS = frozenset({'lcsc.com','www.lcsc.com','item.szlcsc.com','jlcpcb.com','www.jlcpcb.com'})
SHEET_HOSTS = frozenset({'atta.szlcsc.com','atta.lcsc.com','datasheet.lcsc.com','www.lcsc.com','lcsc.com','item.szlcsc.com'})
# Published page specifically identifies this exact part, but source does not
# include that page as a direct URL. Do not generalize to all C990… parts.
VERIFIED_ASSEMBLY = {
    'C9900008520': 'https://jlcpcb.com/partdetail/JLCPCBAssembly-AO3401/C9900008520',
}


def _line(v, limit=160):
    if isinstance(v,(str,int,float)) and not isinstance(v,bool):
        return ' '.join(str(v).split())[:limit]
    return ''


def _value(instance, defaults, keys):
    """Return value and source. Null inherits; explicit blank clears."""
    for attributes,source in ((instance,'instance'),(defaults,'device')):
        if not isinstance(attributes,Mapping):
            continue
        seen=False
        for k in keys:
            if k not in attributes or attributes[k] is None:
                continue
            seen=True
            v=attributes[k]
            if isinstance(v,(str,int,float)) and not isinstance(v,bool) and str(v).strip():
                return v,source
        if seen:return '',source
    return '', ''


def _url(raw, hosts):
    if not isinstance(raw,str) or len(raw)>URL_MAX or not raw.isascii():
        return None
    if any(ord(c)<=32 or ord(c)==127 or c in '\\<>"\'' for c in raw):
        return None
    # Reject percent-encoded control or slash/backslash in the path to avoid
    # browser/router ambiguities; query and fragment never leave source.
    try:
        u=urlsplit(raw)
        if u.scheme!='https' or u.netloc.lower() not in hosts:
            return None
        if re.search(r'%(?:0[0-9a-f]|1[0-9a-f]|7f|2f|5c|2e|25)',u.path,re.I):
            return None
        if any(s in ('.','..') for s in u.path.split('/')):
            return None
        return u.hostname,u.path
    except (UnicodeError,ValueError):
        return None


def _public_link(raw, kind, sku=''):
    parsed=_url(raw, PRODUCT_HOSTS if kind=='part' else SHEET_HOSTS)
    if not parsed:
        return ''
    host,path=parsed
    if kind=='part':
        if host in ('www.lcsc.com','lcsc.com'):
            pattern=r'/(?:[A-Za-z-]{2,8}/)?product-detail/(?:[^/]*_)?(C[0-9]+)\.html'
        elif host in ('jlcpcb.com','www.jlcpcb.com'):
            pattern=r'/partdetail/[^/]+/(C[0-9]+)/?'
        else:
            # Numeric Chinese storefront ID is from the source, not the SKU.
            pattern=r'/[0-9]+\.html'
        m=re.fullmatch(pattern,path,re.I)
        if not m or (sku and m.lastindex and m[1].upper()!=sku):
            return ''
    else:
        if host=='item.szlcsc.com':
            ok=path.casefold().startswith('/datasheet/') and path.casefold().endswith(('.html','.pdf'))
        elif host in ('atta.szlcsc.com','atta.lcsc.com'):
            ok=path.casefold().startswith('/upload/public/pdf/') and path.casefold().endswith('.pdf')
        elif host=='datasheet.lcsc.com':
            ok=path.casefold().startswith('/datasheet/') and path.casefold().endswith('.pdf')
        else:
            ok=path.casefold().startswith(('/datasheet/','/datasheet-pdf/')) and path.casefold().endswith('.pdf')
        if not ok:
            return ''
    return urlunsplit(('https',host,path,'',''))


def _product(sku):
    if not sku or not SKU.fullmatch(sku):
        return '', ''
    if sku in VERIFIED_ASSEMBLY:
        return VERIFIED_ASSEMBLY[sku], 'verified-sku'
    if len(sku)==11 and sku.startswith('C990'):
        return '', ''  # vendor's assembly/service SKUs need an exact lookup
    return 'https://www.lcsc.com/product-detail/'+sku+'.html','catalog-sku'


def metadata_from_native(instance, defaults, symbol_name=''):
    """Normalize source identity into one small structured evidence object."""
    out={'origin':'easyeda-native','provenance':{}}
    p=out['provenance']
    sn=_line(symbol_name)
    if sn:
        out['symbolName']=sn
        p['symbolName']='symbol'
    for k,keys in PART_FIELDS.items():
        v,source=_value(instance,defaults,keys)
        v=_line(v,240 if k=='description' else 160)
        if not v:
            continue
        if k=='sku':
            v=v.upper()
            if not SKU.fullmatch(v):
                out['supplierPartNumber']=_line(v)
                p['supplierPartNumber']=source
                continue
        out[k]=v
        p[k]=source
    sku=out.get('sku','')
    v,source=_value(instance,defaults,PART_URL_KEYS)
    part=_public_link(v,'part',sku)
    if not part:
        part,source=_product(sku)
    if part:
        out['partUrl']=part
        p['partUrl']=source
    v,source=_value(instance,defaults,DATASHEET_KEYS)
    datasheet=_public_link(v,'datasheet')
    if datasheet:
        # Some legacy files embed PDF names that visibly identify another SKU
        # (e.g. C722577 for C722579). It may cover both, but not an exact link.
        quoted_sku=re.search(r'/(C[0-9]+)_',urlsplit(datasheet).path,re.I)
        if sku and quoted_sku and quoted_sku[1].upper()!=sku:
            out['unverifiedDatasheetUrl']=datasheet
            p['unverifiedDatasheetUrl']=source
        else:
            out['datasheetUrl']=datasheet
            p['datasheetUrl']=source
    return out


def metadata_for_graph(raw_part, compiled_pin_numbers):
    """Revalidate input from editable documents; preserve order aligned to graph pins."""
    if not isinstance(raw_part,Mapping):
        return {}
    props=raw_part.get('props')
    if not isinstance(props,Mapping):
        return {}
    src=props.get('sourceMetadata')
    if not isinstance(src,Mapping):
        # Compatibility for already-saved editable native docs.
        if props.get('source')!='LCEDA Pro 原生图纸' or not props.get('nativeId'):
            return {}
        src=metadata_from_native({'Supplier Part':props.get('sku'),'Manufacturer Part':props.get('mpn'),
                                  'Supplier Footprint':props.get('package')},{},props.get('symbolName'))
    out={'origin':'easyeda-native'}
    if src.get('origin')!='easyeda-native':
        return {}
    provenance=src.get('provenance')
    if not isinstance(provenance,Mapping):
        provenance={}
    used={}
    valid_origins={'instance','device','symbol','catalog-sku','verified-sku'}
    def keep(k,v):
        if not v:
            return
        out[k]=v
        source=provenance.get(k)
        if isinstance(source,str) and source in valid_origins:
            used[k]=source
    for k in ('manufacturer','mpn','supplier','supplierPartNumber','package','symbolName','description'):
        keep(k,_line(src.get(k),240 if k=='description' else 160))
    sku=_line(src.get('sku')).upper()
    if SKU.fullmatch(sku):
        keep('sku',sku)
    else:
        sku=''
    keep('partUrl',_public_link(src.get('partUrl'),'part',sku))
    keep('datasheetUrl',_public_link(src.get('datasheetUrl'),'datasheet'))
    keep('unverifiedDatasheetUrl',_public_link(src.get('unverifiedDatasheetUrl'),'datasheet'))
    out['provenance']=used
    pins={p['id']:p for p in raw_part.get('pins',[]) if isinstance(p,Mapping) and isinstance(p.get('id'),str)}
    nc=raw_part.get('nc',[])
    # A bounded presentation hint only. Keep pin positions/netlist as the sole
    # electrical source of truth. The reader rejects rectangles inconsistent with them.
    box=props.get('nativeBodyRect');rot=raw_part.get('rotation',0);mir=raw_part.get('mirror',False)
    if (isinstance(box,list) and len(box)==4 and
            all(type(n) in (int,float) and -4_000_000<=n<=4_000_000 for n in box) and
            box[2]>box[0] and box[3]>box[1] and rot in (0,90,180,270) and type(mir) is bool):
        out.update(nativeBodyRect=list(box),nativeBodyRotation=rot,nativeBodyMirror=mir)
    out['pins']=[]
    for pinid in compiled_pin_numbers:
        pin=pins.get(pinid,{})
        # sourceNumber can intentionally be empty: a generated editor ID is
        # not a physical pad number. Legacy native docs did not retain it.
        num=pin.get('sourceNumber', '' if pinid.startswith('pin_') else pinid)
        raw_name=pin.get('sourceName',pin.get('name'))
        out['pins'].append(dict(id=pinid,number=_line(num,80),name=_line(raw_name,90),
                                sourceId=_line(pin.get('sourceId'),90),type=_line(pin.get('sourceType'),60),nc=pinid in nc))
    return out

