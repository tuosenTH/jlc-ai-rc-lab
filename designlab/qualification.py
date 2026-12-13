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
    tests.extend(check_derived(model,entry))
    return tests


def check_derived(model,entry):
    """Cross-check terminal behavior against analytical limits. These are not independent datasheet tests."""
    kind=model['kind'];p=model['params'];name=model['name']
    tests=[]
    def compare(title,observed,unit,expected,tol,deck,log,**conditions):
        tests.append(dict(name=title,observed=observed,unit=unit,criteria=dict(independent=False,
            expected=expected,tolerance=tol,**conditions),netlist=deck,log=log,
            passed=math.isfinite(observed) and abs(observed-expected)<=tol))
    if kind in ('Q','PNP') and (entry or {}).get('gain_band'):
        from .templates import compile_model,measure
        bound=entry['gain_band']
        low,high=[compile_model(kind,p|dict(beta=bound[k])) for k in ('minimum','maximum')]
        npn=kind=='Q'
        networks=['RC Lab BJT beta corner sensitivity','Vhigh high 0 5','Vin src 0 0']
        for tag,device in [('lo',low),('hi',high)]:
            networks.extend([f'Rb{tag} src b{tag} 100k',f'Rc{tag} '+('high' if npn else '0')+f' c{tag} 1k',
                  f'X{tag} c{tag} b{tag} '+('0' if npn else 'high')+' '+device['name'],*device['lib']])
        case=measure([*networks,'.temp 25','.dc Vin 0 5 .025','.end'],['clo','chi'],axis='v-sweep',end=5)
        measured=max(abs(a-b) for _,a,b in case['rows'])
        order=all(hi_v<=lo_v+1e-5 if npn else hi_v>=lo_v-1e-5 for _,lo_v,hi_v in case['rows'])
        tests.append(dict(name='增益上下限对集电极电压的最大影响',observed=measured,unit='V',
                     criteria=bound|dict(independent=False,source_V=5.,base_ohm=1e5,collector_ohm=1000.,
                        scope='同一工作点的增益范围用于 BF 敏感性扫描，未在原手册偏置下验证增益。'),
                     netlist=case['netlist'],log=case['log'],passed=order and measured>1e-8,
                     waveform=dict(columns=['input_V','增益下限 / V','增益上限 / V'],rows=case['rows'])))
    if kind=='PROG_CHARGER':
        from .templates import compile_model
        for rule in (entry or {}).get('limits',[]):
            if rule.get('kind')!='programmed_current':
                continue
            device=compile_model(kind,p|dict(rprog=rule['resistance_ohm']))
            value,deck,log=op([f"Vin src 0 {rule['vin_V']}",'Vcell bat 0 3.6','Vsense pin bat 0',
                  'X1 src 0 pin '+device['name'],'Bvalue out 0 V=I(Vsense)',*device['lib']],'out')
            tests.append(dict(name=f"手册恒流范围 · {rule['resistance_ohm']:g} Ω",observed=value,unit='A',
                         criteria=rule,netlist=deck,log=log,passed=rule['min_A']<=value<=rule['max_A']))
    if kind=='REG_FB':
        ideal=p['vref']*(1+p['upper']/p['lower'])
        load=1e3
        for title,vin in [('反馈分压稳态',ideal+p['drop']+1),('输入余量不足',ideal*.8+p['drop'])]:
            expected=min(vin-p['drop'],ideal)*load/(load+p['rout'])
            v,deck,log=op([f'Vin src 0 {vin}',f'Rl out 0 {load}','X1 src 0 out '+name,*model['lib']],'out')
            compare(title,v,'V',expected,max(.0001,1e-5*expected),deck,log,vin_V=vin,load_ohm=load)
    if kind=='RAIL_LOAD':
        current,deck,log=op([f"Vs src 0 {p['vdd']}",'X1 src 0 '+name,'Bvalue out 0 V=-I(Vs)',*model['lib']],'out')
        compare('单电源域指定工作点',current,'A',p['iq'],max(1e-12,p['iq']*.001),deck,log,vdd_V=p['vdd'])
    if kind=='SIGNED_ADC':
        lsb=p['ref']/(2**(int(p['bits'])-1))
        for title,vin,expected in [('负半量程',-p['ref']*.5,-2**(int(p['bits'])-2)),
                                   ('零输入',0.,0),('正满量程截幅',p['ref'],2**(int(p['bits'])-1)-1)]:
            value,deck,log=op([f'Vin src 0 {vin}','X1 src 0 0 out '+name,'Rl out 0 1meg',*model['lib']],'out')
            compare(title,value,'码',expected,.001,deck,log,differential_V=vin,lsb_V=lsb)
    if kind in ('FERRITE_Z','XTAL_F'):
        f=p['freq']
        lines=['RC Lab one-point impedance','Iin 0 x DC 0 AC 1','Rdc x 0 1e10','X1 x 0 '+name,*model['lib'],
               '.temp 25',f'.ac lin 1 {f} {f}','.end']
        raw,log=solve_deck(lines,['frequency','x'])
        measured=abs(1/(1/raw['x'][0]-1e-10))
        if kind=='FERRITE_Z':
            expected=p['z']
        else:
            expected=1/math.hypot(1/p['r'],2*math.pi*f*p['c0'])
        compare('标称频点阻抗幅值',measured,'Ω',expected,max(1e-6,.002*expected),'\n'.join(lines),log,frequency_Hz=f)
    if kind=='OP' and (entry or {}).get('confirmed_fields') and 'gbw' in entry['confirmed_fields']:
        gap=p['gbw']
        lines=['RC Lab AC unity feedback','Vdd vp 0 15','Vss vn 0 -15','Vin src 0 DC 0 AC 1',
               'X1 src out vp vn out '+name,'Rload out 0 100k',*model['lib'],'.temp 25',
               f'.ac dec 64 {gap/1000:.12g} {gap*20:.12g}','.end']
        raw,log=solve_deck(lines,['frequency','out'])
        rows=[(x.real,abs(y)) for x,y in zip(raw['frequency'],raw['out'])]
        if not rows or rows[-1][0]<gap*15 or any(not math.isfinite(f+v) for f,v in rows):
            raise ValueError('跟随器交流扫描未完成。')
        target=rows[0][1]/math.sqrt(2)
        cutoff=next((f+(g-f)*(a-target)/(a-b) for (f,a),(g,b) in zip(rows,rows[1:]) if a>=target>b),0.)
        compare('单位增益跟随器 −3 dB 带宽',cutoff,'Hz',gap,.05*gap,'\n'.join(lines),log,
                supply_V=[-15,15],load_ohm=1e5)
        tests[-1]['waveform']=dict(columns=['frequency_Hz','gain_V_V'],rows=rows)
    if kind=='VDD_SHUNT':
        from .templates import measure
        tau=p['rfeed']*p['cap']
        # The selected threshold is below the clamp. Compare with the closed-form RC crossing.
        notes=(entry or {}).get('rail_notes') or {}
        threshold=(notes.get('power_on_reset') or {}).get('value')
        threshold_known=bool(threshold and 0<threshold<min(p['bus'],p['target']))
        if not threshold_known:
            threshold=min(.5*p['bus'],.75*p['target'])
        expected=-tau*math.log1p(-threshold/p['bus'])
        step=expected/300
        lines=['RC Lab internal rail rise',f"Vbus src 0 PWL(0 0 {step/1000} {p['bus']})",
               'X1 src 0 out '+name,*model['lib'],'.temp 25',f'.tran {step} {expected*1.25} 0 {step}','.end']
        case=measure(lines,['out'],end=expected*1.25)
        crossing=next((t+(u-t)*(threshold-a)/(b-a) for (t,a),(u,b) in zip(case['rows'],case['rows'][1:]) if a<threshold<=b),0.)
        compare('内部电源钳位前的 RC 上升时间',crossing,'s',expected,.005*expected,case['netlist'],case['log'],
                threshold_V=threshold,bus_V=p['bus'],chip_current_A=0,reference='手册上电复位典型门限' if threshold_known else '台架读数门限')
        cap=notes.get('bypass_cap')
        if cap and not math.isclose(cap['value'],p['cap'],rel_tol=1e-6):
            from .templates import compile_model
            other=compile_model(kind,p|dict(cap=cap['value']))
            ref_time=expected*cap['value']/p['cap']
            end=max(expected,ref_time)*1.6
            dt=min(expected,ref_time)/180
            if end/dt<22000:
                lines=['RC Lab local decoupling comparison',f"Vbus src 0 PWL(0 0 {dt/1000} {p['bus']})",
                    'X1 src 0 actual '+name,'X2 src 0 suggested '+other['name'],*model['lib'],*other['lib'],
                    '.temp 25',f'.tran {dt} {end} 0 {dt}','.end']
                case=measure(lines,['actual','suggested'],end=end)
                def read(column):
                    pairs=[(row[0],row[column]) for row in case['rows']]
                    return next((t+(u-t)*(threshold-a)/(b-a) for (t,a),(u,b) in zip(pairs,pairs[1:])
                                if a<threshold<=b),0.)
                actual,ref=read(1),read(2)
                ratio=actual/ref if ref>0 else 0.
                compare('去耦电容改变后的上升时间比',ratio,'倍',p['cap']/cap['value'],
                        .005*p['cap']/cap['value'],case['netlist'],case['log'],threshold_V=threshold,
                        selected_s=actual,reference_s=ref,selected_F=p['cap'],reference_F=cap['value'],
                        reference_page=cap['page'],chip_current_A=0,bus_V=p['bus'])
                tests[-1]['waveform']=dict(columns=['time_s','所选电容 / V','手册建议 / V'],rows=case['rows'])
    return tests
