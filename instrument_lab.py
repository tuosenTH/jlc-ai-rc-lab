"""Two-port network analyzer and DC component tracer, executed by the isolated solver worker.

Only the server-owned schematic, local model catalog and bounded numeric values enter decks.
The network instrument uses separate terminated forward / reverse excitations at one common
DC operating condition. These are circuit-model results, not calibrated hardware readings.
"""
import inspect
import math
import re


def number(val, lo, hi, label):
    if isinstance(val, (bool, list, dict)) or val is None:
        raise ValueError(label + ' 需要数字')
    try:
        v = float(val)
    except (ValueError, OverflowError, TypeError):
        raise ValueError(label + ' 需要数字') from None
    if not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f'{label} 范围为 {lo:g} 至 {hi:g}')
    return v


def bounded_int(val, lo, hi, label):
    v = number(val, lo, hi, label)
    if not v.is_integer():
        raise ValueError(label + ' 需要整数')
    return int(v)


def check_vectors(vecs, names, n=None):
    lengths = {len(vecs[name]) for name in names}
    if len(lengths) != 1 or next(iter(lengths)) < 2 or (n and lengths != {n}):
        raise ValueError('求解结果不完整，未生成曲线')
    if not all(math.isfinite(z.real) and math.isfinite(z.imag) for k in names for z in vecs[k]):
        raise ValueError('求解器返回非有限数值，未生成曲线')


def only_keys(config, keys):
    if set(config) - set(keys.split()):
        raise ValueError('未知仪器参数；不接受网表、路径或自定义 SPICE 语句')


def iv_model(graph, cfg):
    from circuit import CATALOG
    from solver import TEACHING_DECKS
    part = None
    if cfg.get('part'):
        part = next((p for p in graph['parts'] if p['id'] == cfg['part']), None)
        if not part or part['kind'] not in ('D', 'Q', 'M'):
            raise ValueError('该元件不能接入 I–V 夹具')
        model = part['value']
    else:
        model = cfg.get('model', 'GENERIC-SI-DIODE')
    if not isinstance(model, str):
        raise ValueError('请选择已验证器件模型')
    if part and part.get('generated'):
        source = part['generated'].get('native') or []
    elif model in CATALOG:
        source = CATALOG[model]['card']
    elif model in TEACHING_DECKS:
        source = TEACHING_DECKS[model][1]
    else:
        raise ValueError('该模型未提供已验证的二极管、BJT 或 MOS 原生模型卡')
    card = [s.strip() for s in source if s.lstrip().lower().startswith('.model ') or s.lstrip().startswith('+')]
    match = re.match(r'^\.model\s+[^\s]+\s+(D|NPN|PNP|NMOS|PMOS)\b(.*)$', card[0] if card else '', re.I)
    if not match or any(not s.startswith('+') for s in card[1:]):
        raise ValueError('仅支持单个已验证的原生 D、NPN/PNP 或 NMOS/PMOS 模型卡')
    family = match.group(1).upper()
    card[0] = '.model DEV '+family+match.group(2)
    return model, family, card, part['ref'] if part else ''


