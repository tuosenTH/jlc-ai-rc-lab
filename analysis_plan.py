"""Infer measurement candidates from electrical connections, never execute input expressions."""
from collections import defaultdict
import math
import re

from circuit import magnitude


def matrix_keys(parts):
    switches = [p for p in parts if p.get('contact')=='dual']
    if not switches:
        return []
    diodes = {}
    for p in parts:
        if p['kind']=='CONTACT':
            if p.get('contact')!='dual':
                return []
            continue
        if p['kind'] not in ('D','UNSUPPORTED') or sorted(p['pin_roles'])!=['A','K']:
            return []
        pins = dict(zip(p['pin_roles'],p['nets']))
        if pins['K'] in diodes:
            return []
        diodes[pins['K']] = (pins['A'],p['ref'])
    keys=[]
    used=set()
    for sw in switches:
        pins=dict(zip(sw['pin_numbers'],sw['nets']))
        a,b=pins['2'],pins['4']
        if a not in diodes or b not in diodes or a==b or used.intersection((a,b)):
            return []
        column,d1=diodes[a]
        other,d2=diodes[b]
        if column!=other or pins['1']==pins['3']:
            return []
        used.update((a,b))
        keys.append(dict(ref=sw['ref'],column=column,rows=[pins['1'],pins['3']],diodes=[d1,d2]))
    rows={n for k in keys for n in k['rows']}
    columns={k['column'] for k in keys}
    if used!=set(diodes) or rows & columns or (rows|columns)&used:
        return []
    if len({k['ref'] for k in keys})!=len(keys):
        return []
    return sorted(keys,key=lambda item:(len(item['ref']),item['ref']))


def suggestions(graph):
    parts=[p for p in graph['parts'] if p['kind']!='TERMINAL']
    keys=matrix_keys(parts)
    if keys:
        return [dict(kind='matrix',title='双触点按键矩阵',keys=keys,
                     detail='从两组触点和二极管方向找到扫描列与检测行。外部夹具提供参考地，未选列经 10 Ω 接地。')]
    pins=defaultdict(list)
    for p in parts:
        for net in set(p['nets']):
            pins[net].append(p)
    grounds=[n for n in pins if n.upper() in ('GND','0','AGND','DGND','VSS','PGND')]
    if len(grounds)!=1:
        return []
    ground=grounds[0]
    plans=[]
    def offer(kind,title,drive,output,detail,**settings):
        if drive==ground or output==ground or drive==output or len(plans)>=32:
            return
        if settings.get('supply') in (ground,drive,output):
            return
        plans.append(dict(kind=kind,title=title,detail=detail,
                          settings=dict(input=drive,output=output,ground=ground,**settings)))

    for node,branch in pins.items():
        if node==ground or len(branch)>8:
            continue
        legs=[p for p in branch if len(p['nets'])==2 and len(set(p['nets']))==2]
        for shunt in legs:
            if ground not in shunt['nets'] or shunt['kind'] not in ('R','C'):
                continue
            for lead in legs:
                if ground in lead['nets']:
                    continue
                drive=next(n for n in lead['nets'] if n!=node)
                pair=lead['kind']+shunt['kind']
                refs=lead['ref']+' / '+shunt['ref']
                if pair in ('RC','CR'):
                    if pair=='RC' and re.search(r'(?:^|_)(SDA|SCL)\d*$',node,re.I):
                        offer('i2c','I²C 上拉 · '+node,drive,node,refs+'，用阶跃等效开漏释放，默认 3.3 V。',analysis='tran',
                              bias=1.65,amplitude=1.65,wave='pulse',hz=100000,cycles=2)
                        continue
                    try:
                        fc=1/(2*math.pi*magnitude(lead['value'],lead['kind'])*magnitude(shunt['value'],shunt['kind']))
                    except (ValueError,OverflowError,ZeroDivisionError):
                        continue
                    if not 1e-6<fc<1e12:
                        continue
                    offer('filter',('RC 低通' if pair=='RC' else 'RC 高通')+' · '+node,drive,node,
                          refs+'，按标称值估算扫频窗口。',analysis='ac',start=max(1e-6,fc/100),stop=min(1e12,fc*100))
                elif pair=='RR':
                    offer('divider','电阻分压 · '+node,drive,node,refs+'，扫描输入电压。',analysis='dc',dc_start=0,dc_stop=5)
                elif pair=='DR' and lead['nets'][1]==node and not lead.get('pending_roles'):
                    offer('rectifier','半波整流 · '+node,drive,node,refs+'，正弦激励 1 kHz、峰值 2 V。',
                          analysis='tran',hz=1000,cycles=3,wave='sin',amplitude=2,bias=0)
    for part in parts:
        if part['kind'] not in ('Q','U','M') or part.get('pending_roles'):
            continue
        leads=dict(zip(part['pin_roles'],part['nets']))
        if part['kind']=='U' and leads.get('VN')==ground and {'POS','VP','OUT'}<=leads.keys() and leads['VP']!=ground:
            offer('opamp','运放或比较器 · '+part['ref'],leads['POS'],leads['OUT'],
                  '按同相输入、输出和电源引脚建议，确认供电及共模范围。',analysis='tran',supply=leads['VP'],
                  supply_V=5,bias=2.5,amplitude=.1,wave='sin',hz=1000,cycles=3)
        if part['kind']=='M' and leads.get('S')==ground and {'G','D'}<=leads.keys():
            loads=[p for p in pins[leads['D']] if p['kind']=='R' and ground not in p['nets']]
            if len(loads)==1:
                rail=next((n for n in loads[0]['nets'] if n!=leads['D']),None)
                if rail and rail!=leads['G']:
                    offer('mos','共源级 · '+part['ref'],leads['G'],leads['D'],'扫描栅极电压，确认漏极电源。',
                          analysis='dc',supply=rail,supply_V=5,dc_start=0,dc_stop=5)
        if part['kind']!='Q' or not {'E','B','C'}<=leads.keys():
            continue
        base,collector,emitter=(leads[k] for k in ('B','C','E'))
        def remote(net):
            links=[p for p in pins[net] if p['kind']=='R' and len(set(p['nets']))==2]
            if len(links)==1:
                return next(n for n in links[0]['nets'] if n!=net)
        drive,load=remote(base),remote(collector)
        if drive and load and ground in (emitter,load) and emitter!=load:
            supply=load if emitter==ground else emitter
            if supply not in (drive,collector):
                offer('bjt','共射放大 · '+part['ref'],drive,collector,'从基极电阻、集电极负载和发射极识别，先核对偏置。',
                      supply=supply,supply_V=5,analysis='tran',bias=1 if emitter==ground else 4,
                      amplitude=.03,hz=1000,cycles=3,wave='sin')
    # Prefer active stages to incidental bias dividers on the same sheet.
    return sorted(plans,key=lambda plan:plan['kind']=='divider')


