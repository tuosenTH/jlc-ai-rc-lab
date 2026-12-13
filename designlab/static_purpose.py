"""Infer roles from wiring only. Interpret a solved point without changing the circuit."""
from collections import defaultdict
from chip_sections import rail
from .inventory import norm

LABELS={'amplifier':'线性放大','switch':'开关驱动','emitter_follower':'射极跟随',
        'regulate':'持续稳压','clamp':'过压钳位','indicator':'状态指示','power_led':'电源指示',
        'low_side':'低端开关','high_side':'高端开关','isolate':'双向隔离候选',
        'buffer':'电压跟随','feedback':'负反馈放大','comparator':'电压比较','hysteresis':'滞回比较',
        'unknown':'用途待确认'}
KINDS={'Q':('amplifier','switch','emitter_follower'),'ZENER':('regulate','clamp'),
       'LED':('indicator','power_led'),'M':('low_side','high_side','isolate','switch'),
       'OP':('buffer','feedback','comparator'),'COMP':('comparator','hysteresis')}
KINDS['PMOS']=KINDS['M']
KINDS['PNP']=KINDS['Q']
EXPECT={'switch':{'on':'饱和导通','off':'截止'},'indicator':{'on':'点亮','off':'熄灭'},
        'clamp':{'standby':'正常待机','conduct':'触发钳位'},
        'comparator':{'low':'下拉','release':'释放'},'hysteresis':{'low':'下拉','release':'释放'}}
EXPECT['power_led']=EXPECT['indicator']
for _key in ('low_side','high_side','isolate'):
    EXPECT[_key]={'on':'导通','off':'关断'}


