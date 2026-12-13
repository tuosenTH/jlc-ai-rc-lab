"""Operating envelopes kept independent of editable SPICE parameters and user goals."""
import math
import re

from .inventory import identity,norm

# Each record is scoped to an order code. A test current is not a minimum current.
PROFILES={
 'ES8311':dict(brand='EVEREST-SEMI',supply_max_V=3.6,absolute_max_V=3.6,
    domains=[('AVDD','AGND',1.7),('DVDD','DGND',1.6),('PVDD','DGND',1.6)],
    basis='ES8311 Rev. 7.0 第 8 页，按各电源脚相对本域地的电压核对。',
    url='https://dl.espressif.com/dl/schematics/Audio_ES8311.pdf#page=8'),
 'ME6211C33M5G-N':dict(brand='MICRONE',supply_min_V=2.,supply_max_V=6.,absolute_max_V=6.5,target_V=3.3,
    drops=[(.1,.120,None),(.2,.260,None)],max_load_A=.5,
    basis='ME6211C33 手册第 1、5、8 页，压差为 25 °C 典型值。500 mA 对应输入比输出高 1 V。',
    url='https://atta.szlcsc.com/upload/public/pdf/source/20170918/C82942_1505727073070976520.pdf#page=8'),
 'ME6210A33M3G':dict(brand='MICRONE',supply_min_V=2.,supply_max_V=18.,absolute_max_V=18.,target_V=3.3,
    drops=[(.01,.010,.013),(.1,.100,.130),(.2,.200,.260)],max_load_A=.5,
    basis='ME6210A33 手册第 1、3、5、6 页，压差为 25 °C 时的典型值和最大值。500 mA 有供电条件。',
    url='https://atta.szlcsc.com/upload/public/pdf/source/20180709/C236680_4A9EFC836B6D96276770F83E6DC5A093.pdf#page=5'),
 'LTH7R.':dict(brand='FM',supply_min_V=4.5,supply_max_V=5.5,absolute_max_V=7.,
    basis='LTH7R. V1.2 第 2、3 页，输入电源电压范围及绝对上限。',
    url='https://atta.szlcsc.com/upload/public/pdf/watermark/20200922/C841234_3C53FAF5AD8735FEFC41B6316B95ED82.pdf#page=3'),
 'SY8120B':dict(brand='SLKOR',supply_min_V=4.,supply_max_V=16.,absolute_max_V=18.,enable_low_V=.4,enable_high_V=1.5,
    basis='SLKOR SY8120B 第 2 页，推荐 4–16 V，18 V 为绝对上限。第 1 页概述范围较宽，此处按推荐工作表检查。',
    url='https://atta.szlcsc.com/upload/public/pdf/source/20221213/05E3E36F9B4BD6CBAE1D86C5271B65DD.pdf#page=2'),
 'INA226AIDGST':dict(brand='TI',supply_min_V=2.7,supply_max_V=5.5,absolute_max_V=6.,bus_min_V=0.,bus_max_V=36.,
    basis='TI INA226 第 3–5 页。VS 和 VBUS 分别检查，差分测量范围另列。',
    url='https://www.ti.com/lit/ds/symlink/ina226.pdf#page=3'),
 'SHT30-DIS-B10KS':dict(brand='SENSIRION',supply_min_V=2.15,supply_max_V=5.5,absolute_max_V=6.,
    basis='SHT3x-DIS 第 6、7 页，电源工作范围和绝对上限。',
    url='https://atta.szlcsc.com/upload/public/pdf/source/20210120/C2687423_31DB3FACC3E95675626B9DEF500B4777.pdf#page=6'),
 'TL072IP':dict(brand='TI',supply_min_V=4.5,supply_max_V=40.,
    basis='TI SLOS080W 第 11 页 P 封装，检查正负电源之间的总压差。参数表的 ±15 V 是测试条件。',
    url='https://www.ti.com/lit/ds/slos080w/slos080w.pdf#page=11'),
 'W25Q16JVSSIQ':dict(brand='WINBOND',supply_min_V=2.7,supply_max_V=3.6,absolute_max_V=4.6,
    basis='W25Q16JV 第 57 页。低于 3 V 时还须按时钟频率复查。',
    url='https://robu-prod-media.s3.ap-south-1.amazonaws.com/uploads/2025/02/Winbond-W25Q16JVSSIQ-datasheet.pdf#page=57'),
 'W25Q128JVPIQ':dict(brand='WINBOND',supply_min_V=2.7,supply_max_V=3.6,absolute_max_V=4.6,
    basis='W25Q128JV 第 59 页。低于 3 V 时还须按时钟频率复查。',
    url='https://community.nxp.com/pwmxy87654/attachments/pwmxy87654/lpc/43466/1/nor%20flash1.pdf#page=59'),
 'BZX84-C5V1':dict(brand='NEXPERIA',vz_min_V=4.8,vz_max_V=5.4,iz_test_A=.005,
    basis='Nexperia BZX84-C5V1 第 5 页，5 mA 的稳压范围。未给出通用最低稳压电流。',
    url='https://assets.nexperia.com/documents/data-sheet/BZX84_SER.pdf#page=5')
}
PROFILES['LTH7R']=PROFILES['LTH7R.']

