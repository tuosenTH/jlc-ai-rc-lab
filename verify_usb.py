"""USB workload fixtures. Packet counts never supply current parameters."""
from copy import deepcopy
import unittest

from designlab.experiments import run
from designlab.static_coverage import demo
from verify_scenario_timeline import scene


def fixture():
    device = dict(speed='FS', device_class='CDC', buffer_bytes=128)
    desc = dict(endpoints=[dict(address=129, type='bulk', max_packet=64)])
    host = dict(poll_frames=1, packets_per_frame=1, timeout_frames=2, payload_budget_bytes=64)
    traffic = [dict(state='enumeration', frames=2), dict(state='idle', frames=1),
               dict(state='periodic', frames=2, endpoint=129, bytes_per_frame=32),
               dict(state='full', frames=3, endpoint=129, bytes_per_frame=64),
               dict(state='suspend', frames=2), dict(state='resume', frames=1)]
    modes = {t['state']:dict(phy_A=.002,cpu_A=.003,dma_A=.001,peripheral_A=.004,external_A=.01)
             for t in traffic}
    modes['suspend'] = dict(phy_A=.0001, cpu_A=.0002, dma_A=0, peripheral_A=0, external_A=0)
    model = dict(rail_V=3.3, bus_V=5, conversion='buck', efficiency=.825, modes=modes,
                 source='fixed software example', conditions='test only; no actual current data')
    return device, desc, traffic, host, model


