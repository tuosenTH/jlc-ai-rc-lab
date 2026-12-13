"""Pin- and topology-based module descriptions. Net names provide hints only."""
from collections import defaultdict
import math
import re

from chip_sections import rail
from chip_models import positive
from circuit import magnitude
from .inventory import norm,infer
from .templates import compile_model,measure
from .measurements import wave,edges


def links(g):
    nets=defaultdict(list)
    for p in g['parts']:
        for net in set(p['nets']):
            nets[net].append(p)
    return nets


def trace_ports(g):
    """Classify structural motifs independent of project title or exact reference."""
    nets=links(g)
    found=[]
    quarantine=set(g.get('quarantine',{}).get('nets',[]))
    def other(p,n):
        return next(x for x in p['nets'] if x!=n)
    def two(n,k):
        return [x for x in nets[n] if x['kind']==k and not x.get('unresolved') and len(set(x['nets']))==len(x['nets'])==2]
    def add(motif,title,parts,inputs,outputs,ground,purpose,theory,unknown,**extra):
        used=list(dict.fromkeys(v for v in (inputs+outputs+[ground]) if v))
        touched=set(used)&quarantine
        ids=list(dict.fromkeys(p['id'] for p in parts))
        task=extra.pop('task',None)
        if touched:
            unknown=[*unknown,'这些网络有未确认铜线或导线，禁止自动试算。']
        found.append(dict(id='NET'+str(len(found)+1),motif=motif,title=title,refs=list(dict.fromkeys(p['ref'] for p in parts)),
               ids=ids,inputs=inputs,outputs=outputs,reference=ground,purpose=purpose,theory=theory,
               unknown=unknown,level='topology',task=None if touched else task,**extra))
    seen=set()
    for p in g['parts']:
        pins={norm(label):n for label,n in zip(p.get('pin_roles',[]),p['nets'])}
        model=infer(p)
        ground=next((pins[k] for k in ('GND','VSS','VN','DGND','AGND','GND/VSS') if k in pins),None)
        vcc=next((pins[k] for k in ('VP','VCC','VDD','VCC3V3','3V3','VDDIO','V5') if k in pins),None)
        if len(p['nets'])==2 and len(set(p['nets']))==2 and (
                model=='LED' or re.match('LED',p['ref'],re.I)):
            pos=pins.get('A') or pins.get('+')
            neg=pins.get('K') or pins.get('C') or pins.get('-')
            if pos and neg:
                for side,anchor in ((pos,neg),(neg,pos)):
                    if rail(side) is not None or len(nets[side])!=2:
                        continue
                    feed=two(side,'R')
                    if len(feed)!=1:
                        continue
                    resistor=feed[0]
                    drive=other(resistor,side)
                    if drive==anchor:
                        continue
                    r=magnitude(resistor['value'],'R')
                    src=drive if side==pos else anchor
                    dst=anchor if side==pos else drive
                    add('indicator','LED 指示与限流',[p,resistor],[src],[side],dst,
                        '正向通路由电源或控制端经限流电阻与发光二极管返回另一端。',
                        f"导通时 I ≈ (V源 − Vf) / {r:g} Ω。低于正向门限时不能按线性式外推。",
                        ['驱动电流上限、实际正向曲线、亮度及反向耐压需另核对。'],
                        resistance=r,led=p['id'],resistor=resistor['id'],task='led',positive=pos,negative=neg)
                    break
        for role,node in pins.items():
            if role not in ('NRST','RST','RESET','RESET#','/RESET','NRESET','RSTN','RESET_N','RESETB'):
                continue
            resistors=two(node,'R')
            caps=[q for q in two(node,'C') if rail(other(q,node))==0]
            if len(resistors)!=1 or not caps:
                continue
            resistor=resistors[0]
            source=other(resistor,node)
            ref=other(caps[0],node)
            if not rail(source) or rail(source)<=0 or any(other(q,node)!=ref for q in caps):
                continue
            r=magnitude(resistor['value'],'R');c=sum(magnitude(v['value'],'C') for v in caps)
            add('reset','复位上拉与启动延时',[p,resistor,*caps],[source],[node],ref,
                '电阻从电源为复位脚上拉，电容在上电时延缓电平变化。输入阈值决定实际释放时刻。',
                f'空载一阶 τ = {r*c:.5g} s。门槛由试验条件给定，不推断芯片内部延时。',
                ['芯片内部上下拉、上电斜率和实际复位门限待核对。'],task='reset',
                resistance=r,capacitance=c,supply_V=rail(source),pin=role)
        if {'CAP+','CAP-','VOUT'}<=pins.keys() and ground and vcc:
            flying=[x for x in two(pins['CAP+'],'C') if pins['CAP-'] in x['nets']]
            if len(flying)==1:
                cap=flying[0]
                diodes=[x for x in nets[pins['VOUT']] if infer(x)=='D' and len(x['nets'])==2]
                outputs=[pins['VOUT']]+[other(d,pins['VOUT']) for d in diodes if len(set(d['nets']))==2]
                add('pump','反相电荷泵与后级整流',[p,cap,*diodes],[vcc],outputs,ground,
                    '飞跨电容在两个相位转移电荷，反相输出经后级二极管连接负电源支路。',
                    '理想空载反相幅值接近输入，实际取决于频率、开关电阻、电容和二极管压降。',
                    ['振荡频率、开关导通电阻、供电负载和实物启动行为待确认。'])
        if {'VIN','VOUT'}<=pins.keys() and ground:
            source=pins['VIN'];output=pins['VOUT']
            enable=next((pins[k] for k in ('CE','EN','ENABLE') if k in pins),None)
            taps=[x for x in two(output,'C') if ground in x['nets']]
            downstream=[v for v in nets[output] if v['id']!=p['id'] and v not in taps]
            cap=sum(magnitude(v['value'],'C') for v in taps)
            add('supply','稳压与供电分配',[p,*taps],[source]+([enable] if enable else []),[output],ground,
                '输入电源经稳压器送到下游。输出旁路电容为负载突变提供局部电荷。',
                f"输出端直接对地的标称电容合计 {cap*1e6:g} μF。可见下游连接 {len(downstream)} 个实例。",
                ['检查使能、掉压、启动、反灌及输出电容允许范围。'],load_refs=[v['ref'] for v in downstream[:50]])
        if {'CHRG','BAT','PROG'}<=pins.keys() and vcc:
            feed=two(pins['PROG'],'R')
            add('charger','电池充电与状态指示',[p,*feed],[vcc,pins['PROG']],[pins['BAT'],pins['CHRG']],ground,
               '输入向电池支路供电，编程端通过电阻设置工作条件，状态端连接外部指示。',
               '充电设定值必须按具体型号的编程电流关系计算。',['尚未验证温度、充电曲线或终止状态。'])
        if {'D','G','S'}<=pins.keys():
            for q in nets[pins['S']]:
                if q is p:
                    continue
                qpins=dict(zip(map(norm,q['pin_roles']),q['nets']))
                key=tuple(sorted((p['id'],q['id'])))
                if key in seen or not {'D','G','S'}<=qpins.keys() or qpins['S']!=pins['S'] or qpins['G']!=pins['G'] or qpins['D']==pins['D']:
                    continue
                if len(set(pins[k] for k in ('D','G','S')))!=3:
                    continue
                seen.add(key)
                add('back_to_back','共源背靠背 MOS 开关',[p,q],[pins['D'],pins['G']],[qpins['D']],pins['S'],
                   '共源、共栅，两侧漏极分别接两条电源网络。关断时需核对两个方向的回流。',
                   '导通压降约为 I × (R1 + R2)。',['当前开关模型只估算双向导通和截止，未验证驱动、栅极瞬态、SOA 或热。'],task='isolation')
        if ({'SDA','SCL'}<=pins.keys() or {'CDATA','CCLK'}<=pins.keys()) and not {'CS','DC'}<=pins.keys() and pins.get('SDA',pins.get('CDATA'))!=pins.get('SCL',pins.get('CCLK')):
            sda=pins.get('SDA',pins.get('CDATA'));scl=pins.get('SCL',pins.get('CCLK'))
            key=('bus',sda,scl)
            if key in seen:
                continue
            seen.add(key);pulls={};near={};pull_parts=[]
            for n in (sda,scl):
                loads=two(n,'R')
                items=[]
                for v in loads:
                    railnet=other(v,n)
                    is_supply=rail(railnet)
                    power_pin=any(any(near_net==railnet and norm(role) in ('VOUT','VDD','VCC','VP')
                                    for role,near_net in zip(z.get('pin_roles',[]),z['nets'])) for z in nets[railnet])
                    if (is_supply is not None and is_supply>0) or power_pin:
                        items.append(dict(id=v['id'],ref=v['ref'],net=railnet,ohm=magnitude(v['value'],'R')))
                        pull_parts.append(v)
                pulls[n]=items
                near[n]=[v['ref'] for v in nets[n] if v not in loads]
            nodes=[v for v in nets[sda] if scl in v['nets'] and v['kind'] not in ('R','C')]
            desc=[]
            for n in (sda,scl):
                rs=pulls[n]
                if rs:
                    req=1/sum(1/item['ohm'] for item in rs)
                    desc.append(n.split(':')[-1]+f' 可见上拉等效 {req:g} Ω')
                else:
                    desc.append(n.split(':')[-1]+' 未定位外部上拉')
            complete=all(pulls[n] and len({q['net'] for q in pulls[n]})==1 for n in (sda,scl))
            add('i2c','两线控制与上拉',[*nodes,*pull_parts],[scl],[sda],ground,
                '时钟和数据共用开漏总线。释放后由上拉电阻和总电容决定上升时间。',
                '。'.join(desc)+'。',['需确认上拉电源、内部上拉、端口方向、总线电容、地址及应答。'],
                pulls=pulls,participants=near,task='bus' if complete else None)
        if ({'DI/IO0','DO/IO1','CLK'}<=pins.keys() or {'DI','DO','CLK'}<=pins.keys()) and any(k in pins for k in ('/CS','#CS','CS')):
            add('memory','串行存储器接口',[p],[pins['CLK'],pins.get('/CS') or pins.get('#CS') or pins.get('CS')],
                [v for k,v in pins.items() if k in ('DI/IO0','DO/IO1','DI','DO','IO2','IO3')],ground,
                '片选和时钟控制读写，数据线在不同命令下改变方向。','存储器读写速度取决于器件、指令、供电与模式。',
                ['缺少接口模式、启动内容、时序和存储器响应。'])
        if {'OUTP','OUTN','DSDIN','SCLK/DMIC_SCL'}<=pins.keys():
            add('codec','音频编解码与数字输入',[p],[pins['DSDIN'],pins['SCLK/DMIC_SCL'],pins.get('LRCK','')],
                 [pins['OUTP'],pins['OUTN']],ground,'将数字音频按时钟和寄存器配置转换为差分模拟信号。',
                 '输出幅度需要已知数字满量程、电源、电平和音量。',['需核对 I²S、MCLK、音量、静音与上电时序。'])
        if {'L_OUT','R_OUT','FM'}<=pins.keys():
            add('radio','调频接收与音频输出',[p],[pins['FM']],[pins['L_OUT'],pins['R_OUT']],ground,
                 '天线信号进入调频模块，音频输出接后续模拟链路。','左右通道应根据实际单声道接法核对。',
                 ['未接天线模型、广播信号和寄存器编程。不能推断灵敏度。'])
        if ('RES' in pins or 'RESET' in pins) and 'CS' in pins and set(pins)&{'SCL','SCK','CLK'} and set(pins)&{'SDA','MOSI','DIN'}:
            add('display','显示控制接口',[p],[n for k,n in pins.items() if k not in ('GND','VP','VCC')],[],ground,
                 '显示模块从串行总线接收命令和像素数据。请分清时钟、复位、数据及背光控制。',
                 '逻辑连接不能证明屏幕刷新成功。',['需选择匹配的控制器、供电、初始化序列与分辨率。'])
        if {'SW1','SW2','IN','OUT'}<=pins.keys():
            coils=[q for q in nets[pins['SW1']] if pins['SW2'] in q['nets'] and len(q['nets'])==2]
            add('buckboost','升降压电源转换',[p,*coils],[pins['IN']]+([pins['EN']] if 'EN' in pins else []),[pins['OUT']],ground,
                 '两个开关节点之间的储能电感支持输入与输出之间的能量转换。',
                 '检测并接输出时还需排除只承担受电的 VIN 脚。',['需核对芯片配置、电源角色、限流和正反向功率流。'])
    return found


