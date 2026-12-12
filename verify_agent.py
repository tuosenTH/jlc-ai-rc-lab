"""Regression tests for the local diagnostic workflow. No model download required."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from simulation_agent import PROMPTS, example, run_agent


class Diagnosis(unittest.TestCase):
    def check_demo(self,key,question=None):
        graph=example(key)
        original=deepcopy(graph)
        result=run_agent(dict(question=question or PROMPTS[key]),graph)
        self.assertEqual(graph,original)
        self.assertFalse(result['provider']['called'])
        self.assertEqual(len(result['checks']),1,result['unmatched'])
        return result['checks'][0]

    def test_thermal_i2c_and_divider_closures(self):
        for key,expected in [('filter',[160]),('i2c',[2400]),('divider',[1500,1500])]:
            with self.subTest(key=key):
                c=self.check_demo(key)
                self.assertEqual(c['status'],'adjusted_and_verified',c['diagnosis'])
                self.assertEqual([round(p['new']) for p in c['changes']],expected)
                for case in c['cases']:
                    self.assertTrue(case['netlist'])
                    self.assertTrue(case['waveform']['rows'])
                self.assertTrue(any('改后' in case['name'] for case in c['cases']))

    def test_no_sink_evidence_no_recommendation(self):
        c=self.check_demo('i2c','诊断 SDA，I²C 快速模式，供电 3.3 V')
        self.assertEqual(c['status'],'needs_sink_evidence')
        self.assertEqual(c['changes'],[])

    def test_nominal_rc_and_unachievable_target(self):
        c=self.check_demo('filter','自动诊断 RC 低通，目标截止频率 900 到 1100 Hz')
        self.assertEqual(c['status'],'adjusted_and_verified')
        self.assertAlmostEqual(c['cases'][1]['metrics']['cutoff_Hz'],994.7,delta=.3)
        c=self.check_demo('filter','检查RC低通，目标截止频率 999 到 1001 Hz')
        self.assertEqual(c['status'],'no_e24_candidate')
        self.assertEqual(c['changes'],[])

    def test_q1_saturation_and_replay(self):
        c=self.check_demo('bjt')
        self.assertEqual(c['status'],'adjusted_and_verified')
        self.assertEqual(c['changes'][0]['ref'],'R1')
        before,after=[a['metrics'] for a in c['cases']]
        self.assertEqual(c['spice_refs']['Q2'],'Q1')
        self.assertIn('Q1.VCE_V',c['cases'][0]['probes']['columns'])
        self.assertGreater(before['saturation_samples'],0)
        self.assertEqual(after['cutoff_samples']+after['saturation_samples'],0)
        self.assertGreater(after['gain_pp'],1)
        self.assertEqual(after['base_resistance_ohm'],c['changes'][0]['new'])
        self.assertNotEqual(c['cases'][0]['netlist'],c['cases'][1]['netlist'])

    def test_wrong_ref_or_wrong_branch(self):
        for key,q in [('bjt','检查Q2 供电 5 V'),('filter','检查RC低通 C99'),('i2c','检查 SCL')]:
            r=run_agent(dict(demo=key,question=q))
            self.assertFalse(r['checks'])
            self.assertTrue(r['unmatched'])

    def test_missing_supply_wrong_unit_and_switch_operation(self):
        for question in ['检查Q1','检查Q1 供电 5 A','检查Q1 供电 5 V 频率 -5 Hz',
                         'Q1 开关 供电 5 V','检查Q1 供电 5 V 调整 R2']:
            c=self.check_demo('bjt',question)
            self.assertEqual(c['status'],'needs_input',question)
            self.assertFalse(c['cases'])

    def test_do_not_simulate_unresolved_pins(self):
        graph=example('bjt')
        graph['parts'][1]['pending_roles']=['B','C']
        graph['erc']=[dict(severity='error',message='接线冲突',ref='Q1',x=1,y=2)]
        with patch('simulation_agent.choose_tool') as choose:
            r=run_agent(dict(question=PROMPTS['bjt'],provider='codex_astra'),graph)
            choose.assert_not_called()
        self.assertEqual(r['status'],'blocked')
        self.assertIn('Q1 (1, 2) 接线冲突',r['blocked'])
        self.assertFalse(r['checks'])

    def test_real_board_never_uses_demo_revision(self):
        c=self.check_demo('pcb')
        self.assertEqual(c['status'],'attention')
        self.assertEqual(len(c['cases']),1)
        self.assertFalse(c['changes'])
        r=run_agent(dict(demo='pcb',question=PROMPTS['pcb']))
        c=r['checks'][0]
        self.assertEqual(c['status'],'adjusted_and_verified')
        self.assertEqual([case['verdict'] for case in c['cases']],['fail','pass'])
        self.assertNotEqual(*[case['source_sha256'] for case in c['cases']])

    def test_wrong_model_choice_cannot_override_topology(self):
        wrong=dict(selected='不存在的类别',model='test',revision='test')
        with patch('model_reader.choose',side_effect=[wrong,RuntimeError('review unavailable')]):
            r=run_agent(dict(demo='rectifier',question=PROMPTS['rectifier'],provider='codex_astra'))
        self.assertFalse(r['provider']['accepted'])
        self.assertEqual(r['checks'][0]['kind'],'rectifier')
        self.assertEqual(r['status'],'completed')
        self.assertIn('排序',r['warnings'][-1])

    def test_fallback_and_explicit_stimulus(self):
        with patch('model_reader.choose',side_effect=ImportError):
            r=run_agent(dict(demo='rectifier',question='检查D1二极管，峰值 500 mV，频率2kHz的波形',provider='codex_astra'))
        self.assertIn('fallback',r['provider'])
        self.assertEqual(r['checks'][0]['task']['amplitude'],.5)
        self.assertEqual(r['checks'][0]['task']['hz'],2000)


if __name__=='__main__':
    unittest.main()
