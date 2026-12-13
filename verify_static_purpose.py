"""Purpose hypotheses must not be allowed to change solved electrical quantities."""
from copy import deepcopy
from pathlib import Path
from unittest import TestCase,mock
from circuit import parse_project
from designlab.api import operate
from designlab.static_plan import plan,demo
from designlab.static_dc import run
from verify_static_dc import graph,part,request


def zener():
    return graph(part('R1','R','1k','1 2','VIN OUT'),part('DZ1','ZENER','ZENER','A K','GND OUT'),
                 part('RL','R','10k','1 2','OUT GND'))


def point(g,vin,role,expect='auto',minimum=1):
    params=dict(vz=5.1)
    if minimum is not None:params.update(minimum_mA=minimum)
    a=request(g,dict(VIN=vin),dict(DZ1=dict(params=params)))
    return run(g,a|dict(purposes={'DZ1':dict(role=role,expect=expect)}))


class TestPurpose(TestCase):
    def test_zener_regulator_and_clamp_are_same_electrical_circuit(self):
        g=zener();before=deepcopy(g)
        self.assertEqual(plan(g)['purposes'][0]['suggested'],'regulate')
        a=point(g,3,'regulate');b=point(g,3,'clamp','standby')
        for key in ('netlist','flows','volts','rails','states'):self.assertEqual(a[key],b[key])
        self.assertEqual(a['purposes'][0]['status'],'mismatch')
        self.assertEqual(b['purposes'][0]['status'],'consistent')
        self.assertFalse(b['alerts'])
        self.assertEqual(g,before)
        self.assertEqual(point(g,3,'clamp','conduct')['purposes'][0]['status'],'mismatch')
        self.assertEqual(point(g,12,'clamp','standby')['purposes'][0]['status'],'mismatch')
        self.assertEqual(point(g,12,'clamp','conduct')['purposes'][0]['status'],'consistent')

    def test_breakdown_does_not_prove_minimum_current(self):
        g=zener()
        a=point(g,6,'regulate')['purposes'][0]
        self.assertEqual(a['actual'],'反向击穿')
        self.assertAlmostEqual(a['values']['IZ_mA'],.39,places=4)
        self.assertEqual(a['status'],'mismatch')
        self.assertEqual(point(g,12,'regulate',minimum=None)['purposes'][0]['status'],'unknown')
        self.assertEqual(point(g,12,'regulate')['purposes'][0]['status'],'consistent')
        self.assertEqual(point(g,3,'auto',minimum=None)['purposes'][0]['status'],'review')

    def test_bjt_bias_switch_and_missing_role(self):
        g=demo()
        a=request(g)
        self.assertEqual(plan(g)['purposes'][0]['suggested'],'unknown')
        amp=run(g,a|dict(purposes={'Q1':dict(role='amplifier')}))
        switch=run(g,a|dict(purposes={'Q1':dict(role='switch',expect='on')}))
        self.assertEqual(amp['netlist'],switch['netlist'])
        self.assertEqual(amp['purposes'][0]['status'],'consistent')
        self.assertEqual(switch['purposes'][0]['status'],'mismatch')
        g['parts'][6]['value']='2k'
        sat=run(g,request(g)|dict(purposes={'Q1':dict(role='switch',expect='on')}))
        self.assertEqual(sat['purposes'][0]['actual'],'饱和区')
        self.assertEqual(sat['purposes'][0]['status'],'consistent')

    def test_pnp_fixture_and_npn_fixture(self):
        for name,kind,lo,hi in [('BJT-PNP','PNP','sat','off'),('BJT-common-emitter','Q','off','sat')]:
            g=parse_project((Path('examples')/(name+'.eprj')).read_bytes())
            d=plan(g)
            item=d['purposes'][0]
            self.assertEqual(item['kind'],kind)
            for level,expected in [(0,lo),(5,hi)]:
                r=run(g,request(g,dict(IN=level,VCC=5)))
                self.assertEqual(r['states'][item['id']],expected)

    def test_ambiguous_led_is_not_expected_to_be_on(self):
        g=graph(part('R','R','1k','1 2','V A'),part('D','LED','LED','A K','A GND'))
        a=request(g,dict(V=1))
        self.assertEqual(run(g,a)['purposes'][0]['status'],'observed')
        b=run(g,a|dict(purposes={'D':dict(role='indicator',expect='on')}))
        self.assertEqual(b['purposes'][0]['status'],'mismatch')
        self.assertTrue(any(x['severity']=='high' for x in b['alerts']))

    def test_gpio_drive_and_bias_network(self):
        g=graph(part('Q1','Q','NPN','B C E','B C GND'),
            part('R1','R','20k','1 2','B 3V3'),part('R2','R','10k','1 2','B GND'),
            part('R3','R','1k','1 2','C 3V3'))
        self.assertEqual(plan(g)['purposes'][0]['suggested'],'amplifier')
        g['parts'][1]['nets'][1]='DRV'
        g['parts'].append(part('U1','UNSUPPORTED','ESP32','GPIO2 VP GND','DRV 3V3 GND'))
        g['nets'].append('DRV')
        self.assertEqual(plan(g)['purposes'][0]['suggested'],'switch')

    def test_unknown_settings_and_nonparticipating_devices(self):
        g=demo()
        for purpose in [dict(role='clamp'),dict(role='amplifier',expect='on'),dict(role='switch',expect='other'),
                        dict(role='switch',edited=True),dict(role=[])]:
            with self.assertRaises(ValueError):run(g,request(g)|dict(purposes=dict(Q1=purpose)))
        with self.assertRaises(ValueError):run(g,request(g)|dict(purposes=dict(stale={})))
        a=run(g,request(g,edits=dict(Q1=dict(open=True)))|dict(purposes=dict(Q1=dict(role='amplifier'))))
        self.assertEqual(a['purposes'][0]['status'],'unknown')

    def test_ai_has_only_fixed_features(self):
        g=graph(part('U99','UNSUPPORTED','LM358','IN+ IN- OUT VP GND','SECRET_IN Y Y 3V3 GND'))
        d=plan(g);req=dict(revision=d['revision'],id='U99')
        self.assertEqual(d['purposes'][0]['suggested'],'buffer')
        with mock.patch('astra_reader.choose',return_value=dict(selected='电压跟随',codex={})) as ai:
            with self.assertRaises(ValueError):operate('static_purpose',g,req)
            ai.assert_not_called()
            out=operate('static_purpose',g,req|dict(ai=True))
            self.assertEqual(out['role'],'buffer')
            prompt=ai.call_args.args[0]
            self.assertIn('direct_negative_feedback',prompt)
            for forbidden in ('SECRET_IN','3V3','U99','LM358'):self.assertNotIn(forbidden,prompt)
            self.assertEqual(plan(g),d)

    def test_catalog_zener_is_not_an_ordinary_diode(self):
        g=zener()
        g['parts'][1].update(kind='Z',value='C54930252',pin_numbers=['2','1'])
        d=plan(g)
        self.assertEqual(d['items'][1]['kind'],'ZENER')
        self.assertEqual(d['items'][1]['params']['vz'],5.1)
        self.assertIsNone(d['items'][1]['params']['minimum_mA'])
        r=run(g,request(g,dict(VIN=6),dict(DZ1=dict(params=dict(minimum_mA=1)))))
        self.assertAlmostEqual(r['purposes'][0]['values']['IZ_mA'],.39,places=4)

    def test_feedback_uses_actual_resistors_and_rejects_extra_branches(self):
        g=graph(part('U','UNSUPPORTED','LM358','IN+ IN- OUT VP GND','P N Y V GND'),
                part('RF','R','10k','1 2','Y N'),part('RI','R','20k','1 2','X N'))
        def case(edits=None):
            return run(g,request(g,dict(P=1.5,V=5,X=.5),edits)|dict(purposes={'U':dict(role='feedback')}))['purposes'][0]
        a=case()
        self.assertEqual(a['status'],'consistent')
        self.assertAlmostEqual(a['values']['ideal_V'],2)
        self.assertAlmostEqual(case(dict(RF=dict(params=dict(ohm=20000))))['values']['ideal_V'],2.5)
        g['parts'].append(part('R3','R','1k','1 2','N GND'))
        self.assertNotIn('ideal_V',case()['values'])

    def test_feedback_gain_deviation_does_not_change_solving(self):
        g=graph(part('U','UNSUPPORTED','LM358','IN+ IN- OUT VP GND','P N Y V GND'),
                part('RF','R','10k','1 2','Y N'),part('RI','R','20k','1 2','X N'))
        a=request(g,dict(P=1.5,V=5,X=.5),dict(U=dict(params=dict(gain=10))))
        automatic=run(g,a);manual=run(g,a|dict(purposes={'U':dict(role='feedback')}))
        self.assertEqual(automatic['netlist'],manual['netlist'])
        self.assertEqual(automatic['purposes'][0]['status'],'review')
        self.assertEqual(manual['purposes'][0]['status'],'mismatch')

    def test_follower_chain_separates_local_and_end_to_end_error(self):
        a=part('U1','UNSUPPORTED','LM358','IN+ IN- OUT VP GND','X A A V GND')
        b=part('U2','UNSUPPORTED','LM358','IN+ IN- OUT VP GND','P N Y V GND')
        g=graph(a,b,part('RF','R','10k','1 2','Y N'),part('RI','R','20k','1 2','A N'))
        d=run(g,request(g,dict(P=1.5,V=5,X=.5)))
        check=next(x for x in d['purposes'] if x['ref']=='U2')['values']
        self.assertAlmostEqual(check['chain_ideal_V'],2)
        self.assertAlmostEqual(check['ideal_V'],1.5+.5*(1.5-d['volts']['A']))
        self.assertAlmostEqual(check['chain_delta_V'],d['volts']['Y']-2)
        self.assertNotEqual(check['chain_delta_V'],check['delta_V'])
