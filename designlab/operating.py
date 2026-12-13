"""Read-only region diagnostics. Never change input decks, model values, citations or review status."""
import math

from .operating_limits import FIELDS,load_drop,profile,semantics,validate

ORDER={'critical':0,'high':1,'review':2,'unknown':3,'info':4}
LDO={'LDO','LDO_EN'}
ZENER={'ZENER','ZD'}
SUPPLY=('VIN','IN','VS','VCC+','VDD','VCC','VP')
GROUND=('GND','VCC-','VSS','VN')


def identify(part,limits=None):
    kind,params,roles=semantics(part)
    override=validate({} if limits is None else limits)
    trusted=profile(part)
    other=validate(part.get('operating_limits') or {})
    supplied=validate({**other,**override})
    # An externally specified requirement can tighten the manufacturer's conditions, never relax them.
    bounds=dict(trusted)
    for k,v in supplied.items():
        if k not in bounds:
            bounds[k]=v
        elif k in ('supply_min_V','vz_min_V','iz_min_A','output_min_V','enable_high_V'):
            bounds[k]=max(bounds[k],v)
        elif k in ('supply_max_V','absolute_max_V','vz_max_V','iz_max_A','power_W','output_max_V','enable_low_V','max_load_A'):
            bounds[k]=min(bounds[k],v)
    validate({k:v for k,v in bounds.items() if k in FIELDS})
    if (kind not in LDO|ZENER|{'BUCK6','BUCK','OP','COMP','CHARGE5','SHUNT11','MONITOR10'} and
            not trusted and not (set(supplied)&FIELDS) and not (part.get('ratings') or {}).get('supply_V')):
        return None
    if kind in ('OP','COMP'):
        power=('VCC+','VP','VDD','VCC','VS')
    elif kind in ('LDO','LDO_EN','BUCK','BUCK6'):
        power=('VIN','IN','VCC','VP')
    else:
        power=SUPPLY
    def index(options):
        for r in options:
            if roles.count(r)==1:
                return roles.index(r)
        return None
    pos=index(('K','C','CATHODE','-')) if kind in ZENER else index(power)
    neg=index(('A','ANODE','+')) if kind in ZENER else index(GROUND)
    pins=dict(positive=pos,negative=neg,output=index(('VOUT','OUT')),enable=index(('EN','CE','ENABLE','ENA')),bus=index(('VBUS',)))
    def mapped(i):
        return part['nets'][i] if i is not None and 0<=i<len(part['nets']) else None
    nets={k:mapped(i) for k,i in pins.items()}
    if kind in LDO:
        from chip_models import LIB
        from .inventory import identity,family_name
        family=LIB.get(family_name(identity(part)['mpn']),{}) if not (part.get('review') or {}).get('replacement') else {}
        if family.get('kind')=='ldo':
            params.setdefault('target',family['target_V'])
            params.setdefault('drop',family['drop_V'])
    absolute=(part.get('ratings') or {}).get('supply_V')
    if type(absolute) in (int,float) and math.isfinite(absolute) and absolute>0:
        bounds['absolute_max_V']=min(absolute,bounds.get('absolute_max_V',absolute))
    return dict(part=part.get('id'),ref=part['ref'],kind=kind,params=params,pins=pins,nets=nets,limits=bounds,
                provided=supplied,mode=supplied.get('mode','auto'),source=trusted.get('url',''),
                basis=trusted.get('basis','') or ('用户提供的工况要求' if supplied else '原图额定值' if absolute else '模型参数，仅作趋势检查'))


def fmt(x):
    return f'{x:.5g}'


