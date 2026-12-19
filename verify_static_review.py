"""Operating review uses the original solver and only modifies isolated, re-derived trial copies."""
import json
from copy import deepcopy
from unittest import TestCase, mock

from designlab.api import operate
from designlab.static_plan import demo, plan
from designlab.static_dc import run
from verify_static_dc import graph, part, request
from verify_static_power import mcu, set_gpio
from verify_static_purpose import zener


def review(g, req):
    return operate('static_review', g, req)


def choose(report, code):
    return next(f for f in report['findings'] if f['code'] == code)


def trial(g, req, code):
    f = choose(review(g, req), code)
    return operate('static_trial', g, dict(req, finding=f['key']))


def switch_case():
    g = demo()
    q = request(g, edits={'U2': dict(params=dict(load_mA=8))})
    return g, dict(q, purposes={'Q1': dict(role='switch', expect='on')})


class TrialTests(TestCase):
    def test_bjt_changing_one_resistor_preserves_all_original_inputs(self):
        g, req = switch_case()
        before = deepcopy((g, req))
        result = trial(g, req, 'bjt_drive')
        self.assertEqual(before, (g, req))
        self.assertEqual(result['before']['netlist'], run(g, req)['netlist'])
        self.assertTrue(result['target_met'])
        self.assertEqual(result['change']['ohm'], 75000)
        self.assertEqual(result['scenario']['edits']['U2'], req['edits']['U2'])
        self.assertAlmostEqual(result['before']['values']['VCE_V'], 1.3)
        self.assertAlmostEqual(result['after']['values']['VCE_V'], .2)
        self.assertAlmostEqual(result['after']['values']['IC_mA'], 3.1)
        self.assertNotEqual(result['before']['netlist'], result['after']['netlist'])
        self.assertEqual(result['after']['netlist'], run(g, result['scenario'])['netlist'])

    def test_new_overload_is_not_hidden_by_target(self):
        g, req = switch_case()
        req['sources'][0]['limit_mA'] = 11
        result = trial(g, req, 'bjt_drive')
        self.assertTrue(result['target_met'])
        self.assertTrue(any(x['severity'] == 'high' for x in result['added']))
        self.assertIn('复核', result['summary'])

    def test_zener_sizing_only_for_continuous_regulation(self):
        g = zener()
        req = request(g, {'VIN': 6}, {'DZ1': dict(params=dict(vz=5.1, minimum_mA=1))})
        req['purposes'] = {'DZ1': dict(role='regulate')}
        result = trial(g, req, 'zener_bias')
        self.assertEqual(result['change']['ohm'], 510)
        self.assertAlmostEqual(result['before']['values']['IZ_mA'], .39, places=4)
        self.assertAlmostEqual(result['after']['values']['IZ_mA'], 1.25468, places=4)
        self.assertTrue(result['target_met'])
        req['sources'][0]['volts'] = 3
        self.assertEqual(review(g, req)['counts']['trials'], 0)
        req['purposes']['DZ1'] = dict(role='clamp', expect='standby')
        self.assertFalse(review(g, req)['findings'])

    def test_ambiguous_branch_is_not_auto_sized(self):
        g = zener()
        g['parts'].append(part('U1', 'UNSUPPORTED', 'SENSOR', 'VCC GND', 'OUT GND'))
        req = request(g, {'VIN': 6}, {'DZ1': dict(params=dict(vz=5.1, minimum_mA=1))})
        req['purposes'] = {'DZ1': dict(role='regulate')}
        r = review(g, req)
        self.assertNotIn('trial', choose(r, 'zener_bias'))
        self.assertEqual(r['missing'][0]['ref'], 'U1')

    def test_blocked_led_trial_does_not_invent_before_current(self):
        g = graph(part('LED1', 'LED', 'LED', 'A K', 'VIN GND'))
        req = request(g, {'VIN': 5})
        self.assertNotIn('trial', choose(review(g, req), 'led_direct'))
        req['led_limit_mA'] = 5
        saved = deepcopy((g, req))
        r = trial(g, req, 'led_direct')
        self.assertFalse(r['before']['solved'])
        self.assertFalse(r['before']['values'])
        self.assertTrue(r['target_met'])
        self.assertAlmostEqual(r['after']['values']['IF_mA'], 3000/620.01)
        self.assertEqual((g, req), saved)

    def test_other_blocker_prevents_false_success(self):
        g = graph(part('LED1', 'LED', 'LED', 'A K', 'VIN GND'),
                  part('D9', 'D', 'D', 'A K', 'VIN GND'))
        r = trial(g, request(g, {'VIN': 5}) | dict(led_limit_mA=5), 'led_direct')
        self.assertFalse(r['target_met'])
        self.assertFalse(r['after']['solved'])
        self.assertIn('D9', r['after']['blocked'])

    def test_limit_cannot_relax_original_rating_and_must_follow_scenario_resistor(self):
        led = part('LED1', 'LED', 'LED', 'A K', 'Y GND')
        led['ratings'] = {'current_A': .003}
        g = graph(led, part('R1', 'R', '1k', '1 2', '3V3 Y'))
        q = request(g) | dict(led_limit_mA=10)
        self.assertEqual(review(g, q)['counts']['trials'], 0)
        q['edits']['R1'] = dict(params=dict(ohm=100), group='new group')
        r = trial(g, q, 'led_current')
        self.assertEqual(r['change']['limit_mA'], 3)
        self.assertLessEqual(r['after']['values']['IF_mA'], 3)
        self.assertEqual(r['scenario']['edits']['R1']['group'], 'new group')

    def test_swap_led_keeps_gpio_polarity_and_requires_explicit_on(self):
        g = graph(mcu(), part('LED2', 'LED', 'LED', 'A K', 'Y X'),
                  part('R2', 'R', '1k', '1 2', '3V3 X'))
        req = request(g) | dict(gpio=set_gpio(g, 'low'))
        self.assertFalse(review(g, req)['counts']['trials'])
        req['purposes'] = {'LED2': dict(role='indicator', expect='on')}
        saved = deepcopy(g)
        r = trial(g, req, 'led_reverse')
        self.assertEqual(r['change']['kind'], 'swap')
        self.assertEqual(r['scenario']['gpio'], req['gpio'])
        self.assertAlmostEqual(r['before']['values']['VAK_V'], -3.3)
        self.assertAlmostEqual(r['after']['values']['IF_mA'], 1300/1010.01)
        self.assertTrue(r['target_met'])
        self.assertEqual(saved, g)

    def test_trial_key_is_bound_to_scenario_and_server_plan(self):
        g, req = switch_case()
        key = choose(review(g, req), 'bjt_drive')['key']
        forged = dict(req, finding=key, trial={'kind': 'resize', 'resistor': 'R4', 'ohm': 1})
        result = operate('static_trial', g, forged)
        self.assertEqual(result['change']['resistor'], 'R3')
        req['sources'][0]['volts'] = 3.2
        with self.assertRaisesRegex(ValueError, '不匹配'):
            operate('static_trial', g, dict(req, finding=key))
        g['parts'][2]['value'] = '4.7u'
        with self.assertRaisesRegex(ValueError, '刷新分区'):
            review(g, req)