def infer_all(items,ground,pins):
    index=defaultdict(list)
    for row in items:
        for net in set(row['nets']):index[net].append(row)
    digital={p['net'] for p in pins}
    supplies={r['ports']['out'] for r in items if r['kind'] in ('LDO','ADJ','BUCK') and r['ports'].get('out')}
    supplies.update(n for n in index if n and ((rail(n) or 0)>0 or norm(n.split(':')[-1]) in ('VIN','VCC','VDD','BAT+','VBUS')))
    def zero(n):
        return n is not None and (n==ground or rail(n)==0)
    def resistors(n):
        return [(r,next(v for v in r['nets'] if v!=n)) for r in index.get(n,[])
                if r['kind']=='R' and len(set(r['nets']))==2]
    def refs(entries):return '、'.join(x['ref'] for x in entries[:5])
    proposals=[]
    for row in items:
        k=row['kind'];q=row['ports']
        if k not in KINDS:continue
        observations=[];facts=[];role='unknown'
        def see(code,reason):
            observations.append(reason);facts.append(code)
        if k in ('Q','PNP'):
            b,c,e=q['base'],q['c'],q['e']
            bias=resistors(b)
            driving=[r for r,v in bias if v in digital]
            divider=any(v in supplies for _,v in bias) and any(zero(v) for _,v in bias)
            emitter=[r for r,v in resistors(e) if zero(v) or v in supplies]
            output=[r for r,v in resistors(c) if zero(v) or v in supplies]
            loads=[r for r in index[c] if r['kind'] in ('LED','DRIVER','SW')]
            coupling=any(r['kind']=='C' and not any(zero(n) for n in r['nets']) for r in index[b])
            if divider:see('base_divider','基极有上下偏置电阻 '+refs([r for r,_ in bias])+'。')
            if output:see('collector_resistor','集电极通过 '+refs(output)+' 接供电或参考端。')
            if emitter:see('emitter_resistor','发射极串有 '+refs(emitter)+'。')
            if driving or b in digital:see('gpio_base','基极由数字端口直接或经电阻驱动。')
            if loads:see('collector_switched_load','集电极接开关型负载 '+refs(loads)+'。')
            if coupling:see('input_capacitor','基极有可能用于信号耦合的电容。')
            if driving or b in digital or loads:
                if not divider and not coupling:role='switch'
            elif emitter and (c in supplies if k=='Q' else zero(c)):role='emitter_follower'
            elif output and (divider or coupling):role='amplifier'
            if not bias and b not in digital:see('base_drive_unknown','未识别独立基极偏置或驱动。')
        elif k=='ZENER':
            a,c=q['a'],q['k']
            feed=[r for r,v in resistors(c) if v in supplies]
            load=[r for r,v in resistors(c) if zero(v)]
            signal=c in digital or any(r['kind'] in ('M','PMOS') and r['ports'].get('gate')==c for r in index[c])
            if zero(a):see('anode_reference','阳极接参考端。')
            if feed:see('series_feed','阴极经 '+refs(feed)+' 连接供电。')
            if load:see('parallel_load','稳压管两端有并联负载 '+refs(load)+'。')
            if signal:see('protected_signal','阴极连接 GPIO 或 MOS 栅极，可能用于限压保护。')
            if zero(a) and signal and not load:role='clamp'
            elif zero(a) and feed and load and not signal:role='regulate'
        elif k=='LED':
            a,c=q['a'],q['k']
            ra=[] if zero(a) or a in supplies else resistors(a)
            rc=[] if zero(c) or c in supplies else resistors(c)
            if ra or rc:see('led_resistor','LED 一侧连接电阻 '+refs([r for r,_ in ra+rc])+'，请核对是否串联限流。')
            if a in digital or c in digital or any(v in digital for _,v in ra+rc) or any(
                t['kind'] in ('Q','PNP','M','PMOS') for n in (a,c) if n not in supplies and not zero(n) for t in index[n]):
                role='indicator';see('logic_control','与数字端口或开关器件相连，亮灭取决于控制状态。')
            elif (zero(c) and any(v in supplies for _,v in ra)) or (a in supplies and any(zero(v) for _,v in rc)):
                role='power_led';see('led_across_supply','经电阻跨接电源与参考端，可能指示上电。')
            else:see('led_control_unknown','未确定常亮、状态指示或其他用途。')
        elif k in ('M','PMOS'):
            s,d,gate=q['s'],q['d'],q['gate']
            twin=[r for r in index[s] if r['id']!=row['id'] and r['kind']==k and r['ports'].get('s')==s
                  and r['ports'].get('gate')==gate and r['ports'].get('d')!=d]
            if twin and not zero(s) and s not in supplies:
                role='isolate';see('back_to_back','与 '+refs(twin)+' 共源、共栅且漏极分开，可能用于隔离。')
            elif zero(s) and k=='M':
                role='low_side';see('low_switch','源极接参考端，漏极接外部支路。')
            elif k=='PMOS' and s in supplies:
                role='high_side';see('high_switch','源极接供电，漏极连接下游支路。')
            if gate in digital:see('gpio_gate','栅极直接连接数字端口。')
        elif k in ('OP','COMP'):
            plus,minus,out=(q.get(x) for x in ('plus','minus','out'))
            if plus and minus and out and plus!=minus:
                neg=[r for r,v in resistors(minus) if v==out]
                pos=[r for r,v in resistors(plus) if v==out]
                if minus==out:see('direct_negative_feedback','输出直接回接反相端。')
                if neg:see('resistive_negative_feedback','输出经 '+refs(neg)+' 回到反相端。')
                if pos:see('resistive_positive_feedback','输出经 '+refs(pos)+' 回到同相端。')
                if k=='COMP':
                    role='hysteresis' if pos else 'comparator';see('comparator_device','已识别为比较器。')
                elif not pos and plus!=out:
                    if minus==out:role='buffer'
                    elif neg:role='feedback'
            elif plus and plus==minus:see('inputs_tied','两输入同网，不能推断有效比较输出。')
        if not observations:see('not_enough','连接线索不足，保留待确认。')
        choices={v:LABELS[v] for v in (*KINDS[k],'unknown')}
        expected={v:EXPECT.get(v,{}) for v in choices}
        if k in ('M','PMOS'):expected['switch']=EXPECT['low_side']
        if k=='OP':expected['comparator']={'low':'输出低','high':'输出高'}
        proposals.append(dict(id=row['id'],ref=row['ref'],kind=k,group=row['group_name'],suggested=role,
             label=LABELS[role],evidence=observations,facts=facts,choices=choices,expected=expected))
    return proposals