def led(m,params):
    voltage=positive(params.get('input_V',3.3),.1,30)
    vf=positive(params.get('vf',1.9),.3,4)
    drive=positive(params.get('drive_ohm',25),.01,1000)
    r=m['resistance']
    model=compile_model('LED',dict(vf=vf))
    deck=['RC Lab loaded indicator','Vsig src 0 0',f'Rdriver src pin {drive}',f'Rlim pin an {r}',
          'Xled an 0 '+model['name'],*model['lib'],'.temp 25',f'.dc Vsig 0 {voltage} {voltage/250}','.end']
    d=measure(deck,['an','vsig#branch'],end=voltage,axis='v-sweep')
    rows=[[v,u,-1000*i,r*i*i*1000] for v,u,i in d.pop('rows')]
    case=dict(name='LED 电流与限流电阻',metrics=dict(current_mA=rows[-1][2],power_mW=rows[-1][3],
         forward_V=rows[-1][1]),waveform=dict(columns=['input_V','diode_V','current_mA','resistor_mW'],rows=rows),**d)
    return dict(title='LED 限流支路',task=m,cases=[case],status='measured',
                diagnosis=f"{m['title']}在 {voltage:g} V 外部驱动下估算电流 {rows[-1][2]:.5g} mA，串阻功耗 {rows[-1][3]:.5g} mW。",
                scope=['使用通用 LED 和指定驱动内阻，不代表实际型号亮度、驱动上限或整机指示逻辑。'])


