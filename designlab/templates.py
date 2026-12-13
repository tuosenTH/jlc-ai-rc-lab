"""Editable component contracts and numerical fixtures. Only trusted formats generate SPICE."""
from hashlib import sha256
import json
import math
from functools import partial

from solver import solve_deck

TYPES = {}


def field(label, unit, default, lo=1e-15, hi=1e12, integer=False):
    return dict(label=label, unit=unit, default=default, min=lo, max=hi, integer=integer)


def define(kind, title, ports, fields, body, pins, fixture, scope, *, analysis=None, observe='out'):
    assert len(ports.split()) == len(pins.split()), kind
    TYPES[kind] = dict(title=title, ports=ports.split(), fields=fields, body=body.split('|'),
                       pins=pins, fixture=fixture.split('|'), scope=scope,
                       analysis=analysis or '.dc Vdrive 0 5 0.05', observe=observe)


R = partial(field, '阻值', 'Ω')
C = partial(field, '容量', 'F')
L = partial(field, '电感量', 'H')
V = lambda label, value: field(label, 'V', value, 0, 1e4)
A = lambda label, value: field(label, 'A', value, 1e-12, 1e4)
load = 'Rload out 0 1k'
feed = 'Rfeed src out 1k'
step = '.tran 2u 5m 0 2u'
ratio = field('滑臂比例', '', .5, 0, 1)
define('R', '电阻', 'P N', dict(r=R(1000)), 'R1 P N {r}', 'src out', load, '线性分压，不含温漂。')
define('POT', '电位器', 'A W B', dict(r=R(10000), ratio=ratio, rw=field('滑臂电阻','Ω',10)),
       'R1 A w0 {upper}|R2 w0 B {lower}|Rw w0 W {rw}', 'src out 0', 'Rload out 0 1meg', '带载滑臂分压。')
define('ARRAY', '电阻网络', 'A B C D', dict(r=R(1000), r2=field('第二支路','Ω',2000)),
       'R1 A B {r}|R2 C D {r2}', 'src out out 0', 'Rload out 0 1g', '两支独立电阻，台架串联。')
define('C', '电容', 'P N', dict(c=C(1e-6,1e-15,10), esr=field('等效串联电阻','Ω',.1,1e-6,1e6)),
       'Rs P x {esr}|C1 x N {c}', 'out 0', feed, '阶跃充放电，未模拟偏压降容。', analysis=step)
for k,t in [('L','电感'),('BEAD','磁珠')]:
    define(k,t,'P N',dict(l=L(1e-3,1e-12,100),dcr=field('直流电阻','Ω',.3)),
           'R1 P x {dcr}|L1 x N {l}', 'src out','Rload out 0 10',
           '串联 RL 阶跃近似，不评价饱和及高频损耗。', analysis=step)
define('XFMR','变压器与耦合电感','P1 P2 S1 S2',dict(l=L(.02,1e-8,100),
       turns=field('次级 / 初级匝比','',.5,.001,100),k=field('耦合系数','',.98,.001,.999999)),
       'Lp P1 P2 {l}|Ls S1 S2 {ls}|K1 Lp Ls {k}', 'pri 0 out 0','Rsrc src pri 5|'+load,
       '同名端 P1、S1，脉冲耦合，未模拟铁芯饱和。',analysis=step)
for kind, title, vf, n, bv in [('D','硅二极管',.7,1.8,75),('SCHOTTKY','肖特基二极管',.35,1.2,30),
                              ('ZENER','稳压二极管',.7,1.6,3.3),('LED','发光二极管',1.9,2,5),
                              ('TVS','单向 TVS',.8,1.7,4)]:
    define(kind,title,'A K',dict(vf=field('正向压降','V',vf,.05,5),current=A('压降测试电流',.01),
           n=field('理想因子','',n,.5,5),rs=field('串联电阻','Ω',.2,0,1e4),bv=field('反向击穿拐点','V',bv,.5,1e5)),
           'D1 A K md|.model md D(IS={isat} N={n} RS={rs} BV={bv} IBV=1m TNOM=25)',
           'out 0',feed,'按 25 °C 正向工作点拟合。击穿为简化拐点，不验证浪涌、光通量或恢复。',analysis='.dc Vdrive -5 5 0.05')
