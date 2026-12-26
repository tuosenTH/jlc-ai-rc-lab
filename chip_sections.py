"""Find local IC circuits by package pin numbers and electrical connectivity, independent of reference labels."""
from collections import defaultdict
import math
import re

from chip_models import LIB,opamp,comparator,shunt,positive
from circuit import magnitude
from dynamic_models import solve_case


ALIASES={'TL072IP':'TL072','TL072CP':'TL072','TL072CDR':'TL072','LM393P':'LM393',
    'LM393DR':'LM393','LM393D':'LM393','LM358P':'LM358','LM358DR':'LM358','LM358D':'LM358',
    'MCP6002-I/SN':'MCP6002','NE5532P':'NE5532','LMP7721MAX/NOPB':'LMP7721',
    'LMP7721MA/NOPB':'LMP7721','INA226AIDGST':'INA226','INA226AIDGSR':'INA226',
    'LM324DR':'LM324','MCP4017T-103E/LT':'MCP4017-103',
    'TPS5450QDDARQ1':'TPS5450-Q1','TPS5450DDAR':'TPS5450'}
DUAL={'TL072','LM358','NE5532','OPA2197','MCP6002','TLV9002','LM393','LM2903'}
QUAD={'TL074','LM324','OPA4197','MCP6004','TLV9004'}
# Each tuple is (non-inverting, inverting, output), then positive and negative rails.
MAPS={**{m:([(3,2,1),(5,6,7)],8,4) for m in DUAL},
      **{m:([(3,2,1),(5,6,7),(10,9,8),(12,13,14)],4,11) for m in QUAD},
      'LMP7721':([(1,8,4)],6,3),
      'TL071':([(3,2,6)],7,4)}
GROUND={'GND','AGND','VSS','DGND','0'}


def rail(net):
    n=net.split(':')[-1].upper().split('_')[-1]
    if n in GROUND:return 0.
    m=re.fullmatch(r'([+-]?\d+(?:\.\d+)?)V(\d*)',n)
    if m and not (m[2] and '.' in m[1]):return float(m[1]+('.'+m[2] if m[2] else ''))


def polarity(role):
    s=role.upper().replace('–','-').replace('−','-').strip()
    if s in ('VCC+','VCC','VDD','VP','V+','VS+'):return 'vp'
    if s in ('VCC-','VSS','GND','VN','V-','VS-'):return 'vn'
    if 'OUT' in s:return 'out'
    if s in ('POS','+','NONINV') or ('IN' in s and '+' in s):return 'plus'
    if s in ('NEG','-','INV') or ('IN' in s and '-' in s):return 'minus'
    return None


