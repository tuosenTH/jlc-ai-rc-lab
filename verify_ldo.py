"""Regression tests for opt-in datasheet dropout studies."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from designlab.ldo_bench import stand
from designlab.ldo_curves import Curve
from designlab.ldo_example import demo
from designlab.static_meter import build
from designlab.static_plan import plan
from designlab.static_profiles import profiles
from designlab.static_regulation import run
from designlab.static_studies import Shelf


def part(ref, kind, value, roles, nets, numbers, *, meta=None, unresolved=None):
    row = dict(ref=ref, id=ref, kind=kind, value=value, pin_roles=roles,
               pin_numbers=numbers, nets=nets, unresolved=unresolved or [],
               pending_roles=[])
    if meta:
        row['sourceMetadata'] = meta
    return row


def radio_ldo_graph(load='22R'):
    meta = dict(mpn='ME6210A33M3G', manufacturer='MICRONE(南京微盟)',
                package='SOT-23', sku='C236680')
    u4 = part('U4', 'UNSUPPORTED', 'ME6210A33M3G',
              ['VIN', 'VOUT', 'VSS'], ['VIN', 'OUT', 'GND'], ['3', '2', '1'],
              meta=meta, unresolved=['U4 类型 UNSUPPORTED 尚未接入求解器'])
    r1 = part('R1', 'R', load, ['P', 'N'], ['OUT', 'GND'], ['1', '2'])
    return dict(parts=[u4, r1], nets=['VIN', 'OUT', 'GND'],
                erc=[], issues=[], wires=[])


def scenario(graph, source_v=3.4):
    data = plan(graph)
    return data, dict(
        revision=data['revision'], ground='GND',
        sources=[dict(net='VIN', volts=source_v),
                 dict(net='OUT', owner='U4', volts=3.3)],
        edits={}, gpio={}, purposes={}, logic={})


def two_rails():
    g = radio_ldo_graph()
    metadata = dict(mpn='ME6211C33M5G-N', manufacturer='MICRONE', package='SOT-23-5', sku='C82942')
    g['parts'].insert(0, part('U3', 'UNSUPPORTED', metadata['mpn'],
                               ['VIN','VSS','CE','NC','VOUT'], ['VIN','GND','CE','NC','AUDIO'],
                               list('12345'), meta=metadata))
    g['parts'].append(part('R2', 'R', '22R', ['P','N'], ['AUDIO','GND'], ['1','2']))
    g['nets'] += ['CE','NC','AUDIO']
    g['teaching_fixture'] = True
    data, q = scenario(g)
    q['sources'].append(dict(net='AUDIO', owner='U3', volts=3.3))
    cases = []
    for ce in (None, 0., .5, .75, 1., 3.4, 4.):
        sample = deepcopy(q)
        if ce is not None:
            sample['sources'].append(dict(net='CE', volts=ce, role='signal'))
        cases.append(dict(name=f'CE {ce}', scenario=sample))
    return g, dict(revision=data['revision'], cases=cases, targets=[])


def teaching_matrix(g):
    packet = profiles(g, dict(mode='regulation', revision=plan(g)['revision']))
    return {k:packet[k] for k in ('revision', 'cases', 'targets')}


class CurveTests(TestCase):
    def test_lookup_uses_table_and_bounded_interpolation(self):
        graph = radio_ldo_graph()
        data = plan(graph)
        item = next(x for x in data['ldos'] if x['ref'] == 'U4')
        curve = Curve.make(item, 'typ')
        self.assertEqual(curve.lookup(.1), (.1, 'table', [100.]))
        value, source, bracket = curve.lookup(.15)
        self.assertAlmostEqual(value, .15)
        self.assertEqual(source, 'linear')
        self.assertEqual(bracket, [100., 200.])

    def test_lookup_rejects_outside_datasheet_range(self):
        graph = radio_ldo_graph()
        item = next(x for x in plan(graph)['ldos'] if x['ref'] == 'U4')
        curve = Curve.make(item, 'typ')
        with self.assertRaisesRegex(ValueError, '范围外'):
            curve.lookup(.008)
        with self.assertRaisesRegex(ValueError, '范围外'):
            curve.lookup(.25)

    def test_identity_and_pin_mismatches_never_enable_a_curve(self):
        for edit in (dict(pin_numbers=['3','1','2']), dict(pin_numbers=['3','2','1','4']),
                     dict(pin_numbers=['3','2','2']), dict(sku='C999'), dict(pending_roles=['VIN']),
                     dict(unresolved=['接线待核']), dict(review={'replacement':'ME6210A33M3G'})):
            with self.subTest(edit=edit):
                g = radio_ldo_graph()
                g['parts'][0].update(edit)
                self.assertIsNone(plan(g)['ldos'][0]['sheet'])
        for key,val in [('manufacturer','OTHER'), ('package','SOT-89'), ('mpn','ME6210A33XG')]:
            g = radio_ldo_graph()
            g['parts'][0]['sourceMetadata'][key] = val
            self.assertFalse(any(r['sheet'] for r in plan(g)['ldos']))

    def test_quarantined_net_is_not_usable(self):
        g = radio_ldo_graph()
        g['quarantine'] = dict(nets=['VIN'])
        self.assertIsNone(plan(g)['ldos'][0]['sheet'])


class BenchTests(TestCase):
    def test_me6211_no_silent_max_fallback(self):
        g, p = two_rails()
        model = dict(part='U3',column='typ')
        req = dict(mode='bench',revision=p['revision'],model=model)
        r = run(g,req)
        self.assertEqual(r['counts'], dict(crossings=2, voltages=1602, loads=21))
        self.assertEqual([round(c['extracted_mV'],6) for c in r['checks']], [120.,260.])
        self.assertAlmostEqual(r['sweep']['points'][10]['out_V'], 3.21)
        with self.assertRaisesRegex(ValueError, '最大值'):
            run(g,dict(req,model=dict(model,column='max')))
        for patch in [dict(revision='old'),dict(volts=6.5),dict(volts=True),dict(volts=None),
                      dict(matrix=p),dict(netlist='external'),dict(model=dict(model,drop=.02))]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                run(g,dict(req,**patch))

    def test_bench_flags_but_does_not_approve_high_power_points(self):
        r = stand(plan(radio_ldo_graph())['ldos'][0], 'typ', 6.3)
        self.assertTrue(all(t['power_flag']==(t['mA']>99.999) for t in r['sweep']['points']))

    def test_me6210_typical_and_max_points_replay(self):
        graph = radio_ldo_graph()
        item = next(x for x in plan(graph)['ldos'] if x['ref'] == 'U4')
        typical = stand(item, 'typ')
        maximum = stand(item, 'max')
        self.assertEqual(typical['counts'], dict(crossings=3, voltages=2403, loads=39))
        self.assertEqual(maximum['counts'], dict(crossings=3, voltages=2403, loads=39))
        self.assertEqual([round(x['extracted_mV'], 6) for x in typical['checks']],
                         [10., 100., 200.])
        self.assertEqual([round(x['extracted_mV'], 6) for x in maximum['checks']],
                         [13., 130., 260.])


class CircuitTests(TestCase):
    def test_enable_is_checked_per_case_against_real_terminal_voltages(self):
        g,p = two_rails()
        r = run(g,dict(matrix=p,model=dict(part='U3',column='typ')))
        self.assertEqual(r['counts']['solved'], 2)
        for i,reason in [(0,'未知'), (1,'关断'), (2,'关断'), (3,'门限之间'), (6,'绝对额定')]:
            self.assertIn(reason,r['cases'][i]['blocked'])
            self.assertIsNone(r['cases'][i]['after'])
        # For a 22 ohm load in the second segment, Vdrop = 1.4 I - 0.02.
        for c in r['cases'][4:6]:
            self.assertAlmostEqual(c['coupled']['out_V'], 3.42*22/23.4)
            self.assertAlmostEqual(c['after']['volts']['OUT'], 3.3)
        self.assertTrue(any('CE' in s for s in r['cases'][4]['coupled']['cautions']))
        self.assertFalse(any('CE' in s for s in r['cases'][5]['coupled']['cautions']))

    def test_existing_manual_settings_and_limits_are_respected(self):
        for params,volts,why in [(dict(drop=.2),3.4,'手填'), (dict(target=3.),3.4,'标称'),
                                 (dict(limit_mA=100),3.4,'电流上限'), ({},6.,'耗散'),
                                 ({},18.,'绝对上限'), ({},1.9,'工作范围')]:
            with self.subTest(params=params,volts=volts):
                g = radio_ldo_graph()
                _,q = scenario(g,volts)
                q['edits']['U4'] = dict(params=params)
                c = run(g,dict(scenario=q,model=dict(part='U4',column='typ')))['cases'][0]
                self.assertIn(why,c['blocked'])
                self.assertIsNone(c['coupled'])
                self.assertIsNone(c['after'])

    def test_output_absorbing_current_is_not_a_forward_load(self):
        g = radio_ldo_graph()
        g['parts'][1]['nets'][1] = 'VIN'
        _,q = scenario(g)
        c = run(g,dict(scenario=q,model=dict(part='U4',column='typ')))['cases'][0]
        self.assertIn('反灌',c['blocked'])
        self.assertIsNone(c['coupled'])

    def test_invalid_model_and_mixed_requests_are_rejected(self):
        g,p = two_rails()
        req = dict(matrix=p,model=dict(part='U3',column='typ'))
        for patch in [dict(model=dict(part='R1',column='typ')),dict(matrix=dict(p,trial={})),
                      dict(matrix=dict(p,revision='stale')),dict(result={}),dict(scenario={})]:
            with self.subTest(keys=list(patch)),self.assertRaises(ValueError):
                run(g,dict(req,**patch))

    def test_resistive_load_is_coupled_to_dropout(self):
        graph = radio_ldo_graph()
        _, q = scenario(graph)
        result = run(graph, dict(scenario=q, model=dict(part='U4', column='typ')))
        row = result['cases'][0]
        self.assertEqual(result['counts']['solved'], 1)
        self.assertEqual(row['state'], 'dropout')
        self.assertAlmostEqual(row['coupled']['output_mA'], 147.8260869565)
        self.assertAlmostEqual(row['coupled']['out_V'], 3.25217391304348)
        self.assertAlmostEqual(row['coupled']['drop_mV'], 147.8260869565)
        self.assertAlmostEqual(row['coupled']['residual_V'], 0.)

    def test_missing_upstream_is_blocked_without_filling_voltage(self):
        graph = radio_ldo_graph()
        _, q = scenario(graph)
        q['sources'] = [q['sources'][1]]
        result = run(graph, dict(scenario=q, model=dict(part='U4', column='typ')))
        row = result['cases'][0]
        self.assertEqual(row['state'], 'blocked')
        self.assertIn('上游', row['blocked'])
        self.assertIsNone(row['coupled'])

    def test_meter_uses_recomputed_voltage_and_keeps_ldo_provenance(self):
        graph = radio_ldo_graph()
        _, q = scenario(graph)
        result = build(graph, dict(scenario=q, side='ldo',
                                   regulation=dict(part='U4', column='typ')))
        self.assertEqual(result['side'], 'ldo')
        self.assertIn('U4 · 典型压差模型', result['side_label'])
        values = {(row['a'], row['b']): row['model'] for row in result['rows']}
        self.assertAlmostEqual(values[('VIN', 'GND')], 3.4)
        self.assertAlmostEqual(values[('OUT', 'GND')], 3.25217391304348)
        self.assertAlmostEqual(values[('VIN', 'OUT')], .14782608695652)

    def test_original_graph_is_not_mutated(self):
        graph = radio_ldo_graph()
        before = deepcopy(graph)
        _, q = scenario(graph)
        run(graph, dict(scenario=q, model=dict(part='U4', column='max')))
        self.assertEqual(graph, before)


class ReplayTests(TestCase):
    def test_mcp_demo_circuit_and_bench(self):
        from tools.check_mcp import Client
        with TemporaryDirectory() as tmp:
            client = Client(Path(tmp),Path(tmp)/'out')
            try:
                self.assertIn('regulation',client.call('catalog')['examples'])
                key=client.call('open',file='demo:regulation')['project']
                def design(action, **params):
                    return client.call('design',project=key,action=action,scenario=json.dumps(params))
                data=design('static_plan')['task']
                self.assertEqual(data['revision'],plan(demo())['revision'])
                model=dict(part='U1',column='typ')
                bench=design('static_regulation',mode='bench',model=model,revision=data['revision'])
                self.assertEqual(bench['metrics']['voltages'],2403)
                packet=teaching_matrix(demo())
                r=design('static_regulation',matrix=packet,model=model)
                self.assertEqual(r['metrics']['blocked'],1)
                self.assertAlmostEqual(r['task']['cases'][2]['coupled']['out_V'],3.4*22/23.05)
                m=design('static_meter',matrix=packet,regulation=model,side='ldo')
                self.assertEqual(m['metrics']['no_model'],6)
                self.assertEqual(m['task']['rows'][0]['contact_a']['label'],'U1.3')
            finally:
                client.close()

    def test_teaching_fixture_matches_closed_form_across_knee_and_block(self):
        g = demo()
        p = teaching_matrix(g)
        saved = deepcopy((g,p))
        for col,rd in [('typ',1.),('max',1.3)]:
            r = run(g,dict(matrix=p,model=dict(part='U1',column=col)))
            self.assertEqual(r['counts']['solved'],5)
            self.assertEqual(r['counts']['knee'],int(col=='typ'))
            for c in r['cases'][:5]:
                b = c['coupled']
                current = min(3.3/22,c['before']['volts']['BAT']/(22+.05+rd))
                self.assertAlmostEqual(b['out_V'],22*current)
                self.assertAlmostEqual(b['input_mA'],1000*current)
                self.assertAlmostEqual(b['vin_V'],c['before']['volts']['BAT']-.05*current)
                self.assertTrue(c['after']['partial'])
                self.assertAlmostEqual(b['loss_mW'],1000*(b['vin_V']-b['out_V'])*current)
            self.assertIn('范围外',r['cases'][-1]['blocked'])
            self.assertEqual(r['cases'][3]['after']['checks'][0]['status'],'outside')
        self.assertEqual(saved,(g,p))
        with self.assertRaises(ValueError):
            teaching_matrix(radio_ldo_graph())

    def test_sheets_are_bound_to_the_column_and_never_fill_blocked_cases(self):
        g = demo()
        model = dict(part='U1',column='typ')
        p = dict(matrix=teaching_matrix(g),side='ldo',regulation=model)
        typ = build(g,p)
        other = dict(p,regulation=dict(model,column='max'))
        self.assertNotEqual(typ['sheet'],build(g,other)['sheet'])
        self.assertTrue(all(row['model'] is None for row in typ['rows'] if row['case_index']==5))
        self.assertEqual(typ['counts']['no_model'],len(typ['probes']))
        self.assertEqual([(r['contact_a']['number'],r['contact_b']['number']) for r in typ['rows'][:3]],
                         [('3','1'),('2','1'),('3','2')])
        with self.assertRaises(ValueError):
            build(g,dict(other,sheet=typ['sheet']))
        with self.assertRaises(ValueError):
            build(g,dict(other,csv=typ['template_csv']))

    def test_library_prioritizes_measured_rail_and_keeps_the_saved_snapshot(self):
        g,p = two_rails()
        with TemporaryDirectory() as folder:
            db = Shelf(Path(folder)/'studies.sqlite')
            for net,expected in [(None,'U4'),('AUDIO','U3'),('OUT','U4')]:
                p['targets'] = [dict(metric='node_V',net=net,min=3)] if net else []
                uid = db.save(g,'双输出','',p)['id']
                before = db.load(uid)
                view = db.action('study_peek',dict(id=uid))
                self.assertEqual(view['ldos'][0],expected)
                if net:
                    self.assertEqual(view['study']['focus_ref'],expected)
                self.assertEqual(before,db.load(uid))


if __name__ == '__main__':
    import unittest
    unittest.main()
