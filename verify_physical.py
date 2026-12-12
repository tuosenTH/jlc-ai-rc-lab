"""Physical, calibration, connectivity and trace-identity tests without user engineering files."""
import base64
from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
import tempfile
import unittest

from designlab.calibration import parse,calibrate,events
from designlab.api import operate
from designlab.board_link import route,length_mm,attach_checked
from designlab.interconnect import channels,interconnect,sections
from designlab.power import buck_scan,buck_transient,audio_paths,audio,radio_power
from designlab.review import Store
from simulation_agent import example
from verify_interaction import group
from verify_mixed import part,passive


def sample_board():
    g=group()
    b=dict(format='synthetic',copper={'F.Cu':35,'B.Cu':35},
           dielectrics=[dict(er=4.3,height_mm=1.2,material='FR4')],pads=[],segments=[],vias=[])
    for i in range(8):
        for start,end,x1,x2,net in [(('J1',str(i+1)),('R'+str(i),'2'),0,8,'alias'+str(i)),
               (('R'+str(i),'1'),('P1',str(i+4 if i<6 else i+5)),10,28,'net'+str(i+4))]:
            for (ref,n),x in ((start,x1),(end,x2)):
                b['pads'].append(dict(ref=ref,number=n,at=[x,i],net=net,layers=['F.Cu'],size=[.3,.3]))
            b['segments'].append(dict(net=net,start=[x1,i],end=[x2,i],width=.21,layer='F.Cu',source_id=net))
    return g,b


class Physical(unittest.TestCase):
    def test_t08_switching_and_boundary(self):
        m=dict(inductor='L9',model='TPS5450-Q1',output='E',upper=dict(value=10000),pins={'6':['GND','0']})
        g=dict(parts=[passive('L9','15uH','S','E'),passive('C6','68uF','E','0')])
        d=buck_scan(m,{})
        self.assertEqual(len(d['codes']),128)
        self.assertTrue(d['cases'][0]['metrics']['monotone'])
        self.assertIsNone(d['codes'][0]['output_V'])
        with self.assertRaises(ValueError):
            buck_transient(g,m,dict(code=0))
        r=buck_transient(g,m,{})
        self.assertEqual(r['checks'][0]['status'],'pass')
        self.assertNotIn('ripple_V',r['cases'][0]['metrics'])
        self.assertGreater(r['cases'][3]['metrics']['ripple_V'],.001)
        self.assertLess(abs(r['cases'][2]['metrics']['mean_V']-r['cases'][3]['metrics']['mean_V']),.001)

    def test_t09_separate_lines_and_reference(self):
        g,b=sample_board()
        options,gaps=channels(g,b)
        self.assertFalse(gaps)
        self.assertEqual(len(options),8)
        with self.assertRaises(ValueError):
            interconnect(options[0],{})
        d=interconnect(options[0],dict(return_model='ideal_plane'))
        self.assertAlmostEqual(d['totals']['length_mm'],26)
        self.assertLess(d['limit_error_V'],.001)
        self.assertGreater(d['delta_V'],d['limit_error_V'])
        self.assertIn('L0a0',d['cases'][1]['netlist'])
        self.assertNotIn('L0a0',d['cases'][0]['netlist'])
        d2=deepcopy(b)
        d2['segments'][0]['end']=[7,0]
        self.assertEqual(len(channels(g,d2)[0]),7)
        d2['dielectrics']=[]
        self.assertFalse(channels(g,d2)[0])
        self.assertAlmostEqual(length_mm(dict(start=[-1,0],mid=[0,1],end=[1,0])),math.pi)

    def test_t10_holdout_and_capture_metadata(self):
        def dataset(tau,voltage,name):
            content='time,voltage\n'+'\n'.join(f'{n},{voltage*math.exp(-n/tau):.13g}' for n in range(150))
            return parse(content.encode(),dict(time_unit='ms',value_unit='V',node='X',reference='B',condition=name))
        a=dataset(44,3.3,'fit')
        b=dataset(44,5,'separate')
        third=dataset(150,5,'changed load')
        with self.assertRaises(ValueError):
            calibrate(a,a,{})
        with self.assertRaises(ValueError):
            calibrate(a,dict(a,raw_sha256='altered'),{})
        result=calibrate(a,b,dict(r_ohm=1000),third)
        self.assertEqual(result['checks'][0]['status'],'pass')
        self.assertEqual(result['checks'][1]['status'],'fail')
        self.assertAlmostEqual(result['task']['capacitance_F'],44e-6)
        compare=calibrate(a,third,dict(align_s=.02))
        self.assertEqual(compare['status'],'fail')
        self.assertNotEqual(compare['cases'][1]['metrics']['rmse_V'],compare['cases'][1]['metrics']['aligned_rmse_V'])
        m=dict(time_unit='us',value_unit='logic',node='L',reference='G',condition='events')
        self.assertAlmostEqual(events(parse(b'0,0\n1,1\n2,0\n3,1',m))['frequency_Hz'],500000)
        with self.assertRaises(ValueError):
            parse(b'1,0\n2,1\n2,0',m)

    def test_audio_from_electrical_path_and_supply(self):
        g=dict(parts=[part('IC4','NS4150C',[(i+1,role,net) for i,(role,net) in enumerate([
                ('CTRL','mute'),('INP','ip'),('INN','in'),('VP','vcc'),('GND','GND'),('VOP','outp'),('VON','outn')])]),
                part('IC7','stream',[(1,'OUTP','left'),(2,'OUTN','right')]),
                passive('R100','30k','ip','p'),passive('R101','30k','in','n'),
                passive('C100','100nF','left','p'),passive('C101','100nF','right','n'),
                part('SP','load',[(1,'1','outp'),(2,'2','outn')])])
        module,=audio_paths(g)
        normal=audio(module,{})
        self.assertAlmostEqual(normal['cases'][0]['metrics']['power_W'],.04,delta=.001)
        self.assertEqual(normal['cases'][1]['metrics']['power_W'],0)
        self.assertTrue(audio(module,dict(amplitude_V=.7))['cases'][0]['metrics']['clip'])
        g['parts'].pop()
        self.assertFalse(audio_paths(g))
        m=dict(model='ME6211C33M5G-N',resistor=dict(ref='Rx',value=10),caps=[dict(value=1.2e-6)])
        d=radio_power(m,{})
        self.assertAlmostEqual(d['cases'][2]['metrics']['last_V'],3.1191,delta=1e-5)
        self.assertGreater(d['cases'][2]['metrics']['recovery_s'],0)

    def test_material_csv_and_run_records(self):
        with tempfile.TemporaryDirectory() as folder:
            s=Store(folder);g=example('filter')
            keys=[]
            for v in (3.3,5):
                data='\n'.join(f'{i},{v*math.exp(-i/10):.9g}' for i in range(40)).encode()
                info=operate('measurement',g,dict(file=base64.b64encode(data).decode(),
                    meta=dict(time_unit='ms',value_unit='V',condition='test',node='test',reference='ref')),s)
                keys.append(info['id'])
                self.assertEqual(sha256((s.folder/'raw'/(info['raw_sha256']+'.csv')).read_bytes()).hexdigest(),info['raw_sha256'])
            result=operate('run',g,dict(key='calibrate',params=dict(fit=keys[0],validation=keys[1])),s)
            self.assertEqual(result['status'],'pass')
            self.assertTrue(operate('result',g,dict(run=result['record']['id'],case=0),s)['waveform']['rows'])
