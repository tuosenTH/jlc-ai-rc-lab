"""Whole-board static linear operating point; copper topology is authoritative.

Entry point: solve_whole_board(project_from_pcb_import, geometry_from_extract, task).
No pin, model, net, ground, voltage or current is inferred from a net's name.
The simulator runs in an isolated ngspice process. Independent sparse MNA, element
KVL, nodal KCL and signed power conservation guard the published operating point.
"""
from collections import defaultdict
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path


class BoardError(ValueError):
    def __init__(self, code, detail, ref=None):
        super().__init__(detail)
        self.issue = {'code': code, 'severity': 'error', 'detail': str(detail)}
        if ref is not None:
            self.issue['source'] = str(ref)


class Groups:
    def __init__(self, items):
        self.parent = {x: x for x in items}

    def root(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, x, y):
        u, v = self.root(x), self.root(y)
        self.parent[v] = u
        return u != v


def number(x, kind):
    if isinstance(x, bool):
        raise BoardError('invalid_value', kind+' 必须为有限数')
    try:
        x = float(x)
    except (ValueError, TypeError):
        raise BoardError('invalid_value', kind+' 必须为有限数') from None
    if not math.isfinite(x) or (kind=='ohms' and x <= 0):
        raise BoardError('invalid_value', '无效 '+kind)
    return x


def solve_whole_board(project, geometry, task):
    out = {'status':'blocked', 'scope':'linear whole-board DC operating point',
           'nodes':[], 'edges':[], 'devices':[], 'islands':[], 'issues':[],
           'coverage':{}, 'checks':{}, 'assumptions':[], 'component_coverage':[]}
    try:
        if not isinstance(project, dict) or not isinstance(geometry, dict) or not isinstance(task, dict):
            raise BoardError('bad_input', '需要原始 PCB 工程、实铜拓扑和工况。')
        out['coverage']['geometry'] = geometry.get('coverage', {})
        out['issues'].extend(geometry.get('issues', []))
        out['assumptions'].extend(geometry.get('assumptions', []))
        out['assumptions'] += ['纯直流稳态；不建模电容漏电、开关时序、电磁场、串扰、辐射及温升反馈。',
                               '每个独立的受激回路分别参考其第一个电压源负端；不同电气岛的绝对电位不能互相比较。']
        out['source_sha256'] = project.get('source_sha256', '')
        if geometry.get('status') != 'ready' or any(i.get('severity')=='error' for i in out['issues']):
            raise BoardError('geometry_not_ready','铜网提取未通过，不发布近似整板读数。')
        _solve(project, geometry, task, out)
    except BoardError as exc:
        out['issues'].append(exc.issue)
    except (ArithmeticError, KeyError, ValueError, TypeError) as exc:
        out['issues'].append({'code':'invalid_board','severity':'error','detail':str(exc)[:500]})
    if out['status']=='blocked':
        out['nodes'],out['edges'],out['devices']=[],[],[]
    return out


