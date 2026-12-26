"""Offline DC checks using a synthetic switch and two resistive branches."""
import unittest
from unittest.mock import patch

from designlab.board_dc import action, demo, demo_presets, solve
from designlab.pin_lab import action as pin_action


class BoardDC(unittest.TestCase):
    def setUp(self):
        self.graph = demo()
        self.cfg = demo_presets()['active']['config']

    def test_current_and_output(self):
        report = solve(self.graph, self.cfg)
        self.assertAlmostEqual(report['nodes']['OUT'], 500 / 100.052)
        self.assertAlmostEqual(report['source_mA']['VIN'], 5000 / 100.052 + .0087)
        self.assertEqual(report['coverage'], 'partial')
        self.assertIsNone(report['nodes']['CT'])

    def test_extra_branch(self):
        report = solve(self.graph, demo_presets()['loaded']['config'])
        equivalent = 1 / (1 / 100 + 1 / 50.05)
        self.assertAlmostEqual(report['source_mA']['VIN'], 5000 / (equivalent + .052) + .0087)

    def test_idle(self):
        report = solve(self.graph, demo_presets()['idle']['config'])
        self.assertEqual(report['nodes']['OUT'], 0)
        self.assertEqual(report['source_mA']['VIN'], 0)

    def test_current_sink(self):
        self.cfg['loads_mA']['OUT'] = 20
        report = solve(self.graph, self.cfg)
        self.assertAlmostEqual(report['nodes']['OUT'], (5 - .02 * .052) / 1.00052)

    def test_unconfirmed_pin(self):
        self.graph['parts'][0]['pending_roles'] = ['VIN']
        with self.assertRaisesRegex(ValueError, 'U1'):
            solve(self.graph, self.cfg)

    def test_unknown_switch(self):
        self.cfg['closed'] = ['SW99']
        with self.assertRaisesRegex(ValueError, '开关'):
            solve(self.graph, self.cfg)

    def test_no_board_presets_for_imports(self):
        del self.graph['board_demo']
        scan = action('board_scan', self.graph, {})
        self.assertEqual(scan['presets'], {})
        self.assertEqual(scan['defaults']['sources'], {})

    def test_stale_replay(self):
        scan = action('board_scan', self.graph, {})
        req = dict(revision=scan['revision'], models=scan['modelRevision'], config=self.cfg)
        self.assertEqual(action('board_run', self.graph, req), solve(self.graph, self.cfg))
        with self.assertRaisesRegex(ValueError, '模型已变更'):
            action('board_run', self.graph, dict(req, models='stale'))
        self.graph['parts'][1]['value'] = '47'
        with self.assertRaisesRegex(ValueError, '图纸已变更'):
            action('board_run', self.graph, req)

    def test_demo_stays_offline(self):
        scan = action('board_scan', self.graph, {})
        req = dict(revision=scan['revision'], key=scan['devices'][0]['key'],
                   ai=True, online=True, consent=True)
        with patch('designlab.board_library.acquire', side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, '仅允许'):
                action('board_extract', self.graph, req)

    def test_pin_handoff(self):
        self.assertTrue(pin_action('pin_parts', self.graph, {})['parts'][0]['ready'])
        scene = pin_action('pin_bind', self.graph, {'id': 'switch'})
        self.assertEqual(scene['context']['supply'], 'VIN')


if __name__ == '__main__':
    unittest.main()
