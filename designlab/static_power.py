"""DC boundary accounting and explicit GPIO drivers. Never infer firmware state."""
from collections import defaultdict
import math
import re
from .inventory import norm,digest,identity
from .operating_limits import profile

MODES={'high':'推挽高','low':'推挽低','z':'高阻输入','od_low':'开漏拉低','release':'开漏释放'}


def dissipation(kind, spec):
    """Loss in W. Caller must specify all applicable losses in the same operating state."""
    from .scenario_timeline import number
    def value(key, maximum=None):
        return number(spec.get(key), key, 0, maximum)
    current = value('current_A')
    if kind == 'ldo':
        vin = value('vin_V')
        power = (vin-value('vout_V', vin))*current + vin*value('iq_A')
    elif kind == 'buck':
        eta = number(spec.get('efficiency'), 'efficiency', high=1, positive=True)
        power = value('vout_V')*current*(1/eta-1)
    elif kind == 'mos':
        power = current**2*value('on_ohm')*value('duty', 1)+value('switching_W')
    elif kind == 'resistor':
        power = current**2*value('ohm')
    elif kind == 'led':
        power = value('forward_V')*current-value('optical_W')
    elif kind == 'chip':
        power = value('voltage_V')*current
    else:
        raise ValueError('未知的热功率类型')
    return number(power, '热功率', 0)


def static_dissipation(graph, scenario, part):
    """Take only an explicit, solved element, never the upstream total of a rail."""
    from .static_dc import run
    result = run(graph, scenario)
    if not result.get('solved') or part not in result['included']:
        raise ValueError('器件不在已求解的直流工作点中')
    for row in result['loads']:
        if row['id'] == part:
            return dissipation('chip', dict(voltage_V=row['volts'], current_A=row['mA']/1000))
    for row in result['power_tree']['stages']:
        if row['id'] == part and row['loss_mW'] is not None:
            return num(row['loss_mW'], 0, 1e9)/1000
    component = next(x for x in result['applied'] if x['id']==part)
    if component['kind'] == 'R':
        flows = [f for f in result['flows'] if f['id']==part]
        if len(flows) == 1 and flows[0]['mW'] >= 0:
            return flows[0]['mW']/1000
    raise ValueError('直流记录未给出可用的器件损耗，请显式指定工作模式和热功率')


def gpio_pins(g,items):
    pins=[]
    for p,r in zip(g['parts'],items):
        roles=[norm(v) for v in p.get('pin_roles',[])]
        # Some development boards expose labelled port banks instead of an MCU symbol.
        port_bank=sum(bool(re.fullmatch(r'P?[A-K]\d{1,2}',v)) for v in roles)>=6
        # The numbered Pxx bank on this module is only a user-selectable hint.
        # Never carry a supply across a second symbol just because its ref matches.
        numbered = False
        if r['mpn']=='LC-OPEN-BK7258-MOD':
            ident=identity(p)
            pinmap=dict(ident['pins'])
            numbered=(ident['sku']=='C55863540' and pinmap.get('1')=='GND' and pinmap.get('2')=='3V3'
                      and len(pinmap)==len(roles)==len(p['nets']) and not p.get('pending_roles')
                      and not (p.get('review') or {}).get('replacement'))
            if numbered:
                from .current_models import pins_confirmed
                numbered=pins_confirmed(p,('1','2'),check_names=True)
                port_bank=port_bank or numbered
        if r['kind']!='MCU' and not port_bank:continue
        def nets(labels):
            return {n for role,n in zip(roles,p['nets']) if role in labels}
        io=nets({'IOVDD','VDDIO','VCCIO'}) or nets({'VDD33','VDD3P3_CPU','VDD3P3','3V3','VDD','VP','VCC'})
        ground=nets({'GND','VSS','VN','DGND'})
        supply=next(iter(io)) if len(io)==1 else None
        ret=next(iter(ground)) if len(ground)==1 else None
        for j,(role,net) in enumerate(zip(roles,p['nets'])):
            m=re.fullmatch(r'(?:GPIO|IO)(\d{1,2})(?:[_/].*)?',role)
            if numbered and re.fullmatch(r'P\d{1,2}',role):
                if not pins_confirmed(p,[ident['pins'][j][0]],check_names=True):continue
            elif not m and not re.fullmatch(r'P?[A-K]\d{1,2}(?:[/_].*)?',role):continue
            if net in io|ground or not net:continue
            input_only=bool(m and re.match(r'^ESP32(?:-?WROOM|-?WROVER|$)',r['mpn']) and 34<=int(m[1])<=39)
            no=(p.get('pin_numbers') or [])[j] if j<len(p.get('pin_numbers') or []) else str(j+1)
            pins.append(dict(key=digest([p['id'],j,role,net])[:20],id=p['id'],ref=p['ref'],role=role,number=no,
                       net=net,supply=supply,ground=ret,input_only=input_only,board_hint=port_bank and r['kind']!='MCU'))
    return pins


