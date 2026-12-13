"""Physical-package models assembled from local numeric primitives. AI supplies roles, never SPICE."""

import re

SCHEMES={}
ALIASES={
 'VCC':('VDD','VP','V+'),'GND':('VN','VSS','V-'),'CHRG':('CHG','/CHRG'),
 'CSN':('/CS','CS#','NCS'),'SDI':('DI','IO0'),'SDO':('DO','IO1'),
 'WP':('IO2','/WP','WP#'),'HOLD':('IO3','/HOLD','HOLD#'),'CLK':('SCLK',),
 'VIN':('IN',),'EN':('CE','ENABLE'),'BOOT':('BS','BST'),'LX':('SW','PH'),
 'FB':('VSENSE','VFB'),'EP':('EPAD','POWERPAD','EXPOSEDPAD'),
 'IP':('IN+','POS','VIN+'),'IM':('IN-','NEG','VIN-'),'RESETN':('NRESET','/RESET'),
 'XI':('OSC1','XIN','X1'),'XO':('OSC2','XOUT','X2')
}


def port_for(kind,symbol,number):
    from .pin_reader import pin_name
    x=pin_name(symbol)
    spec=SCHEMES[kind]
    if x in spec['ports']:
        return x
    if kind=='CRYSTAL4':
        if x in ('GND','G','CASE') and number in ('2','4'):
            return 'CASE'+number
        if x in ('1','3') and number==x:
            return 'XI' if x=='1' else 'XO'
    if kind=='MOS_P9' and x in ('S','D') and number in set('12356789'):
        return x+number
    for role in spec['ports']:
        if x in ALIASES.get(role,()):
            return role
    return None


