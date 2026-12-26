"""Source-linked behavioral building blocks. No parameters or code from arbitrary model cards."""
import math
from dynamic_models import solve_case
from solver import solve_deck

LIB={}


def add(kind,names,source,**params):
    for name in names.split():
        link=source or 'https://www.ti.com/product/'+name
        LIB[name]=dict(kind=kind,source=link,**params)


# Typical small-signal GBW (MHz), slew rate (V/us), and supply span (V).
# Clip margins, DC gain, pole shape, drive resistance and comparator sink are hypotheses.
for names,mhz,sr,rails,margin in [
    ('TL071 TL072 TL074',3,13,[7,30],[1.5,1.5]),
    ('LM358',.7,.3,[3,30],[.025,1.5]),
    ('LM324',1.2,.5,[3,30],[.025,1.5]),
    ('NE5532',10,9,[10,30],[2,2]),
    ('OPA197 OPA2197 OPA4197',10,20,[4.5,36],[.05,.05]),
    ('TLV9001 TLV9002 TLV9004',1,2,[1.8,5.5],[.04,.04]),
    ('MCP6001 MCP6002 MCP6004',1,.6,[1.8,6],[.04,.04]),
    ('LMP7721',17,12.76,[1.8,5.5],[.08,.08])]:
    add('op',names,'https://www.microchip.com/en-us/product/MCP6002' if names.startswith('MCP') else None,
        gbw_MHz=mhz,slew_V_us=sr,supply_V=rails,assumed_margin_V=margin)
add('comparator','LM393 LM2903 LM339 LM2901',None,output='open collector',assumed_ron_ohm=20)
add('ldo','ME6211C33M5G-N','https://www.lcsc.com/product-detail/C82942.html',
    target_V=3.3,drop_V=.1,reference_A=.1,fixture_V=4.2)
add('ldo','LM1117-3.3 LM1117-5.0','https://www.ti.com/product/LM1117',
    target_V=3.3,drop_V=1.2,reference_A=.8,fixture_V=7)
LIB['LM1117-5.0']['target_V']=5
add('buck','TPS5450 TPS5450-Q1',None,reference_V=1.221,frequency_kHz=500,fixture_V=12)
add('buck','LM2596-5.0','https://www.ti.com/product/LM2596',target_V=5,frequency_kHz=150,fixture_V=12)
add('rheostat','MCP4017-103','https://www.microchip.com/en-us/product/MCP4017',end_ohm=10000,wiper_ohm=100)
add('monitor','INA226',None,lsb_V=2.5e-6,code_min=-32768,code_max=32767)


def positive(x,minimum,maximum):
    if type(x) not in (int,float) or not math.isfinite(x) or not minimum<=x<=maximum:
        raise ValueError(f'参数需在 {minimum:g} 至 {maximum:g} 之间')
    return x


def opamp(name, *, margins=None):
    p=LIB[name]
    gm=2*math.pi*p['gbw_MHz']*.001
    limit=p['slew_V_us']*.001
    lo,hi=p['assumed_margin_V'] if margins is None else margins
    return ['.subckt amp pos neg vp vn out',
            'Rp pos vn 1e12','Rn neg vn 1e12',
            f'Bgm vn dom I={limit:.12g}*tanh({gm/limit:.12g}*v(pos,neg))',
            f'Rpole dom vn {1e5/gm:.12g}','Cdom dom vn 1n',
            f'Bclip buf vn V=min(max(v(dom,vn),{lo}),v(vp,vn)-{hi})',
            f'Bclamp vn dom I={gm:.12g}*(v(buf,vn)-v(dom,vn))',
            'Rout buf out 12','.ends amp']


def comparator():
    return ['.subckt cmp pos neg vn out',
            'Bcollector out vn I=v(out,vn)*(1e-12+0.025*(1-tanh(v(pos,neg)/0.0002)))',
            'Rplus pos vn 1e12','Rminus neg vn 1e12','.ends cmp']


def reg_model(name,target,load):
    p=LIB[name]
    head=p.get('drop_V',.5)
    # Behavior excludes startup, current limiting, loop dynamics and switching ripple.
    return [f'Bset vreg 0 V=max(0,min({target:.12g},v(vin)-{head:.12g}))',
            'Rout vreg out 0.05',f'Rload out 0 {load:.12g}']


def op_point(lines,names):
    deck=['RC Lab DC fixture',*lines,'.op','.end']
    raw,log=solve_deck(deck,names)
    values={k:raw[k][-1].real for k in names}
    if not all(math.isfinite(v) for v in values.values()):raise ValueError('直流结果不是有限值')
    return dict(name='直流工作点',metrics=values,netlist='\n'.join(deck),log=log)


