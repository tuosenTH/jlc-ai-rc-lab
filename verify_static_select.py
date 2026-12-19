"""Discrete DC selection, replay and solver isolation. Synthetic fixtures only."""
from copy import deepcopy
import json
from unittest import TestCase, mock

from designlab.api import operate
from designlab.static_matrix import analyze, validated
from designlab.static_plan import demo, plan
from designlab.static_review import Review
from designlab.static_select import (changed, physical, preferred, preview, sample, search)
from solver import StaticBatch, solve_deck
from verify_static_dc import graph, part, request
from verify_static_loads import chip, choice, catalog
from verify_static_matrix import profiles, matrix, resistor, sweep
from verify_static_power import mcu, set_gpio
from verify_static_purpose import zener


def cfg(pid='R1', low=1000, high=1200, tol=0, **settings):
    return dict(id=pid, min_ohm=low, max_ohm=high, tolerance_pct=tol, **settings)


def tiny(g, *voltages, net='V', **option):
    return dict(matrix(g, *(request(g, {net:v}) for v in voltages or [2, 3]),
                       targets=[dict(metric='branch_mA', id='R1', min=0)]), search=cfg(**option))


def demo_task(pid='R4'):
    g = demo()
    p = profiles(g)
    p['targets'] += [dict(metric='branch_mA', id='R4', min=1.5), dict(metric='margin_mA', net='3V3', min=0)]
    p['search'] = cfg(pid, 1000, 3300, 5) if pid == 'R4' else cfg(pid, 10000, 150000, 5)
    return g, p


def shunt_task():
    g = zener()
    q = request(g, {'VIN':6}, {'DZ1':dict(params=dict(vz=5.1, minimum_mA=1))})
    q['purposes'] = {'DZ1':dict(role='regulate')}
    p = sweep(g, q, dict(kind='source', target='VIN', values=[6, 5.7, 6.6]),
              dict(kind='param', target='RL', param='ohm', values=[10000, 4700]))
    p['targets'] = [dict(metric='node_V', net='OUT', min=5., max=5.2), dict(metric='part_mW', id='DZ1', max=35.)]
    p['search'] = cfg('R1', 100, 1000, 5)
    return g, p


class Bounds(TestCase):
    def test_preferred_decades_and_inclusive_bounds(self):
        self.assertEqual(preferred('E12', .1, 1), [.1,.12,.15,.18,.22,.27,.33,.39,.47,.56,.68,.82,1])
        self.assertEqual(preferred('E24', .11, .15), [.11,.12,.13,.15])
        self.assertEqual(preferred('E24', 910e6, 1e9), [910e6, 1e9])
        self.assertEqual(preferred('E12', 1e9, 1e9), [1e9])
        self.assertEqual(physical(.1, -5), .095)
        self.assertEqual(physical(1800, -5), 1710)
        self.assertEqual(physical(1800, 5), 1890)
        self.assertEqual(physical(1e9, 50), 1.5e9)

    def test_reject_bad_ranges_and_series(self):
        for a,b in [(.01,1), (20,10), (1,1e10), (14,14.5), (1,10000), (float('nan'),20),
                    (.1,float('inf')), (10**800,1e4), ('5',10), (True,1)]:
            with self.subTest(bounds=(a,b)), self.assertRaises(ValueError):
                preferred('E24', a, b)
        for series in ['E96',None,[],{}]:
            with self.subTest(series=series), self.assertRaises(ValueError):
                preferred(series, 10, 12)

    def test_point_budget_applies_before_solver(self):
        g = resistor()
        p = tiny(g, *range(1,17), low=100, high=2200, tol=5)
        with mock.patch('solver.StaticBatch', side_effect=AssertionError('unbounded')), self.assertRaisesRegex(ValueError,'1536'):
            search(g,p)

    def test_reject_unrecognised_configuration(self):
        g = resistor()
        p = tiny(g)
        for patch in [dict(id='V'),dict(id=[]),dict(order='fast'),dict(order={}),dict(raw='.end'),
                      dict(tolerance_pct=-1),dict(tolerance_pct=50.01),dict(tolerance_pct=True),
                      dict(tolerance_pct=float('inf')),dict(max_ohm=None),dict(series=[])]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                search(g,dict(p, search=p['search'] | patch))
        for patch in [dict(selection={}),dict(trial={}),dict(revision='old'),dict(search=None)]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                search(g,dict(p,**patch))

    def test_non_resistors_same_net_jumpers_and_uncertain_connections(self):
        for r in [part('R1','C','100n','P N','V GND'), part('R1','R','1k','P N','V V'),
                  part('R1','R','0','P N','V GND'), dict(resistor()['parts'][0],pending_roles=['p']),
                  dict(resistor()['parts'][0],sourceMetadata=dict(pins=[dict(nc=True)]))]:
            g = graph(r, part('R2','R','2k','P N','V GND'))
            with self.subTest(row=r), self.assertRaises(ValueError):
                search(g,tiny(g))
        g = dict(resistor(),quarantine=dict(nets=['V']))
        with self.assertRaisesRegex(ValueError,'待核'):
            search(g,tiny(g))

    def test_open_or_replaced_or_inconsistent_values_rejected(self):
        g = resistor()
        for edit in [dict(open=True),dict(load=['V','GND'],params=dict(load_mA=1)),dict(params=dict(ohm=1050))]:
            p = tiny(g)
            p['cases'][0]['scenario']['edits']['R1'] = edit
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                search(g,p)

    def test_uniform_override_and_source_limit_allow_search(self):
        g = resistor()
        p = tiny(g, 1, 2)
        p['targets'] = []
        for case in p['cases']:
            q = case['scenario']
            q['edits']['R1'] = dict(group='Branch',params=dict(ohm=1100))
            q['sources'][0]['limit_mA'] = 1.9
        r = search(g,p)
        self.assertEqual((r['old_ohm'], r['selection']['ohm']), (1100,1100))
        self.assertEqual(r['summary']['qualified'], 2)
        self.assertEqual(r['candidates'][0]['counts']['failed'], 1)

    def test_auto_role_and_unrelated_led_limit_are_not_goals(self):
        g = graph(part('R1','R','1k','P N','V GND'),part('LED1','LED','LED','A K','GND V'))
        p = tiny(g)
        p['targets'] = []
        for role in ('auto','unknown','indicator'):
            p['cases'][0]['scenario']['purposes'] = {'LED1':dict(role=role)}
            with self.assertRaisesRegex(ValueError,'要求'):
                search(g,p)
        g = resistor()
        p = tiny(g)
        p['cases'][0]['scenario']['led_limit_mA'] = 5
        with self.assertRaisesRegex(ValueError,'要求'):
            search(g,dict(p,targets=[]))


