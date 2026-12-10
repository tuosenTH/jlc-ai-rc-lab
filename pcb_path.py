"""Conservative, traceable two-terminal DC copper IR-drop model; never interprets input SPICE."""
from __future__ import annotations
import collections, hashlib, json, math, re, sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent
DEMO=ROOT/'verification'/'contest-pcb'
EPS=1e-7

def _number(value, name, lo, hi):
    if isinstance(value,bool) or value is None:raise ValueError(f'{name} 必须明确提供数值')
    try:x=float(value)
    except (TypeError,ValueError):raise ValueError(f'{name} 不是数值') from None
    if not math.isfinite(x) or not lo<=x<=hi:raise ValueError(f'{name} 超出可模拟范围 [{lo}, {hi}]')
    return x

def _at(v):
    if not isinstance(v,(list,tuple)) or len(v)!=2:raise ValueError('缺少板坐标')
    return tuple(round(_number(x,'坐标 mm',-1e6,1e6),7) for x in v)

def _diff(a,b):return (a[0]-b[0],a[1]-b[1])
def _dot(a,b):return a[0]*b[0]+a[1]*b[1]
def _cross(a,b,c):
    u,v=_diff(b,a),_diff(c,a)
    return u[0]*v[1]-u[1]*v[0]
def _dist(p,a,b):
    v=_diff(b,a);u=_diff(p,a);den=_dot(v,v)
    t=max(0,min(1,_dot(v,u)/den)) if den else 0
    return math.hypot(u[0]-t*v[0],u[1]-t*v[1])
def _gap(a,b,c,d):
    if _cross(a,b,c)*_cross(a,b,d)<0 and _cross(c,d,a)*_cross(c,d,b)<0:return 0
    return min(_dist(a,c,d),_dist(b,c,d),_dist(c,a,b),_dist(d,a,b))

def _pad_name(p):return f"{p['ref']}.{p['number']}"
def _pad(board, spec, endpoint, net):
    ident=spec.get(endpoint)
    matches=[p for p in board['pads'] if _pad_name(p)==ident]
    if len(matches)!=1:raise ValueError(f'请指定唯一的 {endpoint} 焊盘（如 J1.1）；未找到或重号：{ident}')
    p=matches[0]
    if not net or p['net']!=net:raise ValueError(f'{ident} 的实际网络 {p["net"]} 与指定的 {net} 不匹配')
    return p

def _physical_checks(b,allsegs,selected,nets):
    """Require explicit copper-endpoint junctions. Unmodeled touches fail rather than silently open/short."""
    if len(selected)*(len(allsegs)+len(b['pads'])+len(b['vias']))>2500000:raise ValueError('板上几何交叉检查超过此局部提取器上限，请提供独立子板')
    for j in selected:
        s=allsegs[j];a,c=map(_at,(s['start'],s['end']));w=float(s['width']);layer=s['layer']
        for i,t in enumerate(allsegs):
            if i==j or i in selected and i<j or t['layer']!=layer:continue
            if 'mid' in t:raise ValueError('同层存在圆弧，目前不能排除额外铜接触；不估算')
            p,q=map(_at,(t['start'],t['end']))
            if max(min(p[0],q[0]),min(a[0],c[0]))-min(max(p[0],q[0]),max(a[0],c[0]))>(w+t['width'])/2+EPS or max(min(p[1],q[1]),min(a[1],c[1]))-min(max(p[1],q[1]),max(a[1],c[1]))>(w+t['width'])/2+EPS:continue
            common={a,c}&{p,q}
            if common and s['net']==t['net']:
                if len(common)==2:raise ValueError('存在重叠或重复铜段，不能重复计入并联')
                k=next(iter(common));x=a if c==k else c;y=p if q==k else q
                if max(math.dist(x,k),math.dist(y,k))==0 or min(math.dist(x,k),math.dist(y,k))<=EPS:raise ValueError('零长度铜段无法处理')
                cosine=_dot(_diff(x,k),_diff(y,k))/(math.dist(x,k)*math.dist(y,k))
                if cosine>0.97:raise ValueError('共线回叠或极小夹角使铜面长距离重叠，无法按独立电阻建模')
                continue
            if _gap(a,c,p,q)<=(w+float(t['width']))/2+EPS:raise ValueError('存在未按端点分段的分支、重叠铜或跨网接触，未推断连接')
        for pad in b['pads']:
            layers=pad.get('layers',[])
            if layer not in layers and '*.Cu' not in layers:continue
            at=_at(pad['at']);same=pad['net']==s['net'];center=at in (a,c)
            if center and same:continue
            # Deliberately conservative pad bounding circle: false rejection preferable to a false numeric result.
            if not isinstance(pad.get('size'),list) or len(pad['size'])!=2 or min(pad['size'])<=0:raise ValueError('未能确定焊盘边界，不能排除导电接触')
            if _dist(at,a,c)<=(math.hypot(*pad['size'])+w)/2+EPS:raise ValueError('铜段靠近未在端点建模的焊盘 '+_pad_name(pad)+'，不推定连通')
        for via in b['vias']:
            if not via.get('size') or _dist(_at(via['at']),a,c)<=(float(via['size'])+w)/2+EPS:raise ValueError('选定路径附近有过孔，未建模镀铜筒/层间接触')