def _solve(project, g, task, out):
    from circuit import magnitude
    if 'parts' not in project:
        raise BoardError('missing_parts','缺少装配器件清单。')
    nodes={n['id']:n for n in g['nodes']}
    if not nodes or len(nodes)!=len(g['nodes']):
        raise BoardError('invalid_node_ids','铜节点标识缺失或重复。')
    pads=g['pads']
    if not isinstance(pads,dict) or any(node not in nodes for node in pads.values()):
        raise BoardError('bad_pad_map','焊盘缺少实铜节点。')
    parts={p['ref']:p for p in project['parts']}
    if len(parts)!=len(project['parts']):
        raise BoardError('duplicate_component','器件清单位号重复。')
    known_absent={p.get('ref') for p in project.get('pcb',{}).get('excluded',[])}
    # A missing part record on a live pad is an omission, NOT a free terminal.
    for pad in pads:
        ref=pad.rpartition('.')[0]
        if ref not in parts and ref not in known_absent:
            raise BoardError('missing_part_record','实铜焊盘 '+pad+' 没有装配记录。',ref)
    populated=[f for f in project.get('pcb',{}).get('footprints',[]) if not f.get('dnp') and f.get('ref') not in known_absent]
    for f in populated:
        if f.get('ref') not in parts and any(p.get('ref')==f.get('ref') and p.get('net') for p in project.get('pcb',{}).get('pads',[])):
            raise BoardError('missing_part_record','有网络分配的已装器件未出现在模型清单。',f.get('ref'))
    def items(name):
        values=task.get(name,[])
        if not isinstance(values,list):
            raise BoardError('bad_conditions',name+' 应为数组。')
        return values
    exclusions={}
    for e in items('excluded'):
        if not isinstance(e,dict) or not isinstance(e.get('reason'),str) or not e['reason'].strip():
            raise BoardError('invalid_exclusion','每个排除器件必须写明工况和原因。')
        ref=e.get('ref')
        if ref not in parts or ref in exclusions:
            raise BoardError('invalid_exclusion','排除位号未知或重复。',ref)
        exclusions[ref]=e['reason'].strip()
    interfaces=set(items('interfaces'))
    if not interfaces.issubset(parts):
        raise BoardError('unknown_interface','接口清单含未知位号。')
    groups=Groups(nodes)
    branches=[]
    coverage=[]
    out['component_coverage']=coverage
    def add(kind,a,b,value,**meta):
        if a not in nodes or b not in nodes:
            raise BoardError('missing_terminal','一个模型的端点不在实铜图上。')
        row={'t':kind,'a':a,'b':b,'value':value,**meta}
        branches.append(row)
        # Current sources constrain current, not relative potential.
        if kind!='I':groups.union(a,b)
    edgeids=set()
    for e in g['edges']:
        key=e['id']
        if key in edgeids:raise BoardError('duplicate_edge','铜段标识重复。',key)
        edgeids.add(key)
        if e['a']==e['b']:
            raise BoardError('degenerate_edge','铜段两端是同一物理节点。',key)
        add('R',e['a'],e['b'],number(e['r_ohm'],'ohms'),edge=e,origin='geometry',label=key)
    def pin(s):
        if not isinstance(s,str) or s not in pads:
            raise BoardError('unknown_pad','找不到实铜焊盘：'+str(s))
        return pads[s]
    modeled={}
    for name,kind,key in [('sources','V','volts'),('loads','I','amps'),('resistors','R','ohms')]:
        for k,entry in enumerate(items(name)):
            if not isinstance(entry,dict):
                raise BoardError('bad_conditions',name+' 的条目必须为对象。')
            ps,ns=entry.get('positive'),entry.get('negative')
            a,b=pin(ps),pin(ns)
            if a==b:raise BoardError('coincident_terminals','工况两端落在同一个铜节点。',str(ps)+' / '+str(ns))
            ref=entry.get('ref')
            if ref:
                if ref not in parts or ref in modeled or ref in exclusions or ref in interfaces:
                    raise BoardError('component_conflict','位号未知，或被重复建模/排除。',ref)
                pp=parts[ref]; terminals={ref+'.'+str(n) for n in pp.get('pin_numbers',[])}
                if terminals!={ps,ns}:
                    raise BoardError('incomplete_model','单个二端模型必须覆盖该器件的全部且仅两个引脚。',ref)
                modeled[ref]=name
            label=str(entry.get('label') or ref or (name+str(k+1)))
            add(kind,a,b,number(entry.get(key),key),origin='declared',label=label,ref=ref,
                positive=ps,negative=ns)
    if not any(br['t']=='V' for br in branches):
        raise BoardError('missing_source','必须明确至少一个电压源及其正负焊盘。')
    incomplete=bool(exclusions)
    for ref,p in parts.items():
        kind=p.get('kind','?')
        keys=[ref+'.'+str(i) for i in p.get('pin_numbers',[])]
        if ref in exclusions:
            if ref in interfaces:raise BoardError('component_conflict','接口同时被排除。',ref)
            coverage.append({'ref':ref,'mode':'excluded','reason':exclusions[ref]});continue
        if ref in interfaces or kind=='TERMINAL':
            # Only unknown *device model* warnings are superseded by an explicitly
            # declared independent-contact interface, never contradictory pad metadata.
            for msg in p.get('unresolved',[]):
                if '缺少与实际元件匹配的可信仿真模型' not in msg and '标为 NC' not in msg:
                    raise BoardError('unresolved_interface',str(msg),ref)
            if ref in modeled:
                coverage.append({'ref':ref,'mode':'declared_'+modeled[ref]});continue
            if ref in interfaces and kind!='TERMINAL' and not re.fullmatch(r'(?:J|TP|CN|P)\d+[A-Za-z]?',ref,re.I):
                raise BoardError('not_an_interface','非接口器件不能作为空接插件跳过；应指定器件模型或明确排除。',ref)
            coverage.append({'ref':ref,'mode':'isolated_external_pins','reason':'每个外部端子彼此绝缘，仅按明确的外接工况连接。'});continue
        if ref in modeled:
            if kind!='R' or modeled[ref]!='resistors':
                # A user equivalent accounts for pins, not necessarily the actual device physics.
                incomplete=True
            coverage.append({'ref':ref,'mode':'declared_'+modeled[ref]});continue
        if kind not in ('R','C') or len(keys)!=2 or p.get('unresolved') or p.get('pending_roles'):
            out['issues'].append({'code':'missing_device_model','severity':'error','source':ref,
                   'detail':'缺少已确认的整板 DC 模型与脚位：'+str(p.get('value',''))})
            coverage.append({'ref':ref,'mode':'unmodeled'});continue
        a,b=map(pin,keys); val=magnitude(p.get('value'),kind)
        if kind=='R':
            add('R',a,b,val,origin='BOM',label=ref,ref=ref,positive=keys[0],negative=keys[1])
        coverage.append({'ref':ref,'mode':'BOM_resistor' if kind=='R' else 'ideal_capacitor_open_DC',
                         'value':val,'unit':'ohm' if kind=='R' else 'F'})
    if any(i.get('severity')=='error' for i in out['issues']):
        raise BoardError('incomplete_board','尚有已装器件未覆盖，不发布整板结果。')
    if len(branches)>160000 or len(nodes)>100000:
        raise BoardError('capacity','板模型超过本机直流求解规模；未抽样或删减线路。')
    islands=defaultdict(list)
    for node in nodes:islands[groups.root(node)].append(node)
    by_island=defaultdict(list)
    for i,br in enumerate(branches):
        if groups.root(br['a'])!=groups.root(br['b']):
            raise BoardError('floating_current_source','电流源跨越两个无直流回路的岛，相对电位无解。',br['label'])
        by_island[groups.root(br['a'])].append(i)
    declared_open={}
    for decl in items('open_pins'):
        if not isinstance(decl,dict) or not isinstance(decl.get('reason'),str) or not decl['reason'].strip():
            raise BoardError('invalid_open_pin','明确开路的端子需注明接插件状态和依据。')
        pad=decl.get('pad')
        pin(pad)
        if pad in declared_open or pad.rpartition('.')[0] not in interfaces:
            raise BoardError('invalid_open_pin','开路声明必须指向一个显式接口且不得重复。',pad)
        declared_open[pad]=decl['reason'].strip()
    island_pads=defaultdict(set)
    for pad,node in pads.items():island_pads[groups.root(node)].add(pad)
    pad_sources=defaultdict(set)
    for k,pp in enumerate(project.get('pcb',{}).get('pads',[])):
        pad=str(pp.get('ref',''))+'.'+str(pp.get('number',''))
        pad_sources[pad].add(pp.get('source_id') or f'pad:{k+1}:{pad}')
    grounds={}; node_island={}; active=[]; inactive=set(); intentional=set(); accepted=set()
    for ii,(root,ns) in enumerate(islands.items(),1):
        inds=by_island[root]
        src=next((branches[i] for i in inds if branches[i]['t']=='V'),None)
        # A resistor network excited only by a closed, internal current-source loop
        # has determined differential voltages but no physical absolute reference.
        if src is None:src=next((branches[i] for i in inds if branches[i]['t']=='I' and branches[i]['value']!=0),None)
        iid='island'+str(ii)
        node_island.update((n,iid) for n in ns)
        item={'id':iid,'nodes':len(ns),'branches':len(inds),'nets':sorted({str(nodes[n].get('net','')) for n in ns})}
        if src is None:
            item.update(status='floating_unexcited',reference=None)
            inactive.update(ns)
            potential_declared=island_pads[root].intersection(declared_open)
            if len(island_pads[root])==1 and potential_declared:
                pad=next(iter(potential_declared))
                if all(branches[i].get('edge',{}).get('kind')=='pth' and branches[i]['edge'].get('source') in pad_sources[pad] for i in inds):
                    intentional.update(ns);accepted.add(pad)
                    item.update(status='declared_open',pad=pad,reason=declared_open[pad])
                    out['issues'].append({'code':'declared_open','severity':'warning','source':pad,'detail':'按明确的接口工况开路，绝对电位未定义；不报告虚构的 0 V。'})
        else:
            item.update(status='solved_relative',reference=src['b'])
            grounds[iid]=src['b'];active.extend(inds)
        out['islands'].append(item)
    if set(declared_open)!=accepted:
        raise BoardError('invalid_open_pin','声明的端子并非独立且无外部铜线/器件的开路触点：'+', '.join(sorted(set(declared_open)-accepted)))
    if inactive-intentional:
        incomplete=True
        out['issues'].append({'code':'floating_islands','severity':'warning','detail':'存在未受激的独立电气岛，绝对电位和导线读数留空。'})
    active.sort()
    # Ideal source cycles have an indeterminate branch current even if EMFs sum to zero.
    vg=Groups(nodes)
    for i in active:
        br=branches[i]
        if br['t']=='V' and not vg.union(br['a'],br['b']):
            raise BoardError('ideal_source_loop','理想电压源形成闭环，源电流无唯一解。',br['label'])
    ground_nodes=set(grounds.values())
    vnodes=[n for n in nodes if n not in inactive and n not in ground_nodes]
    aliases={n:'n'+str(i+1) for i,n in enumerate(vnodes)}
    aliases.update((n,'0') for n in grounds.values())
    lines=['RC LAB verified whole-board linear DC','.options numdgt=15 reltol=1e-9 abstol=1e-13 vntol=1e-11']
    sensors={}
    for i in active:
        br=branches[i];t=br['t']; name=t.lower()+str(i+1)
        if t=='V':sensors[i]=name+'#branch'
        a,b=aliases[br['a']],aliases[br['b']]
        if a!=b:lines.append(f"{name} {a} {b} {br['value']:.17g}")
    lines+=['.op','.end']
    vectors=[aliases[n] for n in vnodes]+list(sensors.values())
    ng=_ngspice(lines,vectors)
    volts={n:ng[aliases[n]] for n in vnodes}; volts.update((n,0.) for n in grounds.values())
    refv,refi,method=_reference(branches,active,vnodes,grounds)
    errv=max((abs(volts[n]-refv[n]) for n in volts),default=0.)
    if any(abs(volts[n]-refv[n])>2e-7+1e-7*max(abs(volts[n]),abs(refv[n])) for n in volts):
        raise BoardError('independent_disagreement','ngspice 节点电压与独立矩阵解不符。')
    kcl=defaultdict(float); kcl_scale=defaultdict(float); powers=[]; erri=0.
    for i,br in enumerate(branches):
        a,b,t=br['a'],br['b'],br['t']
        row={k:v for k,v in br.items() if k not in ('edge','t')}
        row['type']={'V':'voltage_source','I':'current_load','R':'resistor'}[t]
        if 'edge' in br:row.update({k:v for k,v in br['edge'].items() if k not in ('r_ohm','a','b')})
        if a in inactive:
            dv=amps=None
        else:
            dv=volts[a]-volts[b]
            amps=ng[sensors[i]] if t=='V' else br['value'] if t=='I' else dv/br['value']
            if not (math.isfinite(amps) and math.isfinite(dv)):
                raise BoardError('nonfinite','求解结果非有限值。')
            if t=='V':
                if abs(dv-br['value'])>2e-8*(1+abs(br['value'])):raise BoardError('source_kvl','电源电压约束未满足。')
                erri=max(erri,abs(amps-refi[i]))
                if abs(amps-refi[i])>5e-7+5e-7*max(abs(amps),abs(refi[i])):
                    raise BoardError('independent_disagreement','电源电流与独立矩阵解不符。')
            kcl[a]+=amps;kcl[b]-=amps;kcl_scale[a]+=abs(amps);kcl_scale[b]+=abs(amps);powers.append(dv*amps)
        row.update(voltage_drop_V=dv,current_A=amps,power_W=None if amps is None else dv*amps)
        if t=='V' and amps is not None:row['delivered_A']=-amps
        (out['edges'] if 'edge' in br else out['devices']).append(row)
    for n,v in kcl.items():
        if abs(v)>3e-7+1e-6*kcl_scale[n]:raise BoardError('kcl_failed','节点电流不守恒。',n)
    power=math.fsum(powers)
    if abs(power)>5e-7+1e-6*sum(map(abs,powers)):raise BoardError('power_failed','全板功率不守恒。')
    out['nodes']=[{**n,'island':node_island[key],'volts':volts.get(key)} for key,n in nodes.items()]
    out['pad_voltages']={p:{'node':n,'island':node_island[n],'volts':volts.get(n)} for p,n in pads.items()}
    out['coverage'].update(total_parts=len(parts),modeled_or_declared_parts=len(parts)-len(exclusions),excluded_parts=len(exclusions),
        total_copper_edges=len(g['edges']),solved_copper_edges=sum(e['current_A'] is not None for e in out['edges']),
        total_nodes=len(nodes),solved_nodes=len(volts),total_pads=len(pads),solved_pads=sum(n in volts for n in pads.values()),
        total_nets=len({n.get('net') for n in nodes.values()}),total_islands=len(islands),solved_islands=len(grounds),
        declared_open_pads=len(accepted),declared_open_nodes=len(intentional),declared_open_islands=sum(i['status']=='declared_open' for i in out['islands']),
        declared_open_copper_edges=sum(br.get('edge') is not None and br['a'] in intentional for br in branches))
    # Compare the same complete circuit with exactly its connected copper idealized.
    try:
        ideal,ideal_method=_ideal_copper(branches,active,volts,grounds)
    except (BoardError, ArithmeticError) as exc:
        out['ideal_copper']={'status':'unavailable','reason':str(exc)}
        ideal={}
    else:
        out['ideal_copper']={'status':'computed','solver':ideal_method,'scope':'Only physically connected copper is shorted; all device values and external conditions are unchanged.'}
    for pad,pv in out['pad_voltages'].items():
        node=pv['node'];v0=ideal.get(node);pv['ideal_volts']=v0
        pv['difference_vs_ideal_V']=pv['volts']-v0 if v0 is not None else None
    for d in out['devices']:
        a,b=d['a'],d['b']
        if a in ideal and b in ideal:
            d['ideal_voltage_drop_V']=ideal[a]-ideal[b]
            d['difference_vs_ideal_V']=d['voltage_drop_V']-d['ideal_voltage_drop_V']
    caps={c['ref'] for c in coverage if c['mode']=='ideal_capacitor_open_DC'}
    for ref in caps:
        p=parts[ref];pos,neg=[ref+'.'+str(n) for n in p['pin_numbers']]
        a,b=pads[pos],pads[neg]
        dv=volts[a]-volts[b] if a in volts and b in volts and node_island[a]==node_island[b] else None
        out['devices'].append({'label':ref,'ref':ref,'origin':'BOM','type':'ideal_capacitor_open_DC',
            'a':a,'b':b,'positive':pos,'negative':neg,'current_A':0.,'power_W':0.,'voltage_drop_V':dv})
    out['checks']={'solver':'ngspice .op','independent_solver':method,'max_voltage_difference_V':errv,'max_source_current_difference_A':erri,
        'max_kcl_residual_A':max(map(abs,kcl.values()),default=0.),'power_balance_W':power}
    out['status']='partial' if incomplete else 'solved'
    out['scope']='partial board DC operating point' if incomplete else 'whole-board linear DC operating point'



