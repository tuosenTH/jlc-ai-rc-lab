"""Evidence-bound functional models. No language-model text is executed as SPICE."""
import math
import re
from solver import solve_deck

FAMILIES={
'R':('电阻','贴片电阻'),'C':('电容','贴片电容(MLCC)'),'L':('电感与磁性元件','功率电感|一体成型电感'),
'D':('二极管','肖特基二极管|开关二极管|整流二极管'),'Q':('双极型三极管','三极管(BJT)'),
'M':('场效应管与功率管','场效应管(MOSFET)'),'OP':('运算放大器','运算放大器'),
'COMP':('比较器与基准','比较器'),'SW':('开关与机电元件','轻触开关'),
'LDO':('电源管理','线性稳压器(LDO)'),'OSC':('定时与振荡','有源晶振'),
'LOGIC':('数字逻辑','反相器'),'NTC':('传感与光电','NTC热敏电阻'),
'ADC':('接口与转换','模数转换芯片ADC'),'PTC':('保护器件','自恢复保险丝'),
'BAT':('电源、激励与负载','扬声器/喇叭'),'CONN':('连接与测量','排针')}
SCALE={'':1,'k':1e3,'K':1e3,'M':1e6,'G':1e9,'m':1e-3,'u':1e-6,'n':1e-9,'p':1e-12}
def quantity(raw,unit):
    raw=str(raw).strip().replace('μ','u').replace('µ','u').replace(' ','').replace('−','-')
    m=re.fullmatch(r'([+-]?\d+(?:\.\d*)?(?:[eE][+-]?\d+)?)([GMKkmunp]?)'+re.escape(unit),raw)
    if not m:raise ValueError('单位或格式待核：'+raw+' / '+unit)
    v=float(m[1])*SCALE[m[2]]
    if not math.isfinite(v):raise ValueError('无效值')
    return v
def family(p):
    # A PDF template identifies a family, not a specific technology or package.
    if p.get('manual_only'):
        return next((k for k,(name,_) in FAMILIES.items() if p['category']==name),None)
    return next((k for k,(_,cats) in FAMILIES.items() if p['category'] in cats.split('|')),None)

