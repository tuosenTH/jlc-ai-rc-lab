"""Compile only bounded, typed DC primitives. Original names never become SPICE code."""
from collections import defaultdict,Counter
from math import isfinite
from solver import solve_deck
from .static_plan import plan,REGS,LOADS,OPTIONS
from .operating import identify_all,from_nets,ORDER
from . import static_clamps as clamps


def number(x,low=-1000,high=1000):
    if type(x) not in (int,float) or not low<=x<=high or not isfinite(x):
        raise ValueError(f'工况数值须在 {low:g} 到 {high:g} 之间。')
    return float(x)


def prepare_rows(g,req,store=None,*,template=None):
    """Apply component edits independently of boundary validity for pre-solve review."""
    if template is None:
        data=plan(g)
    else:
        # A single search keeps its server-generated plan private. Only these entries are mutable.
        from copy import deepcopy
        data=dict(template,items=deepcopy(template['items']),purposes=deepcopy(template['purposes']))
    if data['revision']!=req.get('revision'):raise ValueError('原图或模型发生变化，请刷新分区。')
    ground=req.get('ground')
    if ground not in data['nets']:raise ValueError('请明确选择参考地。')
    rows={r['id']:r for r in data['items']}
    originals={p['id']:p for p in g['parts']}
    patches=req.get('edits',{})
    if not isinstance(patches,dict) or patches.keys()-rows.keys():raise ValueError('存在未知实例。')
    for pid,patch in patches.items():
        row=rows[pid]
        if not isinstance(patch,dict) or patch.keys()-{'params','group','open','load','current_key','load_record'}:raise ValueError('未知实例设置。')
        if 'open' in patch and type(patch['open']) is not bool:raise ValueError('开路状态必须明确选择。')
        if patch.get('open') and 'load' in patch:raise ValueError('开路和等效负载不能同时启用。')
        if 'group' in patch:
            group=patch['group']
            if not isinstance(group,str) or not 1<=len(group.strip())<=110:raise ValueError('请填写模块名称。')
            row.update(group='user:'+group,group_name=group,origin='user')
        if patch.get('open') is True:
            row.update(kind='open',source='用户指定开路',params={})
        if 'load' in patch:
            ports=patch['load']
            if not isinstance(ports,list) or len(ports)!=2 or ports[0]==ports[1] or not all(n in row['nets'] for n in ports):
                raise ValueError('等效负载须选择该实例的两个不同端口。')
            row.update(kind='load',ports={'supply':ports[0],'return':ports[1]},params=dict(load_mA=None),source='用户指定供电对')
        params=patch.get('params',{})
        if not isinstance(params,dict) or params.keys()-row['params'].keys():raise ValueError('参数不适用于当前功能。')
        for key,x in params.items():
            if key in OPTIONS:
                if x not in OPTIONS[key]:raise ValueError('无效的端口状态。')
            elif x is None and row['params'][key] is None:pass
            else:
                lower=1e-6 if key in ('efficiency','beta','ron','gain','reference','vz','target','ohm') else 0
                x=number(x,lower,100 if key=='efficiency' else 1e12 if key=='ohm' else 1e7)
            row['params'][key]=x
        if row['kind']=='D_ARRAY':clamps.validate(row)
        if 'load_record' in patch:
            from .current_models import personal
            if 'current_key' in patch or set(row['nets']).intersection(g.get('quarantine',{}).get('nets',[])):
                raise ValueError('个人参数来源重复或含待核连线。')
            proof=personal(originals[pid],row,patch['load_record'])
            if row['params']['load_mA']!=proof['mA']:
                raise ValueError('耗流已偏离个人记录，请清除来源或重新填写。')
            row['current_evidence']=proof
            row['source']=proof['source']+' · '+proof['label']
        elif 'current_key' in patch:
            from .static_loads import resolve
            if row['kind'] not in LOADS or 'load' in patch or 'open' in patch:
                raise ValueError('模式耗流只可绑定原器件的已识别供电对。')
            proof=resolve(originals[pid],patch['current_key'],store)
            if row['params']['load_mA']!=proof['mA']:
                raise ValueError('填写值已偏离所选手册记录，请移除来源后按手填值试算。')
            if 'binding' in proof:
                from .static_supply import validate_binding
                row['ports']=validate_binding(originals[pid],proof,g,req)
            if not row['ports'].get('supply') or not row['ports'].get('return') or row['ports']['supply']==row['ports']['return']:
                raise ValueError('手册工况需要明确且不同的供电端和回流端。')
            row['current_evidence']=proof
            row['source']=proof['source']+' · '+proof['label']
        elif row['kind'] in LOADS and 'load_mA' in params:
            row['source']='用户填写的场景假设'
        row['edited']=list(params)
        if row['kind']=='R':row['value']=row['params']['ohm']
    for r in rows.values():
        if r.get('divider') and r['kind'] in REGS:
            up,down=[rows[i] for i in r['divider']]
            if any(i['kind']!='R' for i in (up,down)):raise ValueError('反馈电阻已被替代，无法沿用原分压设定。')
            ratio=down['value']/up['value']
            r['expected_target']=r['params']['reference']*(1+(ratio if r['kind']=='ADJ' else 1/ratio))
    return data,rows,ground


