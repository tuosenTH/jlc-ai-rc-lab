"""Editable defaults for the remaining catalog subtypes. All virtual ports are explicit."""


def register(define,field,voltage,fixture_only):
    def r(n=1000):return field('等效电阻','Ω',n,.0001,1e12)
    def gain(n):return field('电流增益','倍',n,.01,1e5)
    def freq(n=1000):return field('频率','Hz',n,.1,1e8)
    def on(n=5):return field('导通电阻','Ω',n,.01,1e5)
    def current(n=.01):return field('设定电流','A',n,1e-9,50)
    def bit(title,value=1):return field(title,'',value,0,1,True)
    def demo(kind,*args,**kw):
        fixture_only.add(kind)
        define(kind,*args,**kw)
    load='Rload out 0 1k'
    transient='.tran 2u 5m 0 2u'
    define('VARCAP','可调电容','P N',dict(c=field('当前电容','F',30e-12,1e-15,1)),
           'C1 P N {c}','out 0','Rsrc src out 10k','按选定容值试算，不含机械调节过程。',analysis='.tran 2n 3u 0 2n')
    define('JFET','N 沟道结型场效应管','D G S',dict(idss=field('零偏漏极电流','A',.02,1e-7,3),
        pinch=field('夹断电压幅值','V',2,.05,50)),
        'J1 D G S JN|.model JN NJF(VTO=-{pinch} BETA={jbeta})','out src 0','Rd high out 220',
        '负栅压转移特性，忽略高频结电容。',analysis='.dc Vdrive -5 0 .05')
    define('DARLINGTON','达林顿管','C B E',dict(beta=gain(80),r=r(10000)),
           'Q1 C B x np|Q2 C x E np|R1 x E {r}|.model np NPN(BF={beta} IS=1e-14)',
           'out base 0','Rb src base 200k|Rc high out 1k','双管复合开关，不含功耗和热限制。')
    define('DIGITAL_BJT','带偏置电阻三极管','C B E',dict(beta=gain(140),r=r(10000)),
           'R1 B x {r}|R2 x E {r}|Q1 C x E np|.model np NPN(BF={beta})',
           'out src 0','Rc high out 1k','等值串联与基极下拉偏置。')
    define('RELAY','继电器','COILA COILB COM NC NO',dict(coil=field('线圈电阻','Ω',70),pull=voltage('吸合阈值',3.5),ron=on(.1)),
           'Rcoil COILA COILB {coil}|Sopen COM NO COILA COILB sn|Sclose COM NC COILB COILA sc|'
           '.model sn SW(Ron={ron} Roff=1e9 Vt={pull} Vh=0.05)|.model sc SW(Ron={ron} Roff=1e9 Vt=-{pull} Vh=0.05)',
           'src 0 high spare out','Rspare spare 0 10k|'+load,'静态线圈吸合与触点互补，不含动作时间和续流。')
    define('SPDT','单刀双掷开关','A COM B',dict(ron=on(.1),side=bit('1 接 A，0 接 B')),
           'Ra A COM {sa}|Rb B COM {sb}','src out high',load,'选择接点后的稳态连接。')
    for kind,title in [('MUX','模拟多路选择器'),('ASPDT','模拟双掷开关')]:
        demo(kind,title,'A B SEL OUT GND',dict(ron=on(12),trip=voltage('切换阈值',2.5)),
             'Sa A OUT SEL GND s1|Sb B OUT GND SEL s2|Rsel SEL GND 1g|'
             '.model s1 SW(Ron={ron} Roff=1e10 Vt={trip} Vh=0.01)|.model s2 SW(Ron={ron} Roff=1e10 Vt=-{trip} Vh=0.01)',
             'high 0 src out 0',load,'两路互补选择，级数和逻辑域需另行核对。')
    define('SHUNT','可调分流基准','K REF A',dict(vref=voltage('基准电压',2.495),r=r(5)),
           'Bref K A I=max(0,v(REF,A)-{vref})/{r}|Ri REF A 1g',
           'out out 0','Rfeed src out 1k','分流基准钳位，只覆盖正向偏置。')
    demo('BOOST','升压转换器','IN GND OUT',dict(target=voltage('目标电压',5),start=voltage('启动阈值',1),r=r(.15)),
         'Breg x GND V=(0.5+0.5*tanh((v(IN,GND)-{start})/.02))*max({target},v(IN,GND))|Ro x OUT {r}|Ri IN GND 1meg',
         'src 0 out',load,'稳态行为模型，未建模能量传递或启动电流。')
    demo('PUMP','反相电荷泵','IN GND OUT',dict(r=r(45),ratio=field('转换比','倍',1,.1,4)),
         'B1 x GND V=-{ratio}*v(IN,GND)|Ro x OUT {r}|Ri IN GND 1meg','src 0 out',load,
         '稳态反相输出，不计算飞跨电容纹波和启动时序。')
    for k,t in [('IREG','恒流调节器'),('CRD','恒流二极管'),('LM334','可编程恒流源')]:
        define(k,t,'P N',dict(current=current(.001),knee=field('转折电压','V',.8,.01,100)),
            'B1 P N I={current}*tanh(v(P,N)/{knee})','src out',load,'正向压差与限流的静态近似。')
    demo('TIMER','定时器与脉冲发生器','VP GND OUT',dict(freq=freq(),duty=field('占空比','',.5,.01,.99)),
         'B1 OUT GND V=v(VP,GND)*(sin(6.283185307*time*{freq})>{cosine} ? 1 : 0)',
         'high 0 out',load,'指定占空比，未建模具体 555 的充放电比较器。',analysis=transient)
    define('CER','陶瓷谐振器','P N',dict(r=r(30),l=field('等效电感','H',.01),c=field('等效电容','F',1e-10)),
           'R1 P x {r}|L1 x y {l}|C1 y N {c}','src out',load,'串联谐振支路阶跃响应。',analysis='.tran 20n 50u 0 20n')
    for k,expr,other in [('AND','min(v(A,GND),v(B,GND))','high'),('OR','max(v(A,GND),v(B,GND))','0'),
                         ('NAND','min(v(A,GND),v(B,GND))','high'),('NOR','max(v(A,GND),v(B,GND))','0'),
                         ('XOR','abs(v(A,GND)-v(B,GND))','high')]:
        inner='0.5+0.5*tanh(('+expr+'-{trip})/0.05)'
        if k in ('NAND','NOR'):
            inner='1-('+inner+')'
        define(k,k+' 逻辑门','A B VP GND OUT',dict(trip=voltage('门限',2.5),r=r(25)),
            'B1 x GND V=v(VP,GND)*('+inner+')|Ro x OUT {r}|Ra A GND 1g|Rb B GND 1g',
            f'src {other} high 0 out',load,'二输入门静态电平，未建模传播延迟。')
    for k,t in [('BUFFER','逻辑缓冲器'),('TRISTATE','三态缓冲器'),('LEVEL','数字电平转换')]:
        define(k,t,'IN VP GND OUT',dict(trip=voltage('输入阈值',1.65),r=r(30),enabled=bit('输出使能')),
            'B1 x GND V=v(VP,GND)*(0.5+0.5*tanh((v(IN,GND)-{trip})/0.025))|Ro x OUT {rstate}|Ri IN GND 1g',
            'src high 0 out',load,'指定使能状态的电平转换。高阻由 1 GΩ 近似。')
    for k,t in [('DFF','D 触发器'),('COUNTER','二进制计数器'),('SHIFT','移位寄存器'),('DECODER','二线译码器')]:
        demo(k,t,'VP GND OUT',dict(freq=freq(2000),pattern=field('输入字节','',228 if k=='DECODER' else 165,0,255,True),bit=field('观察位','',0,0,2,True)),
             'Vstate state GND PWL({sequence})|B1 OUT GND V=v(VP,GND)*v(state,GND)',
             'high 0 out',load,'固定码型与理想时钟驱动的状态轨迹，只观察一个输出位。',analysis=transient)
    demo('LDR','光敏电阻','LUX P N',dict(r=r(10000)),
         'B1 P N I=v(P,N)*(1+v(LUX,N))/{r}|Ri LUX N 1g','src out 0','Rpull high out 1k',
         '光强使用归一化虚拟输入，阻值按反比例近似。')
    for k,t in [('PHOTOD','光电二极管'),('PHOTOT','光电三极管')]:
        demo(k,t,'LIGHT C E',dict(scale=field('光强转换系数','A/单位',.001,1e-9,1)),
             'B1 C E I=min(max(v(C,E),0)/10,max(0,v(LIGHT,E))*{scale})|Ri LIGHT E 1g',
             'src out 0','Rpull high out 1k','归一化光强转换为集电或光生电流。')
    for k,t,diff in [('RS485','RS-485 收发器',2),('CAN','CAN 收发器',1)]:
        demo(k,t,'TX VP GND A B',dict(diff=voltage('单端幅度',diff),trip=voltage('数字门限',1.65),r=r(20)),
             'B1 x GND V=v(VP,GND)/2+{diff}*tanh((v(TX,GND)-{trip})/.02)|'
             'B2 y GND V=v(VP,GND)/2-{diff}*tanh((v(TX,GND)-{trip})/.02)|Ra x A {r}|Rb y B {r}|Ri TX GND 1g',
             'src high 0 out b','Rterm out b 120','差分发送端口激励示意，不实现仲裁、共模失效或芯片内部总线状态。')
    for k,t in [('FUSE','保险丝'),('EFUSE','电子保险丝')]:
        define(k,t,'P N',dict(r=r(.1),open=bit('断开为 1',0)),'R1 P N {fused}','src out',load,
               '指定熔断前后状态，不能推断动作时间及脉冲耐量。')
    for k,t in [('MOV','压敏电阻'),('ESD','静电保护钳位')]:
        define(k,t,'P N',dict(vclamp=voltage('钳位拐点',3.3),r=r(5)),
               'B1 P N I=(max(v(P,N)-{vclamp},0)-max(-v(P,N)-{vclamp},0))/{r}|Ri P N 1g',
               'out 0','Rfeed src out 1k','双向静态钳位，不验证浪涌能量。',analysis='.dc Vdrive -5 5 .05')
    define('MOTOR','直流电机绕组','P N',dict(r=r(10),l=field('绕组电感','H',.002),emf=voltage('反电动势',.5)),
           'R1 P x {r}|L1 x y {l}|Vemf y N {emf}','src out','Rload out 0 5',
           '固定转速的绕组和反电动势，未模拟机械负载。',analysis=transient)
    for k,t in [('ISOURCE','受控电流源'),('ILOAD','电子负载')]:
        direction='GND OUT' if k=='ISOURCE' else 'OUT GND'
        demo(k,t,'CTRL OUT GND',dict(current=current(.002)),'B1 '+direction+' I={current}*max(0,v(CTRL,GND))/5|Ri CTRL GND 1g',
             'src out 0',load if k=='ISOURCE' else 'Rload high out 1k','按外部控制量设定电流，未约束电源顺从范围。')
    for k,t in [('SIN','正弦激励'),('PULSE','脉冲激励')]:
        expr='sin(6.28318530718*{freq}*time)' if k=='SIN' else '0.5+0.5*tanh(50*sin(6.28318530718*{freq}*time))'
        define(k,t,'OUT GND',dict(freq=freq(),amp=voltage('幅度',1),r=r(50)),'B1 x GND V={amp}*('+expr+')|R1 x OUT {r}',
            'out 0',load,'带输出阻抗的独立信号源。',analysis=transient)

    define('DIODE_ARRAY','双路串联二极管阵列','A1 K2 IO2 A3 K4 IO1',
           dict(vf=voltage('正向参考压降',.8),current=current(.01),n=field('理想因子','',1.6,.6,5),
           rs=field('串联电阻','Ω',.5,0,1e4),cj=field('每结零偏电容','F',1.5e-12,0,1e-6)),
           'D1 A1 IO1 md|D2 IO1 K2 md|D3 A3 IO2 md|D4 IO2 K4 md|'
           '.model md D(IS={isat} N={n} RS={rs} CJO={cj} TNOM=25)',
           '0 high out 0 high other','Rfeed src out 1k|Rother other 0 100k',
           '两个独立上下钳位通路。脚序需与实际制造商版本逐脚核对，不评价浪涌能量。',analysis='.dc Vdrive -2 7 .03')
    define('DUAL_NMOS','双路 N 沟道 MOSFET','S1 G1 D2 S2 G2 D1',
           dict(vth=voltage('阈值幅值',1.2),kp=field('跨导系数','A/V²',.15),rd=field('串联电阻','Ω',.5,0,1e5)),
           'M1 D1 G1 S1 S1 mm W=10u L=10u|M2 D2 G2 S2 S2 mm W=10u L=10u|'
           '.model mm NMOS(LEVEL=1 VTO={vth} KP={kp} RD={rd})','0 src other 0 0 out',
           'Rdrain high out 1k|Rother high other 1k','双通道一级静态模型，各体端与源极相连。未验证关断耦合或高速特性。')
    define('AUDIO_BTL','差分输入桥接音频功放','CTRL BYPASS INP INN VON VP GND VOP',
           dict(rf=field('等效反馈电阻','Ω',240000,1,1e9),rout=r(.2),threshold=voltage('使能门限',1.5),
                margin=voltage('摆幅余量',.2),rin=field('等效输入端阻抗','Ω',1,1e-4,1e6)),
           'Rb BYPASS GND 100k|Rctl CTRL GND 1g|Rin1 INP GND {rin}|Rin2 INN GND {rin}|'
           'Bdrv amp GND V=(0.5+0.5*tanh((v(CTRL,GND)-{threshold})/0.02))*min(max(0,v(VP,GND)-{margin}),'
           'max(-max(0,v(VP,GND)-{margin}),{rf}*v(INP,INN)/{rin}))|'
           'Bpos p GND V=(v(VP,GND)+v(amp,GND))/2|Bneg n GND V=(v(VP,GND)-v(amp,GND))/2|Rp p VOP {rout}|Rn n VON {rout}',
           'high byp pos 0 neg high 0 out','Rinput src pos 30k|Cb byp 0 1u|Rspk out neg 8',
           '以受限跨阻和差分桥接输出近似。未模拟 PWM、真实旁路偏置、效率或保护。')
    define('TESTPOINT','单端测试点','TIP',dict(r=field('等效输入电阻','Ω',1e9,1,1e15)),
           'Rext TIP 0 {r}','out','Rfeed src out 1k','仅演示外接仪器对参考地的输入负载。默认不作为零负载接线端。')
    fixture_only.add('TESTPOINT')
