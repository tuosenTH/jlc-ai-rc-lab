"""A5/A6: structured design interchange only. Never execute uploaded source text."""
from collections import defaultdict, Counter
import csv
import io
import json
import math
import re
from circuit import CATALOG, EDUCATIONAL_MODELS, model_roles, magnitude, parse_project
from solver import TEACHING_DECKS

LAYOUT = {'R':[(-40,0),(40,0)], 'C':[(-40,0),(40,0)], 'D':[(-40,0),(40,0)],
          'Q':[(20,-40),(-40,0),(20,40)], 'M':[(20,-40),(-40,0),(20,40),(40,0)],
          'U':[(-50,-20),(-50,20),(0,-40),(0,40),(50,0)]}
ROLES = {'R':('1','2'),'C':('1','2'),'D':('A','K'),'Q':('C','B','E'),
         'M':('D','G','S','B'),'U':('POS','NEG','VP','VN','OUT')}
FAMILIES={'R':'电阻','C':'电容','D':'二极管','Q':'双极晶体管','M':'MOS 管','U':'模拟集成电路'}
IDENT = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.:+-]{0,63}\Z')
MAX_PARTS=500

def template(kind, model='', value=''):
    family=FAMILIES[kind]
    if model in CATALOG: family+=' / '+CATALOG[model]['type']
    elif model in EDUCATIONAL_MODELS: family+=' / '+EDUCATIONAL_MODELS[model][1]
    roles=ROLES[kind]
    return dict(name=model or FAMILIES[kind],kind=kind,prefix=kind,model=model,value=model or value,
                title=model or FAMILIES[kind],family=family,
                status='型号模型 · 封装未绑定' if model in CATALOG else '理想元件 / 未指定封装' if not model else '教学模型 / 无实体封装',
                source=CATALOG.get(model,{}).get('source','教学模型' if model else '基础 SPICE'),
                pins=[dict(id=str(i+1),role=r,dx=a,dy=b) for i,(r,(a,b)) in enumerate(zip(roles,LAYOUT[kind]))],
                props=dict(family=family))
def catalog():
    from stock_devices import stock_catalog
    return [*stock_catalog(),template('R',value='10k'),template('C',value='100n'),
            *[template(v[0],m) for m,v in EDUCATIONAL_MODELS.items()],
            *[template('D' if v['type']=='D' else 'Q',m) for m,v in CATALOG.items()]]

def document(name):
    page=dict(id='sheet1',name='主图',parts=[],wires=[],labels=[],junctions=[],notes=[],buses=[])
    return dict(format='rc-lab-editor',version=1,name=name,pages=[page],library=[],variants=[])

def spice_num(token):
    # SPICE M means milli; MEG means mega. Never pass the uploaded token onward.
    m=re.fullmatch(r'(\d+(?:\.\d*)?|\.\d+)([eE][+-]?\d+)?(meg|[tgkmunpf]?)',token,re.I)
    if not m: raise ValueError('无效 SPICE 数值 '+token+'（支持如 4.7k、10u、1meg）')
    scale={'':1,'t':1e12,'g':1e9,'meg':1e6,'k':1e3,'m':1e-3,'u':1e-6,'n':1e-9,'p':1e-12,'f':1e-15}
    v=float(m[1]+(m[2] or ''))*scale[m[3].lower()]
    if not math.isfinite(v) or v<=0: raise ValueError('数值超出范围')
    return v

def deck_for(model):
    if model in TEACHING_DECKS: return TEACHING_DECKS[model]
    fixed=CATALOG[model]['card']
    ident='RCM_'+model
    return ident,tuple(['.model '+ident+' '+fixed[0].split(None,2)[2]]+[s for s in fixed[1:] if s.startswith('+')])

MODEL_ALIAS={m.upper():m for m in (*CATALOG,*TEACHING_DECKS)}
for _m in (*CATALOG,*TEACHING_DECKS):
    MODEL_ALIAS[deck_for(_m)[0].upper()]=_m
for _m,x in CATALOG.items():
    key=x['card'][0].split()[1].upper()
    if key not in MODEL_ALIAS: MODEL_ALIAS[key]=_m

def _normalized(line): return ' '.join(line.upper().split())