def inspect(graph):
    groups=defaultdict(list)
    nets=defaultdict(list)
    for p in graph['parts']:
        groups[p['ref']].append(p)
        for n in set(p['nets']):nets[n].append(p)
    found=[];unmatched=[]
    def passive(n,other=None,typ='R'):
        pairs=[]
        for p in nets[n]:
            if (p['kind']!=typ or len(p['nets'])!=2 or len(set(p['nets']))!=2 or
                    p.get('unresolved') or len(groups[p['ref']])!=1):continue
            far=next(v for v in p['nets'] if v!=n)
            if other is None or far==other:
                pairs.append(dict(ref=p['ref'],value=magnitude(p['value'],typ),to=far))
        return pairs
    def item(info,mode,**extra):
        found.append(dict(info,id='IC'+str(len(found)+1),mode=mode,**extra))
    for ref,parts in sorted(groups.items()):
        names=[]
        for p in parts:
            meta=p.get('sourceMetadata') or {}
            name=str(meta.get('mpn') or p.get('value') or '').strip().upper()
            names.append(ALIASES.get(name,name))
        model=names[0]
        if model not in LIB and model!='RP2040':continue
        if len(set(names))!=1 or (len(parts)>1 and (not parts[0].get('sku') or len({p.get('sku') for p in parts})!=1)):
            unmatched.append(ref+' 同位号型号不一致或缺少封装身份');continue
        pins={};roles={};bad=False
        for p in parts:
            if not (len(p.get('pin_numbers',[]))==len(p.get('pin_roles',[]))==len(p['nets'])):
                bad=True;break
            for number,role,n in zip(p['pin_numbers'],p['pin_roles'],p['nets']):
                if not str(number).isdigit() or int(number) in pins:bad=True;break
                pins[int(number)]=n;roles[int(number)]=role
        if bad:
            unmatched.append(ref+' 引脚编号重复或不明确');continue
        info=dict(ref=ref,model=model,manufacturer=(parts[0].get('sourceMetadata') or {}).get('manufacturer'),
                  pins={str(i):[roles[i],n] for i,n in pins.items()})
        if model in MAPS:
            channels,vp,vn=MAPS[model]
            if not {vp,vn}<=pins.keys() or polarity(roles[vp])!='vp' or polarity(roles[vn])!='vn':
                unmatched.append(ref+' 正负电源脚未核对');continue
            for index,(plus,minus,output) in enumerate(channels):
                label=ref+'.'+'ABCD'[index]
                if (not {plus,minus,output}<=pins.keys() or
                    [polarity(roles[i]) for i in (plus,minus,output)]!=['plus','minus','out']):
                    unmatched.append(label+' 输入输出极性与脚位不匹配');continue
                pos,neg,out=(pins[i] for i in (plus,minus,output))
                plus_rail,minus_rail=pins[vp],pins[vn]
                hi,lo=rail(plus_rail),rail(minus_rail)
                node=dict(channel=label,positive=pos,negative=neg,output=out,
                          plus_rail=plus_rail,minus_rail=minus_rail,high_V=hi,low_V=lo)
                if pos==neg or pos==out or None in (hi,lo) or hi<=lo:
                    unmatched.append(label+' 未使用、正反馈或电源条件未确定');continue
                if LIB[model]['kind']=='comparator':
                    pulls=passive(out,plus_rail)
                    if len(pulls)==1:
                        other=[r for r in passive(pos) if r['to']!=out]
                        divider=[]
                        if len(other)==1:
                            divider=[r for r in passive(other[0]['to']) if r['to']!=pos]
                        item(info,'collector',**node,pull=pulls[0],feedback=passive(pos,out),
                             series=other,divider=divider)
                    else:unmatched.append(label+' 未找到唯一上拉')
                    continue
                if not LIB[model]['supply_V'][0]<=hi-lo<=LIB[model]['supply_V'][1]:
                    unmatched.append(label+' 电源跨度超出模型范围');continue
                fb=passive(neg,out)
                caps=passive(neg,out,'C')
                legs=[q for q in passive(neg) if q['to']!=out]
                divider=passive(pos)
                if neg==out:
                    item(info,'follower',**node)
                elif len(fb)==1 and len(legs)==1 and not passive(pos,out):
                    item(info,'feedback',**node,feedback=fb[0],caps=caps,leg=legs[0],divider=divider,
                         omitted=[f"{x['ref']} {x['value']}" for x in nets[neg] if x['kind']=='UNSUPPORTED' and x['ref']!=ref])
                else:unmatched.append(label+' 反馈结构超出当前模板')
        elif model=='INA226' and {9,10}<=pins.keys() and polarity(roles[9])=='minus' and polarity(roles[10])=='plus':
            rs=passive(pins[10],pins[9])
            if len(rs)==1:item(info,'shunt',resistor=rs[0])
            else:unmatched.append(ref+' 缺少唯一差分采样电阻')
        elif model=='ME6211C33M5G-N' and [roles.get(i) for i in (1,2,3,5)]==['VIN','VN','CE','VOUT'] and rail(pins[2])==0:
            for r in passive(pins[5]):
                caps=passive(r['to'],pins[2],'C')
                if caps and len(passive(r['to']))==1:
                    roles_out={str(role).upper().strip() for q in nets[r['to']] if q['kind'] not in ('R','C','TERMINAL')
                               for role,n in zip(q.get('pin_roles',[]),q['nets']) if n==r['to']}
                    if roles_out & {'NRST','RST','RESET','RESET#','/RESET','NRESET','RSTN','RESET_N','RESETB'}:
                        # A reset input with a pull-up is not a supply-current load.
                        continue
                    power=bool(roles_out & {'VDD','PVDD','DVDD','AVDD','VCC','VDDA','VDDIO','VP','VIN','VBAT'})
                    item(info,'regulated_rc',input=pins[1],enable=pins[3],output=r['to'],resistor=r,caps=caps,
                         power_load=power,load_roles=sorted(roles_out))
        elif model in ('TPS5450-Q1','TPS5450') and roles.get(4)=='VSENSE' and roles.get(7)=='VIN' and roles.get(8)=='PH':
            upper=passive(pins[4])
            links=[p for p in nets[pins[4]] if p['ref'].startswith('R') and p['value'] in ('0','0Ω','0R') and len(p['nets'])==2]
            if len(upper)==1 and len(links)==1 and pins.get(6) and rail(pins[6])==0:
                tap=next((n for n in links[0]['nets'] if n!=pins[4]),None)
                pots=[p for p in nets.get(tap,[]) if p['value']=='MCP4017T-103E/LT' and
                      dict(zip(p['pin_roles'],p['nets'])).get('W')==tap and
                      dict(zip(p['pin_roles'],p['nets'])).get('B')==pins[6]]
                inductors=[p for p in nets[pins[8]] if p['ref'].upper().startswith('L') and
                           set(p['nets'])=={pins[8],upper[0]['to']}]
                if len(pots)==1 and len(inductors)==1:
                    item(info,'buck_program',inductor=inductors[0]['ref'],upper=upper[0],jumper=links[0]['ref'],pot=pots[0]['ref'],
                         output=upper[0]['to'],pot_model=LIB['MCP4017-103'])
                    continue
            unmatched.append(ref+' 未识别外部可调反馈，保留独立台架')
        elif model=='RP2040':
            for i,role in roles.items():
                if not re.fullmatch(r'GPIO\d+',role) or int(role[4:])>29:continue
                pin=int(role[4:])
                # QFN-56: GP0/1 at 2/3, GP2..7 at 4..9, GP8/9 at 11/12.
                expected={0:2,1:3,**{j:j+2 for j in range(2,8)},8:11,9:12,
                          **{j:j+3 for j in range(10,16)},**{j:j+11 for j in range(16,22)},
                          **{j:j+12 for j in range(22,26)}}
                if expected.get(pin)!=i:continue
                for r in passive(pins[i]):
                    if r['value']<=1000 and rail(r['to']) is None and any(
                            q['kind']=='TERMINAL' or q['ref'].startswith(('J','H','CN')) for q in nets[r['to']]):
                        item(info,'gpio',pin=pin,network=pins[i],resistor=r,output=r['to'])
        else:
            unmatched.append(ref+' '+model+' 仅有独立台架或引脚、外围网络未核实')
    for follower in [m for m in found if m['mode']=='follower']:
        for inv in [m for m in found if m['mode']=='feedback' and m['model']==follower['model']]:
            if (follower['output']==inv['leg']['to'] and divider_bias(inv) is not None and
                (follower['plus_rail'],follower['minus_rail'])==(inv['plus_rail'],inv['minus_rail'])):
                pair=inv.copy()
                pair.pop('mode');pair.pop('id')
                pair.update(channel=follower['channel']+' → '+inv['channel'],upstream=follower)
                item(pair,'cascade')
    if graph.get('quarantine'):
        from designlab.quarantine import touches
        affected=set(graph['quarantine']['nets'])
        unmatched.extend(m['ref']+' 与未确认线段相连，暂停支路试算' for m in found if touches(m,affected))
        found=[m for m in found if not touches(m,affected)]
    in_use={m['pot'] for m in found if m['mode']=='buck_program'}
    return dict(modules=found,unmatched=[s for s in unmatched if s.split()[0] not in in_use])