def isolation(m,params):
    ron=positive(params.get('ron_ohm',.04),.0001,1)
    load=positive(params.get('load_ohm',10),1,1e5)
    vin=positive(params.get('input_V',3.3),.5,20)
    cases=[]
    for reverse,label in ((False,'正向'),(True,'反向')):
        for enabled in (True,False):
            start,end=('right','left') if reverse else ('left','right')
            deck=['RC Lab opposing body diodes',f'Vdrive {start} 0 0',f'Rext {end} 0 {load}',
                  f'Venable ctrl 0 {5 if enabled else 0}','Sleft left common ctrl 0 sw','Sright right common ctrl 0 sw',
                  f'.model sw SW(Ron={ron} Roff=1e9 Vt=2.5 Vh=.1)','Dl left common md','Dr right common md',
                  '.model md D(IS=1e-12 N=1.5 RS=.01)','Rleak common 0 1e10',f'.dc Vdrive 0 {vin} {vin/200}','.end']
            d=measure(deck,[end,'vdrive#branch'],axis='v-sweep',end=vin)
            rows=d.pop('rows')
            check=(abs(rows[-1][1]-vin*load/(load+2*ron))<max(.002,vin*.01)) if enabled else rows[-1][1]<.001
            cases.append(dict(name=label+('导通' if enabled else '截止'),metrics=dict(output_V=rows[-1][1],
                  load_A=-rows[-1][2],agrees=check),waveform=dict(columns=['input_V','output_V','source_A'],rows=rows),**d))
    return dict(title='背靠背开关 · 双向导通与关断',task=m,cases=cases,
        status='measured' if all(c['metrics']['agrees'] for c in cases) else 'review',
        diagnosis=f"保留共源连接，导通时双管合计按 {2*ron:.4g} Ω 估算。分别从两侧施加电源核对。",
        scope=['使用控制开关和背靠背体二极管的功能等效，假设为共源 P 沟道管。未按真实 VGS、温度、驱动级或输出短路复核。'])