def boundary_plan(g,items):
    stages=[]
    for r in items:
        if r['kind'] not in ('LDO','ADJ','BUCK'):continue
        q=r['ports']
        stages.append(dict(id=r['id'],ref=r['ref'],kind=r['kind'],module=r['group_name'],supply=q.get('supply'),
                           out=q.get('out'),ground=q.get('return'),enable=q.get('enable'),target=r['params'].get('target'),
                           limit_mA=r['params'].get('limit_mA'),source=r['source']))
    return dict(stages=stages,gpio_pins=gpio_pins(g,items),gpio_modes=MODES)


def num(value,lo,hi):
    if type(value) not in (int,float) or not lo<=value<=hi or not math.isfinite(value):
        raise ValueError(f'电阻或电流上限应在 {lo:g} 至 {hi:g} 之间。')
    return float(value)


def drivers(plan,rows,scenario,drives,ground):
    settings=scenario.get('gpio',{})
    by={x['key']:x for x in plan['gpio_pins']}
    if not isinstance(settings,dict) or len(settings)>128 or settings.keys()-by.keys():
        raise ValueError('GPIO 选择已失效或超过 128 脚，请重新核对。')
    selected=[];nets=defaultdict(list)
    signals={s['net'] for s in scenario['sources'] if s.get('role')=='signal'}
    for key,values in settings.items():
        pin=by[key];r=rows[pin['id']]
        if not isinstance(values,dict) or values.keys()-{'mode','ohm','limit_mA'}:
            raise ValueError('GPIO 设置字段无效。')
        mode=values.get('mode')
        if not isinstance(mode,str) or mode not in MODES or r['kind']=='open':raise ValueError('请核对 GPIO 模式和器件装配状态。')
        active=mode not in ('z','release')
        if pin['input_only'] and mode!='z':raise ValueError(pin['role']+' 为仅输入引脚。')
        if active:
            if pin['supply'] not in drives or pin['supply'] in signals or pin['ground']!=ground or drives[pin['supply']]<=0:
                raise ValueError(pin['ref']+' 的 GPIO 需显式选择正向 I/O 电源和对应参考地。')
            if pin['net'] in drives or pin['net']==ground:
                raise ValueError(pin['role']+' 与所选电源、地或外部驱动冲突。')
            nets[pin['net']].append(mode)
        limit=values.get('limit_mA')
        selected.append(dict(pin,mode=mode,active=active,ohm=num(values.get('ohm',10),.001,1e6),
                      limit_mA=num(limit,.000001,1e6) if limit is not None else None))
    for net,modes in nets.items():
        if len(modes)>1 and set(modes)!={'od_low'}:
            raise ValueError(net+' 有多个 GPIO 主动驱动，请核对推挽冲突或改为开漏。')
    return selected


def gpio_results(selected,flows,volts,alerts):
    measured={f['label']:f for f in flows if f['label'].startswith('GPIO:')}
    result=[]
    for pin in selected:
        v=volts.get(pin['net'])
        f=measured.get('GPIO:'+pin['key'])
        i=f['mA'] if f else 0.
        limit=pin['limit_mA']
        def warn(why,severity):
            alerts.append(dict(id=pin['id'],ref=pin['ref'],severity=severity,reason=pin['role']+' · '+why))
        if v is not None and pin['supply'] in volts and (v<-.01 or v>volts[pin['supply']]+.01):
            warn('节点电压超出当前 I/O 电源轨，请核对是否允许该电平及是否存在反灌。','review')
        if v is None:warn('高阻或释放后未获得节点电压，请检查上拉和外部驱动。','unknown')
        if f:
            f['label']=pin['role']+' · '+MODES[pin['mode']]
            if i< -1e-6:warn('电流方向与当前驱动相反，可能存在外部反灌。','high')
            if limit is None:warn('未指定该脚允许电流，无法确认驱动能力。','unknown')
            elif abs(i)>limit+1e-6:warn(f'引脚电流 {abs(i):.5g} mA 超过设置的 {limit:g} mA。','high')
            if pin['mode']=='high' and v<volts[pin['supply']]*.5 or pin['mode']!='high' and v>volts[pin['supply']]*.5:
                warn('输出未达到预期电平一侧，请检查负载及实际逻辑门限。','review')
        result.append(dict(pin,volts=v,mA=i,state=MODES[pin['mode']],loss_mW=f['mW'] if f else 0.))
    return result


def check_cycles(rows,owners):
    upstream={n:rows[pid]['ports'].get('supply') for pid,n in owners.items()}
    for net in upstream:
        seen=set()
        while net in upstream:
            if net in seen:raise ValueError('稳压器供电形成闭环，请核对电源方向和边界源。')
            seen.add(net);net=upstream[net]


