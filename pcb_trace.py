"""A point-to-point outer trace and a matched ideal-link transient reference."""
from collections import defaultdict
import math
import re

from pcb_path import _number, _pad_name, _physical_checks, _rail

COPPER_RHO = 1.72e-8   # ohm m at room temperature
LIGHT_SPEED = 299792458.0


def routes(board):
    """List two-pad nets. Full copper continuity checks follow selection."""
    pads = defaultdict(list)
    for pad in board['pads']:
        if pad['net']:
            pads[pad['net']].append(pad)
    nets = {seg['net'] for seg in board['segments']}
    return [{'net':net, 'pads':[_pad_name(p) for p in pair]}
            for net,pair in sorted(pads.items()) if len(pair)==2 and net in nets
            and all(p['technology']=='smd' and p['ref'] and p['number'] for p in pair)]


def match_rc(graph, board):
    """Map one two-terminal R/C node using original pin numbers and named nets."""
    from pin_comparison import compare_pins
    from circuit import magnitude
    if graph.get('issues') or graph.get('pcb'):
        raise ValueError('请先核对原理图错误和模型')
    active=[p for p in graph['parts'] if p['kind']!='TERMINAL']
    if sorted(p['kind'] for p in active)!=['C','R']:
        raise ValueError('自动带入参数限单电阻、单电容的低通或总线上拉电路')
    capacitor,resistor=sorted(active,key=lambda p:p['kind'])
    common=set(resistor['nets']) & set(capacitor['nets'])
    if len(common)!=1 or any(len(set(p['nets']))!=2 for p in active):
        raise ValueError('无法确定唯一的电阻与电容公共网络')
    net=next(iter(common))
    ground=next(n for n in capacitor['nets'] if n!=net)
    if ground.upper() not in ('GND','0','VSS','AGND','DGND','PGND'):
        raise ValueError('电容另一端没有可核对的参考地')
    report=compare_pins(graph,board)
    relevant=[r for r in report['rows'] if r['ref'] in (capacitor['ref'],resistor['ref'])]
    if len(relevant)!=4 or any(r['status']!='一致' for r in relevant):
        raise ValueError('原理图与 PCB 的四个 R/C 引脚网络未完全对应，请先核对位号、脚号和网络')
    def pad(part):
        row=next(r for r in relevant if r['part']==part['id'] and r['schematic']==net)
        return f"{row['ref']}.{row['pin']}"
    source,load=pad(resistor),pad(capacitor)
    if not any(route['net']==net and set(route['pads'])=={source,load} for route in routes(board)):
        raise ValueError('匹配到的 R/C 网络缺少双端贴片走线')
    return dict(net=net,source=source,load=load,ground=ground,pins=relevant,
                resistance_ohm=magnitude(resistor['value'],'R'),
                load_pf=magnitude(capacitor['value'],'C')*1e12,
                schematic_sha256=graph.get('simulation_sha256') or graph.get('source_sha256'))


def microstrip(width_mm, height_mm, er):
    """Hammerstad-Jensen quasi-static, thin-strip approximation (Qucs eq. 11.4–6, 11.15–17)."""
    u = width_mm/height_mm
    if not .1 <= u <= 10:
        raise ValueError('线宽与介质高度比须在 0.1 至 10 之间')
    a = 1 + math.log((u**4+(u/52)**2)/(u**4+.432))/49 + math.log1p((u/18.1)**3)/18.7
    b = .564*((er-.9)/(er+3))**.053
    effective = (er+1)/2 + (er-1)/2*(1+10/u)**(-a*b)
    f = 6+(2*math.pi-6)*math.exp(-(30.666/u)**.7528)
    z0 = 376.730313/(2*math.pi*math.sqrt(effective))*math.log(f/u+math.sqrt(1+(2/u)**2))
    return z0, LIGHT_SPEED/math.sqrt(effective)


def ordered_path(rail):
    edges = defaultdict(list)
    for segment in rail['rows']:
        edges[segment['_u']].append(segment)
        edges[segment['_v']].append(segment)
    if any(len(items)!=(1 if point in (rail['src'],rail['dst']) else 2)
           for point,items in edges.items()):
        raise ValueError('检测到分支、回路或悬空铜段，请选单路径双端网络')
    node = rail['src']
    previous = None
    ordered = []
    while node != rail['dst']:
        segment = next(item for item in edges[node] if item is not previous)
        reverse = node==segment['_v']
        node = segment['_u'] if reverse else segment['_v']
        row = {k:v for k,v in segment.items() if not k.startswith('_')}
        if reverse:
            row['start'],row['end']=row['end'],row['start']
        ordered.append(row)
        previous = segment
    if len(ordered)!=len(rail['rows']):
        raise ValueError('存在未计入的铜段')
    return ordered