for kind, title, pol, pins, front in [
        ('Q','NPN 三极管','NPN','out base 0','Rb src base 100k|Rc high out 1k'),
        ('PNP','PNP 三极管','PNP','out base high','Rb src base 100k|Rc out 0 1k')]:
    define(kind,title,'C B E',dict(beta=field('正向增益 hFE','',100,1,1e5),
           isat=field('饱和电流','A',1e-14,1e-30,.01),vaf=V('厄利电压',80)),
           'Q1 C B E mq|.model mq '+pol+'(BF={beta} IS={isat} VAF={vaf})',pins,front,
           '检查截止、放大及饱和的静态趋势，不含储存时间或温度额定。')
for kind,title,pol,pins,front in [('M','N 沟道 MOSFET','NMOS','out src 0','Rload high out 100'),
                                  ('PMOS','P 沟道 MOSFET','PMOS','out src high','Rload out 0 100')]:
    define(kind,title,'D G S',dict(vth=V('阈值幅值',1.2),kp=field('跨导系数','A/V²',.2),rd=field('漏极串联电阻','Ω',.05,0,1e6)),
           'M1 D G S S mm W=10u L=10u|.model mm '+pol+'(LEVEL=1 VTO={signed_vth} KP={kp} RD={rd})',
           pins,front,'一级 MOS，体端接源极，只演示静态转移。')
define('IGBT','IGBT','C G E',dict(vth=V('控制阈值',2),sat=V('饱和压降',1.4),ron=R(.1)),
       'Bsw C E I=max(0,v(C,E)-{sat})*(0.5+0.5*tanh((v(G,E)-{vth})/0.05))/{ron}|Rg G E 1g',
       'out src 0','Rload high out 100','单向静态导通近似，未模拟拖尾。')
define('OP','运算放大器','PLUS MINUS VP VN OUT',dict(gbw=field('增益带宽积','Hz',1e6,100,1e10),
       gain=field('开环增益','V/V',1e5,1,1e9),slew=field('压摆率','V/μs',1,.0001,1e5),
       lo=V('下轨余量',.05),hi=V('上轨余量',.05),rout=field('输出电阻','Ω',12),offset=field('输入失调','V',0,-10,10)),
       'Rp PLUS VN 1e12|Rn MINUS VN 1e12|Bgm VN dom I={imax}*tanh({scale}*(v(PLUS,MINUS)+({offset})))|'
       'Rpole dom VN {rp}|Cdom dom VN 1n|Bclip buf VN V=min(max(v(dom,VN),{lo}),max({lo},v(VP,VN)-{hi}))|'
       'Bclamp VN dom I={gm}*(v(buf,VN)-v(dom,VN))|Rout buf OUT {rout}',
       'src out high 0 out','Rload out 0 100k','单位增益连接，单极点与摆幅近似，未覆盖噪声和实际共模界限。')
define('COMP','比较器','PLUS MINUS VP VN OUT',dict(ron=field('下拉电阻','Ω',20),open=field('开漏为 1，推挽为 0','',1,0,1,True),
       offset=field('输入失调','V',0,-10,10),width=field('切换宽度','V',.0002,1e-6,1)),
       'Bdown OUT VN I=v(OUT,VN)*(1e-12+0.5*(1-tanh((v(PLUS,MINUS)+({offset}))/{width}))/{ron})|'
       'Bup VP OUT I=v(VP,OUT)*(1-{open})*0.5*(1+tanh((v(PLUS,MINUS)+({offset}))/{width}))/{ron}|Rp PLUS VN 1e12|Rn MINUS VN 1e12',
       'src ref high 0 out','Vref ref 0 2.2|Rup high out 4700','带外部 4.7 kΩ 上拉，忽略传播延迟。')
for k,t,target in [('LDO','线性稳压器',3.3),('BUCK','降压转换器',2.5),('REF','基准源',1.2),
                   ('CHARGE','充电管理',4.2),('PMIC','电源管理单路',1.8)]:
    define(k,t,'IN GND OUT',dict(target=V('目标电压',target),drop=V('所需压差',.2),rout=field('输出电阻','Ω',.1),
           limit=A('限流值',.1),iq=A('静态电流',1e-5)),
           'Breg GND OUT I=min({limit},max(-1e-9,(max(0,min({target},v(IN,GND)-{drop}))-v(OUT,GND))/{rout}))|'
           'Iq IN GND DC {iq}|Rbleed OUT GND 100meg','src 0 out','Rload out 0 100',
           '只模拟目标电压、压差及限流。输入只计静态电流，不评价效率、充电算法、纹波和环路。')
