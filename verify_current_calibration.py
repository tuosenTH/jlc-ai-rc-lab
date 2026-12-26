"""Independent generated records only. Never describe these as bench measurements."""
import base64
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from designlab.experiments import run
from designlab.static_coverage import demo
from verify_scenario_timeline import scene


STATES = ['startup','idle','active','usb','sleep']


def fixture():
    events = [dict(time_s=.002*i, state=s, source='fixture') for i,s in enumerate(STATES)]
    sim = [dict(time_s=i*.001, current_A=x, state=STATES[i//2]) for i,x in enumerate(
           [.1,.11,.02,.02,.06,.07,.12,.14,.005,.005])]
    meta = dict(sample_rate_Hz=1000, range_A=.5, temperature_C=25, supply_V=5, probe='CH1',
                bandwidth_Hz=10000, probe_gain=1, zero_A=.001, noise_A=.0002, gain_uncertainty=.01,
                capture_id='A', condition='fixed states', source='generated separately', conditions='software only',
                channel='I', kind='synthetic', response='flat')
    return events, sim, meta


def record(values, start=0., scale=1., column='current_A'):
    lines = [f'time_s,channel,{column},state']
    for i, x in enumerate(values):
        lines.append(f'{start+i*.001:.9f},I,{x*scale:.12g},{STATES[i//2]}')
    return ('\n'.join(lines)+'\n').encode()


def data():
    events, sim, meta = fixture()
    values = [s['current_A']*1.1+.003 for s in sim]
    a = record(values, .1)
    b = record([v+(-1 if i%2 else 1)*.0005 for i,v in enumerate(values)], .2)
    return events, sim, meta, a, b


class Current(unittest.TestCase):
    def test_two_independent_records_holdout_only_error(self):
        from designlab.current_calibration import read_csv, align, compare
        events, sim, meta, a, b = data()
        first = align(read_csv(a, meta), events)
        second = align(read_csv(b, meta | dict(capture_id='B')), events)
        r = compare(sim, first, second)
        self.assertAlmostEqual(first['offset_s'], -.1)
        self.assertAlmostEqual(second['offset_s'], -.2)
        self.assertAlmostEqual(r['fit']['gain'], 1.1)
        self.assertAlmostEqual(r['fit']['offset_A'], .002)
        self.assertAlmostEqual(r['rmse_A'], .0005, places=10)
        self.assertAlmostEqual(r['max_error_A'], .0005, places=10)
        self.assertGreater(r['raw_rmse_A'], r['rmse_A'])
        self.assertAlmostEqual(r['state_current_A']['idle'], .024)
        self.assertAlmostEqual(r['peak_A'], .1555)
        self.assertEqual(r['coverage']['samples'], 10)
        self.assertEqual(r['coverage']['states'], STATES)
        self.assertFalse(r['physical'])
        self.assertGreater(r['uncertainty_A'], .0002)
        self.assertEqual(r['holdout']['capture_id'], 'B')
        json.dumps(r,allow_nan=False)

    def test_refuse_reformatted_or_shifted_record_and_reused_id(self):
        from designlab.current_calibration import read_csv, align, compare
        e, sim, m, a, b = data()
        first = align(read_csv(a,m),e)
        shifted = record([v['current_A']*1.1+.003 for v in sim], 2)
        for other, name in [(a,'B'),(shifted,'C'),(b,'A')]:
            with self.assertRaises(ValueError):
                compare(sim, first, align(read_csv(other, m | dict(capture_id=name)), e))
        self.assertEqual(compare(sim, first)['status'], 'insufficient')

    def test_shunt_voltage_drop_zero_gain_range_and_uncertainty(self):
        from designlab.current_calibration import read_csv
        _, _, m = fixture()
        for k in ('zero_A','noise_A'):
            del m[k]
        m.update(shunt_ohm=.1, shunt_tolerance=.01, zero_V=.002, noise_V=.0001, probe_gain=2)
        raw = record([.022]*10, column='shunt_V')
        with TemporaryDirectory() as d:
            f = Path(d)/'generated.csv'
            f.write_bytes(raw)
            row = read_csv(f, m)['rows'][0]
        self.assertAlmostEqual(row['current_A'], .1)
        self.assertAlmostEqual(row['dut_V'], 4.99)
        self.assertAlmostEqual(row['uncertainty_A'], math.sqrt(.0005**2+2*.001**2))
        for bad in [dict(shunt_ohm=0),dict(range_A=.02),dict(sha256='a'*64)]:
            with self.assertRaises(ValueError):
                read_csv(raw, m | bad)

    def test_no_missing_metadata_or_mixed_channels_or_misaligned_labels(self):
        from designlab.current_calibration import read_csv, align
        e, _, m, a, _ = data()
        for key in ('temperature_C','supply_V','range_A','sample_rate_Hz','probe','bandwidth_Hz','capture_id',
                    'source','conditions','zero_A','probe_gain','noise_A','gain_uncertainty'):
            meta = deepcopy(m)
            del meta[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                read_csv(a,meta)
        for raw in [a.replace(b',I,',b',X,',1),a.replace(b'0.101',b'0.100'),
                    a.replace(b'0.101',b'0.1018'),a.replace(b'0.113,',b'nan,'),
                    a.replace(b'state',b'label')]:
            with self.assertRaises(ValueError):
                read_csv(raw,m)
        with self.assertRaises(ValueError):
            align(read_csv(a,m),e[:-1])
        with self.assertRaises(ValueError):
            align(read_csv(a,m),[e[0]]+[row | dict(time_s=row['time_s']+.004) for row in e[1:]])

    def test_resampling_and_bandwidth_filter(self):
        from designlab.measurements import resample_current
        stim = [dict(time_s=0, current_A=0), dict(time_s=1, current_A=1), dict(time_s=3, current_A=1)]
        self.assertEqual(resample_current(stim,[.5,1.5]),[.5,1])
        filtered = resample_current(stim,[0.,1.,2.], bandwidth_Hz=1/(2*math.pi), interpolation='hold')
        self.assertAlmostEqual(filtered[-1], 1-math.exp(-1))
        with self.assertRaises(ValueError):
            resample_current(stim,[-1.,2.])

    def test_versioned_local_csv_workflow_and_independent_evidence(self):
        events, sim, meta, a, b = data()
        g = demo()
        sc = scene(g)
        inputs = [dict(metadata=meta | dict(capture_id=name), base64=base64.b64encode(raw).decode())
                  for raw,name in [(a,'A'),(b,'B')]]
        sc.update(events=events, states=STATES, calibration=dict(records=inputs, simulation=sim))
        r = run(g, 'current_calibration', dict(scenario=sc))
        self.assertAlmostEqual(r['rmse_A'], .0005)
        self.assertEqual(len(r['measurement_evidence']), 2)
        self.assertEqual(r['kind'], 'current_calibration')
        self.assertEqual(r['cases'][0]['waveform']['columns'][0], 'time_s')
        sc['calibration']['records'][0]['metadata']['revision']='stale'
        with self.assertRaises(ValueError):
            run(g, 'current_calibration', dict(scenario=sc))

    def test_labeled_prediction_requires_matching_states_and_coverage(self):
        from designlab.current_calibration import read_csv, align, compare
        events, sim, meta, a, b = data()
        first = align(read_csv(a, meta), events)
        second = align(read_csv(b, meta | dict(capture_id='B')), events)
        invalid = deepcopy(sim)
        invalid[4]['state'] = 'unrelated'
        with self.assertRaises(ValueError):
            compare(invalid, first, second)
        with self.assertRaises(ValueError):
            compare(sim[:-1], first,second)
        r = compare(sim, first, second)
        self.assertAlmostEqual(r['state_metrics']['usb']['simulation_mean_A'], .13)
        self.assertAlmostEqual(r['state_metrics']['usb']['rmse_A'], .0005)

    def test_constant_csv_columns_and_transformed_series_are_checked(self):
        from designlab.current_calibration import read_csv, align, compare
        events,sim,m,a,_ = data()
        lines = a.decode().splitlines()
        raw = ('\n'.join([lines[0]+',temperature_C,probe']+[x+',25,CH1' for x in lines[1:]])+'\n').encode()
        meta = {k:v for k,v in m.items() if k not in ('temperature_C','probe')}
        parsed = read_csv(raw,meta)
        self.assertEqual(parsed['meta']['temperature_C'], 25)
        first = align(parsed,events)
        b = record([x['current_A']*1.1+.003 for x in sim], .1, scale=.1, column='shunt_V')
        second = align(read_csv(b,m|dict(capture_id='C',shunt_ohm=.1,shunt_tolerance=.01,
                                          zero_V=.0001,noise_V=.00001)),events)
        with self.assertRaises(ValueError):
            compare(sim, first,second)


if __name__ == '__main__':
    unittest.main()
