"""Analytic and first-law checks. All parameters are invented fixtures."""
import math
import unittest

from designlab.experiments import run
from designlab.static_coverage import demo
from verify_scenario_timeline import scene


def thermal_model():
    return dict(Rtheta_JA=40, Rtheta_JC=5, Ctheta=.5, copper_mm2=100, pcb_factor=1.,
                limit_C=65, package='test', source='calculated fixture', conditions='100 mm² test copper')


class Thermal(unittest.TestCase):
    def test_step_and_limit_are_continuous_not_nearest_samples(self):
        from designlab.thermal import solve, steady_state
        r = solve([[0, 2], [20, 2]], thermal_model(), 25.)
        self.assertAlmostEqual(r['Tj_peak'], 25+80*(1-math.exp(-1)))
        self.assertAlmostEqual(r['Tcase_peak'], 25+70*(1-math.exp(-1)))
        self.assertAlmostEqual(steady_state(2, 40, 25), 105)
        self.assertAlmostEqual(r['steady_state_C'], 105)
        self.assertAlmostEqual(r['thermal_margin_C'], 65-r['Tj_peak'])
        self.assertAlmostEqual(r['time_to_limit'], 20*math.log(2))
        self.assertAlmostEqual(r['energy']['input_J'], 40)
        self.assertAlmostEqual(r['energy']['stored_J'], .5*80*(1-math.exp(-1)))
        self.assertAlmostEqual(r['energy']['residual_J'], 0, places=10)

    def test_pulse_cooling_and_two_node_energy_and_late_case_peak(self):
        from designlab.thermal import solve
        trace = [[0, 4], [2, 0], [200, 0]]
        one = solve(trace, thermal_model(), 25)
        self.assertAlmostEqual(one['Tj_peak'], 25+160*(1-math.exp(-.1)))
        self.assertIsNone(one['time_to_limit'])
        two = solve(trace, thermal_model() | dict(Ccase=1.), 25)
        self.assertGreater(two['Tcase_peak_s'], 2)
        self.assertLess(two['Tcase_peak'], two['Tj_peak'])
        self.assertAlmostEqual(two['energy']['input_J'], 8)
        self.assertAlmostEqual(two['energy']['residual_J'], 0, places=9)
        self.assertGreater(two['energy']['ambient_J'], 7)

    def test_mode_power_and_efficiency_are_explicit(self):
        from designlab.static_power import dissipation
        for kind, spec, expected in [
            ('ldo', dict(vin_V=5, vout_V=3, current_A=.2, iq_A=.001), .405),
            ('buck', dict(vout_V=4, current_A=.2, efficiency=.8), .2),
            ('mos', dict(current_A=2, on_ohm=.1, duty=.5, switching_W=.01), .21),
            ('resistor', dict(current_A=.1, ohm=10), .1),
            ('chip', dict(voltage_V=3.3, current_A=.03), .099),
            ('led', dict(forward_V=2, current_A=.02, optical_W=.01), .03)]:
            self.assertAlmostEqual(dissipation(kind, spec), expected)
        with self.assertRaises(ValueError):
            dissipation('buck', dict(vout_V=4, current_A=.2))

    def test_thermal_timeline_periodic_worst_and_holdout(self):
        from designlab.thermal import compare_holdout
        g = demo()
        s = scene(g)
        s.update(stop_s=40, thermal=dict(model=thermal_model(), ambient_C=25, ref='U1', cycles=4,
                                          worst_ambient_C=55, power_W=2))
        s['events'][1].update(time_s=5, changes=[dict(kind='power', target='U1', value=0, unit='W')])
        r = run(g, 'thermal', dict(scenario=s))
        self.assertAlmostEqual(r['energy']['input_J'], 40)
        self.assertAlmostEqual(r['worst']['Tj_peak']-r['Tj_peak'], 30)
        self.assertTrue(r['worst']['limit_reached'])
        self.assertEqual(len(r['model_evidence']['sha256']), 64)
        meta = dict(kind='synthetic', source='thermal fixture', conditions='test only', offset_s=0,
                    capture_id='B', revision=r['revision'], scenario_revision=r['scenario_revision'])
        h = compare_holdout(r, b'time_s,Tcase_C\n0,25\n5,40.5\n', meta, ['A'])
        self.assertLess(h['metrics']['Tcase_C']['max_error'], .02)
        self.assertFalse(h['physical'])

    def test_missing_thermal_path_and_invalid_time_stop(self):
        from designlab.thermal import solve
        for k in ('Rtheta_JA','Rtheta_JC','Ctheta','source','package','copper_mm2','pcb_factor','limit_C'):
            model = thermal_model()
            del model[k]
            with self.subTest(k=k), self.assertRaises(ValueError):
                solve([[0,1],[1,1]], model, 25)
        for trace in ([[0,1],[0,2]], [[0,-.1],[1,1]], [[0,1],[1,float('inf')]]):
            with self.assertRaises(ValueError):
                solve(trace, thermal_model(), 25)
        with self.assertRaises(ValueError):
            solve([[0,1],[1,1]], thermal_model() | dict(Rtheta_JC=42), 25)

    def test_dc_element_is_recomputed_and_unused_electrical_events_rejected(self):
        from verify_static_coverage import sample
        g, dc = sample()
        dc['sources'].append(dict(net='EN', volts=0, role='signal'))
        s = scene(g)
        s.update(stop_s=10, thermal=dict(model=thermal_model(), ambient_C=25, ref='R1', static_id='R1'),
                 static_scenario=dc)
        with self.assertRaises(ValueError):
            run(g, 'thermal', dict(scenario=s))
        s['events'] = s['events'][:1]
        r = run(g, 'thermal', dict(scenario=s))
        self.assertAlmostEqual(r['steady_state_C'], 25.1)
        self.assertAlmostEqual(r['energy']['input_J'], .025)
        s['thermal'].update(ref='U1', static_id='U1')
        with self.assertRaises(ValueError):
            run(g, 'thermal', dict(scenario=s))


if __name__ == '__main__':
    unittest.main()
