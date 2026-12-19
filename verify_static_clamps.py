"""Public DC clamp fixtures. All application limits are scenario inputs unless stated."""
from copy import deepcopy
from unittest import TestCase

from designlab.dc_drawing import drawing
from designlab.static_clamps import demo, recognize, SHEETS
from designlab.static_dc import run
from designlab.static_plan import plan
from designlab.static_review import Review
from designlab.static_matrix import analyze, reading, differences
from designlab.static_profiles import profiles
from solver import solve_deck
from verify_static_dc import part, graph, request
from verify_static_power import mcu, set_gpio


def array(sku='C68987', reverse=False):
    p = deepcopy(demo()['parts'][0])
    p['sourceMetadata'].update(sku=sku, manufacturer=SHEETS[sku]['maker'])
    if reverse:
        for key in ('pin_numbers', 'pin_roles', 'nets', 'pins'):
            p[key].reverse()
    return p


def stim(g, v=5., rs=1000., net='A', rail=3.3):
    q = request(g, {'3V3': rail})
    q['sources'].append(dict(net=net, role='signal', series_ohm=rs, volts=v))
    return q


def test_cases(g, **values):
    d = plan(g)
    q = request(g, {'3V3': 3.3})
    args = dict(mode='protection', revision=d['revision'], scenario=q, probe=d['probes'][0]['key'],
                values=[0., 3.3, 5., -1.2], series_ohm=1000., limit_mA=1.)
    return profiles(g, {**args, **values})


class TestClampIdentity(TestCase):
    def test_two_verified_skus_and_unsorted_terminal_orders(self):
        for sku in SHEETS:
            for rev in (False, True):
                d = plan(graph(array(sku, rev)))
                r = d['items'][0]
                self.assertEqual(r['kind'], 'D_ARRAY')
                self.assertEqual(r['array']['sheet']['page'], 1)
                self.assertEqual(r['datasheet'], SHEETS[sku]['url'])
                self.assertEqual([p['mid'] for p in r['array']['paths']], ['A','B'])
                self.assertEqual([p['numbers'] for p in r['array']['paths']], [['1','6','2'],['4','3','5']])
                self.assertEqual(r['params'], {'vf': .7, 'ron': 1.})
                self.assertIn('假设', r['source'])

    def test_identity_conflicts_never_fall_back_to_name(self):
        for key, bad in [('sku','C123'), ('manufacturer','OTHER'), ('package','SOT-23'), ('mpn','BAV99'), ('datasheetUrl','https://example.org/other.pdf')]:
            p = array()
            p['sourceMetadata'][key] = bad
            self.assertIsNone(recognize(p))
            self.assertNotEqual(plan(graph(p))['items'][0]['kind'], 'D_ARRAY')
        for change in [dict(sku='C19267766'),dict(review='custom'),dict(generated=True),
                       dict(pending_roles=['1']),dict(pin_numbers=['1','1','3','4','5','6']),
                       dict(pin_roles=['K','A','3','4','5','6'])]:
            p = dict(array(), **change)
            self.assertIsNone(recognize(p))

    def test_pin_evidence_rejects_nc_bad_roles_and_duplicates(self):
        p = array()
        pins = [dict(name=str(i), number=str(i), nc=False) for i in range(1,7)]
        p['sourceMetadata']['pins'] = pins
        self.assertTrue(recognize(p))
        for change in [dict(nc=True),dict(name='K'),dict(number='2')]:
            p['sourceMetadata']['pins'] = [dict(pins[0], **change), *pins[1:]]
            self.assertIsNone(recognize(p))
        for bad in [[], {}, 8, ['x']*6]:
            p['sourceMetadata']['pins'] = bad
            self.assertIsNone(recognize(p))

    def test_assumption_ranges(self):
        g = graph(array())
        for name, bad in [('vf',0),('vf',5.01),('ron',.0009),('ron',1.01e6),('ron',False)]:
            q = stim(g)
            q['edits']['D1'] = dict(params={name:bad})
            with self.assertRaises(ValueError):
                run(g,q)

    def test_connector_hint_never_makes_a_drive(self):
        g = demo()
        d = plan(g)
        self.assertEqual(d['probes'][0]['connector'], 'J1')
        self.assertEqual(d['probes'][0]['net'], 'IN')
        self.assertTrue(all(x['net']=='3V3' for x in d['sources']))
        g['quarantine'] = dict(nets=['A'])
        self.assertFalse(any(p['mid']=='A' for p in plan(g)['probes']))


