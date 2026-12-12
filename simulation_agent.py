"""Plan, diagnose and re-test a bounded set of local schematic measurements."""
import json
import math
import re
import sys
from pathlib import Path

from analysis_plan import suggestions
from circuit import magnitude, parse_project
from contest_assistant import _context, _flatten
from contest_circuit import digest, execute, load_fixture, checknum
from contest_divider_closure import QUESTION, demo_files, graph as divider_graph, execute as divider_run
from contest_i2c_closure import E24
from contest_intent import norm, parse, scan
from solver import run

ROOT = Path(__file__).resolve().parent
PROMPTS = {
    'i2c':'自动诊断 I²C 快速模式 SDA 并复验。供电 3.3 V，总线电容 100 pF，电阻容差 5%，总线电容容差 20%，保证灌电流 3 mA，VOL 0.4 V。',
    'filter':'自动诊断 RC 低通并闭环复验。目标截止频率 900 到 1100 Hz，温度范围 -20 到 70 °C，参考温度 27 °C，电阻容差 1%，电容容差 5%，电阻温度系数 100 ppm/°C，电容温度系数 150 ppm/°C。',
    'divider':QUESTION,
    'pcb':'比较 PCB 供电走线压降，源端 J1.1，负载端 J2.1，源地 J1.2，负载地 J2.2，电源 3.3 V，负载 0.5 A，铜厚 35 μm，最低 3.25 V。',
    'bjt':'检查 Q1 共射放大器的截止和饱和，优化基极电阻并复验。供电 5 V，输入偏置 3.3 V，正弦峰值 30 mV，频率 1 kHz。',
    'rectifier':'检查二极管整流，输入正弦峰值 2 V，频率 1 kHz。',
}
TOOLS = {
    'i2c':('I²C 上拉与上升时间',r'I[²2]C|上拉|SDA|SCL|开漏|总线.{0,5}上升'),
    'filter':('RC 滤波与截止频率',r'低通|高通|截止频率|RC|滤波'),
    'divider':('电阻分压与负载范围',r'分压|带载'),
    'bjt':('三极管共射级工作区与偏置',r'三极管|共射|BJT|基极|Q\d+'),
    'opamp':('运放输出摆幅与削顶',r'运放|比较器|运算放大器'),
    'rectifier':('二极管整流与开断',r'整流|二极管'),
    'mos':('MOS 共源级直流传输',r'MOS|共源|栅极'),
    'matrix':('按键矩阵双触点瞬态',r'按键|触点|矩阵|SW\d+'),
    'pcb':('PCB 供电与回流压降',r'PCB|走线|布线|寄生'),
}
NEEDED = {
    'source_pad':'源端焊盘','load_pad':'负载端焊盘','source_ground_pad':'源地焊盘','load_ground_pad':'负载地焊盘',
    'load_A':'负载电流（A）','copper_um':'铜厚（μm）',
    'supply_V':'供电电压（V）','limit_ns':'上升时间上限（ns）','bus_capacitance_pF':'总线电容（pF）',
    'cutoff_band_Hz':'目标截止频率上下限（Hz）','rc_temp_range_C':'温度范围（℃）',
    'rc_temp_ref_C':'参考温度（℃）','r_tc_ppm_C':'电阻温度系数（ppm/℃）',
    'c_tc_ppm_C':'电容温度系数（ppm/℃）','rc_r_tol_pct':'电阻容差（%）','rc_c_tol_pct':'电容容差（%）',
    'divider_supply_tol_pct':'电源容差（%）','divider_r_tol_pct':'电阻容差（%）',
    'divider_load_range_ohm':'负载范围（Ω）','divider_output_band_V':'目标输出范围（V）',
    'divider_idle_limit_mA':'空载电流上限（mA）','pullup_candidates_ohm':'候选上拉阻值（Ω）',
}


def example(key):
    if key=='pcb':
        from pcb_path import demo_project
        return demo_project()
    if key in ('filter','i2c'):
        return load_fixture('rc100' if key=='filter' else 'i2c')['graph']
    if key=='divider':
        return divider_graph(demo_files())
    file={'bjt':'BJT-common-emitter','rectifier':'Diode-rectifier'}.get(key)
    if not file:
        raise ValueError('请选择已导入的工程或一个示例')
    return parse_project((ROOT/'examples'/(file+'.eprj')).read_bytes())


