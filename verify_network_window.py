"""Independent checks for the shared supply axis, brackets, and local point replay."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from designlab.network_window import join, sample_all, summarize
from designlab.static_meter import build
from designlab.static_regulation import preview, run
from verify_power_network import example, exact, meter


def fixture():
    graph, req = example()
    req.update(mode='window', alternate=[dict(s, column='max') for s in req['models']],
               scan=dict(case_indices=[0], source='BAT', low_V=3.2, high_V=3.8, points=13, regulated=False))
    return graph, req


def flags(state):
    return dict(status=state, unknown=['?'] if state in ('unknown', 'blocked') else [])


class RefinementTests(TestCase):
    def test_narrow_overlap_missed_by_coarse_axis(self):
        def solve(v):
            return [flags('inside' if v >= 3.404 else 'outside'),
                    flags('inside' if v <= 3.405 else 'outside')]
        grid, limited = sample_all([3.39, 3.40, 3.41], 2, solve)
        self.assertFalse(limited)
        x = sorted(grid)
        shared = summarize(x, [join(grid[v]) for v in x])
        self.assertEqual(len(shared['spans']), 1)
        self.assertEqual([e['entering'] for e in shared['edges']], [True, False])
        for value, edge in zip((3.404, 3.405), shared['edges']):
            self.assertLessEqual(edge['low_V'], value)
            self.assertGreaterEqual(edge['high_V'], value)
            self.assertTrue(edge['resolved'])

    def test_gaps_break_spans_and_block_refinement(self):
        states = ['inside','blocked','outside','unknown','inside','inside','outside','inside']
        samples = list(map(flags, states))
        report = summarize(list(range(8)), samples)
        self.assertEqual([(x['start'], x['end']) for x in report['spans']], [(0,0),(4,5),(7,7)])
        self.assertEqual([x['left'] for x in report['edges']], [5,6])
        self.assertFalse(report['edges'][0]['resolved'])
        self.assertEqual(join(samples[:3])['status'], 'blocked')
        self.assertEqual(join(samples[2:4])['status'], 'unknown')
        grid, _ = sample_all([0,1,2,3,4], 1, lambda i:[samples[i]])
        self.assertEqual(len(grid), 5)

    def test_budget_never_drops_one_of_the_combinations(self):
        with patch('designlab.network_window.MAX_RUNS', 8):
            grid, limited = sample_all([0,1,2], 2, lambda v:[flags('inside' if v>.4 else 'outside')]*2)
        self.assertTrue(limited)
        self.assertEqual(len(grid), 4)
        self.assertTrue(all(len(points)==2 for points in grid.values()))

    def test_outside_and_missing_reading_never_form_a_bracket(self):
        a = dict(flags('outside'), unknown=['unread'])
        b = flags('inside')
        self.assertFalse(summarize([0,1],[a,b])['edges'])
        self.assertFalse(summarize([0,1],[join([a]),join([b])])['edges'])


class WindowTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, cls.req = fixture()
        cls.result = run(cls.graph, cls.req)

    def setUp(self):
        self.g, self.q = fixture()

    def test_all_points_against_independent_piecewise_solution(self):
        r = self.result
        self.assertEqual(len(r['coarse']),13)
        self.assertGreater(r['counts']['extra'],0)
        self.assertEqual(r['counts']['total'],len(r['axis'])*2)
        for i, v in enumerate(r['axis']):
            good = True
            for tr, drop in zip(r['tracks'], (1,1.3)):
                p = tr['samples'][i]
                vin, digital, audio, current = exact(v, 33, 22, drop, drop)
                s = {x['net']:x for x in p['stages']}
                self.assertAlmostEqual(s['DIGITAL']['input_V'], vin, places=7)
                self.assertAlmostEqual(s['DIGITAL']['volts'], digital, places=7)
                self.assertAlmostEqual(s['AUDIO']['volts'], audio, places=7)
                self.assertAlmostEqual(s['BAT']['mA'], current*1000, places=6)
                ok = min(audio,digital) >= 3.15 and current <= .260
                self.assertEqual(ok,p['status']=='inside')
                good &= ok
            self.assertEqual(good,r['common']['samples'][i]['status']=='inside')

    def test_bracket_includes_analytic_boundary_and_identifies_limiting_model(self):
        r = self.result
        edge, = r['common']['edges']
        vin = 3.15*(22+1.3)/22
        expected = vin+.5*(3.15/22+vin/(33+1.3)+3.2e-6)
        self.assertTrue(edge['low_V'] < expected <= edge['high_V'])
        self.assertLessEqual(edge['high_V']-edge['low_V'], .0001)
        self.assertEqual(r['common']['samples'][edge['left']]['affected'], [1])
        self.assertEqual(r['common']['samples'][edge['right']]['affected'], [])
        self.assertEqual(r['tracks'][1]['samples'][edge['left']]['failures'], ['AUDIO · 节点电压'])

    def test_hold_regulation_is_a_separate_criterion(self):
        self.q['scan']['regulated'] = True
        r = run(self.g,self.q)
        edge, = r['common']['edges']
        expected = 3.3+.15*1.3+.5*(.25+3.2e-6)
        self.assertTrue(edge['low_V'] <= expected <= edge['high_V'])
        self.assertTrue(edge['low_V'] > self.result['common']['edges'][0]['high_V'])
        self.assertIn('U2 · 退出稳压',r['tracks'][1]['samples'][edge['left']]['failures'])

    def test_narrow_window_with_no_acceptable_coarse_voltage(self):
        self.q.pop('alternate')
        self.q['matrix']['targets'] = [dict(metric='node_V', net='AUDIO', min=3.15, max=3.151)]
        r = run(self.g,self.q)
        p = r['tracks'][0]['samples']
        self.assertTrue(all(p[i]['status']=='outside' for i in r['coarse']))
        self.assertEqual(p[0]['violations'][0]['side'],'min')
        self.assertEqual(p[-1]['violations'][0]['side'],'max')
        self.assertGreater(r['counts']['common'],0)
        self.assertEqual([e['entering'] for e in r['common']['edges']],[True,False])
        self.assertTrue(all(e['resolved'] for e in r['common']['edges']))

    def test_two_sided_voltage_window(self):
        self.q['matrix']['targets'][1]['max'] = 3.19
        self.q.pop('alternate')
        r = run(self.g,self.q)
        self.assertEqual([e['entering'] for e in r['common']['edges']],[True, False])
        self.assertTrue(all(e['resolved'] for e in r['common']['edges']))

    def test_current_constraint_can_prevent_any_shared_point(self):
        self.q['scan']['case_indices'] = [0,3]
        self.q.pop('alternate')
        r = run(self.g,self.q)
        self.assertGreater(r['tracks'][0]['counts']['inside'], 0)
        self.assertFalse(r['common']['spans'])
        self.assertIn('BAT · 电流余量', r['tracks'][1]['samples'][-1]['failures'])

    def test_blocked_track_retained_without_numeric_evidence(self):
        self.q['scan']['case_indices'] = [4,0]
        self.q.pop('alternate')
        r = run(self.g,self.q)
        self.assertEqual(r['common']['counts']['blocked'], len(r['axis']))
        self.assertFalse(r['common']['edges'] or r['common']['spans'])
        self.assertGreater(r['tracks'][0]['counts']['inside'],0)
        for p in r['tracks'][1]['samples']:
            self.assertIn('U2', p['unknown'][0])
            self.assertIsNone(p['netlist'])
            self.assertFalse(p['stages'] or p['checks'])

    def test_selected_point_recomputes_deck_and_meter_with_own_identity(self):
        r = self.result
        left = r['common']['edges'][0]['left']
        sheets = set()
        for i in (left,left+1):
            for j, models in enumerate((self.q['models'],self.q['alternate'])):
                scan = dict(case_index=0, source='BAT', points=1, at_V=r['axis'][i])
                req = dict(mode='network', matrix=self.q['matrix'], models=models, scan=scan)
                data = run(self.g,req)
                self.assertEqual(data['cases'][0]['point']['netlist'], r['tracks'][j]['samples'][i]['netlist'])
                blank = build(self.g,meter(req))
                self.assertEqual(len(blank['rows']),9)
                self.assertEqual(blank['counts']['filled'],0)
                self.assertEqual(blank['cases'][0]['sources'][0]['volts'],r['axis'][i])
                sheets.add(blank['sheet'])
        self.assertEqual(len(sheets),4)

    def test_single_scenario_and_original_boundaries(self):
        req = dict(mode='window', scenario=self.q['matrix']['cases'][0]['scenario'],
                   models=[],scan=dict(self.q['scan'], points=3))
        r = run(self.g,req)
        self.assertEqual(r['counts']['common'],3)
        self.assertTrue(r['tracks'][0]['samples'][0]['cautions'])
        req['scan']['regulated'] = True
        with self.assertRaises(ValueError):
            run(self.g,req)

    def test_context_preserved_and_replay_is_stable(self):
        before = deepcopy((self.g,self.q))
        r = run(self.g,json.loads(json.dumps(self.result['request'])))
        self.assertEqual(r,self.result)
        self.assertEqual(before,(self.g,self.q))
        other = dict(self.q,models=list(reversed(self.q['models'])))
        self.assertEqual(run(self.g,other)['fingerprint'],r['fingerprint'])

    def test_preview_uses_axis_offsets(self):
        r = self.result
        p = preview(r,3)
        self.assertEqual([x['source_V'] for x in p['rows']], r['axis'][3:7])
        self.assertEqual(p['total'],len(r['axis']))
        self.assertNotIn('netlist',json.dumps(p))
        self.assertEqual(preview(r,len(r['axis']))['rows'],[])

    def test_malformed_requests_rejected_before_solving(self):
        bad = [dict(self.q,scan=dict(self.q['scan'],**change)) for change in (
            dict(case_indices=[]),dict(case_indices=[True]),dict(case_indices=[-1]),dict(case_indices=[0,0]),
            dict(case_indices=[5]),dict(points=2),dict(points=17),dict(points=3.2),dict(regulated=1),
            dict(low_V=float('nan')),dict(low_V=3.8),dict(high_V=float('inf')),dict(source='AUDIO'),
            dict(source='GND'),dict(at_V=3.2),dict(extra=1))]
        bad += [dict(self.q,**change) for change in (
            dict(alternate=[]),dict(alternate=self.q['models']),dict(alternate=None),dict(models=None),
            dict(models=[self.q['models'][0]]*2),dict(model={}),dict(cases=[]),dict(netlist='x'))]
        with patch('designlab.network_window.evaluate',side_effect=AssertionError):
            for req in bad:
                with self.subTest(req=req), self.assertRaises(ValueError):
                    run(self.g,req)

    def test_single_point_requires_explicit_typed_voltage(self):
        good = dict(case_index=0,source='BAT',points=1,at_V=3.42)
        q = dict(mode='network',matrix=self.q['matrix'],models=self.q['models'])
        for change in (dict(at_V=True),dict(at_V=-1),dict(at_V=float('nan')),dict(source='AUDIO'),
                       dict(points=True),dict(points=3),dict(low_V=3.1)):
            with self.assertRaises(ValueError):
                run(self.g,dict(q,scan=dict(good,**change)))

    def test_mcp_voltage_page_and_point_meter(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from tools.check_mcp import Client
        with TemporaryDirectory() as tmp:
            client = Client(Path(tmp), Path(tmp)/'out')
            try:
                key = client.call('open', file='demo:network')['project']
                page = client.call('design', project=key, action='static_regulation',
                                   scenario=json.dumps(self.q), offset=15)
                self.assertEqual(page['task'], preview(self.result,15))
                at = self.result['common']['edges'][0]['high_V']
                req = dict(side='network', matrix=self.q['matrix'], models=self.q['alternate'],
                           scan=dict(case_index=0, source='BAT', points=1, at_V=at))
                result = client.call('design', project=key, action='static_meter', scenario=json.dumps(req))
                self.assertEqual(result['task']['sheet'], build(self.g,req)['sheet'])
            finally:
                client.close()

    def test_blocked_meter_does_not_substitute_the_original_point(self):
        req = dict(side='network', matrix=self.q['matrix'], models=self.q['models'],
                   scan=dict(case_index=4, source='BAT', points=1, at_V=3.55))
        report = build(self.g,req)
        self.assertFalse(report['cases'][0]['solved'])
        self.assertTrue(report['rows'])
        self.assertTrue(all(x['model'] is None for x in report['rows']))

    def test_no_requirement_no_limit_and_no_selected_regulator(self):
        scenario = self.q['matrix']['cases'][0]['scenario']
        scenario['sources'] = [dict(net='BAT',volts=3.65)]
        for k in ('U1','U2'):
            scenario['edits'][k] = dict(open=True)
        req = dict(mode='window',scenario=scenario,models=[],scan=dict(self.q['scan'],points=3))
        r = run(self.g,req)
        self.assertFalse(r['common']['spans'])
        self.assertEqual(r['common']['counts']['unknown'],3)

    def test_inconsistent_source_and_excess_combinations_rejected(self):
        self.q['scan']['case_indices'] = [0,1]
        self.q['matrix']['cases'][1]['scenario']['sources'][0]['role'] = 'signal'
        with self.assertRaisesRegex(ValueError,'接近拐点'):
            run(self.g,self.q)
        cases = self.q['matrix']['cases']
        cases.extend(dict(deepcopy(cases[0]),name='extra'+str(i)) for i in range(4))
        self.q['scan']['case_indices'] = list(range(9))
        with self.assertRaisesRegex(ValueError,'16'):
            run(self.g,self.q)