class TestConduction(TestCase):
    def test_high_clamp_uses_board_resistor_and_absorbing_supply(self):
        g = demo()
        q = stim(g,net='IN')
        initial = deepcopy((g,q))
        r = run(g,q)
        self.assertEqual(initial,(g,q))
        i = 1000/1034
        self.assertAlmostEqual(r['volts']['A'], 4+i/1000)
        self.assertAlmostEqual(r['volts']['IN'], 5-i)
        self.assertAlmostEqual(r['rails'][0]['mA'], -i)
        self.assertAlmostEqual(r['rails'][1]['mA'], i)
        self.assertIsNone(r['power_tree']['stages'][0]['margin_mA'])
        self.assertEqual(r['states']['D1'], '6→2')
        self.assertAlmostEqual(reading(r,dict(metric='clamp_mA',net='A')), i)
        self.assertEqual(r['arrays'][0]['known'],4)
        self.assertTrue(any(a.get('code')=='supply_sink' for a in r['alerts']))

    def test_negative_input_clamps_to_ground(self):
        g = demo()
        r = run(g,stim(g,-1.2,net='IN'))
        i = 500/1034
        self.assertEqual(r['states']['D1'],'1→6')
        self.assertAlmostEqual(r['volts']['A'], -.7-i/1000)
        self.assertAlmostEqual(r['rails'][1]['mA'], -i)
        self.assertGreater(r['rails'][1]['mW'], 0)
        self.assertAlmostEqual(r['rails'][0]['mA'],0.)
        self.assertFalse(any(a.get('code')=='supply_sink' for a in r['alerts']))

    def test_cutoff_has_zero_known_current_not_a_shunt(self):
        g = demo()
        for v in (0,1.65,3.3,4.,-.7):
            r = run(g,stim(g,v,net='IN'))
            self.assertEqual(r['states']['D1'],'off')
            self.assertEqual(reading(r,dict(metric='clamp_mA',net='A')),0.)
            self.assertEqual(reading(r,dict(metric='part_mW',id='D1')),0.)
            self.assertNotIn('Rarr',r['netlist'])
            self.assertNotIn('1e12',r['netlist'])
            self.assertAlmostEqual(r['volts']['A'],v)

    def test_unbiased_pair_is_unknown_and_other_pair_is_observable(self):
        g = demo()
        r = run(g,request(g,{'3V3':3.3}))
        self.assertNotIn('A',r['volts'])
        self.assertNotIn('A',r['node_map'])
        self.assertAlmostEqual(r['volts']['B'],0.)
        self.assertIsNone(reading(r,dict(metric='clamp_mA',net='A')))
        self.assertEqual(reading(r,dict(metric='clamp_mA',net='B')),0.)
        self.assertEqual(r['arrays'][0]['known'],2)
        self.assertIsNone(reading(r,dict(metric='part_mW',id='D1')))
        self.assertIn('D1',[v['id'] for v in r['missing']])

    def test_two_strings_with_opposite_drive_never_share_a_midpoint(self):
        g = graph(array('C19267766',True))
        q = stim(g)
        q['sources'].append(dict(net='B',volts=-1.2,role='signal',series_ohm=500.))
        r = run(g,q)
        self.assertEqual(r['states']['D1'],'6→2,4→3')
        self.assertAlmostEqual(reading(r,dict(metric='clamp_mA',net='A')),1000/1001)
        self.assertAlmostEqual(reading(r,dict(metric='clamp_mA',net='B')),500/501)
        self.assertAlmostEqual(reading(r,dict(metric='part_mW',id='D1')),sum(f['mW'] for f in r['flows']))
        self.assertIsNone(reading(r,dict(metric='branch_mA',id='D1')))

    def test_missing_rail_does_not_certify_a_channel(self):
        g = graph(array())
        q = stim(g)
        q['sources'].pop(0)
        r = run(g,q)
        self.assertEqual(r['arrays'][0]['known'],1)
        self.assertNotIn('3V3',r['volts'])
        self.assertIsNone(reading(r,dict(metric='clamp_mA',net='A')))

    def test_direct_ideal_overvoltage_is_blocked(self):
        g = graph(array())
        r = Review(g,stim(g,rs=0.))
        self.assertIsNone(r.result)
        self.assertIn('6→2',r.blocked)
        f = next(x for x in r.entries if x['code']=='array_direct')
        self.assertEqual(f['net'],'A')
        self.assertEqual(f['source'],SHEETS['C68987']['url'])
        self.assertTrue(Review(g,stim(g,v=3.,rs=0.)).result)

    def test_open_and_override_are_respected(self):
        g=graph(array())
        q=stim(g)
        q['edits']['D1']=dict(open=True)
        self.assertFalse(run(g,q)['arrays'])
        q['edits']['D1']=dict(params=dict(vf=.55,ron=5.))
        r=run(g,q)
        self.assertAlmostEqual(reading(r,dict(metric='clamp_mA',net='A')),1150/1005)

    def test_over_limit_alerts_include_document_basis(self):
        g=graph(array())
        r=Review(g,stim(g,v=6.,rs=3.))
        self.assertTrue(r.result)
        for code in ('array_power','array_limit','array_conduction'):
            f=next(f for f in r.entries if f['code']==code)
            self.assertIn('第 1 页',f['basis'])
            self.assertEqual(f['source'],SHEETS['C68987']['url'])
        r=run(g,stim(g,v=0.,rail=80.))
        self.assertTrue(any(x.get('code')=='array_limit' for x in r['alerts']))

    def test_power_conservation_at_source_resistor_port_and_clamp(self):
        g=demo()
        for v in (5.,-1.2,3.3,0.):
            r=run(g,stim(g,v,net='IN'))
            a=r['rails'][1]
            self.assertAlmostEqual(a['source_mW'],a['series_mW']+a['mW'])
            self.assertAlmostEqual(sum(x['mW'] for x in r['rails']),sum(f['mW'] for f in r['flows']))
            self.assertAlmostEqual(r['power_tree']['signal_mW'],a['mW'])
            self.assertLess(max(x['kcl_A'] for x in r['rails']),1e-9)

    def test_final_deck_replay_has_generated_nodes_and_signed_current(self):
        g=demo()
        r=run(g,stim(g,net='IN'))
        self.assertNotIn('→',r['netlist'])
        self.assertNotIn('3V3',r['netlist'])
        self.assertIn('Rsig1',r['netlist'])
        v=r['node_map']['A']
        out,_=solve_deck(r['netlist'].splitlines(),[v,'vs1#branch'])
        self.assertAlmostEqual(out[v][-1].real,r['volts']['A'])
        self.assertAlmostEqual(-1000*out['vs1#branch'][-1].real,r['rails'][1]['mA'])

    def test_drawing_routes_actual_package_pin_even_with_duplicate_rails(self):
        for rev in (True,False):
            g=graph(array('C68987',rev))
            r=run(g,stim(g))
            p=drawing(g,r)['parts'][0]
            self.assertEqual([p['pin_numbers'][i] for i in p['dc']['flow'][0]['arrow']],['6','2'])
            self.assertIsNone(reading(r,dict(metric='branch_mA',id='D1')))


