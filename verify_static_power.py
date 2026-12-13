"""Exercise static power accounting and GPIO independently of any user project."""
from unittest import TestCase
from copy import deepcopy
from designlab.static_dc import run
from designlab.static_plan import demo,plan
from verify_static_dc import graph,part,request


def mcu(ref='U1',role='GPIO2',net='Y'):
    return part(ref,'UNSUPPORTED','ESP32-WROOM-32D',role+' VDD33 GND',net+' 3V3 GND')


def set_gpio(g,mode,**values):
    d=plan(g)
    return {d['gpio_pins'][0]['key']:dict(mode=mode,**values)}


class TestBudget(TestCase):
    def test_upstream_no_double_counting(self):
        g=demo()
        a=request(g,edits={'U2':dict(params=dict(load_mA=8)),'U1':dict(params=dict(iq_mA=.1,drop=.2,limit_mA=30))})
        a['sources'].append(dict(net='VIN',volts=5,limit_mA=15))
        before=deepcopy(a)
        result=run(g,a)
        self.assertEqual(a,before)
        tree=result['power_tree']
        self.assertEqual(tree['roots'],['VIN'])
        self.assertAlmostEqual(tree['input_mW'],52.25)
        parent,child=tree['stages']
        self.assertAlmostEqual(parent['margin_mA'],4.55)
        self.assertEqual(child['path'],['VIN','3V3'])
        self.assertAlmostEqual(child['loss_mW'],52.25-3.3*10.35)
        self.assertAlmostEqual(child['input_mA'],10.45)
        self.assertAlmostEqual(child['margin_mA'],19.65)

    def test_missing_load_and_signal_no_false_total(self):
        g=demo()
        a=request(g)
        t=run(g,a)['power_tree']
        self.assertTrue(t['partial'])
        self.assertIsNone(t['input_mW'])
        self.assertEqual(t['unresolved'],['3V3'])
        a['sources'].append(dict(net='VIN',volts=5))
        t=run(g,a)['power_tree']
        self.assertIn('U2',t['stages'][0]['missing_ids'])
        g=graph(part('R','R','1k','A B','IN GND'))
        a=request(g,dict(IN=1))
        a['sources'][0]['role']='signal'
        t=run(g,a)['power_tree']
        self.assertIsNone(t['input_mW'])
        self.assertAlmostEqual(t['signal_mW'],1)

    def test_external_limit_and_capabilities(self):
        g=graph(part('R','R','1k','A B','IN GND'))
        a=request(g,dict(IN=5))
        a['sources'][0].update(limit_mA=3)
        r=run(g,a)
        self.assertEqual(r['alerts'][0]['severity'],'high')
        self.assertAlmostEqual(r['power_tree']['stages'][0]['margin_mA'],-2)
        for x in (-1,True,float('nan')):
            a['sources'][0]['limit_mA']=x
            with self.assertRaises(ValueError):run(g,a)

    def test_cascade_buck_ldo(self):
        g=graph(part('U1','BUCK','BUCK','VIN VOUT GND','VIN 5V GND'),
                part('U2','LDO','LM1117-3.3','IN OUT GND','5V 3V3 GND'),
                part('R1','R','330','1 2','3V3 GND'))
        a=request(g,edits={'U1':dict(params=dict(efficiency=80)),'U2':dict(params=dict(iq_mA=1))})
        a['sources'].append(dict(net='VIN',volts=12))
        t=run(g,a)['power_tree']
        self.assertEqual(t['stages'][-1]['path'],['VIN','5V','3V3'])
        self.assertAlmostEqual(t['input_mW'],5*11/.8,places=4)
        del a['edits']['U1']
        self.assertIn('5V',run(g,a)['power_tree']['unresolved'])

    def test_cycle_and_missing_regulator(self):
        g=graph(part('U1','LDO','LDO','VIN VOUT GND','3V3 5V GND'),
                part('U2','LDO','LDO','VIN VOUT GND','5V 3V3 GND'))
        with self.assertRaisesRegex(ValueError,'闭环'):run(g,request(g))


