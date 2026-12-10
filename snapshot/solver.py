"""ngspice shared-library worker. Inputs translated to fresh ASCII SPICE identifiers."""
import ctypes as c
import json
import math
import os
import sys
from pathlib import Path
from circuit import magnitude, CATALOG, EDUCATIONAL_MODELS, model_roles, model_kind

# Constant decks. No netlist elements or code come from the project; an exact lookup
# selects the model and user node names have already been translated to ASCII IDs.
TEACHING_DECKS={
    'GENERIC-OPAMP-1':('TEACH_OP1',(
        '.subckt TEACH_OP1 pos neg vp vn out',
        '* Single-pole A0=1e5, fp=10 Hz, GBW about 1 MHz. Behavioral output, not power draw.',
        'Rinp pos vn 1e12','Rinn neg vn 1e12',
        'Gdiff vn dom pos neg 0.1','Rdom dom vn 1e6','Cdom dom vn 15.915494n',
        'Bclip buf vn V={min(max(V(dom,vn),0.1),max(0.1,V(vp,vn)-0.1))}',
        'Btrack vn dom I={0.1*(V(buf,vn)-V(dom,vn))}',
        'Rout buf out 25','.ends TEACH_OP1')),
    'GENERIC-COMP-1':('TEACH_CMP1',(
        '.subckt TEACH_CMP1 pos neg vp vn out',
        '* Push-pull comparator with smooth 10 mV transition, no delay or built-in hysteresis.',
        'Rinp pos vn 1e12','Rinn neg vn 1e12',
        'Bcmp buf vn V={0.1+max(0,V(vp,vn)-0.2)*(0.5+0.5*tanh(V(pos,neg)/0.01))}',
        'Rout buf out 30','.ends TEACH_CMP1')),
    'GENERIC-NMOS-1':('TEACH_NMOS1',('.model TEACH_NMOS1 NMOS (LEVEL=1 VTO=1 KP=2m LAMBDA=0.02 GAMMA=0.4 PHI=0.7 IS=1e-14)',)),
    'GENERIC-PMOS-1':('TEACH_PMOS1',('.model TEACH_PMOS1 PMOS (LEVEL=1 VTO=-1 KP=1.4m LAMBDA=0.02 GAMMA=0.4 PHI=0.7 IS=1e-14)',)),
}

class Complex(c.Structure):
    _fields_=[('real',c.c_double),('imag',c.c_double)]

class Vector(c.Structure):
    _fields_=[('name',c.c_char_p),('type',c.c_int),('flags',c.c_short),
              ('real',c.POINTER(c.c_double)),('complex',c.POINTER(Complex)),('length',c.c_int)]

def solve_deck(lines,names):
    path=Path(os.environ.get('NGSPICE_DLL',r'E:\KiCad\bin\ngspice.dll')).resolve()
    if not path.is_file(): raise ValueError('请用 NGSPICE_DLL 指定 ngspice 动态库')
    with os.add_dll_directory(str(path.parent)):
        lib=c.CDLL(str(path))
    logs=[]
    @c.CFUNCTYPE(c.c_int,c.c_char_p,c.c_int,c.c_void_p)
    def message(raw,ident,userdata):
        logs.append(raw.decode(errors='replace'));return 0
    lib.ngSpice_Init.argtypes=[type(message)]+[c.c_void_p]*6
    lib.ngSpice_Circ.argtypes=[c.POINTER(c.c_char_p)]
    lib.ngSpice_Command.argtypes=[c.c_char_p]
    lib.ngGet_Vec_Info.argtypes=[c.c_char_p]
    lib.ngGet_Vec_Info.restype=c.POINTER(Vector)
    if lib.ngSpice_Init(message,None,None,None,None,None,None): raise ValueError('ngspice 初始化失败')
    deck=(c.c_char_p*(len(lines)+1))(*(line.encode('ascii') for line in lines),None)
    if lib.ngSpice_Circ(deck) or lib.ngSpice_Command(b'run'): raise ValueError('求解失败：'+' '.join(logs[-4:]))
    if any('singular matrix' in s.lower() or 'aborted' in s.lower() or 'stderr error' in s.lower() for s in logs):raise ValueError('求解器异常：'+' '.join(logs[-8:]))
    def vector(name):
        ptr=lib.ngGet_Vec_Info(name.encode())
        if not ptr:raise ValueError('求解器没有返回 '+name)
        v=ptr.contents
        return [complex(v.complex[i].real,v.complex[i].imag) if v.complex else complex(v.real[i],0) for i in range(v.length)]
    return {name:vector(name) for name in names}, logs