def _import(text):
    if not isinstance(text,str) or len(text.encode('utf8'))>512000:raise ValueError('网表为空或超过 500 KB')
    lines=[(i+1,s.strip()) for i,s in enumerate(text.lstrip('\ufeff').splitlines()) if s.strip() and not s.strip().startswith('*')]
    if len(lines)>6500 or any(len(s)>2000 for _,s in lines):raise ValueError('网表过长')
    name='导入的 SPICE 图纸'; ports=[]; wrapped=None; closed=False; ended=False
    parts=[]; refs=set(); net_names={}; i=0
    while i<len(lines):
        no,line=lines[i];i+=1
        try:
            t=line.split(); op=t[0].upper()
            if ended: raise ValueError('.END 之后仍有数据')
            if op=='.TITLE':
                if parts or wrapped or not 1<len(t) or len(line)>130:raise ValueError('.TITLE 仅可在图纸开头使用')
                name=' '.join(t[1:]);continue
            # Reject arbitrary model definitions, even if they reuse a fixed model's name.
            if op in ('.MODEL','.SUBCKT') and len(t)>1 and t[1].upper() in MODEL_ALIAS:
                mod=MODEL_ALIAS[t[1].upper()]
                candidates=[deck_for(mod)[1]]
                if mod in CATALOG:candidates.append(CATALOG[mod]['card'])
                matched=False
                for card in candidates:
                    known=[_normalized(s) for s in card if not s.lstrip().startswith('*')]
                    got=[_normalized(s) for _,s in lines[i-1:i-1+len(known)]]
                    if got==known:
                        matched=True;i+=len(known)-1;break
                if not matched:raise ValueError('只接收固定库中的精确定义，不接受覆盖模型')
                continue
            if op=='.SUBCKT':
                if parts or wrapped or len(t)<3 or not all(IDENT.fullmatch(x) for x in t[1:]):raise ValueError('仅支持单个带端口的顶层 .SUBCKT，不支持嵌套/参数')
                wrapped=t[1];ports=t[2:];name=wrapped
                if len({x.upper() for x in ports})!=len(ports) or any(x.upper() in ('0','GND') for x in ports): raise ValueError('端口不可重复或使用全局地')
                continue
            if op=='.ENDS':
                if not wrapped or closed or len(t)>2 or len(t)==2 and t[1].upper()!=wrapped.upper():raise ValueError('.ENDS 不匹配')
                closed=True;continue
            if op=='.END' and len(t)==1:ended=True;continue
            if op.startswith('.') or op.startswith('+'):raise ValueError('不支持的指令 '+op+'；不会执行或忽略原始代码')
            if closed:raise ValueError('顶层子电路后不支持其他实例')
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,39}',t[0]): raise ValueError('元件位号无效')
            k=op[0]
            if k not in 'RCDQMXU':raise ValueError('不支持元件 '+op+'；电源/激励请在仿真台另设，未导入')
            kind='U' if k=='X' else k
            if k=='U':raise ValueError('SPICE 宏模型使用 X 前缀')
            n=len(ROLES[kind])
            if kind=='M' and len(t)>n+2:
                terms=[v.lower().split('=') for v in t[n+2:]]
                if len(terms)!=2 or any(len(v)!=2 for v in terms) or {v[0] for v in terms}!={'w','l'} or any(not math.isclose(spice_num(v[1]),10e-6,rel_tol=1e-12) for v in terms):raise ValueError('当前 MOS 仅支持 W=L=10u，不会忽略其他几何参数')
                t=t[:n+2]
            if len(t)!=n+2:raise ValueError('端子或参数数量不匹配；不支持表达式、附加参数或内联命令')
            nn=t[1:-1]
            if not all(IDENT.fullmatch(v) for v in nn):raise ValueError('节点名仅支持 ASCII 标识符')
            nn=[net_names.setdefault(v.upper(),'0' if v.upper() in ('0','GND') else v) for v in nn]
            value=t[-1];model=''
            if kind in ('R','C'):value=format(spice_num(value),'.15g')
            else:
                model=MODEL_ALIAS.get(value.upper())
                if not model or kind!=(('D' if CATALOG[model]['type']=='D' else 'Q') if model in CATALOG else EDUCATIONAL_MODELS[model][0]):raise ValueError('不支持该器件型号 '+value)
                value=model
            ref=t[0]
            if k=='X':ref=(ref[1:] if ref.upper().startswith('XU') else 'U'+ref[1:])
            if ref.upper() in refs:raise ValueError('重复位号 '+ref)
            refs.add(ref.upper())
            parts.append((ref,kind,value,model,nn))
            if len(parts)>MAX_PARTS:raise ValueError('元件超过 '+str(MAX_PARTS))
        except (KeyError,ValueError,IndexError) as e: raise ValueError(f'第 {no} 行：{e}') from None
    if not parts:raise ValueError('没有可导入的元件')
    if wrapped and not closed:raise ValueError('缺少 .ENDS')
    if any(v.upper() not in net_names for v in ports):raise ValueError('子电路声明了未连接端口')
    d=document(name);pg=d['pages'][0];portset={p.upper() for p in ports}
    positions=defaultdict(list)
    for j,(ref,kind,v,m,nn) in enumerate(parts):
        x=140+j%4*230;y=120+j//4*170
        t=template(kind,m,v); p=dict(id='p'+str(j+1),ref=ref,kind=kind,value=v,model=m,x=x,y=y,rotation=0,mirror=False,pins=t['pins'],nc=[],props=t['props'])
        pg['parts'].append(p)
        for pin,net in zip(p['pins'],nn):
            a=[x+pin['dx'],y+pin['dy']]
            direction=(0,1 if pin['dy']>0 else -1) if abs(pin['dy'])>abs(pin['dx']) else (1 if pin['dx']>0 else -1,0)
            positions[net].append((a,direction,j))
    def wire(a,b):pg['wires'].append(dict(id='w'+str(len(pg['wires'])+1),a=a,b=b))
    def label(net,b):
        typ='ground' if net=='0' else 'port' if net.upper() in portset else 'net'
        pg['labels'].append(dict(id='n'+str(len(pg['labels'])+1),name=net,kind=typ,x=b[0],y=b[1]))
    for net,ends in positions.items():
        consumed=set()
        for i,(a,dr,j) in enumerate(ends):
            if i in consumed:continue
            nxt=next(((k,b) for k,(b,db,h) in enumerate(ends) if k!=i and k not in consumed and h==j+1 and a[1]==b[1] and 0<b[0]-a[0]<230 and dr==(1,0) and db==(-1,0)),None)
            if nxt:
                k,b=nxt;consumed.add(k);wire(a,b);label(net,a)
            else:
                b=[a[0]+dr[0]*20,a[1]+dr[1]*20];wire(a,b);label(net,b)
            consumed.add(i)
    if ports:d['spicePorts']=ports
    return d

