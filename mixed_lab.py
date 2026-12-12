"""Shared scoped operations used by browser, MCP, and offline regression."""
from chip_models import LIB,bench
from chip_sections import inspect,stage
from cosim import DEFAULT,BUFFERS,run
from passive_sections import discover

MODES=('chip','integrated','mcu','joint')
TITLES={'chip':'芯片行为模型','integrated':'原理图有源支路','mcu':'RP2040 固件','joint':'固件与模拟联合仿真'}
FIELDS={'feedback':{'hz','amplitude_V','bias_V'},'follower':{'hz','amplitude_V','bias_V'},
        'cascade':{'hz','amplitude_V','bias_V'},'shunt':{'current_A'},'buck_program':{'vin_V','code'},
        'regulated_rc':{'vin_V','load_ohm'},'collector':set()}


def brief(graph):
    if 'pcb' in graph:return dict(modules=[],unmatched=[])
    data=inspect(graph)
    keys=('id','mode','ref','channel','model','network','output','pin','positive','negative')
    return dict(modules=[{k:m[k] for k in keys if k in m} for m in data['modules']],
                unmatched=data['unmatched'])


def operate(mode,params,graph=None):
    if not isinstance(params,dict):raise ValueError('工况格式错误')
    params=params.copy()
    if mode=='chip':
        model=params.get('model')
        if graph is not None or set(params)!={'model'} or model not in LIB:raise ValueError('请指定一个独立台架型号')
        return bench(model)
    if mode=='mcu':
        if graph is not None or set(params)-{'samples','lower','upper','wait','pin'}:raise ValueError('单机仅接受固件和采样参数')
        return run(params,standalone=True)
    if mode=='joint' and graph is None:return run(params)
    if graph is None or 'pcb' in graph:raise ValueError('需要已导入的原理图')
    key=params.pop('module',None)
    module=next((m for m in inspect(graph)['modules'] if m['id']==key),None)
    if mode=='joint' and module and module['mode']=='gpio':
        result=run(params,port=module)
    elif mode=='joint' and not module:
        section=next((m for m in discover(graph) if m['id']==key and m['kind']=='RC'),None)
        if not section:raise ValueError('找不到可连接的 RC 或 RP2040 输出网络')
        if set(params)&{'r_ohm','c_nf'}:raise ValueError('原图阻容由支路确定，请勿覆盖')
        params['r_ohm']=section['feed'][2]
        params['c_nf']=sum(p[2] for p in section['legs'] if p[1]=='C')*1e9
        load=params.get('load_ohm',DEFAULT['load_ohm'])
        from chip_models import positive
        positive(load,100,1e8)
        params['load_ohm']=1/(1/load+sum(1/p[2] for p in section['legs'] if p[1]=='R'))
        result=run(params)
        result['task'].update(branch=section,additional_load_ohm=load)
        result['scope'].append('虚拟 RP2040 外接原图被动支路，保留实际 RC 与并联电阻，原外接引脚开路。未执行原工程单片机程序。')
    elif mode=='integrated' and module and module['mode'] in FIELDS:
        if set(params)-FIELDS[module['mode']]:raise ValueError('该支路不接受所给工况')
        result=stage(module,params)
    else:raise ValueError('模块与分析模式不匹配')
    result['scope'].append(f"整图原有 {len(graph.get('issues',[]))} 项预检问题，本次仅测列明的局部模块。")
    return result