def iv(cfg, graph):
    from solver import solve_deck
    only_keys(cfg, 'kind part model mode start stop steps biases')
    model, family, card, ref = iv_model(graph, cfg)
    mode = cfg.get('mode', 'output')
    if mode not in ('output', 'transfer') or (family == 'D' and mode != 'output'):
        raise ValueError('所选器件不支持此曲线类型')
    sign = -1 if family in ('PNP','PMOS') else 1
    bjt = family in ('PNP','NPN')
    mos = family in ('NMOS','PMOS')
    output = mode == 'output'
    sweep_name = 'VAK' if family == 'D' else ('VCE' if bjt else 'VDS') if output else ('VBE' if bjt else 'VGS')
    high_default = .8 if family == 'D' or (bjt and not output) else 5
    start = number(cfg.get('start',0),-200,200,'扫描起点 / V')
    stop = number(cfg.get('stop',sign*high_default),-200,200,'扫描终点 / V')
    if abs(start-stop) < 1e-9:
        raise ValueError('电压扫描范围太小')
    count = bounded_int(cfg.get('steps',121),3,501,'采样点数')
    if family == 'D':
        if cfg.get('biases'):
            raise ValueError('二极管无控制端，请清空偏置列表')
        biases = [None]
    else:
        defaults = ([10e-6,20e-6,30e-6] if bjt else [1.0,2.0,3.0]) if output else [1.0,3.0,5.0]
        raw = cfg.get('biases',[sign*x for x in defaults])
        if not isinstance(raw,list) or not 1 <= len(raw) <= 8:
            raise ValueError('每次请选择 1 至 8 个偏置值')
        lim = .1 if bjt and output else 200
        biases = [number(b,-lim,lim,'控制端偏置（SI）') for b in raw]
    ctrl = ('IB' if bjt else 'VGS') if output else ('VCE' if bjt else 'VDS')
    ctrl_unit = 'A' if bjt and output else 'V'
    curves = []
    for b in biases:
        lines = ['IV device fixture', '.options reltol=1e-6 vntol=1e-8 abstol=1e-13']
        if family == 'D':
            lines += ['Vscan dut 0 0','D1 dut 0 DEV']
        else:
            if output:
                lines += ['Vscan dut 0 0',f'Ibase 0 ctrl DC {b:.16g}' if bjt else f'Vgate ctrl 0 DC {b:.16g}']
            else:
                lines += ['Vscan ctrl 0 0',f'Vheld dut 0 DC {b:.16g}']
            lines += ['Q1 dut ctrl 0 DEV' if bjt else 'M1 dut ctrl 0 0 DEV W=10u L=10u']
        branch = ('vscan' if output else 'vheld')+'#branch'
        lines += [*card,f'.dc Vscan {start:.16g} {stop:.16g} {(stop-start)/(count-1):.16g}', '.end']
        names = ('v-sweep', branch)
        vec, _ = solve_deck(lines,names)
        check_vectors(vec,names,count)
        # ngspice reference direction for a voltage source points into its + terminal.
        pts = [[x.real,-i.real] for x,i in zip(vec['v-sweep'],vec[branch])]
        curves.append({'bias':b,'samples':pts,'netlist':'\n'.join(lines)})
    return {'analysis':'iv','model':model,'family':family,'ref':ref,'mode':mode,'x':sweep_name,
            'y':'IA' if family == 'D' else 'IC' if bjt else 'ID','bias_name':ctrl if family!='D' else None,
            'bias_unit':ctrl_unit if family!='D' else None,'curves':curves,'columns':[sweep_name+'_V','current_A'],
            'note':'独立直流夹具；电流正方向为流入阳极、集电极或漏极。MOS 体端接源极，W/L=10 µm/10 µm。仿真不校验封装额定值或自热。'}