define('LDO_EN','带使能稳压器','IN GND EN OUT',dict(target=V('目标电压',3.3),drop=V('所需压差',.2),
       limit=A('限流值',.1),rout=field('输出电阻','Ω',.1),threshold=V('使能门限',1.5),
       active=field('高有效为 1，低有效为 0','',1,0,1,True),discharge=field('关断泄放电阻','Ω',1e8)),
       'Ben e GND V=0.5+0.5*tanh((2*{active}-1)*(v(EN,GND)-{threshold})/0.02)|'
       'Breg GND OUT I=v(e,GND)*min({limit},max(0,(max(0,min({target},v(IN,GND)-{drop}))-v(OUT,GND))/{rout}))|'
       'Bdis OUT GND I=(1-v(e,GND))*v(OUT,GND)/{discharge}|Ren EN GND 1g',
       'high 0 src out','Rload out 0 100','使能、泄放及限流，缺少软启动和反灌模型。')

define('SW','开关与继电器触点','A B',dict(ron=field('闭合电阻','Ω',.1),roff=field('断开电阻','Ω',1e9),
       closed=field('闭合为 1','',1,0,1,True)),'R1 A B {contact}','src out',load,'固定触点状态，无机械抖动。')
define('OSC','有源振荡器','VP GND OUT',dict(freq=field('频率','Hz',1000,1,1e9),rout=R(20)),
       'Bosc x GND V=v(VP,GND)*(0.5+0.5*tanh(50*sin(6.28318530718*{freq}*time)))|R1 x OUT {rout}',
       'high 0 out',load,'理想周期方波，未模拟启动和抖动。',analysis=step)
define('XTAL','石英晶体','P N',dict(r=R(30),l=L(.01),c=C(1e-10),c0=field('静态电容','F',5e-12)),
       'R1 P x {r}|L1 x y {l}|C1 y N {c}|C0 P N {c0}','src out','Rload out 0 1k',
       '串联运动支路和并联静电电容，只观察脉冲响应。',analysis='.tran 20n 50u 0 20n')
define('LOGIC','逻辑反相器','IN VP GND OUT',dict(trip=V('翻转阈值',1.65),rout=R(30)),
       'B1 x GND V=v(VP,GND)*(0.5-0.5*tanh((v(IN,GND)-{trip})/0.02))|R1 x OUT {rout}|Ri IN GND 1g',
       'src high 0 out',load,'静态逻辑电平和输出阻抗，无时序保证。')
define('NTC','负温度系数热敏电阻','P N',dict(r=R(10000),beta=field('B 常数','K',3950,1,10000),
       temp=field('环境温度','°C',25,-80,180)),'R1 P N {rt}','out 0',feed,'单温度 B 参数近似，不含自热。')
define('OPTO','光耦','A K C E',dict(ctr=field('电流传输比','倍',.5,.001,100),vf=V('发光阈值',1.2)),
       'Bled A K I=max(v(A,K)-{vf},0)/20|Bphoto C E I=min(max(v(C,E),0)/20,{ctr}*max(v(A,K)-{vf},0)/20)',
       'an 0 out 0','Rfeed src an 1k|Rpull high out 4700','线性 CTR 与饱和近似，台架共地，不能验证隔离额定。')
define('SENSOR','模拟传感器','STIM GND OUT',dict(scale=field('转换系数','V/单位',.5,-1e5,1e5),bias=V('零点',.2),rout=R(100)),
       'B1 x GND V={scale}*v(STIM,GND)+{bias}|R1 x OUT {rout}|Ri STIM GND 1g','src 0 out',load,
       '激励端 1 V 代表一个物理单位，需指定真实量纲。')