def register(define,field,types):
    def V(name,x):return field(name,'V',x,.001,100)
    def R(name,x):return field(name,'Ω',x,1e-6,1e14)
    def C(name,x):return field(name,'F',x,1e-17,1)
    def bit(name,x):return field(name,'',x,0,1,True)
    def package(kind,title,ports,fields,blocks,nodes,fixture,scope,*,analysis='.dc Vdrive 0 5 .025',observe='out',
                required=(),ignored=(),bench_fields=()):
        if kind in ('CHARGE5','BUCK6','SHUNT11','MONITOR10'):
            fields['cpin']=field('AI 附加端口电容（0 关闭）','F',2e-12,0,1e-6)
        body='|'.join(text for _,_,text in blocks)
        define(kind,title,ports,fields,body,nodes,fixture,scope,analysis=analysis,observe=observe)
        SCHEMES[kind]=dict(ports=ports.split(),required=list(required),ignored=list(ignored),
            bench_fields=list(bench_fields),blocks=[dict(op=op,label=label,lines=text.split('|')) for op,label,text in blocks])
    package('SENSOR_BUS9','数字传感器 · 供电与双线接口','SDA ADDR ALERT SCL VCC RESETN R GND EP',
        dict(vdd=V('工作点供电',3.3),iq=field('工作点电流','A',.0006,1e-12,.2),
             cpin=C('引脚假设电容',5e-12),rin=R('假设输入阻抗',1e9),pull=R('台架上拉',4700),
             ron=R('开漏导通假设电阻',30),sda_low=bit('假设 SDA 下拉',0),scl_low=bit('假设 SCL 下拉',0)),
        [('bias','指定工作点的电源等效负载','Rrail VCC GND {rbias}'),
         ('logic','保留未建模端口的高阻边界','|'.join('Rkeep'+str(j)+' '+role+' GND 1e12' for j,role in
             enumerate('SDA SCL RESETN ALERT ADDR R EP'.split())))],
        'out 0 alert clock vp vp 0 0 0','Vcc vp 0 {vdd}|Rpull src out {pull}|Rclock vp clock {pull}',
        '仅模拟指定模式下的电源域及手册支持的输入负载。开漏状态由使用者指定。不生成 I²C 帧，不预测温湿度或告警动作。',
        required=('iq','vdd'),ignored=('ALERT','ADDR','RESETN','SCL','SDA'),bench_fields=('pull',),
        analysis='.tran 1n 1u 0 1n')
    # PROG is a physical source of current. Its external resistor and the battery are never baked into the IC.
    package('CHARGE5','五脚线性充电器 · 外部 PROG','CHRG GND BAT VCC PROG',
        dict(target=V('浮充电压',4.2),kprog=field('恒流设定系数','V',1000,1,1e5),
             vprog=V('PROG 偏压',1),head=V('假设压差',.2),rout=R('恒压段假设电阻',.1),
             ron=R('指示脚下拉电阻',20),ratio=field('指示脚释放电流比例','',.1,.001,.99),
             rprog=R('台架外接 PROG 电阻',5100)),
        [('program','PROG 偏压与编程电流取样',
          'Bprog drv GND V=min({vprog},max(0,v(VCC,GND)-{head}))|Vsense drv PROG 0'),
         ('charge','输入到电池的恒流及恒压过渡',
          'Bset setting GND V=max(0,i(Vsense))*{kprog}/{vprog}|'
          'Bcur current GND V=min(v(setting,GND),max(0,(min({target},v(VCC,GND)-{head})-v(BAT,GND))/{rout}))|'
          'Bbat VCC BAT I=v(current,GND)'),
         ('open_drain','充电指示开漏端，释放条件为假设',
          'Bled CHRG GND I=v(CHRG,GND)*(1e-12+0.5*(1+tanh((v(current,GND)-max(1e-6,{ratio}*v(setting,GND)))/1e-7))/{ron})')],
        'lamp 0 cell high prog','Rprog prog 0 {rprog}|Rlamp high lamp 10k|Vmeas cell src 0|Bvalue out 0 V=i(Vmeas)',
        '仅限外置 PROG 电阻、5 V 输入下恒流到恒压段和充电指示。未实现预充、终止锁存、热限制或电池动态。电阻只在台架中使用。',
        analysis='.dc Vdrive 3.1 4.4 .002',required=('target','kprog'),bench_fields=('rprog',))
    package('BUCK6','六脚同步降压 · 平均模型','BOOT GND FB EN VIN LX',
        dict(vref=V('反馈基准',.6),gain=field('假设直流环路增益','V/V',2e4,1,1e6),drop=V('最大占空等效压差',.15),
             threshold=V('使能门限',1.2),rout=R('输出级等效电阻',.1),upper=R('台架反馈上臂',100000),lower=R('台架反馈下臂',22100),
             inductance=field('台架外接电感','H',4.7e-6,1e-10,10),load=R('台架负载',100)),
        [('enable','使能门控','Ben active GND V=0.5*(1+tanh((v(EN,GND)-{threshold})/0.025))|Ren EN GND 1e9'),
         ('detector','从实际 FB 脚取样','Berror err GND V={gain}*({vref}-v(FB,GND))|Rfb FB GND 1e12'),
         ('step_down','平均开关节点及近似输入电流',
          'Bdrive drv GND V=v(active,GND)*min(max(0,v(err,GND)),max(0,v(VIN,GND)-{drop}))|'
          'Rdrive drv LX {rout}|Bin VIN GND I=max(0,v(drv,GND)*v(drv,LX)/{rout})/max(0.1,v(VIN,GND))'),
         ('input_rc','自举端只保留高阻负载','Rboot BOOT LX 1e10')],
        'boot 0 fb src src lx','Rhigh out fb {upper}|Rlow fb 0 {lower}|Lext lx out {inductance}|Rload out 0 {load}|Cbs boot lx 100n',
        '只评估使能、输入余量、实际外接分压和降压区稳态。LX 为平均值。自举端高阻，未建模环路补偿、开关纹波、限流、反灌和启动。',
        required=('vref',),bench_fields=('upper','lower','inductance','load'))
    package('SHUNT11','受电控制器 · 内部稳压与 PG','VCC CFG2 CFG3 DP DM CC2 CC1 VBUS CFG1 PG GND',
        dict(target=V('内部钳位电压',3.3),reset=V('上电门限',2.4),rz=R('假设钳位动态电阻',2),
             ron=R('PG 假设下拉电阻',30),valid=bit('外部指定协议成功状态',0),rin=R('检测端输入电阻',1e8),
             cap=C('台架外接去耦',1e-6),rfeed=R('台架串联电阻',1000),bus=V('台架输入电压',5)),
        [('shunt','内部并联吸收，禁止向外供电','Bsh VCC GND I=max(0,(v(VCC,GND)-{target})/{rz})'),
         ('detector','VDD 门限和 VBUS 取样','Bready ok GND V={valid}*0.5*(1+tanh((v(VCC,GND)-{reset})/.005))|Rsense VBUS GND {rin}'),
         ('open_drain','PG 低有效，协议结果由用户给定','Bpg PG GND I=v(PG,GND)*(1e-12+v(ok,GND)/{ron})'),
         ('logic','配置端和数据端只保留高阻边界','|'.join('Rpin'+str(j)+' '+n+' GND 1e12' for j,n in enumerate('CFG1 CFG2 CFG3 DP DM CC1 CC2'.split())))],
        'out cfg2 cfg3 dp dm cc2 cc1 sense cfg1 pg 0',
        'Rfeed src out {rfeed}|Cdec out 0 {cap}|Rbus src sense 10k|Rcfg cfg1 0 24k|Rpull high pg 10k',
        '只试算内部并联稳压、门限和外部指定状态下的 PG 开漏输出。协议、CC 方向、CFG 档位和数据行为未实现。绝不自动认定协商成功。',
        analysis='.tran 10u 50m 0 10u',required=('target',),ignored=('CFG1','CFG2','CFG3','CC1','CC2','DP','DM'),
        bench_fields=('cap','rfeed','bus'))
    package('RHEOSTAT6','六脚数字变阻器 · 固定码','VCC GND SCL SDA B W',
        dict(r=R('端到端电阻',10000),rw=R('滑臂电阻',100),code=field('设定码','',63,0,127,True),cin=C('总线输入电容',5e-12),
             rin=R('数字端输入阻抗',1e8),iq=field('假设静态电流','A',1e-6,0,.1)),
        [('wiper','固定码滑臂与端点串联','Rw W x {rw}|Rtap x B {rtap}'),
         ('bias','单电源负载近似','Biq VCC GND I={iq}*min(1,max(0,v(VCC,GND)/2))'),
         ('logic','I²C 输入负载','Rscl SCL GND {rin}|Rsda SDA GND {rin}|Cscl SCL GND {cin}|Csda SDA GND {cin}')],
        'high 0 high high 0 out','Rfeed src out 10k',
        '仅模拟通电后的固定 7 位码和总线负载。不会响应 I²C 写入，不含上电复位和滑臂非线性。',
        required=('r','rw'),ignored=('SCL','SDA'))
    package('MONITOR10','十脚差分监测器 · 采样与告警','A1 A0 ALERT SDA SCL VS GND VBUS IM IP',
        dict(bits=field('分辨率','bit',16,2,23,True),ref=V('双极性满量程幅值',.08192),trip=V('假设告警门限',.05),
             rin=R('差分输入阻抗',1e7),rbus=R('总线电压输入阻抗',1e7),ron=R('告警等效下拉电阻',30),
             cin=C('数字输入电容',5e-12)),
        [('sense','差分量化及限幅','Rsh IP IM {rin}|Rbus VBUS GND {rbus}|Bcode code GND V=max(-{half},min({pos_max},floor(v(IP,IM)/{lsb}+0.5)))'),
         ('detector','按量化结果与给定门限比较','Btrip trip GND V=(v(VS,GND)>2.7)*(v(code,GND)*{lsb}>={trip})'),
         ('open_drain','ALERT 开漏输出','Balert ALERT GND I=v(ALERT,GND)*(1e-12+v(trip,GND)/{ron})'),
         ('logic','地址和串行端高阻负载','Ra A1 GND 1e10|Rb A0 GND 1e10|Rsda SDA GND 1e10|Rscl SCL GND 1e10|Csda SDA GND {cin}|Cscl SCL GND {cin}')],
        '0 0 out high high high 0 high 0 src','Rpull high out 4.7k',
        '仅限单次分流量化和假设已配置的正向告警。串行端不应答，未实现寄存器、采样时序和功率计算。',
        analysis='.dc Vdrive -.1 .1 .00025',required=('bits','ref'),ignored=('SCL','SDA','A0','A1'))
    for ep in (False,True):
        package('SPI9' if ep else 'SPI8','SPI 存储器 · 关断输入负载'+('与焊盘' if ep else ''),
            'CSN SDO WP GND SDI CLK HOLD VCC'+(' EP' if ep else ''),
            dict(cin=C('数字输入电容',6e-12),rin=R('假设输入阻抗',1e9),rdrive=R('台架驱动电阻',1000),cout=C('假设输出电容',8e-12)),
            [('input_rc','片选、时钟和数据输入端容性负载','|'.join(
                f'Ci{j} {k} GND {{cin}}|Ri{j} {k} GND {{rin}}' for j,k in enumerate('CSN WP SDI CLK HOLD'.split()))),
             ('logic','非选中状态的高阻输出与电源','Rdo SDO GND {rin}|Cdo SDO GND {cout}|Rvp VCC GND 1e12'+('|Rep EP GND 1e12' if ep else ''))],
            'vp dout vp 0 0 out vp vp'+(' 0' if ep else ''),'Vcc vp 0 3.3|Rsrc src out {rdrive}',
            '仅建模片选无效时的输入负载与高阻输出。不响应时钟指令、读写、擦除或忙状态。焊盘处理需独立核对。',
            analysis='.tran .25n 100n 0 .25n',required=('cin',),ignored=('SDO','CSN'),bench_fields=('rdrive',))
    package('CRYSTAL4','四脚无源晶体 · 含外壳','XI CASE2 XO CASE4',
        dict(types['XTAL_F']['fields'],ccase=C('每侧假设对壳电容',1e-13)),
        [('crystal','串联运动支路和静电容','Rmot XI u {r}|Lmot u v {leq}|Cmot v XO {c}|Csh XI XO {c0}'),
         ('capacitor','两侧到外壳的寄生电容','Cc1 XI CASE2 {ccase}|Cc2 XO CASE4 {ccase}')],
        'src 0 out 0','Rload out 0 1k','只近似串联谐振点，外壳脚应同接地。未验证起振裕量、容差、驱动功率与频偏。',
        analysis='.tran 2n 8u 0 2n',required=('freq',))
    package('MOS_P9','多焊盘 P 沟道 MOS · 静态','S1 S2 S3 G D5 D6 D7 D8 D9',
        dict(types['PMOS']['fields'],lead=R('单焊盘串联电阻',.001)),
        [('mos','单管沟道与本体','M1 d G s s mm W=10u L=10u|.model mm PMOS(LEVEL=1 VTO={signed_vth} KP={kp} RD={rd})'),
         ('resistor','同极性焊盘分别接入核心节点','|'.join(f'Rp{i} {k} {k[0].lower()} {{lead}}' for i,k in enumerate('S1 S2 S3 D5 D6 D7 D8 D9'.split())))],
        'high high high src out out out out out','Rload out 0 100',
        '源极、漏极各焊盘分开引出。只检查一级静态转移，需核实裸露焊盘归属和同极性引脚等电位。',
        required=('vth',))


