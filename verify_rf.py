"""Independent two-port circuit, spectral edge and file-order checks."""
from hashlib import sha256
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from designlab.experiments import run
from designlab.inventory import source_revision
from verify_meters import fixture


def setup(kind='through', **extra):
    g = fixture('RC-lowpass')
    rf = dict(kind=kind, source_Z=50, load_Z=50, z0=50, start_Hz=1e4, stop_Hz=2e9, ppd=40,
              input='IN', output='OUT', edge_rise_s=2e-9,
              stackup=dict(kind='fixture', conditions='ideal common return bench'))
    rf.update(extra)
    sc = dict(ground='GND', revision=source_revision(g), states=['active'],
              sources=[dict(net='IN', volts=0)], loads=[dict(net='OUT', current_A=0)],
              models=[], measurements=[], events=[dict(time_s=0,state='active',source='test')], rf=rf)
    return g, sc


class RF(unittest.TestCase):
    def test_matched_through_and_series_loss(self):
        g, s = setup()
        a = run(g, 'rf', dict(scenario=s))
        self.assertAlmostEqual(a['S21'][0][0], 1, places=8)
        self.assertAlmostEqual(a['S11'][0][0], 0, places=8)
        self.assertAlmostEqual(a['rise_time'], 2e-9, delta=.04e-9)
        self.assertAlmostEqual(a['insertion_loss_dB'][0], 0, places=7)
        json.dumps(a, allow_nan=False)
        g, s = setup('ladder', elements=[dict(kind='series_R', value=50)])
        r = run(g, 'rf', dict(scenario=s))
        self.assertAlmostEqual(r['S21'][1][0], 2/3, places=8)
        self.assertAlmostEqual(r['S11'][1][0], 1/3, places=8)
        self.assertAlmostEqual(r['input_Z'][1][0], 100, places=6)
        self.assertAlmostEqual(r['return_loss_dB'][1], 20*math.log10(3), places=6)

    def test_series_resonance_and_real_graph_ac(self):
        from designlab.rf_lab import ac_sweep
        g, s = setup('ladder', elements=[dict(kind='series_L',value=1e-6),
                      dict(kind='series_C',value=1/(4*math.pi**2*1e8))],
                      start_Hz=1e6,stop_Hz=1e8)
        r = ac_sweep(g, s)
        best = min(range(len(r['frequency_Hz'])), key=r['insertion_loss_dB'].__getitem__)
        self.assertAlmostEqual(r['frequency_Hz'][best]/1e7, 1, places=6)
        self.assertAlmostEqual(r['insertion_loss_dB'][best], 0, places=6)
        self.assertIsNone(r['rise_time'])
        self.assertTrue(r['unresolved'])
        g, s = setup('network', start_Hz=10, stop_Hz=1e6, edge_rise_s=.00001)
        a = ac_sweep(g, s)
        self.assertAlmostEqual(a['S21'][0][0], 100/1100, delta=.0001)
        self.assertLess(abs(complex(*a['S21'][-1])), .01)
        self.assertGreater(a['rise_time'], 1e-5)
        self.assertEqual(len(a['netlists']), 2)

    def test_rlc_line_delay_and_missing_stackup(self):
        from designlab.rf_lab import ac_sweep
        stack = dict(kind='microstrip', height_mm=.2, er=4.2, copper_um=35, return_model='ideal_plane')
        g, s = setup('line', stackup=stack, length_mm=100, width_mm=.4, stop_Hz=1e9)
        result = ac_sweep(g, s)
        self.assertAlmostEqual(result['group_delay'][8], .60e-9, delta=.04e-9)
        self.assertAlmostEqual(result['line']['impedance_ohm'], 50, delta=2)
        del s['rf']['stackup']['height_mm']
        with self.assertRaises(ValueError):
            ac_sweep(g, s)
        g, s = setup('antenna')
        self.assertEqual(ac_sweep(g, s)['status'], 'blocked')

    def test_touchstone_order_units_hash_and_one_port(self):
        from designlab.touchstone import read
        with TemporaryDirectory() as d:
            p = Path(d)/'a.s2p'
            raw = b'! text\n# MHz S RI R 75\n1 0 0 .25 .5 .1 .2 0 0 ! inline\n2 0 0 .25 .5 .1 .2 0 0\n'
            p.write_bytes(raw)
            r = read(p)
            self.assertEqual(r['sha256'], sha256(raw).hexdigest())
            self.assertEqual(r['frequency_Hz'], [1e6,2e6])
            self.assertEqual(r['S21'][0], [.25,.5])
            self.assertEqual(r['reference_ohm'], 75)
            with self.assertRaises(ValueError):
                read(p, expected_sha256='a'*64)
            p.write_text('[Version] 2.0\n# GHz S MA R 50\n[Number of Ports] 2\n[Two-Port Data Order] 12_21\n'
                         '[Number of Frequencies] 1\n[Network Data]\n1 0 0 .2 0 .5 90 0 0\n[End]\n')
            self.assertAlmostEqual(read(p)['S21'][0][1], .5)
            p = Path(d)/'reflection.s1p'
            p.write_text('# kHz S DB R 50\n1 -20 90\n')
            self.assertAlmostEqual(read(p,1)['S11'][0][1], .1)
            with self.assertRaises(ValueError):
                read(p)

    def test_known_delay_phase_wrap_and_reference_change(self):
        from designlab.rf_lab import touchstone_cascade
        with TemporaryDirectory() as d:
            line = Path(d)/'line.s2p'
            line.write_text('# MHz S MA R 50\n'+''.join(f'{i} 0 0 1 {-i*3.6} 1 {-i*3.6} 0 0\n' for i in range(1,101)))
            cascade = touchstone_cascade([line,line], 50, 50)
            for delay in cascade['group_delay']:
                self.assertAlmostEqual(delay, 20e-9, delta=1e-14)
            direct = Path(d)/'thru.s2p'
            direct.write_text('# MHz S RI R 75\n1 0 0 1 0 1 0 0 0\n2 0 0 1 0 1 0 0 0\n')
            mismatch = touchstone_cascade([direct], 50, 100)
            self.assertAlmostEqual(mismatch['S11'][0][0], 1/3)
            self.assertAlmostEqual(mismatch['S21'][0][0], math.sqrt(8/9))
            with self.assertRaises(ValueError):
                touchstone_cascade([direct,line], 50, 50)

    def test_refuse_corrupt_or_unsupported_data(self):
        from designlab.touchstone import read
        for data in (b'# Hz Y RI R 50\n1 0 0 1 0 1 0 0 0', b'# Hz S MA R 50\n2 0 0',
                     b'# Hz S RI R 50\n1 0 0 nan 0 1 0 0 0', b'# Hz S RI R -1\n1 0 0 1 0 1 0 0 0',
                     b'# Hz S RI R 50\n1 0 0 1 0 1 0 0 0\n1 0 0 1 0 1 0 0 0'):
            with self.assertRaises(ValueError):
                read(data)

    def test_scenario_import_preserves_origin_and_refuses_empty_stackup(self):
        from base64 import b64encode
        from designlab.rf_lab import ac_sweep
        raw = b'# MHz S RI R 50\n1 0 0 1 0 1 0 0 0\n2 0 0 1 0 1 0 0 0\n'
        file = dict(base64=b64encode(raw).decode(), sha256=sha256(raw).hexdigest(), source='software thru',
                    conditions='connector planes', origin='synthetic')
        g, s = setup('touchstone', files=[file])
        r = ac_sweep(g,s)
        self.assertEqual(r['files'][0]['sha256'], file['sha256'])
        self.assertFalse(r['measured_S'])
        s['rf']['stackup'] = dict(kind='microstrip')
        with self.assertRaises(ValueError):
            ac_sweep(g,s)

    def test_unsupported_time_event_cannot_be_silently_ignored_by_ac(self):
        from designlab.rf_lab import ac_sweep
        g, s = setup('network')
        s['events'].append(dict(time_s=.002,state='active',source='fixture',changes=[
            dict(kind='source', unit='V', target='IN', value=2)]))
        with self.assertRaises(ValueError):
            ac_sweep(g,s)


if __name__ == '__main__':
    unittest.main()
