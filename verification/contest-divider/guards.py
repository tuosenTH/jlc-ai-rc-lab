import sys,json
from pathlib import Path
HERE=Path(__file__).resolve().parent;sys.path.insert(0,str(HERE.parents[1]))
from contest_divider_closure import execute,graph,demo_files,QUESTION
from contest_intent import parse
from contest_circuit import execute as sweep
context=dict(project_id='external',refs=['R1','R2'],nets=['VDD','OUT','GND'],resistor_pairs=[{'ref':'R1','nets':['VDD','OUT']},{'ref':'R2','nets':['OUT','GND']}])
assert parse(QUESTION,context,provider='local_qwen')['status']!='ready'
p=parse(QUESTION,context,provider='rules')
assert p['status']=='ready' and p['provider']['called'] is False,p
assert p['task']['targets']==dict(supply_net='VDD',output_net='OUT',ground_net='GND',top_ref='R1',bottom_ref='R2'),p
assert p['task']['parameters']['divider_load_range_ohm']==[10000,100000]
assert p['task']['parameters']['divider_output_band_V']==[2.25,2.60]
t=dict(**p['task']['parameters'],supply_net='VDD',output='OUT',ground='GND',top_ref='R1',bottom_ref='R2')
g=graph(demo_files());before=[(x['value'],x['nets']) for x in g['parts']]
def run(**k):return execute(dict(t,**k),g)
r=run(divider_idle_limit_mA=.3)
assert r['closure']['status']=='no_e24_candidate' and 'revised_project' not in r['closure'],r.get('error')
u=run(divider_output_band_V=[2.25,2.40])
assert u['closure']['before_load_window']['verified_max_edge']['last_V']>2.4 and u['closure']['before_load_window']['verified_max_edge']['first_V']<2.4
extra=dict(g,parts=g['parts']+[{'ref':'R3','kind':'R','nets':['OUT','GND'],'value':'5k'}]);f=execute(t,extra)
assert f['status']=='needs_input' and not f['cases']
bad=dict(t);del bad['divider_r_tol_pct']
assert execute(bad,g)['status']=='needs_input'
assert before==[(x['value'],x['nets']) for x in g['parts']]
for a in ('rc_cutoff','i2c_rise'):
    rr=sweep(dict(analysis=a))
    assert rr['status']=='completed' and len(rr['cases'])==2
(HERE/'guard-tests.json').write_text(json.dumps({'local_rule':p['provider'],'impossible_idle_rejected':True,'light_load_limit_verified':True,'extra_branch_rejected':True,'missing_tolerance_rejected':True,'RC_and_I2C_regression':True},ensure_ascii=False,indent=2),encoding='utf8')
print('Topology, upper crossing, no-candidate power budget, extra branch, RC and I2C passed')