class TestGPIO(TestCase):
    def test_high_drive_accounts_for_supply(self):
        g=graph(mcu(),part('R1','R','320','1 2','Y GND'))
        a=request(g,edits={'U1':dict(params=dict(load_mA=20))})
        r=run(g,a|dict(gpio=set_gpio(g,'high',ohm=10,limit_mA=8)))
        self.assertAlmostEqual(r['gpio'][0]['mA'],10)
        self.assertAlmostEqual(r['gpio'][0]['loss_mW'],1)
        self.assertAlmostEqual(r['volts']['Y'],3.2)
        self.assertAlmostEqual(r['rails'][0]['mA'],30)
        self.assertEqual(r['alerts'][0]['severity'],'high')
        self.assertAlmostEqual(sum(r['modules'].values()),99)

    def test_open_drain_and_high_impedance(self):
        g=graph(mcu(),part('R1','R','10k','1 2','3V3 Y'))
        for mode in ('low','od_low','release','z'):
            r=run(g,request(g)|dict(gpio=set_gpio(g,mode)))
            self.assertFalse(r['complete'])
            self.assertAlmostEqual(r['rails'][0]['mA'],3300/10010 if mode in ('low','od_low') else 0)
            self.assertAlmostEqual(r['gpio'][0]['volts'],33/10010 if mode in ('low','od_low') else 3.3)
        g=graph(mcu())
        r=run(g,request(g)|dict(gpio=set_gpio(g,'release')))
        self.assertIsNone(r['gpio'][0]['volts'])

    def test_pin_constraints(self):
        g=graph(mcu(role='IO34'))
        with self.assertRaisesRegex(ValueError,'仅输入'):run(g,request(g)|dict(gpio=set_gpio(g,'high')))
        g=graph(mcu(),mcu('U2','IO7'))
        pins=plan(g)['gpio_pins']
        with self.assertRaisesRegex(ValueError,'多个 GPIO'):
            run(g,request(g)|dict(gpio={pins[0]['key']:dict(mode='low'),pins[1]['key']:dict(mode='high')}))
        with self.assertRaisesRegex(ValueError,'冲突'):
            run(g,request(g,dict(Y=3,**{'3V3':3.3}))|dict(gpio=set_gpio(g,'high')))
        for bad in [dict(stale=dict(mode='low')),set_gpio(g,'invalid'),set_gpio(g,'high',ohm=0)]:
            with self.assertRaises(ValueError):run(g,request(g)|dict(gpio=bad))

    def test_multirail_io(self):
        g=graph(part('U1','UNSUPPORTED','RP2040','GPIO7 IOVDD DVDD GND','Y 3V3 1V GND'),
                part('R1','R','320','1 2','Y GND'))
        p=plan(g)
        self.assertEqual(p['gpio_pins'][0]['supply'],'3V3')
        a=request(g,{'3V3':3.3})
        r=run(g,a|dict(gpio=set_gpio(g,'high')))
        self.assertAlmostEqual(r['rails'][0]['mA'],10)
        self.assertIn('U1',[row['id'] for row in r['missing']])
        with self.assertRaisesRegex(ValueError,'I/O'):run(g,request(g,{'1V':1})|dict(gpio=set_gpio(g,'high')))

    def test_led_reverse_bias_preserves_pin_order(self):
        g=graph(mcu(),part('R1','R','1k','P N','3V3 K'),part('D','LED','LED','A K','Y K'))
        old=deepcopy(g)
        r=run(g,request(g)|dict(gpio=set_gpio(g,'low')))
        self.assertTrue(any('反向偏置' in a['reason'] for a in r['alerts']))
        self.assertEqual(r['states']['D'],'off')
        self.assertEqual(g,old)
        r=run(g,request(g)|dict(gpio=set_gpio(g,'high')))
        self.assertFalse(any('反向偏置' in a['reason'] for a in r['alerts']))