def design(p):
    k=family(p);a=p['attrs'];evidence={}
    def field(*keys):
        key=next((x for x in keys if a.get(x) not in ('','-',None)),None)
        if key is None:raise ValueError('缺少 '+' / '.join(keys))
        evidence[key]=a[key];return a[key]
    def q(key,unit):return quantity(field(key),unit)
    if not re.fullmatch(r'(?:C\d+|PDF_[A-F0-9]{16})',p['code']):raise ValueError('模型来源标识无效')
    name='DS_'+p['code'];ports='P N';vectors=['out'];op='.op';measure='last';native=None
    test=['Itest 0 out 1u','X1 out 0 '+name]
    if k in ('R','BAT','PTC'):
        val=q({'R':'阻值','BAT':'阻抗','PTC':'初始态阻值(Rmin)'}[k],'Ω')
        if val<=0:raise ValueError('等效阻值必须为正')
        body=[f'R1 P N {val:.14g}'];target=val*1e-6;metric='1 μA 下的等效端电压 / V'
        scope={'R':'标称电阻，忽略温升与容差','BAT':'标称阻抗的单频电负载近似，测试取 1 kHz；不代表直流音圈电阻或声压','PTC':'冷态最小电阻边界；热跳闸过程待测'}[k]
        if k=='BAT':test[0]='Itest 0 out AC 1u';op='.ac lin 1 1000 1000';measure='mag'
    elif k in ('C','L'):
        v=q('容值','F') if k=='C' else q('电感值','H')
        body=[f'{k}1 P N {v:.14g}'];test[0]='Itest 0 out AC 1u'
        if k=='C':test.append('Rdc out 0 1e15')
        target=1e-6/(2*math.pi*1000*v) if k=='C' else 1e-6*2*math.pi*1000*v
        metric='1 kHz、1 μA 下的端电压幅值 / V';op='.ac lin 1 1000 1000';measure='mag'
        scope='理想小信号标称值；ESR、偏压降容与磁芯饱和未表征'
    elif k=='D':
        vf,amp=field('正向压降(Vf)').split('@');v=quantity(vf,'V');i=quantity(amp,'A')
        if not 0<v<3 or not 0<i<150:raise ValueError('正向工作点待核')
        current=i/math.expm1(v/(1.3*8.617333262e-5*298.15))
        native=[f'.model GENERATED D (IS={current:.12g} N=1.3 TNOM=25)']
        ports='A K';body=['D1 A K localD',native[0].replace('GENERATED','localD')]
        test[0]=f'Itest 0 out {i:g}';target=v;metric='列示电流下正向压降 / V'
        scope='正向单点拟合，N=1.3 为假设；未验证反向恢复、击穿及结电容'
    elif k=='Q':
        pol=field('晶体管类型').strip().upper()
        if pol not in ('NPN','PNP'):raise ValueError('仅支持单管')
        gain=quantity(field('直流电流增益(hFE@Ic,Vce)','直流电流增益(hFE)').split('@')[0],'')
        if not 1<gain<5000:raise ValueError('电流增益待核')
        sign=1 if pol=='NPN' else -1
        native=[f'.model GENERATED {pol} (BF={gain:g} IS=1e-15 TNOM=25)']
        ports='C B E';body=['Q1 C B E localQ',native[0].replace('GENERATED','localQ')]
        test=[f'Vc out 0 {sign*2}',f'Ib 0 base {sign*1e-6}','X1 out base 0 '+name]
        vectors=['vc#branch'];measure='gain';target=gain;metric='正向放大区电流增益'
        scope='hFE 作 BF 近似；测试台 |VCE|=2 V、|IB|=1 μA，IS 为假设。饱和、频响及原厂偏置条件待独立验证'
    elif k=='M':
        rv,gate=field('导通电阻(RDS(on))').split('@');ron=quantity(rv,'Ω');vg=abs(quantity(gate,'V'));qty=field('数量')
        if qty not in ('1个N沟道','1个P沟道'):raise ValueError('仅支持单个沟道')
        sg=1 if 'N' in qty else -1
        ports='D G S';body=[f'Bch D S I=V(D,S)*(({sg}*V(G,S)>{vg*.99:g}) ? {1/ron:.14g} : 1e-12)']
        test=[f'Vg gate 0 {sg*vg:g}',f'Itest 0 out {sg*.001:g}','X1 out gate 0 '+name]
        target=sg*.001*ron;metric='列示栅压下 1 mA 的等效压降 / V';scope='仅验证 RDS(on)；开关点为测试假设，忽略体二极管、栅电荷及开关损耗'
    elif k=='OP':
        gbw=q('增益带宽积(GBW)','Hz');a0=100000;ports='PLUS MINUS OUT REF'
        body=[f'Egain internal REF PLUS MINUS {a0}','Rp internal pole 1k',f'Cp pole REF {a0/(2*math.pi*1000*gbw):.14g}','Ebuf OUT REF pole REF 1']
        test=['Vin in 0 AC 1','X1 in 0 out 0 '+name];op=f'.ac lin 1 {gbw:g} {gbw:g}';measure='mag';target=1
        metric='GBW 频率处开环增益 / V/V';scope='单通道单极点小信号近似，假设 A0=100 dB；未建模压摆率、削顶与多极点'
    elif k=='COMP':
        typ=field('输出类型');oc=any(t in typ for t in ['开集','开漏','集电极开','漏极开'])
        if not oc and '推挽' not in typ:raise ValueError('输出级需核实')
        ofs=q('输入失调电压(Vos)','V');ports='PLUS MINUS OUT VDD VSS';logic=f'V(PLUS,MINUS)>{ofs:g}'
        body=[f'Bpull OUT VSS I=V(OUT,VSS)*(({logic}) ? 1e-12 : 1)'] if oc else [f'Bcmp OUT VSS V=(({logic}) ? V(VDD,VSS) : 0)']
        test=['Vcc hi 0 5','Vref ref 0 1','Vin in 0 0','Rpull hi out 10k','X1 in ref out hi 0 '+name]
        op='.dc Vin 0.9 1.1 0.0001';vectors=['in','out'];measure='threshold';target=1+ofs;metric='等效翻转输入电压 / V'
        scope='取正失调边界，理想化 5 V 测试电源与输出级，未表征传播延迟及迟滞'
    elif k=='SW':
        schema=field('电路结构')
        if '常开' not in schema or '单刀单掷' not in schema:raise ValueError('仅支持常开 SPST')
        ports='P N CTRL REF';body=['S1 P N CTRL REF contact','.model contact SW(Ron=0.01 Roff=1e12 Vt=0.5 Vh=0.05)']
        test=['Vin ctrl 0 0','Vcc hi 0 1','Rload hi out 1000','X1 out 0 ctrl 0 '+name]
        op='.dc Vin 0 1 0.1';measure='switch';target=1;metric='断开与闭合输出差 / V'
        scope='常开触点逻辑；0.01 Ω、1 TΩ 为假设；CTRL 表示操作，忽略回弹'
    elif k=='LDO':
        if field('输出类型')!='固定' or field('输出极性')!='正极':raise ValueError('仅支持固定正输出')
        v=q('输出电压','V');ports='IN OUT GND';body=[f'Breg OUT GND V=max(0,min(V(IN,GND),{v:g}))']
        test=[f'Vin in 0 {v+2:g}','X1 in out 0 '+name,'Rload out 0 100k'];target=v;metric='轻载且有输入余量时输出电压 / V'
        scope='标称稳压点；未预测压差、动态稳压、使能和环路稳定性'
    elif k=='OSC':
        hz=q('频率','Hz');period=1/hz;ports='OUT REF'
        body=[f'Vosc OUT REF PULSE(0 1 0 {period/1000:.14g} {period/1000:.14g} {period*.499:.14g} {period:.14g})']
        test=['X1 out 0 '+name];op=f'.tran {period/150:.14g} {3.2*period:.14g}';measure='frequency';vectors=['time','out'];target=hz
        metric='振荡频率 / Hz';scope='归一化 0/1 V 时钟，假设占空比 50%；未模拟起振、相噪'
    elif k=='LOGIC':
        field('系列','输入类型');ports='IN OUT VDD VSS';body=['Bnot OUT VSS V=(V(IN,VSS)>0.5*V(VDD,VSS) ? 0 : V(VDD,VSS))']
        test=['Vin in 0 0','Vcc hi 0 1','X1 in out hi 0 '+name];op='.dc Vin 0 1 0.05';measure='switch';target=1
        metric='归一化反相器真值表输出差 / V';scope='单门归一化逻辑功能；实际电平、延时、三态和驱动能力待表征'
    elif k=='NTC':
        r=q('阻值','Ω');key=next((x for x in a if re.fullmatch(r'B值\(25℃/\d+℃\)',x) and a[x]!='-'),None)
        if not key:raise ValueError('缺少标明温区的 B 值')
        beta=q(key,'K');tc=float(re.search(r'/(\d+)',key)[1]);ports='P N TEMP_C REF'
        body=[f'Bntc P N I=V(P,N)/({r:.14g}*exp({beta:g}*(1/(273.15+V(TEMP_C,REF))-1/298.15)))']
        test=[f'Vtemp t 0 {tc:g}','Itest 0 out 1u','X1 out 0 t 0 '+name]
        target=r*math.exp(beta*(1/(tc+273.15)-1/298.15))*1e-6
        metric=f'{tc:g} ℃、1 μA 端电压 / V';scope='列示阻值按 R25 处理，B 公式拟合温区；忽略自热和响应时间'
    elif k=='ADC':
        bits=int(field('分辨率(位)'))
        if not 1<=bits<=32:raise ValueError('分辨率异常')
        levels=2**bits;ports='ANALOG REF CODE_V GND'
        body=[f'Bcode CODE_V GND V=min({levels-1},max(0,floor({levels}*V(ANALOG,GND)/max(1u,V(REF,GND)))))']
        test=['Vin in 0 0.374','Vref ref 0 1','X1 in ref out 0 '+name];target=math.floor(.374*levels);metric='0.374 满量程的理想量化码'
        scope='单通道归一化单极性量化，CODE_V 每伏表示一个码；未建模差分前端、采样时钟、INL 或 SPI'
    elif k=='CONN':
        text=field('总PIN位数','总PIN数');m=re.fullmatch(r'(\d+)\s*[Pp]?',text)
        if not m or not 1<=int(m[1])<=100:raise ValueError('针数待核')
        n=int(m[1]);ports=' '.join(f'A{i} B{i}' for i in range(1,n+1))
        body=[f'R{i} A{i} B{i} 1m' for i in range(1,n+1)];test=[]
        for i in range(1,n+1):test.extend([f'V{i} a{i} 0 {i/n:.14g}',f'Rload{i} b{i} 0 1k'])
        test+=['X1 '+' '.join(f'a{i} b{i}' for i in range(1,n+1))+' '+name]
        vectors=[f'b{i}' for i in range(1,n+1)];measure='continuity';target=0
        metric='逐针连通最大电压残差 / V';scope='仅逻辑配对，假设每触点 1 mΩ；未验证接触电阻及高速传输'
    else:raise ValueError('该商品尚无适用模型模板')
    lib=[f'.subckt {name} {ports}',*body,'.ends '+name]
    return dict(kind=k,name=name,ports=ports.split(),lib=lib,evidence=evidence,native=native,
                deck=['Datasheet qualification',*test,*lib,'.temp 25',op,'.end'],vectors=vectors,measure=measure,
                expected=target,metric=metric,scope=scope)