def divider_bias(m):
    d=m.get('divider',[])
    if len(d)==2 and all(rail(x['to']) is not None for x in d):
        return sum(rail(x['to'])/x['value'] for x in d)/sum(1/x['value'] for x in d)


def stage(m,settings,*,fixture_margin=None):
    """Simulate a local stage, declaring every cut or substituted boundary."""
    mode=m['mode'];model=m['model']
    scope=['按芯片系列近似，型号和脚号用于匹配，不代表原厂模型。仅包含列出的支路，外接器件及未列负载断开，电源为理想源。']
    if mode=='gpio':raise ValueError('请通过固件联调入口运行此 GPIO 网络')
    task=dict(module=m,model=LIB[model])
    if mode=='buck_program':
        from chip_models import rheostat,reg_model,op_point
        code=settings.get('code',64)
        lower=rheostat(code);upper=m['upper']['value']
        vin=positive(settings.get('vin_V',12),5.5,36)
        target=LIB[model]['reference_V']*(1+upper/lower)
        if target>vin-.5:raise ValueError('该设定电压超出假设的输入裕量，停止给出稳压读数。')
        task.update(code=code,lower_ohm=lower,vin_V=vin)
        c=op_point([f'Vin vin 0 {vin}',*reg_model(model,target,100),
                    f'Rtop out fb {upper}',f'Rpot fb 0 {lower}'],['out','fb'])
        v=c['metrics']
        if abs(v['fb']-LIB[model]['reference_V'])>.005:raise ValueError('反馈复核失败')
        text=f"电位器码 {code}，设定 {target:.4f} V，100 Ω 负载下 {v['out']:.4f} V，反馈 {v['fb']:.4f} V。"
        scope.append('假设已使能、0 Ω 跳线已装、NC 不装，数字电位器已写入。仅验证反馈设定与稳态，未模拟开关纹波、调节环路或 I²C。')
    elif mode=='shunt':
        current=positive(settings.get('current_A',1),-10,10)
        c=shunt(m['resistor']['value'],current)
        v=c['metrics']
        task['current_A']=current
        text=f"{m['resistor']['ref']} 差分压降 {v['shunt_V']*1000:.4g} mV，原始码 {v['code']}。"
        scope.append('假设 5 V 总线和指定电流。未模拟 I²C、校准和数字滤波。')
        if v['overflow']:text+=' 量程溢出，已限幅。'
    elif mode=='regulated_rc':
        from chip_models import reg_model
        vin=positive(settings.get('vin_V',4.2),2,6)
        load=positive(settings.get('load_ohm',330),33,1e6)
        r=m['resistor']['value'];cap=sum(x['value'] for x in m['caps'])
        tau=cap/(1/(r+.05)+1/load)
        task.update(vin_V=vin,load_ohm=load,tau_s=tau)
        deck=[f'Vin vin 0 {vin}',*reg_model(model,3.3,1e12),
              f'Rfilter out load {r:.14g}',f'Cfilter load 0 {cap:.14g} IC=0',
              f'Rext load 0 {load}', '.ic v(load)=0']
        # Start with an uncharged filter capacitor under a pre-enabled equivalent supply.
        from solver import solve_deck
        deck=['Regulated output and post-filter',*deck,f'.tran {tau/150} {8*tau} 0 {tau/150} uic','.end']
        raw,log=solve_deck(deck,['time','load','out'])
        rows=[[t.real,a.real,b.real] for t,a,b in zip(raw['time'],raw['load'],raw['out'])]
        ref=min(3.3,vin-.1)*load/(load+r+.05)
        if rows[-1][0]<tau*7.99 or abs(rows[-1][1]-ref)>.002:raise ValueError('供电支路未达到预期稳态')
        c=dict(name='使能后滤波节点',metrics=dict(last_V=rows[-1][1],steady_V=ref),waveform=dict(
            columns=['time_s','filtered_V','regulator_V'],rows=rows),netlist='\n'.join(deck),log=log)
        text=f"等效负载 {load:g} Ω，后级稳态估计 {ref:.4f} V，8τ 末值 {rows[-1][1]:.4f} V。"
        scope.append('使能已拉高，LDO 采用 0.1 V 固定压差和 50 mΩ 等效内阻，仅看后级 RC。未模拟启动限流、过温、环路和编解码器。')
    elif mode=='collector':
        high=m['high_V'];low=m['low_V']
        ref=divider_bias(m)
        retained=(ref is not None and len(m['feedback'])==len(m['series'])==1)
        if retained:
            network=[f'Rfb pos out {m["feedback"][0]["value"]}',f'Rs pos mid {m["series"][0]["value"]}']
            for i,d in enumerate(m['divider']):
                network.extend([f'Vref{i} b{i} 0 {rail(d["to"])}',f'Rdiv{i} b{i} mid {d["value"]}'])
        else:
            ref=low+.35*(high-low);network=[f'Vref pos 0 {ref}']
        task.update(reference_V=ref,feedback_retained=retained)
        c=solve_case('开集电极和原上拉电阻',[f'Vdd vp 0 {high}',f'Vss vn 0 {low}',
            *network,f'Vin neg 0 PWL(0 {ref-.2} 1u {ref-.2} 3u {ref+.2} 5u {ref+.2})',
            f'Rup vp out {m["pull"]["value"]}','Cext out 0 20p','Xcmp pos neg vn out cmp',*comparator()],
            {'out':'output_V','neg':'minus_V'},5e-6,5e-9)
        v=c['waveform']['rows']
        if v[0][1]<high-.1 or v[-1][1]>low+.3:raise ValueError('上拉与输出状态未通过复核')
        text=f"原上拉 {m['pull']['ref']}，输出从 {v[0][1]:.4g} V 变为 {v[-1][1]:.4g} V。"
        scope.append('外部 20 pF 和反相端斜坡激励。'+('保留原分压和正反馈。' if retained else '正端替换为固定参考，未验证原滞回。'))
        if model in ('LM393','LM2903') and ref+.2>high-1.5:
            text+=' 输入超过 V+−1.5 V 的同系列参考共模上界，波形仅作逻辑趋势演示。'
            c['metrics']['outside_common_mode']=True
    else:
        hi,lo=m['high_V'],m['low_V']
        freq=positive(settings.get('hz',1000),10,1e6)
        amp=positive(settings.get('amplitude_V',.1),.001,5)
        bias=divider_bias(m)
        center=(hi+lo)/2 if bias is None else bias
        base=positive(settings.get('bias_V',0 if mode=='cascade' and lo<0 else center),lo,hi)
        lines=[f'Vdd vp 0 {hi}',f'Vss vn 0 {lo}',f'Vin src 0 sin({base} {amp} {freq})',
               'Rfixture out 0 100k']
        task.update(hz=freq,amplitude_V=amp,bias_V=base)
        if mode=='follower':
            lines+=['X1 src out vp vn out amp']
            scope.append('保留同相跟随接法，正端使用外部正弦源。')
        else:
            rin=m['leg']['value'];rf=m['feedback']['value']
            driving='src'
            if mode=='cascade':
                driving='inter'
                lines+=['Xpre src inter vp vn inter amp']
                scope.append('两个运放通道在同一网表中求解。第一级同相端外接信号，级间连接与负载来自图纸。')
            lines+=[f'Rin {driving} neg {rin}',f'Rf out neg {rf}','X1 pos neg vp vn out amp']
            for i,cap in enumerate(m['caps']):lines.append(f'Cf{i} out neg {cap["value"]}')
            if bias is None:
                lines+=[f'Vref pos 0 {center}']
                scope.append('同相端以电源中点为参考，反相支路的远端使用正弦源，保留反馈阻容。')
            else:
                for i,d in enumerate(m['divider']):
                    lines.extend([f'Vb{i} b{i} 0 {rail(d["to"])}',f'Rb{i} b{i} pos {d["value"]}'])
                scope.append('同相端保留图中分压，两电源电压按网络名解释。'+('输入电阻的远端改接正弦源。' if mode!='cascade' else ''))
            if m['omitted']:scope.append('未计入的支路：'+'、'.join(m['omitted']))
        if fixture_margin is None:
            lines+=opamp(model)
        else:
            margins=[positive(fixture_margin,.5,2)]*2
            task['model']={**LIB[model],'assumed_margin_V':margins}
            lines+=opamp(model,margins=margins)
        tau=0 if mode=='follower' else rf*sum(x['value'] for x in m['caps'])
        cycles=max(4,2+math.ceil(7*tau*freq))
        if cycles>90:raise ValueError('当前频率需要更长的反馈建立时间，请降低检查频率。')
        probes={'out':'output_V','src':'input_V'}
        if mode=='cascade':probes['inter']='stage1_V'
        if fixture_margin is not None:
            probes.update({'x1.buf':'buffer_V','x1.dom':'internal_V'})
        c=solve_case('局部输出',lines,probes,cycles/freq,1/(freq*300))
        vals=[r[1] for r in c['waveform']['rows'] if r[0]>=(cycles-2)/freq]
        gain=(max(vals)-min(vals))/(2*amp)
        c['metrics'].update(min_V=min(vals),max_V=max(vals),gain_pp=gain)
        ideal=1 if mode=='follower' else rf/rin/math.hypot(1,2*math.pi*freq*tau)
        c['metrics']['ideal_linear_gain']=ideal
        text=f'输出 {min(vals):.4g}–{max(vals):.4g} V，峰峰值增益 {gain:.4g}，理想线性增益幅值 {ideal:.4g}。'
        if mode=='cascade':
            dc=bias*(1+rf/rin)-base*rf/rin
            c['metrics']['expected_center_V']=dc
            text+=f' 理想偏置中心 {dc:.4g} V。'
        if abs(gain-ideal)>.05*ideal:
            text+=' 偏差超过 5%，请检查削顶、带宽和偏置。'
            c['metrics']['gain_warning']=True
        scope.append('100 kΩ 输出负载，未验证输入共模、真实输出摆幅、失调和负载稳定性。')
    return dict(kind=mode,title=m.get('channel',m['ref'])+' · '+model,diagnosis=text,
                status='attention' if c['metrics'].get('gain_warning') or c['metrics'].get('overflow') or c['metrics'].get('outside_common_mode') else 'measured',scope=scope,task=task,cases=[c],changes=[])