class ReviewChecks(TestCase):
    def test_open_drain_vs_unknown_external_bias(self):
        g = graph(mcu())
        req = request(g) | dict(gpio=set_gpio(g, 'release'))
        r = trial(g, req, 'pullup')
        self.assertNotIn('node_V', r['before']['values'])
        self.assertAlmostEqual(r['after']['values']['node_V'], 3.3)
        self.assertTrue(r['target_met'])
        self.assertEqual(review(g, request(g) | dict(gpio=set_gpio(g, 'z')))['counts']['trials'], 0)
        g = graph(mcu(), part('R', 'R', '10k', '1 2', 'Y UNSELECTED'))
        r = review(g, request(g) | dict(gpio=set_gpio(g, 'release')))
        self.assertEqual(choose(r, 'pullup')['severity'], 'unknown')
        self.assertFalse(r['counts']['trials'])

    def test_gpio_threshold_checks_drive_and_received_voltage(self):
        g = graph(mcu(), part('R', 'R', '100', '1 2', 'Y GND'))
        req = request(g) | dict(gpio=set_gpio(g, 'high', limit_mA=5))
        pin = next(iter(req['gpio']))
        req['logic'] = {pin: dict(vil=.7, vih=3.1)}
        r = review(g, req)
        self.assertEqual(choose(r, 'logic_level')['severity'], 'high')
        self.assertTrue(any('引脚电流' in f['reason'] for f in r['findings']))
        req['logic'][pin]['vih'] = 3
        self.assertFalse(any(x['code'] == 'logic_level' for x in review(g, req)['findings']))
        for v in ({'vil': 1, 'vih': 1}, {'vil': .5}, {'vil': .5, 'vih': True}):
            with self.assertRaises(ValueError):
                review(g, req | {'logic': {pin: v}})

    def test_drive_conflict_reports_both_instances_without_results(self):
        g = graph(mcu(), mcu('U2', 'GPIO7'))
        pins = plan(g)['gpio_pins']
        req = request(g) | dict(gpio={p['key']: dict(mode=s) for p, s in zip(pins, ['low', 'high'])})
        r = review(g, req)
        f = choose(r, 'driver_conflict')
        self.assertEqual(set(f['ids']), {'U1', 'U2'})
        self.assertEqual(f['net'], 'Y')
        self.assertFalse(r['solved'])
        self.assertFalse(r['rails'])
        req['gpio'] = {p['key']: dict(mode='od_low') for p in pins}
        r = review(g, req)
        self.assertTrue(r['solved'])
        self.assertNotIn('driver_conflict', {x['code'] for x in r['findings']})

    def test_missing_supply_source_and_duplicate_ideal_sources(self):
        g = graph(part('R', 'R', '1k', 'P N', 'V GND'))
        q = request(g, {'V': 3})
        q['sources'].append({'net': 'V', 'volts': 5})
        r = review(g, q)
        self.assertEqual(choose(r, 'driver_conflict')['net'], 'V')
        self.assertFalse(r['solved'])
        self.assertFalse(review(g, dict(q, sources=[]))['solved'])

    def test_comp_release_and_existing_pullup(self):
        comp = part('U', 'UNSUPPORTED', 'LM393', 'IN+ IN- OUT VP GND', 'X Z Y 3V3 GND')
        g = graph(comp)
        req = request(g, {'X': 2, 'Z': 1, '3V3': 3.3})
        result = trial(g, req, 'pullup')
        self.assertTrue(result['target_met'])
        self.assertAlmostEqual(result['after']['values']['output_V'], 3.3)
        g = graph(comp, part('R', 'R', '3k', 'P N', 'Y 3V3'))
        r = review(g, request(g, {'X': 2, 'Z': 1, '3V3': 3.3}))
        self.assertNotIn('pullup', {x['code'] for x in r['findings']})

    def test_opamp_swing_depends_on_role_not_voltage_alone(self):
        g = graph(part('U', 'UNSUPPORTED', 'LM358', 'IN+ IN- OUT VP GND', 'P N Y V GND'))
        req = request(g, dict(P=2, N=1, V=5))
        r = review(g, req | dict(purposes={'U': dict(role='feedback')}))
        self.assertEqual(choose(r, 'feedback')['id'], 'U')
        self.assertTrue(any('摆幅' in f['reason'] for f in r['findings']))
        c = review(g, req | dict(purposes={'U': dict(role='comparator', expect='high')}))
        self.assertFalse(c['counts']['risk'])
        self.assertEqual(r['rails'], c['rails'])

    def test_mos_gate_and_disabled_path(self):
        g = graph(part('Q', 'M', '2N7002', 'G D S', 'A D GND'), part('R', 'R', '1k', 'P N', 'D 3V3'))
        self.assertEqual(choose(review(g, request(g)), 'gate_bias')['net'], 'A')
        g = graph(*g['parts'], part('RG', 'R', '47k', '1 2', 'A GND'))
        self.assertNotIn('gate_bias', {x['code'] for x in review(g, request(g))['findings']})
        req = request(g, edits=dict(RG=dict(open=True)))
        self.assertEqual(choose(review(g, req), 'gate_bias')['ref'], 'Q')

    def test_ratings_use_terminal_difference_and_scenario_resistance(self):
        cap = part('C1', 'C', '1u', 'P N', 'LOW HIGH')
        cap.update(positive_pin='1', ratings=dict(voltage_V=3.5))
        resistor = part('R1', 'R', '1k', 'P N', 'HIGH LOW')
        resistor['ratings'] = {'power_W': .02}
        g = graph(cap, resistor, part('R2', 'R', '10k', 'P N', 'HIGH GND'))
        req = request(g, {'LOW': 2, 'HIGH': 5}, dict(R1=dict(params=dict(ohm=100))))
        r = review(g, req)
        self.assertEqual(choose(r, 'cap_reverse')['id'], 'C1')
        violations = [f for f in r['findings'] if f['code'] == 'over_limit']
        self.assertEqual([x['id'] for x in violations], ['R1'])
        self.assertIn('0.09 W', violations[0]['reason'])

    def test_voltage_checked_even_when_current_unknown(self):
        p = part('U', 'UNSUPPORTED', 'W25Q16JVSSIQ', 'VCC GND', 'V GND')
        p['sourceMetadata'] = dict(manufacturer='WINBOND')
        g = graph(p)
        r = review(g, request(g, dict(V=5)))
        self.assertEqual(r['counts']['missing'], 1)
        self.assertEqual(choose(r, 'absolute_supply')['severity'], 'critical')
        self.assertTrue(choose(r, 'supply_high')['source'].startswith('https://'))
        r = review(g, request(g, dict(V=-1)))
        self.assertEqual(choose(r, 'supply_reversed')['severity'], 'critical')

    def test_ai_is_opt_in_and_does_not_receive_user_text_or_numbers(self):
        g, req = switch_case()
        req['edits']['U2']['group'] = 'NEVER_SEND'
        with mock.patch('astra_reader.choose', return_value=dict(selected=None, codex={})) as ai:
            f = choose(review(g, req), 'bjt_drive')
            args = req | dict(finding=f['key'])
            with self.assertRaises(ValueError):
                operate('static_review_ai', g, args)
            ai.assert_not_called()
            r = operate('static_review_ai', g, args | {'ai': True})
            self.assertIsNone(r['advice'])
            payload = str(ai.call_args)
            for word in ('NEVER_SEND', 'Q1', 'R3', '3V3', '75000', '130000', 'LM1117'):
                self.assertNotIn(word, payload)
            self.assertIn('放大区', payload)

    def test_mcp_can_read_and_trial_without_writing(self):
        from lab_control import solve
        from rc_mcp import TOOLS
        g, req = switch_case()
        for name in ('static_review', 'static_trial'):
            self.assertIn(name, TOOLS['design'][1]['action']['enum'])
        def call(action, params):
            return solve(dict(graph=g, action='design', args=dict(action=action, scenario=json.dumps(params))))
        r = call('static_review', req)
        key = r['task']['findings'][0]['key']
        other = call('static_trial', dict(req, finding=key))
        self.assertTrue(other['metrics']['target_met'])
        self.assertIn('netlist', other['static_result']['after'])
        self.assertNotIn('netlist', other['task']['after'])


    def test_pulldown_is_not_counted_as_a_released_high(self):
        g = graph(mcu(), part('R1', 'R', '100', 'P N', 'Y GND'))
        pin = plan(g)['gpio_pins'][0]['key']
        req = request(g) | dict(gpio={pin: dict(mode='release')}, logic={pin: dict(vil=.8, vih=2.)})
        r = review(g, req)
        self.assertEqual(choose(r, 'logic_level')['net'], 'Y')
        self.assertNotIn('trial', choose(r, 'pullup'))

    def test_no_trial_when_roles_unverified(self):
        p = part('LED1', 'LED', 'LED', 'A K', '3V3 GND')
        p['pending_roles'] = ['1', '2']
        g = graph(p)
        q = request(g) | dict(led_limit_mA=5)
        r = review(g, q)
        self.assertIn('pin_unknown', {f['code'] for f in r['findings']})
        self.assertEqual(r['counts']['trials'], 0)

    def test_offline_report_escapes_drawing_text_and_includes_replay(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from tools.static_review_report import create
        g, req = switch_case()
        r = review(g, req)
        f = choose(r, 'bjt_drive')
        r['trials'] = {f['key']: trial(g, req, 'bjt_drive')}
        r['warnings'].append('</script><script>window.unsafe=1</script>')
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'review.json'
            dest = Path(folder) / 'report.html'
            path.write_text(json.dumps(r), encoding='utf8')
            create([path], dest)
            page = dest.read_text('utf8')
            self.assertNotIn('<script>window.unsafe', page)
            self.assertIn('75 kΩ', page)
            self.assertIn('试算副本', page)
            self.assertIn('Content-Security-Policy', page)
            path.write_text('{}', encoding='utf8')
            with self.assertRaisesRegex(ValueError, '缺少审查记录'):
                create([path], dest)

    def test_ai_choice_accepts_only_predefined_advice(self):
        from designlab.static_review import ADVICE
        g, req = switch_case()
        f = choose(review(g, req), 'bjt_drive')
        for selected in (ADVICE['bjt_drive'][1], 'arbitrary text'):
            with mock.patch('astra_reader.choose', return_value=dict(selected=selected, codex={'option': 'A'})):
                r = operate('static_review_ai', g, req | dict(ai=True, finding=f['key']))
            self.assertEqual(r['advice'], selected if selected == ADVICE['bjt_drive'][1] else None)
            self.assertNotIn('change', r)