def import_netlist(text):
    return _import(text)

def import_eprj(raw):
    """Use the established reader, preserving original electrical geometry, never overwriting source."""
    g=parse_project(raw)
    if g.get('issues') or any(p.get('pending_roles') for p in g['parts']):
        raise ValueError('无法无损转换：'+('；'.join(g['issues'][:4]) or '存在待确认的引脚映射'))
    if len(g['parts'])>MAX_PARTS:raise ValueError('超出当前编辑器可转换规模')
    d=document(g['sheet']);pg=d['pages'][0];pg['name']=g['sheet']
    pts=[xy for w in g['wires'] for xy in (w['a'],w['b'])]+[xy for p in g['parts'] for xy in p['pins']]
    if not pts:raise ValueError('没有可定位的原理图对象')
    xmin=min(x for x,y in pts);ymax=max(y for x,y in pts)
    def convert(pt):return [round(pt[0]-xmin+80,5),round(ymax-pt[1]+80,5)]
    net_points=defaultdict(set)
    for i,q in enumerate(g['parts']):
        k=q['kind'];m=q['value'] if k not in ('R','C') else ''
        roles=ROLES[k];x,y=convert([q['x'],q['y']])
        nums=q['pin_numbers'] if all(q['pin_numbers']) and len(set(q['pin_numbers']))==len(q['pins']) else [str(j+1) for j in range(len(q['pins']))]
        pins=[]
        for n,r,old,net in zip(nums,roles,q['pins'],q['nets']):
            px,py=convert(old);pins.append(dict(id=n,role=r,dx=round(px-x,5),dy=round(py-y,5)));net_points[net].add((px,py))
        pg['parts'].append(dict(id='p'+str(i+1),ref=q['ref'],value=q['value'],model=m,kind=k,x=x,y=y,rotation=0,mirror=False,pins=pins,nc=[],props=dict(source='EasyEDA Pro V2',sku=q.get('sku') or '')))
    segs=defaultdict(list);degree=Counter()
    for q in g['wires']:
        a,b=map(convert,(q['a'],q['b']))
        if a==b:continue
        pg['wires'].append(dict(id='w'+str(len(pg['wires'])+1),a=a,b=b))
        net=q['net'];a,b=tuple(a),tuple(b);net_points[net].update((a,b));segs[net].append((a,b));degree.update([a,b])
    for net,pts in net_points.items():
        # Label exactly once per physically disjoint island of the original named net.
        parent={p:p for p in pts}
        def root(p):
            while parent[p]!=p:parent[p]=parent[parent[p]];p=parent[p]
            return p
        for a,b in segs[net]:
            parent[root(a)]=root(b)
            for p in pts:
                if p in (a,b):continue
                if min(a[0],b[0])<=p[0]<=max(a[0],b[0]) and min(a[1],b[1])<=p[1]<=max(a[1],b[1]) and abs((p[0]-a[0])*(b[1]-a[1])-(p[1]-a[1])*(b[0]-a[0]))<1e-6:
                    parent[root(p)]=root(b)
                    if degree[p] and degree[p]<3:degree[p]=3
        islands={}
        for p in sorted(pts):islands.setdefault(root(p),p)
        for px,py in islands.values():
            pg['labels'].append(dict(id='n'+str(len(pg['labels'])+1),name=net,kind='ground' if net.upper() in ('0','GND') else 'net',x=px,y=py))
    for p,n in degree.items():
        if n>=3:pg['junctions'].append(dict(id='j'+str(len(pg['junctions'])+1),x=p[0],y=p[1]))
    return d