for k,t in [('ADC','模数转换器'),('DAC','数模转换器'),('MONITOR','差分监测器')]:
    define(k,t,'IN REF GND OUT',dict(bits=field('分辨率','bit',8,1,23,True),ref=field('满量程','V',3.3,.001,1e4)),
           'B1 OUT GND V='+('min(max(floor(v(IN,GND)+0.5),0),{codes})*{ref}/{codes}' if k=='DAC' else
           'min(max(floor((v(IN,REF)/{ref})*{codes}+0.5),0),{codes})')+'|Ri IN REF 1g',
           'src 0 0 out',load,'虚拟端口，每伏表示一个码。理想量化和截幅，未验证采样、差分共模或协议。')
define('PTC','自恢复保险丝','P N',dict(cold=field('冷态电阻','Ω',.5),hot=field('跳闸后电阻','Ω',1e4),
       trip=field('跳闸为 1','',0,0,1,True)),'R1 P N {fuse}','src out','Rload out 0 100',
       '给定冷态或跳闸态，不能预测动作时间。')
define('BAT','电池','P N',dict(emf=V('开路电压',3.7),r=field('内阻','Ω',.1)),
       'Vcell x N {emf}|R1 x P {r}','out 0','Rload out src 10','戴维南等效，未模拟容量、寿命或化学过程。')
for k,t,r in [('LOAD','阻性负载',100),('SPEAKER','扬声器等效负载',8),('CONN','连接器单触点',.05)]:
    define(k,t,'P N',dict(r=R(r)), 'R1 P N {r}','src out','Rload out 0 10',
           '只验证端口阻抗，未涉及声学或接插件机械性能。')
for k,t in [('MCU','微控制器端口'),('ASIC','专用芯片端口'),('MODULE','功能模块接口'),('INTERFACE','数字接口')]:
    define(k,t,'IO GND',dict(rin=field('输入阻抗','Ω',1e6),cin=field('输入电容','F',10e-12)),
           'Ri IO GND {rin}|Ci IO GND {cin}', 'out 0',feed,
           '输入负载台架，只验证接口电气影响。未仿真内部程序、寄存器或协议。',analysis='.tran 1n 2u 0 1n')

VIRTUAL = {'MCU','ASIC','MODULE','INTERFACE','SENSOR','ADC','DAC','MONITOR','CHARGE','PMIC','BUCK'}


define('JUMPER','零欧姆跳线与短接片','P N',dict(r=field('闭合电阻','Ω',.01,1e-6,1e5),closed=field('已装为 1','',1,0,1,True)),
       'Rlink P N {rlink}','src out',load,'压降按给定接触电阻计算。是否装配以及是否允许跨电源域连接需明确确认。')


from .extended import register
register(define,field,V,VIRTUAL)

# These are independently testable sub-functions. Do not replace a whole package with a partial port.
VIRTUAL.update({'RAIL_LOAD','REG_FB','FERRITE_Z','XTAL_F','SIGNED_ADC'})
VIRTUAL.update({'VDD_SHUNT','PROG_CHARGER'})
define('PROG_CHARGER','电阻设定的恒流与恒压段','IN GND BAT',
       dict(target=field('浮充电压','V',4.2,1,10),kprog=field('电流设定系数','V',1000,.001,1e6),
       rprog=field('PROG 外接电阻','Ω',10000,1,1e9),drop=V('假设所需压差',.2),
       rout=field('恒压段假设输出电阻','Ω',.1,.0001,10000)),
       'Bbat GND BAT I=min({set_current},max(0,(min({target},v(IN,GND)-{drop})-v(BAT,GND))/{rout}))|Ri IN GND 1g',
       'high 0 cell','Vsense cell src 0|Bmeasure out 0 V=I(Vsense)',
       '供电 5 V，扫描电池端电压。只模拟恒流设定和恒压过渡，未覆盖预充、终止、散热、保护和电池化学过程。',
       analysis='.dc Vdrive 3.1 4.4 .002')