class Outcomes(TestCase):
    def test_resistor_power_current_and_rank(self):
        g = resistor()
        for order,expected in [('nearest',1000),('smallest',820),('largest',1200),('coolest',1200)]:
            p = tiny(g, 2., 3., low=820, high=1200, order=order)
            r = operate('static_select',g,p)
            self.assertEqual(r['state'],'selected')
            self.assertEqual(r['selection']['ohm'], expected)
            self.assertEqual(r['summary']['total'], 10)
            self.assertEqual(r['summary']['qualified'], 5)
            self.assertEqual([x['corner'] for x in r['points']], ['nominal','nominal'])
            for c in r['candidates']:
                self.assertEqual(c['peak_mW']['index'],1)
                self.assertAlmostEqual(c['peak_mW']['value'],9000/c['ohm'])
                self.assertAlmostEqual(c['peak_mA']['value'],3000/c['ohm'])

    def test_two_separately_possible_loads_have_no_common_selection(self):
        g = resistor()
        p = tiny(g, 1, 2, 1.5, low=910, high=2200)
        p['targets'] = [dict(metric='branch_mA',id='R1',min=.9,max=1.1)]
        r = search(g,p)
        self.assertEqual(r['state'],'none')
        self.assertIsNone(r['selection'])
        self.assertEqual(r['conflict'], ['case0','case1'])
        self.assertFalse(r['inconclusive'])
        self.assertTrue(all(c['qualified'] for c in r['cases']))
        self.assertFalse(set(r['cases'][0]['qualified']) & set(r['cases'][1]['qualified']))

    def test_incomplete_load_is_conditional_with_reason(self):
        g = graph(chip(), part('R1','R','1k','P N','3V3 GND'))
        p = tiny(g, 3.2, 3.3, net='3V3')
        r = search(g,p)
        self.assertEqual(r['state'],'conditional')
        self.assertEqual(r['summary']['partial'],6)
        self.assertIn('U1', ''.join(r['baseline'][0]['caveats']))

    def test_floating_requirement_is_inconclusive(self):
        g = graph(mcu(), part('R1','R','1k','P N','3V3 GND'))
        p = tiny(g, 3, 3.3, net='3V3')
        for c in p['cases']:
            c['scenario']['gpio'] = set_gpio(g,'z',limit_mA=1)
        p['targets'] = [dict(metric='node_V',net='Y',min=0)]
        r = search(g,p)
        self.assertEqual(r['summary']['unknown'],6)
        self.assertIsNone(r['selection'])
        self.assertEqual(r['inconclusive'],[1000,1100,1200])
        self.assertEqual(r['criteria'][0]['inconclusive'],r['inconclusive'])
        self.assertIsNone(r['candidates'][0]['worst'][0]['index'])
        with self.assertRaisesRegex(ValueError,'要求'):
            search(g,dict(p,targets=[]))

    def test_gpio_limit_without_reading_target(self):
        g = graph(mcu(),part('R1','R','1k','P N','Y GND'))
        p = tiny(g, 3.3, 3.2, net='3V3')
        for c in p['cases']:
            c['scenario']['gpio'] = set_gpio(g,'high',ohm=10,limit_mA=3.)
        r = search(g,dict(p,targets=[]))
        self.assertEqual(r['selection']['ohm'],1100)

    def test_omitted_search_branch_does_not_qualify(self):
        g = graph(part('R1','R','1k','P N','X Y'), part('R2','R','1k','P N','V GND'))
        p = tiny(g)
        p['targets'] = [dict(metric='node_V',net='V',min=1.)]
        r = search(g,p)
        self.assertEqual(r['summary']['unknown'], 6)
        self.assertEqual(r['baseline'][0]['blockers'][0]['code'],'inactive')
        self.assertIsNone(r['selection'])

    def test_one_or_all_points_blocked_by_direct_led(self):
        g = graph(part('R1','R','1k','P N','V GND'),part('LED1','LED','LED','A K','V GND'))
        for values,blocked in [((1,5),3),((3,5),6)]:
            p = tiny(g,*values)
            r = search(g,p)
            self.assertEqual(r['summary']['blocked'],blocked)
            self.assertEqual(r['status'],'blocked' if blocked==6 else 'review')
            self.assertIsNone(r['selection'])
            self.assertIsNone(r['candidates'][0]['points'][-1]['mW'])

    def test_explicit_unobservable_expectation_must_not_pass(self):
        g = graph(part('R1','R','1k','P N','V GND'),part('LED1','LED','LED','A K','V GND'))
        p = tiny(g)
        for c in p['cases']:
            c['scenario']['edits'] = {'LED1':dict(open=True)}
            c['scenario']['purposes'] = {'LED1':dict(role='indicator',expect='on')}
        r = search(g,p)
        self.assertEqual(r['summary']['unknown'],6)
        self.assertIsNone(r['selection'])

    def test_preserve_catalog_proof_and_no_network(self):
        g = graph(chip(),part('R1','R','1k','P N','3V3 GND'))
        options = catalog(g['parts'][0])
        p = tiny(g,3.3,3.3,net='3V3')
        for c,datum in zip(p['cases'],[options[0],options[2]]):
            c['scenario']['edits']['U1'] = choice(datum)
        before = deepcopy((g,p))
        with mock.patch('designlab.static_loads.research',side_effect=AssertionError('unexpected network')):
            r = search(g,p)
            pair = analyze(g,dict(p,selection=r['selection']))
        self.assertEqual((g,p),before)
        for i,c in enumerate(pair['cases']):
            self.assertEqual(c['after']['loads'][0]['evidence']['key'],options[2*i]['key'])
        p['cases'][1]['scenario']['edits']['U1']['params']['load_mA'] += 1
        with self.assertRaisesRegex(ValueError,'偏离'):
            search(g,p)