def advice(g,req):
    from .static_plan import plan
    from astra_reader import choose
    d=plan(g)
    if req.get('revision')!=d['revision'] or req.get('ai') is not True:raise ValueError('请确认当前图纸和 AI 请求。')
    item=next((r for r in d['purposes'] if r['id']==req.get('id')),None)
    if not item:raise ValueError('该实例没有用途候选。')
    # Only fixed vocabulary leaves the app, never annotations, designators, wire names or values.
    prompt='判断器件在电路中的用途，不能推断具体工作状态。仅按连接线索选择，证据不足选择用途待确认。器件类型 '+item['kind']+'，连接特征 '+', '.join(item['facts'])
    result=choose(prompt,list(item['choices'].values()))
    role=next((key for key,title in item['choices'].items() if title==result['selected']),'unknown')
    return dict(id=item['id'],role=role,label=LABELS[role],receipt=result['codex'],revision=d['revision'])


def settings(data,req):
    edits=req.get('purposes',{})
    known={r['id']:r for r in data['purposes']}
    if not isinstance(edits,dict) or edits.keys()-known.keys():raise ValueError('用途设置中的实例已失效。')
    for pid,item in known.items():
        patch=edits.get(pid,{})
        if not isinstance(patch,dict) or patch.keys()-{'role','expect'}:raise ValueError('未知用途字段。')
        role=patch.get('role','auto')
        expected=patch.get('expect','auto')
        if not isinstance(role,str) or role!='auto' and role not in item['choices']:raise ValueError('用途与器件类型不匹配。')
        selected=item['suggested'] if role=='auto' else role
        if not isinstance(expected,str) or expected!='auto' and expected not in item['expected'][selected]:
            raise ValueError('预期状态与器件用途不匹配。')
        item.update(role=selected,title=LABELS[selected],source='user' if role!='auto' else 'inferred',
                    expect=expected,goal=item['expected'][selected].get(expected,'未指定'))
    return known


STATES={'active':'放大区','sat':'饱和区','off':'截止','forward':'正向导通','reverse':'反向击穿','low':'下拉','uncertain':'临界未定'}


def linear_check(row,rows,volts,active):
    """Check an unambiguous DC feedback pair using V+ and the other input, never V-."""
    q=row['ports']
    summing=q['minus'];out=q['out']
    if summing==out:return None
    legs=[]
    for other in rows.values():
        if other['id']==row['id'] or summing not in other['nets']:continue
        if other['kind'] in ('open','C'):continue
        if other['kind']!='R' or len(set(other['nets']))!=2:return None
        node=next(n for n in other['nets'] if n!=summing)
        if node not in volts:return None
        legs.append((node,other))
    feedback=[x for n,x in legs if n==out]
    inputs=[(n,x) for n,x in legs if n!=out]
    if len(feedback)!=1 or len(inputs)!=1:return None
    net,r_in=inputs[0];r_fb=feedback[0]
    plus=volts[q['plus']];vin=volts[net]
    ratio=r_fb['value']/r_in['value']
    target=plus+ratio*(plus-vin)
    result=dict(ideal_V=target,delta_V=volts[out]-target,tolerance_V=max(.001,abs(target)*.01),
                input_V=vin,reference_V=plus,feedback_ohm=r_fb['value'],input_ohm=r_in['value'],
                formula=f"Vout = V+ + ({r_fb['ref']}/{r_in['ref']}) × (V+ − Vin)")
    # Only collapse a single direct unity follower with a solved input. No inference from a designator.
    drivers=[x for x in rows.values() if x['id'] in active and x['kind']=='OP' and x['ports'].get('out')==net]
    if len(drivers)==1 and drivers[0]['ports'].get('minus')==net:
        pin=drivers[0]['ports'].get('plus')
        if pin in volts and pin!=net:
            full=plus+ratio*(plus-volts[pin])
            result.update(follower_input_V=volts[pin],chain_ideal_V=full,chain_delta_V=volts[out]-full)
    return result


