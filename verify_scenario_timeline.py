"""Offline, local-only tests for dynamic revision and evidence boundaries."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from designlab import evidence, experiments
from designlab.api import operate
from designlab.inventory import source_revision
from designlab.review import Store
from designlab.static_coverage import demo


def scene(g):
    return dict(revision=source_revision(g), ground='GND', states=['off', 'active'],
                sources=[dict(net='5V', volts=5)], loads=[dict(net='3V3', current_A=.02)],
                models=[], measurements=[], events=[
                    dict(time_s=0, state='off', source='fixture', changes=[]),
                    dict(time_s=.001, state='active', source='fixture', changes=[
                        dict(kind='gpio', target='GP1', value=1, unit='logic'),
                        dict(kind='load', target='3V3', value=.03, unit='A')])])


class Timeline(unittest.TestCase):
    def setUp(self):
        self.g = demo()
        self.sc = scene(self.g)

    def test_expansion_tracks_state_and_units_without_editing_input(self):
        before = deepcopy(self.sc)
        result = experiments.run(self.g, 'timeline', dict(scenario=self.sc))
        self.assertEqual(result['kind'], 'timeline')
        self.assertEqual(result['events'][1]['changes'][1]['unit'], 'A')
        self.assertEqual(result['events'][1]['source'], 'fixture')
        self.assertEqual(result['events'][1]['values']['gpio']['GP1'], 1)
        self.assertEqual(result['events'][0]['values']['load']['3V3'], .02)
        self.assertEqual(self.sc, before)
        self.assertEqual(json.loads(json.dumps(result))['replay']['scenario'], before)
        result['events'][1]['changes'][1]['value'] = 9
        self.assertEqual(self.sc, before)

    def test_invalid_time_state_ground_and_binding_fail_closed(self):
        for edits in [dict(ground=''), dict(ground='missing'), dict(revision='a'*64),
                      dict(states=['off']), dict(events=[]), dict(scenario_revision='b'*64),
                      dict(models=[dict(source='example')]), dict(sources=[]), dict(loads=[])]:
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                operate('timeline', self.g, dict(scenario=self.sc | edits))
        for patch in [dict(time_s=0), dict(time_s=-1), dict(time_s=float('nan')),
                      dict(source=''), dict(changes=[dict(kind='load', target='3V3', value=.1, unit='V')])]:
            s = deepcopy(self.sc)
            s['events'][1].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                operate('timeline', self.g, dict(scenario=s))
        s = deepcopy(self.sc)
        s['events'].append(s['events'][0] | dict(time_s=.0005))
        with self.assertRaises(ValueError):
            operate('timeline', self.g, dict(scenario=s))

    def test_saved_dynamic_run_cannot_cross_revisions(self):
        with TemporaryDirectory() as d:
            store = Store(d)
            run = operate('run', self.g, dict(key='timeline', params=dict(scenario=self.sc)), store)
            req = dict(run=run['record']['id'], scenario_revision=run['scenario_revision'], full=True)
            ok = operate('result', self.g, req, store)
            self.assertEqual(ok['record']['revision'], self.sc['revision'])
            for wrong in ['bad', None]:
                with self.assertRaises(ValueError):
                    operate('result', self.g, req | dict(scenario_revision=wrong), store)
            self.g['review_original'] = run['record']['design']
            self.g['review_bindings'] = {'U1': {'value': 'edited'}}
            with self.assertRaises(ValueError):
                operate('result', self.g, req, store)

    def test_external_bytes_are_checked_and_parameters_change_identity(self):
        with TemporaryDirectory() as d:
            p = Path(d)/'data'
            p.write_bytes(b'abc')
            self.assertTrue(hasattr(evidence, 'fingerprint'))
            self.assertEqual(evidence.fingerprint(p), 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
            self.assertEqual(evidence.fingerprint(p), evidence.fingerprint(b'abc'))
            raw = operate('timeline', self.g, dict(scenario=self.sc))
            self.sc['sources'][0]['volts'] = 4.5
            new = operate('timeline', self.g, dict(scenario=self.sc))
            self.assertNotEqual(raw['scenario_revision'], new['scenario_revision'])


if __name__ == '__main__':
    unittest.main()
