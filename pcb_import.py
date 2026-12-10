"""Local board -> inert copper geometry + ideal pin-net graph. Never read embedded SPICE."""
from collections import Counter,defaultdict
import math,re
from circuit import PIN_ROLE, EDUCATIONAL_MODELS, CATALOG, magnitude, model_roles, model_kind, model_available
from stock_devices import registry

LIMIT=8*1024*1024
SCOPE='仿真采用板文件声明的焊盘网络及受信任的本地器件模型；不是裸板导通检测、PCB DRC、热/EMI/SI/PI 或电磁场分析。铜箔、过孔、覆铜不自动提取寄生参数。'
def label(x,limit=192):
    x=str(x if x is not None else '').strip()
    if len(x)>limit or any(ord(c)<32 or ord(c)==127 for c in x):raise ValueError('PCB 字段超过长度限制或含控制字符')
    return x
def num(x):
    x=float(x)
    if not math.isfinite(x) or abs(x)>1_000_000:raise ValueError('PCB 坐标或尺寸无效')
    return x
def loc(base,local,angle):
    a=math.radians(angle)
    return [round(base[0]+local[0]*math.cos(a)+local[1]*math.sin(a),7),
            round(base[1]-local[0]*math.sin(a)+local[1]*math.cos(a),7)]
def sexpr(data):
    # Bounded iterative parser; do not use eval, recursively materialize unknown files, or follow model paths.
    token=re.compile(r'\s+|;[^\n]*|[()]|"(?:[^"\\]|\\.)*"|[^\s();"\\]+')
    root=[]; stack=[root]; pos=0; count=0
    while pos<len(data):
        m=token.match(data,pos)
        if not m:raise ValueError('KiCad 板文件内容不完整或字符串格式有误')
        pos=m.end();v=m.group()
        if v[0].isspace() or v[0]==';':continue
        count+=1
        if count>850000 or len(stack)>80:raise ValueError('PCB 节点数或嵌套超过限制')
        if v=='(':
            n=[];stack[-1].append(n);stack.append(n)
        elif v==')':
            if len(stack)<2:raise ValueError('PCB 括号未配对')
            stack.pop()
        else:
            if v.startswith('"'):v=re.sub(r'\\(["\\])',r'\1',v[1:-1])
            stack[-1].append(v)
    if len(stack)!=1 or len(root)!=1 or not isinstance(root[0],list) or root[0][:1]!=['kicad_pcb']:
        raise ValueError('请选择完整的 KiCad .kicad_pcb 板文件')
    return root[0]
def group(x,k):
    return (n for n in x if isinstance(n,list) and n[:1]==[k])
def child(x,k):return next(group(x,k),[])
def val(x,k,default=''):
    a=child(x,k);return a[1] if len(a)>1 else default
def pair(x,k,optional=False):
    a=child(x,k)
    if optional and not a:return [0.,0.]
    if len(a)<3:raise ValueError('PCB 缺少 '+k+' 坐标')
    return [num(a[1]),num(a[2])]
def newboard(fmt):
    return dict(format=fmt,units='mm',scope=SCOPE,footprints=[],pads=[],segments=[],vias=[],layers=[],nets=[],outline=[],zones=0,warnings=[],excluded=[],not_shown={},connectivity_basis='declared-pad-nets')
def geometry(b):
    if len(b['footprints'])>2000 or len(b['pads'])>20000 or len(b['segments'])+len(b['vias'])>70000:
        raise ValueError('PCB 超出 2000 个封装、20000 个焊盘或 70000 个铜线/过孔限制')
    if not b['footprints']:raise ValueError('板文件无已放置的封装（裸板、空白板或仅有封装库）')