def prepare(g,req,store=None):
    return prepare_sources(*prepare_rows(g,req,store),req)


def prepare_sources(data,rows,ground,req):
    sources=req.get('sources')
    if not isinstance(sources,list) or not 1<=len(sources)<=32:raise ValueError('请选择 1 至 32 路独立电源或信号。')
    drives={};owners={}
    for s in sources:
        if not isinstance(s,dict):raise ValueError('边界源格式无效。')
        n=s.get('net');owner=s.get('owner')
        if not isinstance(n,str) or n not in data['nets'] or n==ground:raise ValueError('电源网络不存在或与地重合。')
        if n in drives:raise ValueError('同一网络存在多个理想驱动或信号边界，请核对并联电源。')
        if owner is not None and not isinstance(owner,str):raise ValueError('输出位号必须是实例 ID。')
        role=s.get('role','power')
        if role not in ('power','signal') or owner and role!='power':raise ValueError('请核对电源或信号边界的用途。')
        if 'series_ohm' in s:
            resistance=number(s['series_ohm'],0.,1e9)
            if resistance and (resistance<.001 or role!='signal' or owner):
                raise ValueError('仅外部信号可设置非零源内阻，范围为 0.001 Ω 至 1 GΩ。')
        drives[n]=number(s.get('volts'))
        if not owner and any(r['kind'] in REGS and r['ports'].get('out')==n and r['params']['enable']!='off' for r in rows.values()):
            raise ValueError('请关联稳压器输出位号，或明确将对应器件设为开路。')
        if owner:
            if not isinstance(owner,str):raise ValueError('输出位号必须是实例 ID。')
            r=rows.get(owner)
            if not r or r['kind'] not in REGS or r['ports'].get('out')!=n or r['ports'].get('return')!=ground:
                raise ValueError('稳压器输出或参考脚与所选网络不一致。')
            if r['params']['enable']!='on':raise ValueError(r['ref']+' 未确认使能，请取消其输出源或选择已使能。')
            if 'expected_target' in r and not s.get('manual') and 'target' not in r.get('edited',[]):
                drives[n]=number(r['expected_target'],1e-6,1000)
                r['params']['target']=drives[n]
            owners[owner]=n
    for n in drives:
        if sum(r['kind'] in REGS and r['ports'].get('out')==n and r['params']['enable']!='off' for r in rows.values())>1:
            raise ValueError('多个稳压器同时驱动 '+n+'，请先确认隔离或关断状态。')
    return data,rows,ground,drives,owners


def run(g,req,*,store=None):
    from .static_purpose import settings
    prepared=prepare(g,req,store)
    settings(prepared[0],req)
    return run_prepared(g,req,*prepared)