define('VDD_SHUNT','内部并联稳压与去耦','BUS GND VDD',dict(target=field('内部钳位电压','V',3.3,.05,60),
       rfeed=field('串联供电电阻','Ω',1000,.001,1e8),cap=field('去耦电容','F',1e-6,1e-12,1),
       rz=field('假设动态电阻','Ω',2,.001,1e6),bus=field('外部阶跃电压','V',5,.05,100)),
       'Rin BUS VDD {rfeed}|Cb VDD GND {cap}|Bsh VDD GND I=max(0,(v(VDD,GND)-{target})/{rz})',
       'src 0 out','Rprobe out 0 1e12',
       '只模拟串联供电、去耦及内部并联钳位。忽略芯片工作电流和最大吸收能力，不支持外供，不推断芯片何时完成启动或协议协商。',
       analysis='.tran 10u 50m 0 10u')
define('SIGNED_ADC','双极性分流电压量化','IN REF GND OUT',
       dict(bits=field('分辨率','bit',16,2,23,True),ref=field('满量程幅值','V',.08192,1e-6,1e3)),
       'Bcode OUT GND V=max(-{half},min({pos_max},floor(v(IN,REF)*{half}/{ref}+0.5)))|Ri IN REF 1g',
       'src 0 0 out','Rload out 0 1meg',
       '双极性有符号量化，输出以码值表示。未包含共模范围、校准寄存器、转换时间和总线。',analysis='.dc Vdrive -.1 .1 .00025')
define('RAIL_LOAD','单电源域工作负载','VP GND',dict(vdd=field('工作点供电电压','V',3.3,.05,200),
       iq=field('该模式下供电电流','A',.001,1e-12,100)),
       'Rop VP GND {rbias}','out 0','Rfeed src out 10',
       '仅在列出的电压和模式按 V/I 等效一个电源域。未模拟启动、动态功耗、其他电源域、协议和内部程序。')
define('REG_FB','可调稳压器反馈关系','IN GND OUT',dict(vref=field('反馈基准电压','V',.8,.01,20),
       upper=field('反馈上臂电阻','Ω',10000),lower=field('反馈下臂电阻','Ω',10000),
       drop=V('等效压差',.2),rout=field('等效输出阻抗','Ω',.1,.00001,1e5)),
       'Breg x GND V=max(0,min({setpoint},v(IN,GND)-{drop}))|Rout x OUT {rout}|Rin IN GND 1g',
       'src 0 out','Rload out 0 1000',
       '仅演示反馈分压与降压区稳态输出。反馈电阻需要按原图核对。未模拟开关、限流、升压、使能或数控配置。')
define('FERRITE_Z','磁珠指定频点阻抗','P N',dict(z=field('指定频点阻抗幅值','Ω',600,.0001,1e8),
       freq=field('测试频率','Hz',1e8,1,1e11)),
       'Lsingle P N {leq}','src out','Rload out 0 50',
       '仅按指定频点阻抗幅值拟合无损电感。相位、直流损耗及其他频率均非实测。',analysis='.tran .5n 2u 0 .5n')
define('XTAL_F','晶体标称频率近似','P N',dict(freq=field('标称频率','Hz',12e6,1e3,1e9),
       r=field('等效串联电阻','Ω',30,.0001,1e6),c=field('假设运动电容','F',1e-14,1e-17,1e-8),
       c0=field('静态并联电容','F',3e-12,1e-15,1e-7)),
       'R1 P x {r}|L1 x y {leq}|C1 y N {c}|C0 P N {c0}','src out','Rload out 0 1k',
       '仅将标称频率近似为串联谐振点，以假设运动电容反算电感。负载电容不能当作运动电容。未验证起振和实际频偏。',
       analysis='.tran 2n 8u 0 2n')


from .assembly import register as register_packages, SCHEMES
register_packages(define,field,TYPES)


def catalog():
    return {k:{key:v for key,v in spec.items() if key in ('title','fields','ports','scope','analysis')} |
            {'fixture_only':k in VIRTUAL or bool(SCHEMES.get(k,{}).get('ignored'))} for k,spec in TYPES.items()}


