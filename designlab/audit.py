"""Traceable schematic review. Unknown limits are kept separate from verified violations."""
from collections import defaultdict,Counter
import math
import re

from chip_sections import inspect,rail
from circuit import magnitude
from passive_sections import discover
from .inventory import identity,infer,norm

SEVERITY={'critical':0,'high':1,'review':2,'unknown':3,'info':4}
TITLES={'cascade':'跟随与反相调理','feedback':'运放闭环反馈','follower':'电压跟随器','collector':'比较与开集电极输出',
        'regulated_rc':'稳压后供电滤波','buck_program':'数控降压反馈','shunt':'分流电流采样','gpio':'数字接口与串联阻尼'}
PURPOSE={
    'R':'连接两端并限制电流，压降取决于支路电流。',
    'C':'储存电荷，电流由两端电压的变化率决定。',
    'L':'限制支路电流变化，需核对饱和电流及续流路径。',
    'D':'提供方向相关的导通路径，需核对极性、反向额定和电流。',
    'LED':'指示通断状态，需要核对限流支路和极性。',
    'SW':'切换连接关系，需要确认每个档位的引脚对。',
    'MCU':'控制、采样或通信，具体模式依赖程序与时钟。',
    'MODULE':'可追踪外部网络，内部功能和模式尚待核对。',
    'CONN':'外部接口或测试点，不自行产生激励。',
    'OP':'放大或缓冲模拟信号，须核对反馈、供电和共模范围。',
    'COMP':'比较两路输入，输出结构决定是否需要上拉。',
    'LDO':'调节输出电压，需检查压差、使能、输出电容和负载。',
    'M':'受栅源电压控制导通，需核对体二极管和栅压。',
    'Q':'电流控制的开关或放大级，需要核实偏置与工作区。'}


def issue(kind,severity,refs,reason,fix,**details):
    return dict(code=kind,severity=severity,refs=list(dict.fromkeys(refs)),reason=reason,fix=fix,**details)


def excursion(series,limit,*,absolute=True):
    """Piecewise-linear crossing times use both terminals, never a single peak-to-ground."""
    if limit<=0 or not math.isfinite(limit) or not series:
        raise ValueError('缺少有效限值或测量')
    if any(not math.isfinite(t+v) for t,v in series) or any(b[0]<=a[0] for a,b in zip(series,series[1:])):
        raise ValueError('采样必须有限且时间严格递增')
    peak=max(series,key=lambda q:abs(q[1]) if absolute else q[1])
    value=abs(peak[1]) if absolute else peak[1]
    windows=[]
    for a,b in zip(series,series[1:]):
        cuts=[a,b]
        if b[1]!=a[1]:
            for v in ([limit,-limit] if absolute else [limit]):
                frac=(v-a[1])/(b[1]-a[1])
                if 0<frac<1:
                    cuts.append((a[0]+frac*(b[0]-a[0]),v))
        intervals=sorted(cuts)
        for left,right in zip(intervals,intervals[1:]):
            mid=(left[1]+right[1])/2
            if (abs(mid) if absolute else mid)>limit:
                if windows and windows[-1][1]==left[0]:
                    windows[-1][1]=right[0]
                else:
                    windows.append([left[0],right[0]])
    return dict(peak=value,signed=peak[1],time_s=peak[0],limit=limit,excess=value-limit,
                percentage=(value/limit-1)*100,windows=windows,duration_s=sum(b-a for a,b in windows) if len(series)>1 else None)


def limits(p):
    result=[]
    for key,value in (p.get('ratings') or {}).items():
        if key in ('voltage_V','power_W','vgs_V','vds_V','supply_V','current_A') and type(value) in (float,int) and math.isfinite(value) and value>0:
            result.append((key,value,'已提供的原始额定值','verified'))
    desc=(p.get('sourceMetadata') or {}).get('description') or ''
    kind=(p.get('review') or {}).get('kind',p['kind'])
    if kind=='C' and not any(q[0]=='voltage_V' for q in result):
        candidates=re.findall(r'(?<![a-zA-Z0-9.])(\d+(?:\.\d+)?)\s*[vV](?:DC)?(?![a-zA-Z])',desc)
        if len(set(candidates))==1 and float(candidates[0])>0:
            result.append(('voltage_V',float(candidates[0]),'图纸器件描述 '+desc[:160],'catalog'))
    return result