def _ngspice(lines, names):
    # The legacy DLL has process-global callbacks; simultaneous web requests must
    # never share it. No executable text from external boards enters this deck.
    inp=json.dumps([lines,names],ensure_ascii=True)
    try:
        proc=subprocess.run([sys.executable,str(Path(__file__).resolve()),'--ngspice'],
            input=inp,encoding='utf-8',capture_output=True,timeout=80,
            env={**os.environ,'PYTHONIOENCODING':'utf-8'},cwd=str(Path(__file__).resolve().parent))
    except (OSError,subprocess.TimeoutExpired) as e:
        raise BoardError('ngspice_unavailable',str(e)) from e
    if proc.returncode:
        raise BoardError('ngspice_failed',proc.stderr.strip()[-650:] or 'ngspice 进程未正常返回。')
    try:
        msg=json.loads(proc.stdout); values=msg['values']
        if set(values)!=set(names) or not all(math.isfinite(v) for v in values.values()):
            raise ValueError('ngspice 向量缺失或非有限。')
    except (ValueError,KeyError,TypeError) as e:raise BoardError('ngspice_failed',str(e)) from e
    return values


def _ideal_copper(branches,active,volts,grounds):
    c=Groups(volts)
    for i in active:
        br=branches[i]
        if br.get('origin')=='geometry':c.union(br['a'],br['b'])
    gr={iid:c.root(node) for iid,node in grounds.items()}
    gset=set(gr.values());ids=list(dict.fromkeys(c.root(x) for x in volts))
    ns=[x for x in ids if x not in gset];equiv=[];vg=Groups(ids)
    for i in active:
        br=branches[i]
        if br.get('origin')=='geometry':continue
        a,b=c.root(br['a']),c.root(br['b'])
        if br['t']=='V' and not vg.union(a,b):
            raise BoardError('ideal_comparison_undefined','理想铜会令电压源短接或并联，理想对照无唯一解；实际铜阻求解未被替换。')
        if a!=b:equiv.append({**br,'a':a,'b':b})
    rv,_,method=_reference(equiv,list(range(len(equiv))),ns,gr)
    return {node:rv[c.root(node)] for node in volts},method


