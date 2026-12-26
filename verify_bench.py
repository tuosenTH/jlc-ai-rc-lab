"""Independent checks of the four acceptance points and live experiment controls."""
import math
import random
import unittest

from designlab.bench import settings
from designlab.live import Worker
from designlab.bench_service import BenchSessions


class LiveNumerics(unittest.TestCase):
    def start(self, cfg):
        # The native library fixes callback availability at its first initialization.
        # As in the service, never reuse another test's interpreter.
        worker = Worker('bench', None, module='designlab.bench')
        self.addCleanup(worker.close)

        def advance(until_ns, events=None, change=None):
            data = worker.advance(dict(settings=cfg, serial=worker.serial, until_ns=until_ns,
                                       events=events, change=change))
            self.assertEqual(data['samples'], data['callbacks'])
            return data
        return advance

    def test_limits_and_step_refinement(self):
        for dt in (1000, 500):
            with self.subTest(max_step_ns=dt):
                job = self.start({'step_ns': dt})
                data = job(3000000, [{'at_ns': 1000000, 'change': {'r_ohm': 2000}}])
                event, = data['events']
                self.assertEqual(event['old']['r_ohm'], 1000)
                self.assertEqual(event['new']['r_ohm'], 2000)
                left, right = event['before'], event['after']
                self.assertEqual(left[0], .001)
                self.assertEqual(left[2], right[2])
                self.assertAlmostEqual(left[2], 1-math.exp(-1), delta=.001)
                self.assertAlmostEqual(left[3], math.exp(-1)/1000, delta=1e-6)
                self.assertAlmostEqual(right[3], math.exp(-1)/2000, delta=1e-6)
                self.assertAlmostEqual(data['rows'][-1][2], 1-math.exp(-2), delta=.001)
                for t, vin, vout, amps, vr in data['rows']:
                    expected = 1-math.exp(-min(t, .001)/.001-max(0, t-.001)/.002)
                    self.assertAlmostEqual(vout, expected, delta=.001)
                    self.assertAlmostEqual(vin-vout, vr, delta=1e-10)
                    if abs(t-.001)>1e-12:
                        self.assertAlmostEqual(amps, vr/(1000 if t<.001 else 2000), delta=1e-10)
                swapped = self.start({'r_ohm': 2000, 'step_ns': dt})(1000000)
                self.assertNotEqual(data['revision'], swapped['revision'])
                self.assertIn('R1 src out 2000', swapped['netlist'])
                self.assertAlmostEqual(swapped['rows'][-1][2], 1-math.exp(-.5), delta=.001)

    def test_rl_current_and_resistor_voltage(self):
        job = self.start({'kind': 'RL', 'l_H': 1})
        data = job(3000000, [{'at_ns': 1000000, 'change': {'r_ohm': 2000}}])
        left, right = (data['events'][0][key] for key in ('before', 'after'))
        self.assertEqual(left[3], right[3])
        self.assertAlmostEqual(left[3], (1-math.exp(-1))/1000, delta=1e-6)
        self.assertAlmostEqual(right[2], 1-2000*left[3], delta=1e-8)
        self.assertAlmostEqual(data['rows'][-1][3], .0005+(left[3]-.0005)*math.exp(-4), delta=1e-6)

    def test_many_live_stops_replay(self):
        job = self.start({})
        rows, events = [], []
        for k in range(1, 101):
            change = {'r_ohm': 1000+k*10} if k%2 else {'enabled': k%4 == 0}
            result = job(k*25000, change=change)
            self.assertLess(len(result['rows']), 100)
            rows.extend(result['rows'])
            events.extend(result['events'])
        self.assertEqual(len(events), 100)
        self.assertEqual(events[1]['at_ns'], 25000)
        self.assertEqual(events[1]['after'][1], 0)
        self.assertTrue(all(a[0]<=b[0] for a,b in zip(rows, rows[1:])))
        replay = self.start({})(2500000, [{'at_ns': e['at_ns'], 'change': e['change']} for e in events])
        self.assertAlmostEqual(rows[-1][2], replay['rows'][-1][2], delta=.001)

    def test_sine_phase_and_reset(self):
        job = self.start({'source': 'sine'})
        job(250000)
        first = job(375000, change={'freq_Hz': 2000})
        event, = first['events']
        self.assertAlmostEqual(event['before'][1], 1, delta=1e-8)
        self.assertAlmostEqual(event['after'][1], 1, delta=1e-8)
        self.assertAlmostEqual(first['rows'][-1][1], 0, delta=1e-7)
        second = job(625000, change={'freq_Hz': 1000, 'phase': 'reset'})
        self.assertAlmostEqual(second['events'][0]['after'][1], 0, delta=1e-8)
        self.assertAlmostEqual(second['rows'][-1][1], 1, delta=1e-7)

    def test_short_pulse(self):
        data = self.start({'source': 'pulse', 'pulse_us': 1})(3000000)
        self.assertAlmostEqual(max(row[1] for row in data['rows']), 1, delta=1e-8)
        self.assertLess(max(row[2] for row in data['rows']), .01)

    def test_repeated_switches_against_piecewise_equations(self):
        for kind, size in [('RC', 1e-7), ('RC', 1e-6), ('RC', 1e-5), ('RL', .1), ('RL', 1), ('RL', 10)]:
            with self.subTest(kind=kind, storage=size):
                rng = random.Random(37)
                events, t_ns = [], 0
                for n in range(96):
                    t_ns += rng.randrange(8000, 80000)
                    change = {'r_ohm': rng.choice([100,470,820,1000,2200,4700,10000])}
                    if n%5==0:
                        change['enabled'] = n%10==5
                    if n%3==0:
                        change['input_V'] = rng.choice([.25,1,1.5,-1,-.75,3.3])
                    events.append(dict(at_ns=t_ns, change=change))
                cfg = {'kind':kind, ('c_F' if kind=='RC' else 'l_H'):size}
                data = self.start(cfg)(5000000, events)
                p = data['settings'].copy()
                state = previous = 0.
                seen = 0
                for index, (t, vin, vout, amps, drop) in enumerate(data['rows']):
                    if index and t==previous:
                        self.assertAlmostEqual(t, events[seen]['at_ns']/1e9, delta=1e-13)
                        p.update(events[seen]['change'])
                        seen += 1
                    r = p['r_ohm']
                    x = p['input_V'] if p['enabled'] else 0
                    self.assertAlmostEqual(vin, x, delta=1e-10)
                    if kind=='RC':
                        state = x+(state-x)*math.exp(-(t-previous)/(r*size))
                        expected_v, expected_i = state, (x-state)/r
                    else:
                        state = x/r+(state-x/r)*math.exp(-(t-previous)/(size/r))
                        expected_v, expected_i = x-r*state, state
                    self.assertAlmostEqual(vout, expected_v, delta=.001)
                    self.assertAlmostEqual(amps, expected_i, delta=1e-6)
                    previous = t
                self.assertEqual(seen,len(events))

    def test_block_unsafe_parameters_and_invalid_time(self):
        for bad in ({'kind':'foo'}, {'r_ohm':0}, {'c_F':False}, {'l_H':float('inf')},
                    {'input_V':'1\n.end'}, {'step_ns':1}, {'netlist':[]}, {'source':'ac'}):
            with self.assertRaises(ValueError):
                settings(bad)
        for t, ev in [(1e100, []), (-1, []), (50000,[{'at_ns':60000,'change':{'r_ohm':1200}}]),
                      (50000,[{'at_ns':30000,'change':{'c_F':1}}]),
                      (50000,[{'at_ns':30000,'change':{'freq_Hz':50}}])]:
            with self.assertRaises(ValueError):
                self.start({})(t, ev)


class Isolation(unittest.TestCase):
    def test_concurrent_workers_and_stale_versions(self):
        pool = BenchSessions()
        self.addCleanup(pool.close)
        a = pool.apply({'until_ns':1000000, 'settings':{}})
        b = pool.apply({'until_ns':1000000, 'settings':{'r_ohm':2000}})
        self.assertGreater(a['rows'][-1][2], b['rows'][-1][2])
        request = {key:a[key] for key in ('serial', 'session', 'revision')}
        with self.assertRaises(ValueError):
            pool.apply(dict(request, serial=0, until_ns=2000000))
        with self.assertRaises(ValueError):
            pool.apply(dict(request, revision=b['revision'], until_ns=2000000))
        resumed = pool.apply(dict(request, until_ns=3000000, change={'r_ohm':2000}))
        self.assertAlmostEqual(resumed['rows'][-1][2], 1-math.exp(-2), delta=.001)
        self.assertTrue(pool.apply(dict(request, stop=True))['done'])
        self.assertEqual(len(pool.workers), 1)


if __name__ == '__main__':
    unittest.main()