def kicad(data):
    root=sexpr(data);b=newboard('kicad_pcb');mapping={'0':''}
    for n in group(root,'net'):
        if len(n)!=3:raise ValueError('KiCad 网络表声明无效')
        key,nn=str(n[1]),label(n[2])
        if key in mapping and mapping[key]!=nn:raise ValueError('同一 KiCad 网络编号对应多个名称')
        mapping[key]=nn
    def net(x):
        n=child(x,'net')
        if not n:return ''
        if len(n)==2:
            s=label(n[1])
            if s in mapping:return mapping[s]
            if s.isdecimal():raise ValueError('网络编号未在板文件中声明：'+s)
            return s
        if len(n)==3 and n[1] in mapping and mapping[n[1]]==n[2]:return label(n[2])
        raise ValueError('焊盘网络编号与名称不一致')
    # Attach passive provenance for the optional DC path extractor. Normal ideal-net import is unchanged.
    b['dc_geometry_audited']=True;b['dc_unmodeled']=[];b['dc_stackup_um']={}
    for lay in group(child(child(root,'setup'),'stackup'),'layer'):
        if len(lay)>1 and isinstance(lay[1],str) and lay[1].endswith('.Cu') and val(lay,'type')=='copper':
            try:
                th=num(val(lay,'thickness'))*1000
                if th>0:b['dc_stackup_um'][lay[1]]=th
            except (ValueError,TypeError):pass
    def iscu(obj):
        return str(val(obj,'layer')).endswith('.Cu') or any(str(x).endswith('.Cu') for x in child(obj,'layers')[1:])
    for obj in root:
        if isinstance(obj,list) and obj and obj[0] not in ('segment','arc','via','footprint','module','setup','layers','zone'):
            if iscu(obj) or obj[0] in ('generated','generator_object','embedded_board'):b['dc_unmodeled'].append('board:'+str(obj[0]))
    for fp in (*group(root,'footprint'),*group(root,'module')):
        for obj in fp:
            if not isinstance(obj,list) or not obj:continue
            if obj[0] in ('zone','net_tie_pad_groups') or obj[0] not in ('pad','layer') and iscu(obj):
                b['dc_unmodeled'].append('footprint:'+str(obj[0]))
            if obj[0]=='pad' and (len(obj)>3 and obj[3] in ('custom','trapezoid') or child(obj,'primitives') or child(obj,'padstack')):
                b['dc_unmodeled'].append('custom pad')
    b['dc_unmodeled']=sorted(set(b['dc_unmodeled']))
    b['layers']=[label(r[1]) for r in child(root,'layers')[1:] if isinstance(r,list) and len(r)>=3]
    def copper_order(n):
        if n=='F.Cu':return (0,0,n)
        if n=='B.Cu':return (2,0,n)
        m=re.fullmatch(r'In(\d+)\.Cu',n)
        return (1,int(m[1]) if m else 500,n)
    b['copper_layers']=sorted({n for n in b['layers'] if n.endswith('.Cu')},key=copper_order)
    b['dc_stackup_layers']=[]
    for lay in group(child(child(root,'setup'),'stackup'),'layer'):
        if len(lay)<2:continue
        raw_th=val(lay,'thickness')
        try: th=num(raw_th) if raw_th else None
        except (ValueError,TypeError):th=None
        b['dc_stackup_layers'].append(dict(name=label(lay[1]),type=label(val(lay,'type')),thickness_mm=th,
                                           material=label(val(lay,'material')),
                                           unresolved_sublayers=len(list(group(lay,'thickness')))>1 or bool(child(lay,'addsublayer')) or 'addsublayer' in lay[2:]))
    for fi,f in enumerate((*group(root,'footprint'),*group(root,'module')),1):
        props={label(x[1],128).upper():label(x[2],384) for x in group(f,'property') if len(x)>2 and isinstance(x[2],str) and str(x[1]).upper() in ('REFERENCE','VALUE','LCSC','LCSC PART','LCSC PART #','LCSC PART NUMBER','SUPPLIER PART','MPN','MANUFACTURER PART','RC_LAB_KIND','RC_LAB_MODEL','RC_LAB_SETTING')}
        for n in group(f,'fp_text'):
            if len(n)>=3 and n[1] in ('reference','value'):props.setdefault(n[1].upper(),label(n[2]))
        ref=props.get('REFERENCE') or '@FP'+str(fi)
        pos=pair(f,'at',True);at=child(f,'at');ang=num(at[3]) if len(at)>3 and at[3]!='unlocked' else 0
        cl=label(f[1]) if len(f)>1 and isinstance(f[1],str) else ''
        footprint=dict(id='fp'+str(fi),ref=ref,value=props.get('VALUE',''),footprint=cl,at=pos,angle=ang,layer=label(val(f,'layer')),props=props,
                       dnp='dnp' in child(f,'attr')[1:],pad_count=0)
        b['footprints'].append(footprint)
        for p in group(f,'pad'):
            if len(p)<4:raise ValueError('焊盘记录不完整')
            n=label(p[1],48);pn=net(p);xy=pair(p,'at',True);at=child(p,'at');layers=list(map(label,child(p,'layers')[1:]))
            # KiCad stores pad orientation in the board frame even though its center is local.
            b['pads'].append(dict(footprint_id=footprint['id'],ref=ref,number=n,net=pn,at=loc(pos,xy,ang),size=pair(p,'size'),angle=num(at[3]) if len(at)>3 else 0,
                    layers=layers,shape=label(p[3]),technology=label(p[2]),role=label(val(p,'pinfunction')),pintype=label(val(p,'pintype'))))
            pad=b['pads'][-1]
            pad.update(source_id=label(val(p,'uuid') or val(p,'tstamp')) or None, type=pad['technology'],rotation=pad['angle'])
            rr=val(p,'roundrect_rratio')
            if rr:pad['roundrect_rratio']=num(rr)
            pad.update(chamfer_pad=bool(child(p,'chamfer') or child(p,'chamfer_ratio')),
                       remove_unused_layers='remove_unused_layers' in p[1:],
                       keep_end_layers='keep_end_layers' in p[1:],
                       layer_connection_policy_supported=not bool(child(p,'padstack') or child(p,'zone_layer_connections')))
            drill=child(p,'drill')
            if drill:
                flat=[x for x in drill[1:] if isinstance(x,str)]
                oval=bool(flat and flat[0]=='oval')
                values=flat[1:] if oval else flat
                pad.update(drill_shape='oval' if oval else 'round',drill_diameters_mm=[num(x) for x in values],
                           drill_offset=pair(drill,'offset',True))
                if not oval and len(values)==1:pad['drill_mm']=num(values[0])
            footprint['pad_count']+=1
    for kind in ('segment','arc'):
        for s in group(root,kind):
            seg=dict(start=pair(s,'start'),end=pair(s,'end'),width=num(val(s,'width')),layer=label(val(s,'layer')),net=net(s))
            seg['source_id']=label(val(s,'uuid') or val(s,'tstamp')) or None
            if kind=='arc':seg['mid']=pair(s,'mid')
            b['segments'].append(seg)
    for v in group(root,'via'):
        kind='blind' if 'blind' in v[1:] else 'micro' if 'micro' in v[1:] else 'through'
        b['vias'].append(dict(at=pair(v,'at'),size=num(val(v,'size')),drill=num(val(v,'drill',0)),layers=list(map(label,child(v,'layers')[1:])),net=net(v),
                             source_id=label(val(v,'uuid') or val(v,'tstamp')) or None,via_kind=kind,
                             remove_unused_layers='remove_unused_layers' in v[1:],
                             keep_end_layers='keep_end_layers' in v[1:],
                             layer_connection_policy_supported=not bool(child(v,'padstack') or child(v,'zone_layer_connections'))))
    for kind,keys in [('line',('start','end')),('rect',('start','end')),('arc',('start','mid','end')),('circle',('center','end')),('poly',())]:
        for g in group(root,'gr_'+kind):
            if val(g,'layer') not in ('Edge.Cuts','Edge_Cuts'):continue
            if kind=='arc' and not child(g,'mid'):
                b['not_shown']['legacy_outline_arcs']=b['not_shown'].get('legacy_outline_arcs',0)+1;continue
            r={'type':kind,**{k:pair(g,k) for k in keys}}
            if kind=='poly':r['points']=[[num(p[1]),num(p[2])] for p in group(child(g,'pts'),'xy')]
            b['outline'].append(r)
    b['zone_records']=[]
    for zone in group(root,'zone'):
        n=child(zone,'net')
        zone_net=label(val(zone,'net_name')) or (mapping.get(str(n[1]),str(n[1])) if len(n)>1 else '')
        polys=list(group(zone,'filled_polygon'))
        b['zone_records'].append(dict(net=zone_net,layers=list(map(label,child(zone,'layers')[1:])) or [label(val(zone,'layer'))],
                                      source_id=label(val(zone,'uuid') or val(zone,'tstamp')) or None,
                                      filled=bool(polys),filled_polygon_count=len(polys),keepout=bool(child(zone,'keepout'))))
    b['zones']=len(b['zone_records'])
    b['nets']=sorted(set(mapping.values())-{''} | {p['net'] for p in b['pads'] if p['net']})
    geometry(b);return b

