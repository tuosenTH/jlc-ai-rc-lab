"""Independent board-level equations, fail-closed boundaries and instrument checks."""
import csv
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from designlab.network_example import demo
from designlab.static_meter import build
from designlab.static_plan import plan
from designlab.static_profiles import profiles
from designlab.static_regulation import preview, run
from designlab.static_studies import Shelf
from solver import solve_deck
from verify_ldo import two_rails


def example():
    g = demo()
    packet = profiles(g, dict(revision=plan(g)['revision'], mode='network'))
    packet.pop('scope')
    models = [dict(part=pid, column='typ') for pid in ('U1', 'U2')]
    return g, dict(mode='network', matrix=packet, models=models)


def single(req, index=2):
    return dict(mode='network', models=req['models'], scenario=req['matrix']['cases'][index]['scenario'])


def meter(q, **extra):
    return dict({k:v for k,v in q.items() if k!='mode'}, side='network', **extra)


def exact(volts, r2, r3, a, b, iq=1.6e-6):
    """Enumerate each combination independently of ngspice or the software's tables."""
    for drop1 in (False, True):
        for drop2 in (False, True):
            fixed = 2*iq + (0 if drop1 else 3.3/r2) + (0 if drop2 else 3.3/r3)
            g = (1/(r2+a) if drop1 else 0) + (1/(r3+b) if drop2 else 0)
            vin = (volts-.5*fixed)/(1+.5*g)
            i1 = vin/(r2+a) if drop1 else 3.3/r2
            i2 = vin/(r3+b) if drop2 else 3.3/r3
            if (vin-i1*a < 3.3) == drop1 and (vin-i2*b < 3.3) == drop2:
                return vin, i1*r2, i2*r3, i1+i2+2*iq
    raise AssertionError('no consistent analytic state')