# A *recognized* function may drive local primitives. Names, expressions and circuit IDs are not public text.
FLAVORS={'RAIL_LOAD':('SENSOR_BUS9',),'PROG_CHARGER':('CHARGE5',),'REG_FB':('BUCK6',),'VDD_SHUNT':('SHUNT11',),
         'POT':('RHEOSTAT6',),'SIGNED_ADC':('MONITOR10',),'INTERFACE':('SPI8','SPI9'),
         'XTAL_F':('CRYSTAL4',),'PMOS':('MOS_P9',)}
MAIN={'SENSOR_BUS9':'bias','CHARGE5':'charge','BUCK6':'step_down','SHUNT11':'shunt','RHEOSTAT6':'wiper',
      'MONITOR10':'sense','SPI8':'logic','SPI9':'logic','MOS_P9':'mos','CRYSTAL4':'crystal'}


def synthesize(kind,proof,mapping):
    """Synthesize extra leakage/capacitance branches from verified functional units.

    Any generated I/O equivalent is high impedance. Only locally defined power/drive stages can source current.
    """
    ports=SCHEMES[kind]['ports']
    reverse={number:role for role,number in mapping.items()}
    allowed={'SENSOR_BUS9':{'SDA','SCL','ADDR','RESETN'},'SHUNT11':{'CFG1','CFG2','CFG3','CC1','CC2','DP','DM'},
             'CHARGE5':{'CHRG'},'BUCK6':{'EN','FB'},'RHEOSTAT6':{'SCL','SDA'},
             'MONITOR10':{'A1','A0','ALERT','SCL','SDA'},'SPI8':{'CSN','SDO','WP','SDI','CLK','HOLD'},
             'SPI9':{'CSN','SDO','WP','SDI','CLK','HOLD'}}.get(kind,set())
    used=[];wires=[];seen=set()
    for b in proof.get('blocks',[]):
        if b['op'] not in ('input_rc','logic','enable','open_drain','detector') or 'GND' not in ports:
            continue
        for n in b['pins']:
            terminal=reverse.get(n)
            if terminal not in allowed or terminal in seen:
                continue
            claim=proof.get('pins',{}).get(n)
            if not claim or claim['state']!='row' or port_for(kind,claim['name'],n)!=terminal:
                continue
            # Additional loading is optional and reported separately from datasheet-specified loads.
            # No second input capacitance on a pin already covered by the core recipe.
            if kind in ('SPI8','SPI9') or kind in ('RHEOSTAT6','MONITOR10') and terminal in ('SCL','SDA'):
                continue
            seen.add(terminal)
            op='pin_cap'
            if kind=='SENSOR_BUS9':
                support=bool(re.search(r'open[- ]?drain|开漏',b['quote'],re.I) and terminal in b['quote'].upper())
                op='open_drain' if support and b['op']=='open_drain' and terminal in ('SDA','SCL') else 'input_rc'
            wires.append(dict(op=op,port=terminal,reference='GND'))
            used.append(dict(port=terminal,op=b['op'],number=n,line=b['line'],page=b['page']))
    return dict(branches=wires,origins=used)