def parameters(kind, supplied=None):
    if kind not in TYPES:
        raise ValueError('该类型尚未登记默认台架')
    fields = TYPES[kind]['fields']
    if supplied is None:
        supplied = {}
    if not isinstance(supplied,dict) or supplied.keys()-fields.keys():
        raise ValueError('参数包含当前类别未声明的字段')
    values = {}
    for name,f in fields.items():
        v = supplied.get(name,f['default'])
        if type(v) not in (float,int) or not math.isfinite(v) or not f['min'] <= v <= f['max']:
            raise ValueError(f"{f['label']} 必须在 {f['min']:g} 至 {f['max']:g} {f['unit']} 之间")
        if f['integer'] and int(v)!=v:
            raise ValueError(f['label']+' 需要整数')
        values[name] = float(v)
    if kind=='SW' and values['ron']>=values['roff']:
        raise ValueError('闭合电阻必须小于断开电阻')
    if kind=='PTC' and values['cold']>=values['hot']:
        raise ValueError('跳闸电阻必须大于冷态电阻')
    return values


def derive(kind, p):
    if kind=='PROG_CHARGER':
        return dict(set_current=p['kprog']/p['rprog'])
    if kind=='RHEOSTAT6':
        return dict(rtap=max(1e-6,p['r']*p['code']/127))
    if kind in ('SIGNED_ADC','MONITOR10'):
        half=2**(int(p['bits'])-1)
        return dict(half=half,pos_max=half-1,lsb=p['ref']/half)
    if kind in ('RAIL_LOAD','SENSOR_BUS9'):
        return dict(rbias=p['vdd']/p['iq'])
    if kind=='REG_FB':
        return dict(setpoint=p['vref']*(1+p['upper']/p['lower']))
    if kind=='FERRITE_Z':
        return dict(leq=p['z']/(2*math.pi*p['freq']))
    if kind in ('XTAL_F','CRYSTAL4'):
        return dict(leq=1/((2*math.pi*p['freq'])**2*p['c']))
    if kind=='JUMPER':
        return dict(rlink=p['r'] if p['closed'] else 1e12)
    if kind=='JFET':
        return dict(jbeta=p['idss']/p['pinch']**2)
    if kind=='TIMER':
        return dict(cosine=math.cos(math.pi*p['duty']))
    if kind=='SPDT':
        return dict(sa=p['ron'] if p['side'] else 1e10,sb=p['ron'] if not p['side'] else 1e10)
    if kind in ('BUFFER','TRISTATE','LEVEL'):
        return dict(rstate=p['r'] if p['enabled'] else 1e9)
    if kind in ('FUSE','EFUSE'):
        return dict(fused=1e9 if p['open'] else p['r'])
    if kind=='POT':
        return dict(upper=max(1e-6,p['r']*(1-p['ratio'])),lower=max(1e-6,p['r']*p['ratio']))
    if kind=='XFMR':
        return dict(ls=p['l']*p['turns']**2)
    if 'vf' in p and 'current' in p:
        exponent=(p['vf']-p['current']*p['rs'])/(.02569258*p['n'])
        if exponent<=0 or exponent>300:
            raise ValueError('工作点与串联电阻或理想因子不相容，请核对单位')
        return dict(isat=p['current']/math.expm1(exponent))
    if kind in ('M','PMOS','MOS_P9'):
        return dict(signed_vth=p['vth']*(-1 if kind!='M' else 1))
    if kind=='OP':
        gm=2*math.pi*p['gbw']*1e-9
        imax=p['slew']*.001
        return dict(imax=imax,gm=gm,scale=gm/imax,rp=p['gain']/gm)
    if kind=='SW':
        return dict(contact=p['ron'] if p['closed'] else p['roff'])
    if kind=='NTC':
        return dict(rt=p['r']*math.exp(p['beta']*(1/(273.15+p['temp'])-1/298.15)))
    if kind=='PTC':
        return dict(fuse=p['hot'] if p['trip'] else p['cold'])
    if 'bits' in p:
        return dict(codes=2**int(p['bits'])-1)
    return {}


