"""Regression for event continuity, reproducible sweeps, MCU boundaries and signal direction."""
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch

from designlab.continuous import continuity,Continuous
from designlab.statistics import analyze
from designlab.protocol import frame
from designlab.firmware import load,execute,FLASH,RAM,EXLINK_SHA
from designlab.capture import capture,inputs
from designlab.live import Sessions
from designlab.review import Store
from designlab.api import operate
from simulation_agent import example
from verify_mixed import part,passive,HAS_CPU


def uf2():
    def block(n,data):
        return struct.pack('<8I',0x0A324655,0x9E5D5157,0x2000,FLASH+256*n,256,n,2,0xe48bff56)+data.ljust(476,b'\0')+struct.pack('<I',0x0ab16f30)
    return block(0,b'')+block(1,struct.pack('<II',RAM+0x2000,FLASH+0x109)+b'\x2a\x20\xfe\xe7')


def group():
    ps=[part('P1','RP2040',[(n if n<8 else n+1,'GPIO'+str(n-2),'net'+str(n)) for n in range(4,10)]+
                          [(11,'GPIO8','net10'),(12,'GPIO9','net11')])]
    # Physical pins GP2-7 are 4-9 inclusive.
    ps[0]['pin_numbers']=[str(i) for i in [4,5,6,7,8,9,11,12]]
    ps.extend(passive('R'+str(i),'33R','net'+str(i+4),'port'+str(i)) for i in range(8))
    ps.append(part('J1','header',[(i+1,str(i+1),'port'+str(i)) for i in range(8)],'TERMINAL'))
    return dict(parts=ps)


class Interaction(unittest.TestCase):
    def test_t02_pause_and_trigger(self):
        result=continuity({})
        self.assertEqual(result['status'],'pass')
        case=result['cases'][0]
        self.assertAlmostEqual(case['history'][0]['output_V'],1-math.exp(-1),delta=1e-5)
        self.assertAlmostEqual(case['history'][1]['output_V'],(1-math.exp(-1))*math.exp(-2),delta=1e-5)
        x=Continuous()
        a=x.advance(.0015,trigger=.4)
        self.assertTrue(a['metrics']['triggered'])
        self.assertAlmostEqual(a['metrics']['time_s'],-math.log(.6)*.001,delta=1e-6)
        self.assertTrue(x.advance(.003,0)['done'])

    def test_live_sessions_are_independent(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,RC_LAB_GENERATED_DIR=d):
            g=example('filter');s=Sessions()
            try:
                a=s.apply(g,dict(project='a',settings={},until_s=.001))
                b=s.apply(g,dict(project='b',settings=dict(input_V=2),until_s=.001))
                self.assertAlmostEqual(b['metrics']['output_V'],a['metrics']['output_V']*2,delta=.0001)
                with self.assertRaises(ValueError):
                    s.apply(g,dict(project='a',session=b['session'],serial=1,until_s=.002))
                done=s.apply(g,dict(project='a',session=a['session'],serial=1,until_s=.003,input_V=0))
                self.assertLess(done['replay_error_V'],1e-5)
                self.assertTrue(done['record']['id'])
                s.apply(g,dict(project='b',session=b['session'],stop=True))
            finally:
                s.close()

    def test_t04_distribution_and_replay(self):
        first=analyze({})
        failed=first['selected']
        self.assertTrue(first['counts']['fail'] and first['counts']['pass'])
        self.assertEqual(first['status'],'fail')
        self.assertEqual(analyze(dict(replay_index=failed['index']))['selected'],failed)
        self.assertNotEqual(first['samples'],analyze(dict(correlation=.8,temp_C=100))['samples'])
        self.assertTrue(all(x['metrics']['agrees'] for x in first['cases']))
        self.assertEqual(analyze(dict(c_pF=2000))['alternatives'],[])
        self.assertIsNone(analyze(dict(distribution='corners'))['confidence_95'])
        self.assertEqual(first['task']['limits'],analyze(dict(distribution='normal'))['task']['limits'])

    def test_protocol_normal_and_faulted(self):
        for protocol in ('UART','I2C','SPI'):
            for fault in ('none','negative','timeout','timing'):
                d=frame(dict(protocol=protocol,fault=fault))
                self.assertEqual(d['status'],'pass' if fault=='none' else 'fail',(protocol,fault))
                self.assertTrue(d['checks'][1]['status']=='pass')

    def test_invalid_architecture_and_image_holes(self):
        data=uf2()
        self.assertEqual(load(data,'uf2','RP2040')['entry'],FLASH+0x108)
        self.assertEqual(load(data[512+32:512+32+256],'bin','RP2040',FLASH+256)['entry'],FLASH+0x108)
        for wrong in (data[:-1],data[:512]+data[:512],data[:28]+bytes(4)+data[32:],
                      data[:512+32]+bytes(8)+data[512+40:]):
            with self.assertRaises(ValueError):
                load(wrong,'uf2','RP2040')
        with self.assertRaises(ValueError):
            load(data,'uf2','STM32')
        with self.assertRaises(ValueError):
            load(data,'elf','RP2040')

    @unittest.skipUnless(HAS_CPU,'rp2040js required')
    def test_external_image_and_breakpoint(self):
        with tempfile.TemporaryDirectory() as root:
            store=Store(root)
            info=operate('firmware',example('filter'),dict(name='fixture.uf2',target='RP2040',
                                        file=base64.b64encode(uf2()).decode()),store)
            self.assertFalse(info['is_exlink'])
            result=execute(uf2(),'uf2',dict(target='RP2040',steps=10,pc_break=FLASH+0x10a))
            self.assertEqual(result['state'],'breakpoint')
            self.assertEqual(result['last']['registers'][0],42)
            self.assertEqual(result['executed'],1)

    @unittest.skipUnless(HAS_CPU,'rp2040js required')
    def test_t07_external_to_gpio_only(self):
        g=group()
        port,=inputs(g)
        yes=capture(port,{})
        self.assertEqual(yes['status'],'pass')
        self.assertEqual(yes['expected'],yes['decoded'])
        self.assertEqual(yes['firmware']['reads'][3]['gpio'],4)
        self.assertGreater(yes['firmware']['instructions'],100)
        no=capture(port,dict(hz=1000000,phase=.01,c_pF=1000))
        self.assertEqual(no['status'],'fail')
        g['parts'][-1]['nets'][2],g['parts'][-1]['nets'][3]=g['parts'][-1]['nets'][3],g['parts'][-1]['nets'][2]
        self.assertEqual(capture(inputs(g)[0],{})['status'],'fail')
        g['parts'].pop(1)
        self.assertFalse(inputs(g))