def budget(rows,raw,scenario,owners,rails,volts,flows,missing,extra,alerts,ground):
    """Count each independent input once. Never add currents on unlike supply rails."""
    by={r['net']:r for r in rails}
    owner={n:pid for pid,n in owners.items()}
    sources={s['net']:s for s in scenario['sources']}
    # Follow actual DC paths, stopping at returns and other ideal sources.
    links=defaultdict(set)
    for f in flows:
        a,b=f['a'],f['b']
        if ground in (a,b) or f['label'] in ('关断','工作负载','上游回算'):continue
        if rows[f['id']]['kind'] not in ('L','R','SW','M','PMOS','D','LED','ZENER','D_ARRAY'):continue
        links[a].add(b);links[b].add(a)
    reaches=defaultdict(set)
    for n in by:
        queue=[n];seen={n}
        while queue:
            u=queue.pop();reaches[u].add(n)
            for adj in links[u]:
                if adj not in by and adj not in seen:seen.add(adj);queue.append(adj)
    gaps=defaultdict(set)
    for item in missing:
        r=rows[item['id']]
        terminals=[r['ports']['supply']] if r['ports'].get('supply') in reaches else r['nets']
        for terminal in terminals:
            for rail in reaches[terminal]:gaps[rail].add(item['id'])
    stages=[];parents={};unresolved=[];roots=[];signals=[]
    for n,r in by.items():
        pid=owner.get(n);src=sources[n];supply=None;parent=None;up=None;loss=None
        role=src.get('role','power')
        if role not in ('power','signal') or pid and role!='power':raise ValueError('请核对电源或信号边界的用途。')
        given=src.get('limit_mA')
        limit=num(given,1e-6,1e7) if given is not None else None
        reason=[];ref='外部信号' if role=='signal' else '外部供电'
        if pid:
            row=rows[pid];ref=row['ref'];supply=row['ports'].get('supply')
            p=row['params'];spec=profile(raw[pid])
            caps=[v for v in (limit,p.get('limit_mA'),spec.get('max_load_A',0)*1000 or None) if v is not None]
            limit=min(caps) if caps else None
            if len(reaches[supply])==1:parent=next(iter(reaches[supply]))
            if parent==n:raise ValueError(ref+' 输出经外围回到自身输入，不能按独立稳压级回算。')
            if parent:parents[n]=parent
            if not parent or sources[parent].get('role')=='signal':
                unresolved.append(n);reason.append('上游未接入、供电来源不唯一或为信号')
            if pid in extra and parent and supply in volts:
                up=1000*extra[pid]
                if volts[supply]>=volts[n] and r['mA']>=0:
                    loss=volts[supply]*up-r['mW']
            elif abs(r['mA'])>1e-6:
                unresolved.append(n);reason.append('未回算输入电流')
            if spec.get('max_load_A'):reason.append('手册电流有指定输入和温度条件，不能单凭上限判断通过')
        elif role=='signal':signals.append(n)
        else:roots.append(n)
        if limit is None and role=='power':reason.append('缺少电流上限')
        margin=None if limit is None else limit-abs(r['mA'])
        if r['mW']< -1e-6 and role=='power':reason.append('存在反灌，余量不适用');margin=None
        if role=='signal' and r['mW']< -1e-6:reason.append('信号端吸收功率，按电流幅值核对限值')
        if margin is not None and margin < -1e-6:
            alerts.append(dict(ref=ref+' '+n,id=pid,severity='high',reason=f'已计入需求超过电流上限 {-margin:.5g} mA。'))
        stages.append(dict(net=n,id=pid,ref=ref,role=role,parent=parent,input=supply,input_V=volts.get(supply),
            input_mA=up,loss_mW=loss,volts=r['volts'],mA=r['mA'],mW=r['mW'],limit_mA=limit,
            margin_mA=margin,notes=reason,open_V=r['open_V'],series_ohm=r['series_ohm'],
            series_mW=r['series_mW'],source_mW=r['source_mW']))
    for s in stages:
        path=[];net=s['net']
        while net:
            if net in path:raise ValueError('上游供电路径出现闭环，不能汇总。')
            path.append(net);net=parents.get(net)
        s['path']=path[::-1]
        for n in path[1:]:gaps[n].update(gaps[s['net']])
    for s in stages:
        s['missing_ids']=sorted(gaps[s['net']])
        if s['missing_ids']:s['notes'].append('存在未计入支路，所列余量仅按已计负载计算')
    stages.sort(key=lambda s:s['path'])
    return dict(stages=stages,roots=roots,signals=signals,unresolved=sorted(set(unresolved)),
                input_mW=sum(by[n]['mW'] for n in roots) if roots else None,
                signal_mW=sum(by[n]['mW'] for n in signals),
                scope='只合计外部电源的有符号功率。级间电流已回算时不重复累加。信号、未找到上游的理想输出和未建模支路另列。')