def simulate_matrix(task):
    """Test the complete selected matrix against an explicit, temporary external fixture."""
    from solver import run
    from contest_circuit import checknum
    graph=task['graph']
    if graph['issues']:
        raise ValueError('先解决缺模型或接线错误：'+'；'.join(graph['issues'][:3]))
    config=task['matrix']
    keys=matrix_keys([p for p in graph['parts'] if p['kind']!='TERMINAL'])
    if not isinstance(config,dict) or not keys:
        raise ValueError('当前图纸无法识别为双触点矩阵')
    selected=next((k for k in keys if k['ref']==config.get('ref')),None)
    if not selected:
        raise ValueError('找不到指定按键')
    voltage=checknum(config.get('voltage'),'测试电压',.1,15)
    pull=checknum(config.get('pull'),'下拉电阻',100,1e7)
    delay=checknum(config.get('delay'),'触点间隔 ms',.05,2.95)
    ground='SIM_GND'
    while ground in graph['nets']:
        ground+='_'
    parts=[]
    values={}
    for p in graph['parts']:
        if p['kind']=='CONTACT':
            active=p['ref']==selected['ref']
            values[p['id']]='pulse' if active else '0'
            if active:
                p=p|{'sequence':[(1,5),(1+delay,4)]}
        parts.append(p)
    rows=sorted({net for k in keys for net in k['rows']})
    columns=sorted({k['column'] for k in keys})
    for n,net in enumerate([*columns,*rows]):
        if net!=selected['column']:
            parts.append(dict(id=f'fixture_{n}',ref=f'Rfixture{n}',kind='R',value=str(pull if net in rows else 10),nets=[net,ground]))
    active={net for p in parts if p['kind']!='TERMINAL' for net in p['nets']}
    inactive=sorted(set(graph['nets'])-active)
    fixture=graph|{'nets':[n for n in graph['nets'] if n in active]+[ground],'parts':parts}
    output,second=selected['rows']
    neighbors=[net for net in rows if net not in selected['rows']]
    probes=[second,*neighbors[:6]]
    meters=[dict(id='row'+str(i),type='voltage',plus=net,minus=ground) for i,net in enumerate(probes)]
    result=run(dict(graph=fixture,input=selected['column'],output=output,ground=ground,
                    analysis='tran',bias=voltage,amplitude=0,cycles=6,hz=1000,tran_step=5e-6,
                    values=values,meters=meters))
    result['channels'][0]['name']=selected['column']
    result['channels'][1]['name']=output
    result['columns'][1:3]=[selected['column']+'_V',output+'_V']
    readings=result.pop('meters')
    for i,row in enumerate(result['samples']):
        row.insert(3,readings[0]['series'][i][1])
    result['channels'].insert(2,dict(name=second,unit='V'))
    result['columns'].insert(3,second+'_V')
    result['matrix']=dict(key=selected,voltage=voltage,pull=pull,delay=delay,rows=rows,columns=columns,
                          unused_terminal_nets=inactive,
                          closed_ohm=1,open_ohm=1e12,other_column_ohm=10,
                          peak_V=[max(row[i] for row in result['samples']) for i in (2,3)],
                          other_peak_V={net:max(abs(y) for _,y in reading['series']) for net,reading in zip(probes[1:],readings[1:])})
    return result
