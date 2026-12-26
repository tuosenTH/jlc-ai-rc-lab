"""Exercise the actual rp2040js engine and ngspice, including external images."""
from hashlib import sha256
import json
import struct
import unittest

from cosim import run, ROOT
from designlab.firmware import RAM, FLASH
from verify_interaction import uf2
from verify_mixed import HAS_CPU


def image(raw, fmt, **extra):
    return dict(raw=raw, format=fmt, target='RP2040', sha256=sha256(raw).hexdigest(),
                source='generated test', conditions='RP2040 application entry', **extra)


def control_elf():
    # Repackage this repository's control program with an explicit data segment.
    program = bytes.fromhex(json.loads((ROOT/'firmware/control.json').read_text())['hex'])
    params = struct.pack('<4I', 2, 1240, 2855, 50)
    head = struct.pack('<16sHHIIIIIHHHHHH', b'\x7fELF\x01\x01\x01', 2, 40, 1, FLASH+1,
                       52, 0, 0, 52, 32, 2, 0, 0, 0)
    def segment(pos, addr, data, mode):
        return struct.pack('<8I', 1, pos, addr, addr, len(data), len(data), mode, 4)
    return head+segment(116, FLASH, program, 5)+segment(116+len(program), RAM, params, 6)+program+params


def event(t, kind, target, value):
    return dict(time_s=t, changes=[dict(kind=kind, target=target, value=value)])


@unittest.skipUnless(HAS_CPU, 'requires node and rp2040js')
class Timing(unittest.TestCase):
    def test_pause_resume_preserves_analog_gpio_and_instruction_clock(self):
        opt = dict(samples=10, buffer='none', clock_Hz=100_000_000)
        normal = run(opt)
        paused = run(opt | dict(breakpoints=[2, 5]))
        self.assertEqual(normal['instruction_count'], paused['instruction_count'])
        self.assertEqual(normal['gpio_edges'], paused['gpio_edges'])
        self.assertEqual(normal['adc_samples'], paused['adc_samples'])
        self.assertEqual(len(paused['breakpoints']), 2)
        self.assertEqual(paused['cycle_time'], 1e-8)
        self.assertGreater(paused['instruction_count'], 1000)
        self.assertGreater(len(paused['gpio_edges']), 1)
        self.assertLess(paused['task']['metrics']['max_replay_error_mV'], 2)
        for r in paused['adc_samples']:
            self.assertGreaterEqual(r['complete_s'], r['time_s'])
            self.assertAlmostEqual(r['analog_before_V'], r['adc']*3.3/4095, delta=.0005)
            self.assertTrue(0 <= r['analog_after_V'] <= 3.301)

    def test_emulated_interrupt_entry_and_cycle_budget(self):
        irq = event(1.003e-6, 'firmware', 'IRQ0', 'trigger')
        res = run(dict(samples=8, period_budget_s=1e-7, watchdog_s=2e-7), None,
                  dict(gpio=2, adc=0), [irq])
        self.assertEqual(len(res['interrupts']), 1)
        self.assertGreaterEqual(res['interrupts'][0]['latency_s'], 0)
        self.assertLess(res['interrupts'][0]['latency_s'], 1e-7)
        self.assertTrue(res['watchdog']['expired'])
        self.assertTrue(res['over_budget'])
        self.assertTrue(res['worst_events'][0]['period_s'] > 1e-7)
        self.assertEqual(res['status'], 'blocked')

    def test_gpio_conflicts_reset_and_mapping(self):
        for mapping, events in [({'gpio': 2, 'adc': 0}, [event(0, 'gpio', 'GP2', 1)]),
                                ({'gpio': 2, 'adc': 1}, []), ({'gpio': 5, 'adc': 0}, [])]:
            with self.assertRaises(ValueError):
                run(dict(pin=2, samples=5), None, mapping, events)
        result = run(dict(samples=5, reset_release_s=.005, timeout_s=1e-6))
        self.assertTrue(result['timeout'])
        self.assertGreater(result['gpio_edges'][0]['time_s'], .005)
        self.assertEqual(result['reset_reason'], 'power_on')

    def test_verified_uf2_bin_and_bad_hash(self):
        raw = uf2()
        for ref in [image(raw, 'uf2'), image(raw[544:800], 'bin', base=FLASH+256)]:
            r = run(dict(steps=10, clock_Hz=100_000_000), ref, dict(gpio=2, adc=0), [])
            self.assertEqual(r['instruction_count'], 10)
            self.assertEqual(r['firmware_evidence']['sha256'], ref['sha256'])
            self.assertEqual(r['gpio_edges'], [])
            self.assertTrue(r['timeout'])
            self.assertEqual(r['adc_samples'], [])
        with self.assertRaises(ValueError):
            run({}, image(raw, 'uf2') | dict(sha256='0'*64))

    def test_external_control_elf_uses_real_adc_feedback(self):
        fw = image(control_elf(), 'elf')
        settings = dict(steps=30000, samples=7, couple_adc=True, buffer='none')
        a = run(settings, fw, dict(gpio=2, adc=0), [])
        b = run(settings | dict(c_nf=47), fw, dict(gpio=2, adc=0), [])
        self.assertEqual(len(a['adc_samples']), 7)
        self.assertNotEqual(a['adc_samples'][0]['adc'], b['adc_samples'][0]['adc'])
        self.assertGreater(len(a['gpio_edges']), 1)
        self.assertLess(a['max_replay_error_mV'], 2)
        self.assertEqual(a['firmware_evidence']['sha256'], fw['sha256'])

    def test_versioned_experiment_and_compact_control_result(self):
        from designlab.static_coverage import demo
        from verify_scenario_timeline import scene
        from designlab.experiments import run as experiment
        from lab_control import solve
        sc = scene(demo())
        sc['events'] = sc['events'][:1]
        sc['events'][0]['state'] = 'active'
        sc['sources'] = [dict(net='3V3', volts=3.3)]
        sc['loads'] = [dict(net='CTRL', current_A=0)]
        sc.update(firmware=dict(settings=dict(samples=6), port_map=dict(gpio=2, adc=0)))
        result = experiment(demo(), 'firmware_timing', dict(scenario=sc))
        self.assertEqual(result['kind'], 'firmware_timing')
        self.assertNotEqual(result['status'], 'measured')
        info = solve(dict(graph=demo(), action='design', args=dict(action='firmware_timing', scenario=json.dumps(sc))))
        self.assertEqual(info['metrics']['instruction_count'], result['instruction_count'])
        self.assertNotIn('cases', info)
        self.assertEqual(info['task']['scenario_revision'], result['scenario_revision'])


if __name__ == '__main__':
    unittest.main()
