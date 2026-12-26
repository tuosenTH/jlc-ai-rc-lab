"""Independent DC oracles and negative tests for the pin lab. No online calls."""
import unittest
import base64
from copy import deepcopy
from unittest.mock import patch

from designlab.pin_lab import bind,example,solve,action
from designlab.pin_reader_ai import generate,ground,pages
from designlab.static_coverage import demo


def outputs(scene):
    return [r for r in solve(scene)['rows'] if r['role']=='输出']


class Pins(unittest.TestCase):
    def setUp(self):
        self.sc=example('buffer')
        self.c=self.sc['chips'][0]
        self.m=self.c['model']

    def test_high(self):
        y=outputs(self.sc)[0]
        self.assertEqual(y['state'],'H')
        self.assertAlmostEqual(y['volts'],5*(1/25+1/10000)/(1/25+2/10000))
        self.assertAlmostEqual(y['mA'],1000*(5-y['volts'])/25)

    def test_low(self):
        self.sc['sources']['A']=.8
        y=outputs(self.sc)[0]
        self.assertAlmostEqual(y['volts'],5/402)
        self.assertLess(y['mA'],0)

    def test_gap(self):
        self.sc['sources']['A']=1.4
        self.assertIsNone(outputs(self.sc)[0]['volts'])

    def test_disable(self):
        self.sc['sources']['OE#']=2
        del self.sc['sources']['A']
        y=outputs(self.sc)[0]
        self.assertEqual((y['state'],y['volts'],y['mA']),('Z',2.5,0))

    def test_float(self):
        self.sc['sources']['OE#']=5
        self.sc['resistors']=[]
        self.assertIsNone(outputs(self.sc)[0]['volts'])

    def test_supply(self):
        self.sc['sources']['VP']=4.49
        self.assertEqual(outputs(self.sc)[0]['state'],'?')

    def test_overdrive(self):
        self.sc['sources']['Y']=0
        with self.assertRaisesRegex(ValueError,'理想源'):
            solve(self.sc)

    def test_limit(self):
        self.sc['resistors']=[['Y','GND',1]]
        with self.assertRaisesRegex(ValueError,'电流限制'):
            solve(self.sc)

    def test_contention(self):
        c=deepcopy(self.c)
        c.update(ref='U2')
        c['nets']['2']='GND'
        self.sc['chips'].append(c)
        with self.assertRaisesRegex(ValueError,'争用'):
            solve(self.sc)

    def test_cascade(self):
        sc=example('gpio')
        sc['chips'][0]['ref']='MCU'
        sc['chips'][0]['nets']['3']='A'
        sc['sources'].pop('GND')
        del self.sc['sources']['A']
        self.sc['sources'].update(sc['sources'])
        self.sc['chips']+=sc['chips']
        self.sc['resistors'].append(['A','GND',1000])
        a,b=outputs(self.sc)
        self.assertEqual(a['state'],'H')
        self.assertAlmostEqual(b['volts'],3.3*1000/1010)
        sc['chips'][0]['mode']='开漏释放'
        self.assertEqual(outputs(self.sc)[0]['state'],'L')

    def test_missing_mode(self):
        s=example('gpio')
        s['chips'][0]['mode']='sleep'
        self.assertIsNone(outputs(s)[0]['volts'])

    def test_8ch(self):
        s=example('bus')
        self.assertEqual({r['name']:r['state'] for r in outputs(s)},
                         {'Y'+str(i):'H' if i%2 else 'L' for i in range(1,9)})
        s['sources']['OE2#']=3.3
        self.assertEqual([r['state'] for r in outputs(s)],['Z']*8)

    def test_switch(self):
        s=example('switch')
        self.assertAlmostEqual(outputs(s)[0]['volts'],125/25.052)
        s['sources']['ON']=0
        self.assertEqual(outputs(s)[0]['volts'],0)

    def test_ldo(self):
        self.m['outputs']['4']=dict(kind='ldo',inputs=[],target_V=3.3,drop_V=.2)
        self.m['supply']=[3,5]
        self.sc['sources']['VP']=3.4
        self.sc['resistors']=[['Y','GND',1000]]
        self.assertAlmostEqual(outputs(self.sc)[0]['volts'],3.2*1000/1025)

    def test_open_collector(self):
        s=example('open')
        self.assertAlmostEqual(outputs(s)[0]['volts'],5*20/4720)
        s['sources']['+']=1.4
        self.assertAlmostEqual(outputs(s)[0]['volts'],5)

    def test_bad_fields(self):
        for field in ['code','expression','netlist']:
            with self.subTest(field=field),self.assertRaises(ValueError):
                sc=deepcopy(self.sc)
                sc['chips'][0]['model']['outputs']['4'][field]='anything'
                solve(sc)

    def test_unknown_number(self):
        for x in [True,float('inf'),float('nan'),-2,0]:
            self.c['drive_ohm']=x
            with self.assertRaises(ValueError):
                solve(self.sc)

    def test_native_bind(self):
        g=demo()
        orig=deepcopy(g)
        r=bind(g,{'id':'U2'})
        self.assertEqual(g,orig)
        self.assertEqual(r['resistors'],[['5V','EN',10000]])
        self.assertIsNone(outputs(r)[0]['volts'])
        r['sources']['5V']=5
        self.assertAlmostEqual(outputs(r)[0]['volts'],5)

    def test_invalid_binding(self):
        g=demo()
        p=next(x for x in g['parts'] if x['ref']=='U2')
        p['pin_numbers'][0]='3'
        with self.assertRaises(ValueError):
            bind(g,{'id':'U2','draft':{'model':example('switch')['chips'][0]['model']}})

    def test_no_network(self):
        for req in [dict(ai=True),dict(consent=True),dict(ai=True,consent=True,project='study:1')]:
            with patch('designlab.pin_reader_ai.infer') as call,self.assertRaises(ValueError):
                generate(req)
            call.assert_not_called()

    def evidence(self):
        text='TEST123 OE# A GND Y VP 4.5 V 5.5 V 0.8 V 2 V 8 mA'
        self.m.update(mpn='TEST123',evidence=[[1,text]])
        return text

    def test_receipt(self):
        text=self.evidence()
        with patch('designlab.pin_reader_ai.infer',return_value=(self.m,'test')) as call:
            result=generate(dict(mpn='TEST123',text=text,ai=True,consent=True,secret='local'))
            self.assertEqual(result['model'],self.m)
            self.assertNotIn('secret',str(call.call_args))

    def test_fake_quote(self):
        text=self.evidence()
        with self.assertRaisesRegex(ValueError,'引'):
            ground(self.m,'TEST123',{'1':text[:-3]})

    def test_wrong_units(self):
        text=self.evidence().replace('8 mA','8 µA')
        self.m['evidence']=[[1,text]]
        with self.assertRaisesRegex(ValueError,'电流'):
            ground(self.m,'TEST123',{'1':text})

    def test_conversions(self):
        text=self.evidence().replace('8 mA','2-A').replace('0.8 V','800 mV')
        self.m.update(evidence=[[1,text]],limit_mA=2000)
        ground(self.m,'TEST123',{'1':text})

    def test_switch_limit(self):
        m=example('switch')['chips'][0]['model']
        text='TPS22918DBVR VIN GND ON CT QOD VOUT 5 V 0.5 V 1 V 5.5 V 2-A 52 mΩ IOUT = –200 mA'
        m.update(evidence=[[1,text]],limit_mA=2000)
        self.assertEqual(ground(m,m['mpn'],{'1':text})['limit_mA'],200)

    def test_no_rating_as_recommendation(self):
        text=self.evidence()+' Absolute Maximum Ratings'
        self.m['evidence']=[[1,text]]
        with self.assertRaisesRegex(ValueError,'绝对最大'):
            ground(self.m,'TEST123',{'1':text})

    def test_branch(self):
        self.sc['resistors']=[['Y','DIN',330],['DIN','GND',10000]]
        out=solve(self.sc)
        self.assertAlmostEqual(out['branches'][0]['vb'],5*10000/10355)
        self.assertAlmostEqual(out['branches'][1]['mA'],5000/10355)

    def test_static_source_handoff(self):
        from designlab.static_plan import plan
        g=demo()
        sc=dict(ground='GND',revision=plan(g)['revision'],gpio={},
                sources=[dict(net='5V',volts=5),dict(net='AUX',volts=0)])
        r=bind(g,dict(id='U2',static=sc))
        self.assertEqual(r['sources'],{'5V':5,'GND':0})
        self.assertAlmostEqual(outputs(r)[0]['volts'],5)
        sc['revision']='stale'
        with self.assertRaises(ValueError):
            bind(g,dict(id='U2',static=sc))

    def test_pdf(self):
        import fitz
        with fitz.open() as doc:
            for t in ['first','second']:
                doc.new_page().insert_text((80,80),t)
            pdf=base64.b64encode(doc.tobytes()).decode()
        self.assertEqual(pages(dict(pdf=pdf,pages=[2]))['pages'],{'2':'second'})
        with self.assertRaises(ValueError):
            pages(dict(pdf=pdf,pages=[3]))


if __name__=='__main__':
    unittest.main()