def choose_tool(question, provider, kinds, api=None):
    if provider=='rules' or not kinds:
        return dict(called=False,model='本地规则')
    from model_reader import choose
    choices=[TOOLS[k][0] for k in kinds]
    try:
        if provider=='api':
            from ai_provider import choose as api_choose
            answer=api_choose(question,choices,api)
        else:
            answer=choose(question,choices,configured=True) if provider=='codex_profile' else choose(question,choices)
    except (ImportError,OSError,RuntimeError,ValueError) as exc:
        if provider=='api':
            raise ValueError(str(exc)) from None
        detail=str(exc) if isinstance(exc,ValueError) else type(exc).__name__
        return dict(called=False,model='本地规则',requested_model='gpt-6.3-astra',reasoning_effort='low',
                    fallback=f'Astra 未完成调用，已改用规则和拓扑检查。{detail}')
    selected=answer['selected']
    return dict(called=True,model=answer['model'],revision=answer['revision'],
                choice=kinds[choices.index(selected)] if selected in choices else None,
                codex=answer.get('codex'),reasoning_effort=answer.get('reasoning_effort'),
                selected=selected,options=choices,api=answer.get('api'),role='从受支持的测量项目中选择优先检查项')


def select_plans(question, plans, model):
    explicit=[key for key,(_,pattern) in TOOLS.items() if re.search(pattern,question,re.I)]
    issues=[]
    for prefix,kind in [('Q','bjt'),('U','opamp'),('M','mos'),('D','rectifier')]:
        refs=set(re.findall(r'(?<![A-Z0-9])'+prefix+r'\d+(?![A-Z0-9])',question.upper()))
        if not refs:
            continue
        if kind not in explicit:
            explicit.append(kind)
        for ref in sorted(refs):
            if not any(p['kind']==kind and re.search(r'\b'+ref+r'\b',p['title']+' '+p['detail'],re.I) for p in plans):
                issues.append(f'{ref} 未匹配到可验证的器件与连接，请核对位号。')
        plans=[p for p in plans if p['kind']!=kind or any(
            re.search(r'\b'+ref+r'\b',p['title']+' '+p['detail'],re.I) for ref in refs)]
    passive_refs=set(re.findall(r'(?<![A-Z0-9])[RC]\d+(?![A-Z0-9])',question.upper()))
    if passive_refs:
        plans=[p for p in plans if p['kind'] not in ('filter','i2c','divider') or
               passive_refs<=set(re.findall(r'\b[RC]\d+\b',p['detail'].upper()))]
        if not plans:
            issues.append('当前模块不包含指定的电阻或电容 '+', '.join(sorted(passive_refs))+'。')
    if re.search(r'SDA|SCL',question,re.I):
        plans=[p for p in plans if p['kind']!='i2c' or p['settings']['output'].upper() in question.upper()]
    choice=model.get('choice')
    if explicit:
        for key in explicit:
            if not any(p['kind']==key for p in plans):
                issues.append(TOOLS[key][0]+'：当前拓扑未匹配到可验证对象。')
        plans=[p for p in plans if p['kind'] in explicit]
    elif not re.search(r'检查|仿真|分析|优化|诊断|问题|复验|故障|测量|电路|放大|波形',question):
        return [],['请明确要检查的电路、位号或指标。']
    if choice and any(p['kind']==choice for p in plans):
        plans.sort(key=lambda p:p['kind']!=choice)
        model['accepted']=True
    elif model.get('called'):
        model['accepted']=False
    if not plans and not issues:
        issues.append('未能唯一确定参考地或受支持拓扑，请核对网络名和测点。')
    if len(plans)>6:
        issues.append('本轮仅检查前 6 个候选模块，请用位号或网络限定范围。')
    return plans[:6],issues


def numeric(question,label,family,default=None):
    matches=[v for v,start,_,_ in scan(question,family)
             if re.search(label+r'\s*(?:为|是|=|:)?\s*$',question[:start],re.I)]
    if len(set(matches))>1:
        raise ValueError('同一工况出现多个数值，请明确一个值')
    if not matches and re.search(label+r'\s*(?:为|是|=|:)?\s*[+-]?\d',question,re.I):
        raise ValueError('指定工况的单位不匹配，请检查电压和电流单位')
    return matches[0] if matches else default


