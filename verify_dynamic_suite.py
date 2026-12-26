"""Release gates for replay, export, archive checks and real graph bindings."""
from copy import deepcopy
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from designlab.inventory import digest, source_revision
from designlab.static_coverage import demo
from verify_startup import fixture


class DynamicSuite(unittest.TestCase):
    def test_reject_ignored_timeline_drives_and_extra_reset(self):
        from designlab.dynamic_suite import examples,replay
        from designlab.firmware_timing import configure
        for name in ('transient','firmware'):
            spec=next(s for s in examples() if s['id']==name)
            spec['scenario']['events'][0]['changes']=[dict(kind='gpio',target='GP9',unit='logic',value=1)]
            with self.subTest(name=name), self.assertRaises(ValueError):
                replay(spec)
        releases=[dict(time_s=t,changes=[dict(kind='reset',target='RUN',value=1)]) for t in (0,1e-6)]
        with self.assertRaises(ValueError):
            configure({},None,releases,None)

    def test_summary_never_counts_unknown_or_incomplete_execution_as_solved(self):
        from designlab.dynamic_suite import summary
        records = [dict(project='P',status=x,needs={}) for x in ('attention','ready','future')]
        self.assertEqual(summary(records)['P']['blocked'],3)

    def test_hashed_csv_inputs_and_prediction_recomputed_from_usb_and_startup(self):
        from designlab.dynamic_suite import examples,replay
        from designlab.current_calibration import predicted_trace
        from designlab.scenario_timeline import prepare
        specs={s['id']:s for s in examples()}
        for key,col,method in [('usb','bus_A','hold'),('startup','input_A','linear')]:
            scene=specs[key]['scenario']
            reference=replay(specs[key])
            wf=reference['cases'][0]['waveform']
            p=dict(action=key,scenario=scene,scenario_revision=digest(scene),signal=col)
            rows,meta=predicted_trace(demo(),prepare(demo(),scene),p)
            self.assertEqual(len(rows),len(wf['rows']))
            self.assertAlmostEqual(rows[-1]['current_A'],wf['rows'][-1][wf['columns'].index(col)])
            self.assertEqual(meta['interpolation'],method)
            self.assertEqual(meta['scenario_revision'],reference['scenario_revision'])
            for bad in [p|dict(signal='time_s'),p|dict(scenario_revision='bad'),p|dict(action='current_calibration')]:
                with self.assertRaises(ValueError):
                    predicted_trace(demo(),prepare(demo(),scene),bad)
        linked=specs['usb-current']
        r=replay(linked)
        self.assertFalse(r['physical'])
        self.assertEqual(r['prediction']['scenario_revision'],digest(specs['usb']['scenario']))
        self.assertAlmostEqual(r['rmse_A'],.00005)
        self.assertEqual(len(r['coverage']['states']),6)
        bad=deepcopy(linked)
        bad['scenario']['events'][0]['state']='idle'
        with self.assertRaises(ValueError):
            replay(bad)
        bad=deepcopy(linked)
        bad['scenario']['calibration']['simulation']=[]
        with self.assertRaises(ValueError):
            replay(bad)
        bad=deepcopy(linked)
        bad['scenario']['calibration']['records'][1]['metadata']['supply_V']=4.5
        with self.assertRaises(ValueError):
            replay(bad)

    def test_routed_report_checks_pcb_and_channel_pin(self):
        from verify_physical import sample_board
        from designlab.interconnect import channels
        from designlab.dynamic_examples import scene
        from designlab.dynamic_suite import graph_file, replay
        g,b = sample_board()
        g.update(nets=['GND'],board_evidence=dict(sha256=digest(b),channels=channels(g,b)[0]))
        sc = scene(g,'port0','net4',3.3)
        sc['route'] = dict(board_sha256=digest(b),channel='PCB1',settings=dict(return_model='ideal_plane',
                           rise_ns=2,source_ohm=50,c_pF=10,pad_pF=2))
        spec = dict(id='custom-pcb',title='输入支路',action='routed_edge',scenario=sc,graph=digest(g),
                    project='测试工程',basis='local',needs={})
        with TemporaryDirectory() as d:
            f = graph_file(d,digest(g))
            f.parent.mkdir()
            f.write_text(json.dumps(g),'utf8')
            result = replay(spec,d)
            self.assertEqual(result['status'],'simulated')
            self.assertAlmostEqual(result['totals']['length_mm'],26)
            sc['route']['channel'] = 'PCB2'
            with self.assertRaises(ValueError):
                replay(spec,d)
            sc['route'].update(channel='PCB1', board_sha256='b'*64)
            with self.assertRaises(ValueError):
                replay(spec,d)

    def test_load_public_examples_and_proof_of_edited_replay(self):
        from designlab.dynamic_suite import examples, run_registered, replay
        keys = set()
        for spec in examples():
            if spec['id']=='firmware':
                from verify_mixed import HAS_CPU
                if not HAS_CPU:
                    continue
            with self.subTest(key=spec['id']):
                r = replay(spec)
                self.assertIn(r['status'],('simulated','compared','review'))
                self.assertTrue(r['cases'])
                if spec['id']=='startup':
                    edited = deepcopy(spec['scenario'])
                    edited['rails'][0]['cap_F']*=.5
                    via = run_registered(dict(id=spec['id'],scenario_json=json.dumps(edited),expected=digest(spec)))
                    self.assertNotEqual(via['scenario_revision'],r['scenario_revision'])
                    self.assertLess(via['peak_input_current'],r['peak_input_current'])
            keys.add(spec['id'])
        self.assertTrue({'corner-low','corner-cap','corner-load','s2p','line','transient'}<=keys)

    def test_replay_cannot_change_revision_or_read_an_arbitrary_path(self):
        from designlab.dynamic_suite import examples, replay, verify
        from designlab.api import operate
        with TemporaryDirectory() as folder:
            spec = next(x for x in examples() if x['id']=='startup')
            result = replay(spec, folder)
            self.assertGreater(result['peak_input_current'], .15)
            self.assertEqual(result['kind'], 'startup')
            verify(spec, result, folder)
            via_api = operate('dynamic_replay', None, dict(id='startup'))
            self.assertEqual(result['scenario_revision'], via_api['scenario_revision'])
            stale = deepcopy(spec)
            stale['scenario']['rails'][0]['cap_F']*=2
            with self.assertRaises(ValueError):
                verify(stale, result, folder)
            with self.assertRaises(ValueError):
                replay(spec | dict(graph='../../untrusted'),folder)
            with self.assertRaises(ValueError):
                operate('dynamic_replay', None, dict(id='../files'))
            with self.assertRaises(ValueError):
                operate('dynamic_replay', None, dict(id='startup', graph={}))
            with self.assertRaises(ValueError):
                operate('dynamic_replay', None, dict(id='startup', scenario_json='{}', expected='stale'))

    def test_offline_bundle_and_csv_evidence_are_self_contained(self):
        from designlab.dynamic_suite import examples, build, check_bundle
        specs = [x for x in examples() if x['id'] in ('startup','thermal','rf','usb','current')]
        self.assertEqual(len(specs), 5)
        unsafe = '</script><img src=x onerror=alert(1)>'
        specs[0]['title'] = unsafe
        with TemporaryDirectory() as d:
            out = Path(d)/'reports'
            manifest = build(specs, d, out)
            self.assertEqual(len(manifest['records']), 5)
            self.assertEqual(check_bundle(specs, d, out)['verified'], 5)
            html = (out/'index.html').read_text('utf8')
            self.assertNotIn(unsafe, html)
            self.assertNotIn('<script src=', html)
            self.assertIn('0.000', html)
            body = json.loads((out/'startup.json').read_text('utf8'))
            self.assertEqual(body['replay']['scenario']['revision'], body['revision'])
            rows = list(csv.reader((out/'startup-1.csv').read_text('utf-8-sig').splitlines()))
            self.assertEqual(len(rows), 1+len(body['cases'][0]['waveform']['rows']))
            self.assertIn('input_A', rows[0])
            self.assertTrue((out/'current-1.csv').exists())
            self.assertIn('rmse_A',json.loads((out/'current.json').read_text('utf8')))
            (out/'startup-1.csv').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                check_bundle(specs,d,out)

    def test_solved_blocked_and_overlapping_gaps_counted_once_each(self):
        from designlab.dynamic_suite import summary
        records = [dict(project='P', status='simulated', needs=dict(models=['a','b'], measurements=['capture'])),
                   dict(project='P', status='blocked', needs=dict(models=['x'], outside=['full wave'])),
                   dict(project='Q', status='review', needs={})]
        s = summary(records)
        self.assertEqual(s['P'], dict(total=2, solved=1, blocked=1, models=2, measurements=1, outside=1))
        self.assertEqual(s['Q']['solved'],1)

    def test_versioned_snapshot_and_passive_evidence_recomputed(self):
        from designlab.dynamic_suite import replay, graph_file
        g = demo()
        p = next(p for p in g['parts'] if p['ref']=='R1')
        sc = fixture(g)
        sc.pop('rails')
        sc['events'] = sc['events'][:1]
        sc['loads'] = [dict(net='EN',current_A=0)]
        sc['rf'] = dict(kind='series_part', part=p['id'], source_Z=50, load_Z=50, z0=50, input='5V',
                        output='EN', start_Hz=10, stop_Hz=1e8, ppd=10, edge_rise_s=1e-6,
                        stackup=dict(kind='fixture',conditions='test'))
        with TemporaryDirectory() as d:
            path = graph_file(d, digest(g))
            path.parent.mkdir()
            path.write_text(json.dumps(g), 'utf8')
            spec = dict(id='custom', title='隔离支路', action='rf', scenario=sc, graph=digest(g),
                        project='测试工程', basis='local', needs={})
            r = replay(spec,d)
            self.assertAlmostEqual(r['S21'][0][0],100/(10000+100),places=7)
            self.assertEqual(r['part_evidence']['ref'],'R1')
            p['value']='1k'
            path.write_text(json.dumps(g),'utf8')
            with self.assertRaises(ValueError):
                replay(spec,d)

    def test_no_performance_claim_when_missing_control_or_measurement(self):
        from designlab.dynamic_suite import replay
        sc = fixture()
        spec = dict(id='pending', action='startup', project='local', title='待核', scenario=sc,
                    graph='demo', basis='local', needs=dict(models=['EN']))
        del sc['rails'][0]['en_V']
        with TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                replay(spec,d)
            spec['expected_missing'] = ['en_V']
            r = replay(spec,d)
            self.assertEqual(r['status'], 'blocked')
            self.assertFalse(r['cases'])
            sc['revision'] = 'stale'
            with self.assertRaises(ValueError):
                replay(spec,d)


if __name__=='__main__':
    unittest.main()
