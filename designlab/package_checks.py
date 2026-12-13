"""Independent electrical checks on the assembled netlist, including the real external component values."""
import math

from .qualification import op
from .templates import measure,compile_model
from solver import solve_deck


def check_package(model,entry):
    p=model['params'];k=model['kind'];lib=model['lib'];name=model['name']
    tests=[]
    def test(title,actual,expected,tolerance,unit,netlist,log,**conditions):
        tests.append(dict(name=title,observed=actual,unit=unit,
            criteria=dict(expected=expected,tolerance=tolerance,independent=False,**conditions),
            passed=math.isfinite(actual) and abs(actual-expected)<=tolerance,netlist=netlist,log=log))
    def read(title,lines,probe,expected,tolerance=.002,unit='V',**conditions):
        value,deck,log=op([*lines,*lib],probe)
        test(title,value,expected,tolerance,unit,deck,log,**conditions)
    if k=='SENSOR_BUS9' and model.get('network'):
        for wire in model['network']['branches']:
            if wire['op']!='open_drain':
                continue
            node=wire['port'].lower()
            traces=[]
            for low in (0,1):
                device=compile_model(k,p|{node+'_low':low},network=model['network'])
                lines=['RC Lab driven and released bus',f"Vdd vp 0 {p['vdd']}",
                        f"Vstep src 0 PULSE(0 {p['vdd']} 2n .1n .1n 2u 4u)",
                        f"Rdata src sda {p['pull']}",f"Rclock src scl {p['pull']}",
                        'X1 sda 0 alert scl vp vp 0 0 0 '+device['name'],*device['lib'],'.temp 25','.tran 1n 1u 0 1n','.end']
                case=measure(lines,[node],end=1e-6)
                traces.append(case['rows'])
                expected=p['vdd']/(1+p['pull']*(1/p['rin']+1e-12+(1/p['ron'] if low else 1e-12)))
                test(node.upper()+(' 开漏下拉' if low else ' 释放上拉'),case['rows'][-1][1],expected,.01,'V',
                     case['netlist'],case['log'],pull_ohm=p['pull'],assumed_control=low)
            from .measurements import sample
            tests[-1]['waveform']=dict(columns=['time_s','释放 / V','下拉 / V'],
                rows=[[t,v,sample(traces[1],t,1)] for t,v in traces[0] if traces[1][0][0]<=t<=traces[1][-1][0]])
    if k=='CHARGE5':
        for ext in [p['rprog'],p['rprog']*2]:
            setpoint=p['kprog']/ext
            batt=max(0,p['target']-.6)
            vin=p['target']+p['head']+.5
            current=min(setpoint,(p['target']-batt)/p['rout'])
            lines=[f'Vin src 0 {vin}',f'Vbat bat 0 {batt}','Vtest cell bat 0',
                   'X1 chrg 0 cell src prog '+name,f'Rprog prog 0 {ext}','Rpull src chrg 10k','Bamp amp 0 V=i(Vtest)']
            read('外接 PROG 电阻 '+format(ext,'.6g')+' Ω',lines,'amp',current,max(1e-7,current*.002),'A',rprog_ohm=ext)
            if ext==p['rprog']:
                target=vin*p['ron']/(p['ron']+1e4) if current>max(1e-6,p['ratio']*setpoint) else vin
                read('恒流段指示端',lines,'chrg',target,.02)
                lines[1]=f"Vbat bat 0 {p['target']+.05}"
                read('恒压段末端指示释放',lines,'chrg',vin,.02)
        for rule in entry.get('limits',[]):
            if rule.get('kind')!='programmed_current':
                continue
            r=rule['resistance_ohm']
            observed,deck,log=op(['Vin vin 0 5','Vbat cell 0 3.6','Vtest bat cell 0',
                 'X1 led 0 bat vin prog '+name,f'Rext prog 0 {r}','Rup vin led 10k',
                 'Bvalue out 0 V=i(Vtest)',*lib],'out')
            tests.append(dict(name=f'恒流手册范围 · {r:g} Ω',unit='A',observed=observed,criteria=rule,
                passed=rule['min_A']<=observed<=rule['max_A'],netlist=deck,log=log))
    elif k=='BUCK6':
        for idx,upper in enumerate([p['upper'],p['upper']*.5,p['upper']]):
            enabled=idx!=2
            expected=p['vref']*(1+upper/p['lower']) if enabled else 0
            expected=min(expected,max(0,5-p['drop']))
            result=expected if expected<5-p['drop'] else expected*p['load']/(p['load']+p['rout'])
            lines=['Vin src 0 5',f"Ven en 0 {p['threshold']+1 if enabled else 0}",'X1 bs 0 fb en src lx '+name,
                 f"Lex lx out {p['inductance']}",'Cboot bs lx 100n',f'Rtop out fb {upper}',
                 f"Rbot fb 0 {p['lower']}",f"Rtest out 0 {p['load']}"]
            read(['原图分压稳态','反馈上臂减半','使能关断'][idx],lines,'out',result,max(.005,.005*result),
                 upper_ohm=upper,lower_ohm=p['lower'],enabled=enabled,vin_V=5)
    elif k=='SHUNT11':
        for state in (0,1):
            device=compile_model(k,p|dict(valid=state),network=model.get('network'))
            source=max(5,p['target']+1)
            lines=[f'Vin src 0 {source}','Vpu high 0 3.3',f"Rfeed src out {p['rfeed']}",
                   'X1 out 0 0 0 0 0 0 src 0 pg 0 '+device['name'],'Rpull high pg 10k']
            observed,deck,log=op([*lines,*device['lib']],'pg')
            vdd=(source*p['rz']+p['target']*p['rfeed'])/(p['rz']+p['rfeed'])
            expected=3.3/(1+1e4*(1e-12+state*.5*(1+math.tanh((vdd-p['reset'])/.005))/p['ron']))
            test('PG · 外部指定'+('握手成功' if state else '尚未握手'),observed,expected,.002,'V',deck,log,valid=state)
        cap=(entry.get('rail_notes') or {}).get('bypass_cap',{}).get('value')
        if cap and not math.isclose(cap,p['cap']) and 0<p['reset']<min(p['bus'],p['target']):
            tau=-p['rfeed']*math.log1p(-p['reset']/p['bus'])
            step=min(cap,p['cap'])*tau/150
            end=max(cap,p['cap'])*tau*1.6
            if end/step<=20000:
                cases=measure(['RC Lab package decoupling comparison',f"Vin src 0 PWL(0 0 {step/1000} {p['bus']})",
                    'X1 act 0 0 0 0 0 0 src 0 pg1 0 '+name,'X2 ref 0 0 0 0 0 0 src 0 pg2 0 '+name,
                    f"Rf1 src act {p['rfeed']}",f"Rf2 src ref {p['rfeed']}",f"C1 act 0 {p['cap']}",f"C2 ref 0 {cap}",
                    'Rp1 src pg1 10k','Rp2 src pg2 10k',*lib,'.temp 25',f'.tran {step} {end} 0 {step}','.end'],['act','ref'],end=end)
                def cross(j):
                    return next((a[0]+(b[0]-a[0])*(p['reset']-a[j])/(b[j]-a[j])
                        for a,b in zip(cases['rows'],cases['rows'][1:]) if a[j]<p['reset']<=b[j]),0)
                a,b=cross(1),cross(2)
                test('外接去耦升压时间比',a/b if b else 0,p['cap']/cap,.005*p['cap']/cap,'倍',cases['netlist'],cases['log'],
                     bus_V=p['bus'],threshold_V=p['reset'],selected_s=a,reference_s=b)
                tests[-1]['waveform']=dict(columns=['time_s','原图电容 / V','手册电容 / V'],rows=cases['rows'])
    elif k=='RHEOSTAT6':
        for code in sorted({0,p['code'],127}):
            dev=compile_model(k,p|dict(code=code))
            val,deck,log=op(['Vcc src 0 3.3','X1 src 0 src src 0 out '+dev['name'],'Iprobe 0 out 1u',*dev['lib']],'out')
            test('电阻码 '+format(code,'g'),val*1e6,p['rw']+p['r']*code/127,.005,'Ω',deck,log,code=code)
    elif k=='MONITOR10':
        for voltage in [-p['ref']*.5,p['ref']*.9]:
            lsb=model['derived']['lsb']
            expected=min(model['derived']['pos_max'],math.floor(voltage/lsb+.5))*lsb
            threshold=5*p['ron']/(4700+p['ron']) if expected>=p['trip'] else 5
            read('差分告警端电压',['Vcc high 0 5',f'Vin src 0 {voltage}','X1 0 0 out high high high 0 high 0 src '+name,
                   'Rpull high out 4700'],'out',threshold,.002,differential_V=voltage)
    elif k in ('SPI8','SPI9'):
        lines=['RC Lab SPI loading','Vdd high 0 3.3','Vin src 0 AC 1',
               'X1 high dout high 0 0 out high high '+('0 ' if k=='SPI9' else '')+name,
               f"Rsrc src out {p['rdrive']}",*lib,'.temp 25','.ac lin 1 10000000 10000000','.end']
        v,log=solve_deck(lines,['frequency','out'])
        expected=1/math.hypot(1+p['rdrive']/p['rin'],2*math.pi*1e7*p['cin']*p['rdrive'])
        test('时钟端 10 MHz 负载增益',abs(v['out'][0]),expected,.0001,'V/V','\n'.join(lines),log)
    elif k=='CRYSTAL4':
        lines=['RC Lab crystal admittance','Iin 0 tip AC 1','Rdc tip 0 1e10','X1 tip 0 0 0 '+name,
               *lib,'.temp 25',f".ac lin 1 {p['freq']} {p['freq']}",'.end']
        raw,log=solve_deck(lines,['frequency','tip'])
        val=abs(1/(1/raw['tip'][0]-1e-10))
        ref=1/math.hypot(1/p['r'],2*math.pi*p['freq']*(p['c0']+p['ccase']))
        test('标称频点阻抗',val,ref,max(.0001,.001*ref),'Ω','\n'.join(lines),log)
    elif k=='MOS_P9':
        read('关断态漏极',['Vdd high 0 5','X1 high high high high out out out out out '+name,'Rload out 0 100'],'out',0,.001)
    return tests
