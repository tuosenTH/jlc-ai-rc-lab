"""Bounded operating-case comparisons. All fixtures here are synthetic."""
from copy import deepcopy
import json
from unittest import TestCase, mock

from designlab.api import operate
from designlab.static_dc import run
from designlab.static_loads import catalog
from designlab.static_plan import demo, plan
from verify_static_dc import graph, part, request
from verify_static_loads import chip, choice
from verify_static_power import mcu, set_gpio
from verify_static_purpose import zener


def profiles(g, mode='demo', **kwargs):
    return operate('static_profiles', g, dict(mode=mode, revision=plan(g)['revision'], **kwargs))


def sweep(g, q, *axes):
    return profiles(g, 'sweep', scenario=q, axes=list(axes))


def matrix(g, *scenarios, targets=None):
    return dict(revision=plan(g)['revision'], cases=[dict(name='case' + str(i), scenario=x)
                for i, x in enumerate(scenarios)], targets=targets or [])


def simulate(g, p, candidate=None):
    if candidate is not None:
        p = dict(p, trial={k: candidate[k] for k in ('batch', 'name', 'finding')})
    return operate('static_matrix', g, p)


def resistor():
    return graph(part('R1', 'R', '1k', 'P N', 'V GND'))


class Profiles(TestCase):
    def test_demo_is_isolated_and_revision_locked(self):
        g = demo()
        before = deepcopy(g)
        p = profiles(g)
        self.assertEqual(g, before)
        self.assertEqual(len(p['cases']), 4)
        p['cases'][0]['scenario']['sources'][0]['volts'] = 3.7
        self.assertEqual(p['cases'][1]['scenario']['sources'][0]['volts'], 3.3)
        with self.assertRaisesRegex(ValueError, '教学'):
            profiles(resistor())
        with self.assertRaisesRegex(ValueError, '版本'):
            operate('static_profiles', g, dict(revision='stale', mode='demo'))

    def test_two_axis_cross_product_real_decks(self):
        g = resistor()
        q = request(g, {'V': 3})
        initial = deepcopy((g, q))
        p = sweep(g, q, dict(kind='source', target='V', values=[2, 3, 4]),
                  dict(kind='param', target='R1', param='ohm', values=[1000, 2000]))
        r = simulate(g, p)
        self.assertEqual((g, q), initial)
        self.assertEqual(r['summary']['before']['solved'], 6)
        self.assertEqual([round(row['before']['rails'][0]['mA'], 5) for row in r['cases']], [2, 1, 3, 1.5, 4, 2])
        for row in r['cases']:
            v = row['before']
            self.assertTrue(v['scenario']['sources'][0]['manual'])
            self.assertEqual(v['netlist'], run(g, v['scenario'])['netlist'])

    def test_duplicate_axes_and_oversized_grids_rejected(self):
        g = resistor()
        q = request(g, {'V': 3})
        axis = dict(kind='source', target='V', values=[1, 2, 3, 4, 5])
        for axes in ((axis, axis), (axis, dict(kind='param', target='R1', param='ohm', values=[1, 2, 3, 4])),
                     (dict(axis, values=[1, 1.0]),), (dict(axis, values=[True, 3]),),
                     (dict(axis, values=[1, float('inf')]),), (dict(axis, target='GND'),),
                     (dict(axis, kind='deck'),), (dict(axis, raw='V1 1 0 5'),)):
            with self.subTest(axes=axes), self.assertRaises(ValueError):
                sweep(g, q, *axes)

    def test_gpio_state_switch_does_not_forge_zero_for_floating_voltage(self):
        g = graph(mcu())
        q = request(g)
        pin = plan(g)['gpio_pins'][0]
        p = sweep(g, q, dict(kind='gpio', target=pin['key'], values=['z', 'low', 'high']))
        p['targets'] = [dict(metric='node_V', net=pin['net'], min=0),
                        dict(metric='gpio_mA', pin=pin['key'], max=5)]
        r = simulate(g, p)
        voltages = [x['before']['checks'][0]['value'] for x in r['cases']]
        self.assertIsNone(voltages[0])
        self.assertAlmostEqual(voltages[1], 0)
        self.assertAlmostEqual(voltages[2], 3.3)
        self.assertIsNone(r['cases'][0]['before']['checks'][1]['value'])
        self.assertEqual(r['summary']['before']['targets'][0]['samples'], 2)

    def test_evidence_bound_and_manual_sweep(self):
        g = graph(chip())
        opts = catalog(g['parts'][0])
        q = request(g, edits={'U1': choice(opts[0])})
        p = sweep(g, q, dict(kind='evidence', target='U1', values=[opts[0]['key'], opts[2]['key']]))
        for i, row in enumerate(simulate(g, p)['cases']):
            self.assertEqual(row['before']['loads'][0]['evidence']['key'], opts[i*2]['key'])
        p = sweep(g, q, dict(kind='param', target='U1', param='load_mA', values=[1, 2]))
        self.assertNotIn('current_key', p['cases'][0]['scenario']['edits']['U1'])
        self.assertIn('current_key', q['edits']['U1'])
        with self.assertRaises(ValueError):
            sweep(g, q, dict(kind='evidence', target='U1', values=[opts[0]['key'], 'local-invalid']))

    def test_modes_preserve_other_manual_loads_and_no_online_access(self):
        p = chip()
        other = dict(deepcopy(p), id='U2', ref='U2')
        g = graph(p, other)
        q = request(g, edits={'U2': dict(params=dict(load_mA=7))})
        with mock.patch('designlab.static_loads.research', side_effect=AssertionError('unexpected network')):
            draft = profiles(g, 'modes', scenario=q)
            r = simulate(g, draft)
        self.assertEqual([x['name'] for x in draft['cases']], ['工作', '低功耗'])
        for row, expected in zip(r['cases'], [7.33, 7.0005]):
            self.assertAlmostEqual(row['before']['rails'][0]['mA'], expected)
            self.assertEqual(row['before']['scenario']['edits']['U2'], q['edits']['U2'])
        q['sources'][0]['volts'] = 5
        with self.assertRaisesRegex(ValueError, '典型值'):
            profiles(g, 'modes', scenario=q)

    def test_modes_skip_ambiguous_and_unidentified(self):
        for c in [chip(brand='other'), chip(brand=''), chip('ESP32-WROOM-32D', 'ESPRESSIF')]:
            g = graph(c)
            with self.assertRaisesRegex(ValueError, '典型值'):
                profiles(g, 'modes', scenario=request(g))


