"""Analytic, re-labelled topology, firmware and closed-loop regressions."""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import math
import shutil
import unittest

from chip_models import LIB,bench,rheostat,shunt
from chip_sections import inspect,stage
from mixed_lab import operate
from cosim import ROOT,run
from simulation_agent import example

HAS_CPU=shutil.which('node') and (ROOT/'firmware/node_modules/rp2040js/package.json').exists()


def part(ref,value,pins,kind='UNSUPPORTED'):
    return dict(ref=ref,value=value,kind=kind,sku='Test_'+ref,nets=[p[2] for p in pins],
                pin_numbers=[str(p[0]) for p in pins],pin_roles=[p[1] for p in pins])


def passive(ref,value,a,b):
    return part(ref,value,[(1,'1',a),(2,'2',b)],ref[0])


def amplifier():
    return dict(parts=[
        part('U902','MCP6002',[(5,'IN2+','bias'),(6,'IN2-','fb'),(7,'OUT2','result')]),
        part('U902','MCP6002',[(1,'OUT1','middle'),(2,'IN1-','middle'),(3,'IN1+','sensor'),
                              (4,'GND','GND'),(8,'VDD','3V3')]),
        passive('R33','12k','middle','fb'),passive('R14','24k','fb','result'),
        passive('R12','20k','3V3','bias'),passive('R59','20k','bias','GND'),
        passive('C38','1nF','fb','result')],issues=['IC model unavailable for full design'])


class ChipTests(unittest.TestCase):
    def test_every_template_has_a_numeric_result(self):
        self.assertGreaterEqual(len(LIB),28)
        for name,p in LIB.items():
            with self.subTest(name=name):
                check=bench(name)
                self.assertTrue(p['source'].startswith('https://'))
                self.assertTrue(check['cases'][0]['metrics'])
                self.assertIn('.end',check['cases'][0]['netlist'])

    def test_current_code_and_range(self):
        self.assertEqual(shunt(.05,-1)['metrics']['code'],-20000)
        self.assertEqual(shunt(.05,2)['metrics']['code'],32767)
        self.assertTrue(shunt(.05,2)['metrics']['overflow'])
        self.assertEqual(rheostat(0),100)
        self.assertEqual(rheostat(127),10100)
        with self.assertRaises(ValueError):rheostat(128)

    def test_other_dual_package_and_feedback_cap(self):
        graph=amplifier()
        before=deepcopy(graph)
        m=next(m for m in inspect(graph)['modules'] if m['mode']=='cascade')
        result=operate('integrated',dict(module=m['id'],hz=1000),graph)
        case=result['cases'][0]
        self.assertIn('Xpre src inter',case['netlist'])
        self.assertIn('Cf0 out neg',case['netlist'])
        expected=2/math.hypot(1,2*math.pi*1000*24e3*1e-9)
        self.assertAlmostEqual(case['metrics']['gain_pp'],expected,delta=.02)
        self.assertEqual(graph,before)
        self.assertTrue(graph['issues'])

    def test_mismatch_and_open_feedback_do_not_bind(self):
        for bad in ('wrong_role','wrong_sku','duplicate_pin','missing_feedback','unknown_supply'):
            g=amplifier()
            parts=g['parts']
            if bad=='wrong_role':parts[0]['pin_roles'][0]='IN2-'
            if bad=='wrong_sku':parts[0]['sku']='Other'
            if bad=='duplicate_pin':parts[0]['pin_numbers'][0]='1'
            if bad=='missing_feedback':parts.pop(3)
            if bad=='unknown_supply':parts[1]['nets'][-1]='unknown'
            self.assertFalse(any(m['mode']=='cascade' for m in inspect(g)['modules']),bad)

    def test_reject_invalid_boundaries(self):
        with self.assertRaises(ValueError):operate('chip',dict(model='UNKNOWN'))
        with self.assertRaises(ValueError):operate('mcu',dict(samples=1000))
        with self.assertRaises(ValueError):operate('joint',dict(lower=3000,upper=1000))
        with self.assertRaises(ValueError):operate('joint',dict(pin=29))
        with self.assertRaises(ValueError):operate('joint',dict(module='IC3'),amplifier())
        with self.assertRaises(ValueError):operate('integrated',dict(module='IC1',junk=4),amplifier())

    def test_firmware_identity(self):
        image=json.loads((ROOT/'firmware/control.json').read_text('utf8'))
        self.assertEqual(hashlib.sha256(bytes.fromhex(image['hex'])).hexdigest(),image['sha256'])
        self.assertEqual(hashlib.sha256((ROOT/'firmware/control.c').read_bytes()).hexdigest(),image['source_sha256'])


@unittest.skipUnless(HAS_CPU,'npm ci --prefix firmware --ignore-scripts')
class FirmwareTests(unittest.TestCase):
    def test_firmware_sequence(self):
        result=run(dict(samples=8,pin=12),standalone=True)
        rows=result['task']['adc']
        self.assertEqual([s['readback'] for s in rows],[0,512,2048,3500,4095,3100,2048,1024])
        self.assertEqual([s['gpio_after'] for s in rows],[1,1,1,0,0,0,0,1])
        self.assertGreater(result['task']['metrics']['instructions'],100)

    def test_physical_gpio_number_and_pin_conflict(self):
        g=dict(parts=[part('U51','RP2040',[(11,'GPIO8','control')]),
                      passive('R13','47R','control','header'),
                      part('J8','Connector',[(2,'IO','header')],'TERMINAL')])
        port,=inspect(g)['modules']
        r=operate('joint',dict(module=port['id'],samples=10),g)
        self.assertEqual(r['task']['metrics']['pin'],8)
        self.assertEqual(r['task']['metrics']['series_ohm'],47)
        g['parts'][0]['pin_numbers'][0]='12'
        self.assertFalse(inspect(g)['modules'])

    def test_closed_loop_responds_to_load_and_capacitance(self):
        a,b=[run(dict(c_nf=c,samples=20)) for c in (10,47)]
        self.assertGreater(a['task']['metrics']['gpio_transitions'],b['task']['metrics']['gpio_transitions'])
        self.assertLess(a['task']['metrics']['max_replay_error_mV'],2)
        self.assertNotEqual(a['task']['events_ns'],b['task']['events_ns'])
        r=run(dict(samples=12,load_ohm=100))
        self.assertEqual(r['status'],'attention')
        self.assertEqual(r['task']['metrics']['gpio_transitions'],0)

    def test_ideal_rc_analytic_and_imported_values(self):
        result=operate('joint',dict(module='M1',samples=8,buffer='none'),example('filter'))
        task=result['task']
        self.assertAlmostEqual(task['settings']['c_nf'],100)
        total=25+33+1000
        tau=1/(1/total+1/100000)*100e-9
        t=(task['adc'][0]['time_ns']-task['events_ns'][0][0]-2.5)*1e-9
        expected=3.3/(1+total/100000)*(1-math.exp(-t/tau))
        self.assertAlmostEqual(task['adc'][0]['voltage_V'],expected,delta=1e-4)