def evaluate(plans,rows,used,volts,flows,states,alerts):
    active={r['id'] for r in used}
    readings=defaultdict(list)
    for f in flows:readings[f['id']].append(f)
    result=[]
    for pid,item in plans.items():
        r=rows[pid];q=r['ports'];p=r['params'];k=item['kind']
        purpose=item['role'];goal=item['expect'];state=states.get(pid)
        fixed=item['source']=='user' or goal!='auto'
        check=dict(item,status='unknown',actual=STATES.get(state,'未求得'),reason='',values={})
        result.append(check)
        def verdict(status,reason,fix='',level=None):
            if status=='mismatch' and not fixed and level is None:status='review'
            check.update(status=status,reason=reason,fix=fix)
            if status in ('review','mismatch') or level:
                alerts.append(dict(id=pid,ref=r['ref'],severity=level or ('high' if status=='mismatch' else 'review'),
                                   reason=reason,fix=fix,code='purpose_'+status))
        if k in ('M','PMOS') and r['kind']==k and p['state']=='off':
            check['actual']='场景指定关断'
            if goal=='on':verdict('mismatch','要求导通，但场景指定关断。','核对场景选择和驱动极性。')
            else:verdict('observed','关断是场景假设。没有根据栅压独立验证通断。')
            continue
        if pid not in active or k!=r['kind']:
            verdict('unknown','器件未参与此工作点，无法核对用途。','请核对供电、开关、装配和模型。')
            continue
        if k in ('Q','PNP'):
            currents={x['label']:abs(x['mA']) for x in readings[pid]}
            ce=volts[q['c']]-volts[q['e']]
            check['values']=dict(IB_mA=currents.get('IB'),IC_mA=currents.get('IC'),VCE_V=ce,beta=p['beta'])
            if purpose in ('amplifier','emitter_follower'):
                if state=='active':
                    verdict('consistent' if fixed else 'observed','静态偏置在放大区。增益、线性范围及交流摆幅仍需另测。')
                else:verdict('mismatch','预期线性工作，当前处于'+check['actual']+f'，VCE 为 {ce:.5g} V。','检查基极偏置、集电极负载、供电余量和发射极电阻。')
            elif purpose=='switch':
                if goal=='auto' and state=='active':verdict('review','开关候选处于放大区，尚未指定开关指令。','核对基极驱动、负载与控制状态。')
                elif goal=='auto':verdict('observed','开关指令未指定，只记录当前工作区。')
                elif state==('sat' if goal=='on' else 'off'):verdict('consistent','当前工作区与指定开关状态一致。')
                else:verdict('mismatch','要求'+check['goal']+'，当前为'+check['actual']+'。','核对基极电流、负载和驱动极性。')
            else:verdict('unknown','仅凭当前工作点不能区分放大器与开关，请指定用途。')
        elif k=='ZENER':
            iz=-readings[pid][0]['mA'];v=volts[q['k']]-volts[q['a']]
            minimum=p.get('minimum_mA')
            check['values']=dict(VKA_V=v,IZ_mA=iz,VZ_V=p['vz'],minimum_mA=minimum)
            current='近零' if abs(iz)<1e-8 else f'{iz:.5g} mA'
            measured=f'阴极对阳极 {v:.5g} V，反向电流 {current}。'
            if purpose=='clamp' and (fixed or minimum is None):
                if goal=='conduct' and state!='reverse':verdict('mismatch','要求反向钳位，当前未击穿。'+measured,'核对输入、极性、钳位电压及串联压降。')
                elif goal=='standby' and state!='off':verdict('mismatch','预期保护待机，当前为'+check['actual']+'。'+measured,'检查端电压、极性和阈值。')
                elif state=='forward':verdict('review','当前为正向导通。'+measured,'检查是否预期负向保护。')
                elif state=='off':verdict('consistent' if goal=='standby' else 'observed','保护管未击穿，可处于待机。'+measured+'未验证浪涌保护能力。')
                else:verdict('consistent' if goal=='conduct' else 'observed','已进入反向钳位。'+measured+'仍需核对功率和脉冲额定。')
            elif purpose=='regulate' or minimum is not None:
                if state!='reverse' or minimum is not None and iz<minimum-1e-9:
                    why='未进入反向稳压区。' if state!='reverse' else f'低于指定最低稳压电流 {minimum:g} mA。'
                    verdict('mismatch',why+measured,'核对供电余量、限流电阻和负载分流。','high' if minimum is not None else None)
                elif minimum is None:verdict('unknown','已反向击穿，但缺少最低稳压电流。'+measured,'请核对器件曲线或设计要求。','unknown')
                else:verdict('consistent','达到指定稳压电流条件。'+measured+'未验证精度与温漂。')
            else:verdict('unknown','请区分持续稳压和保护待机。'+measured,'提供用途及对应工作条件。','unknown')
        elif k=='LED':
            i=readings[pid][0]['mA'];v=volts[q['a']]-volts[q['k']]
            check['values']=dict(VAK_V=v,IF_mA=i)
            lit=state=='forward' and i>1e-8
            check['actual']='正向导通' if lit else '未导通'
            if goal=='auto' and purpose=='power_led' and not lit and item['source']=='user':
                verdict('review','电源指示候选当前未导通。','确认对应电源是否预期上电，并核对极性和限流电阻。')
            elif goal=='auto':verdict('observed',f'正向电流 {i if abs(i)>1e-8 else 0:.5g} mA。未指定亮灭要求，亮度未建模。')
            elif lit==(goal=='on'):verdict('consistent','导通状态与设定一致，未评估亮度。')
            else:verdict('mismatch','要求'+check['goal']+'，目前'+check['actual']+f'，阳极对阴极 {v:.5g} V。','核对方向、控制输出及限流电阻。')
        elif k in ('M','PMOS'):
            check['actual']='场景指定导通' if p['state']=='on' else '场景指定关断'
            check['values']=dict(VGS_V=volts[q['gate']]-volts[q['s']] if q['gate'] in volts else None)
            if goal!='auto' and goal!=p['state']:verdict('mismatch','预期与场景指定的 MOS 通断状态冲突。','核对场景选择及驱动方向。')
            else:verdict('observed','通断由场景设定，不能独立证明栅压足够或隔离有效。')
        elif k in ('OP','COMP'):
            out=volts.get(q['out'])
            plus=volts.get(q['plus']);minus=volts.get(q['minus'])
            check['values']=dict(output_V=out,plus_V=plus,minus_V=minus)
            if k=='COMP':
                if state=='off':check['actual']='开集电极释放'
                if state=='uncertain' or out is None:verdict('unknown','输入处在临界点或输出浮空，无法确认电平。')
                elif goal=='auto':verdict('observed','仅记录比较状态，无法由单点证明滞回宽度。')
                elif state==('low' if goal=='low' else 'off'):verdict('consistent','输出开关状态与指定要求一致。')
                else:verdict('mismatch','比较器输出与指定状态不符。','核对正负端、阈值和外部上拉。')
            elif out is not None and plus is not None and minus is not None:
                low=volts[q['return']]+p['headroom'];high=volts[q['supply']]-p['headroom']
                check['actual']=f'输出 {out:.5g} V'
                if purpose in ('feedback','buffer') and (out<=low+1e-6 or out>=high-1e-6):
                    verdict('mismatch','预期线性工作，输出达到模型摆幅限制。','核对反馈方向、共模范围与电源余量。')
                elif purpose=='buffer' and abs(out-plus)>max(.001,abs(plus)*.01):
                    verdict('mismatch','跟随器输出与同相输入偏差超过本次检查阈值。','核对负反馈与负载，检查阈值为 1 mV 或输入幅值的 1% 中的较大值。')
                elif purpose=='buffer':
                    check['values'].update(ideal_V=plus,delta_V=out-plus,tolerance_V=max(.001,abs(plus)*.01))
                    verdict('consistent' if fixed else 'observed',f'输出与同相输入相差 {(out-plus)*1000:.5g} mV，符合本次跟随误差阈值。仅核对直流。')
                elif purpose=='feedback':
                    test=linear_check(r,rows,volts,active)
                    if not test:
                        verdict('observed','反馈节点的支路不满足两电阻公式，保留工作点，不推断增益。')
                    else:
                        check['values'].update(test)
                        reason=f"按本级实际输入计算 {test['ideal_V']:.7g} V，本级偏差 {test['delta_V']*1000:.5g} mV。"
                        if 'chain_delta_V' in test:
                            reason+=f"若前级理想跟随，两级参考值 {test['chain_ideal_V']:.7g} V，两级偏差 {test['chain_delta_V']*1000:.5g} mV。"
                        if abs(test['delta_V'])>test['tolerance_V']:
                            verdict('mismatch',reason+'超出本次检查阈值。','核对反馈网络、开环增益和输出范围。')
                        else:verdict('consistent' if fixed else 'observed',reason+'仅核对所选直流工作点。')
                elif purpose=='comparator' and goal!='auto':
                    if abs(plus-minus)<1e-8:verdict('unknown','输入差接近零，状态不确定。')
                    elif (goal=='high' and out>=high-1e-6) or (goal=='low' and out<=low+1e-6):verdict('consistent','输出到达指定电源轨一侧。')
                    else:verdict('mismatch','输出未达到指定的高低状态。','请核对差分输入与输出限幅。')
                else:verdict('observed','仅记录当前直流输出，未验证交流增益或稳定性。')
    return result