def i2c_bench(m,params):
    from .statistics import bus_bench
    cap=positive(params.get('c_pF',100),1,10000)
    supply=positive(params.get('supply_V',3.3),1,12)
    pull=positive(params.get('ron_ohm',40),.01,1000)
    threshold=positive(params.get('rise_ns',1000),10,100000)
    sink=positive(params.get('sink_mA',3),.01,1000)
    cases=[];checks=[]
    for net,legs in m['pulls'].items():
        if not legs or len({d['net'] for d in legs})!=1:
            raise ValueError('找不到唯一上拉电源域，请先核对。')
        r=1/sum(1/d['ohm'] for d in legs)
        case=bus_bench(r,cap*1e-12,supply,pull)
        metric=case['metrics']
        expected=math.log(7/3)*r*cap*1e-12
        measured=metric['rise_s']
        valid=measured is not None and abs(measured/expected-1)<.005
        passed=valid and measured<=threshold*1e-9 and metric['sink_A']<=sink*.001
        title=net.split(':')[-1]
        case['name']=title+' · '+'、'.join(d['ref'] for d in legs)
        metric.update(r_ohm=r,c_pF=cap,expected_s=expected)
        detail=f"等效上拉 {r:g} Ω，"+(f"上升 {measured*1e9:.4g} ns，" if measured else '未跨过测量阈值，')+f"灌电流 {metric['sink_A']*1e3:.4g} mA。"
        checks.append(dict(name=title,status='pass' if passed else 'fail' if valid else 'blocked',detail=detail,cases=[len(cases)]))
        cases.append(case)
    return dict(title='图纸两线总线 · 释放和低电平',task=m,cases=cases,checks=checks,
              status='pass' if all(c['status']=='pass' for c in checks) else 'blocked' if any(c['status']=='blocked' for c in checks) else 'fail',
              diagnosis='按两条线分别核对上拉电阻、低电平电流与 30%–70% 上升时间。总线电容使用指定条件。',
              scope=['判据为本次试算输入。未证明具体协议模式、地址、应答或所有隐藏负载。'])


