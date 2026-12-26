"""Recalculate the phase-A limits against hand equations and an independent PWL conductance deck."""
import argparse
from bisect import bisect_left
import hashlib
import json
from math import exp
import os
from pathlib import Path
import platform
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from designlab.bench_service import BenchSessions
from solver import solve_deck


def require(condition, message):
    if not condition:
        raise ValueError(message)


def interpolate(times,values,t):
    j=bisect_left(times,t)
    if j==0:
        return values[0]*t/times[0]
    if j==len(times):
        return values[-1]
    return values[j-1]+(values[j]-values[j-1])*(t-times[j-1])/(times[j]-times[j-1])


def simulate(step, out):
    pool=BenchSessions()
    try:
        params=dict(r_ohm=1000, c_F=1e-6, input_V=1, step_ns=step)
        switch=dict(at_ns=1_000_000, change=dict(r_ohm=2000))
        live=pool.apply(dict(settings=params, until_ns=3_000_000, events=[switch]))
        fixed=pool.apply(dict(settings=dict(params,r_ohm=2000), until_ns=1_000_000))
    finally:
        pool.close()
    e,=live['events']
    left, right=e['before'], e['after']
    limit=exp(-1)
    tests=[
        ('before_V', left[2], 1-limit, .001),
        ('before_A', left[3], limit*.001, 1e-6),
        ('after_V', right[2], 1-limit, .001),
        ('after_A', right[3], limit*.0005, 1e-6),
        ('end_V', live['rows'][-1][2], 1-exp(-2), .001),
        ('fixed_V', fixed['rows'][-1][2], 1-exp(-.5), .001),
    ]
    require(left[0]==right[0]==.001 and left[2]==right[2], 'energy state changed at a switch')
    for key, value, exact, tol in tests:
        require(abs(value-exact)<=tol, key)
    require('R1 src out 2000' in fixed['netlist'] and 'alter R1 = 2000' in e['commands'], 'change absent')
    require(live['samples']==live['callbacks'] and fixed['samples']==fixed['callbacks'], 'callback mismatch')
    # One uninterrupted .tran, no stop/alter/resume and no use of the live worker.
    # Conductance transitions over 1 ns; the affine ramp is not an ideal discontinuity.
    deck=['RC comparison - control 1 mS to 0.5 mS in 1 ns',
          'Vin src 0 1','Vg ctrl 0 PWL(0 1 1m 1 1.000001m 0.5 3m 0.5)',
          'Bres src out I=V(src,out)*V(ctrl)*1m','C1 out 0 1u IC=0',
          '.options reltol=1e-8 abstol=1e-13 vntol=1e-10 method=trap',
          f'.tran {step}n 3m 0 {step}n uic','.end']
    (out/f'pwl-{step}ns.cir').write_text('\n'.join(deck)+'\n','ascii')
    vectors,logs=solve_deck(deck,['time','out'])
    times=[z.real for z in vectors['time']]
    values=[z.real for z in vectors['out']]
    require(abs(times[-1]-.003)<1e-12, 'incomplete reference')
    pwl=max(abs(row[2]-interpolate(times,values,row[0])) for row in live['rows'])
    analytic=max(abs(v-(1-exp(-min(t,.001)/.001-max(0,t-.001)/.002))) for t,_,v,_,_ in live['rows'])
    require(max(pwl,analytic)<.001,'trace mismatch')
    return dict(step_ns=step,points=live['samples'],callbacks=live['callbacks'],revision=live['revision'],
                parameters=live['settings'],event=e,netlist=live['netlist'],fixed_netlist=fixed['netlist'],
                diagnostics=live['diagnostics'],reference_log=logs,reference_points=len(times),
                max_analytic_error_V=analytic,max_pwl_error_V=pwl,
                tests={k:dict(actual=x,exact=y,error=abs(x-y),limit=t) for k,x,y,t in tests})


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=ROOT/'work'/'bench-acceptance')
    out=parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    cases=[simulate(s,out) for s in (1000,500)]
    changes={k:abs(v['actual']-cases[1]['tests'][k]['actual']) for k,v in cases[0]['tests'].items()}
    require(all(x<cases[0]['tests'][k]['limit'] for k,x in changes.items()), changes)
    dll=Path(os.environ.get('NGSPICE_DLL',r'E:\KiCad\bin\ngspice.dll'))
    evidence=dict(python=platform.python_version(),dll=dll.name,dll_sha256=hashlib.sha256(dll.read_bytes()).hexdigest(),
                  cases=cases,refinement_difference=changes,passed=True)
    (out/'values.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),'utf8')
    print('Checked live, PWL, analytic and fixed cases', json.dumps(changes))
    for case in cases:
        print(case['step_ns'],case['max_analytic_error_V'],case['max_pwl_error_V'])


if __name__=='__main__':
    main()