def _rail(b,spec,name,sha,thickness,copper_source,rho):
    if not isinstance(spec,dict):raise ValueError('请指定 '+name+' 的网络及端点焊盘')
    net=spec.get('net');start=_pad(b,spec,'source',net);end=_pad(b,spec,'load',net)
    if start is end:raise ValueError('源端与负载端不能是同一焊盘')
    if any(v['net']==net for v in b['vias']):raise ValueError(f'{net} 存在过孔，缺少镀铜筒的几何/电阻；不能估算')
    pad_nodes={}
    for p in b['pads']:
        if p['net']!=net:continue
        cu=[l for l in p['layers'] if l.endswith('.Cu')]
        if len(cu)!=1 or cu[0]=='*.Cu' or p.get('technology')!='smd':raise ValueError(f'{net} 含跨层或非贴片焊盘，未建模层间连接')
        pad_nodes[_pad_name(p)]=(cu[0],*_at(p['at']))
    nodes=collections.defaultdict(set);rows=[];ind=set()
    for i,s in enumerate(b['segments']):
        if s['net']!=net:continue
        if 'mid' in s:raise ValueError(f'{net} 有圆弧，当前直线段模型不以弦长代替弧长')
        layer=s['layer'];t=thickness.get(layer)
        if t is None:raise ValueError(f'缺少 {layer} 铜厚，请显式提供 copper_um 或使用带层叠的板')
        a,c=_at(s['start']),_at(s['end']);u=(layer,*a);v=(layer,*c)
        length=math.dist(a,c);width=_number(s.get('width'),'走线宽 mm',1e-4,1000)
        if length<=EPS or not layer.endswith('.Cu') or layer=='*.Cu':raise ValueError('走线长度或铜层无效')
        r=rho*(length*1e-3)/(width*1e-3*t*1e-6)
        native_id=s.get('source_id')
        ident=f'{sha[:16]}:seg:{i+1}';nodes[u].add(v);nodes[v].add(u);ind.add(i)
        rows.append(dict(id=ident,source_index=i,native_id=native_id,net=net,rail=name,layer=layer,start=list(a),end=list(c),length_mm=length,width_mm=width,copper_um=t,thickness_source=copper_source[layer],resistance_ohm=r,_u=u,_v=v))
    if not rows:raise ValueError(f'{net} 无已布铜段，不能用焊盘距离代替走线')
    src=pad_nodes[_pad_name(start)];dst=pad_nodes[_pad_name(end)]
    if src==dst:raise ValueError('不同端点同坐标；不能从零长度几何推断压降')
    seen=set();todo=[src]
    while todo:
        k=todo.pop()
        if k not in seen:seen.add(k);todo.extend(nodes.get(k,())-seen if k in nodes else ())
    if dst not in seen or seen!=set(nodes) or not set(pad_nodes.values())<=seen:raise ValueError(f'{net} 源至负载不连续或网络存在未布通分支；未用飞线/同名网络补接')
    return dict(net=net,src=src,dst=dst,source_pad=_pad_name(start),load_pad=_pad_name(end),rows=rows,ind=ind)