def port_directions(g,net):
    """Report explicit roles and possible explanations, leaving the source ERC unchanged."""
    users=[]
    for p in g['parts']:
        for num,role,n in zip(p.get('pin_numbers',[]),p.get('pin_roles',[]),p['nets']):
            if n!=net:
                continue
            if p['kind'] in ('R','C','L'):
                label='无源'
            elif norm(role) in ('OUT','VOUT','VREG','VOUT1','VOUT2'):
                label='可能输出'
            elif norm(role) in ('IN','VIN','VCC','VDD','VCCIO','EN','CE'):
                label='可能输入'
            else:
                label='方向未核实'
            users.append(dict(ref=p['ref'],pin=num,role=role,direction=label))
    return users


def reset(m,params):
    threshold=positive(params.get('threshold_fraction',.7),.01,.99)
    r=m['resistance'];c=m['capacitance'];v=m['supply_V']
    tau=r*c
    target=-tau*math.log(1-threshold)
    cases=[]
    for i in (1,2):
        data=wave([f'Vdd vp 0 {v}',f'Rpull vp rst {r}',f'Creset rst 0 {c} IC=0'],
                  {'rst':'reset_V'},8*tau,tau/(150*i),initial=True,name='复位建立'+(' · 半步长' if i==2 else ''))
        hits=edges(data['waveform']['rows'],1,v*threshold)
        if len(hits)!=1:
            raise ValueError('复位脚未得到唯一上升交点')
        data['metrics'].update(tau_s=tau,threshold_time_s=hits[0][0],expected_s=target)
        cases.append(data)
    ok=all(abs(d['metrics']['threshold_time_s']/target-1)<.002 for d in cases)
    return dict(title='复位脚上电延时',task=m,cases=cases,status='pass' if ok else 'blocked',
                diagnosis=f"{m['pin']} 从 0 V 到 {v*threshold:.5g} V 约需 {target*1000:.6g} ms。",
                scope=['理想电源阶跃与高阻复位输入。未核对 MCU 的电源复位、施密特阈值及内部延时。'])
