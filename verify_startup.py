"""Power sequencing tests use deliberately specified fixture parameters."""
from copy import deepcopy
import math
import unittest

from designlab.static_coverage import demo
from designlab.static_plan import plan
from designlab.experiments import run as experiment
from verify_scenario_timeline import scene


def fixture(g=None):
    g = g or demo()
    s = scene(g)
    s.update(stop_s=.006, step_s=2e-6, sources=[dict(net='5V', volts=5, battery_ohm=.2,
             wire_ohm=.1, rise_s=2e-5)], loads=[dict(net='3V3', current_A=.02, floor_V=.3, slew_s=1e-6, pin_F=1e-11)],
             rails=[dict(net='3V3', input='5V', kind='ldo', target_V=3.3, cap_F=47e-6,
                         esr_ohm=.05, esl_H=1e-9, initial_V=0, output_ohm=.12, dropout_V=.2,
                         soft_start_s=.001, disable_s=1e-6, limit_A=.25, iq_A=.0001, en_V=3.3, en_threshold_V=1.2,
                         brownout_V=2.9, reset_delay_s=.0002)])
    s['events'][1].update(time_s=.003, changes=[dict(kind='load', target='3V3', value=.08, unit='A')])
    return s


def second(s):
    s['rails'].append(s['rails'][0] | dict(net='AUX', input='3V3', target_V=1.8, brownout_V=1.55,
                                          en_V=0, cap_F=10e-6, kind='buck', efficiency=.85))
    s['loads'].append(dict(net='AUX', current_A=.03, floor_V=.3, pin_F=1e-11))
    s['events'][1]['changes'].append(dict(kind='enable', target='AUX', value=2., unit='V'))
    return s


