"""Turn a question into a reviewable sequence of *existing* tests. User text is never executable."""
from collections import defaultdict
import re

from .inventory import source_revision
from .experiments import tasks,operate as run_action,read_record
from .measurements import sample


GOALS={
    'chain':('测频条件','测频|频率计|频率.*不|测不到频率|示波器|触发|滞回|比较器|方波',
        '输入幅值、偏置、档位和正反馈阈值共同决定是否会持续触发。','比较低幅度与跨阈值工况，再查定时器与完整料号。'),
    'capture':('数字采集','逻辑分析|采集|八路|八通道|通道顺序|GPIO|误码',
        '通道顺序、接收端负载或采样时刻可能引入偏差。','保持码型，改变一个采样相位，核对 GPIO 与缓存。'),
    'copper':('走线影响','走线|铜阻|寄生|布线|PCB|过冲',
        '走线阻抗和接收端电容会影响边沿。','对比原图、实际铜段和寄生趋零结果，核对回流假设。'),
    'probe':('仪表影响','探头|电容|初始|时间常数|低通|分压|充电|滤波',
        '测量仪表本身可能改变负载及建立时间。','在同一节点比较理想与带负载探头，再减半最大步长。'),
    'supply':('掉压和恢复','供电|电源|掉压|压降|滤波|稳压|负载|开机|电池',
        '串阻的负载压降会叠加在稳压输出上。','比较空载、工作及动态负载，确认最低电压和恢复时间。'),
    'buck':('数字电位器','数控|调压|电位器|输出范围|码值|电源|稳压',
        '目标电压可能高于输入及压差允许范围。','扫描码值，单列越界点，检查单调性。'),
    'switching':('开关电源','开关电源|降压|纹波|稳态|电感|电源',
        '开关周期和滤波网络影响纹波。','检查相邻周期电流和电压，比较两种积分步长。'),
    'audio':('音频链路','音频|音量|扬声器|喇叭|功放|没有声音|没声音|静音|播放',
        '模拟链路可能受使能、输入幅度或负载影响。','对比使能、静音和削顶，分离固件与模拟问题。'),
    'led':('指示电流','指示|LED|不亮|亮度|灯',
        '驱动压差和限流电阻共同决定电流。','在固定电压下对比正向压降和驱动能力。'),
    'isolation':('双向截止','反灌|关断|开关管|反向|背靠背',
        '背靠背开关的方向、偏置或关断状态可能影响反向电流。','对比两个方向的导通与关断。'),
    'consistency':('属性差异','BOM|型号|元件值|参数不一致|料号|装配|用料',
        '图纸实例与引用器件的标称属性可能不同。','对照型号、默认值和原图，再按相同条件试算差异。'),
    'bus':('两线总线','I2C|I²C|上拉|应答|SDA|SCL',
        '上拉阻值与总线电容可能导致高电平建立不足。','分别测量 SCL 和 SDA，再核对地址和应答。'),
    'stage':('有源支路','运放|比较器|增益|稳压芯片|放大|削顶',
        '输入、供电、反馈或外接负载可能改变有源级工作点。','单独试算目标有源级，检查其前后级和参考端。'),
}


def propose(g,req,store):
    original,base=store.snapshot(g)
    question=str(req.get('question','')).strip()
    if not 1<=len(question)<=1200:
        raise ValueError('请用一句话说明所需验证的功能，最多 1200 字。')
    available=[t for t in tasks(original) if t['category']=='design' and t['mode'] in GOALS]
    refs={v['ref'].upper() for v in original['parts'] if v['ref']}
    selected=[r for r in refs if re.search(r'(?<![A-Z0-9_])'+re.escape(r)+r'(?![A-Z0-9_])',question.upper())]
    chosen=[]
    from .audit import explain
    module_refs={m['id']:m['refs'] for m in explain(original)['groups']}
    for t in available:
        goal,pattern,hypothesis,distinguish=GOALS[t['mode']]
        bound=module_refs.get(t['module'],[])
        score=3 if re.search(pattern,question,re.I) else 0
        if any(r.upper() in selected for r in bound):
            score+=8
        if any(n and len(n)>2 and n.casefold() in question.casefold() for n in (t.get('probes') or {}).values()):
            score+=4
        if t['mode']=='chain' and ('频率' in question or '阈值' in question):
            score+=4
        if t['mode']=='copper' and t['title'].split(' · ')[0].upper() in question.upper():
            score+=5
        if score:
            chosen.append((score,t))
    ordered=[t for _,t in sorted(chosen,key=lambda x:-x[0])]
    receipt=None
    if req.get('ai') is True and available:
        from astra_reader import choose
        options=[x['key']+' '+x['title'] for x in (ordered or available)[:25]]
        receipt=choose('依据这个工程问题选择首个最有辨别力的测试。只处理已有候选。'+question,options)
        if receipt.get('selected'):
            key=receipt['selected'].split()[0]
            opt=next((t for t in available if t['key']==key),None)
            if opt:
                ordered=[opt]+[t for t in ordered if t!=opt]
    steps=[]
    seen=defaultdict(int)
    for t in ordered:
        mode=t['mode']
        if seen[mode]>=2 or len(steps)>=4:
            continue
        seen[mode]+=1
        params={k:(v[0] if isinstance(v,list) else v) for k,v in t['fields'].items()}
        if mode=='copper':
            params['return_model']='ideal_plane'
        label,_,hypothesis,distinguish=GOALS[mode]
        steps.append(dict(key=t['key'],name=t['title'],hypothesis=hypothesis,distinguish=distinguish,params=params,
                          scope=t['description'],refs=module_refs.get(t['module'],[]),probes=t.get('probes',{})))
    if steps and steps[0]['key'].startswith('chain/'):
        chain=steps[0]['key'].split('/')[1]
        test=dict(models='ideal',wave='sin',amplitude_V=.1,hz=1000,bias_V=0,probe_pF=20,coupling='dc',scale='direct')
        def ace(value):
            return dict(key='trigger/'+chain,name=f'同路径 {value:g} V 峰值正弦',hypothesis='只改变幅度，测频结果是否改变。',
                distinguish='在相同 1 kHz 输入下比较 20 周期双向边沿。',params=dict(test,amplitude_V=value),
                scope='独立理想路径，原始器件不变。',refs=[],probes=steps[0]['probes'])
        steps=[steps[0],ace(.1),ace(.8)]
    result=dict(design=base,revision=source_revision(g),question=question,steps=steps,receipt=receipt,
                status='proposal' if steps else 'needs_input',
                message='检查计划已生成。核对测试条件后逐步运行，不会修改工程或批准模型。' if steps else
                '未匹配可运行的局部路径。请补充测点或位号，也可先查看模块与风险。')
    key=store.put('proposal',result)
    return result|dict(id=key)