def settings_for(question,plan):
    settings=plan['settings'].copy()
    if settings.get('supply'):
        settings['supply_V']=numeric(question,r'(?:供电|电源|电源电压|供电电压)','V')
        if settings['supply_V'] is None:
            raise ValueError('请在问题中注明供电，例如“供电 5 V”。')
        checknum(settings['supply_V'],'供电电压',.1,100)
    if settings['analysis']=='tran':
        settings['bias']=numeric(question,r'(?:输入偏置|偏置|直流偏置)','V',settings.get('bias',0))
        settings['amplitude']=numeric(question,r'(?:正弦峰值|峰值|幅度|幅值)','V',settings['amplitude'])
        freqs=[float(v)*{'mhz':1e6,'khz':1e3,'hz':1}[u.lower()]
               for v,u in re.findall(r'(?<![\d.])([+-]?\d+(?:\.\d+)?)\s*(kHz|MHz|Hz)(?![a-z])',question,re.I)]
        if len(set(freqs))>1 or (not freqs and re.search(r'频率\s*(?:为|=|:)?\s*[+-]?\d',question)):
            raise ValueError('请指定单个输入频率并注明 Hz、kHz 或 MHz。')
        if freqs:
            settings['hz']=checknum(freqs[0],'输入频率',.01,1e9)
        if re.search(r'峰峰|方波|脉冲|三角波|Vpp',question,re.I):
            raise ValueError('此处使用正弦输入，请给出偏置、正弦峰值及频率。其他波形请使用工作台。')
    return settings


def trace_case(result, title, col=2, *, probes=False):
    data=dict(name=title,waveform=dict(columns=[result['columns'][0],result['columns'][col]],
                    rows=[[row[0],row[col]] for row in result['samples']]),
              nodes=result.get('nodes',{}),netlist=result['netlist'],log=result['log'])
    if probes:
        data['probes']=dict(columns=result['columns'],rows=result['samples'])
    return data


def issue(text, status='needs_input'):
    return dict(status=status,diagnosis=text,changes=[],cases=[])


def physical_check(graph, plan, question):
    s=plan['settings']
    kind=plan['kind']
    if kind=='filter' and '高通' in plan['title']:
        return issue('当前为高通拓扑，低通截止频率优化不适用。请在工作台按建议扫频。')
    if kind=='filter' and '高通' in question:
        return issue('问题要求高通，但选中的是低通网络。请检查电阻与电容的连接。')
    pairs=[(s['input'],s['output']),(s['output'],s['ground'])]
    def locate(endpoints,typ):
        found=[p for p in graph['parts'] if p['kind']==typ and set(p['nets'])==set(endpoints)]
        if len(found)!=1:
            raise ValueError('支路的器件位号不唯一，请核对并联负载。')
        return found[0]
    upper=locate(pairs[0],'R')
    lower=locate(pairs[1],'R' if kind=='divider' else 'C')
    params={}
    if kind=='i2c':
        targets=dict(signal_net=s['output'],ground_net=s['ground'],pullup_ref=upper['ref'])
        params=dict(auto_close=True)
        if not scan(question,'C'):
            from_graph=sum(magnitude(p['value'],'C') for p in graph['parts']
                           if p['kind']=='C' and set(p['nets'])==set(pairs[1]))
            params['bus_capacitance_pF']=from_graph*1e12
    elif kind=='filter':
        targets=dict(input_net=s['input'],output_net=s['output'],ground_net=s['ground'],
                     resistor_ref=upper['ref'],capacitor_ref=lower['ref'])
    else:
        targets=dict(supply_net=s['input'],output_net=s['output'],ground_net=s['ground'],
                     top_ref=upper['ref'],bottom_ref=lower['ref'])
    ctx=_context('selected',graph,None,dict(targets=targets,parameters=params))
    for key in ctx['provenance']:
        ctx['provenance'][key]='topology:工作台工程或自动检查策略'
    title={'i2c':'I2C','divider':'直流分压','filter':'RC 低通'}[kind]
    if kind=='filter' and not re.search('温|容差|偏差|ppm|闭环',question,re.I):
        question=question.replace('自动','')
    parsed=parse(title+' '+question,ctx)
    if parsed['status']!='ready':
        missing=[NEEDED.get(key.split('.')[-1],key) for key in parsed.get('missing',[])]
        return issue('请核对或补充 '+'、'.join(parsed.get('errors',[])+missing or ['测点或数值范围']))|{'parsed':parsed}
    task=_flatten(parsed['task'])
    if any(parsed['task']['targets'].get(k)!=v for k,v in targets.items()):
        return issue('问题中的测点与当前模块不一致，请核对位号和网络。')
    if kind=='filter' and task.get('cutoff_band_Hz') and not task.get('auto_close'):
        return nominal_rc(graph,task,lower)
    outcome=(divider_run if kind=='divider' else execute)(task,graph)
    if outcome['status']!='completed':
        return issue(outcome.get('error','计算未完成'),outcome['status'])|{'task':task}
    closure=outcome.get('closure')
    if not closure:
        cutoffs='、'.join(f"{c['metrics']['cutoff_Hz']:.2f}" for c in outcome['cases'])
        return dict(status='measured',diagnosis=f"{lower['ref']} 所在低通的截止频率为 {cutoffs} Hz。请给出目标截止频率范围以便选容。",
                    task=task,cases=outcome['cases'],changes=[],scope=outcome['notes'])
    candidate=closure.get('candidate')
    changes=[]
    if kind=='i2c':
        before=closure['before']['max_rise_ns']
        limit=task['limit_ns']
        diagnosis=f"{upper['ref']} 与 {s['output']} 总电容决定上升时间。最坏 {before:.2f} ns，上限 {limit:g} ns。"
        if closure['status'] in ('needs_sink_evidence','timing_only'):
            diagnosis+=' 请提供保证灌电流（mA）和对应 VOL（V），才能核对低电平预算。'
        if candidate:
            changes=[dict(ref=upper['ref'],old=closure['pullup']['original_ohm'],new=candidate['new_ohm'],unit='Ω')]
            diagnosis+=f" 复验 {candidate['max_rise_ns']:.2f} ns，最坏灌电流需求 {candidate['static_sink_mA_at_low_r']:.3f} mA。"
    elif kind=='divider':
        lo,hi=closure['before_V']
        diagnosis=f"{upper['ref']}、{lower['ref']} 的戴维南电阻与负载共同决定输出。原范围 {lo:.3f}–{hi:.3f} V，最坏空载 {closure['before_idle_mA']:.3f} mA。"
        if candidate:
            changes=[dict(ref=part['ref'],old=old,new=new,unit='Ω') for part,old,new in
                     zip((upper,lower),closure['root']['original_ohm'],candidate['ohm']) if old!=new]
            lo,hi=candidate['voltage_range_V']
            diagnosis+=f" 复验 {lo:.3f}–{hi:.3f} V，空载 {candidate['worst_idle_mA']:.3f} mA。"
    else:
        lo,hi=closure['before_Hz']
        diagnosis=f"{upper['ref']}、{lower['ref']} 的时间常数决定截止点。原温度与容差范围 {lo:.2f}–{hi:.2f} Hz。"
        if candidate:
            changes=[dict(ref=lower['ref'],old=closure['root']['original_nF'],new=candidate['new_nF'],unit='nF')]
            lo,hi=candidate['range_Hz']
            diagnosis+=f" 复验 {lo:.2f}–{hi:.2f} Hz。"
    return dict(status=closure['status'],diagnosis=diagnosis,changes=changes,task=task,
                cases=outcome['cases'],closure=closure,scope=closure['limitations'],provenance=parsed['task']['provenance'])