class Matrix(TestCase):
    def test_same_change_applied_on_four_copies_and_new_overload_identified(self):
        g = demo()
        p = profiles(g)
        original = deepcopy((g, p))
        baseline = simulate(g, p)
        self.assertEqual(len(baseline['choices']), 1)
        r = simulate(g, p, baseline['choices'][0])
        self.assertEqual((g, p), original)
        self.assertEqual(r['summary']['new_risks'], ['满载'])
        self.assertEqual(r['summary']['lost'], [])
        self.assertEqual(r['summary']['before']['risk'], 4)
        self.assertEqual(r['summary']['after']['risk'], 1)
        self.assertEqual(r['change']['ohm'], 75000)
        for row, current in zip(r['cases'], [2, .25, 8, 14]):
            a, b = row['before'], row['after']
            self.assertEqual(a['roles'][0]['actual'], '放大区')
            self.assertEqual(b['roles'][0]['actual'], '饱和区')
            self.assertAlmostEqual(a['input_mW'], (current + 2.35 + 1) * 5)
            self.assertAlmostEqual(b['input_mW'], (current + 3.43 + 2600/75000 + 1) * 5)
            self.assertAlmostEqual(b['checks'][0]['value'], 3.3 - current / 100)
            self.assertEqual(b['scenario']['edits']['R3']['params']['ohm'], 75000)
            self.assertLess(b['kcl_A'], 1e-9)
        rail = next(s for s in r['summary']['after']['stages'] if s['net'] == '3V3')
        self.assertEqual(rail['margin']['name'], '满载')
        self.assertAlmostEqual(rail['margin']['value'], -.4646666667)

    def test_another_resistor_setting_is_never_overwritten(self):
        g = demo()
        p = profiles(g)
        p['cases'][1]['scenario']['edits']['R3'] = dict(params=dict(ohm=220000))
        r = simulate(g, p, simulate(g, p)['choices'][0])
        self.assertIn('另有改值', r['cases'][1]['trial_blocked'])
        self.assertNotIn('after', r['cases'][1])
        self.assertEqual(r['summary']['after']['blocked'], 1)
        self.assertEqual(r['summary']['lost'], ['待机'])

    def test_fixed_candidate_does_not_adapt_to_second_voltage(self):
        g = zener()
        q = request(g, {'VIN': 6}, {'DZ1': dict(params=dict(vz=5.1, minimum_mA=1))})
        q['purposes'] = {'DZ1': dict(role='regulate')}
        p = sweep(g, q, dict(kind='source', target='VIN', values=[6, 5.7]))
        r = simulate(g, p, simulate(g, p)['choices'][0])
        self.assertEqual(r['change']['ohm'], 510)
        readings = [row['after']['roles'][0] for row in r['cases']]
        self.assertEqual([v['status'] for v in readings], ['consistent', 'mismatch'])
        self.assertLess(readings[1]['values']['IZ_mA'], 1.)

    def test_blocked_point_excluded_and_original_gaps_retained(self):
        g = graph(part('LED1', 'LED', 'LED', 'A K', 'V GND'))
        q = request(g, {'V': 1}) | dict(led_limit_mA=5)
        p = sweep(g, q, dict(kind='source', target='V', values=[1., 5.]))
        p['targets'] = [dict(metric='rail_mA', net='V', max=5.)]
        b = simulate(g, p)
        self.assertEqual(b['summary']['before']['solved'], 1)
        self.assertEqual(b['summary']['before']['stages'][0]['samples'], 1)
        self.assertIsNone(b['cases'][1]['before']['checks'][0]['value'])
        self.assertEqual(b['cases'][1]['before']['netlist'], '')
        self.assertIn('限流', b['cases'][1]['before']['blocked'])
        r = simulate(g, p, b['choices'][0])
        self.assertEqual(r['summary']['after']['solved'], 2)
        self.assertLessEqual(r['cases'][1]['after']['checks'][0]['value'], 5)
        self.assertNotIn(r['change'].get('net', '') + '_trial', g['nets'])

    def test_different_roots_not_combined_and_reverse_margin_missing(self):
        g = graph(part('R1', 'R', '1k', 'P N', 'H L'), part('R2', 'R', '1k', 'P N', 'H GND'))
        q1 = request(g, {'H': 5, 'L': 3})
        q1['sources'][1]['limit_mA'] = 5
        q2 = request(g, {'H': 5})
        p = matrix(g, q1, q2, targets=[dict(metric='margin_mA', net='L', min=0)])
        r = simulate(g, p)
        self.assertEqual(len(r['summary']['before']['inputs']), 2)
        self.assertEqual(r['summary']['before']['targets'][0]['samples'], 0)
        rail = next(s for s in r['summary']['before']['stages'] if s['net'] == 'L')
        self.assertAlmostEqual(rail['low']['value'], -2)
        self.assertIsNone(rail['margin'])
        self.assertEqual(rail['reverse'], ['case0'])

    def test_target_bounds_and_unknown_branch_current(self):
        g = demo()
        p = profiles(g)
        p['targets'] = [dict(metric='part_mW', id='R1', max=1), dict(metric='branch_mA', id='Q1', max=3),
                        dict(metric='load_V', id='U2', min=3.2), dict(metric='input_mW', max=60),
                        dict(metric='branch_mA', id='R1', min=.25, max=14)]
        r = simulate(g, p)
        checks = r['cases'][-1]['before']['checks']
        self.assertEqual([x['status'] for x in checks], ['outside', 'unknown', 'outside', 'outside', 'inside'])
        self.assertAlmostEqual(checks[0]['value'], 1.96)
        self.assertEqual(r['summary']['before']['targets'][2]['outside'], ['满载'])
        self.assertEqual(r['summary']['before']['targets'][1]['samples'], 0)

    def test_target_only_regression_shown(self):
        g = demo()
        p = profiles(g)
        p['targets'] = [dict(metric='rail_mA', net='3V3', max=11)]
        r = simulate(g, p, simulate(g, p)['choices'][0])
        self.assertIn('正常工作', r['summary']['new_risks'])
        self.assertEqual(r['cases'][2]['changes']['new_limits'], [0])

    def test_batches_and_trial_keys_cannot_be_reused_with_changed_inputs(self):
        g = demo()
        p = profiles(g)
        selected = simulate(g, p)['choices'][0]
        for bad in [dict(selected, finding='bad'), dict(selected, name='bad'), dict(selected, batch='bad')]:
            with self.assertRaises(ValueError):
                simulate(g, p, bad)
        with self.assertRaises(ValueError):
            simulate(g, dict(p, trial=selected))
        p['targets'][0]['min'] = 3
        with self.assertRaisesRegex(ValueError, '工况'):
            simulate(g, p, selected)
        p['cases'][0]['scenario']['revision'] = 'old'
        with self.assertRaisesRegex(ValueError, '版本'):
            simulate(g, p)

    def test_bad_names_limits_and_cases_rejected(self):
        g = demo()
        p = profiles(g)
        for cases in [[], p['cases'][:1], p['cases']*5, [p['cases'][0]]*2,
                      [p['cases'][0], dict(p['cases'][1], name=' ')]]:
            with self.assertRaises(ValueError):
                simulate(g, dict(p, cases=cases))
        for t in [dict(metric='not_a_metric', min=1), dict(metric='input_mW', min=3, max=2),
                  dict(metric='node_V', net='missing', min=1), dict(metric='input_mW', min=True),
                  dict(metric='input_mW', min=float('nan')), dict(metric='node_V', net='3V3'),
                  dict(metric='branch_mA', id='R1', net='3V3', max=0)]:
            with self.assertRaises(ValueError):
                simulate(g, dict(p, targets=[t]))

    def test_mcp_compact_preview_has_no_deck_and_preserves_full_record(self):
        from lab_control import solve
        from rc_mcp import TOOLS
        g = demo()
        def call(name, request):
            self.assertIn(name, TOOLS['design'][1]['action']['enum'])
            return solve(dict(graph=g, action='design', args=dict(action=name, scenario=json.dumps(request))))
        profiles_result = call('static_profiles', dict(mode='demo', revision=plan(g)['revision']))
        r = call('static_matrix', profiles_result['static_result'])
        self.assertEqual(r['metrics']['before']['solved'], 4)
        self.assertNotIn('netlist', json.dumps(r['task']))
        self.assertIn('.op', r['static_result']['cases'][0]['before']['netlist'])
        self.assertTrue(r['task']['choices'])

    def test_drawing_geometry_shared_for_resizes_and_absent_when_rewired(self):
        g = demo()
        p = dict(profiles(g), drawings=True)
        r = simulate(g, p, simulate(g, p)['choices'][0])
        self.assertEqual(len(r['geometry']['parts']), len(g['parts']))
        for x in r['geometry']['parts']:
            self.assertNotIn('dc', x)
        self.assertEqual(r['cases'][0]['before']['annotations']['Q1']['state'], 'active')
        self.assertEqual(r['cases'][0]['after']['annotations']['Q1']['state'], 'sat')
        g = graph(part('LED1', 'LED', 'LED', 'A K', 'V GND'))
        q = request(g, {'V': 5}) | dict(led_limit_mA=5)
        p = dict(matrix(g, q, request(g, {'V': 1})), drawings=True)
        r = simulate(g, p, simulate(g, p)['choices'][0])
        self.assertNotIn('annotations', r['cases'][1]['after'])

    def test_regulator_target_sweep_changes_the_boundary_and_no_double_setting(self):
        g = demo()
        q = profiles(g)['cases'][0]['scenario']
        target = dict(kind='param', target='U1', param='target', values=[3, 3.5])
        p = sweep(g, q, target)
        r = simulate(g, p)
        self.assertEqual([c['before']['volts']['3V3'] for c in r['cases']], [3, 3.5])
        with self.assertRaisesRegex(ValueError, '另一轴'):
            sweep(g, q, target, dict(kind='source', target='3V3', values=[3.3, 3.6]))

    def test_portable_html_escapes_project_text_and_rejects_wrong_records(self):
        from tools.static_matrix_report import entry, html
        g = demo()
        p = dict(profiles(g), drawings=True)
        p['cases'][0]['name'] = '</script><script>alert(1)</script>'
        r = simulate(g, p)
        text = html([entry(r, '</script><script>alert(1)</script>')])
        self.assertNotIn('<script>alert(1)', text)
        self.assertIn('Content-Security-Policy', text)
        self.assertIn('RCMatrix.archive', text)
        self.assertIn('RCOverlay.mount', text)
        self.assertNotIn('<script src=', text)
        with self.assertRaises(ValueError):
            entry({}, 'bad')
        with self.assertRaises(ValueError):
            html([])

    def test_one_unknown_voltage_does_not_shift_the_minimum_to_zero(self):
        g = graph(part('R1', 'R', '1k', 'P N', 'V GND'), part('R2', 'R', '2k', 'P N', 'B GND'))
        p = matrix(g, request(g, {'V': 3}), request(g, {'B': 2}),
                   targets=[dict(metric='node_V', net='V', min=1.)])
        r = simulate(g, p)
        self.assertEqual(r['summary']['before']['targets'][0]['low']['value'], 3.)
        self.assertEqual(r['summary']['before']['unknown'], 1)
        self.assertEqual(r['cases'][1]['before']['checks'][0]['status'], 'unknown')