def extra_lines(kind,params,network):
    """Validate again on every compile and on restoration. The data language has no SPICE escape."""
    if not network:
        return []
    if not isinstance(network,dict) or kind not in SCHEMES or 'cpin' not in params:
        raise ValueError('当前模型不允许附加组合支路。')
    wires=network.get('branches')
    if not isinstance(wires,list) or not 1<=len(wires)<=16:
        raise ValueError('组合支路数量错误。')
    seen=set()
    generated=[]
    for w in wires:
        if not isinstance(w,dict) or set(w)!={'op','port','reference'} or w['op'] not in ('pin_cap','open_drain','input_rc') or w['reference']!='GND':
            raise ValueError('未登记的组合器件或参考端。')
        terminal=w['port']
        if (not isinstance(terminal,str) or terminal not in SCHEMES[kind]['ports'] or
                terminal=='GND' or terminal in seen or 'GND' not in SCHEMES[kind]['ports']):
            raise ValueError('组合支路引脚无效或重复。')
        seen.add(terminal)
        if w['op']!='pin_cap':
            if kind!='SENSOR_BUS9' or terminal not in ('SDA','SCL','ADDR','RESETN'):
                raise ValueError('功能与端口不相容。')
            generated.append(f"Rin{terminal} {terminal} GND {params['rin']:.15g}")
            if w['op']=='open_drain':
                if terminal not in ('SDA','SCL'):
                    raise ValueError('开漏功能只能接在已核对的总线端。')
                flag=params[terminal.lower()+'_low']
                generated.extend([f'Bctl{terminal} en{terminal} GND V={flag:.15g}*(v(VCC,GND)>0.1)',
                    f'Sod{terminal} {terminal} GND en{terminal} GND sw{terminal}',
                    f".model sw{terminal} SW(Ron={params['ron']:.15g} Roff=1e12 Vt=.5 Vh=.01)"])
    if not params['cpin']:
        return generated
    return generated+[f"Cauto{j} {role} GND {params['cpin']:.15g}" for j,role in enumerate(sorted(seen))]


