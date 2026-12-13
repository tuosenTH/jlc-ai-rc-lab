"""Measurement, electrical risk, topological migration and scope regressions."""
from copy import deepcopy
import json
import math
from pathlib import Path
import tempfile
import unittest

from designlab.audit import stresses,power_checks,audit
from designlab.inventory import digest
from designlab.measurements import probe_bench,cycles,fault_bench,edges
from designlab.scope_chain import paths,test_chain,theoretical,intervention
from designlab.board_link import attach,route
from designlab.experiments import operate
from designlab.review import Store
from simulation_agent import example
from passive_sections import discover
from verify_mixed import part,passive,amplifier


def scope_example():
    """Synthetic circuit, different references and node names from the user's board."""
    g=amplifier()
    for p in g['parts'][:2]:
        p['value']='TL072'
        p['nets']=[{'GND':'-5V','3V3':'+5V'}.get(n,n) for n in p['nets']]
    g['parts']=g['parts'][:2]+[
        passive('R100','20k','middle','fb'),passive('R101','10k','fb','result'),
        passive('R102','20k','+5V','bias'),passive('R103','10k','bias','GND'),
        part('IC20','LM393',[(1,'OUT1','pulse'),(2,'IN1-','result'),(3,'IN1+','trip'),(4,'GND','GND'),(8,'VCC','3V3')]),
        passive('R20','1k','3V3','pulse'),passive('R21','510k','trip','pulse'),
        passive('R22','10k','trip','ref'),passive('R23','10k','ref','3V3'),passive('R24','20k','ref','GND'),
        part('S1','SPDT',[(1,'1','common'),(2,'2','INPUT'),(3,'3','branch')]),
        part('S2','SPDT',[(1,'1','atten'),(2,'2','sensor'),(3,'3','common')]),
        passive('C302','100nF','common','branch'),passive('R11','980k','common','atten'),
        passive('R12','20k','atten','GND'),part('J9','Connector',[(1,'V','INPUT')],'TERMINAL')]
    for i,p in enumerate(g['parts']):
        p['id']='obj'+str(i)
        p['pageId']='page'+str(i%2)
    g.update(nets=sorted({n for p in g['parts'] for n in p['nets']}),source_sha256='test')
    return g