def identify_all(part,limits=None):
    """Expand multiple rated supply pairs without silently sharing ground or enable pins."""
    spec=identify(part,limits)
    if not spec:return []
    domains=spec['limits'].get('domains')
    if not domains:return [spec]
    roles=semantics(part)[2]
    result=[]
    for pos,neg,minimum in domains:
        pins=dict.fromkeys(spec['pins'])
        for key,role in [('positive',pos),('negative',neg)]:
            if roles.count(role)==1 and roles.index(role)<len(part['nets']):
                pins[key]=roles.index(role)
        nets={k:part['nets'][i] if i is not None else None for k,i in pins.items()}
        bound=dict(spec['limits'],supply_min_V=max(minimum,spec['limits'].get('supply_min_V',0)))
        validate({k:v for k,v in bound.items() if k in FIELDS})
        result.append(dict(spec,pins=pins,nets=nets,limits=bound,domain=pos+' 对 '+neg))
    return result


def evaluate(spec,axis,signals,*,axis_unit='s',scope='仿真波形',estimated=False):
    """Signals contain terminal-to-terminal volts and current into K or out of OUT, all in SI units."""
    if not spec:return []
    kind=spec['kind'];p=spec['params'];lim=spec['limits'];mode=spec['mode']
    common=dict(refs=[spec['ref']],part=spec['part'],kind=kind,scope=scope,axis_unit=axis_unit,estimated=estimated,
                source=spec['source'],basis=spec['basis'],terminals=spec['nets'])
    if spec['provided']:
        common['user_conditions']=spec['provided']
    def unknown(code,text,fix):
        return dict(common,code=code,severity='unknown',reason=text,fix=fix)
    if not axis or not all(math.isfinite(x) for x in axis) or any(y<x for x,y in zip(axis,axis[1:])) or any(
        len(v)!=len(axis) or not all(math.isfinite(t) for t in v) for v in signals.values()):
        return [unknown('invalid_samples','工况采样不完整或时间轴异常。','请先复核求解终点和原始采样。')]
    # Functional windows may be empty. Still inspect absolute ratings over the entire capture.
    rows={}
    def event(code,level,i,message,fix,value=None,limit=None,unit='V',score=0):
        if estimated and level in ('critical','high'):
            level='review'
        if code not in rows:
            rows[code]=dict(common,code=code,severity=level,fix=fix,count=0,windows=[],last=-2,worst=-math.inf)
        e=rows[code]
        if ORDER[level]<ORDER[e['severity']]:
            e['severity']=level
        if i!=e['last']+1:
            e['windows'].append([axis[i],axis[i]])
        else:
            e['windows'][-1][1]=axis[i]
        e['last']=i;e['count']+=1
        if score>e['worst']:
            e.update(worst=score,reason=message,measurement=dict(value=value,limit=limit,unit=unit,at=axis[i],
                samples={k:v[i] for k,v in signals.items()}))
    matched=0
    for i,x in enumerate(axis):
        active=axis_unit!='s' or lim.get('start_s',-math.inf)<=x<=lim.get('end_s',math.inf)
        if active:matched+=1
        v=signals.get('voltage')
        if v is None:
            continue
        v=v[i]
        current=signals['current'][i] if 'current' in signals else None
        label='按网络标称值估计，' if estimated else ''
        def warn(code,level,reason,fix,val=None,limit=None,unit='V',score=0):
            event(code,level,i,label+reason,fix,val,limit,unit,score)
        if kind in ZENER:
            low=lim.get('vz_min_V');high=lim.get('vz_max_V')
            nominal=p.get('bv')
            test=lim.get('iz_test_A') or p.get('ibv')
            if spec.get('source') and lim.get('iz_test_A') and (current is None or not math.isclose(current,test,rel_tol=.001)):
                # Tested VZ limits of the same part only apply at the specified current.
                low=spec['provided'].get('vz_min_V')
                high=spec['provided'].get('vz_max_V')
            threshold=low or nominal
            minimum=lim.get('iz_min_A')
            protection=mode in ('clamp','off')
            if current is not None:
                power=v*current
                if lim.get('power_W') and power>lim['power_W']:
                    warn('zener_power','critical',f'稳压管瞬时耗散 {fmt(power)} W，超过给定功率 {fmt(lim["power_W"])} W。',
                         '核对脉冲宽度、热降额和限流电阻。',power,lim['power_W'],'W',power)
                if lim.get('iz_max_A') and current>lim['iz_max_A']:
                    warn('zener_overcurrent','critical',f'反向电流 {fmt(current*1000)} mA 超过上限 {fmt(lim["iz_max_A"]*1000)} mA。',
                         '检查输入上限、负载减小和限流电阻。',current,lim['iz_max_A'],'A',current)
            if not active:continue
            if protection:
                if high is not None and v>high:
                    warn('clamp_excess','high',f'钳位端电压 {fmt(v)} V 高于指定保护上限 {fmt(high)} V。',
                         '核对被保护节点允许的电压和实际脉冲电流。',v,high,score=v)
                continue
            level='high' if mode=='regulate' else 'review'
            if v<-.05 and (current is None or current<0):
                warn('zener_forward',level,f'稳压管处于正向偏置，阴极减阳极为 {fmt(v)} V，未处于反向稳压状态。',
                     '若用于反向稳压，核对 A/K、供电方向和原图连接。',v,0,score=-v)
                continue
            if minimum is not None and current is not None and current<minimum-1e-12:
                warn('zener_starved',level,f'稳压管反向电流 {fmt(current*1000)} mA，低于所需 {fmt(minimum*1000)} mA。此时两端 {fmt(v)} V。',
                     '核对电源余量、串联电阻和并联负载分流。',current,minimum,'A',minimum-current)
            elif current is not None and test and current<test*(1-1e-6):
                warn('zener_below_test','review',f'反向电流 {fmt(current*1000)} mA，低于 {fmt(test*1000)} mA 参考测试点，标称稳压值尚无保证。',
                     '测试电流不能当作最低稳压电流。请核对伏安曲线或补充明确的最低工作电流。',current,test,'A',test-current)
            if threshold and v<threshold-1e-6 and (low or current is None or current<1e-8 or test and current<test):
                msg=f'阴极减阳极 {fmt(v)} V，低于'+('要求下限' if low else '模型标称值')+f' {fmt(threshold)} V。'
                if current is not None:msg+=f'此时反向电流 {fmt(current*1000)} mA。'
                warn('zener_low',level if low else 'review',msg+'若用于持续稳压，需核对是否达到稳压区。',
                     '检查电源、串联压降和负载。若只作过压保护，正常时不击穿属于预期状态。',v,threshold,score=threshold-v)
            if high and v>high+1e-6:
                warn('zener_high',level,f'稳压管两端 {fmt(v)} V，超过给定稳压上限 {fmt(high)} V。',
                     '核对动态阻抗、负载电流及该范围对应的手册工况。',v,high,score=v-high)
            continue
        absolute=lim.get('absolute_max_V')
        if absolute and v>absolute+1e-8:
            warn('absolute_supply','critical',f'供电 {fmt(v)} V 超过绝对上限 {fmt(absolute)} V。','优先核查供电网络、浪涌和电源极性。',v,absolute,score=v-absolute)
        if v<-.01:
            warn('supply_reversed','critical',f'正电源相对本器件参考脚为 {fmt(v)} V，供电可能反接。',
                 '核对正负供电引脚及参考地。',v,0,score=-v)
        if not active:continue
        lo=lim.get('supply_min_V');hi=lim.get('supply_max_V')
        en=signals['enable'][i] if 'enable' in signals else None
        if en is None and spec['pins']['enable'] is not None:
            warn('enable_unknown','unknown','使能端电平未知，无法确认是否处于有效工作状态。','提供 EN/CE 相对器件地的实际电压。')
        off=mode=='off'
        if en is not None:
            lower=lim.get('enable_low_V',p.get('threshold'));upper=lim.get('enable_high_V',p.get('threshold'))
            high_active=bool(p.get('active',1))
            if lower is None or upper is None:
                warn('enable_threshold_unknown','unknown','已取得使能电压，但缺少有效电平门限。','请核对 EN/CE 有效极性和高低电平门限。')
            else:
                if lower+1e-9<en<upper-1e-9:
                    warn('enable_gap','review',f'使能电压 {fmt(en)} V 落在 {fmt(lower)}–{fmt(upper)} V 之间，逻辑不确定。',
                        '检查使能脚上拉、下拉和控制电源。',en,upper)
                    off=True
                else:
                    disabled=(en<upper-1e-9) if high_active else (en>lower+1e-9)
                    if disabled and mode!='off':
                        warn('disabled','high' if mode in ('on','regulate') else 'info',
                             f'使能脚 {fmt(en)} V，按当前门限处于关断。','若预期工作，请检查控制信号、有效极性与门限。',en,upper)
                    if not disabled and mode=='off':
                        warn('unexpected_enable','high',f'预期关断，但使能脚 {fmt(en)} V 处于有效状态。','核对有效极性与控制顺序。',en,upper)
                    off=off or disabled
        if lo is not None and v<lo-1e-8 and mode!='off':
            warn('supply_low','review' if off else 'high',f'供电 {fmt(v)} V 低于推荐下限 {fmt(lo)} V，欠压 {fmt(lo-v)} V。',
                 '检查电源余量、线损和负载阶跃，核对欠压锁定与复位条件。',v,lo,score=lo-v)
        if hi is not None and v>hi+1e-8:
            warn('supply_high','high',f'供电 {fmt(v)} V 超过推荐上限 {fmt(hi)} V。','核对稳压输出、纹波和额定范围。',v,hi,score=v-hi)
        if 'bus' in signals and 'bus_max_V' in lim:
            bus=signals['bus'][i]
            if not lim.get('bus_min_V',0)<=bus<=lim['bus_max_V']:
                bound=lim.get('bus_min_V',0) if bus<lim.get('bus_min_V',0) else lim['bus_max_V']
                warn('bus_range','high',f'总线检测脚 {fmt(bus)} V 超出测量范围。','请分别核对 VBUS 测量端和 VS 供电端。',bus,bound,score=abs(bus-bound))
        if off:continue
        if kind in LDO:
            target=lim.get('target_V',p.get('target'))
            drop,maximum,basis=load_drop(lim,current,p)
            if target is not None and v<target-1e-8:
                warn('ldo_insufficient','high',f'输入 {fmt(v)} V 低于目标 {fmt(target)} V，线性稳压器无法维持该输出。',
                     '核对输入最低电压、前级压降及电池放电范围。',v,target,score=target-v)
            elif target is not None and drop is not None:
                margin=v-target-drop
                if margin<-1e-8:
                    warn('ldo_dropout','review' if '假设' in basis or '典型' in basis else 'high',
                         f'可用压差 {fmt(v-target)} V，参考压差 {fmt(drop)} V，余量 {fmt(margin)} V（{basis}）。',
                         '核对当前输出电流和温度对应的压差，检查输入谷值。',v-target,drop,score=-margin)
                elif maximum is not None and v<target+maximum-1e-8:
                    warn('ldo_margin','review',f'可用压差 {fmt(v-target)} V 小于手册最坏压差 {fmt(maximum)} V。',
                         '典型工况可能工作，需验证最坏情况。',v-target,maximum,score=target+maximum-v)
            if current is not None:
                cap=lim.get('max_load_A',p.get('limit'))
                if cap and current>cap+1e-9:
                    warn('load_limit','high',f'负载电流 {fmt(current*1000)} mA 超过所列限流或负载上限 {fmt(cap*1000)} mA。',
                        '核对启动电流、压差、热条件以及限流参数来源。',current,cap,'A',current-cap)
            if 'output' in signals:
                out=signals['output'][i]
                for k,compare in [('output_min_V',-1),('output_max_V',1)]:
                    if k in lim and (out-lim[k])*compare>1e-8:
                        warn(k,'high',f'输出 {fmt(out)} V 未满足指定的输出'+('下限' if compare<0 else '上限')+f' {fmt(lim[k])} V。',
                             '核对输入压差、负载、使能或反馈回路，保留原模型。',out,lim[k],score=abs(out-lim[k]))
    found=[]
    for item in rows.values():
        item.pop('last');item.pop('worst')
        windows=item['windows'];item['window_count']=len(windows)
        item['windows']=windows[:12];item['samples_total']=len(axis)
        if axis_unit=='s' and len(axis)>1 and windows[0][0]==axis[0] and windows[0][1]<axis[-1] and item['code'] in (
           'ldo_insufficient','ldo_dropout','supply_low','output_min_V') and not lim.get('start_s') and len(windows)==1:
            item['severity']='review';item['reason']='仅在起始阶段出现，需核对允许的启动时间。'+item['reason']
        found.append(item)
    if not matched:
        found.append(unknown('empty_window','工作时间窗内没有采样点。','缩小仿真步长或调整时间窗。'))
    elif 'voltage' not in signals:
        found.append(unknown('voltage_unknown','缺少供电或器件两端同一时刻的电压，无法判断实际工作状态。','补充供电节点、回流参考和原图引脚，执行直流或瞬态分析。'))
    elif kind in ZENER:
        if 'current' not in signals and (mode not in ('off','clamp') or 'power_W' in lim or 'iz_max_A' in lim):
            found.append(unknown('zener_current_unknown','没有反向支路电流，不能确认已进入稳压区。','补测流入阴极的电流，核对分流负载。'))
        elif mode not in ('off','clamp') and not lim.get('iz_min_A'):
            found.append(unknown('zener_knee_unknown','缺少最低稳压电流，不能仅凭标称稳压值或测试点判为正常。','提供器件曲线或明确的最低反向工作电流。'))
    elif kind not in ZENER and not any(k in lim for k in ('supply_min_V','supply_max_V')):
        found.append(unknown('range_unknown','缺少明确的推荐供电范围，未把绝对上限或测试电压当作正常工作范围。','核对完整型号的推荐工作条件。'))
    if kind in LDO and 'voltage' in signals and mode!='off' and ('output_min_V' in lim or 'output_max_V' in lim) and 'output' not in signals:
        found.append(unknown('output_unknown','已设置输出范围，但没有输出端相对器件地的电压。','补齐输出引脚或采集输出波形。'))
    if kind in LDO and 'voltage' in signals and mode!='off' and not ('drop_V' in lim or 'drop' in p or
                any(load_drop(lim,amp,p)[0] is not None for amp in signals.get('current',[]))):
        found.append(unknown('drop_unknown','缺少当前负载对应的压差，无法保证稳压余量。','请提供压差曲线、实际负载及温度。'))
    if spec.get('domain'):
        for item in found:
            item['domain']=spec['domain']
            item['reason']=spec['domain']+' · '+item['reason']
    return sorted(found,key=lambda f:ORDER[f['severity']])


