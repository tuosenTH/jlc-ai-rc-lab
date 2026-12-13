"""User-controlled working-point benches. No writes to models or evidence."""
from chip_models import positive

from .operating import identify,evaluate
from .templates import compile_model,measure
from .operating_limits import profile


def defaults():
    return {
        'zener':('稳压二极管 · 电压、电流与负载',
            dict(vin_V=6.0,series_ohm=1000.,load_ohm=10000.,minimum_mA=1.,purpose=['regulate','clamp']),
            '独立示例。5.1 V 稳压管，最低电流为用户设定的设计要求，5 mA 是手册测试点。'),
        'ldo':('LDO · 压差与使能',
            dict(vin_V=3.35,load_mA=100.,enable=['on','off'],purpose=['regulate','off']),
            '独立示例。使用 ME6211C33 的手册工作条件和单独的近似模型，不替换工程中的元件。'),
        'chip':('芯片 · 供电上下限',
            dict(vin_V=2.5,return_V=0.,bus_V=12.),
            '独立示例。核对 INA226 的 VS 对 GND 供电与 VBUS 输入，未模拟芯片内部数字功能。')
    }


def run(kind,values):
    if kind not in defaults():raise ValueError('没有该工作状态台架。')
    title,fields,scope=defaults()[kind]
    if set(values)-fields.keys():raise ValueError('台架条件包含未定义项目。')
    args={k:values.get(k,v[0] if isinstance(v,list) else v) for k,v in fields.items()}
    for k,v in fields.items():
        if isinstance(v,list) and args[k] not in v:raise ValueError('请选择已知的工作模式。')
    vin=positive(args['vin_V'],-30,60)
    case=[];observed={};traces={}
    if kind=='zener':
        part=dict(ref='DZ1',id='bench-zener',kind='ZENER',nets=['0','out'],pin_roles=['A','K'],
                  sourceMetadata=dict(mpn='BZX84-C5V1',manufacturer='Nexperia'))
        series=positive(args['series_ohm'],1,1e7);load=positive(args['load_ohm'],1,1e9)
        spec=identify(part,dict(mode=args['purpose'],iz_min_A=positive(args['minimum_mA'],0.0001,1e4)*.001))
        spec['params']=dict(bv=5.1,ibv=.005)
        # An illustrative fixed test-point fit. The chosen model is independent of the requested input and load.
        body=[f'Rin vin out {series}',f'Rl out 0 {load}','Vsample out k 0','DZ 0 k fixed',
             '.model fixed D(IS=1e-12 N=1.5 RS=.05 BV=5.1 IBV=5m TNOM=25)']
        vectors=['out','vsample#branch']
        columns=['输入 / V','管压降 / V','反向电流 / mA']
        def read(row):
            return dict(voltage=row[1],current=row[2])
        extra='该示例未表征温度、动态阻抗和脉冲能力。'
    elif kind=='ldo':
        part=dict(ref='U1',id='bench-ldo',kind='LDO_EN',nets=['vin','0','en','out'],pin_roles=['IN','GND','EN','OUT'],
                  sourceMetadata=dict(mpn='ME6211C33M5G-N',manufacturer='MICRONE'))
        current=positive(args['load_mA'],.001,1000)*.001
        spec=identify(part,dict(mode=args['purpose']))
        approx=compile_model('LDO_EN',dict(target=3.3,drop=.12,limit=.5,threshold=1.,rout=.1))
        spec['params']=approx['params']
        body=['Ben en 0 V='+('v(vin)' if args['enable']=='on' else '0'),
              'Xreg vin 0 en out '+approx['name'],f'Bload out 0 I={current}*min(1,max(0,v(out)))',
              'Bcurrent sensed 0 V='+str(current)+'*min(1,max(0,v(out)))',*approx['lib'],'.nodeset v(out)=3.3']
        vectors=['out','en','sensed'];columns=['输入 / V','输出 / V','使能 / V','负载 / mA']
        def read(row):
            return dict(voltage=row[0],output=row[1],enable=row[2],current=row[3])
        extra='压差模型固定 120 mV，未拟合其他负载。输出低于 1 V 时测试负载自动减流，要求电流与实际电流分别显示。'
    else:
        part=dict(ref='U1',id='bench-chip',kind='MONITOR10',nets=['vin','local','sense'],pin_roles=['VS','GND','VBUS'],
                  sourceMetadata=dict(mpn='INA226AIDGST',manufacturer='TI'))
        spec=identify(part)
        ground=positive(args['return_V'],-30,30);bus=positive(args['bus_V'],-40,80)
        body=[f'Vground local 0 {ground}',f'Vsense sense 0 {bus}','Rbias vin local 1meg','Rbus sense local 1meg',
              'Bspan span 0 V=v(vin,local)','Binput input 0 V=v(sense,local)']
        vectors=['span','input'];columns=['VS 对全局地 / V','VS 对芯片地 / V','VBUS 对芯片地 / V']
        def read(row):
            return dict(voltage=row[1],bus=row[2])
        extra='两路电压均相对芯片本地地脚测量。1 MΩ 是测试负载假设。'
    start=min(0.,vin-1.);end=max(vin+1.,10. if kind=='zener' else 6.)
    span=end-start
    def simulate(low,high,step):
        lines=['RC Lab operating envelope','Vin vin 0 0',*body,'.temp 25',f'.dc Vin {low:.14g} {high:.14g} {step:.14g}','.end']
        captured=measure(lines,vectors,end=high,axis='v-sweep')
        rows=captured.pop('rows')
        return captured,rows
    # Select the exact requested bias independently; never infer it from the nearest sampled point.
    point,point_rows=simulate(vin,vin+.0001,.0001)
    observed=read(point_rows[0]);traces={k:[v] for k,v in observed.items()}
    warnings=evaluate(spec,[vin],traces,axis_unit='V',scope='指定直流工作点')
    if kind=='ldo' and args['enable']=='on' and current>spec['params']['limit']:
        warnings.append(dict(code='required_current',severity='high',refs=['U1'],reason='要求电流超过示例模型限流，负载已失去恒流条件。',
             fix='核对输出电流与负载，不能用已折返的实测电流替代设计要求。',basis='示例限流假设'))
    sweep,rows=simulate(start,end,span/400)
    region=evaluate(spec,[r[0] for r in rows],{key:[read(row)[key] for row in rows] for key in observed},
                    axis_unit='V',scope='完整扫描区间')
    for c,values,name in [(sweep,rows,'输入扫描'),(point,point_rows,'指定工作点及相邻采样')]:
        if kind in ('zener','ldo'):
            for row in values:row[-1]*=1000
        c.update(name=name,waveform=dict(columns=columns,rows=values),metrics=dict(samples=len(values)))
        case.append(c)
    severity={w['severity'] for w in warnings}
    status='blocked' if 'critical' in severity else 'review' if severity&{'high','review','unknown'} else 'measured'
    message='，'.join({'voltage':'端电压','bus':'总线输入','current':'支路电流','enable':'使能','output':'输出'}[k]+
                    (f' {val*1000:.5g} mA' if k=='current' else f' {val:.5g} V') for k,val in observed.items())
    return dict(title=title,status=status,scope=[scope,extra],cases=case,operating=warnings,sweep_findings=region,
        checked=spec['limits'],conditions=args,observed=observed,auto_adjusted=False,
        diagnosis=f'输入设为 {vin:g} V，{message}。'+('请查看下方工况提示。' if warnings else '本次有依据的检查未触发异常。'),
        checks=[],reference=[spec['source']])
