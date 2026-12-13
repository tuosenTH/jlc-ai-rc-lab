"""Six frozen fixtures. Compare ngspice against analytic equations and independent SciPy roots/ODE."""
from pathlib import Path
import math
import argparse
import sys
import json

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from designlab.measurements import wave
from designlab.templates import measure
from designlab.inventory import digest
from designlab.statistics import bus_bench


def report(name,case,expected,actual,tolerance,unit,method,*,scope=''):
    err=[abs(x-y) for x,y in zip(expected,actual)]
    if not err or len(expected)!=len(actual) or not all(math.isfinite(y) for y in expected+actual):
        raise ValueError('独立对照数据不完整')
    return dict(name=name,method=method,unit=unit,tolerance=tolerance,peak_error=max(err),
                compared=len(err),status='pass' if max(err)<=tolerance else 'fail',
                netlist_sha256=digest(case['netlist']),netlist=case['netlist'],scope=scope,
                samples=[dict(reference=expected[i],measured=actual[i],error=err[i]) for i in sorted({0,len(actual)//2,len(actual)-1})])


def verify():
    from scipy.optimize import brentq
    from scipy.integrate import solve_ivp
    import numpy as np
    cases=[]
    rc=wave(['V1 src 0 1','R1 src out 1k','C1 out 0 1u IC=0'],{'out':'out_V'},.005,2e-6,initial=True)
    samples=rc['waveform']['rows']
    cases.append(report('RC 低通阶跃',rc,[1-math.exp(-t/.001) for t,v in samples],[v for t,v in samples],
                        2e-5,'V','一阶阶跃解析式 1 − exp(−t/RC)'))
    vt=8.617333262e-5*298.15
    lines=['Vtest src 0 0','D1 src out diode','R1 out 0 1k','.model diode D(IS=1e-12 N=1.5 TNOM=25)',
           '.options reltol=1e-7 abstol=1e-14','.temp 25']
    diode=measure(['DC rectifier',*lines,'.dc Vtest -1 2 .01','.end'],['out'],axis='v-sweep',end=2)
    rows=diode['rows']
    def solve_d(v):
        return brentq(lambda out:out/1000-1e-12*math.expm1((v-out)/(1.5*vt)),-.01,max(0,v)+.01)
    cases.append(report('二极管整流',diode,[solve_d(v) for v,y in rows],[y for v,y in rows],
                5e-6,'V','SciPy Brent 求根，逐点解 Shockley 方程与负载电流平衡'))
    # A common-emitter current driven in the active region. No Early effect or emitter degeneration.
    bjt=measure(['CC transfer','Vrail vp 0 5','Rc vp out 1k','Ib 0 base 0','Q1 out base 0 qn',
       '.model qn NPN(BF=100 IS=1e-14 BR=1 TNOM=25)','.temp 25','.options reltol=1e-7 abstol=1e-14',
       '.dc Ib 1u 30u 0.2u','.end'],['out'],axis='i-sweep',end=30e-6)
    rows=bjt['rows']
    cases.append(report('共射放大器',bjt,[5-1000*100*ib for ib,y in rows],[y for ib,y in rows],
                .00001,'V','有源区基极电流和集电极负载线，VCC − β × IB × RC',scope='仅限未饱和区。'))
    amp=measure(['Feedback','Vin src 0 0','Vbias pos 0 1.666666666666667','Rin src inv 20k',
          'Rf out inv 10k','Eamp out 0 pos inv 100000','.dc Vin 0 3.3 .025','.end'],['out','inv'],axis='v-sweep',end=3.3)
    rows=amp['rows']
    def solve_op(v):
        return float(np.linalg.solve(np.array([[1/20000+1/10000,-1/10000],[100000,1]]),np.array([v/20000,100000*5/3]))[1])
    cases.append(report('运放闭环反馈',amp,[solve_op(v) for v,y,z in rows],[y for v,y,z in rows],
                1e-7,'V','NumPy 独立解两节点导纳方程，保留 10⁵ 开环增益'))
    bus=bus_bench(3300,100e-12,3.3,40)
    cases.append(report('开漏上拉',bus,[math.log(7/3)*3300*100e-12],[bus['metrics']['rise_s']],.002e-9,'s',
                        '30%–70% 上升时间的解析式 ln(7/3) × R × C'))
    pwr=wave(['Vset vin 0 3.3','Rout vin out 10.05','Cout out 0 1.2u',
              'Iload out 0 PWL(0 .008 30u .008 31u .018 150u .018)'],{'out':'output_V'},150e-6,50e-9)
    points=pwr['waveform']['rows']
    def rhs(t,y):
        current=.008+min(.01,max(0,(t-30e-6)*1e4))
        return [((3.3-y[0])/10.05-current)/1.2e-6]
    result=solve_ivp(rhs,(0,151e-6),[3.3-.008*10.05],t_eval=[t for t,v in points],
                      method='DOP853',max_step=.2e-6,atol=1e-11,rtol=1e-11)
    if not result.success:
        raise ValueError('独立 ODE 积分失败。')
    cases.append(report('稳压负载跃变',pwr,result.y[0].tolist(),[v for t,v in points],.00002,'V',
                        'SciPy DOP853 求解相同输出阻抗、负载斜坡和电容的微分方程'))
    return cases


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    tests=verify()
    for row in tests:
        print(row['name'],row['status'],row['compared'],row['peak_error'],row['unit'])
    if args.out:
        args.out.parent.mkdir(parents=True,exist_ok=True)
        args.out.write_text(json.dumps(tests,indent=2,ensure_ascii=False),'utf8')
    if any(r['status']!='pass' for r in tests):
        raise SystemExit('存在独立对照失败')