class Usb(unittest.TestCase):
    def test_fixed_packets_frames_and_current_integral(self):
        from designlab.usb_model import schedule, power_trace
        d, desc, traffic, host, model = fixture()
        result = schedule(d, desc, traffic, host)
        self.assertEqual(result['enumeration_time'], .002)
        self.assertEqual(result['transferred_bytes'], 256)
        self.assertEqual(result['frame_utilization'][3:8], [.5,.5,1,1,1])
        self.assertEqual(len(result['buffer_occupancy']), 11)
        power = power_trace(result, model)
        self.assertAlmostEqual(power['bus_current'][0], .018)
        self.assertAlmostEqual(power['device_current'][0], .01)
        self.assertAlmostEqual(power['charge_C'], 9*.001*.018+2*.001*.00024)
        self.assertEqual(power['state_current_A']['suspend']['dma_A'], 0)
        self.assertEqual(power['state_current_A']['full']['external_A'], .01)
        self.assertNotEqual(power['state_current_A']['full']['rail_A'], power['bus_current'][4])

    def test_nak_timeout_stall_clear_and_dma_overflow(self):
        from designlab.usb_model import schedule
        d, desc, traffic, host, _ = fixture()
        scripted = traffic[:1]+[dict(state='full', frames=4, endpoint=129, bytes_per_frame=64,
                                   responses=['NAK','NAK','STALL','ACK']),
                                dict(state='full', frames=1, endpoint=129, bytes_per_frame=0, clear_halt=True)]
        r = schedule(d, desc, scripted, host)
        self.assertEqual([e['response'] for e in r['endpoint_events']], ['NAK','NAK','STALL','STALL','ACK'])
        self.assertEqual(r['timeouts'], 1)
        self.assertEqual(r['overflow_bytes'], 128)
        self.assertEqual(r['buffer_occupancy'][-1], 64)
        self.assertEqual(r['status'], 'blocked')

    def test_speed_packet_boundaries_and_unknown_current(self):
        from designlab.usb_model import schedule, power_trace
        d, desc, traffic, host, model = fixture()
        desc['endpoints'][0]['max_packet'] = 512
        with self.assertRaises(ValueError):
            schedule(d, desc, traffic, host)
        r = schedule(d | dict(speed='HS'), desc, traffic, host | dict(payload_budget_bytes=512))
        self.assertEqual(r['frame_s'], .000125)
        self.assertAlmostEqual(r['enumeration_time'], .00025)
        for key in ('phy_A','dma_A','cpu_A','peripheral_A','external_A'):
            m = deepcopy(model)
            del m['modes']['full'][key]
            with self.assertRaisesRegex(ValueError, key):
                power_trace(r, m)
        del model['efficiency']
        with self.assertRaises(ValueError):
            power_trace(r, model)

    def test_host_cadence_and_explicit_self_powered_out(self):
        from designlab.usb_model import schedule, power_trace
        d, desc, traffic, host, model = fixture()
        desc['endpoints'][0]['address'] = 1
        t = traffic[:1]+[dict(state='periodic', frames=4, endpoint=1, bytes_per_frame=32, drain_bytes=64)]
        r = schedule(d, desc, t, host | dict(poll_frames=2))
        self.assertEqual(r['transferred_bytes'], 64)
        self.assertEqual([e['frame'] for e in r['endpoint_events']], [2, 4])
        self.assertAlmostEqual(power_trace(r, model | dict(conversion='self'))['bus_current'][0], .01)

    def test_capture_payload_and_versioned_workload(self):
        from designlab.capture import usb_traffic
        d, desc, traffic, host, model = fixture()
        capture = dict(status='pass', firmware=dict(image=dict(sha256='a'*64),
                       capture=dict(host=[1,2],port=[1,2],buffer=[1,2],payload=[129,128,130,128],
                                    actual_rate_Hz=1e5, status='pass',bit_errors=0)))
        t = usb_traffic(capture, 129, 64)
        self.assertEqual(t['packet_bytes'], [4])
        capture['firmware']['capture']['host'] = [1,0]
        with self.assertRaises(ValueError):
            usb_traffic(capture, 129, 64)
        g = demo()
        sc = scene(g)
        sc.update(states=[x['state'] for x in traffic],events=[],stop_s=.011,
                  usb=dict(device=d, descriptors=desc, host=host, current_model=model))
        i = 0
        for x in traffic:
            sc['events'].append(dict(time_s=i*.001,state=x['state'],source='host',
                                     traffic={k:v for k,v in x.items() if k not in ('state','frames')}))
            i += x['frames']
        r = run(g, 'usb', dict(scenario=sc))
        self.assertEqual(r['transferred_bytes'], 256)
        self.assertEqual(len(r['cases'][0]['waveform']['rows']), 12)
        self.assertEqual(r['kind'], 'usb')
        self.assertEqual(len(r['model_evidence']['sha256']), 64)
        del sc['usb']['current_model']
        partial = run(g, 'usb', dict(scenario=sc))
        self.assertEqual(partial['transferred_bytes'], 256)
        self.assertEqual(partial['status'], 'blocked')
        self.assertNotIn('bus_current', partial)

    def test_bus_voltage_mismatch_cannot_produce_a_current_result(self):
        d, desc, _, host, model = fixture()
        g = demo()
        sc = scene(g)
        sc.update(states=['enumeration'], events=[dict(state='enumeration',time_s=0,source='sim')],
                  stop_s=.001, usb=dict(device=d,descriptors=desc,host=host,current_model=model))
        sc['sources'][0]['volts'] = 4.7
        r = run(g, 'usb', dict(scenario=sc))
        self.assertEqual(r['status'], 'blocked')
        self.assertNotIn('bus_current', r)

    def test_reject_unscheduled_states_and_bad_descriptors(self):
        from designlab.usb_model import schedule
        d, desc, traffic, host, _ = fixture()
        for bad in (traffic[1:], traffic[:1]+[dict(state='resume',frames=1)], [],
                    traffic[:1]+[dict(state='full',frames=1,endpoint=130,bytes_per_frame=10)]):
            with self.assertRaises(ValueError):
                schedule(d, desc, bad, host)
        with self.assertRaises(ValueError):
            schedule(d, dict(endpoints=desc['endpoints']*2), traffic, host)


if __name__ == '__main__':
    unittest.main()
