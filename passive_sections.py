"""Conservative passive subnet discovery. No whole-design claims or source mutations."""
from collections import Counter,defaultdict
import math
import re

from circuit import magnitude
from solver import solve_deck


def discover(graph):
    """One output node, exactly one feed R and parallel grounded R/C legs."""
    nets=defaultdict(list)
    counts=Counter(p['ref'] for p in graph['parts'])
    for p in graph['parts']:
        for net in set(p['nets']):nets[net].append(p)
    grounds={'0','GND','AGND','DGND','VSS','PGND'}
    def ground(n):return n.split(':')[-1].upper() in grounds
    found=[]
    for out,parts in sorted(nets.items()):
        if ground(out) or len(parts)>32:continue
        feed=[];legs=[];outside=[];refs=set();invalid=False
        for p in parts:
            kind=p['kind']
            if kind not in ('R','C'):
                if re.fullmatch(r'[RC]\d+',p['ref'],re.I):
                    invalid=True # includes NC, jumpers and ambiguous passive values
                outside.extend(f"{p['ref']}.{n}" for n,net in zip(p.get('pin_numbers',[]),p['nets']) if net==out)
                continue
            if len(p['nets'])!=2 or len(set(p['nets']))!=2 or p.get('unresolved') or counts[p['ref']]!=1:
                invalid=True;break
            try:v=magnitude(p['value'],kind)
            except ValueError:invalid=True;break
            other=next(n for n in p['nets'] if n!=out)
            refs.add(p['ref'])
            (legs if ground(other) else feed).append((p['ref'],kind,v,other))
        if invalid or len(feed)!=1 or not legs or feed[0][1]!='R' or len({e[3] for e in legs})!=1:continue
        source=feed[0][3]
        # Reject suspected feedback and timing networks spanning two pins of one IC.
        if any(p['kind'] not in ('R','C','TERMINAL') and source in p['nets'] for p in parts):continue
        if any(e.get('severity')=='error' and (e.get('ref') in refs or
               (e.get('code')=='output-short' and out in e['message'])) for e in graph.get('erc',[])):continue
        if not outside and any(p['kind'] not in ('R','C') for p in parts):continue
        found.append(dict(id='M'+str(len(found)+1),input=source,output=out,ground=legs[0][3],
            kind='RC' if any(l[1]=='C' for l in legs) else 'divider',
            feed=feed[0],legs=legs,refs=sorted(refs),open_pins=outside))
    if graph.get('quarantine'):
        from designlab.quarantine import touches
        blocked=set(graph['quarantine']['nets'])
        found=[m for m in found if not touches(m,blocked)]
    return found


def simulate(module,voltage=1.0,load_ohm=None,load_pf=0.0):
    def number(v,lo,hi):
        if type(v) not in (float,int) or not math.isfinite(v) or not lo<=v<=hi:
            raise ValueError('外部激励或负载超出范围')
        return v
    vin=number(voltage,.001,100)
    pf=number(load_pf,0,1e7)
    r=module['feed'][2]
    lines=['Isolated passive section',f'Vdrive src 0 {vin:.15g}',f'Rfeed src out {r:.15g}']
    conductance=0
    capacitance=pf*1e-12
    for i,(_,k,v,_) in enumerate(module['legs']):
        lines.append(f'{k}{i+1} out 0 {v:.15g}')
        if k=='C':capacitance+=v
        else:conductance+=1/v
    if load_ohm is not None:
        load=number(load_ohm,.01,1e12)
        conductance+=1/load
        lines.append(f'Rload out 0 {load:.15g}')
    if pf:lines.append(f'Cload out 0 {pf:.15g}p')
    gain=1/(1+r*conductance)
    tau=r*gain*capacitance
    if tau:
        if not 1e-12<tau<1000:raise ValueError('时间常数超出本台架范围')
        lines.extend(['.ic v(out)=0',f'.tran {tau/200:.15g} {tau*6:.15g} 0 {tau/200:.15g} uic'])
        axis='time'
        target=lambda t:vin*gain*(1-math.exp(-t/tau))
        end=6*tau
    else:
        lines.append(f'.dc Vdrive 0 {vin:.15g} {vin/100:.15g}')
        axis='v-sweep'
        target=lambda x:x*gain
        end=vin
    lines.append('.end')
    raw,log=solve_deck(lines,[axis,'out'])
    rows=[[t.real,v.real] for t,v in zip(raw[axis],raw['out'])]
    if (len(rows)<90 or len(raw[axis])!=len(raw['out']) or rows[-1][0]<.999*end or
        not all(math.isfinite(x) for row in rows for x in row)):
        raise ValueError('局部波形未完成')
    error=max(abs(v-target(x)) for x,v in rows)
    if error>max(1e-8,vin*gain*.001):raise ValueError('与一阶电路解析解偏差超过 0.1% 满量程')
    return dict(status='isolated_verified',scope='仅限所列无源支路。输入为理想源，参考端固定为 0 V。外部引脚开路，另计指定并联负载。未验证芯片、反馈或整机功能。',
        module=module,conditions=dict(voltage_V=vin,load_ohm=load_ohm,load_pf=pf),
        metrics=dict(tau_s=tau or None,expected_steady_V=vin*gain,last_sample_V=rows[-1][1],max_error_V=error),
        waveform=dict(columns=['time_s' if tau else 'input_V','output_V'],rows=rows),
        netlist='\n'.join(lines),log=log)