def stresses(p,traces,*,confirmed=True,assumed=None):
    """traces = {time:[...], nets:{net:[...]}, reference:'...'}."""
    series=traces.get('nets',{})
    time=traces.get('time',[])
    kind=(p.get('review') or {}).get('kind',p['kind'])
    roles=dict(zip(p.get('pin_roles',[]),p['nets']))
    found=[]
    def report(code,level,reason,fix,**details):
        found.append(issue(code,level,[p['ref']],reason,fix,part=p.get('id'),**details))
    proof=limits(p)
    if assumed is not None:
        proof.append(('voltage_V',assumed,'用户试算限值','hypothesis'))
    if not confirmed:
        report('numeric_unknown','unknown','计算未收敛或终点不完整，无法核定峰值。','调整最大步长并复验。')
        return found
    if not proof and kind in ('C','R','Q','M','OP','X','D','L'):
        report('missing_limit','unknown','没有匹配当前工况的额定值。','补充完整型号、手册极限表及测试条件。')
    for metric,limit,origin,grade in proof:
        pins={'vgs_V':('G','S'),'vds_V':('D','S'),'supply_V':('VP','VN')}.get(metric)
        if pins:
            a,b=(roles.get(x) for x in pins)
        elif len(p['nets'])==2:
            a,b=p['nets']
        else:
            a,b=None,None
        if not a or not b or a not in series or b not in series or not time or any(len(series[k])!=len(time) for k in (a,b)):
            report('missing_measurement','unknown',metric+' 缺少两端同一时基的测量或参考端。','在指定引脚放置差分探针并复跑。',origin=origin)
            continue
        signal=[(t,x-y) for t,x,y in zip(time,series[a],series[b])]
        unit='V'
        if metric in ('power_W','current_A'):
            if kind!='R':
                report('missing_current','unknown','缺少可核对的器件支路电流。','接入支路电流探针。')
                continue
            r=magnitude(p['value'],'R')
            unit='W' if metric=='power_W' else 'A'
            signal=[(t,v*v/r if unit=='W' else v/r) for t,v in signal]
        try:
            result=excursion(signal,limit)
        except ValueError as e:
            report('invalid_waveform','unknown',str(e),'导入未截断的同一时间轴原始数据。')
            continue
        detail=dict(metric=metric,unit=unit,terminals=[a,b],grade=grade,origin=origin,measurement=result,
                    reference=traces.get('reference'),sample_count=len(time))
        if result['excess']>1e-12:
            level='critical' if grade=='verified' and not traces.get('estimated') else 'high'
            msg=f"{a} 与 {b} 之间测得 {result['peak']:.6g} {unit}，限值 {limit:g} {unit}，超出 {result['excess']:.6g} {unit}（{result['percentage']:.2f}%）。"
            if traces.get('estimated'):
                msg='按网络标称值估计，'+msg.replace('测得','约')
            report('over_limit',level,msg,'核对绝对最大值、温度与脉冲时间，检查启动和最差负载，复验更高额定规格的同封装候选。',**detail)
        elif grade=='hypothesis':
            report('assumed_limit','review','手填试算限值未触发，原始额定值仍独立检查。','核查厂商资料。',**detail)
        elif result['peak']>.9*limit:
            report('low_margin','review','相对所给限值余量不足 10%，这是本工具的复核门槛。','检查容差、温度和峰值裕量。',**detail)
        if kind=='C' and p.get('positive_pin') in p.get('pin_numbers',[]):
            sign=1 if p['pin_numbers'][0]==p['positive_pin'] else -1
            reverse=min(v*sign for _,v in signal)
            if reverse<-.001:
                report('reversed_polarity','high',f'有极性电容出现 {reverse:g} V 反向电压。','核对正负端及允许反压。',**detail)
    return found


def power_checks(regulators):
    byout=defaultdict(list)
    issues=[]
    for r in regulators:
        if r.get('mode') in ('internal','bypass','reference'):
            if r.get('external_load'):
                issues.append(issue('restricted_port','high',[r['ref']],'内部基准或去耦端被当作外部供电。','核对引脚允许用途，恢复独立外部供电。'))
            continue
        if r.get('out'):
            byout[r['out']].append(r)
    for out,devices in byout.items():
        if len(devices)>1 and not all(d.get('parallel_ok') for d in devices):
            issues.append(issue('parallel_outputs','high',[d['ref'] for d in devices],
                out+' 有多个稳压输出，未取得均流或隔离许可。','分别检查上电顺序、关断高阻、反灌和均流条件。',net=out))
        for up in devices:
            for down in regulators:
                if down.get('input')!=out or down is up or down.get('mode') in ('internal','bypass','reference'):
                    continue
                refs=[up['ref'],down['ref']]
                v1=up.get('minimum_V',up.get('target_V'))
                v2=down.get('target_V')
                drop=down.get('drop_V')
                if None in (v1,v2,drop):
                    issues.append(issue('power_gap','unknown',refs,'两级稳压串联，缺输入下限、目标电压或负载对应压差。','补充手册压差曲线与使能条件。',net=out))
                    continue
                margin=v1-v2-drop
                if margin<0:
                    code='dropout'
                    level='high'
                    reason=f'第二级输入裕量 {margin:.4g} V。若两级同压，需核对重复稳压、掉压或旁路用途。'
                elif down.get('purpose') in ('noise','isolation','sequence'):
                    code='intentional_cascade'
                    level='info'
                    reason=f'二级稳压保留了 {margin:.4g} V 压差裕量，已有降噪、隔离或时序设计意图。'
                else:
                    code='series_review'
                    level='review'
                    reason=f'二级压差裕量 {margin:.4g} V，需核实滤波、分域或关断作用。'
                issues.append(issue(code,level,refs,reason,'比较去除前后的供电裕量、纹波和上电时序，保留原设计。',net=out,margin_V=margin))
    return issues


