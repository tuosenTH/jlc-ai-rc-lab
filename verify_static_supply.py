"""Supply evidence tests use synthetic drawings, independent of the local study library."""
from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from designlab.api import operate
from designlab.static_dc import run
from designlab.static_loads import catalog, compare, resolve, suggest
from designlab.static_plan import plan
from designlab.static_profiles import profiles
from designlab.static_supply import sheet
from designlab.static_studies import Shelf
from verify_static_dc import graph, part, request
from verify_static_loads import chip, choice


def component(code, brand, roles, nets, numbers, ref='U7'):
    c = part(ref, 'UNSUPPORTED', code, roles, nets)
    c['pin_numbers'] = numbers.split()
    c['sourceMetadata'] = dict(mpn=code, manufacturer=brand)
    return c


def rp():
    return component('RP2040', 'Raspberry Pi', 'IOVDD IOVDD IOVDD IOVDD IOVDD IOVDD USB_VDD ADC_AVDD '
                     'VREG_IN VREG_VOUT DVDD DVDD GND GPIO2', 'P P P P P P P P P CORE CORE CORE GND OUT',
                     '1 10 22 33 42 49 48 43 44 45 23 50 57 4')


def charger():
    return component('LTH7R.', 'FM', 'CHRG GND VP BAT PROG', 'ST GND DC BAT SET', '1 2 4 3 5')


def pd():
    return component('CH224K', 'WCH', 'VP VBUS GND', 'A S GND', '1 8 11')


def hub(brand='WCH'):
    return component('CH334F', brand, 'V5 VDD33 GND', 'P P GND', '19 20 25')


def check(g, q, mode='active'):
    return operate('static_supply', g, dict(scenario=q, mode=mode))


class PinEvidence(TestCase):
    def test_exact_identifiers_and_microamp_units(self):
        p = component('MCP4017T-103E/LT', 'Microchip', 'VP VN B W', 'P GND GND TAP', '1 2 5 6')
        items = catalog(p)
        self.assertEqual([x['mA'] for x in items], [.045, .08, .0025, .005])
        self.assertEqual({x['test_V'] for x in items}, {5.5})
        self.assertTrue(all(x['partial'] and '电阻网络' in x['caution'] for x in items))
        self.assertEqual(resolve(p, items[0]['key']), items[0])
        p['sourceMetadata']['mpn'] = 'MCP4018T-103E/LT'
        self.assertFalse(catalog(p))
        with self.assertRaises(ValueError):
            resolve(p, items[0]['key'])

    def test_charge_pump_only_uses_legible_5v_table(self):
        p = component('XD7660', 'XINLUDA', 'VP GND VOUT', 'DC GND NEG', '8 3 5')
        self.assertEqual([x['mA'] for x in catalog(p)], [.08, .16])
        self.assertTrue(all(x['test_V'] == 5 and 'RL' in x['caution'] for x in catalog(p)))
        g = graph(p)
        point = run(g, request(g, {'DC': 5}, {'U7': choice(catalog(p)[0])}))
        self.assertNotIn('NEG', point['volts'])
        self.assertTrue(point['power_tree']['partial'])
        self.assertAlmostEqual(point['rails'][0]['mA'], .08)

    def test_hub_needs_common_supply_and_preserves_identity_caution(self):
        h = hub('')
        currents = catalog(h)
        self.assertEqual([x['mA'] for x in currents], [85, 42, 25, 21, 20, .3, .12, .4])
        self.assertTrue(all('厂商' in x['caution'] for x in currents))
        self.assertFalse(catalog(hub('Different')))
        h['nets'][0] = '5V'
        self.assertFalse(catalog(h))
        g = graph(h)
        q = request(g, {'P': 3.3, '5V': 5})
        self.assertIn('异网', ''.join(check(g, q)['rows'][0]['detail']['notes']))

    def test_never_auto_apply_reference_only_or_conflicting_records(self):
        for p in (hub(), rp(), charger()):
            for m in ('active', 'idle', 'sleep'):
                self.assertIsNone(suggest(catalog(p), m))
            for field, value in [('pending_roles', ['x']), ('review', {'replacement': 'x'})]:
                self.assertFalse(catalog(dict(p, **{field: value})))
        self.assertFalse(sheet(hub('OTHER')))
        self.assertFalse(catalog(pd()))

    def test_missing_reversed_nc_and_duplicate_pin_maps_stop_binding(self):
        for index in (0, 5, 7, 8, 9, 10, 12):
            for key, bad in [('pin_roles', 'unknown'), ('pin_numbers', '1' if index else '77'), ('nets', 'NC')]:
                p = rp()
                p[key][index] = bad
                self.assertEqual(catalog(p), [], (key, index))
        p = rp()
        p['sourceMetadata']['pins'] = [dict(name=r, number=n, nc=n == '45')
                                       for r, n in zip(p['pin_roles'], p['pin_numbers'])]
        self.assertFalse(catalog(p))
        p['sourceMetadata']['pins'][9].update(nc=False)
        self.assertTrue(catalog(p))
        p['sourceMetadata']['pins'][8].update(name='VREG_VOUT')
        self.assertFalse(catalog(p))

    def test_charge_programming_pin_and_scenario_resistor(self):
        p = charger()
        r = part('RSET', 'R', '5.1k', 'A B', 'SET GND')
        g = graph(p, r)
        opts = catalog(p)
        self.assertEqual([o['mA'] for o in opts], [.17, .5, .07, .038, .05])
        self.assertIn('不一致', opts[2]['caution'])
        q = request(g, {'DC': 5}, {'U7': choice(opts[0])})
        info = check(g, q)['rows'][0]['detail']
        self.assertEqual(info['prog']['ohm'], 5100.)
        self.assertIn('5100', info['notes'][0])
        result = run(g, q)
        self.assertAlmostEqual(result['rails'][0]['mA'], .17)
        self.assertNotIn('BAT', result['volts'])
        self.assertTrue(any(a.get('code') == 'load_condition' for a in result['alerts']))
        q['edits']['RSET'] = {'params': {'ohm': 10000}}
        self.assertFalse(any(a.get('code') == 'load_condition' for a in run(g, q)['alerts']))
        q['edits']['RSET'] = {'open': True}
        self.assertIsNone(check(g, q)['rows'][0]['detail']['prog'])


