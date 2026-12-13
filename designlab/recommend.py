"""Explain each suggested parameter. Keep engineering units, conditions and conflicts visible."""
import re
import math

from .inventory import identity, norm
from .research import engineering
from .templates import TYPES

GROUPS=[{'D','SCHOTTKY'},{'LDO','LDO_EN'},{'XTAL_F','CRYSTAL4'},{'REG_FB','BUCK6'},
        {'VDD_SHUNT','SHUNT11'},{'PROG_CHARGER','CHARGE5'},{'SIGNED_ADC','MONITOR10'},
        {'SPI8','SPI9','INTERFACE'},{'MOS_P9','PMOS'},{'POT','RHEOSTAT6'}]


def compatible_kind(a,b):
    return a==b or any({a,b}<=group for group in GROUPS)


def brand(x):
    return re.split(r'[(（]',norm(x))[0].strip()


def reason_for(key,val,e,ident):
    rows=e.get('rows',{}).get(key,[])
    row=next((r for r in rows if isinstance(r.get('value'),(int,float)) and math.isclose(
            r['value'],val,rel_tol=1e-7,abs_tol=1e-20)),{})
    location=row.get('location') or {}
    verified=key in e.get('confirmed_fields',[]) or bool(location)
    bound=key in e.get('bound_fields',[]) or row.get('column') in ('min','max')
    exact=bool(ident['mpn'] and norm(e.get('mpn'))==ident['mpn'])
    a=brand(ident.get('manufacturer'));b=brand(e.get('manufacturer'))
    same=bool(a and b and a==b)
    package=norm(e.get('package'))
    matching=bool(package and ident['package'] and package==ident['package'])
    assumed=key in e.get('assumed',[]) or e.get('grade')=='default'
    nominal=e.get('grade')=='schematic' or key in e.get('field_sources',{})
    unlocated=key in e.get('unlocated_fields',[]) or e.get('grade')=='ai_lead'
    identity_warning=bool(e.get('identity_conflict') or (a and b and not same and not (a in b or b in a)))
    why=[]
    if nominal:why.append('原图实例值')
    if verified:why.append('本机已定位原文')
    revision=e.get('printed_revision') or {}
    if revision:
        why.append(revision['label']+' · '+str(revision['year']))
    if exact:why.append('订货型号一致')
    if same:why.append('厂商一致')
    if matching:why.append('封装标注一致')
    if package and ident['package'] and not matching:why.append('封装标注需核对')
    if e.get('family_only'):why.append('只有系列依据')
    if row.get('column')=='typ':why.append('典型值')
    if row.get('condition'):why.append('带工况')
    if bound:why.append('仅作边界')
    if assumed:why.append('工作假设')
    if unlocated:why.append('原文待核')
    if identity_warning:why.append('身份或厂商待核')
    if e.get('prior'):why.append('本人曾审核')
    # Lexicographic precedence, not a fabricated confidence percentage.
    rank=(int(bool(e.get('prior'))),int(nominal),int(not (unlocated or assumed or identity_warning)),
          int(verified),int(exact),int(not e.get('family_only')),int(same),int(matching),
          int(not bound),int(row.get('column')=='typ'),int(bool(row.get('condition'))))
    return dict(value=val,source=e.get('field_sources',{}).get(key,e.get('source','资料')),reason=why,
        condition=row.get('condition',''),page=location.get('page',row.get('page')),line=location.get('line',row.get('line')),
        column=row.get('column'),printed_revision=revision,bound=bound,
        uncertain=bool(unlocated or assumed or identity_warning or e.get('family_only')),
        url=(row.get('corroboration') or {}).get('url') or e.get('url',''),rank=rank,
        revision=(row.get('corroboration') or {}).get('sha256') or e.get('sha256',''),mpn=e.get('mpn'))