class Startup(unittest.TestCase):
    def test_ldo_current_ramp_charge_and_half_step(self):
        g, s = demo(), fixture()
        orig = deepcopy(s)
        result = experiment(g, 'startup', dict(scenario=s))
        self.assertEqual(s, orig)
        self.assertEqual(result['kind'], 'startup')
        self.assertAlmostEqual(result['rail_rise_time']['3V3'], .0008, delta=12e-6)
        self.assertGreater(result['peak_input_current'], .16)
        self.assertLessEqual(result['peak_input_current'], .25011)
        self.assertAlmostEqual(result['inrush_charge'], .9*3.3*47e-6+.02*.00085, delta=5e-6)
        w = result['brownout_window']['3V3']
        self.assertEqual(len(w), 1)
        self.assertAlmostEqual(w[0]['end_s']+.0002, result['reset_time']['3V3'])
        self.assertTrue(0 < result['settling_time']['3V3'] < .002)
        half = experiment(g, 'startup', dict(scenario=s | dict(step_s=1e-6)))
        self.assertAlmostEqual(half['peak_input_current'], result['peak_input_current'], delta=.001)
        self.assertAlmostEqual(half['rail_rise_time']['3V3'], result['rail_rise_time']['3V3'], delta=2e-6)

    def test_no_silent_idealizations_or_two_drivers(self):
        from designlab.startup import build_case
        for group, field in [('sources', 'wire_ohm'), ('sources', 'battery_ohm'), ('loads', 'current_A'), ('loads','slew_s'), ('loads','pin_F'),
                             *[('rails', k) for k in ('esr_ohm','esl_H','soft_start_s','limit_A','en_V',
                                                       'en_threshold_V','initial_V','brownout_V')]]:
            s = fixture()
            del s[group][0][field]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                build_case(demo(), s)
        s = fixture()
        s['sources'].append(s['sources'][0] | dict(net='3V3', volts=3.3))
        with self.assertRaises(ValueError):
            build_case(demo(), s)
        s = fixture()
        s['rails'][0]['input'] = '3V3'
        with self.assertRaises(ValueError):
            build_case(demo(), s)

    def test_sequencing_buck_reflects_input_and_missing_efficiency_blocks(self):
        from designlab.startup import run
        s = second(fixture())
        r = run(demo(), s | dict(required_order=['AUX', '3V3']))
        self.assertEqual(r['enable_order'], ['3V3', 'AUX'])
        self.assertEqual(r['status'], 'blocked')
        self.assertTrue(r['order_errors'])
        self.assertAlmostEqual(r['final_input_current_A'], .08+.03*1.8/(3.3*.85)+.0002, delta=.0006)
        del s['rails'][1]['efficiency']
        with self.assertRaisesRegex(ValueError, 'efficiency'):
            run(demo(), s)

    def test_overload_brownout_and_unreleased_reset(self):
        from designlab.startup import run
        s = fixture()
        s['events'][1]['changes'][0]['value'] = .4
        r = run(demo(), s)
        self.assertEqual(r['status'], 'blocked')
        self.assertEqual(len(r['brownout_window']['3V3']), 2)
        self.assertTrue(r['reset_windows']['3V3'][-1]['open'])
        self.assertIsNone(r['settling_time']['3V3'])
        self.assertLessEqual(r['peak_input_current'], .25011)
        self.assertAlmostEqual(r['cases'][0]['metrics']['3V3_V']['last'], .25*.3/.4, delta=.0001)
        half = run(demo(), s | dict(step_s=1e-6))
        self.assertAlmostEqual(half['brownout_window']['3V3'][1]['start_s'],
                               r['brownout_window']['3V3'][1]['start_s'], delta=2e-6)
        s['rails'][0]['en_V'] = .8
        r = run(demo(), s)
        self.assertIsNone(r['reset_time']['3V3'])
        self.assertIsNone(r['rail_rise_time']['3V3'])
        self.assertIsNone(r['inrush_charge'])

    def test_short_enable_pulse_is_not_a_complete_start(self):
        from designlab.startup import run
        s = fixture()
        s['events'][1].update(time_s=.0003, changes=[dict(kind='enable', target='3V3', value=0, unit='V')])
        r = run(demo(), s)
        self.assertEqual(r['status'], 'blocked')
        self.assertLess(r['cases'][0]['metrics']['3V3_V']['peak'], 1.1)
        self.assertIsNone(r['reset_time']['3V3'])

    def test_scope_holdout_requires_complete_independent_channels(self):
        from designlab.startup import run, compare_holdout
        r = run(demo(), fixture())
        data = b'time_s,VIN_V,3V3_V,3V3_RESET_V\n0.00025,4.95,0.81,0\n0.0015,4.99,3.29,3.3\n0.005,4.97,3.28,3.3\n'
        meta = dict(source='independent fixture', conditions='software test only', capture_id='B',
                    revision=r['revision'], scenario_revision=r['scenario_revision'], kind='synthetic',
                    reset_threshold_V=1.65, offset_s=0)
        check = compare_holdout(r, data, meta, training_ids=['A'])
        self.assertEqual(check['metrics']['3V3_RESET_logic']['max_error'], 0)
        self.assertLess(check['metrics']['3V3_V']['rmse'], .03)
        self.assertFalse(check['physical'])
        for bad in [meta | dict(capture_id='A'), meta | dict(revision='bad'), meta | dict(offset_s=.01)]:
            with self.assertRaises(ValueError):
                compare_holdout(r, data, bad, training_ids=['A'])
        with self.assertRaises(ValueError):
            compare_holdout(r, data.replace(b'VIN_V', b'Vother'), meta)

    def test_esl_and_fast_current_step_do_not_mask_a_real_dip(self):
        from designlab.startup import run
        s = fixture()
        s['loads'][0]['slew_s'] = 2e-9
        s['events'][1]['changes'][0]['value'] = .4
        r = run(demo(), s)
        self.assertTrue(r['reset_windows']['3V3'][-1]['open'])
        self.assertLess(r['cases'][0]['metrics']['3V3_V']['last'], .2)

    def test_rc_corners_and_static_initialization_are_versioned(self):
        from designlab.startup import run, corners
        s = fixture()
        s['rails'][0].update(kind='rc', output_ohm=10., target_V=5., soft_start_s=1e-8,
                             limit_A=1, dropout_V=0, iq_A=0, esl_H=0)
        s['events'] = s['events'][:1]
        s['loads'][0]['current_A'] = 0
        result = run(demo(), s)
        self.assertAlmostEqual(result['rail_rise_time']['3V3'], math.log(9)*10.35*47e-6, delta=8e-6)
        s['rails'][0]['initial_V'] = .2
        bounds = dict(min_initial_V={'3V3': 0}, max_load_A={'3V3': .003}, max_cap_F={'3V3': 60e-6})
        variants = corners(demo(), s, bounds)
        self.assertEqual(set(variants), set(bounds))
        self.assertGreater(variants['max_cap_F']['rail_rise_time']['3V3'], .0012)
        self.assertEqual(len({r['scenario_revision'] for r in variants.values()}), 3)
        p = plan(demo())
        s['static_scenario'] = dict(revision=p['revision'], ground='GND', sources=p['sources'], edits={})
        s['rails'][0]['initial_V'] = 'static'
        r = run(demo(), s)
        self.assertAlmostEqual(r['initial_V']['3V3'], 3.3)
        self.assertTrue(r['static_point']['missing'])
        s['static_scenario']['revision'] = 'stale'
        with self.assertRaises(ValueError):
            run(demo(), s)


if __name__ == '__main__':
    unittest.main()
