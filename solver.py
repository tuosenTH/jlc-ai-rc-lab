"""ngspice shared-library worker. Inputs translated to fresh ASCII SPICE identifiers."""
import ctypes as c
from collections import defaultdict
import json
import math
import os
import re
import sys
from threading import Lock
from pathlib import Path
from circuit import magnitude, CATALOG, EDUCATIONAL_MODELS, model_roles, model_kind, model_card_path
from instrument_sources import build_sources

# Constant decks. No netlist elements or code come from the project; an exact lookup
# selects the model and user node names have already been translated to ASCII IDs.
TEACHING_DECKS={
    'GENERIC-SI-DIODE':('TEACH_D',('.model TEACH_D D (IS=1e-14 N=1 RS=1)',)),
    'GENERIC-NPN-1':('TEACH_NPN',('.model TEACH_NPN NPN (IS=1e-14 BF=180 BR=5 VAF=80)',)),
    'GENERIC-PNP-1':('TEACH_PNP',('.model TEACH_PNP PNP (IS=1e-14 BF=180 BR=5 VAF=80)',)),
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

# The DLL owns one process-wide callback. Keep it alive and never run an old
# batch after another caller has reinitialised the native interpreter.
_native_lock = Lock()
_active_callback = None


def _open_library(send_data=None, send_init=None):
    global _active_callback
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
    if lib.ngSpice_Init(message,None,None,send_data,send_init,None,None): raise ValueError('ngspice 初始化失败')
    _active_callback=message
    return lib,logs,message


def solve_deck(lines,names):
    with _native_lock:
        lib,logs,callback=_open_library()
        result=_run_deck(lib,logs,lines,names)
        if lines and lines[0]=='RC Lab static operating point' and lines[-2:]==['.op','.end']:
            _release_static(lib,logs)
        return result


def _release_static(lib,logs):
    # Vectors have been copied to Python before destroying the single .op plot.
    for command in (b'destroy $curplot', b'remcirc'):
        start=len(logs)
        if lib.ngSpice_Command(command) or any('stderr error' in s.lower() for s in logs[start:]):
            raise ValueError('清理 ngspice 工作点失败，已停止复用该批次。')


def _run_deck(lib,logs,lines,names):
    # KiCad ships SPICE2 polynomial controlled sources as a separate code model.
    # Load only the companion module from the installed solver, never from an upload.
    if any(re.search(r"\bpoly\s*\(", line, re.I) for line in lines):
        path = Path(lib._name)
        choices = (path.parent.parent/'lib/ngspice/spice2poly.cm', path.parent/'spice2poly.cm')
        module = next((p for p in choices if p.is_file()), None)
        if module is None:
            raise ValueError('模型需要 ngspice 的 spice2poly.cm，请安装配套的 XSPICE 组件')
        local = str(module)
        if ' ' in local and os.name == 'nt':
            buf = c.create_unicode_buffer(32768)
            if c.windll.kernel32.GetShortPathNameW(local, buf, len(buf)):
                local = buf.value
        command = 'codemodel '+Path(local).as_posix()
        if lib.ngSpice_Command(command.encode()) or any('stderr error' in s.lower() for s in logs):
            raise ValueError('无法加载与当前 ngspice 匹配的 spice2poly.cm')
    deck=(c.c_char_p*(len(lines)+1))(*(line.encode('ascii') for line in lines),None)
    if lib.ngSpice_Circ(deck) or lib.ngSpice_Command(b'run'): raise ValueError('求解失败：'+' '.join(logs[-4:]))
    if any('singular matrix' in s.lower() or 'aborted' in s.lower() or 'stderr error' in s.lower() for s in logs):raise ValueError('求解器异常：'+' '.join(logs[-8:]))
    def vector(name):
        ptr=lib.ngGet_Vec_Info(name.encode())
        if not ptr:raise ValueError('求解器没有返回 '+name)
        v=ptr.contents
        return [complex(v.complex[i].real,v.complex[i].imag) if v.complex else complex(v.real[i],0) for i in range(v.length)]
    # ngspice prints elapsed-time-dependent carriage-return progress while sweeping.
    # Keep diagnostics, solver identity and row counts stable across repeatable review runs.
    logs=[s for s in logs if not re.fullmatch(r'\s*(?:stdout\s+)?Reference value\s*:\s*[-+0-9.eE]+\s*',s)]
    return {name:vector(name) for name in names}, logs

class StaticBatch:
    """Reuse one native interpreter in a serial DC-only worker. Retain no previous circuit or plot."""
    def __init__(self):
        with _native_lock:
            self.lib,self.logs,self.callback=_open_library()
        self.runs=0
        self.closed=False

    def __call__(self,lines,names):
        with _native_lock:
            if self.callback is not _active_callback:
                self.closed=True
            if self.closed:
                raise ValueError('该批次已结束，请重新计算。')
            return self._point(lines,names)

    def _point(self,lines,names):
        # The LDO compiler appends exactly these two constant cards before .op.
        # Keep arbitrary directives, additional analyses and misplaced cards out.
        stop=-2
        if isinstance(lines,list) and len(lines)>=6 and lines[-3]=='.temp 25':
            from designlab.ldo_curves import DC_OPTIONS
            if lines[-4]==DC_OPTIONS:
                stop=-4
        if (not isinstance(lines, list) or len(lines)<4 or lines[0]!='RC Lab static operating point'
                or lines[-2:]!=['.op','.end'] or any(
                    not isinstance(line,str) or not line or line[0] not in 'vVRIFBE'
                    or not line.isascii() or not line.isprintable() for line in lines[1:stop])):
            raise ValueError('该批次只接受内部生成的单点直流网表。')
        self.logs.clear()
        try:
            data,log=_run_deck(self.lib,self.logs,lines,names)
            _release_static(self.lib,self.logs)
        except Exception:
            # A failed load may have left ngspice on a prior circuit. Never recycle its vectors.
            self.closed=True
            raise
        self.runs+=1
        return data,log


def parse_meters(raw,graph):
    """Validate one small explicit instrument list; never use user strings in SPICE cards."""
    if not isinstance(raw,list) or len(raw)>8:raise ValueError('最多允许 8 个仪表')
    parts={p['id']:p for p in graph['parts']}
    names=set();meters=[]
    for item in raw:
        if not isinstance(item,dict):raise ValueError('无效的仪表设置')
        key=item.get('id');kind=item.get('type')
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,23}',key) or key in names:
            raise ValueError('仪表编号必须唯一，使用字母、数字、横线或下划线')
        names.add(key)
        meter=dict(id=key,type=kind)
        if kind in ('voltage','power'):
            plus=item.get('plus');minus=item.get('minus')
            if not isinstance(plus,str) or not isinstance(minus,str) or plus not in graph['nets'] or minus not in graph['nets']:
                raise ValueError(key+'：请选择有效的电压表正、负节点')
            meter.update(plus=plus,minus=minus)
        if kind in ('current','power'):
            part=item.get('part');pin=item.get('pin')
            if not isinstance(part,str) or part not in parts or type(pin) is not int or not 0<=pin<len(parts[part]['nets']):
                raise ValueError(key+'：请选择有效的元件引脚')
            meter.update(part=part,pin=pin)
        if kind=='wire-current':
            index=item.get('wire')
            if type(index) is not int:raise ValueError(key+'：请选择有效的导线段')
            meter['wire']=index
        if kind not in ('voltage','current','supply','power','wire-current'):raise ValueError(key+'：无效的仪表类型')
        meters.append(meter)
    return meters