class JointSolveTests(TestCase):
    def setUp(self):
        self.g, self.q = example()

    def test_shared_path_all_four_corners(self):
        for col1, a in [('typ',1), ('max',1.3)]:
            for col2, b in [('typ',1), ('max',1.3)]:
                self.q['models'][0]['column'] = col1
                self.q['models'][1]['column'] = col2
                result = run(self.g,self.q)
                self.assertEqual(result['counts']['solved'],4)
                for i,(volts, r3) in enumerate([(3.8,22),(3.55,22),(3.4,22),(3.4,18)]):
                    with self.subTest(col1=col1, col2=col2, case=i):
                        c = result['cases'][i]
                        p = c['point']
                        vin,v1,v2,amps = exact(volts,33,r3,a,b)
                        for net,val in [('VIN',vin),('DIGITAL',v1),('AUDIO',v2)]:
                            self.assertAlmostEqual(p['volts'][net],val,places=8)
                        self.assertAlmostEqual(p['input_mW'],amps*volts*1000,places=7)
                        self.assertLess(abs(c['budget']['residual_mW']),1e-7)
                        self.assertLess(p['kcl_A'],1e-9)
                        for x in c['devices'].values():
                            self.assertLess(abs(x['residual_V']),1e-8)
                            self.assertLess(abs(x['residual_A']),1e-10)
                            self.assertAlmostEqual(x['input_mA']-x['output_mA'],.0016)

    def test_direct_ngspice_replay_including_input_sources(self):
        r = run(self.g,self.q)
        for c in r['cases'][:4]:
            p = c['point']
            deck = p['netlist'].splitlines()
            self.assertEqual(sum(l.startswith('Breg') for l in deck),2)
            self.assertEqual(sum(l.startswith('Bfeed') for l in deck),2)
            names = [l.split()[0] for l in deck[1:] if not l.startswith('.')]
            self.assertEqual(len(names),len(set(names)))
            nodes = {n:x for n,x in p['node_map'].items() if x!='0'}
            vals,_ = solve_deck(deck,[*nodes.values(),'vs0#branch','vs1#branch','vs2#branch'])
            for net,node in nodes.items():
                self.assertAlmostEqual(vals[node][-1].real,p['volts'][net],places=9)
            for i,net in enumerate(('BAT','DIGITAL','AUDIO')):
                rail = next(x for x in p['stages'] if x['net']==net)
                self.assertAlmostEqual(-1000*vals[f'vs{i}#branch'][-1].real,rail['mA'],places=7)

    def test_cascade_reflects_child_and_both_quiescent_currents_once(self):
        g, req = self.g, single(self.q)
        for p in g['parts']:
            if p['id']=='U2':
                p['nets'][2]='DIGITAL'
            if p['id']=='R2':
                p['value']='100R'
        q = req['scenario']
        q['revision'] = plan(g)['revision']
        q['edits']['R3']['params']['ohm'] = 33
        c = run(g,req)['cases'][0]
        self.assertTrue(c['solved'],c['blocked'])
        iq = .0000016
        # Both arms are in dropout. The child has 33 ohm || no other loads.
        # Its series dropout law adds 1 ohm to that branch.
        v1 = (3.4-2*iq)/(1+1.5*(1/100+1/34))
        v2 = v1*33/34
        expected = v1/100+v1/34+2*iq
        self.assertAlmostEqual(c['point']['volts']['DIGITAL'],v1,places=9)
        self.assertAlmostEqual(c['point']['volts']['AUDIO'],v2,places=9)
        self.assertAlmostEqual(c['point']['input_mW'],3400*expected,places=7)
        self.assertEqual(c['point']['stages'][-1]['path'],['BAT','DIGITAL','AUDIO'])
        self.assertLess(abs(c['budget']['residual_mW']),1e-7)

    def test_source_order_changes_only_sense_names(self):
        req = single(self.q)
        a = run(self.g,req)['cases'][0]['point']
        req['scenario']['sources'].reverse()
        b = run(self.g,req)['cases'][0]['point']
        self.assertAlmostEqual(a['input_mW'],b['input_mW'])
        for net,value in a['volts'].items():
            self.assertAlmostEqual(value,b['volts'][net],places=9)

    def test_mixed_boundary_shares_path_and_matches_legacy_single_model(self):
        q = single(self.q)
        q['models'] = q['models'][:1]
        r = run(self.g,q)['cases'][0]
        legacy = run(self.g,dict(model=q['models'][0],scenario=q['scenario']))['cases'][0]
        self.assertTrue(r['solved'])
        self.assertEqual(r['budget']['ideal'],['AUDIO'])
        self.assertEqual(r['point']['netlist'],legacy['after']['netlist'])
        self.assertAlmostEqual(r['point']['input_mW'],legacy['after']['input_mW'])
        self.assertAlmostEqual(r['point']['volts']['AUDIO'],3.3)
        self.assertNotAlmostEqual(r['point']['volts']['DIGITAL'],
                                  run(self.g,single(self.q))['cases'][0]['point']['volts']['DIGITAL'])

    def test_explicit_baseline_does_not_imply_any_models(self):
        r = run(self.g,dict(self.q,models=[]))
        self.assertEqual(r['counts']['solved'],5)
        self.assertEqual(r['devices'],[])
        self.assertNotIn('headroom_mV',r['worst'])
        for c in r['cases']:
            self.assertEqual(c['devices'],{})
            self.assertEqual(c['budget']['ideal'],['AUDIO','DIGITAL'])
            self.assertEqual(c['point']['input_mW'],c['baseline']['input_mW'])
            self.assertNotIn('Breg',c['point']['netlist'])

    def test_headroom_and_target_status_are_distinct(self):
        r = run(self.g,self.q)
        self.assertEqual(r['counts']['dropout'],3)
        self.assertEqual(r['counts']['over'],1)
        self.assertEqual(r['counts']['outside'],2)
        self.assertEqual(r['worst']['current_mA']['case'],'音频重载')
        self.assertEqual(r['worst']['headroom_mV']['net'],'AUDIO')
        self.assertEqual(r['cases'][1]['budget']['dropout'],['U2'])
        self.assertEqual(r['cases'][1]['point']['counts']['outside'],0)
        self.assertEqual([x['status'] for x in r['cases'][2]['point']['checks']],['inside','outside','inside'])
        self.assertEqual(r['cases'][3]['budget']['over'],['BAT'])

    def test_no_double_counting_signal_power(self):
        q=single(self.q)
        self.g['parts'].append(dict(id='R4',ref='R4',kind='R',value='1k',nets=['AUX','GND'],
                                    pin_roles=['P','N'],pin_numbers=['1','2'],unresolved=[],pending_roles=[]))
        self.g['nets'].append('AUX')
        q['scenario']['revision']=plan(self.g)['revision']
        q['scenario']['sources'].append(dict(net='AUX',role='signal',volts=5.,series_ohm=100))
        c=run(self.g,q)['cases'][0]
        self.assertTrue(c['solved'],c['blocked'])
        self.assertAlmostEqual(c['point']['signal_mW'],(5/1100)**2*1e6)
        self.assertLess(abs(c['budget']['residual_mW']),1e-7)
        self.assertAlmostEqual(c['point']['input_mW'],3400*exact(3.4,33,22,1,1)[-1])