def from_nets(spec,axis,nets,*,current=None,axis_unit='s',scope='仿真波形',estimated=False):
    signals={}
    ref=spec['nets']['negative']
    if ref in nets:
        for role,signal in [('positive','voltage'),('enable','enable'),('output','output'),('bus','bus')]:
            net=spec['nets'][role]
            if net in nets and len(nets[net])==len(nets[ref]):
                signals[signal]=[a-b for a,b in zip(nets[net],nets[ref])]
    if current is not None:
        signals['current']=current
    return evaluate(spec,axis,signals,axis_unit=axis_unit,scope=scope,estimated=estimated)


def preflight(graph,traces=None):
    from chip_sections import rail
    findings=[];checked=[];unknown=[]
    for part in graph['parts']:
        specs=identify_all(part)
        if not specs:continue
        if traces is not None:
            if not traces.get('valid',True):
                continue
            results=[x for spec in specs for x in from_nets(spec,traces.get('time',[]),traces.get('nets',{}),
                current=(traces.get('currents') or {}).get(part['id']),scope='输入波形')]
        else:
            volts={net:[rail(net)] for net in part['nets'] if net and rail(net) is not None}
            results=[x for spec in specs for x in from_nets(spec,[0],volts,axis_unit='point',estimated=True,scope='原图标称预检')]
        target=unknown if any(x['severity']=='unknown' for x in results) else checked
        target.append(part['id'])
        findings.extend(results)
    return dict(checked=checked,unknown=unknown,findings=sorted(findings,key=lambda x:ORDER[x['severity']]))