def nominal_rc(graph,task,capacitor):
    low,high=task['cutoff_band_Hz']
    if not 0<low<high:
        raise ValueError('请提供升序截止频率范围。')
    baseline=execute(task,graph)
    if baseline['status']!='completed':
        return issue(baseline['error'])
    before=baseline['cases'][0]
    before['name']='改前 · 标称扫频'
    fc=before['metrics']['cutoff_Hz']
    old=magnitude(capacitor['value'],'C')
    result=dict(status='within_limits',diagnosis=f"标称截止频率 {fc:.2f} Hz，目标 {low:g}–{high:g} Hz。",
                cases=[before],changes=[],task=task,scope=['仅检查标称值，未计入温漂与容差。'])
    if low<=fc<=high:
        return result
    options=[x*10.**n for n in range(-16,0) for x in E24 if low<=fc*old/(x*10.**n)<=high]
    if not options:
        return result|dict(status='no_e24_candidate')
    chosen=min(options,key=lambda c:abs(fc*old/c-(low+high)/2))
    after=execute(task|dict(capacitance_candidates_F=[chosen]),graph)
    if after['status']!='completed':
        return issue(after['error'],after['status'])
    case=after['cases'][-1]
    case['name']='改后 · 标称扫频'
    measured=case['metrics']['cutoff_Hz']
    if not low<=measured<=high or case['verdict']!='pass':
        return result|dict(status='no_e24_candidate')
    result['cases'].append(case)
    result['changes'].append(dict(ref=capacitor['ref'],old=old*1e9,new=chosen*1e9,unit='nF'))
    result.update(status='adjusted_and_verified',diagnosis=result['diagnosis']+f' E24 选容后复验 {measured:.2f} Hz。')
    return result


