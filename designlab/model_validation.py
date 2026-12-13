"""Independent, read-only checks of the selected model at fixed manufacturer test conditions."""
import math

from .operating_limits import profile
from .templates import measure
from .qualification import op


def validate_points(part,model,entry,replacement=''):
    if replacement or model.get('vendor'):
        return []
    spec=profile(part)
    k=model['kind']
    if k in ('LDO','LDO_EN') and spec.get('drops'):
        return dropout_tests(spec,model)
    if k=='ZENER' and spec.get('iz_test_A'):
        current=spec['iz_test_A']
        value,deck,log=op([f'Itest 0 cathode {current}', 'X1 0 cathode '+model['name'],
            *model['lib']],'cathode')
        lo=spec['vz_min_V'];hi=spec['vz_max_V']
        passed=lo<=value<=hi
        return [dict(name='反向稳压点 · '+format(current*1e3,'g')+' mA',observed=value,unit='V',
               criteria=dict(independent=False,specification=True,min_V=lo,max_V=hi,current_A=current,
                             temperature_C=25,source=spec['url']),netlist=deck,log=log,passed=passed,
               note='只核对此测试电流下的反向电压范围，不证明低电流稳压精度。')]
    return []


def dropout_tests(spec,model):
    """Use each specified load, then sweep VIN down from rated output plus one volt at 25 C."""
    p=model['params']
    tests=[]
    start=spec['target_V']+1
    with_en=model['kind']=='LDO_EN'
    for amps,typ,maximum in spec['drops']:
        title=f'{amps*1000:g} mA · 98% 压差'
        rule=dict(independent=False,specification=True,load_A=amps,typical_V=typ,max_V=maximum,
                  temperature_C=25,reference_V=start,source=spec['url'],basis=spec['basis'])
        if amps>=p['limit']:
            tests.append(dict(name=title,observed=None,unit='V',criteria=rule,passed=False,unavailable=True,
                note=f"测试电流 {amps*1000:g} mA 已达到或超过模型限流 {p['limit']*1000:g} mA，无法分离压差和限流效应。核对限流假设，不自动修改。"))
            continue
        pins='vin 0 vin out' if with_en else 'vin 0 out'
        # A compliance ramp below 1 V keeps the programmed sink from forcing negative output during startup.
        lines=['RC Lab datasheet dropout at 25 C','Vstep delta 0 0',f'Bin vin 0 V={start:.12g}-v(delta)',
               f'Bload out 0 I={amps:.12g}*min(1,max(0,v(out)))','X1 '+pins+' '+model['name'],
               *model['lib'],f".nodeset v(out)={spec['target_V']:.12g}",'.temp 25','.dc Vstep 0 2.5 .002','.end']
        try:
            c=measure(lines,['vin','out'],axis='v-sweep',end=2.5)
        except (ValueError,RuntimeError) as exc:
            tests.append(dict(name=title,observed=None,unit='V',criteria=rule,passed=False,unavailable=True,
                        note='压差验证未完成。'+str(exc)[:110],netlist='\n'.join(lines)))
            continue
        rows=c.pop('rows')
        initial=rows[0][2];threshold=.98*initial
        rule.update(initial_V=initial,threshold_V=threshold)
        if initial<1 or abs(initial-spec['target_V'])>max(.05*spec['target_V'],.1):
            tests.append(dict(name=title,observed=None,unit='V',criteria=rule,passed=False,unavailable=True,
                    note='起始输入时输出未在标称值附近稳定，不能据此提取压差。',**c))
            continue
        point=next((a[1]+(b[1]-a[1])*(threshold-a[2])/(b[2]-a[2])
                    for a,b in zip(rows,rows[1:]) if a[2]>threshold>=b[2]),None)
        if point is None:
            tests.append(dict(name=title,observed=None,unit='V',criteria=rule,passed=False,unavailable=True,
                        note='本次输入扫描没有覆盖 98% 交点。',**c))
            continue
        drop=point-threshold
        rule.update(crossing_V=point,signed_error_V=drop-typ)
        note=f'模型压差 {drop*1000:.3f} mV，手册典型值 {typ*1000:g} mV，差 {(drop-typ)*1000:+.3f} mV。'
        if maximum is None:
            note+='仅有典型值，不据此设硬性合格线。'
        else:
            note+=f'手册给出的上限为 {maximum*1000:g} mV。'
        tests.append(dict(name=title,observed=drop,unit='V',criteria=rule,passed=maximum is None or 0<=drop<=maximum+1e-6,
                reference_only=maximum is None,note=note,waveform=dict(columns=['input_V','output_V','98% / V'],
                     rows=[[vin,out,threshold] for _,vin,out in reversed(rows)]),**c))
    return tests