def check_loads(graph,module,rows):
    """Only the RC load node and its explicit return are observed by the regulated branch."""
    output=module['output']
    ground=module['caps'][0]['to']
    nets={output:[r[2] for r in rows],ground:[0.]*len(rows)}
    axis=[r[0] for r in rows]
    checked=[];findings=[]
    for part in graph['parts']:
        if output not in part['nets']:continue
        for spec in identify_all(part):
            if spec['nets']['positive']!=output:continue
            pair=spec.get('domain','供电')
            issues=from_nets(spec,axis,nets,scope='稳压后支路 · 负载端')
            findings.extend(issues)
            if spec['nets']['negative']==ground:
                checked.append(dict(ref=part['ref'],domain=pair,net=output,ground=ground,
                    min_V=min(nets[output]),max_V=max(nets[output]),source=spec['source'],
                    lower_V=spec['limits'].get('supply_min_V'),upper_V=spec['limits'].get('supply_max_V')))
    return checked,findings


def revise_summary(result):
    """An otherwise successful solve can still violate its use conditions."""
    checks=result.get('checks',[])
    independent=[x for x in checks if (x.get('criteria') or {}).get('independent') is True]
    failed=[x for x in checks if not x.get('passed') and not x.get('unavailable')]
    missing=[x for x in checks if x.get('unavailable')]
    comparison=[x for x in checks if x.get('reference_only')]
    return dict(status='deviation' if failed else 'incomplete' if missing else 'checked_points' if independent else
                'reference' if comparison else 'self_check' if checks else 'solver_only',checks=len(checks),independent=len(independent),
                failed=[x.get('name') for x in failed],unavailable=[x['name'] for x in missing],auto_adjusted=False,
                advice='优先核对脚序、单位、资料版本、偏置条件及模型结构。保留当前版本和失败样本。' if failed else
                  '模型或测试条件未覆盖全部手册工作点，保留待核项。' if missing else
                  '只覆盖列出的手册范围。其他负载、温度和工作区尚待验证。' if independent else
                  '没有独立精度依据。模型回代和求解完成不能证明器件工作正常。')