def compile_model(kind, supplied=None, *,network=None):
    p = parameters(kind, supplied)
    s = TYPES[kind]
    derived = derive(kind,p)
    numbers = {k:format(v,'.15g') for k,v in (p|derived).items()}
    if kind in ('DFF','COUNTER','SHIFT','DECODER'):
        states=[]
        state=0
        for tick in range(16):
            b=(int(p['pattern'])>>(tick%8))&1
            if kind=='DFF':
                state=b
            elif kind=='COUNTER':
                state=tick
            elif kind=='SHIFT':
                state=((state<<1)|b)&7
            else:
                state=1<<((int(p['pattern'])>>(2*(tick%4)))&3)
            v=(state>>(0 if kind=='DFF' else int(p['bit'])))&1
            if states:
                states.append((tick/p['freq'],states[-1][1]))
            states.append(((tick+.0001)/p['freq'] if tick else 0,v))
        numbers['sequence']=' '.join(f'{t:.13g} {v}' for t,v in states)
    body = [line.format(**numbers) for line in s['body']]
    if network:
        from .assembly import extra_lines
        body.extend(extra_lines(kind,p,network))
    name = 'RCV'+sha256(json.dumps([kind,p,body],sort_keys=True).encode()).hexdigest()[:16]
    lines = ['.subckt '+name+' '+' '.join(s['ports']),*body,'.ends '+name]
    return dict(name=name,kind=kind,params=p,derived=derived,lib=lines,ports=s['ports'],
                scope=s['scope'],fixture_only=kind in VIRTUAL or bool(SCHEMES.get(kind,{}).get('ignored')),
                **({'network':network} if network else {}))


def measure(lines, names, *, end=None, axis='time'):
    raw, log = solve_deck(lines,[axis,*names])
    if not raw[axis] or len({len(v) for v in raw.values()})!=1:
        raise ValueError('求解器未返回完整采样')
    rows=[[z.real for z in row] for row in zip(*(raw[k] for k in [axis,*names]))]
    if any(not math.isfinite(v) for r in rows for v in r) or any(a[0]>b[0] for a,b in zip(rows,rows[1:])):
        raise ValueError('采样非有限或时间逆行，停止判定')
    if end is not None and rows[-1][0]<end-max(abs(end)*1e-6,1e-12):
        raise ValueError('仿真未到终点，不能给出判定')
    return dict(rows=rows,log=log,netlist='\n'.join(lines))


def trial(kind, supplied=None, *, model=None):
    model=model or compile_model(kind,supplied)
    s=TYPES[kind]
    tran=s['analysis'].startswith('.tran')
    supply='Vdrive src 0 0'
    if tran:
        supply='Vdrive src 0 PULSE(0 5 10n 1n 1n 2m 5m)'
    if kind=='SENSOR_BUS9':
        supply=f"Vdrive src 0 PULSE(0 {model['params']['vdd']} 2n .1n .1n 2u 4u)"
    if kind in ('SPI8','SPI9'):
        supply='Vdrive src 0 PULSE(0 3.3 2n .1n .1n 200n 400n)'
    if kind in ('VDD_SHUNT','SHUNT11'):
        supply=f"Vdrive src 0 PWL(0 0 10n {model['params']['bus']:.15g})"
    fixtures=[line.format(**{k:format(v,'.15g') for k,v in model['params'].items()}) for line in s['fixture']] if kind in SCHEMES else s['fixture']
    lines=['RC Lab independent fixture',supply,'Vhigh high 0 5',*fixtures,
           'Xdut '+s['pins']+' '+model['name'],*model['lib'],'.temp 25',s['analysis'],'.end']
    end=5 if tran else float(s['analysis'].split()[3])
    if tran:
        from circuit import magnitude
        end=magnitude(s['analysis'].split()[2],'C')
    data=measure(lines,[s['observe']],end=end,axis='time' if tran else 'v-sweep')
    rows=data.pop('rows')
    vals=[r[1] for r in rows]
    low,high=min(vals),max(vals)
    if len(rows)<3 or max(abs(low),abs(high))>1e12:
        raise ValueError('采样不足或工作点异常')
    indicators=dict(minimum=low,maximum=high,first=vals[0],last=vals[-1],
                    midpoint=vals[len(vals)//2],samples=len(vals))
    return dict(model=model,case=data|dict(metrics=indicators,waveform=dict(
        columns=['time_s' if tran else 'battery_V' if kind in ('PROG_CHARGER','CHARGE5') else 'input_V',
                 'output_code' if kind in ('ADC','MONITOR','SIGNED_ADC') else 'charge_A' if kind in ('PROG_CHARGER','CHARGE5') else 'output_V'],rows=rows)),
        passed=True,qualification='仅通过独立台架求解。参数来源、真实型号和工作范围仍需审核。')