def execute(task,project):
    """Run in isolated worker process (shared ngspice library is process-global)."""
    if not isinstance(task,dict) or not isinstance(project,dict):raise ValueError('需要 PCB 任务与已导入工程')
    from solver import solve_deck
    b=project.get('pcb');sha=project.get('source_sha256','')
    if not isinstance(b,dict) or not re.fullmatch(r'[a-f0-9]{64}',sha):raise ValueError('只接受有来源散列的已导入 PCB；请重新导入板文件')
    if not b.get('dc_geometry_audited'):raise ValueError('缺少当前导入器的铜几何证据，请重新导入 PCB')
    if b.get('dc_unmodeled') or b.get('zones') or b.get('not_shown'):
        raise ValueError('存在未建模铜面、异形铜或未还原的几何，未估算：'+str(b.get('dc_unmodeled') or b.get('not_shown') or '覆铜'))
    amps=_number(task.get('load_a'),'负载电流 A',1e-9,1e4)
    volts=None if task.get('source_v') is None else _number(task['source_v'],'供电 V',1e-9,1e5)
    rho=_number(task.get('rho_ohm_m',1.72e-8),'铜电阻率 Ω·m',1e-9,1e-6)
    rtn=task.get('return_path');threshold=task.get('target_min_V')
    if rtn and volts is None:raise ValueError('差分本地电压需要明确 source_v')
    if threshold is not None:
        threshold=_number(threshold,'本地最低电压 V',0,1e5)
        if not rtn or volts is None:raise ValueError('判定本地供电必须同时具备回流路径与电源电压')
    thickness={};origin={};given=task.get('copper_um')
    for layer in {s['layer'] for s in b['segments']}:
        val=given.get(layer) if isinstance(given,dict) else given
        if val is not None:thickness[layer]=_number(val,'铜厚 µm',0.1,2000);origin[layer]='explicit_user_input'
        elif layer in b.get('dc_stackup_um',{}):thickness[layer]=_number(b['dc_stackup_um'][layer],'板层叠铜厚 µm',0.1,2000);origin[layer]='board_stackup'
    supply=_rail(b,task.get('supply'),'supply',sha,thickness,origin,rho)
    rails=[supply]
    if rtn:
        if not isinstance(rtn,dict) or rtn.get('net')==supply['net']:raise ValueError('供电和回流必须是不同的已确认网络')
        rails.append(_rail(b,rtn,'return',sha,thickness,origin,rho))
    rows=[s for rail in rails for s in rail['rows']]
    if len(rows)>1500:raise ValueError('局部求解超过 1500 个铜段上限，请缩小范围')
    _physical_checks(b,b['segments'],set.union(*(rail['ind'] for rail in rails)),{rail['net'] for rail in rails})
    # Every node ID is generated locally (never interpret pad refs/net names as SPICE).
    names={};gnd=rails[1]['src'] if rtn else None
    for rail in rails:
        for s in rail['rows']:
            for k in ('_u','_v'):
                node=s[k]
                if node not in names:names[node]='0' if node==gnd else 'p'+str(len(names)+1)
    sv=volts or 0; sp=names[supply['src']];lp=names[supply['dst']];lg=names[rails[1]['dst']] if rtn else '0'
    lines=['RC-Lab PCB DC trace extraction',f'Vsrc {sp} 0 DC {sv:.15g}',f'Iload {lp} {lg} DC {amps:.15g}',
           f'Videal ideal 0 DC {sv:.15g}',f'Iideal ideal 0 DC {amps:.15g}']
    for i,s in enumerate(rows,1):
        u,v=names[s.pop('_u')],names[s.pop('_v')];s.update(element='R'+str(i),from_node=u,to_node=v)
        lines.append(f'R{i} {u} {v} {s["resistance_ohm"]:.15g}')
    lines+=['.op','.end']; vectors=sorted(set(names.values())-{'0'})+['ideal','vsrc#branch','videal#branch']
    raw,logs=solve_deck(lines,vectors);vals={k:float(v[0].real) for k,v in raw.items()};at=lambda n:0. if n=='0' else vals[n]
    if any(not math.isfinite(v) for v in vals.values()):raise ValueError('求解器返回非有限值')
    if abs(vals['vsrc#branch']+amps)>max(1e-9,amps*1e-6):raise ValueError('源/负载电流不守恒，未发布结果')
    for s in rows:
        dv=at(s['from_node'])-at(s['to_node']);s.update(signed_drop_v=dv,current_a=dv/s['resistance_ohm'],power_w=dv*dv/s['resistance_ohm'])
    drop=at(sp)-at(lp);rise=at(lg) if rtn else None; local=at(lp)-at(lg) if rtn else None
    worst=max(rows,key=lambda s:abs(s['signed_drop_v']))
    summary=dict(supply_drop_v=drop,return_rise_v=rise,loop_drop_v=drop+rise if rtn else None,local_supply_v=local,
                 ideal_local_supply_v=at('ideal') if rtn else None,supply_equivalent_ohm=drop/amps,return_equivalent_ohm=rise/amps if rtn else None,
                 segment_count=len(rows),max_segment_drop_v=abs(worst['signed_drop_v']),max_segment_id=worst['id'],target_min_V=threshold,
                 verdict=('pass' if local>=threshold else 'fail') if threshold is not None else 'not_assessed')
    workload=dict(source_v=volts,load_a=amps,rho_ohm_m=rho,supply={k:supply[k] for k in ('net','source_pad','load_pad')},
                  return_path={k:rails[1][k] for k in ('net','source_pad','load_pad')} if rtn else None,target_min_V=threshold)
    return dict(status='ok',analysis='pcb_dc',engine='ngspice .op',source_sha256=sha,source_format=b['format'],summary=summary,
                workload=workload,segments=rows,assumptions=['DC 恒定负载、均匀矩形铜截面；只计算选定路径，不是整板电源完整性仿真。',
                '不含接触/焊盘扩展电阻、自热、交流寄生、负载动态或其他支路负载。',f'电阻率 {rho:g} Ω·m；默认值对应室温铜。',
                '未给回流时只报告正端走线压降，不以理想地冒充芯片本地地。'],netlist='\n'.join(lines)+'\n',logs=logs,raw=vals)