class SelectionAndReplay(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, cls.packet = demo_task()
        cls.original = deepcopy((cls.graph,cls.packet))
        cls.record = search(cls.graph,cls.packet)

    def test_only_one_conditional_value_passes_both_endpoints(self):
        r = self.record
        self.assertEqual((self.graph,self.packet), self.original)
        self.assertEqual(r['state'],'conditional')
        self.assertEqual(r['selection']['ohm'],1800)
        self.assertEqual(r['summary']['total'],156)
        self.assertEqual(r['summary']['qualified'],1)
        self.assertEqual([c['ohm'] for c in r['candidates'] if c['nominal_ok'] and not c['qualified']], [1600,2000])
        low, mid, high = r['candidates'][5:8]
        self.assertEqual(r['points'][low['first_issue']]['corner'],'low')
        self.assertIn('放大区',low['points'][1]['blockers'][0]['message'])
        self.assertTrue(mid['conditional'])
        self.assertIn('稳压器', ''.join(mid['points'][0]['caveats']))
        self.assertAlmostEqual(mid['worst'][0]['margin'],.01)
        self.assertAlmostEqual(mid['worst'][1]['margin'],3100/1890-1.5)
        self.assertAlmostEqual(mid['worst'][2]['margin'],.8371345029, places=6)
        self.assertEqual(r['points'][high['first_issue']]['corner'],'high')
        self.assertAlmostEqual(high['points'][2]['values'][1],3100/2100)
        self.assertEqual(len(r['criteria'][1]['qualified']),7)
        self.assertNotIn(2000,r['criteria'][1]['qualified'])

    def test_other_resistor_is_impossible_at_full_load(self):
        g,p = demo_task('R3')
        r = search(g,p)
        self.assertIsNone(r['selection'])
        self.assertEqual((r['summary']['total'],r['conflict']), (348,['满载']))
        self.assertFalse(r['cases'][-1]['qualified'])
        self.assertFalse(r['inconclusive'])

    def test_zener_bias_and_power_must_pass_at_each_point(self):
        g,p = shunt_task()
        r = search(g,p)
        self.assertEqual(r['summary']['total'],450)
        self.assertEqual(r['state'],'selected')
        self.assertEqual([c['ohm'] for c in r['candidates'] if c['qualified']],[220,240,270])
        self.assertEqual(r['selection']['ohm'],270)
        self.assertEqual(r['criteria'][1]['qualified'][0],220)
        self.assertEqual(max(r['criteria'][0]['qualified']),620)

    def test_selected_endpoints_rebuilt_for_all_original_cases_with_annotations(self):
        r = self.record
        for corner,ohm in [('nominal',1800),('low',1710),('high',1890)]:
            proof = dict(r['selection'],corner=corner)
            pair = analyze(self.graph,dict(self.packet,selection=proof,drawings=True))
            self.assertEqual(pair['change']['ohm'],ohm)
            self.assertEqual(pair['change']['nominal_ohm'],1800)
            self.assertEqual(pair['summary']['after']['solved'],4)
            for i,row in enumerate(pair['cases']):
                self.assertNotIn('R4',row['before']['scenario']['edits'])
                self.assertEqual(row['after']['scenario']['edits']['R4']['params']['ohm'],ohm)
                self.assertEqual(next(x['value'] for x in row['after']['applied'] if x['id']=='R4'),ohm)
                self.assertEqual(row['after']['annotations']['Q1']['state'],'sat')
                j = next(j for j,d in enumerate(r['points']) if d['corner']==corner and d['case']==i)
                self.assertEqual([c['value'] for c in row['after']['checks']],r['candidates'][6]['points'][j]['values'])
        self.assertEqual((self.graph,self.packet),self.original)

    def test_even_a_failed_candidate_can_be_inspected_as_a_trial(self):
        proof = dict(self.record['selection'],ohm=1600,corner='low')
        pair = analyze(self.graph,dict(self.packet,selection=proof))
        self.assertEqual(pair['change']['ohm'],1520)
        self.assertEqual(pair['summary']['after']['risk'],4)

    def test_stale_key_fake_standard_extra_edits_and_two_trials_refused(self):
        g = self.graph
        proof = self.record['selection']
        for patch in [dict(key='old'), dict(ohm=1750),dict(ohm=True),dict(corner='edge'),dict(corner=[]),
                      dict(net='V'),dict(search=proof['search'] | dict(tolerance_pct=4))]:
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                analyze(g,dict(self.packet,selection=proof | patch))
        for patch in [dict(targets=[]),dict(cases=self.packet['cases'][:3]),dict(trial={})]:
            with self.assertRaises(ValueError):
                analyze(g,dict(self.packet,selection=proof,**patch))
        p = tiny(resistor())
        first = search(resistor(),p)
        with self.assertRaises(ValueError):
            analyze(resistor(),dict(p,selection=first['selection'] | dict(corner='low')))

    def test_mcp_short_page_and_full_record(self):
        from lab_control import solve
        from rc_mcp import TOOLS
        self.assertIn('static_select', TOOLS['design'][1]['action']['enum'])
        g = resistor()
        p = tiny(g,low=100,high=1000)
        r = solve(dict(graph=g,action='design',args=dict(action='static_select',offset=8,scenario=json.dumps(p))))
        self.assertNotIn('netlist',json.dumps(r['task']))
        self.assertEqual(len(r['task']['candidates']),8)
        self.assertEqual(r['task']['candidates'][0]['ohm'],220)
        self.assertEqual(len(r['static_result']['candidates']),25)
        self.assertEqual(preview(r['static_result'],24)['task']['candidates'][0]['ohm'],1000)

    def test_offline_report_and_mixed_records_escape_user_text(self):
        from tools.static_matrix_report import entry,html
        g = resistor()
        p = tiny(g)
        hostile = '</script><script>alert(1)</script>'
        p['cases'][0]['name'] = hostile
        r = search(g,p)
        text = html([entry(r,hostile),entry(analyze(g,p),'original')])
        self.assertNotIn('<script>alert(1)',text)
        self.assertIn('Content-Security-Policy',text)
        self.assertIn('data-sel-focus',text)
        self.assertNotIn('<script src=',text)
        with self.assertRaises(ValueError):
            entry(dict(r,points=[]),'broken')
        with self.assertRaises(ValueError):
            entry(dict(r,candidates=[]),'broken')


class BatchIsolation(TestCase):
    def test_repeated_topology_switches_against_fresh_calls(self):
        decks = [
            (['V1 a 0 3.3','R1 a b 1000','R2 b 0 2000'],['b','v1#branch']),
            (['V2 x 0 5','R1 x y 100','I1 y 0 0.002'],['y','v2#branch']),
            (['V1 a 0 -1.2','R1 a b 2000','R2 b 0 1000'],['b','v1#branch'])]
        fixtures = [(['RC Lab static operating point',*cards,'.op','.end'],names) for cards,names in decks]
        expected = [solve_deck(*pair)[0] for pair in fixtures]
        batch = StaticBatch()
        first = None
        for i in [0,1,2,0,2,1,0]:
            data,_ = batch(*fixtures[i])
            if first is None:
                first = data
            self.assertEqual(data,expected[i])
        self.assertAlmostEqual(first['b'][0].real,2.2)
        self.assertEqual(batch.runs,7)

    def test_fresh_call_invalidates_older_callback(self):
        lines = ['RC Lab static operating point','V1 a 0 2','R1 a 0 100','.op','.end']
        batch = StaticBatch()
        batch(lines,['a'])
        solve_deck(lines,['a'])
        with self.assertRaisesRegex(ValueError,'结束'):
            batch(lines,['a'])
        self.assertTrue(batch.closed)
        self.assertEqual(StaticBatch()(lines,['a'])[0]['a'][0].real,2.)

    def test_failure_disables_batch_no_stale_vectors(self):
        lines = ['RC Lab static operating point','V1 a 0 2','R1 a 0 100','.op','.end']
        batch = StaticBatch()
        self.assertEqual(batch(lines,['a'])[0]['a'][0].real,2.)
        with self.assertRaisesRegex(ValueError,'没有返回'):
            batch(lines,['not_a_node'])
        self.assertTrue(batch.closed)
        with self.assertRaisesRegex(ValueError,'结束'):
            batch(lines,['a'])
        self.assertEqual(batch.runs,1)
        self.assertEqual(solve_deck(lines,['a'])[0]['a'][0].real,2.)

    def test_batch_accepts_only_single_op_internal_cards(self):
        batch = StaticBatch()
        for card in ['.tran 1 10','.include bad','R1 x 0 1\n.end','R1 x 0 1\r.op','C1 x 0 1p','']:
            with self.subTest(card=card),self.assertRaisesRegex(ValueError,'内部'):
                batch(['RC Lab static operating point',card,'.op','.end'],[])
        self.assertEqual(batch.runs,0)

    def test_full_operating_regions_and_branch_readings_match(self):
        g,p = demo_task()
        p['search'] = cfg('R4',1600,2000,5)
        data,cases,targets,_,_ = validated(g,p)
        template = deepcopy(data)
        r = search(g,p)
        solver = StaticBatch()
        captured = []
        for c in r['candidates']:
            for index,pt in enumerate(c['points']):
                q = changed(cases[r['points'][index]['case']]['scenario'],'R4',pt['actual_ohm'])
                batched = Review(g,q,template=data,engine=solver)
                captured.append((batched,q,pt))
        self.assertEqual(data,template)
        for batched,q,pt in captured:
            single = Review(g,q)
            for key in ('states','netlist','volts','rails','flows','history','power_tree','purposes'):
                self.assertEqual(batched.result[key],single.result[key],key)
            self.assertEqual(pt,dict(sample(single,targets,'R4'),actual_ohm=pt['actual_ohm']))
