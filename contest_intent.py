from __future__ import annotations
"""Offline, non-executing Chinese test planner. Host supplies the selected design's inventory.

parse() proposes only; validate() rechecks project membership, units, references, provenance
and boundary conditions before any solver may consume a task. No user text becomes code/netlist.
"""
import copy
from decimal import Decimal, DecimalException
import hashlib
import json
import math
import re
import threading
import unicodedata

SCHEMA = 'rc-lab.intent.v1'
ANALYSES = ('rc_cutoff','i2c_rise','pcb_dc','divider_dc')
MODEL_LOCK = threading.Lock()
FAST = 'NXP UM10204 Rev.7, Table 11: Fast-mode t_r(max)=300 ns'
SCOPE = {
 'divider_dc':['只适用于两电阻分压、纯电阻负载；输出区间和空载电流预算分别核对。'],
 'rc_cutoff':['仅测所选理想 RC 通带基准的 −3 dB 截止频率；实际器件值和拓扑须由工程解析，不能用提问中的估计值代替。'],
 'i2c_rise':['仅测理想开漏释放后的 30%–70% 上升时间；未输入低电平与灌电流条件时，不作整条接口合规判断。'],
 'pcb_dc':['仅直流、指定载荷与铜温。未提供完整回流时，仅能报告所选铜段压降，不能宣称芯片供电电压。']
}
TARGETS = {
 'divider_dc':{'supply_net':'nets','output_net':'nets','ground_net':'nets','top_ref':'refs','bottom_ref':'refs'},
 'rc_cutoff':{'input_net':'nets','output_net':'nets','ground_net':'nets','resistor_ref':'refs','capacitor_ref':'refs'},
 'i2c_rise':{'signal_net':'nets','pullup_ref':'refs','ground_net':'nets'},
 'pcb_dc':{'source_pad':'pads','load_pad':'pads','source_ground_pad':'pads','load_ground_pad':'pads'}
}
PARAMS = {
 'divider_dc':('supply_V','divider_supply_tol_pct','divider_r_tol_pct','divider_load_range_ohm','divider_output_band_V','divider_idle_limit_mA'),
 'rc_cutoff':('resistance_ohm','capacitance_nF','capacitance_candidates_nF','auto_close','cutoff_band_Hz','rc_temp_range_C','rc_temp_ref_C','rc_r_tol_pct','rc_c_tol_pct','r_tc_ppm_C','c_tc_ppm_C'),
 'i2c_rise':('supply_V','bus_capacitance_pF','bus_capacitance_range_pF','pullup_candidates_ohm','limit_ns','sink_mA','vol_max_V','auto_close','pullup_tol_pct','bus_cap_tol_pct'),
 'pcb_dc':('supply_V','load_A','copper_um','target_min_V','resistivity_ohm_m','temperature_C','segment_only')
}
LISTS={'capacitance_candidates_nF','pullup_candidates_ohm','bus_capacitance_range_pF','cutoff_band_Hz','rc_temp_range_C','divider_load_range_ohm','divider_output_band_V'}
UNIT_DEF={
 'R':{'Ω':1,'ω':1,'ohm':1,'ohms':1,'欧姆':1,'欧':1,'kΩ':1e3,'kω':1e3,'kohm':1e3,'k欧':1e3,'千欧':1e3,'MΩ':1e6,'Mω':1e6,'Mohm':1e6,'兆欧':1e6,'mΩ':1e-3,'毫欧':1e-3},
 'C':{'pF':1,'皮法':1,'nF':1e3,'纳法':1e3,'uF':1e6,'µF':1e6,'μF':1e6,'微法':1e6,'mF':1e9,'毫法':1e9,'F':1e12},
 'V':{'mV':1e-3,'毫伏':1e-3,'V':1,'伏特':1,'伏':1},'I':{'A':1,'安培':1,'安':1,'mA':1e-3,'毫安':1e-3,'uA':1e-6,'µA':1e-6,'μA':1e-6,'微安':1e-6},
 'time':{'ns':1,'纳秒':1,'us':1e3,'µs':1e3,'μs':1e3,'微秒':1e3,'ms':1e6,'毫秒':1e6},
 'copper':{'um':1,'µm':1,'μm':1,'微米':1,'mm':1e3,'毫米':1e3}
}
# Explicit, unit-bearing quantities. Do not mistake "I2C", "R1" or "GPIO3" for quantities.
NUMBER=r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?'
def norm(s): return unicodedata.normalize('NFKC',str(s)).replace('Ω','Ω').strip()
def units(family):
    lut=UNIT_DEF[family]
    return '|'.join(re.escape(x) for x in sorted(lut,key=len,reverse=True))