def regulator(p):
    from chip_models import LIB
    from .inventory import family_name
    pins=dict(zip(map(norm,p.get('pin_roles',[])),p['nets']))
    model=family_name(identity(p)['mpn'])
    review=p.get('review') or {}
    values=review.get('params',{})
    params=LIB.get(model,{})
    feature=review.get('feature') or {}
    if infer(p) not in ('LDO','REF','LDO_EN') and review.get('kind') not in ('LDO','REF','LDO_EN') and not {'VIN','VOUT'}<=set(pins):
        return None
    src=pins.get('VIN',pins.get('IN'))
    dst=pins.get('VOUT',pins.get('OUT'))
    if not src or not dst:
        return None
    return dict(ref=p['ref'],input=src,out=dst,target_V=values.get('target',params.get('target_V')),
                drop_V=values.get('drop',params.get('drop_V')),mode=feature.get('key','external'),
                purpose=p.get('intent'),parallel_ok=p.get('parallel_ok',False))


def explain(graph):
    groups=[]
    used=set()
    for section in discover(graph):
        r=section['feed'][2]
        c=sum(v for _,k,v,_ in section['legs'] if k=='C')
        g=sum(1/v for _,k,v,_ in section['legs'] if k=='R')
        gain=1/(1+r*g)
        title='阻容滤波或延时' if c else '电阻分压'
        theory=f"分压比 {gain:.6g}，外部支路每增加 10 mA，串阻压降增加 {r*.01:.5g} V。"
        if c:
            theory+=f" 并联电容 {c:.6g} F，忽略外部负载时 τ = {r*gain*c:.5g} s。"
        used.update(section['refs'])
        groups.append(dict(id=section['id'],title=title,refs=section['refs'],inputs=[section['input']],
            outputs=[section['output']],reference=section['ground'],purpose='串联电阻限制电流，'+
              ('对地电容抑制变化，也会延缓建立。' if c else '下臂负载决定输出电平。'),
            theory=theory,unknown=['外部引脚开路 · '+', '.join(section['open_pins'])] if section['open_pins'] else [],
            task='probe',level='topology'))
    ic=inspect(graph)
    for m in ic['modules']:
        mode=m['mode']
        refs=[m['ref']]
        for k in ('feedback','pull','divider','leg','caps','series','resistor','upper'):
            items=m.get(k,[])
            if isinstance(items,dict):
                items=[items]
            refs.extend(d['ref'] for d in items if isinstance(d,dict) and d.get('ref'))
        if mode=='cascade':
            refs.append(m['upstream']['ref'])
        if mode=='buck_program':
            refs.extend([m['pot'],m['inductor'],m['jumper']])
        refs=list(dict.fromkeys(refs));used.update(refs)
        detail={
          'cascade':'跟随器隔离前端阻抗，第二级反相并叠加直流偏置。',
          'feedback':'负反馈决定低频增益，跨接电容还会限制高频响应。',
          'follower':'输出接回反相输入，在线性范围内输出跟随正端。',
          'collector':'正反馈改变两个方向的切换阈值，开集输出依靠上拉恢复高电平。',
          'regulated_rc':'稳压后串联电阻和并联电容滤波。串阻还会造成随负载变化的直流压降。',
          'buck_program':'反馈电阻与数字变阻器对输出电压分压，由采样电压决定稳态目标。',
          'shunt':'分流电阻把电流转成差分电压，量化结果受测量范围限制。',
          'gpio':'外部电平通过串阻到达 GPIO。方向和采样时刻由固件决定。'}[mode]
        theory=''
        if mode in ('feedback','cascade'):
            theory=f"低频反相增益 −{m['feedback']['value']/m['leg']['value']:.6g}。"
        if mode=='regulated_rc':
            theory=f"无外部负载的一阶时间常数 {m['resistor']['value']*sum(c['value'] for c in m['caps']):.6g} s。"
        if mode=='collector':
            theory=f"上拉 {m['pull']['value']:g} Ω。阈值须连同上下分压电阻、正反馈和输出负载求解。"
        if mode=='shunt':
            theory=f"每安培产生 {m['resistor']['value']*1000:g} mV 压差。"
        ins=[m[k] for k in ('input','positive','negative','network','enable') if m.get(k)]
        outs=[m['output']] if m.get('output') else []
        groups.append(dict(id=m['id'],title=TITLES[mode],refs=refs,inputs=ins,outputs=outs,
                           reference=m.get('minus_rail'),purpose=detail,theory=theory,
                           unknown=['芯片按系列近似，未核实全部工作范围。',*m.get('omitted',[])],
                           task='stage',level='topology',mode=mode))
    from .modules import trace_ports
    from .power import audio_paths
    from .capture import inputs
    groups.extend(trace_ports(graph))
    for m in audio_paths(graph):
        groups.append(dict(id=m['id'],title='差分输入与音频功放',refs=m['refs'],inputs=[d['input'] for d in m['legs']],
            outputs=[m['ports']['VOP'],m['ports']['VON']],reference=m['ports']['GND'],purpose='隔直电容去除直流，两支输入电阻决定交流增益。',
            theory='中频电压增益约为 240 kΩ / Rin，需检查输出摆幅与扬声器负载。',unknown=['开关音频与声学未建模。'],task='audio',level='topology'))
    for m in inputs(graph):
        groups.append(dict(id=m['id'],title='八通道逻辑输入采集',refs=[m['header'],m['cpu']]+[d['resistor'] for d in m['channels']],
            inputs=[ch['outside'] for ch in m['channels']],outputs=[ch['network'] for ch in m['channels']],reference=None,
            purpose='按连接器脚号追踪至八个 GPIO 输入，串联电阻与总输入电容共同影响边沿。',
            theory='按已知码型逐位对比端口、固件缓存和主机解码。',unknown=['需要外部时钟、相位、驱动阻抗和输入电容。'],task='capture',level='topology'))
    per_part=[]
    for p in graph['parts']:
        kind=(p.get('review') or {}).get('kind') or infer(p)
        links=[m['id'] for m in groups if (p['id'] in m['ids'] if 'ids' in m else p['ref'] in m['refs'] and
               (not m['inputs']+m['outputs'] or set(p['nets'])&set(m['inputs']+m['outputs']) or p['kind'] in ('R','C')))]
        desc=PURPOSE.get(kind,'当前仅有端口和类别信息，需核对资料与功能。')
        level='explained' if links else 'partial' if kind in PURPOSE and kind!='MODULE' else 'unknown'
        if not links and p['kind']=='C' and len(p['nets'])==2 and any(rail(n)==0 for n in p['nets']):
            desc='一端接参考地，可能用于旁路、滤波或定时。用途需要结合上游阻抗。'
        per_part.append(dict(id=p['id'],ref=p['ref'],value=p.get('value',''),kind=kind,description=desc,
                nets=p['nets'],page=p.get('pageId'),modules=links,level=level))
    return dict(groups=groups,parts=per_part,coverage=dict(Counter(x['level'] for x in per_part)),unmatched=ic['unmatched'])