def _reference(branches,active,vnodes,grounds):
    """Independent modified nodal analysis: never reads SPICE output or deck."""
    npos={n:i for i,n in enumerate(vnodes)}
    vsrc={b:len(npos)+j for j,b in enumerate(i for i in active if branches[i]['t']=='V')}
    n=len(npos)+len(vsrc)
    matrix=defaultdict(float);rhs=[0.]*n
    def stamp(a,b,v):
        if a is not None and b is not None:matrix[a,b]+=v
    for i in active:
        br=branches[i];a=npos.get(br['a']);b=npos.get(br['b']);value=br['value']
        if br['t']=='R':
            v=1/value
            stamp(a,a,v);stamp(b,b,v);stamp(a,b,-v);stamp(b,a,-v)
        elif br['t']=='I':
            if a is not None:rhs[a]-=value
            if b is not None:rhs[b]+=value
        else:
            j=vsrc[i];stamp(a,j,1);stamp(j,a,1);stamp(b,j,-1);stamp(j,b,-1);rhs[j]=value
    try:
        import numpy as np
        from scipy.sparse import coo_matrix
        from scipy.sparse.linalg import splu
    except ImportError:
        if n>220:raise BoardError('reference_solver_missing','该规模的独立交叉校验需要 SciPy；未降低验证标准。')
        # Partial pivoting LU fallback for small laptop installs.
        m=[[matrix.get((i,j),0.) for j in range(n)]+[rhs[i]] for i in range(n)]
        for j in range(n):
            k=max(range(j,n),key=lambda i:abs(m[i][j]))
            if not m[k][j]:raise BoardError('singular_reference','独立矩阵奇异。')
            m[k],m[j]=m[j],m[k]
            for i in range(j+1,n):
                f=m[i][j]/m[j][j]
                if f:
                    for l in range(j+1,n+1):m[i][l]-=f*m[j][l]
        x=[0.]*n
        for i in reversed(range(n)):x[i]=(m[i][-1]-sum(m[i][j]*x[j] for j in range(i+1,n)))/m[i][i]
        method='independent MNA / pivoted Gaussian elimination'
    else:
        rows,cols=zip(*matrix)
        try:x=splu(coo_matrix((list(matrix.values()),(rows,cols)),shape=(n,n)).tocsc()).solve(np.asarray(rhs))
        except (RuntimeError,ValueError) as e:raise BoardError('singular_reference','独立矩阵求解失败：'+str(e)) from e
        method='independent MNA / sparse LU'
    if not all(math.isfinite(float(v)) for v in x):raise BoardError('singular_reference','独立矩阵解非有限。')
    return ({**{node:float(x[i]) for node,i in npos.items()},**{node:0. for node in grounds.values()}},
            {i:float(x[j]) for i,j in vsrc.items()},method)


if __name__=='__main__' and sys.argv[1:]==['--ngspice']:
    try:
        from solver import solve_deck
        lines,names=json.load(sys.stdin)
        raw,_=solve_deck(lines,names)
        print(json.dumps({'values':{k:float(v[0].real) for k,v in raw.items()}},allow_nan=False))
    except Exception as e:
        print(str(e),file=sys.stderr)
        sys.exit(1)

