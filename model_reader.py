"""Rank typed model evidence with the signed-in Codex CLI."""
from astra_reader import choose

GOALS={
'R':'标称电阻的阻值','C':'电容量','L':'电感值','D':'在指定正向电流下的正向压降',
'Q':'用于预测有源区集电极电流的直流增益 hFE','M':'给定栅压时的沟道导通电阻',
'OP':'小信号单极点运放的增益带宽积','COMP':'推挽或开集电极的输出级结构',
'SW':'触点的常开或常闭结构','LDO':'稳压器的标称输出电压数值','OSC':'时钟输出的频率数值',
'LOGIC':'由哪个逻辑系列或输入类型描述反相器','NTC':'热敏电阻的标称阻值',
'ADC':'理想量化器分辨率，单位 bit','PTC':'未跳闸时的初始态最小电阻',
'BAT':'扬声器标称阻抗','CONN':'连接器总针数'}

PRIMARY_FIELDS={
'R':('阻值','Resistance'),'C':('容值','Capacitance'),'L':('电感值','Inductance'),
'D':('正向压降(Vf)','Forward Voltage (Vf)','Forward Voltage'),
'Q':('直流电流增益(hFE@Ic,Vce)','直流电流增益(hFE)','DC Current Gain'),
'M':('导通电阻(RDS(on))','On Resistance (RDS(on))'),'OP':('增益带宽积(GBW)','Gain Bandwidth Product (GBW)'),
'COMP':('输出类型','Output Type'),'SW':('电路结构','Circuit Structure'),'LDO':('输出电压','Output Voltage'),
'OSC':('频率','Frequency'),'LOGIC':('系列','输入类型','Series'),'NTC':('阻值','Resistance'),
'ADC':('分辨率(位)','Resolution (Bits)'),'PTC':('初始态阻值(Rmin)','Initial Resistance (Rmin)'),
'BAT':('阻抗','Impedance'),'CONN':('总PIN位数','总PIN数','Total Number of Pins')}
def evidence_build(p):
    from sheet_models import design,family
    kind=family(p)
    if not kind:raise ValueError('没有适用且经过测试的器件类型')
    options=[f'{key} = {value}' for key,value in p['attrs'].items() if value not in ('','-',None)][:25]
    review=choose(p['mpn']+' 的'+GOALS[kind],options)
    allowed=PRIMARY_FIELDS[kind]; attrs=dict(p['attrs'])
    key=(review['selected'] or '').split(' = ',1)[0]
    review['accepted']=key in allowed and key in attrs
    if review['accepted']:
        original=attrs[key]
        target=key if any('\u4e00'<=c<='\u9fff' for c in key) else allowed[0]
        # The typed builder actually consumes the chosen value, including alternate field spellings.
        for alt in allowed:attrs.pop(alt,None)
        attrs[target]=original
    review['decision']='采用模型选出的原文字段并执行单位检查' if review['accepted'] else '模型选项未获验证，回退到商城原字段与模板规则'
    return design(p|{'attrs':attrs}),review