def transistor(graph, plan, settings, question):
    """Assess commanded small-signal amplification using junction polarity and collector headroom."""
    devices=[p for p in graph['parts'] if p['kind']=='Q' and p['nets'][0]==settings['output']]
    if len(devices)!=1:
        raise ValueError('请指定唯一的共射放大管。')
    q=devices[0]
    if '不含饱和' in (q.get('generated') or {}).get('scope',''):
        return issue(f"{q['ref']} 只有有源区增益点，不能验证饱和。请换用覆盖饱和区的模型。")
    if q.get('model_type') not in ('NPN','PNP') or q.get('pending_roles'):
        raise ValueError('请先确认三极管的极性和 C/B/E 引脚。')
    sign=1 if q['model_type']=='NPN' else -1
    refs=[p for p in graph['parts'] if p['kind']=='R' and set(p['nets'])=={settings['input'],q['nets'][1]}]
    if len(refs)!=1:
        raise ValueError('未找到唯一的基极电阻')
    rb=refs[0]
    specified=set(re.findall(r'(?<![A-Z0-9])R\d+(?![A-Z0-9])',question.upper()))
    if specified and specified!={rb['ref'].upper()}:
        raise ValueError(f"本次仅支持调整 {q['ref']} 的基极电阻 {rb['ref']}，请核对位号。")
    original=magnitude(rb['value'],'R')
    supply=settings['supply_V']
    if not 0<settings['amplitude']<=supply:
        raise ValueError('请核对正弦峰值与电源电压。')

    def evaluate(resistance):
        trial=run(settings|dict(graph=graph,values={rb['id']:format(resistance,'.15g')}))
        columns=trial['columns']
        i,vce,vbe=[columns.index(q['ref']+'.'+key) for key in ('IC_mA','VCE_V','VBE_V')]
        rows=trial['samples']
        samples=[row for row in rows if row[0]>=1/settings['hz']]
        if len(samples)<3:
            raise ValueError('有效周期采样不足')
        cutoff=sum(sign*row[i]<.001 for row in samples)
        saturated=sum(sign*row[i]>=.001 and sign*(row[vbe]-row[vce])>=0 for row in samples)
        lo=min(row[2] for row in samples)
        hi=max(row[2] for row in samples)
        state='放大区'
        if cutoff or saturated:
            state='、'.join(k for k,v in [('截止',cutoff),('饱和',saturated)] if v)
        stats=dict(region=state,output_V=[lo,hi],vce_min_V=min(sign*row[vce] for row in samples),
                   peak_current_mA=max(abs(row[i]) for row in samples),cutoff_samples=cutoff,
                   saturation_samples=saturated,total_samples=len(samples),
                   gain_pp=(hi-lo)/(2*settings['amplitude']),base_resistance_ohm=resistance)
        return trial,stats

    raw,stats=evaluate(original)
    case=trace_case(raw,'改前 · 集电极电压',probes=True)|dict(metrics=stats)
    report=dict(status='measured',task=settings,cases=[case],changes=[],
                diagnosis=f"{q['ref']} 在 {settings['output']} 检出{stats['region']}，极性归一后的最低 VCE 为 {stats['vce_min_V']:.3f} V。",
                scope=['仅按共射小信号放大评估。取第二周期起的波形，集电极电流低于 1 μA 记为近截止，导通且基集结正偏记为饱和。增益按峰峰值比估计。',
                       '候选按全周期进入放大区、输出保留至少 5% 电源裕量且峰峰值增益大于 1 筛选。未检查器件功耗或额定值。'])
    report['spice_refs']={p['kind']+str(i+1):p['ref'] for i,p in enumerate(graph['parts'])
                          if p['kind'] in ('R','Q')}
    if (q.get('generated') or {}).get('scope'):
        report['scope'].append(q['generated']['scope'])
    def acceptable(m):
        lo,hi=m['output_V']
        return m['region']=='放大区' and lo>=.05*supply and hi<=.95*supply and m['gain_pp']>1
    if acceptable(stats):
        return report|dict(status='within_limits')
    if len([p for p in graph['parts'] if p['kind']!='TERMINAL'])!=3:
        return report|dict(diagnosis=report['diagnosis']+' 存在额外支路，仅报告观测结果。')
    report['diagnosis']+=f" 核对基极驱动和 {rb['ref']}。"
    options=sorted({x*10.**n for x in E24 for n in range(1,7) if original/10<=x*10.**n<=original*10})
    options=sorted(options,key=lambda x:abs(math.log(x/original)))
    trials=[]
    matches=[]
    for value in options:
        if math.isclose(value,original):
            continue
        output,m=evaluate(value)
        trials.append(m)
        if acceptable(m):
            center=sum(m['output_V'])/2
            matches.append((abs(center-supply/2),value))
    report['search']=trials
    if not matches:
        report['diagnosis']+=' 在原阻值 0.1 至 10 倍的候选范围内未找到满足条件的 E24 阻值。'
        return report|dict(status='no_e24_candidate')
    _,best=min(matches)
    replay,verified=evaluate(best)
    if not acceptable(verified):
        raise ValueError('候选电阻复验失败')
    report['cases'].append(trace_case(replay,'改后 · 集电极电压',probes=True)|dict(metrics=verified))
    report['changes']=[dict(ref=rb['ref'],old=original,new=best,unit='Ω')]
    report['status']='adjusted_and_verified'
    report['diagnosis']+=f" 同工况复验全周期处于放大区，输出 {verified['output_V'][0]:.3f}–{verified['output_V'][1]:.3f} V，峰峰值增益 {verified['gain_pp']:.2f}。"
    return report


