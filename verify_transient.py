"""Independent RC and piecewise-linear checks for the transient engine."""
import math
import unittest

from designlab import continuous
from designlab.experiments import run
from designlab.static_coverage import demo
from verify_scenario_timeline import scene


class Transient(unittest.TestCase):
    def test_linear_crossings_plateau_and_reversal(self):
        from designlab.transient import crossings
        rows = [[0, 0], [1, 2], [2, 2], [4, 0], [6, 4]]
        self.assertEqual([x['time_s'] for x in crossings(rows, 1, 1, 'both')], [.5, 3, 4.5])
        self.assertEqual(len(crossings(rows, 1, 2, 'rising')), 2)
        self.assertEqual(crossings(rows, 1, 9, 'falling'), [])
        with self.assertRaises(ValueError):
            crossings(rows[::-1], 1, 1, 'rising')

    def test_signed_integrals_and_settling_with_late_dip(self):
        from designlab.transient import metrics
        rows = [[0, 0, 1], [1, 1, 1], [2, 1.2, 1], [3, .8, 1], [4, 1, 1], [5, 1, 1]]
        m = metrics(rows, ['rail_V', 'load_A'], {'rail_V': {'target': 1, 'tolerance': .1},
                                                'load_A': {'voltage': 'rail_V'}})
        self.assertAlmostEqual(m['rail_V']['overshoot'], .2)
        self.assertAlmostEqual(m['rail_V']['settling_time_s'], 3.5)
        self.assertAlmostEqual(m['rail_V']['rise_time_s'], .8)
        self.assertAlmostEqual(m['load_A']['charge_C'], 5)
        self.assertAlmostEqual(m['load_A']['energy_J'], 4.5)
        self.assertIsNone(metrics(rows[:-2], ['v', 'i'], {'v': {'target': 1, 'tolerance': .1}})['v']['settling_time_s'])

    def test_pwl_rc_converges_under_step_halving(self):
        from designlab.transient import solve
        results = []
        for step in [1e-5, 5e-6]:
            case = solve(['R1 src out 1k', 'C1 out 0 1u'], .012, step,
                         {'out': 'out_V', 'vin#branch': 'source_A'},
                         events={'Vin': dict(node='src', points=[[0, 0], [1e-4, 0], [.00010001, 1],
                                                                [.006, 1], [.00600001, 0]])},
                         limits={'out_V': {'target': 1}})
            m = case['metrics']['out_V']
            self.assertAlmostEqual(case['waveform']['rows'][-1][0], .012)
            self.assertAlmostEqual(m['rise_time_s'], .001 * math.log(9), delta=1e-6)
            self.assertAlmostEqual(m['fall_time_s'], .001 * math.log(9), delta=1e-6)
            results.append(m['rise_time_s'])
        self.assertLess(abs(results[1] - results[0]), 3e-7)

    def test_degenerate_window_and_nonfinite_truncated_data_rejected(self):
        from designlab.transient import solve, check_rows
        for stop, step in [(1, 0), (1, 2), (1, 1e-12), (float('inf'), .1)]:
            with self.assertRaises(ValueError):
                solve(['V1 out 0 1'], stop, step, {'out': 'out_V'})
        for rows in [[[0, 0], [.999, 1]], [[0, 0], [1, float('nan')]], [[0, 0], [0, 1], [1, 1]]]:
            with self.assertRaises(ValueError):
                check_rows(rows, 1)

    def test_breakpoint_and_replay_share_signed_metrics(self):
        data = continuous.continuity({})
        self.assertEqual(data['status'], 'pass')
        for case in data['cases']:
            self.assertIn('signal_metrics', case)
            self.assertAlmostEqual(case['signal_metrics']['current_A']['charge_C'], 8.555e-8, delta=2e-9)

    def test_registered_rc_uses_declared_initial_state_and_timeline(self):
        g = demo()
        sc = scene(g)
        sc.update(stop_s=.003, step_s=2e-6, rc=dict(r_ohm=1000, c_F=1e-6, initial_V=1))
        sc['loads'][0]['current_A'] = 0
        sc['events'][1]['changes'] = [dict(kind='source', target='5V', value=0, unit='V')]
        res = run(g, 'transient', {'scenario': sc})
        last = res['cases'][0]['waveform']['rows'][-1][2]
        self.assertAlmostEqual(last, (5-4/math.e)*math.exp(-2), delta=.0001)
        self.assertEqual(res['kind'], 'transient')


if __name__ == '__main__':
    unittest.main()