def run_prepared(g,req,data,rows,ground,drives,owners,*,engine=None,regulation=None):
    """Run a validated boundary with purpose settings already applied to the plan."""
    from .static_power import drivers,check_cycles
    check_cycles(rows,owners)
    gpio=drivers(data,rows,req,drives,ground)
    series=clamps.drives_with_resistance(req)
    from .ldo_curves import curves
    controlled={}
    fixed=clamps.fixed_potentials(drives,ground,series)
    for curve in curves(regulation):
        output=owners.get(curve.part)
        if not output or rows[curve.part]['kind']!='LDO':
            raise ValueError('请先选择该线性稳压器的输出并确认使能。')
        row=rows[curve.part]
        control=row['ports']['supply']
        if control==output or control==ground:
            raise ValueError('线性稳压器输入端与输出或地重合。')
        row['ldo_curve']=curve.column
        controlled[output]=(curve,control,(row['params'].get('iq_mA') or 0.)/1000)
        fixed.pop(output,None)
    raw={p['id']:p for p in g['parts']}
    excluded={};used=[];reached=set(drives);links=defaultdict(set)
    driven={pin['net'] for pin in gpio if pin['active']}
    reached.update(driven)
    def omit(r,why):
        excluded[r['id']]=dict(id=r['id'],ref=r['ref'],reason=why)
    # Electrical reachability never follows the common return to unrelated supplies.
    # Only explicit passive return paths may join a local reference to the chosen ground.
    returns=defaultdict(set)
    coil_ids={rows[i].get('coil') for i in owners}
    for r in rows.values():
        if r['id'] in coil_ids:continue
        k=r['kind'];q=r['ports'];p=r['params'];n=r['nets']
        if k in ('R','L','D','LED','ZENER','SW'):pair=n
        elif k in ('M','PMOS'):pair=[q['d'],q['s']]
        elif k in ('Q','PNP'):pair=[q['base'],q['c'],q['e']]
        else:continue
        if k in ('SW','M','PMOS') and p['state']!='on':continue
        for a in pair:
            links[a].update(set(pair)-{a,ground})
            if k in ('R','L','SW','M','PMOS'):returns[a].update(set(pair)-{a})
    grounded={ground};queue=[ground]
    while queue:
        for n in returns[queue.pop()]-grounded-set(drives):
            grounded.add(n);queue.append(n)
    # A released pin with a passive return is observable even with no path to a positive rail.
    # Do not turn a truly floating input into an artificial zero.
    reached.update(pin['net'] for pin in gpio if not pin['active'] and pin['net'] in grounded and pin['net']!=ground)
    while True:
        old=len(reached)
        for node in list(reached):reached.update(links[node])
        for r in rows.values():
            q=r['ports']
            if r['kind']=='D_ARRAY':
                for path in r['array']['paths']:
                    ends={path[key] for key in ('low','mid','high')}
                    if reached & ends:reached.update((ends & grounded)-{ground})
            if (r['kind'] in LOADS and r['params'].get('load_mA') is not None and q.get('supply') in reached
                    and q.get('return') in grounded and q['return']!=ground):
                reached.add(q['return'])
            if r['kind'] in ('OP','COMP','INV','TIMER','DRIVER') and q.get('supply') in reached and q.get('out'):
                reached.add(q['out'])
        if len(reached)==old:break
    relevant=reached|{ground}
    anchored=clamps.anchored(returns,reached,set(drives)|driven,ground)
    if reached&set(g.get('quarantine',{}).get('nets',[])):raise ValueError('选中网络含未确认的连线，请先核对原图。')
    if len(reached)>1800:raise ValueError('求解网络过大，请减少同时选择的电源。')
    covered_coils=coil_ids
    for r in rows.values():
        k=r['kind'];q=r['ports'];p=r['params'];ns=r['nets']
        if r['id'] in covered_coils or k in ('open','C') or not reached.intersection(ns):continue
        if r['id'] in owners:continue
        if k in REGS:
            if p['enable']!='off':omit(r,'未选择该稳压输出，输入耗流未知')
            elif q.get('supply') in reached:omit(r,'关断漏电未知')
            continue
        if k in ('SW','M','PMOS'):
            if k in ('M','PMOS') and not reached.intersection((q['d'],q['s'])):
                omit(r,'仅控制端接入，功率支路未供电');continue
            if p['state']=='off':continue
            if p['state']=='unknown':omit(r,'开关状态未指定');continue
        if k in LOADS:
            if p['load_mA'] is None:omit(r,'缺少该工作模式的耗流');continue
            if q.get('supply') not in reached or q.get('return') not in grounded or q['supply']==q['return']:
                omit(r,'未确认供电或回流路径');continue
        if k=='unknown' or raw[r['id']].get('pending_roles'):
            omit(r,r['source'] if r['mpn']=='BAV99S' else '功能、引脚或装配待确认');continue
        if k in ('D','LED','ZENER') and q['a']==q['k']:
            omit(r,'二极管两端同网，未计入导通电流');continue
        if k=='ZENER' and not p.get('vz'):omit(r,'缺少稳压值');continue
        if k in ('OP','COMP','INV','TIMER','DRIVER','REF'):
            needed={'OP':['plus','minus','out','supply','return'],'COMP':['plus','minus','out','supply','return'],
                    'INV':['in','out','supply','return'],'TIMER':['out','supply','return'],
                    'DRIVER':['out','return'],'REF':['a','k','ref']}[k]
            if any(q.get(x) not in relevant for x in needed):
                omit(r,'输入、输出或电源对未完整接入当前边界');continue
            if q.get('out') in driven:raise ValueError(r['ref']+' 的输出与 GPIO 同时驱动，请核对状态。')
            if k=='COMP' and q['plus']==q['minus']:
                omit(r,'比较器两输入同网，无法确定输出。仅在该输出断开的假设下求解');continue
            if k in ('INV','TIMER','DRIVER') and p['state']=='unknown':omit(r,'需要指定输出或开关状态');continue
            if k=='DRIVER' and p['state']=='off':continue
            if k in ('OP','INV','TIMER') and q['out'] in drives:raise ValueError(r['ref']+' 与理想源同时驱动输出。')
        if k=='D_ARRAY':
            reason=clamps.prepare(r,anchored,fixed)
            if reason:omit(r,reason)
            if not any(d['observable'] for d in r['junctions']):continue
        if k in ('D','LED','ZENER') and set(ns)<=fixed.keys():
            v=fixed[q['a']]-fixed[q['k']]
            if v>p['vf'] or k=='ZENER' and -v>p['vz']:raise ValueError(r['ref']+' 直接跨接理想源，缺少限流路径。')
        used.append(r)
    # Internal node names are generated, including when original net names contain Unicode.
    node={n:'n'+str(i) for i,n in enumerate(sorted(reached),1)}
    node[ground]='0'
    for curve,control,_ in controlled.values():
        if control not in node:
            raise ValueError(rows[curve.part]['ref']+' 没有接入稳压器输入，请设置上游供电。')
    states={};history=[];extra={}
    for r in used:
        k=r['kind']
        if k in ('Q','PNP'):states[r['id']]='active'
        if k in ('D','LED','ZENER','D_ARRAY','COMP','REF'):states[r['id']]='off'
    for iteration in range(32):
        snapshot=(dict(states),dict(extra))
        if snapshot in history:raise ValueError('工作区反复切换，请核对偏置、反馈及限流路径。')
        history.append(snapshot)
        deck=['RC Lab static operating point'];branches=[];vectors=set();pins=set(drives)
        def branch(r,a,b,stamp,label=''):
            if a==b:return
            idx=len(branches)+1
            name='vt'+str(idx);sense='t'+str(idx)
            deck.append(f'{name} {node[a]} {sense} 0')
            deck.extend(stamp.format(i=idx,a=sense,b=node[b]).splitlines())
            branches.append((r,a,b,name,label));vectors.add(name+'#branch')
            pins.update((a,b))
            return name
        for j,(n,v) in enumerate(drives.items()):
            terminal=f'src{j}' if n in series else node[n]
            if n in controlled:
                curve,control,iq=controlled[n]
                sense=f'vs{j}'
                suffix=str(j) if len(controlled)>1 else ''
                deck.extend(curve.output_cards(sense,terminal,node[control],suffix))
                branch(rows[curve.part],control,ground,curve.input_card(sense,iq,suffix),'上游回算')
            else:deck.append(f'vs{j} {terminal} 0 {v:.14g}')
            vectors.add(f'vs{j}#branch')
            if n in series:deck.append(f'Rsig{j} {terminal} {node[n]} {series[n]:.14g}')
        for r in used:
            k=r['kind'];q=r['ports'];p=r['params'];ns=r['nets'];pid=r['id'];state=states.get(pid)
            if k in ('R','L','SW','M','PMOS'):
                a,b=(q['d'],q['s']) if k in ('M','PMOS') else ns
                resistance=r['value'] if k=='R' else p.get('dcr',p.get('ron'))
                branch(r,a,b,'R{i} {a} {b} '+str(resistance) if resistance else 'Vlink{i} {a} {b} 0')
            elif k in LOADS:
                branch(r,q['supply'],q['return'],'I{i} {a} {b} '+str(p['load_mA']/1000),'工作负载')
            elif k=='D_ARRAY':clamps.stamp(r,state,branch)
            elif k in ('D','LED','ZENER'):
                a,b=q['a'],q['k']
                if state=='off':branch(r,a,b,'R{i} {a} {b} 1e12','关断')
                else:
                    val=p['vf'] if state=='forward' else -p['vz']
                    branch(r,a,b,'Vd{i} {a} d{i} '+str(val)+'\nRd{i} d{i} {b} 0.01',state)
            elif k in ('Q','PNP'):
                sign=1 if k=='Q' else -1
                b,c,e=q['base'],q['c'],q['e']
                if len({b,c,e})<3:raise ValueError(r['ref']+' 三极管引脚短接。')
                if state=='off':
                    branch(r,b,e,'R{i} {a} {b} 1e12','IB')
                    branch(r,c,e,'R{i} {a} {b} 1e12','IC')
                else:
                    base=branch(r,b,e,'Vbe{i} {a} {b} '+str(sign*p['vbe']),'IB')
                    stamp='F{i} {a} {b} '+base+' '+str(p['beta']) if state=='active' else 'Vce{i} {a} {b} '+str(sign*p['sat'])
                    branch(r,c,e,stamp,'IC')
            elif k in ('OP','COMP','INV','TIMER','DRIVER'):
                a,b=q['out'],q['return']
                if k=='OP':
                    vp,vn,hi=node[q['plus']],node[q['minus']],node[q['supply']]
                    branch(r,a,b,'Bop{i} {a} {b} V='+f"min(v({hi},{node[b]})-{p['headroom']},max({p['headroom']},{p['gain']}*v({vp},{vn})))",'信号输出')
                elif k=='COMP':
                    if state=='low':branch(r,a,b,'R{i} {a} {b} '+str(p['ron']),'开集电极下拉')
                elif k=='DRIVER':branch(r,a,b,'Vdrv{i} {a} {b} '+str(p['sat']),'低端驱动')
                else:branch(r,a,b,'E{i} {a} {b} '+node[q['supply']]+' '+node[b]+' '+str(int(p['state']=='on')),'指定输出')
            elif k=='REF':
                if state=='regulate':
                    branch(r,q['k'],q['a'],'Bref{i} {a} {b} I='+f"max(0,(v({node[q['ref']]},{node[q['a']]})-{p['reference']})*1000)",'分流')
        for pin in gpio:
            if not pin['active']:continue
            a,b=(pin['supply'],pin['net']) if pin['mode']=='high' else (pin['net'],ground)
            branch(rows[pin['id']],a,b,'Rg{i} {a} {b} '+str(pin['ohm']),'GPIO:'+pin['key'])
        for pid,current in extra.items():
            branch(rows[pid],rows[pid]['ports']['supply'],ground,'I{i} {a} {b} '+str(current),'上游回算')
        if controlled:
            from .ldo_curves import DC_OPTIONS
            deck.extend([DC_OPTIONS,'.temp 25'])
        deck.extend(['.op','.end'])
        vectors.update(node[n] for n in pins if n!=ground)
        rawvec,log=(engine or solve_deck)(deck,sorted(vectors))
        z={n:v[-1].real for n,v in rawvec.items() if v}
        if len(z)!=len(vectors) or any(not isfinite(v) for v in z.values()):raise ValueError('求解未返回全部有效工作点。')
        volts={n:z[node[n]] for n in pins if n!=ground};volts[ground]=0.
        amps={n:-z[f'vs{i}#branch'] for i,n in enumerate(drives)}
        currents=defaultdict(dict);flows=[];balance=Counter()
        for r,a,b,m,label in branches:
            i=z[m+'#branch'];balance[a]+=i;balance[b]-=i
            currents[r['id']][label]=i
            flows.append(dict(id=r['id'],ref=r['ref'],group=r['group'],module=r['group_name'],a=a,b=b,
                label=label,mA=i*1000,mW=(volts[a]-volts[b])*i*1000))
        def v(n):
            if n not in volts:raise ValueError('节点 '+str(n)+' 缺少直流通路，无法判定工作区。')
            return volts[n]
        for r in used:
            k=r['kind'];q=r['ports'];p=r['params'];pid=r['id'];state=states.get(pid)
            if k=='D_ARRAY':states[pid]=clamps.next_state(r,volts)
            elif k in ('D','LED','ZENER'):
                delta=v(q['a'])-v(q['k'])
                states[pid]='forward' if delta>p['vf']+1e-10 else 'reverse' if k=='ZENER' and delta<-p['vz']-1e-10 else 'off'
            elif k in ('Q','PNP'):
                sign=1 if k=='Q' else -1
                be=sign*(v(q['base'])-v(q['e']));ce=sign*(v(q['c'])-v(q['e']))
                ib=sign*currents[pid]['IB'];ic=sign*currents[pid]['IC']
                if state=='off':states[pid]='active' if be>p['vbe']+1e-8 else 'off'
                elif ib<=1e-12:states[pid]='off'
                elif state=='active' and ce<p['sat']-1e-8:states[pid]='sat'
                elif state=='sat' and ic>ib*p['beta']+1e-9:states[pid]='active'
                elif state=='sat' and ic< -1e-9:raise ValueError(r['ref']+' 反向工作超出简化模型。')
            elif k=='COMP':
                delta=v(q['plus'])-v(q['minus'])
                states[pid]='uncertain' if abs(delta)<1e-8 else 'low' if delta<0 else 'off'
            elif k=='REF':
                states[pid]='regulate' if v(q['ref'])-v(q['a'])>p['reference'] else 'off'
        for pid,out in owners.items():
            if out in controlled:continue  # Already coupled through the controlled current source.
            r=rows[pid];q=r['ports'];p=r['params'];vin=q.get('supply')
            if vin not in volts or volts[vin]<=0 or amps[out]<-1e-9:
                extra.pop(pid,None)
                continue
            if vin==out:raise ValueError('稳压器输入与输出在同一网络。')
            if r['kind']=='BUCK':
                if not p.get('efficiency'):continue
                current=volts[out]*amps[out]/volts[vin]*100/p['efficiency']
            else:current=max(0,amps[out])+(p.get('iq_mA') or 0)/1000
            if abs(extra.get(pid,0)-current)>1e-9:extra[pid]=current
        if snapshot==(states,extra):break
    else:raise ValueError('工作区未在 32 轮内稳定，拒绝使用中间结果。')
    errors=[]
    for output,(curve,control,iq) in controlled.items():
        row=rows[curve.part]
        extra[curve.part]=currents[curve.part]['上游回算']
        try:
            if amps[output]<-1e-9:
                raise ValueError('稳压输出发生反灌，正向压差模型不适用。')
            row['ldo_result']=curve.check(volts[control],volts[output],amps[output],extra[curve.part],iq)
        except ValueError as exc:
            if len(controlled)==1:
                raise
            errors.append(row['ref']+' · '+str(exc))
    if errors:
        raise ValueError(' '.join(errors))
    return summarize(data,req,rows,gpio,ground,owners,excluded,used,raw,volts,amps,flows,balance,
                     states,history,deck,log,node,extra)