def coef(family,t):
    d=UNIT_DEF[family]
    if t in d:return d[t]
    return next(v for k,v in d.items() if k.casefold()==t.casefold())
def convert(n, multiplier):
    # Decimal scaling preserves human-readable 3300 mV -> 3.3 V.
    try:return float(Decimal(str(n))*Decimal(str(multiplier)))
    except (DecimalException,OverflowError,ValueError):return float('inf')
def scan(s,family):
    pat=r'(?<![A-Za-z0-9_.])('+NUMBER+r')\s*('+units(family)+r')(?![A-Za-z0-9_Ω])'
    return [(convert(m[1],coef(family,m[2])),m.start(),m.end(),m[0]) for m in re.finditer(pat,norm(s),re.I)]
def _distinct(xs):
    return list(dict.fromkeys(xs))
def _prov(ctx,group,k):
    sources=ctx.get('provenance',{})
    v=(sources if isinstance(sources,dict) else {}).get(group+'.'+k,'project:selected_context')
    return str(v) if isinstance(v,str) else ''
def _inventory(ctx,kind):
    vals=ctx.get(kind,[])
    if not isinstance(vals,(tuple,list)): return []
    names=[]
    for v in vals:
        if isinstance(v,str): names.append(v)
        elif isinstance(v,dict):
            a=v.get('id') or v.get('name') or v.get('ref')
            if isinstance(a,str):names.append(a)
    return _distinct(x for x in names if x)
def asnum(x):
    if isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x):raise ValueError
    return float(x)
def _task(question,project,analysis):
    return {'schema':SCHEMA,'question':question,'project_id':project,'analysis':analysis,'targets':{},'parameters':{},'provenance':{}}
