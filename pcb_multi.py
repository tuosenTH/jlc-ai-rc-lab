"""Multi-receiver signal transients and explicitly contacted native copper sheets."""
from collections import Counter
from pathlib import Path
import hashlib
import math

from pcb_whole_geometry import extract, finite
from pcb_trace import microstrip, rise
from pcb_import import parse_pcb
from dynamic_models import solve_case

BASE=Path(__file__).resolve().parent/'verification'/'contest-pcb'
SIGNAL=dict(net='SDA',source='R1.2',loads_pf={'CBUS.2':100,'C2.2':100},
            voltage=3.3,edge_ns=2,source_ohm=33,reference_height_mm=.22,er=4.2,
            board_thickness_mm=1.6,plating_um=20,via_nH=1.1,via_pF=.35,
            ideal_reference=True)
SHEET=dict(net='VCC',layer='F.Cu',id='plane1',pitch_mm=.5,source_V=3.3,
           ports=[dict(name='IN',edge_mm=[[20,35],[20,45]]),
                  dict(name='OUT1',edge_mm=[[40,35],[40,39]],load_A=.5),
                  dict(name='OUT2',edge_mm=[[40,41],[40,45]],load_A=.25)])


def example(name):
    data=(BASE/(name+'.epcb2')).read_bytes()
    return parse_pcb(data)|dict(source_sha256=hashlib.sha256(data).hexdigest())


def signal(graph,t):
    if set(t)-set(SIGNAL)-{'copper_um'} or t.get('ideal_reference') is not True:
        raise ValueError('请确认理想参考面，并仅填写已列出的工况字段')
    opts={k:t[k] for k in ('board_thickness_mm','plating_um','copper_um') if k in t}
    geo=extract(graph,opts)
    if geo['status']!='ready':
        raise ValueError('铜几何无法完整还原，停止瞬态仿真。'+str(geo['issues'][:2]))
    net=t['net']
    edges=[e.copy() for e in geo['edges'] if e['net']==net]
    nodes={n['id'] for n in geo['nodes'] if n['net']==net}
    pads={k:n for k,n in geo['pads'].items() if n in nodes}
    loads=t['loads_pf']
    if not isinstance(loads,dict) or not 1<=len(loads)<=8 or t['source'] in loads or set(pads)!={t['source'],*loads}:
        raise ValueError('须指定所选网络的一个源端焊盘和所有接收焊盘（1 至 8 个）')
    if not edges or len(edges)>240 or len(set(pads.values()))!=len(pads):
        raise ValueError('网络为空、重合端口或支路数超过 240')
    if len(geo['coverage']['copper_layers'])!=2:
        raise ValueError('本模型仅支持双层板的外层走线与通孔')
    cap={p:finite(c,'load pF',.1,1e4)*1e-12 for p,c in loads.items()}
    voltage=finite(t['voltage'],'V',.1,30)
    edge=finite(t['edge_ns'],'edge ns',.1,500)*1e-9
    source=finite(t['source_ohm'],'driver ohm',1,1e4)
    height=finite(t['reference_height_mm'],'reference mm',.01,5)
    er=finite(t['er'],'er',1,15)
    degree=Counter()
    total=0
    deck=[f'Vsrc in 0 PWL(0 0 {edge:.15g} {voltage:.15g})',f'Rs in {pads[t["source"]]} {source}',
          f'Ri in ideal {source}',f'Ci ideal 0 {sum(cap.values()):.15g}']
    for e in edges:
        a,b=e['a'],e['b']
        degree.update([a,b])
        if e['kind']=='trace':
            z,v=microstrip(e['width_mm'],height,er)
            delay=e['length_mm']*.001/v
            inductance,capacity=z*delay,delay/z
        elif e['kind'] in ('via','pth'):
            inductance=finite(t['via_nH'],'via nH',.001,100)*1e-9
            capacity=finite(t['via_pF'],'via pF',.001,100)*1e-12
            delay=math.sqrt(inductance*capacity)
        else:
            raise ValueError('未覆盖的互连类型')
        sections=max(1,math.ceil(8*delay/edge))
        if total+sections>480:
            raise ValueError('走线过长或边沿过快，需要超过 480 个分段')
        e.update(inductance_H=inductance,capacitance_F=capacity,sections=sections)
        for j in range(sections):
            total+=1
            end=b if j==sections-1 else f'x{total}'
            half=capacity/(2*sections)
            deck.extend([f'Ca{total} {a} 0 {half:.15g}',f'R{total} {a} y{total} {e["r_ohm"]/sections:.15g}',
                         f'L{total} y{total} {end} {inductance/sections:.15g}',f'Cb{total} {end} 0 {half:.15g}'])
            a=end
    for i,(pad,c) in enumerate(cap.items()):
        deck.append(f'Cl{i} {pads[pad]} 0 {c:.15g}')
    csum=sum(e['capacitance_F'] for e in edges)
    lsum=sum(e['inductance_H'] for e in edges)
    stop=max(6*edge,12*source*(sum(cap.values())+csum),12*math.sqrt(lsum*(sum(cap.values())+csum)))
    step=min(stop/1500,edge/16)
    if stop/step>30000:raise ValueError('所给边沿与时间常数相差过大，请缩小仿真范围')
    names={'ideal':'ideal_V',**{pads[p]:p+'_V' for p in loads}}
    raw=solve_case('分支网络',deck,names,stop,step)
    rows=raw['waveform']['rows']
    cases=[]
    for col,label in enumerate(names.values(),1):
        metrics=rise([r[0] for r in rows],[r[col] for r in rows],voltage)
        cases.append(raw|dict(name='理想同总负载' if col==1 else label[:-2],metrics=metrics,
                waveform=dict(columns=['time_s',label],rows=[[r[0],r[col]] for r in rows])))
    branch=sum(d>=3 for d in degree.values())
    vias=sum(e['kind']!='trace' for e in edges)
    summary='，'.join(f"{a['name']} 上升时间 {a['metrics']['rise_ns']:.4g} ns" for a in cases)
    return dict(kind='multidrop',title='分支与过孔 · '+net,status='measured',changes=[],cases=cases,
        task=dict(input=t,edges=edges,pads=pads,branches=branch,barrels=vias,total_C_pF=csum*1e12,total_L_nH=lsum*1e9,
                  xy={n['id']:[n['x_mm'],n['y_mm']] for n in geo['nodes'] if n['net']==net}),
        diagnosis=f'{branch} 个分支点，{vias} 个孔壁，{total} 个 RLC 分段。'+summary+'。',
        scope=['仅仿真指定信号网络，接收端为所填等效电容。直流电阻按铜截面计算，参考高度和介电常数由工况指定。',
               '双层走线使用理想参考面近似，每孔 L、C 为输入假设。未提取真实回流、互感、串扰及趋肤效应。'])


