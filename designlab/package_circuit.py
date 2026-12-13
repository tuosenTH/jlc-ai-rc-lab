"""Read-only trial of a proposed package with its identifiable passive neighborhood."""
import re
import math

from .consistency import value
from .templates import measure


def neighborhood(g,part,kind,plan,entry):
    """Select by connectivity, not by hard-coded part IDs, labels, or sample-specific component values."""
    if kind not in ('BUCK6','CHARGE5','SHUNT11') or plan['problems']:
        return None
    terminals={role:plan['physical'][n]['net'] for role,n in plan['mapping'].items()}
    ground=terminals['GND']
    external=[]
    def component(a,b,device,field=None,optional=False):
        if a==b:
            raise ValueError('外围端点短接。')
        possible=[]
        for q in g['parts']:
            if q['id']==part['id'] or len(q['nets'])!=2 or set(q['nets'])!={a,b}:
                continue
            if q['kind']!=device and not (device=='L' and q['kind']=='UNSUPPORTED' and
                    re.fullmatch(r'\d+(?:\.\d+)?\s*[munpµμ]?[Hh]',str(q.get('value') or ''))):
                continue
            try:
                v=value(q['value'],device)
            except (ValueError,TypeError,KeyError):
                raise ValueError('无法确定实际外围参数。') from None
            if v<=0:
                raise ValueError('外围需要确切的正数参数。')
            possible.append(dict(id=q['id'],ref=q['ref'],value=q['value'],numeric=v,device=device,field=field,nets=[a,b]))
        if len(possible)!=1:
            if not possible and optional:
                return
            raise ValueError('外围支路不唯一或缺失。')
        external.extend(possible)
    try:
        if kind=='BUCK6':
            ref=entry['feedback']['output']
            vin=terminals['VIN'];fb=terminals['FB'];lx=terminals['LX']
            if len({ground,vin,fb,lx,ref})!=5:
                raise ValueError('降压级端点重合。')
            component(fb,ref,'R','upper')
            component(fb,ground,'R','lower')
            component(lx,ref,'L','inductance')
            component(fb,ref,'C',optional=True)
            component(terminals['BOOT'],lx,'C',optional=True)
            if terminals['EN']!=vin:
                component(terminals['EN'],vin,'R')
            assumptions=['输入按 0–5 V 扫描，负载按指定的纯电阻，其他支路开路。电感和电容只按直流稳态处理。']
        elif kind=='CHARGE5':
            vin=terminals['VCC'];ref=terminals['BAT']
            if len(set(terminals.values()))!=len(terminals):
                raise ValueError('充电器引脚共网，需要核对。')
            component(terminals['PROG'],ground,'R','rprog')
            assumptions=['5 V 供电，电池以 3.1–4.4 V 扫描源替代。指示灯支路以 10 kΩ 上拉替代。']
        else:
            vin=entry['shunt_network']['rfeed']['other']
            ref=terminals['VCC']
            component(vin,ref,'R','rfeed')
            component(ref,ground,'C','cap')
            component(vin,terminals['VBUS'],'R')
            component(terminals['CFG1'],ground,'R',optional=True)
            assumptions=['外部 VBUS 阶跃，未装配的 PG 上拉仅为测量负载。禁止推断充电协议结果。']
        if vin==ground or ref==ground or vin==ref:
            raise ValueError('输入、输出或地冲突。')
        relevant={vin,ref,*terminals.values()}
        if relevant & set((g.get('quarantine') or {}).get('nets',[])):
            raise ValueError('局部网络含待核对线段。')
        outside=[q['ref'] for q in g['parts'] if q['id'] not in {part['id'],*(r['id'] for r in external)}
                 and any(n in relevant and n not in (vin,ground) for n in q['nets'])]
        return dict(ports=terminals,vin=vin,ground=ground,output=ref,components=external,
                    excluded=outside,assumptions=assumptions)
    except (ValueError,KeyError) as exc:
        return dict(blocked='未能独立提取完整外围支路。'+str(exc)[:113])


def solve_slice(model,context):
    if not context or context.get('blocked'):
        return None
    kind=model['kind'];p=model['params']
    names={context['ground']:'0',context['vin']:'src',context['output']:'out'}
    def node(n):
        if n not in names:
            names[n]='n'+str(len(names))
        return names[n]
    ports={k:node(v) for k,v in context['ports'].items()}
    lines=['RC Lab physical pin slice','XDUT '+' '.join(ports[r] for r in model['ports'])+' '+model['name']]
    for j,component in enumerate(context['components']):
        a,b=component['nets']
        v=p.get(component['field'],component['numeric'])
        component['applied']=v
        component['changed']=not math.isclose(v,component['numeric'],rel_tol=1e-9,abs_tol=1e-20)
        lines.append(f"{component['device']}{j} {node(a)} {node(b)} {v:.15g}")
    if kind=='BUCK6':
        lines.extend(['Vin src 0 0',f"Rload out 0 {p['load']}"])
        analysis='.dc Vin 0 5 .025'
        columns=['输入 / V','输出 / V','反馈 / V','使能 / V']
        probes=['out',ports['FB'],ports['EN']]
        end=5;axis='v-sweep'
    elif kind=='CHARGE5':
        lines.extend(['Vin src 0 5','Vcell out 0 0',f"Rpull src {ports['CHRG']} 10k",'Btest meas 0 V=i(Vcell)'])
        analysis='.dc Vcell 3.1 4.4 .002'
        columns=['电池端 / V','充电电流 / A','指示脚 / V','编程脚 / V']
        probes=['meas',ports['CHRG'],ports['PROG']]
        end=4.4;axis='v-sweep'
    elif kind=='SHUNT11':
        lines.extend([f"Vin src 0 PWL(0 0 10n {p['bus']})",f"Rpull src {ports['PG']} 10k"])
        analysis='.tran 10u 50m 0 10u'
        columns=['时间 / s','内部供电 / V','PG / V','VBUS 检测 / V']
        probes=['out',ports['PG'],ports['VBUS']]
        end=.05;axis='time'
    else:
        return None
    case=measure([*lines,*model['lib'],'.temp 25',analysis,'.end'],probes,end=end,axis=axis)
    rows=case.pop('rows')
    return case|dict(waveform=dict(columns=columns,rows=rows),netmap=names,metric=dict(
        first=rows[0][1],last=rows[-1][1],maximum=max(x[1] for x in rows),samples=len(rows)),
        context=context,scope='仅复核所列原图支路与明确的外部激励。尚未批准或接入整板。')