def choose_scheme(g,p,e,proof):
    from .inventory import pin_plan
    for kind in FLAVORS.get(e['kind'],()):
        spec=SCHEMES[kind]
        if len(p['nets'])!=len(spec['ports']) or not all(k in e.get('params',{}) for k in spec['required']):
            continue
        plan=pin_plan(g,p['id'],kind,proof=proof)
        if set(plan['mapping'])!=set(plan['ports']):
            continue
        return kind,plan
    return None,None


def scoped_issues(kind,entry,plan):
    """A physical pin list alone never upgrades a function-only block to a complete IC."""
    if kind not in SCHEMES:
        return []
    spec=SCHEMES[kind]
    issues=[]
    if spec['ignored']:
        issues.append('仅建模部分功能，以下端口没有完整的协议或状态行为。'+'、'.join(spec['ignored'])+'。可在组合台架中试算，不能作为完整芯片绑定。')
    if kind in ('MOS_P9','CRYSTAL4'):
        proof=entry.get('pin_proof',{}).get('pins',{})
        if any(n not in proof or proof[n]['state']!='row' for n in plan['mapping'].values()):
            issues.append('尚无可独立核对的完整焊盘功能表，不能只按脚号猜测外壳或散热焊盘。')
    elif plan['audit']['matched']!=len(plan['ports']):
        issues.append('手册未逐脚印证整个封装，请复核缺失脚、合并行、功能名和封装版本。')
    if not entry.get('assembly'):
        issues.append('需先选择带来源的封装组合草稿，不能以默认参数替换完整芯片。')
    if entry.get('grade') in ('ai_lead','ai_partial','default') or entry.get('family_only'):
        issues.append('该封装缺少完整订货型号的依据，仅可供分项试算。')
    if entry.get('pin_proof',{}).get('rejected') and plan['audit']['matched']<len(plan['ports']):
        issues.append('引脚表仍有未定位的原文，不能补猜脚序。')
    if entry.get('assembly') and not entry['assembly'].get('core_verified') and kind not in ('MOS_P9','CRYSTAL4'):
        issues.append('主功能缺少与手册和脚序一致的依据，尚不允许绑定。')
    return issues