def shunt(resistance,current):
    resistance=positive(resistance,1e-6,1)
    current=positive(current,-10,10)
    p=LIB['INA226']
    case=op_point(['Vbus bus 0 5',f'Rshunt bus sense {resistance:.13g}',f'Iload sense 0 {current:.13g}'],['bus','sense'])
    drop=case['metrics']['bus']-case['metrics']['sense']
    code=round(drop/p['lsb_V'])
    word=max(p['code_min'],min(p['code_max'],code))
    case['metrics'].update(shunt_V=drop,code=word,overflow=word!=code,estimated_A=word*p['lsb_V']/resistance)
    return case


def rheostat(code):
    if type(code)!=int or not 0<=code<=127:raise ValueError('数字电位器码需为 0–127 的整数')
    p=LIB['MCP4017-103']
    return p['wiper_ohm']+code*p['end_ohm']/127


def bench(name):
    p=LIB[name];kind=p['kind']
    if kind=='op':
        rail=15 if p['supply_V'][1]>=30 else 5
        f=p['gbw_MHz']*1e6
        lines=[f'Vdd vp 0 {rail}','Vin pos 0 DC '+str(rail/2)+' AC 1',
               'Xop pos out vp 0 out amp','Rload out 0 100k',*opamp(name)]
        deck=['RC Lab closed-loop buffer',*lines,f'.ac dec 60 {f/1000} {f*10}','.end']
        raw,log=solve_deck(deck,['frequency','out'])
        rows=[[a.real,20*math.log10(abs(z))] for a,z in zip(raw['frequency'],raw['out'])]
        target=rows[0][1]-10*math.log10(2)
        fc=next((x*(y/x)**((target-a)/(b-a)) for (x,a),(y,b) in zip(rows,rows[1:]) if a>=target>b),None)
        if not fc or abs(fc/f-1)>.02 or abs(rows[0][1])>.02:raise ValueError(name+' 跟随器带宽超出 2% 误差')
        case=dict(name='跟随器幅频响应',waveform=dict(columns=['frequency_Hz','gain_dB'],rows=rows),
                  metrics=dict(cutoff_Hz=fc,reference_Hz=f),log=log,netlist='\n'.join(deck))
        text=f'单位增益跟随器 −3 dB 频率 {fc/1e6:.4g} MHz，参数 {f/1e6:g} MHz。'
        scope='单极点、限流压摆、假设输出余量。未验证共模边界、稳定性、偏置电流和噪声。'
    elif kind=='comparator':
        case=solve_case('开集电极输出',['Vdd vp 0 5','Vref ref 0 1.2',
            'Vin pos 0 PWL(0 1 1u 1 2u 1.4 4u 1.4)','Rup vp out 4700','Cload out 0 20p',
            'Xcmp pos ref 0 out cmp',*comparator()],{'out':'output_V','pos':'input_V'},4e-6,5e-9)
        rows=case['waveform']['rows']
        low,high=rows[0][1],rows[-1][1]
        if not (0<=low<.1 and 4.9<high<=5.01):raise ValueError('开集输出或上拉错误')
        case['metrics'].update(low_V=low,high_V=high)
        text=f'4.7 kΩ 上拉至 5 V，输出低/高 {low:.4f} / {high:.4f} V。'
        scope='开集电极的静态极性与外部负载，未模拟传播延迟。'
    elif kind in ('ldo','buck'):
        target=p.get('target_V') or p['reference_V']*(1+30.9/10)
        load=target/.05
        lines=reg_model(name,target,load)
        if kind=='ldo':
            # Only a single dropout reference point is known at the listed current.
            load=target/p['reference_A'];lines=reg_model(name,target,load)
        case=op_point([f'Vin vin 0 {p["fixture_V"]}',*lines],['vin','out'])
        v=case['metrics']['out']
        if abs(v-target*load/(load+.05))>1e-6:raise ValueError('输出负载校验失败')
        case['metrics'].update(target_V=target,load_ohm=load)
        text=f'输入 {p["fixture_V"]} V，负载 {load:.3f} Ω，输出 {v:.4f} V。'
        scope='仅给下游供电的稳态行为源，假设 50 mΩ 输出内阻。Buck 预留 0.5 V，外置反馈示例为 30.9 kΩ / 10 kΩ。未计算输入功耗、开关、保护或控制环稳定性。'
    elif kind=='rheostat':
        case=op_point(['Itest 0 w 100u',f'Rw w 0 {rheostat(64)}'],['w'])
        if abs(case['metrics']['w']*1e4-rheostat(64))>.001:raise ValueError('数字变阻器工作点不符')
        text=f'码 64，W 到 B 电阻约 {rheostat(64):.3f} Ω。'
        scope='仅验证静态电阻，未仿真 I²C 写入。'
    else:
        case=shunt(.05,1)
        if case['metrics']['code']!=20000:raise ValueError('采样码错误')
        text='50 mΩ 分流电阻、1 A 负载，差分电压 50 mV，原始码 20000。'
        scope='仅分流压降与有符号量化，不含校准寄存器、I²C 和采样滤波。'
    return dict(kind=kind,title=name,status='measured',diagnosis=text,task=p,cases=[case],changes=[],scope=[scope])