class PowerDomains(TestCase):
    def test_rp2040_linear_core_equivalent_counted_once(self):
        p = rp()
        g = graph(p, part('C1', 'C', '100n', 'A B', 'CORE GND'), part('RB', 'R', '3.3k', 'A B', 'P GND'))
        orig = deepcopy(g)
        options = catalog(p)
        self.assertEqual([x['mA'] for x in options], [12., 21., 10.4, 19.2])
        self.assertEqual(options[0]['components_mA'], {'DVDD': 9.4, 'IOVDD': 1.2, 'USB_VDD': 1.4})
        self.assertEqual({x['column'] for x in options}, {'avg_typ', 'avg_max'})
        q = request(g, {'P': 3.3})
        result = compare(g, dict(q, id='U7', keys=[x['key'] for x in options]))
        for point, expected in zip(result['cases'], [13., 22., 11.4, 20.2]):
            self.assertEqual(len(point['rails']), 1)
            self.assertAlmostEqual(point['rails'][0]['mA'], expected)
            self.assertTrue(any('平均' in a['reason'] for a in point['alerts']))
        q['edits']['U7'] = choice(options[0])
        self.assertNotIn('CORE', run(g, q)['volts'])
        rep = check(g, q)
        self.assertEqual(rep['counts']['partial'], 1)
        self.assertEqual(rep['rows'][0]['supply'], 'P')
        self.assertEqual(g, orig)
        self.assertEqual(plan(g)['revision'], q['revision'])

    def test_missing_domains_stay_none_and_split_supplies_have_no_sum(self):
        p = rp()
        p['nets'][6] = 'USB'
        self.assertFalse(catalog(p))
        g = graph(p)
        q = request(g, {'P': 3.3, 'USB': 3.3})
        detail = check(g, q)['rows'][0]['detail']
        self.assertEqual(detail['pins']['USB_VDD'], 'USB')
        self.assertEqual(len(detail['domains']), 5)
        self.assertIsNone(detail['domains'][2]['typ_mA']['USB_VDD'])
        self.assertIsNone(detail['domains'][3]['max_mA']['IOVDD'])
        self.assertEqual(detail['domains'][4]['max_mA']['DVDD'], 4.5)
        self.assertNotIn('supply', plan(g)['items'][0]['ports'])

    def test_renamed_nets_and_rebound_key(self):
        p = rp()
        saved = catalog(p)[0]
        p['nets'] = [{'CORE': 'V_OUT', 'P': 'RAIL', 'GND': 'RTN'}.get(n, n) for n in p['nets']]
        with self.assertRaises(ValueError):
            resolve(p, saved['key'])
        g = graph(p)
        q = request(g, {'RAIL': 3.3}, {'U7': choice(catalog(p)[0])})
        q['ground'] = 'RTN'
        self.assertAlmostEqual(run(g, q)['rails'][0]['mA'], 12.)

    def test_core_boundary_or_second_load_disables_folding(self):
        p = rp()
        g = graph(p)
        q = request(g, {'P': 3.3}, {'U7': choice(catalog(p)[0])})
        for bad in [dict(q, ground='CORE'), dict(q, sources=q['sources'] + [dict(net='CORE', volts=1.1)]),
                    dict(q, sources=[dict(net='P', volts=3.3, role='signal')])]:
            with self.assertRaises(ValueError):
                run(g, bad)
        for extra in [part('R1', 'R', '100k', 'A B', 'CORE GND'), part('C1', 'C', '1u', 'A B', 'CORE P')]:
            h = graph(p, extra)
            q = request(h, {'P': 3.3}, {'U7': choice(catalog(p)[0])})
            with self.assertRaisesRegex(ValueError, '其他支路'):
                run(h, q)
            self.assertFalse(operate('static_loads', h, q)['rows'][0]['options'])
        g['quarantine'] = {'nets': ['CORE']}
        with self.assertRaisesRegex(ValueError, '未确认连线'):
            run(g, request(g, {'P': 3.3}, {'U7': choice(catalog(p)[0])}))

    def test_bypass_candidates_are_not_summed_or_assumed_to_be_close(self):
        p = rp()
        cs = [part('C'+str(i), 'C', '100nF', 'P N', 'CORE GND') for i in range(10)]
        g = graph(p, *cs, part('CB', 'C', '1uF', 'N P', 'GND P'))
        q = request(g, {'P': 3.3})
        caps = check(g, q)['rows'][0]['detail']['bypass']
        self.assertTrue(caps[0]['found'])
        self.assertFalse(caps[1]['found'])
        self.assertEqual(len(caps[1]['caps']), 10)
        self.assertIn('未核实距离', caps[0]['note'])
        q['edits']['CB'] = {'open': True}
        self.assertFalse(check(g, q)['rows'][0]['detail']['bypass'][0]['found'])

    def test_board_match_requires_verified_pads_and_value(self):
        g = graph(rp(), part('C1', 'C', '1u', 'P N', 'CORE GND'))
        g['board_evidence'] = {'components': {'C1': {'value': '1000nF'}}, 'pins': {
            'U7': [dict(number='45', net='CORE', agrees=True)],
            'C1': [dict(net='CORE', agrees=True), dict(net='GND', agrees=True)]}}
        def matched():
            item = check(g, request(g, {'P': 3.3}))['rows'][0]
            return item['detail']['bypass'][1]['caps'][0]['pcb_match']
        self.assertTrue(matched())
        g['board_evidence']['components']['C1']['value'] = '10n'
        self.assertFalse(matched())
        g['board_evidence']['components']['C1']['value'] = '1u'
        g['board_evidence']['pins']['C1'][1]['agrees'] = False
        self.assertFalse(matched())

    def test_manual_binding_cannot_reuse_a_derived_key(self):
        p = rp()
        g = graph(p)
        for bad in [dict(choice(catalog(p)[0]), load=['P', 'GND']),
                    dict(choice(catalog(p)[0]), params={'load_mA': 12.01})]:
            with self.assertRaises(ValueError):
                run(g, request(g, {'P': 3.3}, {'U7': bad}))