def make_package(g,p,original,proof):
    from copy import deepcopy
    from .templates import TYPES
    kind,plan=choose_scheme(g,p,original,proof)
    if not kind:
        return None
    e=deepcopy(original)
    e.pop('id',None)
    spec=SCHEMES[kind];defaults=TYPES[kind]['fields']
    e['kind']=kind
    e['source']='封装组合 · '+original['source']
    e['mapping']=plan['mapping']
    e['params']={k:v for k,v in original['params'].items() if k in defaults}
    e['pin_proof']=proof
    e['derived_from']=original['id']
    warnings=e.setdefault('warnings',[])
    e['field_sources']={k:v for k,v in e.get('field_sources',{}).items() if k in defaults}
    if kind=='BUCK6':
        lx=plan['physical'][plan['mapping']['LX']]['net']
        output=e.get('feedback',{}).get('output')
        links=[q for q in g['parts'] if len(q['nets'])==2 and set(q['nets'])=={lx,output}]
        if len(links)==1:
            from .consistency import value
            try:
                val=value(links[0]['value'],'L')
                if defaults['inductance']['min']<=val<=defaults['inductance']['max']:
                    e['params']['inductance']=val
                    e['field_sources']['inductance']='原图外接电感 '+links[0]['ref']
            except (ValueError,KeyError,TypeError):
                pass
        if not output:
            e.setdefault('conflicts',[]).append('此电路的反馈分压无法确认，台架外围只用于演示。')
    if kind=='SHUNT11' and (e.get('rail_notes') or {}).get('power_on_reset'):
        e['params']['reset']=e['rail_notes']['power_on_reset']['value']
        e['field_sources']['reset']='手册复位门限典型列'
    if kind in ('SPI8','SPI9'):
        warnings.append('片选无效为台架假设，不会返回存储内容。')
    if kind=='CHARGE5' and not e.get('programming'):
        warnings.append('未定位原图 PROG 电阻，台架只作趋势测试。')
    blocks=[]
    for spec_block in spec['blocks']:
        op=spec_block['op']
        sources=[b for b in proof.get('blocks',[]) if b['op']==op]
        blocks.append(dict(op=op,label=spec_block['label'],basis='AI 手册建议' if sources else '本机等效假设',
                           evidence=sources[:3],elements=[line.split()[0] for line in spec_block['lines'] if not line.startswith('.')]))
    network=synthesize(kind,proof,plan['mapping'])
    if kind=='SENSOR_BUS9' and not any(w['port']=='SDA' for w in network['branches']):
        return None
    if network['branches'] and 'cpin' in defaults:
        e['network']=network
        warnings.append('AI 建议的输入或开漏端另加可编辑的假设引脚电容，数值未在手册中确认。')
    signal={'SENSOR_BUS9':{'VCC','GND'},'CHARGE5':{'VCC','BAT','PROG'},'BUCK6':{'VIN','LX','FB'},'SHUNT11':{'VCC'},
            'RHEOSTAT6':{'B','W'},'MONITOR10':{'IP','IM'}}.get(kind,set())
    concepts={'charge':r'恒流|充电|charg(?:e|ing)|constant current','step_down':r'feedback|buck|降压|反馈',
              'shunt':r'并联稳压|shunt|并联调节','sense':r'shunt|差分|采样|sense','wiper':r'wiper|resistor|电阻|滑臂',
              'logic':r'data|clock|input|时钟|输入','bias':r'supply|power|电源|VDD',
              'crystal':r'xtal|crystal|晶体','mos':r'MOS|gate|漏极'}
    supported=any(b['op']==MAIN[kind] and bool(re.search(concepts[b['op']],b['quote'],re.I))
                  and all(plan['mapping'].get(k) in b['pins'] for k in signal) for b in proof.get('blocks',[]))
    e['assembly']=dict(blocks=blocks,core_verified=supported,bench_fields=spec['bench_fields'],
                incomplete=spec['ignored'],base_kind=original['kind'],origin=original['source'])
    warnings.append('外部台架元件不写入芯片子电路。其他工作模式、极限和完整功能需要另外验证。')
    return e



