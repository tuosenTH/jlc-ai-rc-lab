"""Schematic and PCB pad alignment with one explicit source, one load, and an explicit return hypothesis."""
from collections import defaultdict
import math

from chip_models import positive
from pcb_trace import COPPER_RHO,microstrip
from .measurements import wave,edges,sample
from .board_link import route,length_mm
from .capture import inputs


def rf_line(stackup, length_mm, width_mm, highest_hz):
    """Microstrip pi sections. At least twenty sections per shortest wavelength."""
    from .scenario_timeline import number
    if stackup.get('kind')!='microstrip' or stackup.get('return_model')!='ideal_plane':
        raise ValueError('须明确微带结构并指定连续参考面假设')
    h = number(stackup.get('height_mm'), 'height_mm', .001, 10)
    er = number(stackup.get('er'), 'er', 1, 30)
    cu = number(stackup.get('copper_um'), 'copper_um', 1, 200)
    length = number(length_mm, 'length_mm', .001, 3000)*1e-3
    width = number(width_mm, 'width_mm', .001, 50)
    z, speed = microstrip(width, h, er)
    delay = length/speed
    n = max(4, math.ceil(20*delay*highest_hz))
    if n>256:
        raise ValueError('走线分段超出当前频率范围')
    r = COPPER_RHO*length/(width*1e-3*cu*1e-6)
    line = dict(r_ohm=r, l_H=z*delay, c_F=delay/z, impedance_ohm=z, delay_s=delay, segments=n)
    deck = []
    for j in range(n):
        deck.extend([f'Ca{j} n{j} 0 {delay/(2*z*n)}', f'Rt{j} n{j} l{j} {r/n}',
                     f'Lt{j} l{j} n{j+1} {z*delay/n}', f'Cb{j} n{j+1} 0 {delay/(2*z*n)}'])
    return line, deck, f'n{n}'


def pad_index(board):
    by_id=defaultdict(list)
    for pad in board['pads']:
        by_id[pad['ref'],str(pad['number'])].append(pad)
    return by_id


def sections(path,board):
    if not path or not path['segments']:
        raise ValueError('无法确认连续铜段，不能用空路径代替零寄生。')
    if len(path['layers'])!=1 or len(board.get('dielectrics',[]))!=1:
        raise ValueError('需要单一外层和已知双层介质。跨层路径可查看几何，需另核对过孔寄生及回流。')
    dielectric=board['dielectrics'][0]
    if len(board.get('copper',{}))!=2:
        raise ValueError('该外层近似只支持有明确铜厚的双层板。')
    result=[]
    for s in path['segments']:
        width=s['width']
        if not width or width<=0:
            raise ValueError('缺少走线宽度')
        distance=length_mm(s)*.001
        thickness=board['copper'].get(s['layer'])
        if not thickness or not 1<=thickness<=200 or distance<=0:
            raise ValueError('没有明确的铜厚或几何已退化。')
        z0,velocity=microstrip(width,dielectric['height_mm'],dielectric['er'])
        r=COPPER_RHO*distance/(width*1e-3*thickness*1e-6)
        result.append(dict(id=s.get('source_id'),layer=s['layer'],length_mm=distance*1000,width_mm=width,
                           copper_um=thickness,r_ohm=r,l_H=z0*distance/velocity,c_F=distance/(z0*velocity),
                           impedance_ohm=z0,delay_s=distance/velocity))
    return result


def channels(g,board):
    by_id=pad_index(board)
    options=[];errors=[]
    for bus in inputs(g):
        for ch in bus['channels']:
            try:
                def num(ref,net):
                    nums=[str(number) for p in g['parts'] if p['ref']==ref
                          for number,n in zip(p['pin_numbers'],p['nets']) if n==net]
                    if len(nums)!=1:
                        raise ValueError('无法唯一定位 '+ref+' 的物理引脚')
                    return ref,nums[0]
                pairs=[((ch['header'],ch['pad']),num(ch['resistor'],ch['outside'])),
                       (num(ch['resistor'],ch['network']),num(ch['cpu'],ch['network']))]
                paths=[]
                for start,end in pairs:
                    if len(by_id[start])!=1 or len(by_id[end])!=1:
                        raise ValueError('物理焊盘未能一一对应。')
                    net=by_id[start][0]['net']
                    if not net or net!=by_id[end][0]['net']:
                        raise ValueError('PCB 两端网络不一致。')
                    path=route(board,net,start,end)
                    if not path:
                        raise ValueError('未验证铜线的端点连通性。')
                    if any(s['net']==net and s not in path['segments'] for s in board['segments']):
                        raise ValueError('该路径还有分支或闭环，需多端口求解。')
                    path['rlc']=sections(path,board)
                    paths.append(path)
                extras=[]
                for pad in board['pads']:
                    if pad['net'] not in {x['net'] for x in paths} or (pad['ref'],pad['number']) in {k for pair in pairs for k in pair}:
                        continue
                    extras.append(dict(ref=pad['ref'],pad=pad['number'],point=pad['at'],net=pad['net']))
                options.append(dict(id='PCB'+str(len(options)+1),channel=ch,paths=paths,additional_pads=extras,
                    dielectric=board['dielectrics'][0],return_plane='理想连续参考面，未验证实际覆铜和跨分割回流。'))
            except ValueError as e:
                errors.append(dict(net=ch['network'],reason=str(e)))
    return options,errors