def recommendations(part,selected,entries):
    ident=identity(part)
    kind=selected['kind']
    result={}
    for key,field in TYPES[kind]['fields'].items():
        choices=[]
        for e in [selected,*entries]:
            if not compatible_kind(e['kind'],kind) or key not in e.get('params',{}):
                continue
            if TYPES[e['kind']]['fields'].get(key,{}).get('unit')!=field['unit']:
                continue
            val=e['params'][key]
            if type(val) not in (float,int) or not math.isfinite(val) or not field['min']<=val<=field['max']:
                continue
            option=reason_for(key,val,e,ident)
            if option not in choices:
                choices.append(option)
        if not choices:
            continue
        series={opt['printed_revision'].get('series') for opt in choices if opt['printed_revision']}
        def priority(opt):
            # Revision date only breaks ties for the same document family and same evidence quality.
            revision=opt['printed_revision'].get('year',0) if len(series)==1 else 0
            return (*opt['rank'],revision)
        choices.sort(key=priority,reverse=True)
        unique=[]
        for x in choices:
            x.pop('rank')
            x['display']=engineering(x['value'],field['unit'])
            if not any(math.isclose(x['value'],other['value'],rel_tol=1e-6,abs_tol=1e-18) for other in unique):
                unique.append(x)
        top=unique[0]
        conflict=len(unique)>1
        if conflict or top['bound'] or top['uncertain'] or key in selected.get('conflict_fields',[]):
            result[key]=dict(label=field['label'],unit=field['unit'],suggested=top['value'],choices=choices,
               conflict=conflict,mode='边界试算' if top['bound'] else '待核参考' if top['uncertain'] else '优先核对',
               summary='、'.join(top['reason']) or '证据不足，需人工核对',
               coupled=([k for k in ('vf','current') if k!=key] if key in ('vf','current') else []))
    return result


def source_revisions(folder,entries):
    """Read printed revision IDs from referenced public documents, never from URL timestamps."""
    from hashlib import sha256
    from .citations import link,downloadable
    seen={}
    for e in entries:
        u=link(e.get('url'))
        if not u or not downloadable(u) or not u.lower().endswith('.pdf') or not e.get('params'):
            continue
        if u not in seen:
            seen[u]=None
            cache=folder/'public-documents'/sha256(u.encode()).hexdigest()
            if not cache.is_file():
                continue
            try:
                import fitz
                data=cache.read_bytes()
                if not data.startswith(b'%PDF-') or (e.get('sha256') and e['sha256']!=sha256(data).hexdigest()):
                    continue
                with fitz.open(stream=data,filetype='pdf') as doc:
                    text=doc[0].get_text(sort=True)[:20000]
                line=next((' '.join(t.split()) for t in text.splitlines() if re.search(
                    r'\b[A-Z]{2,8}[0-9]{2,5}[A-Z]{1,2}\b.*\bREVISED\b',t,re.I)),None)
                if line:
                    match=re.search(r'\b([A-Z]{2,8}[0-9]{2,5})([A-Z]{1,2})\b.*REVISED\s*(?:[A-Z]+)?\s*((?:19|20)\d\d)',line,re.I)
                    if match:
                        seen[u]=dict(series=match[1].upper(),label=match[1].upper()+match[2].upper(),
                                     year=int(match[3]),page=1)
            except (OSError,ValueError,RuntimeError,IndexError):
                continue
        if seen[u]:
            e['printed_revision']=seen[u]


def operating_notes(g,part,kind,choices):
    """Compare an identified supply with explicit datasheet conditions. Never extrapolate a pass."""
    from .inventory import pin_plan
    from chip_sections import rail
    if kind not in ('OP','COMP'):
        return
    plan=pin_plan(g,part['id'],kind)
    def supply(role):
        pin=plan['physical'].get(plan['mapping'].get(role))
        return rail(pin['net']) if pin else None
    hi,lo=supply('VP'),supply('VN')
    if hi is None or lo is None:
        return
    for key,row in choices.items():
        for option in row['choices']:
            data=option.get('condition') or ''
            pair=re.search(r'(?:±|\+/-)\s*(\d+(?:\.\d+)?)\s*V\b',data,re.I)
            if pair:
                expected=float(pair[1])
                if not (math.isclose(hi,expected) and math.isclose(lo,-expected)):
                    option['application_gap']=f'原图供电 {hi:+g} / {lo:+g} V，资料为 ±{expected:g} V，需按实际供电复测。'
                    if option is row['choices'][0]:
                        row['mode']='需复核工况'
                        row['application_gap']=option['application_gap']