def prepare_choices(store,g,part,report,*,read_pins=False,refresh=False,replacement=False):
    """Use one pin-table request per public identity. Only the server creates evidence IDs."""
    from .pin_reader import research_pins
    from .recommend import recommendations,source_revisions,operating_notes
    from .inventory import identity
    from .evidence import now
    entries=report['entries']
    proof={}
    if read_pins and not replacement and not any(e.get('prior') for e in entries):
        proof=research_pins(store,part,report,refresh)
        report['pin_proof']=proof
        report['log'].append(dict(source='AI 封装与功能核对',time=now(),
            state='hit' if proof.get('pins') else 'unconfirmed',detail=proof.get('message') or
                  f"已定位 {len(proof.get('pins',{}))} 条脚号记录，提出 {len(proof.get('blocks',[]))} 个功能。"))
    source_revisions(store.folder,entries)
    package=None
    if not replacement and not any(e.get('prior') for e in entries):
        for entry in entries:
            if entry.get('params') and entry.get('grade')!='default':
                package=make_package(g,part,entry,proof)
                if package:
                    entries.insert(0,package)
                    break
    for e in entries:
        if not e.get('params') and not e.get('vendor'):
            continue
        if proof:
            e['pin_proof']=proof
        e['recommendations']=recommendations(part,e,entries)
        if not replacement:
            operating_notes(g,part,e['kind'],e['recommendations'])
            for suggestion in e['recommendations'].values():
                if suggestion.get('application_gap') and suggestion['application_gap'] not in e.get('warnings',[]):
                    e.setdefault('warnings',[]).append(suggestion['application_gap'])
            for key,rc in e['recommendations'].items():
                if rc['conflict'] and key in e.get('params',{}) and key not in e.get('conflict_fields',[]):
                    e.setdefault('conflict_fields',[]).append(key)
                    e.setdefault('conflicts',[]).append(rc['label']+' 在多个候选中存在差异，请确认工况和取值。')
        body={k:v for k,v in e.items() if k!='id'}
        e['id']=store.put('evidence',dict(identity=identity(part),entry=body,query=report['query'],replacement=replacement))
    if package:
        report['assembly']=package['assembly']
    if entries and entries[0].get('conflicts'):
        report['status']='conflict'
    return report



def refresh_externals(g,part,entry):
    """Re-read graph-dependent values if the same evidence is used in a different design."""
    from .research import feedback_network,programmed_resistor,shunt_network
    kind=entry['kind']
    if kind=='BUCK6':
        entry['feedback']=feedback_network(g,part)
    if kind=='CHARGE5':
        entry['programming']=programmed_resistor(g,part)
    if kind=='SHUNT11':
        entry['shunt_network']=shunt_network(g,part)