def board_check(graph, question, demo):
    from contest_assistant import _board_work
    if re.search('寄生|上升时间|瞬态|I2C|串扰|阻抗|信号完整性',question,re.I):
        return issue('此处仅检查 PCB 供电压降。信号瞬态请在「走线寄生」中配置参考面、驱动及负载。')
    ctx=_context('selected',graph,None,{})
    parsed=parse(question,ctx)
    if parsed['status']!='ready' or parsed['task']['analysis']!='pcb_dc':
        return issue('请核对供电压降工况。'+ '、'.join(parsed.get('errors',[])+[
            NEEDED.get(k.split('.')[-1],k) for k in parsed.get('missing',[])]))|dict(parsed=parsed)
    task=_flatten(parsed['task'])
    result=_board_work(task,None if demo else graph)
    cases=result['cases']
    before=cases[0]['metrics']
    net=cases[0]['evidence']['workload']['supply']['net']
    scope=cases[0]['evidence']['assumptions'].copy()
    changes=[]
    state='measured'
    diagnosis=f"{net} 正端压降 {before['supply_drop_v']*1e3:.2f} mV。"
    if before.get('local_supply_v') is not None:
        diagnosis+=f" 回流抬升 {before['return_rise_v']*1e3:.2f} mV，负载处供电 {before['local_supply_v']:.4f} V。"
    worst=max(cases[0]['segments'],key=lambda s:abs(s['signed_drop_v']))
    diagnosis+=f" 最大单段压降 {before['max_segment_drop_v']*1e3:.2f} mV（{worst['id']}）。"
    if before['verdict']=='pass':
        state='within_limits'
    if before['verdict']=='fail':
        state='attention'
        diagnosis+=f" 低于要求的 {task['target_min_V']:g} V。"
        if demo:
            after=cases[1]['metrics']
            diagnosis+=f" 示例供电线加宽后为 {after['local_supply_v']:.4f} V。"
            if after['verdict']=='pass':
                state='adjusted_and_verified'
                changes=[dict(ref='VCC 线宽',old=.25,new=.5,unit='mm')]
        else:
            diagnosis+=' 建议先核对最大压降段，评估加宽或缩短走线。需用实际改版 PCB 复验。'
    if demo:
        scope.append('比较两份已有 PCB 文件，VCC 从 0.25 mm 加宽到 0.50 mm，回流保持不变。')
    return dict(status=state,diagnosis=diagnosis,task=task,cases=cases,changes=changes,scope=scope,
                comparison=result.get('comparison'))


def evaluate_plan(graph,plan,question):
    kind=plan['kind']
    if kind=='pcb':
        return board_check(graph,question,plan['demo'])
    if kind in ('divider','filter','i2c'):
        return physical_check(graph,plan,question)
    if kind=='matrix':
        key=re.search(r'(?<![A-Z0-9])(SW\d+)(?![A-Z0-9])',question,re.I)
        if not key:
            return issue('请指定测试按键，例如 SW1。')
        config=dict(ref=key[1].upper(),voltage=numeric(question,r'(?:供电|扫描电压)','V',3.3),
                    pull=numeric(question,r'下拉(?:电阻)?','R',10000),delay=numeric(question,r'间隔','time',1.5e6)/1e6)
        raw=run(dict(graph=graph,matrix=config))
        matrix=raw['matrix']
        model_scope=list(dict.fromkeys(p['generated']['scope'] for p in graph['parts']
                                       if (p.get('generated') or {}).get('scope')))
        return dict(status='measured',diagnosis=f"{config['ref']} 的两路检测线峰值为 "+'、'.join(
                    f'{net} {v:.3f} V' for net,v in zip(matrix['key']['rows'],matrix['peak_V'])),
                    task=config,scope=['外部夹具提供参考地并驱动指定列，未选按键松开。']+model_scope,changes=[],
                    cases=[trace_case(raw,'第一触点'),trace_case(raw,'第二触点',3)],matrix=matrix)
    settings=settings_for(question,plan)
    if kind=='bjt':
        if re.search('开关|开断|关断|数字驱动',question):
            return issue('此处仅评估共射小信号放大。开关电路允许饱和与截止，请在工作台配置脉冲激励。')
        return transistor(graph,plan,settings,question)
    result=run(settings|dict(graph=graph))
    rows=result['samples']
    low=min(row[2] for row in rows)
    high=max(row[2] for row in rows)
    text=f"{settings['output']} 输出范围 {low:.4g}–{high:.4g} V。"
    state='measured'
    if kind=='opamp':
        rail=settings['supply_V']
        if low<=rail*.025 or high>=rail*.975:
            text+=' 输出接近电源轨，需核对供电、反馈和输入幅度，存在限幅风险。'
            state='attention'
    if kind=='rectifier':
        negative=[abs(row[2]) for row in rows if row[1]<0]
        if negative:
            text+=f" 输入为负时输出绝对值峰值 {max(negative):.4g} V。"
    return dict(status=state,task=settings,diagnosis=text,cases=[trace_case(result,'输出电压',probes=True)],changes=[])