def audit(graph,*,traces=None,assumptions=None):
    assumptions=assumptions or {}
    findings=[];regs=[]
    nets=defaultdict(list)
    for p in graph['parts']:
        for n in set(p['nets']):
            nets[n].append(p)
    modules=explain(graph)
    guessed={n:[rail(n)] for n in nets if rail(n) is not None}
    static=dict(time=[0.0],nets=guessed,reference='显式网络名，仅用于静态预检',estimated=True)
    for p in graph['parts']:
        r=regulator(p)
        if r:
            regs.append(r)
            if r.get('mode') in ('bypass','internal','reference'):
                r['external_load']=any(x['ref']!=p['ref'] and x['kind'] not in ('C','TERMINAL') for x in nets[r['out']])
        subset=traces if traces and any(n in traces.get('nets',{}) for n in p['nets']) else static
        findings.extend(stresses(p,subset,confirmed=subset.get('valid',True),assumed=assumptions.get(p['id'])))
        if len(p.get('pin_numbers',[]))!=len(set(p.get('pin_numbers',[]))):
            findings.append(issue('duplicate_pin','high',[p['ref']],'同一实例存在重复脚号。','核对符号和物理封装后再绑定。',part=p['id']))
        if p.get('pending_roles'):
            findings.append(issue('unmapped','unknown',[p['ref']],'端口映射尚未完成。','对照原始引脚表逐脚确认。',part=p['id']))
        review=p.get('review') or {}
        if review.get('kind')=='COMP' and review['params'].get('open')==1:
            pin=dict(zip(p['pin_roles'],p['nets'])).get('OUT')
            pull=[x for x in nets.get(pin,[]) if x['kind']=='R' and any((rail(n) or 0)>0 for n in x['nets'] if n!=pin)]
            if not pull:
                findings.append(issue('pullup','high',[p['ref']],'开漏输出未找到接明确正电源的上拉。','确认外部或内部上拉和允许灌电流。',part=p['id'],net=pin))
            elif len(pull)>1:
                req=1/sum(1/magnitude(x['value'],'R') for x in pull)
                findings.append(issue('parallel_pull','review',[x['ref'] for x in pull],f'多个上拉并联，等效 {req:.5g} Ω。','核对各电源是否相同并计算低电平电流。',net=pin))
    findings.extend(power_checks(regs))
    from .operating import preflight
    operating=preflight(graph,traces)
    findings.extend(operating['findings'])
    from .consistency import compare
    conflicts=compare(graph)
    for row in conflicts:
        other=row['alternatives'][0]
        origin='原图实例描述' if row['classification']=='instance' else '关联器件库'
        findings.append(issue('value_mismatch','high' if row['classification']=='instance' else 'review',[row['ref']],
            f"图纸标注 {row['nominal']}，{origin}给出 {other['value']}。型号 {row['mpn'] or '待确认'}。",
            '以作者图纸值作默认试算。核对采购 BOM、封装和实物，库默认值不能代替装配值。',part=row['id'],values=row))
    from .scope_chain import paths,HGSEMI
    for c in paths(graph):
        cmp=c['comparator']
        if 'HGSEMI' in str(cmp.get('manufacturer','')).upper() and cmp['model']=='LM393' and cmp['high_V']-cmp['low_V']<5:
            findings.append(issue('common_mode_conditions','unknown',[cmp['ref']],
                '华冠 LM393 的共模表列明 5–30 V 供电，当前供电低于该测试范围。',
                '核对完整订货号和低压共模曲线，或在实物上同时测两路输入和输出。',source=HGSEMI))
    for a in graph.get('board_evidence',{}).get('aliases',[]):
        path=a.get('path')
        refs=[path['first'][0],path['last'][0]] if path else []
        findings.append(issue('case_sensitive_nets','info' if path else 'high',refs,
            '原图存在仅大小写不同的网络 '+' / '.join(a['labels'])+'。'+
            (f"PCB 同网焊盘之间找到 {len(path['segments'])} 段铜线，共 {path['length_mm']:.3f} mm。" if path else '缺少同网互连证据。'),
            '保留原标签，核对原理图与 PCB 版本、焊盘和实际通路。',path=path))
    for e in graph.get('erc',[]):
        if e.get('code')=='unsupported-model' or e.get('severity')!='error':
            continue
        severity='high'
        text=e.get('message','连接待核对')
        fix='回到图纸复核驱动方向、装配和工作模式。'
        extras={}
        if e.get('code')=='output-short':
            from .modules import port_directions
            net=next((n for n in graph.get('nets',[]) if text.endswith('：'+n)),None)
            if net:
                roles=port_directions(graph,net)
                extras=dict(ports=roles,net=net)
                if sum(x['direction']=='可能输出' for x in roles)==1 and all(x['direction']!='方向未核实' for x in roles):
                    fix='脚名只显示一个可能输出，另有受电或无源端。请核实原生属性是否把同名电源标记也当作驱动。保留原 ERC 阻断。'
        findings.append(issue('erc',severity,[e.get('ref') or e.get('objectId','工程')],text,fix,part=e.get('objectId'),**extras))
    for s in modules['unmatched']:
        findings.append(issue('topology','review',[s.split()[0]],s,'核对正负反馈、共用供电、未装配支路及端口绑定。'))
    findings.sort(key=lambda row:SEVERITY[row['severity']])
    return dict(**modules,operating=operating,findings=findings,value_conflicts=conflicts,severity=dict(Counter(x['severity'] for x in findings)),regulators=regs,
                status='blocked' if any(x['severity']=='critical' for x in findings) else 'review',
                scope='覆盖率按原图实例计算。网络名仅作为标称值线索，缺额定值或实测时不推断安全。')