def evaluate(s):
    data,log=solve_deck(s['deck'],s['vectors']);vec=list(data.values());way=s['measure']
    if not all(x and all(math.isfinite(z.real) and math.isfinite(z.imag) for z in x) for x in vec):raise ValueError('无有效求解结果')
    if way=='mag':actual=abs(vec[0][-1])
    elif way=='gain':actual=abs(vec[0][-1].real)*1e6
    elif way=='switch':actual=vec[0][0].real-vec[0][-1].real
    elif way=='threshold':actual=next(x.real for x,y in zip(*vec) if y.real>2.5)
    elif way=='continuity':actual=max(abs(v[-1].real-(i+1)/len(vec)) for i,v in enumerate(vec))
    elif way=='frequency':
        t=[x.real for x in vec[0]];v=[x.real for x in vec[1]]
        times=[t[i]+(t[i+1]-t[i])*(.5-y)/(v[i+1]-y) for i,y in enumerate(v[:-1]) if y<.5<=v[i+1]]
        actual=1/(times[-1]-times[-2])
    else:actual=vec[0][-1].real
    err=actual-s['expected'];tol=max(1e-10,.02*abs(s['expected'])) if way!='continuity' else 2e-6
    if way=='threshold':tol=.00012
    return dict(actual=actual,error=err,tolerance=tol,passed=abs(err)<=tol,points=len(vec[0]),log=log[-3:])