class Boundaries(TestCase):
    def setUp(self):
        self.g,self.req=example()

    def test_missing_conflicting_and_unsupported_models(self):
        for models in (None,{},'U1',[None],[dict(part='U2',column='both')],
                       [dict(part='U8',column='typ')],self.req['models']*2,
                       [dict(part='U1',column='typ',target=3.5)],self.req['models']*5):
            with self.subTest(models=models), self.assertRaises(ValueError):
                run(self.g,dict(self.req,models=models))
        for extra in (dict(model=self.req['models'][0]),dict(scan={}),dict(point={}),dict(scenario={}),
                      dict(matrix=dict(self.req['matrix'],trial={})),dict(mode='sweep')):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                run(self.g,self.req|extra)
        self.req.pop('models')
        with self.assertRaises(ValueError):
            run(self.g,self.req)

    def test_atomic_failure_never_passes_through_ideal_values(self):
        c=run(self.g,self.req)['cases'][-1]
        self.assertIn('U2',c['blocked'])
        self.assertIn('未外推',c['blocked'])
        self.assertTrue(c['baseline']['solved'])
        self.assertFalse(c['solved'])
        self.assertIsNone(c['point'])
        self.assertIsNone(c['budget'])
        self.assertEqual(c['devices'],{})
        r=run(self.g,single(self.req,4))
        self.assertEqual(r['worst'],{})

    def test_unknown_ce_and_low_current_are_both_visible(self):
        g,m=two_rails()
        m['cases'][0]['scenario']['edits']['R2']=dict(params=dict(ohm=470))
        models=[dict(part=pid,column='typ') for pid in ['U3','U4']]
        r=run(g,dict(mode='network',matrix=m,models=models))
        self.assertIn('CE 电压未知',r['cases'][0]['blocked'])
        self.assertIn('未外推',r['cases'][0]['blocked'])
        self.assertEqual(r['counts']['solved'],2)
        self.assertIn('关断',r['cases'][1]['blocked'])
        self.assertIn('绝对额定',r['cases'][-1]['blocked'])
        models[0]['column']='max'
        with self.assertRaisesRegex(ValueError,'典型'):
            run(g,dict(mode='network',matrix=m,models=models))

    def test_blocking_one_case_does_not_hide_others(self):
        self.req['matrix']['cases'][0]['scenario']['sources'].pop()
        r=run(self.g,self.req)
        self.assertEqual(r['counts']['blocked'],2)
        self.assertIn('U2',r['cases'][0]['blocked'])
        self.assertTrue(r['cases'][1]['solved'])
        self.assertNotIn('正常供电',str(r['worst']))

    def test_mismatched_rev_and_handwritten_drop_not_overwritten(self):
        req=single(self.req)
        q=req['scenario']
        q['edits']['U1']['params']['drop']=.01
        r=run(self.g,req)['cases'][0]
        self.assertIn('手填压差',r['blocked'])
        self.assertIsNone(r['point'])
        q['revision']='prior'
        with self.assertRaisesRegex(ValueError,'版本'):
            run(self.g,req)

    def test_per_device_limits_force_stop_even_on_good_neighbour(self):
        req=single(self.req)
        req['scenario']['sources'][1]['limit_mA']=90
        c=run(self.g,req)['cases'][0]
        self.assertIn('U1',c['blocked'])
        self.assertIn('上限',c['blocked'])
        self.assertIsNone(c['point'])

    def test_input_signal_cannot_supply_a_controlled_output(self):
        req=single(self.req)
        req['scenario']['sources'][0]['role']='signal'
        self.assertFalse(run(self.g,req)['cases'][0]['solved'])

    def test_no_model_budget_retains_missing_supply(self):
        q=single(self.req)
        q['scenario']['sources'].pop(0)
        r=run(self.g,dict(q,models=[]))
        self.assertTrue(r['cases'][0]['solved'])
        self.assertEqual(r['counts']['unresolved'],1)
        self.assertIsNone(r['cases'][0]['budget']['residual_mW'])
        self.assertIsNone(r['cases'][0]['point']['input_mW'])
        self.assertNotIn('peak_mW',r['worst'])

    def test_gap_tracking_includes_ancestor_rails(self):
        g=self.g
        g['parts'].append(dict(id='X9',ref='X9',kind='UNSUPPORTED',value='unknown',
                               pin_numbers=['1','2'],pin_roles=['A','B'],nets=['AUDIO','GND'],
                               pending_roles=[],unresolved=[]))
        req=single(self.req)
        req['scenario']['revision']=plan(g)['revision']
        r=run(g,req)
        self.assertEqual(r['counts']['missing'],1)
        self.assertEqual(r['gaps'][0]['ref'],'X9')
        self.assertEqual(set(r['gaps'][0]['nets']),{'AUDIO','BAT'})
        self.assertEqual(r['cases'][0]['devices']['U2']['missing_refs'],['X9'])

    def test_nonpositive_rail_and_reverse_power_are_not_valid_feeds(self):
        q=single(self.req)
        q['scenario']['sources'][0]['volts']=0
        self.assertFalse(run(self.g,q)['cases'][0]['solved'])
        q['scenario']['sources'][0]['volts']=7
        self.assertFalse(run(self.g,q)['cases'][0]['solved'])

    def test_graph_and_requests_are_immutable_and_choices_are_canonical(self):
        old=deepcopy([self.g,self.req])
        first=run(self.g,self.req)
        second=run(self.g,dict(self.req,models=self.req['models'][::-1]))
        self.assertEqual(old,[self.g,self.req])
        self.assertEqual(first['fingerprint'],second['fingerprint'])
        self.assertEqual(first['worst'],second['worst'])
        self.assertNotEqual(first['fingerprint'],run(self.g,dict(self.req,models=[]))['fingerprint'])
        json.dumps(first,allow_nan=False)