def nominal(v,kind):
    v=v.strip()
    if kind=='R':v=re.sub(r'(?<=\d)[Rr]$', '',v)
    m=re.fullmatch(r'(\d+)([RrKkMmUuNnPp])(\d+)(?:[FΩ])?',v)
    if m:v=m[1]+'.'+m[3]+{'R':'','r':'','K':'k','U':'u','N':'n','P':'p'}.get(m[2],m[2])
    magnitude(v,kind);return v
def graph(b):
    geometry(b);stock=registry();parts=[];issues=[];warnings=b['warnings'];nets=set();byref=defaultdict(list);refs=set()
    all_board_nets=set(b.get('nets',[]));incidence=defaultdict(set);columns=6
    for p in b['pads']:byref[p.get('footprint_id',p['ref'])].append(p)
    def addwarn(w):
        if len(warnings)<300:warnings.append(w)
    for i,f in enumerate(b['footprints']):
        ref=f['ref'];v=f['value'];props=f['props'];fp=f['footprint'];local=[];modes=[];physical=byref[f.get('id',ref)]
        if f['dnp']:
            b['excluded'].append(dict(ref=ref,reason='DNP（不装配）'));continue
        # Distinct copper pads can share one package pin; preserve all physical pads, merge only when their assigned nets agree.
        pins={}
        for p in physical:
            q=p['number'];pn=p['net']
            if not q or p.get('technology')=='np_thru_hole':
                if pn:local.append('无编号/机械焊盘被分配电气网络 '+pn)
                continue
            if q in pins:
                old=pins[q]
                if old['net']!=pn or old['role'] and p['role'] and old['role']!=p['role']:local.append('重复焊盘 '+q+' 的网络或角色冲突')
                if not old['role'] and p['role']:pins[q]=p
            else:pins[q]=p
        if not any(p['net'] for p in physical) and re.search(r'fiducial|mounting.?hole',fp+' '+v,re.I):
            b['excluded'].append(dict(ref=ref,reason='无网络的光学基准点/安装孔'));continue
        if not pins and not local:
            b['excluded'].append(dict(ref=ref,reason='仅机械图形，无电气焊盘'));continue
        if ref in refs:raise ValueError('PCB 出现重复电气位号：'+ref)
        refs.add(ref)
        padlist=list(pins.values());role=lambda s:PIN_ROLE.get(s.upper(),s.upper())
        def rank(p):
            n=p['number'];return (0,int(n),n) if n.isdecimal() and len(n)<12 else (1,0,n)
        padlist.sort(key=rank)
        sku=next((props[x].upper() for x in ('LCSC','LCSC PART','LCSC PART #','LCSC PART NUMBER','SUPPLIER PART') if x in props and re.fullmatch(r'C[1-9][0-9]{1,9}',props[x],re.I)),None)
        mpn=props.get('MPN') or props.get('MANUFACTURER PART') or ''
        requested=props.get('RC_LAB_MODEL','').upper()
        ids=list(dict.fromkeys(s for s in (requested,mpn,v) if s))
        row=stock.get(sku or '') or stock.get(requested) or stock.get(v)
        model=next((s.upper() for s in ids if model_kind(s.upper())),None)
        kindHint=props.get('RC_LAB_KIND','').upper();kind='?';value=v;required=[];pending=[];model_label=mpn or v;scope=''
        # Ref prefixes alone cannot distinguish active families. Passive values must be real numbers;
        # model-bearing/array/ferrite footprints must not be silently reduced to ideal resistors/caps.
        if row:
            kind=row['kind'];value=row['model'] if kind not in ('R','C') else v
            if kind in ('R','C') and not value:value=row['value']
            scope=row['scope'];model_label=row.get('mpn') or row['title'];required=[role(p['role']) for p in row['pins']] if kind=='Z' else list(model_roles(value))
        elif model:
            if not model_available(model):local.append(f'已识别 {model}，当前安装缺少对应仿真模型')
            kind=model_kind(model);value=model;required=list(model_roles(model));scope=EDUCATIONAL_MODELS.get(model,(0,0,0,''))[3]
        elif re.fullmatch(r'[RC]\d+[A-Za-z]?',ref,re.I) and (not kindHint or kindHint==ref[0].upper()):
            kind=ref[0].upper()
        elif kindHint=='TERMINAL' or (re.fullmatch(r'(?:J|K|TP|P|CN)\d+[A-Za-z]?',ref,re.I) and re.search(r'pin.?header|pin.?socket|header|testpoint|hdr[-_:]|easyC-connector|terminal[-_ ]?(?:block|KF)|JST[-_]SH',fp+' '+v,re.I)):
            kind='TERMINAL';scope='外部连接点；各引脚互不短接，不自动施加电源、信号或负载。'
        else:local.append('缺少与实际元件匹配的可信仿真模型')
        if kindHint and kindHint!=kind:local.append('声明的器件类别与本地模型不一致')
        if requested and requested not in (value.upper(),kind,sku) and requested not in stock:local.append('声明的模型不在已安装的受信任模型库中')
        if row and requested and requested not in (row['model'].upper(),row['stockId'],row['value'].upper(),kind):local.append('声明模型与料号库记录不一致')
        if kind in ('R','C'):
            if len(padlist)!=2:local.append('并非二端元件，不能直接按单个理想 R/C 仿真')
            try:value=nominal(value,kind)
            except ValueError:local.append('缺少可验证的正数阻值/容值：'+value[:60])
            scope=scope or ('理想线性电阻' if kind=='R' else '理想线性电容，不含 ESR/漏电')
        if required:
            actual=[role(p['role']) for p in padlist]
            if len(actual)!=len(required):local.append('焊盘数量与模型引脚数量不符')
            elif len(set(required))!=len(required):local.append('模型存在重名端子，不能确定封装映射')
            elif sorted(actual)==sorted(required):padlist=[padlist[actual.index(k)] for k in required]
            elif any(actual) or kind=='Z':local.append('焊盘角色与模型不匹配，需要核对封装脚位：'+','.join(required))
            else:pending=required;addwarn(ref+' 需对照手册手动确认每一焊盘角色：'+','.join(required))
        if kind=='TERMINAL':
            missing=[p['number'] for p in padlist if not p['net']]
            if missing:addwarn(ref+' 未接外部端子 '+','.join(missing))
            padlist=[p for p in padlist if p['net']]
            if not padlist and not local:continue
        nns=[];rs=[];numbers=[]
        for p in padlist:
            nc=p['net'];q=p['number'];rs.append(role(p['role']));numbers.append(q)
            if not nc or nc.lower().startswith('unconnected-('):
                if kind!='TERMINAL':local.append('焊盘 '+q+' 未接网络或标为 NC，需确认是否允许悬空')
                if not nc:
                    nc='@unassigned:'+ref+':'+q
                    while nc in all_board_nets:nc+='~'
            if nc:nets.add(nc);incidence[nc].add((ref,q))
            nns.append(nc)
        # Deterministic schematic pin view, not copper graphics or false routed wires.
        x=(i%columns)*215;y=-(i//columns)*230
        points=[]
        for j in range(len(nns)):
            if len(nns)==2:points.append([x+(-40 if j==0 else 40),y])
            else:
                split=(len(nns)+1)//2
                points.append([x+(-50 if j<split else 50),y-(j if j<split else j-split)*12])
        msgs=[ref+'：'+s for s in dict.fromkeys(local)];issues.extend(msgs)
        rec=dict(id='pcb'+str(i+1),ref=ref,kind=kind,value=value,pins=points,nets=nns,pin_numbers=numbers,pin_roles=rs,pending_roles=pending,
            x=x,y=y,sku=sku,identities=ids,model_label=model_label,model_scope=scope,model_type=EDUCATIONAL_MODELS.get(value,(0,'',0,0))[1] or CATALOG.get(value,{}).get('type',''),unresolved=msgs)
        if kind=='Z':rec['model_setting']=props.get('RC_LAB_SETTING','')
        parts.append(rec)
    if parts and all(p['kind']=='TERMINAL' for p in parts):addwarn('全板只有外部接插件。可验证同网络焊盘，但没有已建模的器件传递函数；需外接激励与负载。')
    if not parts:issues.append('没有可进入仿真的已装配电气器件')
    gnd=[n for n in sorted(nets) if n.upper() in ('0','GND','AGND','DGND','PGND','GROUND')]
    candidate=lambda pats:[n for n in sorted(nets) if n.upper().split('/')[-1] in pats]
    inputs=candidate({'IN','VIN','INPUT','SIGNAL_IN'});outputs=candidate({'OUT','VOUT','OUTPUT','SIGNAL_OUT'});supplies=candidate({'VCC','VDD','+5V','+3V3','3V3','5V'})
    if not gnd:addwarn('无明确的地网络名；必须手动指定真实参考地，不自动合并网络。')
    if len(gnd)>1:addwarn('板内有多个地网；按电路选择一个参考地，其他地网不会自动短接。')
    addwarn('PCB 不声明外部测试工况。运行前请确认参考地、输入/输出、激励形式及供电；不默认板已上电。')
    singles=sorted(n for n in nets if len(incidence[n])==1)
    if singles:addwarn('仅连接一个器件引脚的网络（可能是外部接口或悬空）：'+', '.join(singles[:12])+(' …' if len(singles)>12 else ''))
    if not b['segments'] and not b['zones']:addwarn('未发现铜走线/铺铜；仍可按设计焊盘网络仿真，但这不能证明实板导通。')
    if b['zones']:addwarn('覆铜区域未提取为寄生模型或完整的铜箔视图。')
    if b['not_shown']:addwarn('板中有未显示的几何类型；焊盘网络不会据此更改。')
    b['single_pin_nets']=singles;b['nets']=sorted(all_board_nets|{p['net'] for p in b['pads'] if p['net']});b['warnings']=warnings
    suggestion=dict(input=inputs[0] if len(inputs)==1 else None,output=outputs[0] if len(outputs)==1 else None,ground=gnd[0] if len(gnd)==1 else None,
        supply=supplies[0] if len(supplies)==1 else None,requires_confirmation=True)
    return dict(sheet=b.get('title') or 'PCB 焊盘网络',parts=parts,wires=[],issues=issues,nets=sorted(nets),pcb=b,suggested_settings=suggestion)

def parse_pcb(raw):
    if not isinstance(raw,bytes) or not 0<len(raw)<=LIMIT:raise ValueError('请选择 8 MiB 以内的板文件')
    try:
        if raw.startswith(b'SQLite format 3\0'):
            from pcb_native import from_database
            return graph(from_database(raw))
        text=raw.decode('utf-8-sig').lstrip()
        if text.startswith('('):return graph(kicad(text))
        if '||' in text[:1024]:
            from pcb_native import from_stream
            return graph(from_stream(raw))
        raise ValueError('不支持该板格式。请选择 KiCad .kicad_pcb、嘉立创 .epcb2（eprj3 工程 pcb/ 子目录）或含 PCB 的 .eprj2。Gerber/图片无法还原器件引脚网络。')
    except (UnicodeError,TypeError,IndexError,KeyError,OverflowError,RecursionError) as e:
        raise ValueError('板文件字段或编码无效；请使用完整项目板文件。') from e