def csv_text(header,rows):
    def cell(v):
        s=str('' if v is None else v)
        return "'"+s if s.lstrip().startswith(('=','+','-','@')) or s[:1] in ('\t','\r','\n') else s
    f=io.StringIO(newline='');w=csv.writer(f);w.writerow(header)
    for row in rows:w.writerow([cell(s) for s in row])
    return '\ufeff'+f.getvalue()

def ordered_ports(doc,graph):
    # Only exposed top-level ports; a child symbol's internal ports are not package pins.
    child={p['sheetId'] for pg in doc['pages'] for p in pg['parts'] if p.get('sheetId')}
    roots=[pg for pg in doc['pages'] if pg['id'] not in child and not pg.get('template')]
    ports=list(dict.fromkeys(str(l['name']) for pg in roots for l in pg['labels'] if l.get('kind') in ('port','power') and l['name'] in graph['nets'] and l['name'].upper() not in ('GND','0')))
    preferred=[next((p for p in ports if p.upper()==str(s).upper()),None) for s in doc.get('spicePorts',[]) if isinstance(s,str)]
    return list(dict.fromkeys([*[p for p in preferred if p],*ports]))

def _netlist(doc,g,sub):
    if g.get('issues'):raise ValueError('ERC 阻断网表导出：'+'；'.join(g['issues'][:4]))
    if not g['parts']:raise ValueError('图纸没有元件')
    assigned={'0'};nodes={}
    for i,n in enumerate(g['nets']):
        if n.upper() in ('GND','0'):nodes[n]='0';continue
        base=n if IDENT.fullmatch(n) else 'NET_'+str(i+1);nn=base
        while nn.upper() in assigned:nn+='_'
        assigned.add(nn.upper());nodes[n]=nn
    ports=ordered_ports(doc,g)
    if sub and not ports:raise ValueError('请先在顶层图纸上给输入、输出或电源放置端口（地为全局 0）。子电路不会默认暴露内部节点。')
    name=str(doc['name'])
    definition=re.sub(r'[^a-z0-9_]','_',name,flags=re.I).strip('_')[:40] or 'RC_DESIGN'
    if definition.upper() in MODEL_ALIAS:definition='DESIGN_'+definition
    head=['* RC-Lab structured design; excitation and analysis are configured separately.']
    if sub:head.append('.SUBCKT '+definition+' '+' '.join(nodes[n] for n in ports))
    out=[];inst=set();decks={}
    for i,p in enumerate(g['parts']):
        k=p['kind'];r=str(p['ref']);m=p.get('value','')
        if k=='TERMINAL':continue
        if k not in ROLES or len(p['nets'])!=len(ROLES[k]):raise ValueError(r+' 不支持网表导出')
        pref='X' if k=='U' else k
        candidate='X'+r if k=='U' else r
        if not re.fullmatch(pref+r'[A-Za-z0-9_]{1,39}',candidate,re.I):candidate=pref+str(i+1)
        while candidate.upper() in inst:candidate+='_'
        inst.add(candidate.upper())
        if k in ('R','C'):param=f'{magnitude(m,k):.15g}'
        else:
            if m not in CATALOG and m not in TEACHING_DECKS:raise ValueError(r+' 缺少已验证的模型')
            param,deck=deck_for(m);decks[m]=deck
            if k=='M':param+=' W=10u L=10u'
        out.append(' '.join((candidate,*[nodes[n] for n in p['nets']],param)))
    if sub:out.append('.ENDS '+definition)
    for cards in decks.values():out.extend(cards)
    if not sub:out.append('.END')
    return '\n'.join(head+out)+'\n'