def laboratory(mode,request,graph):
    """Explicit fixtures stay separate from free-text, topology-selected measurements."""
    from pcb_multi import example as pcb_example, signal, plane
    import dynamic_models
    params=json.loads(request.get('settings','{}'))
    if not isinstance(params,dict):
        raise ValueError('工况需为 JSON 对象')
    fixture=graph is None
    if fixture and request.get('demo')!=mode:
        raise ValueError('示例工程与专项类型不一致')
    from mixed_lab import MODES,TITLES,operate
    if mode in MODES:
        checks=[operate(mode,params,graph)]
        label=TITLES[mode]+' · '+checks[0]['title']
        sha=digest(graph if graph is not None else checks[0]['task'])
    elif mode=='section':
        from passive_sections import discover,simulate
        if fixture or graph.get('pcb') or set(params)-{'module','voltage','load_ohm','load_pf'}:
            raise ValueError('需要已导入的原理图与合法边界条件')
        module=next((m for m in discover(graph) if m['id']==params.get('module')),None)
        if not module:raise ValueError('该支路不可用，请刷新并重新检查原理图')
        params.pop('module')
        result=simulate(module,**params)
        label='局部验证 · '+' / '.join(module['refs'])
        metrics=result['metrics']
        desc=f"局部末值 {metrics['last_sample_V']:.6g} V，与解析解最大差值 {metrics['max_error_V']:.3g} V。"
        if metrics['tau_s']:desc+=f" 时间常数 {metrics['tau_s']:.5g} s。"
        if module['open_pins']:desc+=' 输出端开路假设 '+', '.join(module['open_pins'])+'。'
        result['name']='隔离无源支路'
        checks=[dict(kind='section',title=label,status='measured',diagnosis=desc,task=dict(module=module,**params),
                     scope=[result['scope'],f"原图有 {len(graph.get('issues',[]))} 项预检问题，本次未执行整图仿真。"],
                     cases=[result],changes=[])]
        sha=digest(graph)
    elif mode=='dynamic':
        if not fixture or params:
            raise ValueError('动态基准仅适用于四个固定教学台架')
        checks=dynamic_models.characterize()+[dynamic_models.lujing_recovery()]
        label='器件动态基准'
        sha=digest([case['netlist'] for c in checks for case in c['cases']])
    else:
        if fixture:
            graph=pcb_example('multidrop' if mode=='multidrop' else 'plane-port')
        if not graph.get('pcb'):
            raise ValueError('需要导入 PCB 文件')
        checks=[(signal if mode=='multidrop' else plane)(graph,params)]
        label=('内置测试板' if fixture else '已导入 PCB')+' · '+checks[0]['title']
        sha=digest(graph)
    return dict(schema='rc-lab-diagnosis/1',question=label,source=label,graph_sha256=sha,
                source_sha256=(graph or {}).get('source_sha256'),demo=mode if fixture else None,
                checks=checks,blocked=[],unmatched=[],warnings=[],status='completed',
                provider=dict(called=False,model='RP2040 固件执行' if mode=='mcu' else '指定台架 · ngspice',fallback='按指定工况运行，无需语言模型。'))