def check_slice(part,kind,model,result):
    """Use only electrical quantities actually observed in the saved slice, without re-solving or changing it."""
    c=result.get('circuit')
    if not c:return []
    spec=identify(part)
    if not spec:return []
    values=c['waveform']['rows']
    if kind=='BUCK6':
        spec['params'].update(model['params'])
        return evaluate(spec,[v[0] for v in values],dict(voltage=[v[0] for v in values],enable=[v[3] for v in values]),
            axis_unit='V',scope='原图支路 · 输入电压扫描')
    if kind=='CHARGE5':
        return evaluate(spec,[v[0] for v in values],dict(voltage=[5.]*len(values)),axis_unit='V',scope='原图支路 · 固定输入 5 V')
    if kind=='SHUNT11':
        notes=model['params']
        threshold=notes['reset']
        # VDD is the internal shunt node, not VBUS. POR is not a recommended supply range.
        if values[-1][1]<threshold:
            return [dict(refs=[part['ref']],part=part['id'],kind=kind,code='reset_not_reached',severity='high',
                scope='原图支路 · 内部供电',reason=f'终点 VDD 为 {fmt(values[-1][1])} V，未达到模型复位门限 {fmt(threshold)} V。',
                fix='核对串联供电电阻和去耦电容、外部输入与本次仿真时长。',basis='当前模型的复位门限，非协议成功判据。',
                measurement=dict(value=values[-1][1],limit=threshold,unit='V',at=values[-1][0]),axis_unit='s')]
    return []