def network(task, cfg, graph):
    from solver import run, solve_deck
    only_keys(cfg,'kind p1 p2 ground z0 start stop ppd dc1 dc2')
    p1,p2,g=(cfg.get(k,task.get(key)) for k,key in (('p1','input'),('p2','output'),('ground','ground')))
    if not all(isinstance(n,str) and n in graph['nets'] for n in (p1,p2,g)) or len({p1,p2,g})!=3:
        raise ValueError('请选择不同的端口 1、端口 2 和公共参考地')
    if task.get('supply') in (p1,p2):
        raise ValueError('端口不能与理想电源节点重合；请改选端口或供电节点')
    z0 = number(cfg.get('z0',50),.01,1e6,'参考阻抗 / Ω')
    lo = number(cfg.get('start',10),1e-6,1e12,'起始频率 / Hz')
    hi = number(cfg.get('stop',1e5),1e-6,1e12,'终止频率 / Hz')
    ppd = bounded_int(cfg.get('ppd',30),3,100,'每十倍频程点数')
    if lo>=hi or ppd*math.log10(hi/lo)<1:
        raise ValueError('扫频范围太窄；请扩大范围或提高每十倍频程点数')
    bias1,bias2 = [number(cfg.get(k,0),-1000,1000,k+' / V') for k in ('dc1','dc2')]
    base = {k:task[k] for k in ('values','pin_mapping','supply','supply_V') if k in task}
    raw_sources = task.get('sources', [])
    if not isinstance(raw_sources,list) or len(raw_sources)>8:
        raise ValueError('独立激励列表格式不正确')
    if raw_sources:
        try:
            import instrument_sources  # bundled with the multi-source solver
        except ImportError:
            raise ValueError('此版本不支持在双端口实验中保留自定义源；请先移除额外激励') from None
        for src in raw_sources:
            if not isinstance(src,dict):
                raise ValueError('独立激励格式有误')
            if src.get('type')=='voltage' and ((src.get('plus') in (p1,p2) and src.get('minus')==g) or (src.get('minus') in (p1,p2) and src.get('plus')==g)):
                raise ValueError('端口不能被对地理想电压源钳位；请改用端口 DC 偏置')
        # Preserve each source's quiescent condition, not its AC excitation.
        base['sources']=[dict(src,ac={'magnitude':0,'phase':0}) for src in raw_sources]
    base.update(graph=graph,analysis='ac',input=p1,output=p2,ground=g,bias=0,start=lo,stop=hi)
    # Older bundled solver versions also expose the exact generated deck in their AC result.
    # New versions skip solving the unloaded preliminary deck: only the two properly terminated
    # experiments below determine the physical result.
    built = run(base, build_ac_only=True) if 'build_ac_only' in inspect.signature(run).parameters else run(base)
    source = built['netlist'].splitlines()
    n1,n2 = (built['nodes'][n] for n in (p1,p2))
    if not re.match(r'^Vtest\s',source[1],re.I) or not source[-2].lower().startswith('.ac ') or source[-1].lower()!='.end':
        raise ValueError('当前求解器网表格式不支持双端口夹具')
    return two_port(source[2:-2], n1, n2, z0, lo, hi, ppd, p1, p2, g, bias1, bias2)


def two_port(elements, n1, n2, z0, lo, hi, ppd, p1, p2, g, bias1=0., bias2=0.):
    """Run the same terminated fixture on an internally produced circuit or trace ladder."""
    from solver import solve_deck
    data = []
    decks = []
    for excitation in (1,2):
        lines = ['Single-ended two-port S matrix',
                 f'Vport1 psrc1 0 DC {bias1:.16g} AC {int(excitation==1)}',
                 f'Vport2 psrc2 0 DC {bias2:.16g} AC {int(excitation==2)}',
                 f'Rport1 psrc1 {n1} {z0:.16g}',f'Rport2 psrc2 {n2} {z0:.16g}',
                 *elements,f'.ac dec {ppd} {lo:.16g} {hi:.16g}', '.end']
        names = ('frequency',n1,n2)
        vec,_ = solve_deck(lines,names)
        check_vectors(vec,names)
        data.append(vec)
        decks.append('\n'.join(lines))
    forward,reverse = data
    if forward['frequency'] != reverse['frequency']:
        raise ValueError('正向与反向扫描的频率点不一致')
    rows=[]
    for i,x in enumerate(forward['frequency']):
        vals=(2*forward[n1][i]-1,2*forward[n2][i],2*reverse[n1][i],2*reverse[n2][i]-1)
        rows.append([x.real,*[v for z in vals for v in (z.real,z.imag)]])
    if not all(math.isfinite(v) for row in rows for v in row):
        raise ValueError('双端口计算结果无效')
    return {'analysis':'network','columns':['Hz','S11_real','S11_imag','S21_real','S21_imag','S12_real','S12_imag','S22_real','S22_imag'],
            'samples':rows,'z0':z0,'ports':[p1,p2], 'ground':g,'dc_sources_V':[bias1,bias2],'netlists':decks,
            'note':'两端口共地、相同实数 Z₀；每个端口均通过 Z₀ 接 DC 偏置源。两次独立 AC 小信号激励共用该直流工作点，保留原电路端接与偏置源，其他独立源的 AC 激励置零。不包含射频引线、校准或未建模寄生。'}


def run_lab(task, graph):
    cfg=task.get('bench_lab')
    if not isinstance(cfg,dict):
        raise ValueError('请提供选择的仪器')
    if cfg.get('kind')=='iv':
        return iv(cfg,graph)
    if cfg.get('kind')=='network':
        return network(task,cfg,graph)
    raise ValueError('未知台式仪器')