def run_agent(request,graph=None,api=None):
    mode=request.get('mode')
    from mixed_lab import MODES
    if mode in ('dynamic','multidrop','plane','section',*MODES):
        return laboratory(mode,request,graph)
    if mode or 'settings' in request:
        raise ValueError('无效的实验模式')
    demo=request.get('demo') if graph is None else None
    if graph is None:
        graph=example(demo)
    question=request.get('question','').strip()
    if not 1<=len(question)<=1200:
        raise ValueError('请输入 1–1200 字的检查要求')
    source=digest(graph)
    def describe(e):
        where=' · '.join(str(e[k]) for k in ('page','ref') if e.get(k))
        if 'x' in e and 'y' in e:
            where+=f" ({e['x']}, {e['y']})"
        return ' '.join(filter(None,[where,e.get('message'),e.get('hint')]))
    warnings=[describe(e) for e in graph.get('erc',[]) if e.get('severity')=='warning']
    report=dict(schema='rc-lab-diagnosis/1',question=question,demo=demo,source=graph.get('sheet',demo),
                graph_sha256=source,source_sha256=graph.get('source_sha256'),
                warnings=warnings,checks=[],blocked=[],unmatched=[],provider={'called':False})
    for p in graph.get('parts',[]):
        if p.get('pending_roles'):
            report['blocked'].append(p['ref']+' 需先核对引脚角色 '+', '.join(p['pending_roles']))
    if not graph.get('pcb'):
        report['blocked'].extend(graph.get('issues',[]))
        report['blocked'].extend(describe(e) for e in graph.get('erc',[]) if e.get('severity')=='error')
        report['blocked']=list(dict.fromkeys(report['blocked']))
    else:
        report['blocked']=[]
        warnings.append('仅提取 PCB 铜线与焊盘，外部电源和负载由工况指定，未仿真板上器件。')
    if report['blocked']:
        report['status']='blocked'
        return report
    normalized=norm(question)
    plans=([dict(kind='pcb',title='PCB 供电回路',demo=bool(demo))] if graph.get('pcb') else suggestions(graph))
    kinds=list(dict.fromkeys(p['kind'] for p in plans))
    provider=request.get('provider','rules')
    if provider not in ('rules','codex_astra','codex_profile','api'):
        raise ValueError('未知的规划方式')
    model=choose_tool(question,provider,kinds,api)
    report['provider']=model
    plans,report['unmatched']=select_plans(normalized,plans,model)
    if not plans and not graph.get('pcb') and not kinds:
        grounds=sorted({net for p in graph.get('parts',[]) for net in p.get('nets',[])
                        if net.upper() in ('GND','0','AGND','DGND','VSS','PGND')})
        if len(grounds)!=1:
            report['unmatched'].append('发现多个参考地 '+', '.join(grounds)+'，请指定参考节点。' if grounds
                                       else '未找到参考地，请核对 GND、VSS 或 0 节点及其连接。')
    # A semicolon separates independent measurements. Keep shared conditions intact otherwise.
    clauses=re.split(r'[;；]',normalized)
    kinds_by_clause=[{k for k,(_,pattern) in TOOLS.items() if re.search(pattern,clause,re.I)}
                     for clause in clauses]
    independent=len(clauses)>1 and all(len(keys)==1 for keys in kinds_by_clause)
    for plan in plans:
        matches=[clause for clause,keys in zip(clauses,kinds_by_clause) if plan['kind'] in keys]
        prompt=matches[0] if independent and len(matches)==1 else normalized
        try:
            result=evaluate_plan(graph,plan,prompt)
        except (ValueError,ArithmeticError,RuntimeError,OSError) as exc:
            result=issue(str(exc))
        report['checks'].append(dict(kind=plan['kind'],title=plan['title'],prompt=prompt,**result))
    report['status']='completed' if any(c['cases'] for c in report['checks']) else 'needs_input'
    if report['status']=='completed' and (report['unmatched'] or any(not c['cases'] for c in report['checks'])):
        report['status']='partial'
    if model.get('called') and report['status'] in ('completed', 'partial'):
        from model_reader import choose
        findings=[check['diagnosis'] for check in report['checks'] if check['cases']]
        try:
            prompt='按用户的要求，选择应该优先说明的仿真结果。'+question
            if provider=='api':
                from ai_provider import choose as api_choose
                review=api_choose(prompt,findings,api)
            else:
                review=choose(prompt,findings,configured=True) if provider=='codex_profile' else choose(prompt,findings)
        except (ImportError,RuntimeError,ValueError,OSError):
            warnings.append('模型未完成结果排序，保留全部原始检查结果。')
            return report
        report['review']={'model':review['model'],'revision':review['revision'],'selected':review['selected'],
                          'codex':review.get('codex'),'reasoning_effort':review.get('reasoning_effort'),
                          'options':findings,'api':review.get('api'),'role':'从本次求解证据中选择优先说明的结果'}
    return report


if __name__=='__main__':
    try:
        payload=json.load(sys.stdin.buffer)
        report=run_agent(payload['request'],payload.get('graph'),payload.get('api'))
        print(json.dumps(report,allow_nan=False))
    except (ValueError,TypeError,KeyError,RuntimeError,OSError,ImportError,ArithmeticError) as exc:
        print(json.dumps({'error':str(exc)}))