class Coverage(TestCase):
    @staticmethod
    def fixture():
        return graph(pd(), part('RFEED', 'R', '1k', 'A B', 'A BUS'),
                     part('RSENSE', 'R', '10k', 'A B', 'BUS S'),
                     part('CIN', 'C', '1u', 'A B', 'A GND'))

    def test_shunt_series_current_never_becomes_chip_icc(self):
        g = self.fixture()
        q = request(g, {'BUS': 5.})
        r = check(g, q)
        sh = r['rows'][0]['detail']['shunt']
        self.assertEqual(sh['series']['ref'], 'RFEED')
        self.assertEqual(sh['sense']['ref'], 'RSENSE')
        self.assertEqual([round(x['resistor_mA'], 4) for x in sh['samples']], [1.76, 1.70, 1.64])
        self.assertAlmostEqual(sh['samples'][1]['resistor_mW'], 2.89)
        self.assertEqual(r['counts']['included'], 0)
        self.assertIsNone(r['rows'][0]['configured_mA'])
        self.assertFalse(run(g, q)['loads'])
        q['edits']['RFEED'] = {'params': {'ohm': 470.}}
        sh = check(g, q)['rows'][0]['detail']['shunt']
        self.assertAlmostEqual(sh['samples'][1]['resistor_mA'], 1700/470)
        self.assertEqual(g['parts'][1]['value'], '1k')

    def test_unknown_missing_and_ambiguous_paths_never_invent_shunt_current(self):
        for sources in [[dict(net='BUS', volts=2.7)], [dict(net='BUS', volts=5., role='signal')],
                        [dict(net='BUS', volts=5.), dict(net='A', volts=3.3)],
                        [dict(net='BUS', volts=5.), dict(net='BUS', volts=5.)]]:
            g = self.fixture()
            q = dict(request(g), sources=sources)
            info = check(g, q)
            self.assertFalse(info['rows'][0]['detail']['shunt']['samples'])
            if len(sources) == 2 and sources[0]['net'] == sources[1]['net']:
                self.assertFalse(info['solved'])
                self.assertTrue(info['blocked'])
        for extra in [part('RX', 'R', '100k', 'A B', 'A GND'), part('RZ', 'R', '10k', 'A B', 'S BUS')]:
            g = graph(*self.fixture()['parts'], extra)
            self.assertFalse(check(g, request(g, {'BUS': 5.}))['rows'][0]['detail']['shunt']['samples'])

    def test_direct_feed_only_for_automatic_loads(self):
        p = chip()
        g = graph(p, part('R1', 'R', '100', 'A B', '3V3 P'))
        q = request(g, {'3V3': 3.3})
        self.assertEqual(check(g, q)['counts']['ready'], 1)
        for sources in [[dict(net='P', volts=3.3)], [dict(net='3V3', volts=3.3, role='signal')],
                        [dict(net='3V3', volts=3.3, role='signal', series_ohm=47.)],
                        [dict(net='3V3', volts=3.4)]]:
            fail = dict(q, sources=sources)
            self.assertFalse(check(g, fail)['counts']['ready'])
            with self.assertRaisesRegex(ValueError, '典型值'):
                profiles(g, dict(revision=q['revision'], mode='modes', scenario=fail))
        r = check(g, dict(q, sources=[dict(net='P', volts=3.3)]))['rows'][0]
        self.assertEqual(r['feeds'][0]['steps'][0]['ref'], 'R1')
        self.assertFalse(r['suggested'])

    def test_switch_path_does_not_imply_test_voltage(self):
        p = chip(roles='VS GND', nets='3V3 RET')
        g = graph(p, part('Q3', 'M', 'NMOS', 'D G S', 'RET ENABLE GND'))
        q = request(g, {'3V3': 3.3}, {'Q3': dict(params=dict(state='on', ron=1.))})
        row = check(g, q)['rows'][0]
        self.assertIn('回流脚', row['reason'])
        self.assertEqual(row['returns'][0]['steps'][0]['ref'], 'Q3')
        self.assertEqual(row['state'], 'review')
        q['edits']['U1'] = choice(catalog(p)[0])
        used = check(g, q)['rows'][0]
        self.assertAlmostEqual(used['volts'], 3.29967)
        self.assertIn('测试电压', used['reason'])
        q['edits']['Q3']['params']['state'] = 'off'
        row = check(g, q)['rows'][0]
        self.assertFalse(row['returns'])
        self.assertEqual(row['state'], 'inactive')
        self.assertIsNone(row['included_mA'])

    def test_no_test_voltage_still_needs_a_power_boundary(self):
        p = chip('W25Q16JVSSIQ', 'WINBOND', 'VCC GND', 'A GND')
        g = graph(p, part('R2', 'R', '10k', 'P N', 'A P'))
        q = request(g, {'P': 3.3})
        self.assertIsNotNone(suggest(catalog(p), 'sleep'))
        self.assertEqual(check(g, q, 'sleep')['counts']['ready'], 0)
        with self.assertRaisesRegex(ValueError, '典型值'):
            profiles(g, dict(revision=q['revision'], mode='modes', scenario=q))

    def test_manual_open_or_missing_are_distinct(self):
        p, h = chip(), hub()
        g = graph(p, h, part('RZ', 'R', '10k', 'A B', '3V3 GND'))
        q = request(g, {'3V3': 3.3}, {'U1': dict(params=dict(load_mA=0.)), 'U7': dict(open=True)})
        old = deepcopy(q)
        report = check(g, q)
        self.assertEqual(q, old)
        self.assertEqual(report['counts']['included'], 1)
        self.assertEqual(report['rows'][0]['included_mA'], 0.)
        self.assertEqual(report['rows'][1]['state'], 'open')
        self.assertIsNone(report['rows'][1]['included_mA'])
        with self.assertRaises(ValueError):
            check(g, dict(q, revision='stale'))
        with self.assertRaises(ValueError):
            check(g, q, 'invalid')

    def test_library_offline_reopen_and_mode_sweep(self):
        from pathlib import Path
        from designlab.static_matrix import analyze
        p = rp()
        g = graph(p)
        q = request(g, {'P': 3.3})
        axis = dict(kind='evidence', target='U7', values=[o['key'] for o in catalog(p)])
        draft = profiles(g, dict(revision=q['revision'], scenario=q, mode='sweep', axes=[axis]))
        packet = {k: draft[k] for k in ('revision', 'cases', 'targets')}
        with TemporaryDirectory() as tmp, mock.patch('designlab.static_loads.research',
                                                    side_effect=AssertionError('unexpected network')):
            shelf = Shelf(Path(tmp)/'db.sqlite')
            entry = shelf.save(g, '分轨测试', '临时工况', packet)
            graph2, saved = shelf.load(entry['id'])
            data = analyze(graph2, saved['request'])
            self.assertEqual(data['summary']['before']['solved'], 4)
            for case in data['cases']:
                self.assertTrue(case['before']['partial'])
                self.assertIn('components_mA', case['before']['loads'][0]['evidence'])
            body = dict(scenario=saved['request']['cases'][0]['scenario'])
            proj = 'study:'+entry['id']
            self.assertEqual(operate('static_supply', shelf.project(proj, 'static_supply', body),
                                     dict(body, project=proj))['counts']['partial'], 1)
            with self.assertRaises(ValueError):
                shelf.project(proj, 'static_supply', dict(body, online=True))

    def test_mcp_read_only_supply_and_invalid_mode(self):
        import json
        from pathlib import Path
        from lab_control import Lab
        from rc_mcp import call
        with TemporaryDirectory() as tmp:
            lab = Lab(Path(tmp), Path(tmp))
            g = self.fixture()
            original = deepcopy(g)
            lab.projects['temp'] = (g, None)
            def audit(mode):
                data = dict(mode=mode, scenario=request(g, {'BUS': 5.}))
                return call(lab, 'rc_design', dict(project='temp', action='static_supply',
                                                    scenario=json.dumps(data)))
            result = audit('active')
            self.assertEqual(result['metrics']['total'], 1)
            self.assertEqual(result['task']['rows'][0]['detail']['shunt']['series']['ref'], 'RFEED')
            self.assertEqual(g, original)
            with self.assertRaises(ValueError):
                audit('something-else')

    def test_report_id_survives_json_integer_roundtrip(self):
        from designlab.static_profiles import scenario_digest
        g = self.fixture()
        a, b = request(g, {'BUS': 5.0}), request(g, {'BUS': 5})
        self.assertEqual(check(g, a)['scenario_key'], check(g, b)['scenario_key'])
        self.assertNotEqual(check(g, a)['scenario_key'], check(g, request(g, {'BUS': 5.00001}))['scenario_key'])
        self.assertNotEqual(scenario_digest([1.]), scenario_digest([True]))
        self.assertNotEqual(scenario_digest([1.]), scenario_digest(['1']))

    def test_domain_current_sweep_requires_manual_pair_or_evidence(self):
        p = rp()
        g = graph(p)
        q = request(g, {'P': 3.3}, {'U7': choice(catalog(p)[0])})
        axis = dict(kind='param', target='U7', param='load_mA', values=[2., 3.])
        req = dict(revision=q['revision'], mode='sweep', scenario=q, axes=[axis])
        with self.assertRaisesRegex(ValueError, '等效负载'):
            profiles(g, req)
        q['edits']['U7'] = dict(load=['P', 'GND'], params={})
        sweep = profiles(g, req)
        for i, c in enumerate(sweep['cases']):
            self.assertAlmostEqual(run(g, c['scenario'])['rails'][0]['mA'], 2.+i)