def interconnect(selected,settings):
    source=positive(settings.get('source_ohm',50),.05,10000)
    cap=positive(settings.get('c_pF',10),.1,1000)
    branch=positive(settings.get('pad_pF',2),0,1000)
    tr=positive(settings.get('rise_ns',2),.1,1000)*1e-9
    if settings.get('return_model')!='ideal_plane':
        raise ValueError('需要明确选择理想参考面作为试算条件。未证明真实 PCB 回流连续。')
    if len(selected['paths'])!=2:
        raise ValueError('输入路径与串阻后路径必须同时存在。')
    channel=selected['channel']
    totals={k:sum(d[k] for item in selected['paths'] for d in item['rlc'])
            for k in ('length_mm','r_ohm','c_F','l_H','delay_s')}
    if len(selected['additional_pads'])>8:
        raise ValueError('需要明确多个分支负载，暂不压缩此路径。')
    # All parasitic branches are placed only in the routed variants.
    end=max(25e-9,10*tr,20*(source+channel['series'])*(cap+branch*len(selected['additional_pads']))*1e-12)
    step=min(tr/55,end/1700)
    if end/step>110000:
        raise ValueError('信号边沿与负载时间常数悬殊，请调整激励。')
    cases=[]
    for scale,title in [(0,'理想线'),(1,'按实际铜段估算'),(1e-4,'零寄生趋近')]:
        deck=[f'Vstep src 0 PWL(0 0 {tr} 0 {2*tr} 3.3 {end} 3.3)',
              f'Rsrc src terminal {source}']
        previous='terminal'
        placed=set()
        for j,path in enumerate(selected['paths']):
            if j:
                previous='after_series'
            remaining=[(i,x) for i,x in enumerate(selected['additional_pads']) if x['net']==path['net']]
            for i,(s,d) in enumerate(zip(path['segments'],path['rlc'])):
                if scale:
                    tag=f'{j}a{i}'
                    nxt='n'+tag
                    deck.extend([f"R{tag} {previous} r{tag} {d['r_ohm']*scale:.14g}",
                                 f"L{tag} r{tag} {nxt} {d['l_H']*scale:.14g}",
                                 f"C{tag}p {previous} 0 {d['c_F']*scale/2:.14g}",f"C{tag}n {nxt} 0 {d['c_F']*scale/2:.14g}"])
                else:
                    nxt=previous
                for index,pad in remaining:
                    if index in placed:
                        continue
                    point=pad['point']
                    dist=min(math.dist(point,s[k]) for k in ('start','end'))
                    if dist<1e-4:
                        if branch:
                            deck.append(f'Cextra{index} {nxt} 0 {branch}p')
                        placed.add(index)
                previous=nxt
            if not j:
                deck.append(f"Rseries {previous} after_series {channel['series']}")
        if len(placed)!=len(selected['additional_pads']):
            raise ValueError('有未定位的额外负载焊盘，停止寄生对照。')
        deck.extend([f'Creceiver {previous} 0 {cap}p',f'Rreceiver {previous} 0 1meg'])
        case=wave(deck,{'src':'drive_V',previous:'receive_V','vstep#branch':'drive_A'},end,step,
                  name=title,extra=['.options method=gear reltol=0.00005'])
        rows=case['waveform']['rows']
        def at(level):
            found=edges(rows,2,3.3*level)
            if not found:
                raise ValueError('未跨过指定阈值，停止计算边沿。')
            return found[0][0]
        case['metrics'].update(peak_V=max(r[2] for r in rows),last_V=rows[-1][2],rise_s=at(.9)-at(.1),
                               delay_s=at(.5)-1.5*tr,scale=scale,extra_nodes=len(placed))
        cases.append(case)
    a,b,z=cases
    def diff(p,q):
        rows=q['waveform']['rows']
        return max(abs(r[2]-sample(rows,r[0],2)) for r in p['waveform']['rows'] if rows[0][0]<=r[0]<=rows[-1][0])
    error=diff(a,z)
    delta=diff(a,b)
    ok=error<.001 and error<=max(delta,.0001)
    lead=(b['metrics']['delay_s']-a['metrics']['delay_s'])*1e12
    return dict(title=channel['network']+' · 原理图与布线版',status='measured' if ok else 'blocked',
                task=selected,conditions=settings,cases=cases,totals=totals,delta_V=delta,limit_error_V=error,
                checks=[dict(id='T09',name='零寄生极限',status='pass' if ok else 'blocked',
                             detail=f"寄生缩至 0.01% 后与理想线的最大时域偏差 {error:.4g} V。",cases=[0,1,2])],
                diagnosis=f"总线长 {totals['length_mm']:.4g} mm，铜阻估算 {totals['r_ohm']*1000:.5g} mΩ。"
                    f"接收端 50% 阈值到达时间相差 {lead:.4g} ps。",
                scope=[selected['return_plane'],'本对照用相同外部源、原串阻、指定接收电容和额外焊盘电容。保护器件只计假设电容。',
                       '按薄导体微带线近似分段，并用 π 型 RLC 代替原理想线。没有计算相邻耦合、频变损耗或整板电磁场。'])