def report(doc,kind):
    """Return a file payload, not a path. All calls share the editor's authoritative topology compiler."""
    from editor_topology import compile_document
    if kind not in ('bom','details','xref','stats','netlist','subckt'):raise ValueError('未知的报告类型')
    g=compile_document(doc);parts=g['parts']
    pages=doc['pages']
    src={pg['id']:{p['id']:p for p in pg['parts']} for pg in pages}
    def source(p):
        pg=p.get('pageId',p.get('page','')); sid=p.get('editorId',p.get('sourceId',p.get('source_id',p['id'])))
        exact=src.get(pg,{}).get(sid)
        if exact:return exact
        matches=[s for sheet in src.values() for s in sheet.values() if s['ref']==p['ref'] or p['id']==s['id']]
        return matches[0] if len(matches)==1 else {}
    def prop(p,key):return source(p).get('props',{}).get(key,'')
    def cap(p):return prop(p,'package') or ('无实体封装' if p.get('value') in TEACHING_DECKS else '未指定')
    if kind in ('netlist','subckt'):
        if any(p.get('sim_params') for p in parts):
            raise ValueError('此 SPICE 导出暂不支持逐元件模型覆盖；请保留 .rceda.json，或在仿真后查看实际 SPICE 网表。')
        body=_netlist(doc,g,kind=='subckt');ext='cir' if kind=='netlist' else 'lib';mime='text/plain;charset=utf-8'
    elif kind=='stats':
        stats={'工程':doc['name'],'图纸数':len(pages),'展开后元件数':len(parts),'电气网络数':len(g['nets']),'源图纸导线段数':sum(len(pg['wires']) for pg in pages),'展开后电气导线段数':len(g['wires']),'总引脚数':sum(len(p['nets']) for p in parts),'按器件类型':dict(Counter(p['kind'] for p in parts)),'ERC':dict(Counter(x['severity'] for x in g.get('erc',[])))}
        body=json.dumps(stats,ensure_ascii=False,indent=2);ext='json';mime='application/json;charset=utf-8'
    else:
        if kind=='bom':
            groups=defaultdict(list)
            for p in parts:groups[p['kind'],p.get('value',''),cap(p),prop(p,'sku')].append(p['ref'])
            header=['类别','数值 / 型号','封装（非采购认证）','料号','数量','位号']
            data=[(*k,len(rs),', '.join(rs)) for k,rs in sorted(groups.items())]
        elif kind=='details':
            header=['图纸','位号','类别','数值 / 型号','系列','封装（非采购认证）','料号','电气引脚数','用户符号','引脚 = 网络']
            data=[(p.get('pageId',p.get('page','')),p['ref'],p['kind'],p.get('value',''),prop(p,'family') or FAMILIES.get(p['kind'],'自定义'),cap(p),prop(p,'sku'),len(p['nets']),prop(p,'symbolName'),'; '.join(f'{n} = {net}' for n,net in zip(p.get('pin_numbers',range(1,len(p['nets'])+1)),p['nets']))) for p in parts]
        else:
            header=['网络','图纸','位号','引脚编号','模型角色']
            data=sorted((net,p.get('pageId',p.get('page','')),p['ref'],p.get('pin_numbers',range(1,len(p['nets'])+1))[i],p.get('pin_roles',ROLES.get(p['kind'],['']*len(p['nets'])))[i]) for p in parts for i,net in enumerate(p['nets']))
        body=csv_text(header,data);ext='csv';mime='text/csv;charset=utf-8'
    base=re.sub(r'[\x00-\x1f\\/:*?"<>|]','_',str(doc['name']))[:96] or 'RC-Lab'
    return dict(text=body,filename=f'{base}_{kind}.{ext}',mime=mime)