class TestSourcesAndObservability(TestCase):
    def test_a_series_source_does_not_trigger_ideal_led_check(self):
        g=graph(part('D','LED','LED','A K','X GND'))
        q=request(g,{'X':5.})
        q['sources'][0].update(role='signal',series_ohm=1000.)
        r=Review(g,q)
        self.assertAlmostEqual(r.result['rails'][0]['mA'],3000/1000.01)
        self.assertNotIn('X',r.fixed)
        self.assertFalse(any(f['code']=='led_direct' for f in r.entries))

    def test_only_external_signals_accept_internal_resistance(self):
        g=demo()
        q=stim(g)
        for value in (-1, True, .0001, float('inf'), None, 10**400):
            q['sources'][1]['series_ohm']=value
            with self.assertRaises(ValueError):
                run(g,q)
        q=stim(g)
        q['sources'][1]['role']='power'
        with self.assertRaisesRegex(ValueError,'仅外部信号'):
            run(g,q)

    def test_signal_sink_reports_abs_current_margin(self):
        g=graph(part('R','R','1k','1 2','3V3 A'),part('C','C','1n','1 2','A GND'))
        q=stim(g,v=0.)
        q['sources'][1]['limit_mA']=1.
        r=run(g,q)
        s=next(s for s in r['power_tree']['stages'] if s['net']=='A')
        self.assertAlmostEqual(s['margin_mA'],-.65)
        self.assertAlmostEqual(s['series_mW'],1.65**2)
        self.assertTrue(any(a.get('code')=='signal_sink' for a in r['alerts']))

    def test_only_off_led_is_not_a_pullup(self):
        g=graph(mcu(),part('R','R','1k','1 2','3V3 N'),part('D','LED','LED','A K','Y N'))
        q=request(g)
        q['gpio']=set_gpio(g,'z')
        r=run(g,q)
        self.assertIsNone(r['gpio'][0]['volts'])
        self.assertNotIn('Y',r['volts'])
        self.assertNotIn('Y',r['node_map'])
        self.assertIn('Y',r['floating'])
        self.assertIn('D',[x['id'] for x in r['missing']])
        self.assertEqual(r['purposes'][0]['status'],'unknown')
        self.assertIsNone(reading(r,dict(metric='branch_mA',id='D')))

    def test_real_bias_survives_screening(self):
        for side,v in [('GND',0.),('3V3',3.3)]:
            g=graph(mcu(),part('R','R','10k','1 2',side+' Y'),part('D','LED','LED','A K','Y 3V3'))
            q=request(g)
            q['gpio']=set_gpio(g,'z')
            r=run(g,q)
            self.assertAlmostEqual(r['gpio'][0]['volts'],v,places=6)
            self.assertNotIn('Y',r['floating'])

    def test_resistive_island_between_off_junctions_stays_unknown(self):
        g=graph(part('D1','D','D','A K','A 3V3'),part('R','R','10k','1 2','A B'),
                part('D2','D','D','A K','GND B'))
        r=run(g,request(g))
        self.assertEqual(set(r['floating']),{'A','B'})
        self.assertNotIn('R',r['included'])
        self.assertAlmostEqual(r['rails'][0]['mA'],0.,places=6)

    def test_active_driver_keeps_node_determined(self):
        g=graph(mcu(),part('D','LED','LED','A K','Y 3V3'))
        q=request(g)
        q['gpio']=set_gpio(g,'low')
        self.assertAlmostEqual(run(g,q)['volts']['Y'],0.)