class EvidenceTests(TestCase):
    def setUp(self):
        self.g,self.req=example()
        self.q=single(self.req)
        self.blank=build(self.g,meter(self.q))

    def readings(self, rows, data):
        return [dict(id=row['id'],reading=data[(row['a'],row['b'])])
                for row in rows if row['unit']=='V' and (row['a'],row['b']) in data]

    def test_no_fake_measurements_and_no_model_references_on_blocked_case(self):
        b=build(self.g,meter(self.req,locate=True))
        self.assertEqual(b['counts']['no_model'],len(b['probes']))
        self.assertEqual(b['counts']['filled'],0)
        self.assertEqual(b['loops']['counts']['pending'],10)
        self.assertEqual(b['rows'][0]['contact_a']['label'],'U1.2')
        self.assertEqual(b['rows'][1]['contact_a']['label'],'U2.2')
        self.assertTrue(b['drawing']['terminals'])
        self.assertTrue(all(r['model'] is None and 'U2' in r['reason'] for r in b['rows'] if r['case_index']==4))
        self.assertTrue(all(not any(row[-4:]) for row in list(csv.reader(StringIO(b['template_csv'])))[1:]))

    def test_sheet_changes_for_any_device_column_and_rejects_stale_id(self):
        self.q['models'][1]['column']='max'
        new=build(self.g,meter(self.q))
        self.assertNotEqual(self.blank['sheet'],new['sheet'])
        self.assertNotEqual(self.blank['rows'][0]['model'],new['rows'][0]['model'])
        with self.assertRaisesRegex(ValueError,'已改变'):
            build(self.g,meter(self.q,sheet=self.blank['sheet']))
        with self.assertRaises(ValueError):
            build(self.g,meter(self.q,csv=self.blank['template_csv']))
        baseline=build(self.g,meter(dict(self.q,models=[])))
        self.assertNotEqual(self.blank['sheet'],baseline['sheet'])

    def test_requires_clear_provenance_and_context(self):
        for change in (dict(regulation=self.q['models'][0]),dict(side='before'),dict(focus_resistor='R1'),
                       dict(point={}),dict(models=None),dict(loops={})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                build(self.g,meter(self.q)|change)
        row=dict(id=self.blank['rows'][0]['id'],reading='3.2 V')
        for origin in ['bench','blank']:
            with self.assertRaises(ValueError):
                build(self.g,meter(self.q,records=[row],origin=origin))
        with self.assertRaises(ValueError):
            build(self.g,dict(scenario=self.q['scenario'],loop_tolerance='2 mV'))

    def test_signed_voltage_check_keeps_separate_tolerance_and_exact_boundary(self):
        data={('VIN','GND'):'3.280 V',('DIGITAL','GND'):'3184mV',('AUDIO','GND'):'3.138 V',
              ('VIN','DIGITAL'):'91 mV',('VIN','AUDIO'):'0.150'}
        records=self.readings(self.blank['rows'],data)
        r=build(self.g,meter(self.q,records=records,origin='exercise',loop_tolerance='5000 µV'))
        a,b=r['loops']['rows']
        self.assertEqual((a['residual_V'],a['verdict']),(.005,'inside'))
        self.assertEqual((b['residual_V'],b['verdict']),(-.008,'outside'))
        self.assertEqual(r['counts']['unrated'],5)
        self.assertEqual(r['loops']['limit_V'],.005)
        self.assertIn('软件演练数据',r['loop_csv'])
        again=build(self.g,meter(self.q,csv=r['readings_csv'],origin='exercise',loop_tolerance='5000 µV'))
        self.assertEqual(again['loops'],r['loops'])
        self.assertEqual(again['loop_csv'],r['loop_csv'])

    def test_voltage_check_works_without_any_valid_model_on_reversed_probes(self):
        q=single(self.req,4)
        def probe(a,b):
            return dict(kind='voltage',a=a,b=b)
        probes=[probe('GND','VIN'),probe('GND','DIGITAL'),probe('DIGITAL','VIN')]
        form=build(self.g,meter(q,probes=probes))
        records=[dict(id=row['id'],reading=value) for row,value in zip(form['rows'],['-3.3','-3.1','-0.2'])]
        result=build(self.g,meter(q,probes=probes,records=records,origin='exercise'))
        self.assertEqual(result['counts']['unavailable'],3)
        a,b=result['loops']['rows']
        self.assertEqual(a['residual_V'],0.)
        self.assertEqual(a['verdict'],'unrated')
        self.assertEqual([t['sign'] for t in a['terms']],[-1]*3)
        self.assertEqual(b['verdict'],'missing')
        self.assertIsNone(b['residual_V'])

    def test_readings_never_cross_case_boundaries(self):
        b=build(self.g,meter(self.req))
        records=[dict(id=row['id'],reading='0 V') for row in b['rows']
                 if row['unit']=='V' and ((row['case_index']==0 and row['b']=='GND')
                                         or (row['case_index']==1 and row['b']!='GND'))]
        r=build(self.g,meter(self.req,records=records,origin='exercise',loop_tolerance='0 V'))
        self.assertEqual(r['loops']['counts']['pending'],10)
        self.assertTrue(all(x['residual_V'] is None for x in r['loops']['rows']))

    def test_invalid_check_limits_are_not_coerced(self):
        for bad in ['-1mV','2mA','NaN',False,{},'1e300V']:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                build(self.g,meter(self.q,loop_tolerance=bad))

    def test_formula_labels_stay_text_in_csv(self):
        self.req['matrix']['cases'][0]['name']='=1+2'
        r=build(self.g,meter(self.req))
        first=list(csv.reader(StringIO(r['loop_csv'])))[1]
        self.assertEqual(first[1],"'=1+2")

    def test_shelf_reopen_and_model_choice_lock(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'db.sqlite'
            uid=Shelf(path).save(self.g,'双路供电','',self.req['matrix'])['id']
            reopened=Shelf(path).load(uid)
            g,info=deepcopy(reopened)
            self.assertTrue(plan(g)['network_demo'])
            r=run(g,dict(self.req,matrix=info['request']))
            prior=run(self.g,self.req)
            self.assertEqual(prior['fingerprint'],r['fingerprint'])
            self.assertEqual(prior['counts'],r['counts'])
            self.assertEqual(build(self.g,meter(self.req))['sheet'],
                             build(g,meter(self.req,matrix=info['request']))['sheet'])
            self.assertEqual(reopened,Shelf(path).load(uid))

    def test_mcp_demo_network_case_pagination_and_measurements(self):
        from tools.check_mcp import Client
        with TemporaryDirectory() as tmp:
            client=Client(Path(tmp),Path(tmp)/'out')
            try:
                key=client.call('open',file='demo:network')['project']
                result=client.call('design',project=key,action='static_regulation',scenario=json.dumps(self.req),offset=4)
                self.assertEqual(result['task'],preview(run(self.g,self.req),4))
                self.assertEqual(len(result['task']['cases']),1)
                self.assertNotIn('netlist',str(result['task']))
                sheet=client.call('design',project=key,action='static_meter',scenario=json.dumps(meter(self.q)))
                self.assertEqual(sheet['task']['sheet'],self.blank['sheet'])
                self.assertEqual(sheet['task']['voltage_checks']['pending'],2)
            finally:
                client.close()


class VoltageSequenceTests(TestCase):
    def setUp(self):
        self.g,self.req=example()
        self.scan=dict(case_index=0,source='BAT',low_V=3.2,high_V=3.8,points=13)
        self.req['scan']=self.scan

    def test_sweep_matches_closed_form_and_boundaries(self):
        saved=deepcopy(self.req)
        r=run(self.g,self.req)
        self.assertEqual(self.req,saved)
        self.assertEqual(r['grid']['counts'],dict(inside=8,outside=5,unknown=0,blocked=0))
        self.assertEqual(r['grid']['spans'],[dict(start=5,end=12,low_V=3.45,high_V=3.8)])
        self.assertEqual(r['grid']['samples'][4]['failures'],['AUDIO · 节点电压'])
        self.assertIn('BAT 电压已替换为 3.4 V',r['cases'][4]['notes'][0])
        self.assertEqual(r['cases'][4]['notes'][1:],saved['matrix']['cases'][0]['notes'])
        for i,row in enumerate(r['cases']):
            expected=3.2+.05*i
            self.assertAlmostEqual(row['source_V'],expected,places=10)
            vin,a,b,amps=exact(expected,33,22,1,1)
            self.assertAlmostEqual(row['point']['volts']['VIN'],vin)
            self.assertAlmostEqual(row['point']['volts']['DIGITAL'],a)
            self.assertAlmostEqual(row['point']['volts']['AUDIO'],b)
            self.assertAlmostEqual(row['point']['input_mW'],amps*expected*1000)

    def test_heavy_load_not_accepted_just_because_voltages_recover(self):
        self.scan['case_index']=3
        r=run(self.g,self.req)
        self.assertEqual(r['grid']['spans'],[])
        self.assertEqual(r['grid']['counts']['outside'],13)
        self.assertEqual(r['cases'][-1]['budget']['over'],['BAT'])
        self.assertTrue(all(x['status']=='inside' for x in r['cases'][-1]['point']['checks'][:2]))

    def test_invalid_axis_and_count(self):
        for edit in [dict(source='DIGITAL'),dict(source='GND'),dict(source='VIN'),dict(source=None),
                     dict(points=17),dict(points=3.0),dict(points=2),dict(low_V=True),
                     dict(high_V=3.2005),dict(high_V=float('inf')),dict(low_V=-1),
                     dict(case_index=True),dict(case_index=5),dict(dummy=True)]:
            with self.subTest(edit=edit),self.assertRaises(ValueError):
                run(self.g,self.req|dict(scan=self.scan|edit))
        self.req['matrix']['cases'][0]['scenario']['sources'][0]['role']='signal'
        with self.assertRaises(ValueError):
            run(self.g,self.req)
        with self.assertRaises(ValueError):
            run(self.g,dict(self.req,scan=None))

    def test_light_load_and_unknown_target_do_not_generate_windows(self):
        self.scan['case_index']=4
        r=run(self.g,self.req)
        self.assertEqual(r['grid']['spans'],[])
        self.assertEqual(r['grid']['counts']['blocked'],13)
        self.scan['case_index']=0
        self.req['matrix']['targets']=[dict(metric='rail_mA',net='VIN',max=30)]
        r=run(self.g,self.req)
        self.assertEqual(r['grid']['counts']['unknown'],13)
        self.assertEqual(r['grid']['spans'],[])

    def test_single_case_and_meter_reconstruct_every_voltage(self):
        req=single(self.req)|{'scan':self.scan}
        result=run(self.g,req)
        f=build(self.g,meter(req))
        self.assertEqual(len(f['cases']),13)
        self.assertEqual(len(f['rows']),117)
        self.assertEqual(f['context']['scan'],self.scan)
        for row in f['rows']:
            if row['a']=='BAT' and row['b']=='GND':
                self.assertAlmostEqual(row['model'],result['cases'][row['case_index']]['source_V'])
        with self.assertRaisesRegex(ValueError,'已改变'):
            build(self.g,meter(req|dict(scan=self.scan|dict(high_V=4)),sheet=f['sheet']))

    def test_only_adjacent_in_range_samples_form_a_group(self):
        from designlab.network_scan import inspect
        r=run(self.g,self.req)
        rows=r['cases']
        rows[8].update(solved=False,point=None,budget=None,blocked='未接通')
        rows[10]['point']['checks'][0]['status']='unknown'
        summary=inspect(rows,r['targets'],self.scan,'断点')
        self.assertEqual([(s['start'],s['end']) for s in summary['spans']],[(5,7),(9,9),(11,12)])

    def test_no_current_limit_no_target_cannot_claim_inside(self):
        g=demo()
        q=dict(scenario=dict(revision=plan(g)['revision'],ground='GND',sources=[dict(net='BAT',volts=3.8)]),
               mode='network',models=[],scan=self.scan)
        result=run(g,q)
        self.assertEqual(result['grid']['counts']['inside'],0)
        self.assertEqual(result['grid']['spans'],[])