def wire_cut(graph,index,sources):
    """Prove a bridge of one raw wire segment, preserving the parser's point-contact rules.
    
    The existing SPICE circuit collapses ideal nets. Instead of inventing an ideal-wire
    current, identify one unique terminal island and sum its actual entering currents.
    The side nearest wire.b has + sign, while the side nearest wire.a has - sign.
    """
    if 'wire_named_anchors' not in graph or 'wire_power_anchors' not in graph:
        return None,'请重新导入工程或重开样例，读取导线连接关系后再测。'
    wires=graph['wires']
    if not 0<=index<len(wires):return None,'此导线已不存在，请重新点选。'
    wire=wires[index];net=wire['net']
    a,b=tuple(wire['a']),tuple(wire['b'])
    if a==b:return None,'该导线没有可测量的长度。'
    selected=[(i,tuple(w['a']),tuple(w['b'])) for i,w in enumerate(wires) if w['net']==net]
    pins=[((p['id'],j),tuple(pt)) for p in graph['parts']
          for j,(n,pt) in enumerate(zip(p['nets'],p['pins'])) if n==net]
    anchors={tuple(point) for point in graph['wire_named_anchors'].get(net,[])}
    powered={tuple(point) for point in graph['wire_power_anchors'].get(net,[])}
    points=anchors|powered|{pt for _,pt in pins}|{p for _,u,v in selected for p in (u,v)}
    def on_segment(p,u,v):
        return (min(u[0],v[0])<=p[0]<=max(u[0],v[0]) and min(u[1],v[1])<=p[1]<=max(u[1],v[1])
                and abs((p[0]-u[0])*(v[1]-u[1])-(p[1]-u[1])*(v[0]-u[0]))<1e-6)
    def connect(adj,u,v):
        adj[u].add(v);adj[v].add(u)
    def travel(adj,start):
        visited={start};front=[start]
        while front:
            new=adj[front.pop()]-visited
            visited.update(new);front.extend(new)
        return visited
    physical=defaultdict(set);cut=defaultdict(set)
    for wire_id,u,v in selected:
        if u==v:continue
        contacts=[pt for pt in points if on_segment(pt,u,v)]
        if wire_id==index and len(contacts)>2:
            return None,'这段线中途还有引脚或分支，段内电流并不唯一；请选择邻近不跨接点的短线段。'
        dx=v[0]-u[0];dy=v[1]-u[1]
        contacts.sort(key=lambda pt:(pt[0]-u[0])*dx+(pt[1]-u[1])*dy)
        for p,q in zip(contacts,contacts[1:]):
            connect(physical,p,q)
            if wire_id!=index:connect(cut,p,q)
    def short_all(adj,locs):
        if not locs:return
        hub=min(locs)
        for p in locs-{hub}:connect(adj,hub,p)
    # The same wire NET field can occur repeatedly along an already-continuous trace;
    # those labels have no second physical conductor. Real named islands and repeated
    # global power symbols can provide parallel ideal paths and must not be ignored.
    if anchors:
        original_island=travel(physical,min(anchors))
        if anchors-original_island:short_all(cut,anchors)
    if len(powered)>1:short_all(cut,powered)
    left=travel(cut,a)
    if b in left:return None,'此处有并行理想导线、回路或同名端口旁路，无法唯一分配这段导线的电流。'
    right=travel(cut,b)
    def side(pt):
        if pt in left:return -1
        if pt in right:return 1
        return 0
    branches={-1:[],1:[]}
    for terminal,point in pins:
        bank=side(point)
        if not bank:return None,'同一网络有不能定位到此段两侧的引脚；无法唯一测量。'
        branches[bank].append(('pin',terminal,bank))
    # Legacy excitations and placed sources attach to a logical net. An explicit
    # connector/label can witness their physical side; a bare name cannot.
    for name,plus,minus in sources:
        for term,sign in ((plus,1),(minus,-1)):
            if term!=net:continue
            candidates=powered or anchors
            banks={side(point) for point in candidates}
            if len(banks)!=1 or 0 in banks:
                return None,'该网络电源或激励在导线两侧都有可能接入，无法确定这段电流。'
            bank=next(iter(banks))
            branches[bank].append(('source',name,sign*bank))
    # Minimize added series sensors without changing the inferred direction.
    measured=min((branches[1],branches[-1]),key=len)
    return measured,None