FIELDS={'supply_min_V','supply_max_V','absolute_max_V','target_V','drop_V','max_load_A','vz_min_V','vz_max_V',
        'iz_min_A','iz_test_A','iz_max_A','power_W','output_min_V','output_max_V','enable_low_V','enable_high_V'}
MODES=('auto','regulate','clamp','off','on')


def validate(values):
    if not isinstance(values,dict) or values.keys()-FIELDS-{'mode','note','start_s','end_s'}:
        raise ValueError('工作条件中含有未登记字段。')
    out={}
    for k,v in values.items():
        if k=='mode':
            if v not in MODES:
                raise ValueError('工作模式无效。')
        elif k=='note':
            if not isinstance(v,str) or len(v)>300:
                raise ValueError('请用 300 字内说明工作条件依据。')
        elif type(v) not in (int,float) or not math.isfinite(v) or v<0 or v>1e7 or (
                k not in ('start_s','supply_min_V','drop_V','enable_low_V','output_min_V') and not v):
            raise ValueError('工作条件须为有效的非负数，请核对单位。')
        out[k]=v
    for lo,hi in [('supply_min_V','supply_max_V'),('supply_max_V','absolute_max_V'),('vz_min_V','vz_max_V'),
                  ('iz_min_A','iz_max_A'),('output_min_V','output_max_V'),('enable_low_V','enable_high_V'),('start_s','end_s')]:
        if lo in out and hi in out and (out[lo]>out[hi] or lo in ('start_s','enable_low_V') and out[lo]==out[hi]):
            raise ValueError('工作条件上下限或时间窗不一致。')
    return out


def profile(part):
    ident=identity(part)
    review=part.get('review') or {}
    replacement=review.get('replacement')
    name=norm(replacement or ident['mpn'])
    row=PROFILES.get(name)
    if not row or replacement:
        return {}
    maker=re.split(r'[(（]',ident['manufacturer'])[0].strip()
    if not maker or maker!=row['brand'] and not (row['brand']=='TI' and maker in ('TEXAS INSTRUMENTS','德州仪器')):
        return {}
    if name=='TL072IP' and ident['package'] and not re.match(r'^P?DIP[- ]?8\b',ident['package']):
        return {}
    return dict(row)


def semantics(part):
    """Resolve actual electrical terminals, including subcircuits, stock devices and explicit roles."""
    review=part.get('review') or {}
    kind=review.get('kind',part['kind'])
    params=dict(review.get('params') or {})
    roles=list(map(norm,part.get('pin_roles',[])))
    if part['kind']=='Z':
        from stock_devices import registry
        row=registry().get(part.get('value')) or {}
        imp=row.get('implementation')
        if imp in ('zener','ldo','buck'):
            kind={'ldo':'LDO','zener':'ZENER','buck':'BUCK'}[imp]
            roles=[norm(p['role']) for p in row['pins']]
            params={**row.get('params',{}),**(part.get('sim_params') or {})}
            if imp=='ldo' and row.get('sku')=='C126055':
                params.update(target=3.3,drop=.04)
    elif kind in ('UNSUPPORTED','TERMINAL','X','D','U'):
        from .inventory import infer
        if kind!='TERMINAL':
            estimated=infer(part)
            if estimated in ('LDO','LDO_EN','OP','COMP','BUCK','ZENER'):
                kind=estimated
    gen=part.get('generated') or {}
    evidence=gen.get('evidence') or {}
    if not review and isinstance(evidence,dict) and '稳压值' in evidence and '测试电流' in evidence:
        from .evidence import numeric
        kind='ZENER'
        for label,key,unit in [('稳压值','bv','V'),('测试电流','ibv','A')]:
            try:
                params[key]=numeric(str(evidence[label]),unit)
            except ValueError:
                pass
    if part.get('kind')=='U' and len(part['nets'])==5:
        kind='OP'
        roles=['PLUS','MINUS','VP','VN','OUT']
    if kind=='ZENER' and not roles and len(part['nets'])==2:
        roles=['A','K']
    return kind,params,roles


def load_drop(spec,current,params):
    if current is not None:
        for amps,typ,mx in spec.get('drops',()):
            if math.isclose(amps,current,rel_tol=.0001,abs_tol=1e-10):
                if spec.get('drop_V',0)>typ:
                    return spec['drop_V'],mx,'提供的压差条件'
                return typ,mx,'手册典型值'
    if 'drop_V' in spec:
        return spec['drop_V'],None,'提供的压差条件'
    if params.get('drop') is not None:
        return params['drop'],None,'模型假设，需核对负载与温度'
    return None,None,'缺少该负载下的压差'