def run(task):
    graph=task['graph']
    if graph['issues']:
        raise ValueError('；'.join(graph['issues']))
    drive,probe,ground=[task.get(k) for k in ('input','output','ground')]
    if not all(n in graph['nets'] for n in (drive,probe,ground)) or ground in (drive,probe):
        raise ValueError('请选择输入、输出和独立的参考地节点')
    mode=task.get('analysis','ac')
    if mode not in ('ac','tran','dc'): raise ValueError('未知分析类型')
    def number(key,default,lo,hi):
        v=float(task.get(key,default))
        if not math.isfinite(v) or not lo<=v<=hi: raise ValueError(key+' 超出范围')
        return v
    nodes={n:f'n{i}' for i,n in enumerate(graph['nets'])}
    nodes[ground]='0'
    bias=number('bias',0,-1000,1000)
    excitation=f'DC {bias:g} AC 1'
    if mode=='tran':
        hz=number('hz',1000,.01,1e9)
        amp=number('amplitude',1,0,1000)
        cycles=number('cycles',3,1,20)
        period=1/hz
        if task.get('wave','sin')=='pulse':
            excitation=f'PULSE({bias-amp:g} {bias+amp:g} 0 {period/1000:g} {period/1000:g} {period*.499:g} {period:g})'
        elif task.get('wave','sin')=='sin':
            excitation=f'SIN({bias:g} {amp:g} {hz:g})'
        else:raise ValueError('请选择正弦或脉冲激励')
        command=f'tran {period/200:.12g} {period*cycles:.12g} 0 {period/200:.12g}'
    elif mode=='dc':
        low=number('dc_start',0,-1000,1000);high=number('dc_stop',5,-1000,1000)
        if low>=high: raise ValueError('扫描终值应大于起值')
        command=f'dc Vtest {low:.12g} {high:.12g} {(high-low)/400:.12g}'
    else:
        start=number('start',10,1e-6,1e12);stop=number('stop',1e5,1e-6,1e12)
        if start>=stop: raise ValueError('请检查扫频范围')
        command=f'ac dec 100 {start:.12g} {stop:.12g}'
    lines=['Schematic Lab '+mode,f'Vtest {nodes[drive]} 0 {excitation}']
    supply=task.get('supply','')
    volts=None
    seen={ground,drive}
    if supply:
        if supply not in nodes or supply in seen:raise ValueError('供电节点与输入、地应互相独立')
        volts=number('supply_V',5,-1000,1000)
        lines.append(f'Vsupply {nodes[supply]} 0 DC {volts:g}')
        seen.add(supply)
    neighbours={n:set() for n in nodes}
    models={}
    bound_pins={}
    currents=[]
    named_parameters={}
    for i,p in enumerate(graph['parts']):
        kind=p['kind']; pins=p['nets']
        if p.get('pending_roles'):
            mapping=task.get('pin_mapping',{}).get(p['id'],[])
            required=p['pending_roles']
            if sorted(mapping)!=sorted(required):
                raise ValueError(p['ref']+' 请按手册指定每个引脚角色且勿重复')
            pins=[pins[mapping.index(role)] for role in required]
        bound_pins[p['id']]=pins
        spice_id=kind+str(i+1)
        if kind in ('R','C'):
            try: value=magnitude(task.get('values',{}).get(p['id'],p['value']),kind)
            except ValueError as exc: raise ValueError(p['ref']+'：'+str(exc)) from exc
            parameters=f'{value:.15g}'
        elif kind in ('D','Q'):
            model=p['value']
            generated=p.get('generated')
            if not generated and model_kind(model)!=kind: raise ValueError('模型未验证 '+model)
            if model not in models:
                source=generated['native'] if generated else (CATALOG[model]['card'] if model in CATALOG else (Path(__file__).parent/'models'/(model+'.lib')).read_text('latin1').splitlines())
                card=[line for line in source if line.lower().split()[:1]==['.model'] or line.startswith('+')]
                # Separate instances of differently sourced models with the same vendor identifier.
                identifier='DEV'+str(len(models)+1)
                card[0]='.model '+identifier+' '+card[0].split(None,2)[2]
                models[model]=card
                named_parameters[model]=identifier
            parameters=named_parameters[model]
            for param in ([] if kind=='D' else ['ic','ib']):
                currents.append((p['ref']+'.'+param.upper(),'@'+spice_id.lower()+'['+param+']'))
        elif kind in ('U','M'):
            model=p['value']
            if model not in EDUCATIONAL_MODELS or EDUCATIONAL_MODELS[model][0]!=kind:
                raise ValueError(p['ref']+' 缺少该器件类型的教学模型')
            if len(pins)!=len(EDUCATIONAL_MODELS[model][2]):
                raise ValueError(p['ref']+' 引脚数量与教学模型不匹配')
            name,card=TEACHING_DECKS[model]
            models[model]=card
            if kind=='U':
                # This first powered workflow intentionally has one explicit positive source.
                _,_,vp,vn,_=pins
                if volts is None or not 2<=volts<=15 or vp!=supply or vn!=ground:
                    raise ValueError(p['ref']+'：VP 接所选 2–15 V 正电源，VN 接所选参考地')
                spice_id='X'+str(i+1)
                parameters=name
            else:
                parameters=name+' W=10u L=10u'
        elif kind=='X' and p.get('generated'):
            generated=p['generated']
            parameters=generated['name'];models[parameters]=generated['subckt']
        else:raise ValueError('缺少模型 '+p['ref'])
        spice_pins=[nodes[n] for n in pins]
        if kind in ('D','M') and mode!='ac':
            # A zero-volt probe measures signed current entering the anode/drain terminal.
            sense=f'vsense{i+1}'
            terminal_node=f'da{i+1}'
            lines.append(f'{sense} {spice_pins[0]} {terminal_node} 0')
            spice_pins[0]=terminal_node
            currents.append((p['ref']+'.ID',sense+'#branch'))
        lines.append(' '.join([spice_id,*spice_pins,parameters]))
        for n in pins:neighbours[n].update(pins)
    for card in models.values():lines.extend(card)
    if mode!='ac' and currents:
        lines.append('.save all '+' '.join(v for _,v in currents))
    queue=list(seen)
    while queue:
        fresh=neighbours[queue.pop()]-seen
        seen.update(fresh);queue.extend(fresh)
    if set(nodes)-seen: raise ValueError('发现浮空网络：'+', '.join(sorted(set(nodes)-seen)))
    lines+=['.'+command,'.end']
    names=['time' if mode=='tran' else 'v-sweep' if mode=='dc' else 'frequency']
    names.extend([nodes[drive],nodes[probe]])
    if mode!='ac':
        names.extend(v for _,v in currents)
        for part in graph['parts']:
            if part['kind'] in ('Q','M','U'):names.extend(nodes[n] for n in bound_pins[part['id']] if n!=ground)
    vectors,logs=solve_deck(lines,set(names))
    vector=vectors.__getitem__
    if mode!='ac':
        axis=vector('time' if mode=='tran' else 'v-sweep')
        series=[('输入','V',vector(nodes[drive])),('输出','V',vector(nodes[probe]))]
        series.extend((label,'mA',[x*1000 for x in vector(v)]) for label,v in currents)
        def terminal(net):
            return [0j]*len(axis) if net==ground else vector(nodes[net])
        for part in graph['parts']:
            terminals=bound_pins[part['id']]
            kind=part['kind']
            coordinates={'Q':(('VCE',0,2),('VBE',1,2)),
                         'M':(('VDS',0,2),('VGS',1,2)),
                         'U':(('VDIFF',0,1),('VSUPPLY',2,3))}
            for suffix,pos,neg in coordinates.get(kind,()):
                series.append((part['ref']+'.'+suffix,'V',[a-b for a,b in zip(terminal(terminals[pos]),terminal(terminals[neg]))]))
        if len(axis)<2 or any(len(vals)!=len(axis) for _,_,vals in series):
            raise ValueError('有效波形长度不足')
        samples=[[x.real,*[vals[i].real for _,_,vals in series]] for i,x in enumerate(axis)]
        if not all(math.isfinite(v) for row in samples for v in row):raise ValueError('波形包含无效值')
        return dict(analysis=mode,samples=samples,channels=[{'name':label,'unit':unit} for label,unit,_ in series],
                    columns=['time_s' if mode=='tran' else 'drive_V']+[label+'_'+unit for label,unit,_ in series],
                    netlist='\n'.join(lines),nodes=nodes,log=logs)
    freq=vector('frequency');vin=vector(nodes[drive]);vout=vector(nodes[probe])
    data=[[f.real,20*math.log10(max(abs(y/x),1e-30)),x.real,x.imag,y.real,y.imag] for f,x,y in zip(freq,vin,vout)]
    if len(data)<2 or any(not math.isfinite(v) for row in data for v in row):raise ValueError('有效频点不足')
    target=data[0][1]-10*math.log10(2)
    crossings=[]
    for (f1,y1,*_), (f2,y2,*_) in zip(data,data[1:]):
        if y1>target>=y2:
            crossings.append(f1*(f2/f1)**((target-y1)/(y2-y1)))
    plateau=[row[1] for row in data if row[0]<=freq[0].real*2]
    fc=crossings[0] if len(crossings)==1 and len(plateau)>=3 and max(plateau)-min(plateau)<0.1 and all(b[1]<=a[1]+1e-6 for a,b in zip(data,data[1:])) else None
    return dict(samples=data,cutoff=fc,netlist='\n'.join(lines),nodes=nodes,log=logs)

if __name__=='__main__':
    try: result=run(json.load(sys.stdin))
    except Exception as exc: result={'error':str(exc)}
    print(json.dumps(result,allow_nan=False))