def plane(graph,t):
    from pcb_plane_mesh import solve_multiport
    from solver import solve_deck
    if set(t)-set(SHEET)-{'copper_um'}:raise ValueError('存在未识别的覆铜参数')
    b=graph['pcb']
    fills=[s for s in b.get('sheet_fills',[]) if all(s[k]==t[k] for k in ('id','net','layer'))]
    if len(fills)!=1:
        raise ValueError('需要唯一、已填充、单轮廓的嘉立创 POURED 对象，不能仅使用铺铜边框')
    fill=fills[0]
    thickness=finite(t.get('copper_um',b.get('dc_stackup_um',{}).get(t['layer'])),'copper um',1,500)
    supply=finite(t['source_V'],'voltage',.01,100)
    ports=t['ports']
    if not isinstance(ports,list) or not 2<=len(ports)<=8:raise ValueError('请指定 2 至 8 个边缘端口')
    for i,p in enumerate(ports):
        if set(p)!=({'name','edge_mm','load_A'} if i else {'name','edge_mm'}):
            raise ValueError('首个端口为电源，其余端口须填写负载电流')
    spec=dict(geometry_kind='actual_filled_copper',thermal_geometry='none_confirmed',layer=t['layer'],net=t['net'],
        outer_mm=fill['outer_mm'],holes_mm=[],contacts=[dict(name=p['name'],edge_mm=p['edge_mm']) for p in ports],
        copper_thickness_um=thickness,resistivity_ohm_m=1.724e-8,pitch_mm=t['pitch_mm'],relative_tolerance=.03)
    try:
        mesh=solve_multiport(spec)
    except ImportError as exc:
        raise ValueError('覆铜网格需要 NumPy 和 SciPy，请安装后重试。') from exc
    y=mesh['admittance_S']
    if any(abs(sum(row))>1e-7*max(row) for row in y):raise ValueError('端口导纳不守恒')
    deck=['RC Lab poured sheet DC',f'Vfeed p0 0 {supply}']
    loads=[]
    for i,row in enumerate(y):
        for j in range(i):
            if row[j]>1e-8:raise ValueError('覆铜导纳无法化为无源电阻网络')
            if row[j]<0:deck.append(f'R{i}_{j} p{i} p{j} {-1/row[j]:.15g}')
        if i:
            loads.append(finite(ports[i]['load_A'],'load A',1e-6,100))
            deck.append(f'I{i} p{i} 0 {loads[-1]}')
    deck.extend(['.op','.end'])
    nodes=[f'p{i}' for i in range(len(y))]
    raw,log=solve_deck(deck,nodes+['vfeed#branch'])
    volts=[raw[n][-1].real for n in nodes]
    err=abs(raw['vfeed#branch'][-1].real+sum(loads))
    if min(volts)<0:
        raise ValueError('恒流负载使端口电压为负，请核对负载和供电')
    if not all(map(math.isfinite,volts+[err])) or err>max(1e-8,1e-6*sum(loads)):
        raise ValueError('电流守恒复核失败')
    cases=[]
    for i,p in enumerate(ports[1:],1):
        cases.append(dict(name=p['name'],metrics=dict(local_supply_v=volts[i],supply_drop_v=supply-volts[i],
                load_A=loads[i-1]),netlist='\n'.join(deck)+'\n',log=log))
    text='，'.join(f"{a['name']} 压降 {a['metrics']['supply_drop_v']*1000:.5g} mV" for a in cases)
    return dict(kind='plane',title='多端口覆铜直流 · '+t['net'],status='measured',changes=[],cases=cases,
        diagnosis=text+f"。三档网格的最大相对变化 {max(mesh['relative_mesh_changes_inf_norm']):.3%}。",
        task=dict(input=t,sheet=spec,mesh=mesh,current_error_A=err),
        scope=['按指定 POURED 填充轮廓和边缘接触段单独计算。其余边界绝缘，参考地理想。',
               '未自动绑定焊盘、过孔或其他铜区，不能作为整板直流或高频回流结论。'])