class TestProtectionProfiles(TestCase):
    def test_public_preview_driven_and_floating(self):
        g=demo()
        p=test_cases(g)
        r=analyze(g,dict(p,drawings=True))
        self.assertEqual(r['summary']['before']['solved'],5)
        self.assertEqual(r['summary']['before']['outside'],2)
        self.assertEqual(r['summary']['before']['targets'][1]['samples'],4)
        self.assertEqual(r['cases'][-1]['before']['checks'][1]['status'],'unknown')
        self.assertEqual(r['cases'][2]['before']['arrays'][0]['state'],'6→2')
        self.assertEqual(r['cases'][3]['before']['arrays'][0]['state'],'1→6')

    def test_unrelated_drives_preserved_and_selected_gpio_never_overridden(self):
        g=graph(array(),mcu(net='A'))
        q=request(g)
        before=deepcopy(q)
        p=test_cases(g,scenario=q)
        self.assertEqual(q,before)
        self.assertTrue(all(next(iter(c['scenario']['gpio'].values()))['mode']=='z' for c in p['cases']))
        q['gpio']=set_gpio(g,'high')
        with self.assertRaisesRegex(ValueError,'主动驱动'):
            test_cases(g,scenario=q)
        with self.assertRaisesRegex(ValueError,'边界源'):
            test_cases(g,scenario=stim(g))

    def test_bad_cases_and_voltage_sources_rejected(self):
        g=demo()
        for change in (dict(probe='invented'),dict(values=[]),dict(values=[1,1.]),dict(values=[False]),
                       dict(values=list(range(16))),dict(series_ohm=0),dict(include_float='true'),dict(limit_mA=-5)):
            with self.assertRaises(ValueError):
                test_cases(g,**change)
        q=request(g,{'3V3':3.3})
        q['edits']['R1']=dict(open=True)
        with self.assertRaisesRegex(ValueError,'串阻'):
            test_cases(g,scenario=q)

    def test_source_voltage_impedance_grid_and_reject_power_axis(self):
        g=demo()
        q=stim(g,net='IN')
        args=dict(mode='sweep',revision=q['revision'],scenario=q,
                  axes=[dict(kind='source',target='IN',values=[3.3,5.]),
                        dict(kind='source_ohm',target='IN',values=[50.,1000.])])
        p=profiles(g,args)
        self.assertEqual(len(p['cases']),4)
        r=analyze(g,dict(p,targets=[dict(metric='clamp_mA',net='A',max=1.)]))
        self.assertEqual(r['summary']['before']['outside'],1)
        self.assertAlmostEqual(r['cases'][2]['before']['checks'][0]['value'],1000/84)
        args['axes'][1]['target']='3V3'
        with self.assertRaisesRegex(ValueError,'外部信号'):
            profiles(g,args)

    def test_warning_with_numeric_change_is_still_same_warning(self):
        f=dict(code='operating',id='X',ref='U1',net='X',severity='high',key='old',reason='端口电流1.2 mA，已超出')
        a=dict(findings=[f],included=[],checks=[])
        b=dict(a,findings=[dict(f,reason='端口电流2.9 mA，已超出',key='new')])
        self.assertFalse(differences(a,b)['added'])
