"""Re-test the actual editable model at cited bias points after every change."""
import math
import re
from hashlib import sha256

from solver import solve_deck


def checked_pdf(raw,mpn,kind):
    """Use the existing reviewed column/temperature parser. Unknown revisions stay editable, never certified."""
    if not raw.startswith(b'%PDF-') or kind not in ('D','SCHOTTKY','Q','PNP'):
        return None
    from pdf_fit import REVIEWED
    from sheet_service import snapshots,execute
    digest=sha256(raw).hexdigest()
    sku=next((k for k,(part,sha) in REVIEWED.items() if mpn.upper()==part and sha==digest),None)
    if not sku:
        return None
    product=next(row for row in snapshots() if row['code']==sku)
    result=execute(product,pdf=raw)
    spec=result['spec']
    proof=spec['pdf_evidence']
    native=spec['native'][0]
    params={k:float(v) for k,v in re.findall(r'\b([A-Z]+)=([+\-eE.0-9]+)',native)}
    if spec['kind']=='D':
        vt=8.617333262e-5*298.15
        low=1e-4
        initial=low*params['RS']+params['N']*vt*math.log1p(low/params['IS'])
        values=dict(vf=initial,current=low,rs=params['RS'],n=params['N'])
        limits=[dict(kind='forward',current_A=.01,max_V=spec['expected'],independent=True,temperature_C=25)]
        target='SCHOTTKY' if kind=='SCHOTTKY' else 'D'
    else:
        values=dict(isat=params['IS'],beta=params['BF'],vaf=1e4)
        limits=[dict(kind='gain',vce_V=-1,ic_A=-.05,minimum=200,maximum=350,independent=False,temperature_C=25)]
        target='PNP' if 'PNP' in native else 'Q'
    return dict(source='已核对的手册修订',mpn=mpn,sku=sku,sha256=digest,kind=target,params=values,matched=True,
          conflicts=[],warnings=[spec['scope']],rows={},verified_rows=proof,limits=limits,reference=result['check'],
          assumed=['n'] if target in ('D','SCHOTTKY') else ['vaf'])


def op(lines,channel):
    deck=['RC Lab requalification',*lines,'.temp 25','.op','.end']
    raw,log=solve_deck(deck,[channel])
    reading=raw[channel][-1].real
    if not math.isfinite(reading):
        raise ValueError('工作点返回了无效数值。')
    return reading,'\n'.join(deck),log


def qualify(model,entry):
    kind=model['kind']
    params=model['params']
    name=model['name']
    tests=[]
    if kind in ('D','LED','ZENER','SCHOTTKY','TVS'):
        currents=[dict(kind='forward',current_A=params['current'],reference_V=params['vf'],independent=False)]
        currents.extend((entry or {}).get('limits',[]))
        for rule in currents:
            if rule['kind']!='forward':
                continue
            measured,deck,log=op([f"Ibias 0 out {rule['current_A']}",'X1 out 0 '+name,*model['lib']],'out')
            if 'max_V' in rule:
                passed=0<measured<=rule['max_V']
            else:
                passed=abs(measured-rule['reference_V'])<=max(.002,.01*rule['reference_V'])
            tests.append(dict(name='独立留出点' if rule['independent'] else '正向工作点回代',observed=measured,unit='V',
                              criteria=rule,passed=passed,netlist=deck,log=log))
    if kind in ('Q','PNP'):
        for rule in (entry or {}).get('limits',[]):
            if rule['kind']!='gain':
                continue
            measured,deck,log=op([f"Vbias vcc 0 {rule['vce_V']}",'Vsense col vcc 0',
                    f"Bservo base 0 V=1e5*(I(Vsense)+({rule['ic_A']}))",'Vbase b base 0','X1 col b 0 '+name,
                    'Bgain out 0 V=abs(I(Vsense)/max(1e-15,abs(I(Vbase))))',*model['lib']],'out')
            tests.append(dict(name='同偏置范围核对',observed=measured,unit='倍',criteria=rule,
                    passed=rule['minimum']<=measured<=rule['maximum'],netlist=deck,log=log))
    if kind in ('M','PMOS') and (entry or {}).get('fit_point'):
        point=entry['fit_point']
        sign=1 if kind=='M' else -1
        v,deck,log=op([f"Vg gate 0 {sign*point['gate_V']}",f'Itest 0 out {sign*.0001}',
                       'X1 out gate 0 '+name,*model['lib']],'out')
        value=abs(v)/.0001
        tests.append(dict(name='指定栅压下小电流导通电阻',observed=value,unit='Ω',criteria=point|dict(independent=False),
                          passed=abs(value/point['ron_ohm']-1)<.05,netlist=deck,log=log))
    if kind in ('LDO','LDO_EN','REF','PMIC','BUCK','CHARGE'):
        vout=params['target'];head=params['drop']
        for mode,vin,load,enabled in [('正常',vout+head+1,.1,True),('掉压',head+vout*.7,.1,True),
                    ('重载',vout+head+1,1.3,True)]+([('关断',vout+head+1,.1,False)] if kind=='LDO_EN' else []):
            r=max(1e-4,vout/(params['limit']*load))
            setpoint=max(0,min(vout,vin-head))
            target=min(params['limit']*r,setpoint*r/(params['rout']+r)) if enabled else 0
            nodes='src 0 out'
            lines=[f'Vsrc src 0 {vin}',f'Rload out 0 {r}']
            if kind=='LDO_EN':
                nodes='src 0 en out'
                level=params['threshold']+1 if bool(params['active'])==enabled else 0
                lines.append(f'Ven en 0 {level}')
            v,deck,log=op([*lines,'X1 '+nodes+' '+name,*model['lib']],'out')
            tests.append(dict(name=mode,observed=v,unit='V',criteria=dict(independent=False,expected_V=target,
                        load_ohm=r,vin_V=vin),passed=abs(v-target)<max(.005,.002*target),netlist=deck,log=log))
    return tests
