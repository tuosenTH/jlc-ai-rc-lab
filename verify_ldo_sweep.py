"""Circuit-level source voltage boundaries and independent verification of the sampled data."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from designlab.ldo_curves import DC_OPTIONS
from designlab.ldo_example import demo
from designlab.ldo_sweep import at_voltage, common_boundaries, trace, RESOLUTION_V, MAX_GRID
from designlab.static_meter import build
from designlab.static_regulation import run, preview
from designlab.static_studies import Shelf
from solver import StaticBatch, solve_deck
from verify_ldo import radio_ldo_graph, scenario, teaching_matrix, two_rails


def scan(net='BAT', **settings):
    return dict(dict(source=net, low_V=3., high_V=3.6, minimum_V=3.15, points=7), **settings)


def study(g, **settings):
    return dict(mode='sweep', model=dict(part='U1', column='both'), scan=scan(**settings),
                matrix=teaching_matrix(g))


def single(g, **settings):
    return dict(mode='sweep', model=dict(part='U4', column='typ'), scan=scan('VIN', **settings),
                scenario=scenario(g)[1])


def observed(v, state):
    if state is None:
        return dict(source_V=v, solved=False, blocked='无读数')
    return dict(source_V=v, solved=True, meets=dict.fromkeys(('nominal','percent98','minimum'),state))


class BoundaryTests(TestCase):
    def test_each_grid_and_refined_point_matches_load_line(self):
        g = demo()
        request = study(g)
        saved = deepcopy((g, request))
        r = run(g, request)
        self.assertEqual(saved, (g, request))
        self.assertEqual(r['counts']['groups'], 2)
        self.assertEqual(r['groups'][0]['indices'], list(range(5)))
        self.assertEqual(r['counts']['grid'], 28)
        self.assertEqual(r['counts']['blocked'], 14)
        self.assertEqual(r['counts']['solved'], r['counts']['total']-14)
        self.assertEqual(len(r['series']), 4)
        json.dumps(r, allow_nan=False)
        for s,rd in zip(r['series'][:2], (1.,1.3)):
            self.assertFalse(s['limited'])
            self.assertEqual(s['blocked'], 0)
            self.assertEqual(s['points'][0]['source_V'], 3.)
            self.assertEqual(s['points'][-1]['source_V'], 3.6)
            self.assertEqual(sum(p['kind']=='grid' for p in s['points']), 7)
            xs = [p['source_V'] for p in s['points']]
            self.assertEqual(xs, sorted(set(xs)))
            for p in s['points']:
                a = min(3.3/22, p['source_V']/(22+.05+rd))
                self.assertAlmostEqual(p['out_V'], 22*a, places=8)
                self.assertAlmostEqual(p['vin_V'], p['source_V']-.05*a, places=8)
                self.assertAlmostEqual(p['output_mA'], 1000*a, places=7)
                self.assertAlmostEqual(p['source_mA'], 1000*a, places=7)
                self.assertAlmostEqual(p['path_mV'], 50*a, places=6)
                self.assertAlmostEqual(p['loss_mW'], 1000*a*(p['vin_V']-p['out_V']), places=7)
                self.assertAlmostEqual(p['drop_mV'], 1000*rd*a, places=7)
                self.assertLess(p['kcl_A'], 1e-9)
                self.assertEqual(p['meets']['minimum'], p['checks'][0]['status']=='inside')
            for k,v in [('nominal',3.3), ('percent98',3.3*.98), ('minimum',3.15)]:
                expected = v*(22+.05+rd)/22
                gate = s['gates'][k]
                self.assertEqual(gate['status'], 'crossing')
                edge, = gate['edges']
                self.assertTrue(edge['rising'] and edge['refined'])
                self.assertLessEqual(edge['low_V'], expected+1e-7)
                self.assertGreaterEqual(edge['high_V'], expected-1e-7)
                self.assertLessEqual(edge['high_V']-edge['low_V'], RESOLUTION_V+1e-12)
                self.assertFalse(s['points'][edge['left']]['meets'][k])
                self.assertTrue(s['points'][edge['right']]['meets'][k])

    def test_light_load_has_neither_fake_reference_nor_crossing(self):
        r = run(demo(), study(demo()))
        self.assertEqual(r['counts']['confirmations'],0)
        self.assertTrue(all(t['status']=='gaps' and 'high_V' not in t for t in r['common'].values()))
        for s in r['series'][2:]:
            self.assertEqual(s['solved'],0)
            for p in s['points']:
                self.assertIn('未外推',p['blocked'])
                self.assertNotIn('out_V',p)
                self.assertNotIn('meets',p)
            self.assertTrue(all(t['status']=='unknown' and not t['edges'] for t in s['gates'].values()))

    def test_constant_current_and_quiescent_drops_are_separate(self):
        g=demo()
        q=teaching_matrix(g)['cases'][0]['scenario']
        q['edits']={'U1':dict(params=dict(iq_mA=.0016)), 'R2':dict(load=['OUT','GND'],params=dict(load_mA=68.6))}
        r=run(g,dict(mode='sweep', scenario=q, scan=scan(), model=dict(part='U1',column='both')))
        for s,rd in zip(r['series'],(1.,1.3)):
            for p in s['points']:
                self.assertAlmostEqual(p['source_mA'],68.6016,places=6)
                self.assertAlmostEqual(p['path_mV'],3.43008,places=6)
                self.assertAlmostEqual(p['out_V'],min(3.3,p['source_V']-.00343008-.0686*rd))
            e,=s['gates']['minimum']['edges']
            self.assertLess(e['low_V'],3.15+.00343008+.0686*rd)
            self.assertGreaterEqual(e['high_V'],3.15+.00343008+.0686*rd)

    def test_single_source_without_path_resistance_and_requested_limit(self):
        g=radio_ldo_graph()
        q=single(g,low_V=3.4,high_V=3.8,minimum_V=3.29)
        q['scenario']['sources'][0]['limit_mA']=100
        r=run(g,q)
        s,=r['series']
        self.assertEqual(s['gates']['percent98']['status'],'above')
        self.assertEqual(s['gates']['minimum']['status'],'crossing')
        for p in s['points']:
            self.assertAlmostEqual(p['path_mV'],0)
            self.assertLess(p['source_margin_mA'],0)
            self.assertGreater(p['risk'],0)
        self.assertEqual(run(g,single(g,minimum_V=4))['series'][0]['gates']['minimum']['status'],'below')

    def test_invalid_midpoint_breaks_the_interval(self):
        s=trace([1.,2.,3.], lambda v: observed(v,None if v==1.5 else v>1.5))
        self.assertEqual(s['blocked'],1)
        self.assertEqual(s['gates']['minimum'],dict(status='gaps',gaps=True,edges=[]))
        self.assertEqual(s['points'][1]['kind'],'refine')

    def test_reverse_and_multiple_crossings(self):
        s=trace([1.,2.,3.,4.],lambda v:observed(v,1.4<=v<2.9 or v>=3.2))
        gate=s['gates']['nominal']
        self.assertEqual(gate['status'],'multiple')
        self.assertEqual([e['rising'] for e in gate['edges']],[True,False,True])
        self.assertTrue(all(e['refined'] for e in gate['edges']))
        self.assertFalse(s['limited'])

    def test_refinement_budget_never_becomes_precision(self):
        s=trace([1.,2.,3.],lambda v:observed(v,v>=1.4),limit=2)
        self.assertTrue(s['limited'])
        self.assertFalse(s['gates']['minimum']['edges'][0]['refined'])
        self.assertEqual(len(s['points']),5)

    def test_grid_equal_to_limit_and_knee(self):
        g=radio_ldo_graph()
        q=single(g,low_V=3.3,high_V=3.6,minimum_V=3.3)
        s,=run(g,q)['series']
        knee=next(p for p in s['points'] if abs(p['source_V']-3.45)<1e-10)
        self.assertEqual(knee['state'],'knee')
        self.assertTrue(all(knee['meets'].values()))
        self.assertEqual(s['gates']['nominal'],s['gates']['minimum'])

    def test_shared_brackets_recompute_each_load_at_identical_voltages(self):
        g=demo()
        req=study(g)
        req['matrix']['cases'][-1]['scenario']['edits']['R2']['params']['ohm']=33.
        r=run(g,req)
        self.assertGreater(r['counts']['confirmations'],0)
        for k,target in zip(('nominal','percent98','minimum'),(3.3,3.234,3.15)):
            band=r['common'][k]
            self.assertEqual(band['status'],'crossing')
            self.assertEqual(band['limiting'],[1])
            self.assertLessEqual(band['high_V']-band['low_V'],RESOLUTION_V)
            for i,(load,drop) in enumerate([(22,1.),(22,1.3),(33,1.),(33,1.3)]):
                for side in ('low','high'):
                    value=min(3.3,band[side+'_V']*load/(load+.05+drop))
                    self.assertAlmostEqual(band['checks'][i][side+'_out_V'],value)
                    self.assertEqual(band['checks'][i][side+'_met'],value>=target-1e-7)

    def test_common_result_fails_closed_on_unseen_gap_or_reversal(self):
        def fake(v, threshold):
            return dict(observed(v,v>=threshold),out_V=v,risk=0)
        grids=[trace([1.,2.,3.],lambda v:fake(v,t)) for t in (1.4,1.7)]
        result,n=common_boundaries(grids,lambda i,v:observed(v,None))
        self.assertGreater(n,0)
        self.assertTrue(all(t['status']=='gaps' for t in result.values()))
        result,n=common_boundaries(grids,lambda i,v:fake(v,4.))
        self.assertTrue(all(t['status']=='conflict' for t in result.values()))
        rev=trace([1.,2.,3.],lambda v:observed(v,v<=1.5))
        result,n=common_boundaries([rev],None)
        self.assertTrue(all(t['status']=='irregular' for t in result.values()))
        self.assertEqual(n,0)


class GuardTests(TestCase):
    def test_bad_fields_and_bounded_cost_before_solving(self):
        g=demo()
        req=study(g)
        with mock.patch('solver.StaticBatch',side_effect=AssertionError('unexpected call')):
            for bad in [None,{},scan(points=102),scan(points=2),scan(points=True),scan(points=3.5),
                        scan(low_V=-1),scan(low_V=True),scan(high_V=3),scan(high_V=3.0005),
                        scan(low_V=float('nan')),scan(minimum_V=float('inf')),scan(minimum_V=-1),
                        scan(source='GND'),scan(source='OUT'),scan(source='VIN'),scan(source=['BAT']),
                        scan(netlist='.end')]:
                with self.subTest(scan=bad),self.assertRaises(ValueError):
                    run(g,dict(req,scan=bad))
            for patch in [dict(mode='circuit'),dict(mode='bench'),dict(model=None),dict(override={}),
                          dict(result={}),dict(scenario={}),dict(matrix=dict(req['matrix'],revision='bad')),
                          dict(matrix=dict(req['matrix'],trial={})),dict(model=dict(req['model'],points=[]))]:
                with self.subTest(patch=patch),self.assertRaises(ValueError):
                    run(g,dict(req,**patch))
            for i,c in enumerate(req['matrix']['cases']):
                c['scenario']['edits']['R2']['params']['ohm']=i+20
            with self.assertRaisesRegex(ValueError,str(MAX_GRID)):
                run(g,dict(req,scan=scan(points=101)))

    def test_wrong_power_signal_duplicate_and_tampered_voltage(self):
        g=radio_ldo_graph()
        for case in ('signal','duplicate','malformed'):
            req=single(g)
            src=req['scenario']['sources'][0]
            if case=='signal':src.update(role='signal')
            if case=='duplicate':req['scenario']['sources'].append(dict(src))
            if case=='malformed':src['volts']='unset'
            with self.subTest(case=case),self.assertRaises(ValueError):
                run(g,req)

    def test_unrelated_root_is_not_silently_swept(self):
        g=radio_ldo_graph()
        g['nets'].append('OTHER')
        req=single(g,source='OTHER')
        req['scenario']['sources'].append(dict(net='OTHER', volts=4.))
        s,=run(g,req)['series']
        self.assertEqual(s['solved'],0)
        self.assertIn('上游边界',s['reasons'][0]['reason'])

    def test_missing_external_source_in_one_branch_does_not_hide_the_others(self):
        g=demo()
        req=study(g)
        req['matrix']['cases'][0]['scenario']['sources'].pop()
        r=run(g,req)
        self.assertEqual(len(r['groups']),3)
        self.assertIn('外部供电',r['series'][0]['reasons'][0]['reason'])
        self.assertTrue(r['series'][2]['solved'])

    def test_enable_gap_then_valid_me6211_and_no_maximum_fallback(self):
        g,matrix=two_rails()
        req=dict(mode='sweep',matrix=matrix,scan=scan('VIN'),model=dict(part='U3',column='typ'))
        r=run(g,req)
        s=r['series'][5]
        self.assertGreater(s['blocked'],0)
        self.assertGreater(s['solved'],0)
        self.assertTrue(s['gates']['minimum']['gaps'])
        self.assertIn('CE',s['points'][0]['blocked'])
        self.assertIn('未知',r['series'][0]['reasons'][0]['reason'])
        for p in s['points']:
            if p['solved']:
                self.assertAlmostEqual(p['out_V'],min(3.3,(p['source_V']+.02)*22/23.4))
        for k in ('both','max'):
            with self.assertRaisesRegex(ValueError,'最大值'):
                run(g,dict(req,model=dict(part='U3',column=k)))

    def test_limits_manual_drop_reverse_and_supply_range_are_retained(self):
        g=radio_ldo_graph()
        req=single(g,low_V=1.9,high_V=6.1)
        s,=run(g,req)['series']
        self.assertIn('工作范围',s['points'][0]['blocked'])
        self.assertIn('耗散',s['points'][-1]['blocked'])
        for key,v,why in [('drop',.05,'手填'), ('limit_mA',90.,'电流上限')]:
            q=single(g)
            q['scenario']['edits']['U4']=dict(params={key:v})
            s,=run(g,q)['series']
            self.assertIn(why,s['reasons'][0]['reason'])
            self.assertFalse(s['solved'])
        g['parts'][1]['nets'][1]='VIN'
        s,=run(g,single(g,low_V=3.4))['series']
        self.assertIn('反灌',s['reasons'][0]['reason'])

    def test_only_exact_ldo_solver_trailer_is_allowed(self):
        batch=StaticBatch()
        first=['RC Lab static operating point','V1 a 0 2','R1 a 0 200']
        end=['.op','.end']
        for trailer in [[DC_OPTIONS],['.temp 25'],[DC_OPTIONS,'.temp 25','.temp 25'],
                        [DC_OPTIONS,'.temp 26'],['.options reltol=1e-3','.temp 25'],
                        ['.include external',DC_OPTIONS,'.temp 25']]:
            with self.assertRaisesRegex(ValueError,'内部'):
                batch(first+trailer+end,['a'])
        for trailer in [[DC_OPTIONS,'.temp 25'],[]]:
            self.assertEqual(batch(first+trailer+end,['a'])[0]['a'][0].real,2.)


class ReplayTests(TestCase):
    def test_point_replay_meter_and_deck_match_each_threshold(self):
        g=demo()
        req=study(g)
        r=run(g,req)
        for s in r['series'][:2]:
            model=dict(part='U1',column=s['column'])
            for edge in (b['edges'][0] for b in s['gates'].values()):
                p=s['points'][edge['right']]
                q=at_voltage(req['matrix']['cases'][0]['scenario'],'BAT',p['source_V'])
                c=run(g,dict(scenario=q,model=model))['cases'][0]['after']
                readings=build(g,dict(scenario=q,side='ldo',regulation=model))
                out=next(v for v in readings['rows'] if v['a']=='OUT' and v['b']=='GND')
                self.assertAlmostEqual(out['model'],p['out_V'])
                name=c['node_map']['OUT']
                sim,_=solve_deck(c['netlist'].splitlines(),[name])
                self.assertAlmostEqual(sim[name][0].real,p['out_V'])

    def test_shelf_snapshot_reopens_without_source_mutation(self):
        g=demo()
        q=study(g)
        with TemporaryDirectory() as folder:
            path=Path(folder)/'study.sqlite'
            uid=Shelf(path).save(g,'直流门限','',q['matrix'])['id']
            original=Shelf(path).load(uid)
            g2,info=deepcopy(original)
            result=run(g2,dict(q,matrix=info['request']))
            self.assertEqual(original,Shelf(path).load(uid))
            self.assertEqual(run(g,q)['fingerprint'],result['fingerprint'])
            self.assertEqual(run(g,q)['series'],result['series'])

    def test_mcp_compact_result_and_offset(self):
        from tools.check_mcp import Client
        g=demo()
        req=study(g)
        with TemporaryDirectory() as tmp:
            client=Client(Path(tmp),Path(tmp)/'out')
            try:
                key=client.call('open',file='demo:regulation')['project']
                result=client.call('design',project=key,action='static_regulation',scenario=json.dumps(req))
                self.assertEqual(result['metrics']['curves'],4)
                self.assertEqual(result['task'],preview(run(g,req),0))
                self.assertNotIn('points',result['task']['curves'][0])
                self.assertEqual(len(preview(run(g,req),2)['curves']),2)
            finally:
                client.close()