class Verification(unittest.TestCase):
    def test_t03_t06(self):
        module=discover(example('filter'))[0]
        d=probe_bench(module,dict(probe_ohm=1000,probe_pF=10000,initial_V=.4))
        self.assertEqual(d['status'],'pass')
        self.assertAlmostEqual(d['probe_delta_V'],-.5,delta=.001)
        self.assertIn('Rprobe',d['cases'][2]['netlist'])
        self.assertNotIn('Rprobe',d['cases'][0]['netlist'])
        self.assertAlmostEqual(d['cases'][4]['metrics']['start_V'],.4,delta=.01)
        self.assertTrue(all(x['stable'] for x in d['checks']))
        module['ground']=module['input']
        with self.assertRaises(ValueError):
            probe_bench(module,{})

    def test_a01_terminals_and_timing(self):
        p=dict(ref='C17',kind='C',id='p',nets=['h','l'],ratings=dict(voltage_V=6.3))
        traces=dict(time=[0,1,2],nets=dict(h=[0,7.2,0],l=[0,0,0]))
        result=stresses(p,traces,assumed=50)
        self.assertEqual(result[0]['severity'],'critical')
        m=result[0]['measurement']
        self.assertAlmostEqual(m['excess'],.9)
        self.assertAlmostEqual(m['duration_s'],.25)
        self.assertEqual(result[1]['severity'],'review')
        traces['nets']=dict(h=[15,14,14],l=[14.5,14.5,14.5])
        self.assertFalse(stresses(p,traces))
        p.update(positive_pin='1',pin_numbers=['1','2'])
        self.assertEqual(stresses(p,traces)[0]['code'],'reversed_polarity')

    def test_a02_power_paths(self):
        a=dict(ref='AA',input='in',out='x',target_V=3.3)
        b=dict(ref='BB',input='x',out='y',target_V=3.3,drop_V=.2)
        self.assertEqual(power_checks([a,b])[0]['code'],'dropout')
        self.assertEqual(power_checks([a,b|dict(target_V=2.5,purpose='noise')])[0]['code'],'intentional_cascade')
        self.assertEqual(power_checks([a,b|dict(out='x',input='else')])[0]['code'],'parallel_outputs')
        self.assertEqual(power_checks([a,b|dict(mode='internal',external_load=True)])[0]['code'],'restricted_port')
        self.assertFalse(power_checks([a,b|dict(mode='internal')]))

    def test_a03_unknown_and_invalid(self):
        p=dict(ref='C17',kind='C',id='p',nets=['a','b'])
        self.assertEqual(stresses(p,dict())[0]['code'],'missing_limit')
        self.assertEqual(stresses(p,dict(),confirmed=False)[0]['severity'],'unknown')
        p['ratings']={'voltage_V':6.3}
        self.assertEqual(stresses(p,dict(time=[1,0],nets={'a':[7.2,6],'b':[0,0]}))[0]['code'],'invalid_waveform')
        self.assertEqual(stresses(p,dict(time=[0],nets={'a':[7.2]}))[0]['code'],'missing_measurement')

    def test_a04_migration_and_cross_sheet(self):
        g=scope_example()
        baseline=theoretical(paths(g)[0])
        for p in g['parts']:
            p['ref']='new'+p['ref']
            p['nets']=['new_'+n if n not in ('+5V','-5V','3V3','GND') else n for n in p['nets']]
        self.assertEqual(theoretical(paths(g)[0]),baseline)
        self.assertEqual(len(audit(g)['parts']),len(g['parts']))
        g['parts'][3]['value']='20k'
        self.assertNotEqual(theoretical(paths(g)[0])['slope'],baseline['slope'])
        g['parts'].pop(3)
        self.assertFalse(paths(g))

    def test_t05_and_edges(self):
        d=fault_bench({})
        self.assertEqual(len(d['events']),3)
        self.assertNotIn('Rfeed mid',d['cases'][2]['netlist'])
        self.assertIn('D1 mid src',d['cases'][1]['netlist'])
        result=cycles([[0,0],[1,0]],1,.5,1000)
        self.assertIsNone(result['frequency_Hz'])
        self.assertFalse(result['continuous'])
        with self.assertRaises(ValueError):
            cycles([[0,0],[.0001,1]],1,.5,1000)

    def test_board_names_need_copper(self):
        sample=dict(format='test',pads=[dict(ref=ref,number='1',net='CLOCK',at=[x,0],layers=['F.Cu']) for ref,x in [('A',0),('B',10)]],
                    segments=[dict(net='CLOCK',start=[0,0],end=[10,0],layer='F.Cu')])
        g=dict(parts=[dict(id='1',ref='A',pin_numbers=['1'],nets=['Clock']),dict(id='2',ref='B',pin_numbers=['1'],nets=['CLOCK'])])
        self.assertEqual(attach(g,sample)['board_evidence']['aliases'][0]['path']['length_mm'],10)
        sample['segments'][0]['end']=[9,0]
        self.assertIsNone(attach(g,sample)['board_evidence']['aliases'][0]['path'])
        self.assertNotEqual(g['parts'][0]['nets'],g['parts'][1]['nets'])

    def test_s01_to_s05_and_counterexample(self):
        g=scope_example()
        result=test_chain(paths(g)[0])
        check={r['id']:r for r in result['checks']}
        self.assertEqual(check['S03']['status'],'fail')
        self.assertTrue(check['S03']['circuit_agreement'])
        self.assertFalse(check['S03']['author_agreement'])
        self.assertEqual(check['S03-control']['status'],'pass')
        self.assertLess(result['counterfactual']['alternative']['width_V'],.045)
        self.assertEqual(result['task']['comparator']['series'][0]['value'],10000)
        for key in ('S01','S02','S04-1000','S04-2000','S04-4000','S05-0.1','S05-0.6','S05-0.8'):
            self.assertEqual(check[key]['status'],'pass',key)
        self.assertEqual(check['S06']['status'],'insufficient')
        self.assertEqual(intervention(paths(g)[0],dict(amplitude_V=.1))['status'],'fail')
        self.assertEqual(intervention(paths(g)[0],dict(amplitude_V=.8))['status'],'pass')

    def test_run_archive_does_not_accept_foreign_project(self):
        g=example('filter')
        with tempfile.TemporaryDirectory() as root:
            store=Store(root)
            header=operate('run',g,dict(key='probe/M1',params={}),store)
            req=dict(run=header['record']['id'],case=1)
            case=operate('result',g,req,store)
            self.assertTrue(case['waveform']['rows'])
            with self.assertRaises((ValueError,OSError)):
                operate('result',g|dict(source_sha256='another'),req,store)