def digest(task):
    return hashlib.sha256(json.dumps(task,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def _result(task,missing,errors,choices,provider=None):
    status='invalid' if errors else ('needs_input' if missing else 'ready')
    try: h=digest(task)
    except (TypeError,ValueError,RecursionError):h=None
    return {'status':status,'task':task,'missing':_distinct(missing),'errors':_distinct(errors),
            'choices':choices,'scope':SCOPE.get(task.get('analysis') if isinstance(task.get('analysis'),str) else '',[]),
            'provider':provider or {'id':'saved_task','called':False},'task_sha256':h}
def validate(task,context=None):
    """Validate a JSON task *against the current selected project*; no disk writes or solver calls."""
    ctx=context if isinstance(context,dict) else {}
    if not isinstance(task,dict):return _result({},[],['任务必须是 JSON 对象'],{})
    t=copy.deepcopy(task); err=[]; missing=[]; choices={}
    if set(t)-{'schema','question','project_id','analysis','targets','parameters','provenance','review'}:err.append('任务含未识别字段')
    review=t.get('review',{})
    if not isinstance(review,dict) or set(review)-{'errors','choices'}:err.append('任务的待核对项格式错误')
    else:
        issues=review.get('errors',[]);opts=review.get('choices',{})
        if not isinstance(issues,list) or not all(isinstance(x,str) for x in issues) or not isinstance(opts,dict):
            err.append('待核对项必须是文字或候选字段列表')
        else:
            err.extend(issues)
            for k,x in opts.items():
                if not isinstance(k,str) or not isinstance(x,list):err.append('无效的候选字段')
                else:missing.append(k);choices[k]=x
    if t.get('schema')!=SCHEMA:err.append('不支持的任务结构版本')
    if not isinstance(t.get('question'),str) or not t['question'].strip() or len(t['question'])>4000:err.append('请输入不超过 4000 字的中文验证目标')
    pr=t.get('project_id')
    if not isinstance(pr,str) or not pr: missing.append('project_id')
    elif not ctx.get('project_id'):missing.append('project_id:未加载工程')
    elif ctx['project_id']!=pr:err.append('任务不属于当前选中工程')
    a=t.get('analysis')
    if not isinstance(a,str) or a not in ANALYSES:
        if a is None or a=='':missing.append('analysis');choices['analysis']=list(ANALYSES)
        else:err.append('不支持的分析类型')
        return _result(t,missing,err,choices)
    dst=t.get('targets');par=t.get('parameters');prov=t.get('provenance')
    if not all(isinstance(x,dict) for x in (dst,par,prov)):
        return _result(t,missing,err+['targets、parameters 与 provenance 必须是对象'],choices)
    if set(dst)-set(TARGETS[a]) or set(par)-set(PARAMS[a]):err.append('字段与分析类型不匹配')
    known={'targets.'+k for k in dst}|{'parameters.'+k for k in par}
    if set(prov)-known:err.append('来源指向未知字段')
    for k,src in prov.items():
        if not isinstance(src,str) or not src.strip() or len(src)>512:err.append('来源必须是非空短文本: '+str(k))
    for k,kind in TARGETS[a].items():
        required = not (a=='pcb_dc' and k in ('source_ground_pad','load_ground_pad') and par.get('segment_only') is True)
        available=_inventory(ctx,kind); val=dst.get(k); key='targets.'+k
        if not val:
            if required:missing.append(key);choices[key]=available
            continue
        if not isinstance(val,str) or val not in available:err.append(f'{key} 未在当前工程{kind}中找到: {val}')
        if not prov.get(key):missing.append('provenance.'+key)
    used=[v for k,v in dst.items() if isinstance(v,str) and v and (a!='rc_cutoff' or k.endswith('_net'))]
    if len(used)!=len(set(used)):err.append('不同测点不能指向同一工程对象')
    requiredp={'divider_dc':PARAMS['divider_dc'],'rc_cutoff':(), 'i2c_rise':('supply_V','limit_ns') if par.get('auto_close') is True else ('supply_V','pullup_candidates_ohm','limit_ns'),
               'pcb_dc':('load_A','copper_um') if par.get('segment_only') is True else ('load_A','copper_um','supply_V')}[a]
    if a=='rc_cutoff' and par.get('auto_close') is True:
        requiredp=('cutoff_band_Hz','rc_temp_range_C','rc_temp_ref_C','rc_r_tol_pct','rc_c_tol_pct','r_tc_ppm_C','c_tc_ppm_C')
    for k in requiredp:
        if k not in par:missing.append('parameters.'+k)
    if a=='i2c_rise':
        ns=sum(k in par for k in ('bus_capacitance_pF','bus_capacitance_range_pF'))
        if ns==0:missing.append('parameters.bus_capacitance_pF')
        if ns>1:err.append('总线电容单值和范围不可同时设置')
    for k,v in par.items():
        if k not in PARAMS[a]:continue
        key='parameters.'+k
        if not prov.get(key):missing.append('provenance.'+key)
        if k in ('segment_only','auto_close'):
            if not isinstance(v,bool):err.append(k+' 应为布尔值')
            continue
        try:
            vs=v if k in LISTS else [v]
            if k in LISTS and (not isinstance(v,list) or not 1<=len(v)<=32):raise ValueError
            vals=[asnum(n) for n in vs]
            if k in ('bus_capacitance_range_pF','cutoff_band_Hz','rc_temp_range_C','divider_load_range_ohm','divider_output_band_V') and (len(vals)!=2 or vals[0]>=vals[1]):raise ValueError
            if k in ('rc_temp_range_C','rc_temp_ref_C','r_tc_ppm_C','c_tc_ppm_C'):
                bounds=(-10000,10000) if k.endswith('_tc_ppm_C') else (-100,250)
                if not all(bounds[0]<=n<=bounds[1] for n in vals):raise ValueError
            elif k in ('divider_supply_tol_pct','divider_r_tol_pct'):
                if not 0<=vals[0]<=(40 if k=='divider_supply_tol_pct' else 30):raise ValueError
            elif k in ('pullup_tol_pct','bus_cap_tol_pct','rc_r_tol_pct','rc_c_tol_pct'):
                if not 0<=vals[0]<=(50 if k=='pullup_tol_pct' else 100):raise ValueError
            elif any(n<=0 for n in vals) and k!='temperature_C':raise ValueError
            if k=='temperature_C' and not -273.15<vals[0]<1085:raise ValueError
            if k in LISTS and len(vals)!=len(set(vals)):raise ValueError
        except (TypeError,ValueError,OverflowError):err.append(f'{key} 数值或单位不合理，请按字段指定的单位填写有限数值')
    baseline=ctx.get('parameters') if isinstance(ctx.get('parameters'),dict) else {}
    if a=='rc_cutoff':
        for k in ('resistance_ohm','capacitance_nF'):
            if k in baseline and k in par and par[k]!=baseline[k]:
                err.append(k+' 与所选工程当前实际器件值不一致')
    if a=='i2c_rise' and all(isinstance(par.get(k),(int,float)) and not isinstance(par[k],bool) for k in ('vol_max_V','supply_V')) and par['vol_max_V']>=par['supply_V']:
        err.append('VOL 上限必须低于供电电压')
    if a=='i2c_rise' and re.search(r'Fast[\s-]*mode(?!\s*(?:Plus|\+))|快速模式|400\s*kHz',t.get('question') if isinstance(t.get('question'),str) else '',re.I):
        lim=par.get('limit_ns')
        if isinstance(lim,(int,float)) and not isinstance(lim,bool) and lim>300:
            err.append('Fast-mode 的上升时间上限为 300 ns，不能用更宽松的自定义阈值来宣称符合该标准')
    if a=='pcb_dc' and par.get('segment_only') is True and 'target_min_V' in par:err.append('单段压降不足以判定本地供电电压')
    return _result(t,missing,err,choices)


def _grammar(s):
    return [a for a,rx in zip(ANALYSES,(
        r'低通|截止频率|截止点|高通|\bRC\b|RC滤波|3\s*dB',
        r'I[²2]C|上拉|开漏|SDA|SCL|总线.{0,5}上升',
        r'PCB|铜厚|走线.{0,5}(?:压降|电阻)|铜箔|焊盘.{0,12}压降|本地供电',
        r'电阻分压|直流分压|分压带载|分压器')) if re.search(rx,s,re.I)]
def _model(question):
    # Only user intent is supplied, and only to weights already present on this computer.
    import torch
    from model_reader import engine
    options=['RC filter cutoff frequency. 电阻电容滤波器的频率响应与截止频率。',
             'I2C bus rise time. 开漏总线释放后从低变高，上拉电阻选型。',
             'PCB trace DC voltage drop. 电路板电源或地回路的铜箔压降。',
             'Other or unclear. 不符合前三类的请求。']
    # Balanced answer positions: every class occupies each possible letter exactly once.
    # No regex, ground truth, project or expected answer is provided to the local model.
    with MODEL_LOCK:
        tok,net,folder=engine()
        codes=[tok.encode(c,add_special_tokens=False) for c in 'ABCD']
        if any(len(c)!=1 for c in codes):raise ValueError('分类 token 不兼容')
        scores=torch.zeros(4,dtype=torch.float64)
        for rotation in range(4):
            order=[(j+rotation)%4 for j in range(4)]
            prompt='请选择与输入问题意义最接近的选项。只答一个字母。\\n问题：'+question+'\\n'+'\\n'.join(z+'. '+options[k] for z,k in zip('ABCD',order))
            txt=tok.apply_chat_template([{'role':'user','content':prompt}],tokenize=False,add_generation_prompt=True)
            ids=tok(txt,return_tensors='pt')
            with torch.inference_mode():
                logits=net(**ids,logits_to_keep=1).logits[0,-1,[c[0] for c in codes]].double()
                scores[order]+=logits.log_softmax(0).cpu()
        scores/=4; i=int(scores.argmax())
    a=(*ANALYSES[:3],None)[i]
    return a,{'id':'local_qwen','model':'Qwen2.5-0.5B-Instruct','revision':(folder/'revision.txt').read_text().strip(),
              'called':True,'role':'local position-balanced intent classification; deterministic field extraction/validation',
              'choice':a,'classifier_version':'offline-4way-balanced-v3','choice_scores':scores.softmax(0).tolist()}

def _fields(t,ctx,s):
    a=t['analysis'];par=t['parameters'];dst=t['targets'];src=t['provenance'];errs=[];amb={}
    def setv(g,k,v,p):
        (par if g=='parameters' else dst)[k]=copy.deepcopy(v)
        src[g+'.'+k]=p
    for g,fields in [('targets',TARGETS[a]),('parameters',PARAMS[a])]:
        base=ctx.get(g,{})
        if isinstance(base,dict):
            for k in fields:
                if k in base:setv(g,k,base[k],_prov(ctx,g,k))
    def get(fam):return scan(s,fam)
    def put(k,ms,scale=1,ls=False):
        if not ms:return
        vs=_distinct(convert(m[0],scale) for m in ms)
        if not ls and len(vs)>1:
            amb['parameters.'+k]=vs;return
        v=vs if ls else vs[0]
        if k in ('resistance_ohm','capacitance_nF') and k in par and par[k]!=v:
            errs.append(k+' 与工程原值不一致；应核对器件或明确指定比较方案');return
        setv('parameters',k,v,'question:'+','.join(m[3] for m in ms))
    def matched(m,rx,n=26):
        return re.search(rx,s[max(0,m[1]-n):m[1]],re.I) is not None
    def target(k,options):
        if not options:return
        if len(options)>1:
            amb['targets.'+k]=options;return
        setv('targets',k,options[0],'question:工程对象 '+options[0])
    def near(k,rx):
        vs=_inventory(ctx,TARGETS[a][k]);record=[]
        for x in vs:
            if re.search(rx+r'\s*[:=：]?\s*'+re.escape(norm(x))+r'(?![A-Za-z0-9_./-])',s,re.I):
                record.append(x)
        # An explicitly named unrecognized terminal must not silently inherit the selected terminal.
        for m in re.finditer(rx+r'\s*[:=：]?\s*([A-Za-z_][A-Za-z0-9_.:/-]*)',s,re.I):
            name=m[1];record.append(next((n for n in vs if n.casefold()==name.casefold()),name))
        target(k,_distinct(record))
    for k in TARGETS[a]:
        if k.endswith('_ref') and a!='divider_dc':
            prefix='C' if k=='capacitor_ref' else 'R'
            names=_inventory(ctx,'refs')
            mentions=re.findall(r'(?<![A-Za-z0-9_])('+prefix+r'\d+[A-Za-z]?)(?![A-Za-z0-9_])',s,re.I)
            hit=_distinct(next((n for n in names if n.casefold()==m.casefold()),m) for m in mentions)
            target(k,hit)
    if a=='rc_cutoff':
        near('input_net',r'(?:输入(?:网络|端)?|输入节点)');near('output_net',r'(?:输出(?:网络|端)?|输出节点)')
        near('ground_net',r'(?:参考地|地节点)')
        for field,aliases in (('input_net',{'IN','VIN','INPUT'}),('output_net',{'OUT','VOUT','OUTPUT'}),('ground_net',{'GND','0'})):
            if field not in dst and 'targets.'+field not in amb:
                hits=[n for n in _inventory(ctx,'nets') if n.upper() in aliases]
                if len(hits)==1:setv('targets',field,hits[0],'topology:唯一匹配的命名网络')
        for field,group, ends in (('resistor_ref','resistor_pairs',('input_net','output_net')),('capacitor_ref','capacitor_pairs',('output_net','ground_net'))):
            if field not in dst and 'targets.'+field not in amb and all(dst.get(k) for k in ends):
                links=[p['ref'] for p in ctx.get(group,[]) if set(p.get('nets',[]))=={dst[k] for k in ends}]
                if len(links)==1:setv('targets',field,links[0],'topology:唯一连接到两端网络的器件')
                elif len(links)>1:amb['targets.'+field]=links
        put('resistance_ohm',get('R')); caps=get('C')
        mult=re.search(r'(?:电容|容值|C\d+)\s*(?:值|容量)?\s*(翻倍|加倍|减半|增加一倍|增大一倍|变为两倍|变成两倍)',s,re.I)
        if mult and len(caps)<=1:
            baseline=(caps[0][0]*.001 if caps else par.get('capacitance_nF'))
            if baseline is None:amb['parameters.capacitance_nF']=[]
            elif isinstance(baseline,(float,int)) and not isinstance(baseline,bool):
                factor=.5 if mult[1]=='减半' else 2
                setv('parameters','capacitance_candidates_nF',[baseline,baseline*factor],
                     'question:'+mult[0]+'; baseline:'+ (caps[0][3] if caps else src.get('parameters.capacitance_nF','unknown')))
            else:errs.append('原电容量无效，无法换算相对变化')
        elif caps:
            changing=bool(re.search(r'变|改|替换|比较|对比|换成|扫|备选|候选|从.+到',s))
            if changing:put('capacitance_candidates_nF',caps,.001,True)
            else:put('capacitance_nF',caps,.001)
        if re.search(r'闭环|自动.{0,6}(?:找|诊断|选容|修正|复验)',s):
            setv('parameters','auto_close',True,'question:请求闭环复验')
        m=re.search(r'(?:截止频率范围|目标频带|目标截止频率)\s*(?:为|[:=])?\s*('+NUMBER+r')\s*(?:到|至|[-–~～])\s*('+NUMBER+r')\s*(kHz|Hz)',s,re.I)
        if m:
            scale=1000 if m[3].lower()=='khz' else 1
            setv('parameters','cutoff_band_Hz',[convert(m[j],scale) for j in (1,2)],'question:'+m[0])
        m=re.search(r'温度范围\s*(?:为|[:=])?\s*('+NUMBER+r')\s*(?:°C)?\s*(?:到|至|[-–~～])\s*('+NUMBER+r')\s*°C',s,re.I)
        if m:setv('parameters','rc_temp_range_C',[convert(m[j],1) for j in (1,2)],'question:'+m[0])
        for key,tag,unit in (('rc_temp_ref_C','参考温度','°C'),('rc_r_tol_pct','电阻容差','%'),('rc_c_tol_pct','电容容差','%'),
                             ('r_tc_ppm_C','电阻温度系数',r'ppm\s*/\s*°C'),('c_tc_ppm_C','电容温度系数',r'ppm\s*/\s*°C')):
            m=re.search(tag+r'\s*(?:为|[:=])?\s*(?:±\s*)?('+NUMBER+r')\s*'+unit,s,re.I)
            if m:setv('parameters',key,convert(m[1],1),'question:'+m[0])
    if a=='i2c_rise':
        near('signal_net',r'(?:信号(?:网络|线)?|测量|测|网络)')
        hits=[n for n in _inventory(ctx,'nets') if n.upper() in ('SDA','SCL') and re.search(r'(?<![A-Za-z0-9_])'+re.escape(n)+r'(?![A-Za-z0-9_])',s,re.I)]
        if hits:target('signal_net',hits)
        if not dst.get('ground_net'):
            grounds=[n for n in _inventory(ctx,'nets') if n.upper() in ('GND','0')]
            if len(grounds)==1:setv('targets','ground_net',grounds[0],'topology:unique_reference_net')
        if re.search(r'自动.{0,6}(?:找|搜|诊断|选型|修正)|闭环|容限边界',s):
            setv('parameters','auto_close',True,'question:请求自动找边界并复验')
        if not dst.get('pullup_ref') and dst.get('signal_net') and dst.get('ground_net'):
            ps=[x for x in ctx.get('resistor_pairs',[]) if dst['signal_net'] in x.get('nets',[]) and dst['ground_net'] not in x.get('nets',[])
                and any(re.fullmatch(r'(?:VDD|VCC|3V3|V3P3|5V|\+3\.3V|\+5V)',n,re.I) for n in x['nets'] if n!=dst['signal_net'])]
            if len(ps)==1:setv('targets','pullup_ref',ps[0]['ref'],'topology:唯一连接信号和明确命名供电网的电阻')
        for key,words in (('pullup_tol_pct','(?:电阻|阻值)容差'),('bus_cap_tol_pct','(?:总线电容|电容|负载)容差')):
            m=re.search(words+r'\s*(?:[:=为]\s*)?(?:±\s*)?('+NUMBER+r')\s*%',s)
            if m:setv('parameters',key,convert(m[1],1),'question:'+m[0])
        put('pullup_candidates_ohm',get('R'),ls=True)
        caps=get('C')
        ranged=re.search(r'(?<![A-Za-z0-9_.])('+NUMBER+r')\s*(到|至|~|～|–|—|-)\s*('+NUMBER+r')\s*('+units('C')+r')(?![A-Za-z0-9_])',s,re.I)
        if ranged and len(caps)<=1:
            m=ranged;caps=[(convert(m[j],coef('C',m[4])),m.start(j),m.end(j),m[j]+' '+m[4]) for j in (1,3)]
        if len(caps)==2 and re.search(r'到|至|[~～–—-]',s[caps[0][2]:caps[1][1]]):
            par.pop('bus_capacitance_pF',None);src.pop('parameters.bus_capacitance_pF',None)
            put('bus_capacitance_range_pF',caps,ls=True)
        elif caps:
            par.pop('bus_capacitance_range_pF',None);src.pop('parameters.bus_capacitance_range_pF',None)
            put('bus_capacitance_pF',caps)
        lows=[m for m in get('V') if matched(m,r'(?:VOL|低电平)[^\d,，;；]{0,8}$')]
        put('vol_max_V',lows);put('supply_V',[m for m in get('V') if m not in lows])
        put('sink_mA',get('I'),1e3);put('limit_ns',get('time'))
        if re.search(r'Fast[\s-]*mode(?!\s*(?:Plus|\+))|快速模式|400\s*kHz',s,re.I) and not get('time') and 'limit_ns' not in par:
            setv('parameters','limit_ns',300,'standard:'+FAST)
    if a=='pcb_dc':
        for k,rx in (('source_ground_pad',r'(?:源端地(?:焊盘)?|源地|电源地)'),('load_ground_pad',r'(?:负载地(?:焊盘)?|本地地|芯片地)'),('source_pad',r'(?:源端(?:焊盘)?|供电焊盘|电源焊盘)'),('load_pad',r'(?:负载端(?:焊盘)?|负载焊盘|芯片供电焊盘)')):
            near(k,rx)
        if re.search(r'仅.{0,3}(?:单段|铜段|走线压降)|只算.{0,3}(?:单段|铜段)|segment.only',s,re.I):setv('parameters','segment_only',True,'question:仅测铜段')
        mins=[m for m in get('V') if matched(m,r'(?:最低|门槛|不少于|不低于|至少|阈值|下限|≥)[^\d,，;；]{0,8}$')]
        put('target_min_V',mins);put('supply_V',[m for m in get('V') if m not in mins]);put('load_A',get('I'))
        thick=[m for m in get('copper') if matched(m,r'(?:铜厚|厚度)[^\d,，;；]{0,5}$') or re.match(r'\s*(?:铜厚|厚铜)',s[m[2]:])]
        put('copper_um',thick)
    if a=='divider_dc':
        near('supply_net',r'(?:供电网络|输入网络)');near('output_net',r'(?:输出网络|测点网络)')
        near('ground_net',r'(?:参考地网络|地节点)')
        near('top_ref',r'(?:上臂电阻位号|上臂位号)');near('bottom_ref',r'(?:下臂电阻位号|下臂位号)')
        for key,names in (('supply_net',{'VDD','VCC','VIN','IN'}),('output_net',{'OUT','VOUT'}),('ground_net',{'GND','0'})):
            if key not in dst and 'targets.'+key not in amb:
                hits=[n for n in _inventory(ctx,'nets') if n.upper() in names]
                if len(hits)==1:setv('targets',key,hits[0],'topology:唯一匹配的命名网络')
        for field,ends in (('top_ref',('supply_net','output_net')),('bottom_ref',('output_net','ground_net'))):
            if field not in dst and 'targets.'+field not in amb and all(dst.get(k) for k in ends):
                hits=[p['ref'] for p in ctx.get('resistor_pairs',[]) if set(p['nets'])=={dst[k] for k in ends}]
                if len(hits)==1:setv('targets',field,hits[0],'topology:唯一连接对应两个网络的电阻')
                elif len(hits)>1:amb['targets.'+field]=hits
        def cap(key,pattern,family=None,mscale=1):
            m=re.search(pattern,s,re.I)
            if m:
                unit=coef(family,m[len(m.groups())]) if family else 1
                k=[convert(m[i],unit*mscale) for i in range(1,len(m.groups())+(0 if family else 1))]
                setv('parameters',key,k if len(k)>1 else k[0],'question:'+m[0])
        cap('supply_V',r'(?:供电|输入电压)\s*[:=为]?\s*('+NUMBER+r')\s*('+units('V')+r')','V')
        cap('divider_supply_tol_pct',r'(?:供电|电源)容差\s*[:=为]?\s*(?:±\s*)?('+NUMBER+r')\s*%')
        cap('divider_r_tol_pct',r'电阻容差\s*[:=为]?\s*(?:±\s*)?('+NUMBER+r')\s*%')
        gap=r'\s*(?:到|至|[-–~～])\s*'
        cap('divider_load_range_ohm',r'负载(?:电阻)?范围\s*[:=为]?\s*('+NUMBER+r')'+gap+r'('+NUMBER+r')\s*('+units('R')+r')','R')
        cap('divider_output_band_V',r'(?:目标输出|输出电压范围)\s*[:=为]?\s*('+NUMBER+r')'+gap+r'('+NUMBER+r')\s*('+units('V')+r')','V')
        cap('divider_idle_limit_mA',r'空载电流(?:上限|不超过)\s*[:=为]?\s*('+NUMBER+r')\s*('+units('I')+r')','I',1e3)
    # A supplied number with an incorrect dimension must not fall back to a board/default value.
    field_units={
        'divider_dc':[],
        'rc_cutoff':[(r'(?:电阻值|阻值|电阻)','R'),(r'(?:电容值|容值|电容)','C')],
        'i2c_rise':[(r'(?:总线电容|负载电容)','C'),(r'(?:供电电压|电源电压|上拉电压)','V'),(r'(?:上拉电阻)','R'),(r'(?:灌电流)','I')],
        'pcb_dc':[(r'(?:铜厚|铜箔厚度)','copper'),(r'(?:负载电流)','I'),(r'(?:供电电压|电源电压)','V')]
    }
    for label,fam in field_units[a]:
        for m in re.finditer(label+r'\s*(?:[:=为是约]\s*)?('+NUMBER+r')',s,re.I):
            if not any(x[1]==m.start(1) for x in get(fam)) and not (fam=='C' and a=='i2c_rise' and ranged and ranged.start(1)==m.start(1)):
                errs.append(m[0]+' 后缺少有效的对应单位')
    return errs,amb

def parse(question,context=None,provider='rules'):
    """Non-executing proposal. A model outage or ambiguous request never dispatches a solver."""
    ctx=context if isinstance(context,dict) else {}
    t=_task(question,ctx.get('project_id'),None);P={'id':'rules','called':False,'role':'deterministic grammar; not an LLM'}
    if not isinstance(question,str) or not question.strip() or len(question)>4000:
        return _result(t,[],['请输入 1–4000 字的验证问题'],{},P)
    if provider not in ('rules','local_qwen'):return _result(t,[],['不支持的模型提供者'],{},P)
    s=norm(question); options=_grammar(s); a=options[0] if len(options)==1 else None
    if provider=='local_qwen' and a=='divider_dc':
        P={'id':'rules-divider','called':False,'role':'新分压专项使用经验证的中文工况解析，不把它交给旧的模型分类器。'}
    elif provider=='local_qwen':
        try:guess,P=_model(s)
        except Exception as e:
            return _result(t,[],['本地模型不可用，未调用远程服务: '+type(e).__name__],{}, {'id':provider,'called':False})
        if a!=guess or len(options)!=1:
            return _result(t,['analysis'],[],{'analysis':options or list(ANALYSES)},P)
    if not a:return _result(t,['analysis'],[],{'analysis':options or list(ANALYSES)},P)
    t['analysis']=a;errs,amb=_fields(t,ctx,s)
    if errs or amb:t['review']={'errors':errs,'choices':amb}
    v=validate(t,ctx);v['provider']=P;return v