def compare(before,after):
    if before.get('status')!='ok' or after.get('status')!='ok' or before.get('analysis')!='pcb_dc' or after.get('analysis')!='pcb_dc':raise ValueError('需要两次已完成的 PCB DC 工况')
    if before['source_sha256']==after['source_sha256']:raise ValueError('前后比对应使用两个不同的板文件，而不是重复运行同一板')
    if before['workload']!=after['workload']:raise ValueError('源、回流焊盘、负载、电源、电阻率和本地电压条件须一致')
    sig=lambda o:{s['layer']:s['copper_um'] for s in o['segments']}
    if sig(before)!=sig(after):raise ValueError('对照的铜层厚度不一致，不能作为单独布线几何改进的证明')
    a,b=before['summary'],after['summary'];delta=a['supply_drop_v']-b['supply_drop_v']
    return dict(before_sha256=before['source_sha256'],after_sha256=after['source_sha256'],workload=before['workload'],before=a,after=b,
                supply_drop_reduction_v=delta,supply_drop_reduction_pct=100*delta/a['supply_drop_v'] if a['supply_drop_v'] else None,
                local_supply_improvement_v=b['local_supply_v']-a['local_supply_v'] if b['local_supply_v'] is not None else None)

def demo_project(pair='before'):
    from pcb_import import parse_pcb
    if pair not in ('before','after'):raise ValueError('请选择 before 或 after 演示板')
    raw=(DEMO/(pair+'.kicad_pcb')).read_bytes();graph=parse_pcb(raw);graph['source_sha256']=hashlib.sha256(raw).hexdigest()
    return graph

if __name__=='__main__':
    try:
        job=json.load(sys.stdin)
        if job.get('demo') in ('before','after'):project=demo_project(job['demo'])
        else:project=job.get('project')
        print(json.dumps(execute(job['task'],project),ensure_ascii=True,allow_nan=False))
    except (ValueError,KeyError,TypeError) as exc:
        print(json.dumps({'error':str(exc)},ensure_ascii=True))