def summarize(data,req,rows,gpio,ground,owners,excluded,used,raw,volts,amps,flows,balance,
              states,history,deck,log,node,extra):
    from .static_observable import screen
    used,flows,floating=screen(rows,used,ground,set(amps),volts,flows,states,excluded,owners)
    alerts=[];rails=[];limits=[];modules=defaultdict(float)
    def flag(r,why,level='review',**details):
        alerts.append(dict(ref=r['ref'],id=r['id'],severity=level,reason=why,**details))
    sources={s['net']:s for s in req['sources']}
    for n,i in amps.items():
        if abs(i)<1e-12:i=0.
        residual=abs(balance[n]-i)
        if residual>max(1e-9,abs(i)*1e-5):raise ValueError('电流守恒检查未通过，请核对 '+n)
        groups=Counter()
        for f in flows:
            if n in (f['a'],f['b']):
                groups[f['module']]+=f['mA']*(1 if f['a']==n else -1)
        src=sources[n];rs=src.get('series_ohm',0.)
        open_v=src['volts'] if rs else volts[n]
        if rs and abs(open_v-volts[n]-i*rs)>max(1e-7,abs(open_v)*1e-7):
            raise ValueError('信号端压降和源内阻电流不一致，请核对 '+n)
        rails.append(dict(net=n,volts=volts[n],mA=i*1000,mW=i*volts[n]*1000,kcl_A=residual,modules=dict(groups),
                          open_V=open_v,series_ohm=rs,series_mW=i*i*rs*1000,source_mW=i*open_v*1000))
        if i*volts[n]<-1e-9:
            signal=src.get('role')=='signal'
            alerts.append(dict(ref=n,net=n,severity='review' if signal else 'high',
                code='signal_sink' if signal else 'supply_sink',
                reason='外部信号端吸收功率，请核对驱动器灌电流和耗散能力。' if signal else '理想源正在吸收功率，请检查反灌或外部驱动。'))
    for f in flows:
        if f['label']!='上游回算':modules[f['module']]+=f['mW']
    # Reflected input power includes downstream loads, so attribute only conversion loss.
    for pid,current in extra.items():
        r=rows[pid];out=owners[pid];vin=r['ports']['supply']
        modules[r['group_name']]+=(volts[vin]*current-volts[out]*amps[out])*1000
    for pid,out in owners.items():
        r=rows[pid];p=r['params'];q=r['ports'];vin=q.get('supply')
        if p.get('limit_mA') is None:
            flag(r,'仅按边界上限检查，稳压器本身的允许负载仍待核。' if sources[out].get('limit_mA') is not None
                 else '未提供允许负载电流，供电能力尚未核实。','unknown')
        if r.get('ldo_result'):
            if r['ldo_result']['state']=='dropout':
                flag(r,'按所选压差曲线已退出稳压，输出根据负载重新求解。','review',code='ldo_curve_dropout')
        elif r['kind']!='BUCK' and p.get('drop') is None and vin in volts:
            flag(r,'缺少所给负载下的确认压差，不能保证稳压。','unknown')
        if vin not in volts:flag(r,'只计算理想输出需求。上游输入电压未知，无法验证供电余量。','unknown')
        else:
            if volts[vin]<volts[out]-1e-8:flag(r,'输入低于指定输出，降压或线性稳压假设不成立。','high')
            if r['kind']=='BUCK' and not p.get('efficiency'):flag(r,'缺少效率，上游电流尚未回算。','unknown')
            if r['kind']!='BUCK' and p['iq_mA'] is None:flag(r,'上游估算未计静态电流。','unknown')
            if p.get('drop') is not None and volts[vin]-volts[out]<p['drop']-1e-8:flag(r,'可用压差小于指定压差。','high')
        target=r.get('expected_target',p.get('target'))
        if not r.get('ldo_result') and target is not None and abs(target-volts[out])>1e-6:
            flag(r,'场景电压与型号或反馈设定不一致。','high')
        if p.get('limit_mA') is not None and amps[out]*1000>p['limit_mA']+1e-6:flag(r,'负载超过给定电流上限。','high')
        if q.get('enable') and q['enable'] not in volts:flag(r,'使能有效为场景假设，未取得控制电压。','unknown')
    comparators={x['id'] for x in data['purposes'] if x['role']=='comparator'}
    for r in used:
        q=r['ports'];p=r['params'];k=r['kind']
        if k=='REF' and states[r['id']]=='off':
            flag(r,'参考端未达到设定值，分流稳压尚未建立。')
        if k=='COMP' and states[r['id']]=='uncertain':
            flag(r,'比较器处于临界点，按释放输出试算，实际状态未知。','unknown')
        if k=='COMP' and states[r['id']]=='off' and q['out'] not in volts:
            flag(r,'开集电极已释放，缺少上拉或外部驱动，输出浮空。','unknown',code='collector_floating')
        if k=='INV' and q.get('in') in volts:
            level=volts[q['in']]-volts[q['return']]
            span=volts[q['supply']]-volts[q['return']]
            if (level<=0 and p['state']=='off') or (level>=span and p['state']=='on'):
                flag(r,'指定输出与反相器的输入相矛盾。','high')
        if k in ('M','PMOS'):
            flag(r,'开关状态由场景指定，未从栅压推导导通电阻。','review')
        if k=='MONITOR' and all(q.get(key) in volts for key in ('pos','neg')):
            r['shunt_mV']=1000*(volts[q['pos']]-volts[q['neg']])
            flag(r,f"采样端差分电压 {r['shunt_mV']:.5g} mV。未验证数字寄存器。",'info')
        if k in LOADS:
            power=volts[q['supply']]-volts[q['return']]
            evidence=r.get('current_evidence')
            if evidence:
                if evidence.get('ti_conditions') or evidence.get('supply_range_V'):
                    from .current_models import condition_gaps
                    for issue in condition_gaps(raw[r['id']],r,evidence,volts,rows):
                        flag(r,issue,'unknown',code='load_condition',source=evidence['url'])
                if evidence['caution']:flag(r,evidence['caution'],'unknown')
                if evidence.get('required_prog_ohm'):
                    from .static_supply import neighbours,prog_warning
                    why=prog_warning(raw[r['id']],evidence,neighbours(rows),raw)
                    if why:flag(r,why,'unknown',code='load_condition',source=evidence['url'])
                expected=evidence.get('test_V')
                if not evidence.get('ti_conditions') and expected is not None and abs(power-expected)>1e-6:
                    flag(r,f'芯片端 {power:.5g} V 与耗流测试电压 {expected:g} V 不同，仅作近似估算。','unknown')
                if evidence['column']=='max':flag(r,'按该工况的手册上限试算，不代表典型耗流。')
                if evidence['column'] in ('lower','upper'):flag(r,'仅采用所列区间的一个端点，不能代表全部负载。')
            if power<=0 and p['load_mA']:flag(r,'恒流负载供电为零或反向，该耗流假设失效。','high')
            if len(r['nets'])>2:flag(r,'仅计算指定供电对和明确设置的 GPIO，其余信号脚不主动驱动。','unknown')
        if k in ('OP','COMP','INV','DRIVER','TIMER'):
            flag(r,'使用静态输出等效，未回算内部电源耗流。','unknown')
            if k=='OP':
                hi=volts[q['supply']];lo=volts[q['return']]
                if not lo<=volts[q['plus']]<=hi or not lo<=volts[q['minus']]<=hi:flag(r,'输入超出供电轨。','high')
                if r['id'] not in comparators and min(hi-volts[q['out']],volts[q['out']]-lo)<=p['headroom']+1e-6:
                    flag(r,'运放输出达到摆幅限制。','high')
        if k=='LED' and states.get(r['id'])=='off':
            reverse=volts[q['k']]-volts[q['a']]
            if reverse>0.05:
                flag(r,f"LED 反向偏置 {reverse:.5g} V（阴极减阳极），本工况未点亮。请核对 A/K、上拉方向、控制电平与允许反压。",code='reverse_bias')
    from .static_purpose import evaluate
    purposes=evaluate({a['id']:a for a in data['purposes']},rows,used,volts,flows,states,alerts)
    for pid in [*owners,*(r['id'] for r in used if r['kind'] in LOADS|{'OP','COMP'})]:
        for spec in identify_all(raw[pid]):
            if spec['nets']['positive'] not in volts or spec['nets']['negative'] not in volts:continue
            current=[amps[owners[pid]]] if pid in owners else None
            if rows[pid].get('ldo_result'):
                result=rows[pid]['ldo_result']
                # Diagnose this solved point with the same curve. Do not rewrite the profile.
                spec['params']=dict(spec['params'],drop=result['drop_mV']/1000)
                spec['limits']=dict(spec['limits'],drops=[])
                if rows[pid]['ports'].get('enable'):
                    from .ldo_curves import SHEETS
                    sheet=SHEETS[rows[pid]['mpn']]
                    for key in ('enable_low_V','enable_high_V'):
                        spec['limits'][key]=sheet[key]
            limits.extend(from_nets(spec,[0],{n:[volts[n]] for n in spec['nets'].values() if n in volts},
                      current=current,axis_unit='point',scope='简化静态工作点'))
    for w in limits:alerts.append(dict(id=w['part'],ref=w['refs'][0],severity=w['severity'],reason=w['reason'],fix=w['fix']))
    from .static_power import gpio_results,budget
    arrays=clamps.report(rows,volts,flows,states,flag)
    pins=gpio_results(gpio,flows,volts,alerts)
    power_tree=budget(rows,raw,req,owners,rails,volts,flows,list(excluded.values()),extra,alerts,ground)
    alerts.sort(key=lambda x:ORDER[x['severity']])
    severe=any(a['severity'] in ('critical','high') for a in alerts)
    incomplete=bool(excluded or data['warnings'] or any(a['severity']=='unknown' for a in alerts))
    power_tree['partial']=bool(incomplete or severe or power_tree['unresolved'] or not power_tree['roots'])
    return dict(purposes=purposes,power_tree=power_tree,gpio=pins,arrays=arrays,status='review' if incomplete or alerts else 'measured',solved=True,complete=not incomplete,
        conditions='存在超限或失效假设' if severe else '有待核条件' if alerts or incomplete else '所查条件未触发异常',
        rails=rails,volts=volts,floating=floating,flows=flows,modules=dict(modules),states=states,iterations=len(history),
        history=history,alerts=alerts,operating=limits,missing=list(excluded.values()),warnings=data['warnings'],
        loads=[dict(id=r['id'],ref=r['ref'],mpn=r['mpn'],module=r['group_name'],supply=r['ports']['supply'],
                    volts=volts[r['ports']['supply']]-volts[r['ports']['return']],mA=r['params']['load_mA'],
                    evidence=r.get('current_evidence'),source=r['source']) for r in used if r['kind'] in LOADS],
        applied=list(rows.values()),included=[r['id'] for r in used],upstream_A=extra,
        scenario={k:req[k] for k in ('revision','ground','sources','edits','gpio','purposes') if k in req},
        netlist='\n'.join(deck),node_map={k:v for k,v in node.items() if k in volts},log=log[-25:],
        scope='仅所选电源和已接入支路的直流需求。未建模端口按断开计算，未验证整机、瞬态及热性能。')