def meter_rows(item,axis,xs,values,note=None):
    if not xs or any(len(data)!=len(xs) for _,_,data in values):
        raise ValueError(item['id']+'：仪表波形长度不一致')
    series=[[x,*[v[i] for _,_,v in values]] for i,x in enumerate(xs)]
    if not all(math.isfinite(v) for row in series for v in row):
        raise ValueError(item['id']+'：仪表读数包含无效值')
    result=dict(id=item['id'],type=item['type'],axis=axis,point=xs[-1],
                readings=[dict(name=n,unit=u,value=v[-1],min=min(v),max=max(v)) for n,u,v in values],series=series)
    if note:result['note']=note
    return result

def meter_values(meters,mode,nodes,supply,using_generic_u,probes,vectors,lines,drive,axis_name,xname,wire_plans,source_vectors):
    if not meters:return []
    xs=[v.real for v in vectors[xname]]
    analog_note='教学运放/比较器内部供电电流及输出级功耗没有建模。' if using_generic_u else ''
    def net_voltage(vectors,net,size):
        return [0j]*size if nodes[net]=='0' else vectors[nodes[net]]
    def delivered(vectors,size):
        voltage=[x.real for x in net_voltage(vectors,supply,size)]
        current=[-x.real for x in vectors['vsupply#branch']]  # SPICE source uses passive sign
        return [('电源电压','V',voltage),('输出电流','A',current),
                ('输出功率','W',[v*i for v,i in zip(voltage,current)])]
    # Keep AC response and its reported netlist intact. Compute DC OP once for all PMs.
    op=None
    if mode=='ac' and supply and any(m['type']=='supply' for m in meters):
        try:op,_=solve_deck([*lines[:-2],'.op','.end'],{nodes[supply],'vsupply#branch'})
        except ValueError:pass
    results=[]
    for item in meters:
        kind=item['type']
        if kind=='supply':
            if not supply or (mode=='ac' and op is None):
                note='请在测试条件中选择独立供电节点及电源电压。' if not supply else '本次直流工作点不可用；未报告 AC 瞬时功率。'
                results.append(dict(id=item['id'],type=kind,axis='operating_point',point=None,readings=[],series=[],note=note))
            elif mode=='ac':
                results.append(meter_rows(item,'operating_point',[0.0],delivered(op,1),
                    '交流扫频下显示偏置直流工作点；电流、功率以电源向外送出为正。'+analog_note))
            else:
                results.append(meter_rows(item,axis_name,xs,delivered(vectors,len(xs)),
                    '电流、功率以电源向电路送出为正。'+analog_note))
            continue
        if kind=='power':
            if mode=='ac':
                results.append(dict(id=item['id'],type=kind,axis='frequency_Hz',point=None,readings=[],series=[],
                                    note='负载表显示瞬时/直流功率，请使用瞬态或直流扫描；未从小信号幅值推算功率。'))
            else:
                a=net_voltage(vectors,item['plus'],len(xs));b=net_voltage(vectors,item['minus'],len(xs))
                i=vectors[probes[item['part'],item['pin']]]
                p=[(vp.real-vn.real)*amps.real for vp,vn,amps in zip(a,b,i)]
                results.append(meter_rows(item,axis_name,xs,[('功率','W',p)],
                    '功率＝（正节点 − 负节点）× 流入所选引脚的电流。电压和电流必须取自同一负载才可解释为其耗散。'))
            continue
        if kind=='wire-current':
            terms,note=wire_plans[item['id']]
            if terms is None:
                results.append(dict(id=item['id'],type=kind,axis=axis_name,point=None,readings=[],series=[],note=note))
                continue
            values=[0j]*len(xs)
            for term_kind,key,sign in terms:
                observed=vectors[probes[key] if term_kind=='pin' else source_vectors[key]]
                values=[x+sign*y for x,y in zip(values,observed)]
            label,unit,sense='导线电流','A','正值沿所选线段 a → b；由这段导线一侧的实际电流按基尔霍夫定律求和。'
        elif kind=='voltage':
            a=net_voltage(vectors,item['plus'],len(xs));b=net_voltage(vectors,item['minus'],len(xs))
            values=[x-y for x,y in zip(a,b)];label,unit,sense='电压','V','电压取正节点减负节点。'
        else:
            values=vectors[probes[item['part'],item['pin']]]
            label,unit,sense='支路电流','A','电流正值表示流入选定引脚。'
        if mode=='ac':
            reference=vectors[nodes[drive]]
            phase=[math.degrees(math.atan2(rot.imag,rot.real)) if abs(rot)>1e-30 else 0.0
                   for v,r in zip(values,reference) for rot in (v*r.conjugate()/abs(r),)]
            readings=[(label+'幅值',unit,[abs(v) for v in values]),('相位','°',phase)]
            sense+='相位以所选输入节点为参考；读数默认取末频点。'
        else:
            readings=[(label,unit,[v.real for v in values])]
        results.append(meter_rows(item,axis_name,xs,readings,sense))
    return results