def extract(project, request):
    board=project['pcb']
    if not board.get('dc_geometry_audited') or board.get('dc_unmodeled') or board.get('not_shown') or board.get('zones'):
        raise ValueError('存在覆铜、异形铜或未还原的几何，无法用单根微带线模型核对')
    if request.get('reference_plane') is not True:
        raise ValueError('请确认本次按连续参考面假设估算')
    net=request.get('net')
    if not isinstance(net,str) or not net or sum(p['net']==net for p in board['pads'])!=2:
        raise ValueError('请选有且仅有两个焊盘的网络')
    height=_number(request.get('height_mm'),'走线至参考面距离 mm',.025,5)
    er=_number(request.get('er'),'相对介电常数',1.1,15)
    layers={s['layer'] for s in board['segments'] if s['net']==net}
    if len(layers)!=1 or not layers<={'F.Cu','B.Cu'}:
        raise ValueError('此模型限已布通的单一外层走线')
    layer=next(iter(layers))
    copper=request.get('copper_um')
    origin='manual'
    if copper is None:
        copper=board.get('dc_stackup_um',{}).get(layer)
        origin='board'
    thickness=_number(copper,'铜厚 µm',1,200)
    if not re.fullmatch('[a-f0-9]{64}',project.get('source_sha256','')):
        raise ValueError('缺少 PCB 来源，请重新导入')
    rail=_rail(board,request,'signal',project['source_sha256'],{layer:thickness},{layer:origin},COPPER_RHO)
    if len(rail['rows'])>100:
        raise ValueError('当前局部模型最多包含 100 个原始铜段')
    _physical_checks(board,board['segments'],rail['ind'],{net})
    segments=ordered_path(rail)
    for s in segments:
        z0,velocity=microstrip(s['width_mm'],height,er)
        delay=s['length_mm']*.001/velocity
        s.update(z0_ohm=z0,delay_s=delay,inductance_H=z0*delay,capacitance_F=delay/z0)
    total={key:sum(s[key] for s in segments) for key in
           ('length_mm','resistance_ohm','inductance_H','capacitance_F','delay_s')}
    return segments,total


def rise(times, voltages, supply):
    def crossing(level):
        for i in range(1,len(times)):
            lo,hi=voltages[i-1],voltages[i]
            if lo < level <= hi:
                return times[i-1]+(level-lo)/(hi-lo)*(times[i]-times[i-1])
        raise ValueError('波形没有跨过测量阈值')
    t30,t70=crossing(.3*supply),crossing(.7*supply)
    return dict(t30_ns=t30*1e9,t70_ns=t70*1e9,rise_ns=(t70-t30)*1e9,
                peak_V=max(voltages),overshoot_pct=max(0,100*(max(voltages)/supply-1)))


def execute(project,request):
    from solver import solve_deck
    if not isinstance(request,dict):
        raise ValueError('缺少走线测试工况')
    segments,total=extract(project,request)
    source=_number(request.get('resistance_ohm'),'驱动或上拉电阻 Ω',1,1e6)
    load=_number(request.get('load_pf'),'接收端电容 pF',.1,1e6)*1e-12
    voltage=_number(request.get('voltage'),'电压 V',.1,48)
    edge=_number(request.get('edge_ns'),'激励上升时间 ns',.1,100000)*1e-9
    delay=total['delay_s']
    time_constant=source*(load+total['capacitance_F'])
    stop=max(12*delay,8*time_constant,3*edge,10e-9)
    step=stop/1800
    sections=[max(1,math.ceil(s['delay_s']*8/edge)) for s in segments]
    if sum(sections)>160:
        raise ValueError('该边沿过快或走线过长，超出当前分段模型范围')
    deck=['RC Lab microstrip comparison','.options method=gear maxord=2 reltol=1e-5',
          f'Vdrive src 0 PWL(0 0 {edge:.15g} {voltage:.15g})',
          f'Rideal src ideal {source:.15g}',f'Cideal ideal 0 {load:.15g}',
          f'Rdrive src x0 {source:.15g}']
    n=0
    for s,count in zip(segments,sections):
        s['sections']=count
        for _ in range(count):
            c=s['capacitance_F']/(2*count)
            deck.extend([f'Ca{n} x{n} 0 {c:.15g}',f'R{n} x{n} l{n} {s["resistance_ohm"]/count:.15g}',
                         f'L{n} l{n} x{n+1} {s["inductance_H"]/count:.15g}',f'Cb{n} x{n+1} 0 {c:.15g}'])
            n+=1
    deck.extend([f'Cload x{n} 0 {load:.15g}',f'.save v(src) v(ideal) v(x{n})',
                 f'.tran {step:.15g} {stop:.15g} 0 {step:.15g}', '.end'])
    vectors,log=solve_deck(deck,['time','src','ideal',f'x{n}'])
    t,vin,ideal,actual=([z.real for z in vectors[k]] for k in ('time','src','ideal',f'x{n}'))
    if len(t)<4 or not len(t)==len(vin)==len(ideal)==len(actual) or t[-1]<stop*.999:
        raise ValueError('求解器未完成整个时间窗')
    if not all(math.isfinite(x) for values in (t,vin,ideal,actual) for x in values):
        raise ValueError('波形存在无效数值')
    baseline=rise(t,ideal,voltage)
    routed=rise(t,actual,voltage)
    limit=request.get('limit_ns')
    if limit is not None:
        limit=_number(limit,'上升时间上限 ns',.01,1e9)
        for stats in (baseline,routed):
            stats['within_limit']=stats['rise_ns']<=limit
    return dict(analysis='pcb_trace',source_sha256=project['source_sha256'],settings=request,
                schematic=project.get('matched_rc'),
                engine='ngspice',segments=segments,total=total,ideal=baseline,routed=routed,
                delta_ns=routed['rise_ns']-baseline['rise_ns'],netlist='\n'.join(deck),log=log,
                columns=['time_s','source_V','ideal_V','routed_V'],
                samples=list(zip(t,vin,ideal,actual)),
                assumptions=['单路径外层微带，假定参考面连续，介质参数由工况提供。',
                             '直流铜电阻率 1.72e-8 Ω·m。薄带准静态模型估算电感和电容，忽略邻线耦合、损耗频变、封装和焊盘寄生。',
                             '同一线性边沿经相同串联电阻驱动电容负载，取第一次上行跨越 30% 和 70% 的间隔。'])
