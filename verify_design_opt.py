"""Cross-cutting regression for draft identity, independent evidence and physical design goals."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from designlab.api import operate
from designlab.consistency import compare
from designlab.evidence import extract,text_lines,feature,source_entry
from designlab.experiments import tasks,run
from designlab.inventory import identity,infer,pin_plan
from designlab.review import Store
from designlab.modules import trace_ports,port_directions
from designlab.templates import TYPES,compile_model
from designlab.qualification import qualify
from verify_design import board
from verify_verification import scope_example
from verify_mixed import part,passive


class Improvements(unittest.TestCase):
    def test_sources_distinguish_limits_and_modes(self):
        r=extract('BUCK',text_lines('Current limit      5.7       7.5      9 A\nQuiescent current in shutdown mode is 18 uA\nnominal output voltage of 5 V'))
        self.assertFalse(r['params'])
        self.assertEqual(len(r['conflicts']),3)
        data=extract('LDO',text_lines('输出电压 3.3 V\n压差 250 mV\n最大输出电流 70 mA'))
        self.assertEqual(data['params'],dict(target=3.3,drop=.25))
        self.assertIn('limit',data['conflicts'][0])
        p=dict(attrs={'输出类型':'推挽'})
        self.assertEqual(source_entry(p,'COMP')['params']['open'],0)

    def test_independent_limit_survives_parameter_change(self):
        entry=dict(limits=[dict(kind='forward',current_A=.01,max_V=.45,independent=True)])
        a=compile_model('D',dict(current=.0001,vf=.25,rs=1.9554786,n=1.3))
        self.assertTrue(qualify(a,entry)[1]['passed'])
        b=compile_model('D',dict(current=.0001,vf=.45,rs=1.9554786,n=1.3))
        self.assertFalse(qualify(b,entry)[1]['passed'])

    def test_no_connect_and_enable(self):
        p=part('UA','ME6211C33M5G-N',[(1,'VIN','source'),(2,'VN','ground'),(3,'CE','start'),(4,'NC','floating'),(5,'VOUT','out')])
        p.update(id='u',sourceMetadata=dict(pins=[dict(number=str(i),nc=i==4) for i in range(1,6)]))
        g=dict(parts=[p])
        self.assertEqual(infer(p),'LDO_EN')
        check=pin_plan(g,'u','LDO_EN')
        self.assertEqual(check['ignored'],['4'])
        self.assertFalse(check['problems'])
        g['wires']=[dict(net='floating')]
        self.assertTrue(pin_plan(g,'u','LDO_EN')['problems'])
        self.assertTrue(all(t['passed'] for t in qualify(compile_model('LDO_EN'),{})))

    def test_real_led_and_bus_motifs(self):
        g=dict(parts=[part('LED101','LED',[(1,'K','GND'),(2,'A','an')]),passive('R46','680R','io','an'),
              part('U9','bus',[(1,'SCL','clock'),(2,'SDA','data')]),passive('R1','10k','clock','3V3'),
              passive('R2','10k','data','3V3')])
        for i,p in enumerate(g['parts']):
            p['id']=str(i)
        modules=trace_ports(g)
        self.assertEqual([m['task'] for m in modules],['led','bus'])
        self.assertGreater(run(g,'led/NET1')['cases'][0]['metrics']['current_mA'],.1)
        self.assertEqual(run(g,'bus/NET2',dict(rise_ns=300))['status'],'fail')
        self.assertEqual(run(g,'bus/NET2',dict(rise_ns=1000))['status'],'pass')
        self.assertEqual(port_directions(g,'clock')[1]['direction'],'无源')
        g['parts'][2]['pin_roles']+=['CS','DC']
        g['parts'][2]['nets']+=['select','control']
        self.assertFalse(any(m['motif']=='i2c' for m in trace_ports(g)))

    def test_plan_stale_and_compare_only_one_change(self):
        g=scope_example()
        with TemporaryDirectory() as folder:
            store=Store(folder)
            p=operate('plan',g,dict(question='为什么示波器测不到频率？'),store)
            self.assertEqual(len(p['steps']),3)
            a,b=[operate('step',g,dict(id=p['id'],index=i),store) for i in (1,2)]
            result=operate('compare',g,dict(a=a['record']['id'],b=b['record']['id']),store)
            self.assertEqual(result['changes'],[dict(group='params',key='amplitude_V',before=.1,after=.8)])
            self.assertEqual(result['status_before'],'fail')
            self.assertEqual(result['status_after'],'pass')
            g['parts'][2]['value']='33k'
            with self.assertRaises(ValueError):
                operate('step',g,dict(id=p['id'],index=1),store)

    def test_physical_value_sources(self):
        p=passive('R1','33R','source','out')
        p.update(id='r',sourceMetadata=dict(mpn='X-R',description='2.2Ω ±1% 50mW',provenance=dict(description='device')))
        q=deepcopy(p);q['value']='2.2R'
        self.assertNotEqual(identity(q),identity(p))
        data=compare(dict(parts=[p,q]))
        self.assertEqual(len(data),1)
        self.assertEqual(data[0]['classification'],'library')
        self.assertAlmostEqual(data[0]['alternatives'][0]['numeric'],2.2)

    def test_unapproved_or_unknown_mapping(self):
        with TemporaryDirectory() as tmp:
            store=Store(tmp)
            g=board()
            pid=g['parts'][0]['id']
            with patch('designlab.review.evidence.resolve',return_value=dict(
                 impact='',warnings=[],status='conflict',query={},log=[],entries=[dict(kind='D',params=dict(vf=.35),
                 identity_conflict=True,source='test')])):
                choice=store.lookup(g['parts'][0])['entries'][0]
            report=store.preview(g,dict(part=pid,evidence=choice['id']))
            self.assertEqual(report['status'],'blocked')
            self.assertNotIn('review_bindings',g)
            with self.assertRaises(ValueError):
                operate('approve',g,dict(part=pid),store)