def run(task, *, build_ac_only=False):
    graph=task['graph']
    if task.get('analysis')=='pcb_trace':
        from pcb_trace import execute
        return execute(graph,task['trace'])
    if 'matrix' in task:
        from analysis_plan import simulate_matrix
        return simulate_matrix(task)
    if 'bench_d' in task:
        from d_faults import run_d
        return run_d(task,graph)
    if 'bench_analysis' in task:
        from c_analysis import run_analysis
        return run_analysis(task,graph)
    if 'bench_lab' in task:
        from instrument_lab import run_lab
        return run_lab(task,graph)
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
    meters=parse_meters(task.get('meters',[]),graph)
    probes={(m['part'],m['pin']):None for m in meters if m['type']=='current' or (m['type']=='power' and mode!='ac')}
    source_mode=task.get('source_mode','add')
    if source_mode not in ('add','replace'):raise ValueError('独立激励模式需为 add 或 replace')
    legacy_drive=source_mode=='add'
    time_axis={'tran':('time_s','time'),'dc':('drive_V','v-sweep'),'ac':('frequency_Hz','frequency')}
    duration=0.0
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
        duration=number('tran_stop',period*cycles,1e-12,2000) if 'tran_stop' in task else period*cycles
        step=number('tran_step',period/200,1e-15,duration) if 'tran_step' in task else min(period/200,duration/100)
        if 'tran_step' not in task and 'tran_stop' not in task:step=period/200
        if ('tran_step' in task or 'tran_stop' in task) and duration/step>20000:
            raise ValueError('自定时域最多允许 20,000 个输出步长；请缩短时间或增大步长')
        command=f'tran {step:.12g} {duration:.12g} 0 {step:.12g}'
    elif mode=='dc':
        low=number('dc_start',0,-1000,1000);high=number('dc_stop',5,-1000,1000)
        if low>=high: raise ValueError('扫描终值应大于起值')
        command=None
    else:
        start=number('start',10,1e-6,1e12);stop=number('stop',1e5,1e-6,1e12)
        if start>=stop: raise ValueError('请检查扫频范围')
        command=f'ac dec 100 {start:.12g} {stop:.12g}'
    lines=['Schematic Lab '+mode]
    supply=task.get('supply','')
    volts=None
    seen={ground}
    legacy_pairs=set()
    if legacy_drive:
        lines.append(f'Vtest {nodes[drive]} 0 {excitation}')
        legacy_pairs.add(frozenset((drive,ground)))
        seen.add(drive)
    rails={}
    if supply:
        if supply not in nodes or supply in seen:raise ValueError('供电节点与输入、地应互相独立')
        volts=number('supply_V',5,-1000,1000)
        lines.append(f'Vsupply {nodes[supply]} 0 DC {volts:g}')
        seen.add(supply)
        legacy_pairs.add(frozenset((supply,ground)))
        rails[supply]=volts
    placed=build_sources(task.get('sources',[]),nodes,mode,duration,legacy_pairs)
    if not legacy_drive and not placed:raise ValueError('关闭内置输入后，至少添加一个独立信号源')
    if mode=='ac' and not legacy_drive and not any(p.ac for p in placed):
        raise ValueError('交流扫频需至少一个独立源的小信号 AC 幅值非零')
    if mode=='dc':
        key=task.get('sweep_source')
        sweep=next((p for p in placed if p.id==key),None) if key is not None else None
        if key is not None and not sweep:raise ValueError('请选择一个有效的独立源进行直流扫描')
        if not legacy_drive and sweep is None:raise ValueError('请选择用于直流扫描的独立源')
        target=sweep.name if sweep else 'Vtest'
        if sweep and sweep.type=='current':time_axis['dc']=('drive_A','i-sweep')
        command=f'dc {target} {low:.12g} {high:.12g} {(high-low)/400:.12g}'
    axis_name,axis_vector=time_axis[mode]
    sources=[(p.name,p.plus,p.minus) for p in placed]
    source_vectors={'Vtest':'vtest#branch','Vsupply':'vsupply#branch'}
    if legacy_drive:sources.append(('Vtest',drive,ground))
    if supply:sources.append(('Vsupply',supply,ground))
    wire_plans={};placed_probes=set()
    for m in meters:
        if m['type']!='wire-current':continue
        terms,note=wire_cut(graph,m['wire'],sources)
        if terms is not None:
            pin_keys={key for what,key,_ in terms if what=='pin'}
            if len(pin_keys|set(probes))>128:
                terms,note=None,'当前导线需要的内部测量点过多；请先减少同时测量的仪表。'
            else:
                for key in pin_keys:probes.setdefault(key,None)
                placed_probes.update(key for what,key,_ in terms if what=='source')
        wire_plans[m['id']]=(terms,note)
    neighbours={n:set() for n in nodes}
    for source in placed:
        if source.name in placed_probes:
            if source.type=='voltage':
                source_vectors[source.name]=source.name.lower()+'#branch'
                lines.extend(source.deck(nodes).splitlines())
            else:
                # ngspice does not supply the vector of all waveform current-source models
                # uniformly, so sense their plus terminal with a zero-volt series probe.
                synthetic='wire'+source.name.lower()
                sense='vsense'+synthetic
                lines.append(f'{sense} {nodes[source.plus]} {synthetic} 0')
                lines.extend(source.deck(nodes|{source.plus:synthetic}).splitlines())
                source_vectors[source.name]=sense+'#branch'
        else:
            lines.extend(source.deck(nodes).splitlines())
        neighbours[source.plus].add(source.minus)
        neighbours[source.minus].add(source.plus)
        if source.type=='voltage' and source.kind=='dc' and not source.ac and source.id!=task.get('sweep_source'):
            if source.minus==ground:rails[source.plus]=source.dc
            elif source.plus==ground:rails[source.minus]=-source.dc
    from designlab.operating import identify_all,from_nets,ORDER,LDO,ZENER
    requirements=task.get('operating_conditions',{})
    if not isinstance(requirements,dict) or set(requirements)-{p['id'] for p in graph['parts']}:
        raise ValueError('工况要求中的位号实例不存在。')
    watched=[]
    models={}
    bound_pins={}
    currents=[]
    named_parameters={}
    from device_params import validate_model,amend_card
    plan=task.get('param_overrides',{})
    if not isinstance(plan,dict) or any(k not in {p['id'] for p in graph['parts']} for k in plan):
        raise ValueError('找不到要修改参数的元件')
    for i,p in enumerate(graph['parts']):
        if p['id'] in plan:
            # Browser-side changes override only this instance, never the cached graph.
            p={**p,'sim_params':validate_model(p,plan[p['id']])}
        elif p.get('sim_params'):
            p={**p,'sim_params':validate_model(p,p['sim_params'])}
        overrides=p.get('sim_params') or {}
        kind=p['kind']; pins=p['nets']
        physical_order=list(range(len(pins)))
        if p.get('pending_roles'):
            mapping=task.get('pin_mapping',{}).get(p['id'],[])
            required=p['pending_roles']
            if sorted(mapping)!=sorted(required):
                raise ValueError(p['ref']+' 请按手册指定每个引脚角色且勿重复')
            physical_order=[mapping.index(role) for role in required]
            pins=[pins[j] for j in physical_order]
        bound_pins[p['id']]=pins
        if kind=='TERMINAL':
            if any(k[0]==p['id'] for k in probes):
                raise ValueError(p['ref']+' 是无源外部端子，不会自行产生电流；请改测导线或外接负载。')
            continue
        spice_id=kind+str(i+1)
        if kind in ('R','C'):
            try: value=magnitude(task.get('values',{}).get(p['id'],p['value']),kind)
            except ValueError as exc: raise ValueError(p['ref']+'：'+str(exc)) from exc
            parameters=f'{value:.15g}'
        elif kind in ('D','Q'):
            model=p['value']
            generated=p.get('generated')
            if not generated and model_kind(model)!=kind: raise ValueError('模型未验证 '+model)
            if generated:
                source=generated['native']
            elif model in TEACHING_DECKS:
                source=TEACHING_DECKS[model][1]
            elif CATALOG.get(model, {}).get('card'):
                source=CATALOG[model]['card']
            else:
                try:
                    source=model_card_path(model).read_text('latin1').splitlines()
                except FileNotFoundError:
                    raise ValueError(f'{p["ref"]} 已识别 {model}，当前安装缺少对应仿真模型') from None
            variant=(model,tuple(source),tuple(sorted(overrides.items())))
            if variant not in models:
                card=[line for line in source if line.lower().split()[:1]==['.model'] or line.startswith('+')]
                if not card or not card[0].lower().startswith('.model '):
                    raise ValueError(f'{p["ref"]} 的模型卡格式无效')
                # Separate instances of differently sourced models with the same vendor identifier.
                identifier='DEV'+str(len(models)+1)
                card[0]='.model '+identifier+' '+card[0].split(None,2)[2]
                if model in TEACHING_DECKS and overrides:
                    from dynamic_models import enhanced
                    models[variant],_=enhanced(model,identifier,overrides)
                else:
                    models[variant]=amend_card(card,overrides)
                named_parameters[variant]=identifier
            parameters=named_parameters[variant]
            for param in ([] if kind=='D' else ['ic','ib']):
                currents.append((p['ref']+'.'+param.upper(),'@'+spice_id.lower()+'['+param+']'))
        elif kind in ('U','M'):
            model=p['value']
            if model not in EDUCATIONAL_MODELS or EDUCATIONAL_MODELS[model][0]!=kind:
                raise ValueError(p['ref']+' 缺少该器件类型的教学模型')
            if len(pins)!=len(EDUCATIONAL_MODELS[model][2]):
                raise ValueError(p['ref']+' 引脚数量与教学模型不匹配')
            name,card=TEACHING_DECKS[model]
            if overrides:
                name=('MOSINST' if kind=='M' else 'OPINST')+str(i+1)
                # Stamp capacitances after the current sensors have been inserted.
            else: models[model]=card
            if kind=='U':
                # This first powered workflow intentionally has one explicit positive source.
                _,_,vp,vn,_=pins
                if not 2<=rails.get(vp,0)<=15 or vn!=ground:
                    raise ValueError(p['ref']+'：VP 接独立的 2–15 V 恒定正电源，VN 接所选参考地')
                spice_id='X'+str(i+1)
                parameters=name
            else:
                parameters=name+' W=10u L=10u'
        elif kind=='Z':
            parameters=None
        elif kind=='CONTACT':
            from contact_models import contact_deck
            setting=str(task.get('values',{}).get(p['id'],p['model_setting']))
            ports,body=contact_deck(p,setting,mode,p.get('sequence'))
            spice_id='X'+str(i+1)
            parameters='RC_CONTACT_'+str(i+1)
            models[parameters]=['.subckt '+parameters+' '+' '.join(ports),*body,'.ends '+parameters]
        elif kind=='X' and p.get('generated'):
            generated=p['generated']
            parameters=generated['name'];models[parameters]=generated['subckt']
            if generated.get('switch_control'):
                setting=str(task.get('values',{}).get(p['id'],p.get('model_setting','0'))).strip()
                if setting not in ('0','1'):raise ValueError(p['ref']+' 按键状态必须为 0（松开）或 1（按下）')
                parameters+=' PRESSED='+setting
        else:raise ValueError('缺少模型 '+p['ref'])
        spice_pins=[nodes[n] for n in pins]
        actual=p if not p.get('pending_roles') else dict(p,nets=pins,pin_roles=p['pending_roles'])
        specs=identify_all(actual,requirements.get(p['id'])) if mode!='ac' else []
        monitor=None
        if specs:
            watched.extend(specs)
            spec=specs[0]
            if spec['kind'] in ZENER:
                monitor=spec['pins']['positive']
            elif spec['kind'] in LDO:
                monitor=spec['pins']['output']
        for j,original in enumerate(physical_order):
            implicit=kind in ('D','M') and j==0 and mode!='ac'
            meter_key=(p['id'],original)
            if not implicit and meter_key not in probes and monitor!=j:continue
            # Put only one zero-volt meter source in series with each selected terminal.
            # This leaves its original node voltage and any existing sensor unchanged.
            sense=f'vsense{i+1}' if implicit else f'vamm{i+1}p{j+1}'
            terminal_node=f'da{i+1}' if implicit else f'amm{i+1}p{j+1}'
            lines.append(f'{sense} {spice_pins[j]} {terminal_node} 0')
            spice_pins[j]=terminal_node
            if implicit:currents.append((p['ref']+'.ID',sense+'#branch'))
            if meter_key in probes:probes[meter_key]=sense+'#branch'
            if monitor==j:
                spec['current_vector']=sense+'#branch'
        if overrides and kind in ('U','M'):
            from dynamic_models import enhanced
            models[name],caps=enhanced(model,name,overrides,spice_pins)
            lines.extend(caps)
        if kind=='Z':
            from stock_devices import stamp
            lines.extend(stamp(p,i+1,spice_pins,str(task.get('values',{}).get(p['id'],p.get('model_setting',''))),mode))
        else:
            lines.append(' '.join([spice_id,*spice_pins,parameters]))
        if kind=='CONTACT' and p.get('contact')=='dual':
            for pair in ('12','34'):
                a,b=[pins[p['pin_numbers'].index(n)] for n in pair]
                neighbours[a].add(b)
                neighbours[b].add(a)
        else:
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
    names=[axis_vector]
    names.extend([nodes[drive],nodes[probe]])
    if mode!='ac':
        names.extend(v for _,v in currents)
        for part in graph['parts']:
            if part['kind'] in ('Q','M','U'):names.extend(nodes[n] for n in bound_pins[part['id']] if n!=ground)
    for m in meters:
        if m['type']=='voltage' or (m['type']=='power' and mode!='ac'):
            names.extend(nodes[n] for n in (m['plus'],m['minus']) if nodes[n]!='0')
        elif m['type']=='supply' and supply and mode!='ac':names.extend([nodes[supply],'vsupply#branch'])
    for spec in watched:
        names.extend(nodes[n] for n in spec['nets'].values() if n is not None and n!=ground)
        if spec.get('current_vector'):
            names.append(spec['current_vector'])
    names.extend(probes.values())
    names.extend(source_vectors[name] for name in placed_probes)
    if build_ac_only and mode=='ac':
        return {'netlist':'\n'.join(lines),'nodes':nodes}
    vectors,logs=solve_deck(lines,set(names))
    vector=vectors.__getitem__
    axis_values=vector(axis_vector)
    if (len(axis_values)<2 or any(not math.isfinite(z.real) or not math.isfinite(z.imag)
           for series in vectors.values() for z in series)
           or any(len(series)!=len(axis_values) for series in vectors.values())
           or any(x.real>y.real for x,y in zip(axis_values,axis_values[1:]))):
        raise ValueError('原始采样数量、顺序或数值异常，停止判定')
    if mode=='tran' and axis_values[-1].real<duration*(1-1e-6):
        raise ValueError('瞬态求解未到终点，停止判定')
    if mode=='dc' and abs(axis_values[-1].real-high)>max(1e-10,abs(high-low)*1e-5):
        raise ValueError('直流扫描未到终点，停止判定')
    def append_meters(result):
        if 'meters' in task:
            result['meters']=meter_values(meters,mode,nodes,supply,any(p['kind']=='U' for p in graph['parts']),
                                           probes,vectors,lines,drive,axis_name,axis_vector,wire_plans,source_vectors)
        if axis_name=='drive_A':result['axis_unit']='A'
        if watched:
            output=[];axis=[x.real for x in axis_values]
            unit='s' if mode=='tran' else 'A' if axis_name=='drive_A' else 'V'
            for spec in watched:
                values={n:([0.]*len(axis) if n==ground else [x.real for x in vector(nodes[n])])
                        for n in spec['nets'].values() if n is not None}
                sign=-1 if spec['kind'] in LDO else 1
                measured=[sign*z.real for z in vector(spec['current_vector'])] if spec.get('current_vector') else None
                output.extend(from_nets(spec,axis,values,current=measured,axis_unit=unit,
                    scope='直流扫描工作点' if mode=='dc' else '瞬态实际采样'))
            result['operating']=sorted(output,key=lambda r:ORDER[r['severity']])
            result['operating_count']=len(watched)
        return result
    if mode!='ac':
        axis=vector(axis_vector)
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
        return append_meters(dict(analysis=mode,samples=samples,channels=[{'name':label,'unit':unit} for label,unit,_ in series],
                    columns=[axis_name]+[label+'_'+unit for label,unit,_ in series],
                    netlist='\n'.join(lines),nodes=nodes,log=logs))
    freq=vector('frequency');vin=vector(nodes[drive]);vout=vector(nodes[probe])
    if not legacy_drive and any(abs(x)<1e-24 for x in vin):
        raise ValueError('所选输入节点在某个频点没有有效小信号；请选择有激励的输入节点')
    data=[[f.real,20*math.log10(max(abs(y/x),1e-30)),x.real,x.imag,y.real,y.imag] for f,x,y in zip(freq,vin,vout)]
    if len(data)<2 or any(not math.isfinite(v) for row in data for v in row):raise ValueError('有效频点不足')
    target=data[0][1]-10*math.log10(2)
    crossings=[]
    for (f1,y1,*_), (f2,y2,*_) in zip(data,data[1:]):
        if y1>target>=y2:
            crossings.append(f1*(f2/f1)**((target-y1)/(y2-y1)))
    plateau=[row[1] for row in data if row[0]<=freq[0].real*2]
    fc=crossings[0] if len(crossings)==1 and len(plateau)>=3 and max(plateau)-min(plateau)<0.1 and all(b[1]<=a[1]+1e-6 for a,b in zip(data,data[1:])) else None
    return append_meters(dict(samples=data,cutoff=fc,netlist='\n'.join(lines),nodes=nodes,log=logs))

if __name__=='__main__':
    try: result=run(json.load(sys.stdin))
    except Exception as exc: result={'error':str(exc)}
    print(json.dumps(result,allow_nan=False))
