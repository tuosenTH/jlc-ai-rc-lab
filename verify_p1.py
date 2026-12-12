"""P1 integration and numerical guards. No public downloads or API keys required."""
from importlib.util import find_spec
import unittest

from device_params import validate_model
from dynamic_models import CONFIG,characterize,lujing_recovery
from editor_topology import on,wire_index
from pcb_multi import SIGNAL,SHEET,example,signal,plane
from simulation_agent import example as schematic,run_agent
from verify_powered import inverter,op_fixture,operating
from solver import run
from tools.benchmark_projects import totals,probe


class Dynamics(unittest.TestCase):
    def test_step_refinement_and_expected_changes(self):
        checks=characterize()
        d,m,u,q=[c['cases'][1]['metrics'] for c in checks]
        self.assertTrue(all(max(c['task']['relative_changes'].values())<.02 for c in checks))
        self.assertTrue(0<d['trr25_ns']<20)
        self.assertGreater(d['q25_nC'],0)
        self.assertGreater(m['drain_fall_ns'],checks[1]['cases'][0]['metrics']['drain_fall_ns'])
        self.assertAlmostEqual(u['slope_V_per_us'],.5,delta=.01)
        self.assertTrue(.04<q['vce_sat_V']<.2)
        self.assertGreater(q['turnoff_50_ns'],100)

    def test_same_card_for_both_manual_conditions(self):
        a,b=lujing_recovery()['cases']
        self.assertAlmostEqual(a['metrics']['trr_ns'],8,delta=.02)
        self.assertAlmostEqual(a['metrics']['IR_mA'],10,delta=.01)
        self.assertAlmostEqual(b['metrics']['IF_mA'],10,delta=.01)
        self.assertGreater(b['metrics']['trr_ns'],0)
        self.assertLess(b['metrics']['trr_ns'],4)
        cards=[next(s for s in x['netlist'].splitlines() if s.startswith('.model')) for x in [a,b]]
        self.assertEqual(*cards)

    def test_model_overrides_reach_actual_schematic_netlist(self):
        for k,g,token in [('D',schematic('rectifier'),'TT=1.2e-08'),('Q',schematic('bjt'),'TR=8e-08'),
                          ('U',op_fixture(),'Bdiff'),('M',inverter(),'CMOSINST1gd')]:
            p=next(p for p in g['parts'] if p['kind']==k)
            p['sim_params']=CONFIG[k][1]
            t=dict(analysis='tran',wave='sin',amplitude=.1,bias=2.5,hz=1000,cycles=2)
            r=operating(g,**t) if k!='D' else run(t|dict(graph=g,input='IN',output='OUT',ground='GND'))
            self.assertIn(token,r['netlist'])
            self.assertGreater(len(r['samples']),100)
            if k=='M':
                self.assertIn('da1 45p',r['netlist'])
                self.assertNotIn('CMOSINST2',r['netlist'])

    def test_no_negative_capacitance_or_unknown_parameter(self):
        with self.assertRaisesRegex(ValueError,'Crss'):
            validate_model(inverter()['parts'][0],dict(ciss=20,coss=5,crss=8))
        with self.assertRaises(ValueError):
            validate_model(op_fixture('GENERIC-COMP-1')['parts'][0],dict(sr=1))
        with self.assertRaises(ValueError):
            run_agent(dict(mode='dynamic'),schematic('bjt'))


class Interconnect(unittest.TestCase):
    def test_actual_split_and_barrels(self):
        g=example('multidrop')
        result=signal(g,SIGNAL)
        task=result['task']
        self.assertEqual((task['branches'],task['barrels']),(1,2))
        self.assertEqual(len(result['cases']),3)
        self.assertAlmostEqual(sum(e['length_mm'] for e in task['edges'] if e['kind']=='trace'),88)
        self.assertTrue(all(e['r_ohm']>0 for e in task['edges']))
        for case in result['cases']:
            self.assertGreater(case['metrics']['rise_ns'],0)
            self.assertAlmostEqual(case['waveform']['rows'][-1][1],3.3,delta=.01)

    def test_no_shortcuts(self):
        for spec in [dict(ideal_reference=False),dict(loads_pf={'C2.2':10}),dict(plating_um=0),
                     dict(via_pF=-1),dict(net='GND')]:
            with self.assertRaises(ValueError):
                signal(example('multidrop'),SIGNAL|spec)
        g=example('multidrop')
        g['pcb']['vias'].pop()
        with self.assertRaises(ValueError):
            signal(g,SIGNAL)

    @unittest.skipUnless(find_spec('scipy') and find_spec('numpy'),'optional mesh dependencies')
    def test_sheet_against_analytic_and_three_port(self):
        g=example('plane-port')
        a,b=SHEET['ports'][:2]
        ports=[a,dict(b,edge_mm=[[40,35],[40,45]])]
        case=plane(g,SHEET|dict(ports=ports))['cases'][0]
        expected=.5*1.724e-8*2/35e-6
        self.assertAlmostEqual(case['metrics']['supply_drop_v'],expected,delta=expected*.001)
        r=plane(g,SHEET)
        self.assertLess(r['task']['current_error_A'],1e-8)
        self.assertGreater(r['cases'][0]['metrics']['supply_drop_v'],r['cases'][1]['metrics']['supply_drop_v'])
        self.assertEqual(len(r['task']['mesh']['levels']),3)
        with self.assertRaises(ValueError):
            plane(g,SHEET|dict(ports=[a,dict(b,edge_mm=a['edge_mm'])]))

    def test_unfilled_boundary_not_used(self):
        g=example('plane-port')
        g['pcb']['sheet_fills']=[]
        with self.assertRaisesRegex(ValueError,'POURED'):
            plane(g,SHEET)


class Batch(unittest.TestCase):
    def test_index_matches_full_scan(self):
        lines=[(0,(-2,0),(4,0)),(1,(1,4),(1,-3)),(2,(4,4),(-4,-4)),(3,(0,0),(0,0))]
        index=wire_index(lines)
        for x in range(-5,6):
            for y in range(-5,6):
                p=(x,y)
                self.assertEqual(sorted(i for i in index(p) if on(p,*lines[i][1:])),
                                 [i for i,(_,a,b) in enumerate(lines) if on(p,a,b)])

    def test_isolated_probe_never_counts_as_full(self):
        g=schematic('filter')
        g['parts'][0]['nets']=g['parts'][1]['nets']
        rc=probe(g)
        self.assertLess(rc['max_error_V'],.001)
        sample=dict(compiled=True,solved=False,parts=3,native=2,covered=2,local_rc=rc)
        results=totals([dict(imported=True,groups=[sample]),dict(error='failed')])
        self.assertEqual((results['projects'],results['imported'],results['all_solved'],results['isolated_rc']),(2,1,0,1))