def execute_step(g,req,store):
    plan=store.get('proposal',req['id'])
    if plan['revision']!=source_revision(g) or plan['design']!=store.snapshot(g)[1]:
        raise ValueError('工程已改变，原计划失效，请重新生成。')
    index=req.get('index')
    if type(index)!=int or not 0<=index<len(plan['steps']):
        raise ValueError('测试步骤超出范围。')
    step=plan['steps'][index]
    overrides=req.get('params',{})
    if not isinstance(overrides,dict) or overrides.keys()-step['params'].keys():
        raise ValueError('只能修改计划内明确声明的条件。')
    result=run_action('run',g,dict(key=step['key'],params=step['params']|overrides),store)
    record=dict(plan=req['id'],index=index,run=result['record']['id'],question=plan['question'])
    store.put('plan_run',record)
    return result


def overlay(a,b,i=0,j=0):
    """Same channel and unit, same time domain. Display alignment never replaces either run."""
    if a['record']['design']!=b['record']['design']:
        raise ValueError('请选择同一工程中的两个运行。')
    if a['record']['key']!=b['record']['key']:
        raise ValueError('任务不同，不能直接把测点当作同一个物理量。')
    if not all(type(n)==int and 0<=n<len(r.get('cases',[])) for n,r in ((i,a),(j,b))):
        raise ValueError('工况不存在。')
    left=a['cases'][i];right=b['cases'][j]
    first=left.get('waveform');second=right.get('waveform')
    if not first or not second or first['columns']!=second['columns']:
        raise ValueError('两次测量的通道或单位不同，无法叠加。')
    ra=first['rows'];rb=second['rows']
    start=max(ra[0][0],rb[0][0]);stop=min(ra[-1][0],rb[-1][0])
    if stop<=start:
        raise ValueError('测量窗口没有重叠。')
    col=5 if 'ADC_V' in first['columns'] else 2 if 'output_V' in first['columns'] and first['columns'].index('output_V')==2 else 1
    data=[]
    for row in ra:
        if start<=row[0]<=stop:
            new=sample(rb,row[0],col)
            data.append([row[0],row[col],new,new-row[col]])
    if len(data)<2:
        raise ValueError('重叠区域无足够的采样。')
    changes=[]
    for field in ('params','bindings'):
        l=a['record'][field];r=b['record'][field]
        changes.extend(dict(group=field,key=k,before=l.get(k),after=r.get(k)) for k in sorted(l.keys()|r.keys()) if l.get(k)!=r.get(k))
    return dict(waveform=dict(columns=[first['columns'][0],'原工况','新工况','新值减原值'],rows=data),
           probe=first['columns'][col],changes=changes,range=[start,stop],max_difference=max(abs(row[-1]) for row in data),
           status_before=a['status'],status_after=b['status'],before=left.get('metrics',{}),after=right.get('metrics',{}),
           scope='只对显示副本按第一组的采样时间插值。判据和原始采样未改变。')


def compare_runs(g,req,store):
    _,base=store.snapshot(g)
    a=read_record(store,base,req['a'])
    b=read_record(store,base,req['b'])
    return overlay(a,b,req.get('left',0),req.get('right',0))
