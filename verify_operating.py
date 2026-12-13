"""Operating-condition tests: intentionally bad operating points must remain visible and unchanged."""
from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest import TestCase

from designlab.api import operate
from designlab.inventory import digest,identity
from designlab.operating import identify,evaluate,from_nets,preflight,check_loads
from designlab.operating_limits import validate
from designlab.operating_bench import run as bench
from designlab.review import Store
from solver import run


def component(ref,kind,roles,nets,mpn='',manufacturer='',**kw):
    return dict(id='id'+ref,ref=ref,kind=kind,nets=nets,pin_roles=roles,value=mpn,
        pin_numbers=[str(i+1) for i in range(len(nets))],sourceMetadata=dict(mpn=mpn,manufacturer=manufacturer),
        unresolved=[],pending_roles=[],**kw)


def codes(results):
    return {r['code'] for r in results}


def shunt():
    parts=[component('R1','R',['P','N'],['vin','out'],'1k'),
           component('DZ1','Z',['A','K'],['gnd','out'],'C54930252'),
           component('R2','R',['P','N'],['out','gnd'],'10k')]
    return dict(parts=parts,nets=['vin','out','gnd'],issues=[],erc=[],wires=[],source_sha256='1'*64)


def monitor():
    return component('U8','UNSUPPORTED',['VS','GND','VBUS'],['v','ret','sense'],'INA226AIDGST','TI')


class WorkingPoints(TestCase):
    def test_user_conditions_do_not_relax_known_maximum(self):
        spec=identify(monitor(),{'absolute_max_V':127,'supply_max_V':110})
        self.assertEqual(spec['limits']['absolute_max_V'],6)
        rail=from_nets(spec,[0],{'v':[6.3],'ret':[0],'sense':[12]})
        self.assertIn('absolute_supply',codes(rail))
        self.assertIn('supply_high',codes(rail))
        self.assertNotIn('bus_range',codes(rail))
        self.assertEqual(rail[0]['severity'],'critical')

    def test_voltage_is_differential_and_negative_supply(self):
        spec=identify(monitor())
        self.assertEqual(from_nets(spec,[0],dict(v=[6.4],ret=[3.1],sense=[27])),[])
        results=from_nets(spec,[0],dict(v=[4.8],ret=[2.2],sense=[39]))
        self.assertEqual(codes(results),{'supply_low','bus_range'})
        self.assertAlmostEqual(results[0]['measurement']['samples']['voltage'],2.6)
        self.assertIn('supply_reversed',codes(from_nets(spec,[0],dict(v=[0],ret=[3.3]))))

    def test_startup_and_shutdown_are_separate(self):
        spec=identify(monitor())
        sample=evaluate(spec,[0,.01,.1],dict(voltage=[0,2.1,3.3]))
        self.assertEqual(sample[0]['severity'],'review')
        self.assertIn('起始阶段',sample[0]['reason'])
        spec=identify(monitor(),{'start_s':.05})
        self.assertFalse(evaluate(spec,[0,.01,.1],dict(voltage=[0,2.1,3.3])))
        self.assertIn('absolute_supply',codes(evaluate(spec,[0,.01,.1],dict(voltage=[6.3,2.1,3.3]))))
        self.assertIn('empty_window',codes(evaluate(spec,[0,.01],dict(voltage=[1,2]))))
        x=bench('ldo',dict(enable='off',purpose='off',vin_V=3.0))
        self.assertFalse(x['operating'])
        self.assertIn('disabled',codes(bench('ldo',dict(enable='off',vin_V=4.2))['operating']))

    def test_zener_current_voltage_and_intended_clamp(self):
        low=bench('zener',dict(vin_V=6))
        self.assertIn('zener_starved',codes(low['operating']))
        self.assertAlmostEqual(low['observed']['current'],.000489,delta=2e-6)
        self.assertFalse(bench('zener',dict(vin_V=12))['operating'])
        self.assertFalse(bench('zener',dict(vin_V=3,purpose='clamp'))['operating'])
        self.assertIn('zener_forward',codes(bench('zener',dict(vin_V=-2))['operating']))

    def test_empty_functional_window_never_hides_hard_limits(self):
        envelope=identify(monitor(),dict(start_s=5,mode='off'))
        findings=evaluate(envelope,[0,1],dict(voltage=[6.3,0]))
        self.assertEqual(codes(findings),{'empty_window','absolute_supply'})
        self.assertEqual(findings[0]['severity'],'critical')
        dz=identify(shunt()['parts'][1],dict(start_s=3,mode='clamp',power_W=.02))
        self.assertEqual(codes(evaluate(dz,[0],dict(voltage=[5],current=[.01]))),{'empty_window','zener_power'})

    def test_user_requirements_tighten_known_limits(self):
        z=component('D1','ZENER',['A','K'],['0','out'],'BZX84-C5V1','Nexperia')
        spec=identify(z,dict(vz_max_V=5.15))
        self.assertIn('zener_high',codes(evaluate(spec,[0],dict(voltage=[5.2],current=[.005]))))
        reg=component('U2','LDO',['VIN','GND','OUT'],['in','g','out'],'ME6210A33M3G','MICRONE')
        s=identify(reg,dict(drop_V=.3,output_min_V=3.2))
        findings=evaluate(s,[0],dict(voltage=[3.5],current=[.01]))
        self.assertEqual(codes(findings),{'ldo_dropout','output_unknown'})
        self.assertEqual(findings[0]['measurement']['limit'],.3)
        self.assertIn('absolute_supply',codes(evaluate(s,[0],dict(voltage=[18.1]))))

    def test_no_test_current_promoted_to_minimum(self):
        p=component('Z1','ZENER',['A','K'],['0','out'],'BZX84-C5V1','Nexperia')
        spec=identify(p)
        warnings=evaluate(spec,[0],dict(voltage=[4.9],current=[.003]))
        self.assertNotIn('zener_starved',codes(warnings))
        self.assertIn('zener_below_test',codes(warnings))
        self.assertIn('zener_knee_unknown',codes(warnings))
        self.assertNotIn('zener_high',codes(evaluate(spec,[0],dict(voltage=[5.5],current=[.009]))))

    def test_missing_data_and_bad_measurements(self):
        spec=identify(monitor())
        self.assertIn('voltage_unknown',codes(from_nets(spec,[0],{'v':[3.3]})))
        self.assertIn('invalid_samples',codes(evaluate(spec,[0,1],dict(voltage=[3.3]))))
        self.assertIn('invalid_samples',codes(evaluate(spec,[0],dict(voltage=[float('nan')]))))
        for bad in [dict(target_V=-1),dict(mode='unknown'),dict(iz_min_A=1,iz_max_A=.5),
                    dict(supply_max_V=True),dict(start_s=2,end_s=1),dict(vout=1),dict(iz_min_A=float('nan'))]:
            with self.assertRaises(ValueError):
                validate(bad)

    def test_static_rail_is_never_a_measurement(self):
        p=monitor();p['nets']=['+2V','GND','12V']
        d=preflight(dict(parts=[p]))
        a=d['findings'][0]
        self.assertTrue(a['estimated'])
        self.assertEqual(a['severity'],'review')
        self.assertIn('标称',a['reason'])
        p['sourceMetadata']['manufacturer']='Another manufacturer'
        self.assertIsNone(identify(p))

    def test_multiple_domains_use_local_references_and_actual_load_node(self):
        p=component('U10','UNSUPPORTED',['PVDD','DVDD','AVDD','DGND','AGND','CE'],
            ['load','load','load','g','g','logic'],'ES8311','Everest-semi')
        g=dict(parts=[p])
        module=dict(output='load',caps=[dict(to='g')])
        measurements,warnings=check_loads(g,module,[[0,3.3,1.65],[1,3.3,1.65]])
        self.assertEqual(len(measurements),3)
        self.assertEqual([w['domain'] for w in warnings],['AVDD 对 AGND'])
        self.assertFalse(check_loads(g,module,[[0,3.3,3.1]])[1])
        p['nets'][4]='ag'
        self.assertEqual(codes(check_loads(g,module,[[0,3.3,3.1]])[1]),{'voltage_unknown'})
        traces=dict(time=[0],nets=dict(load=[3.1],g=[0],ag=[1.5]))
        findings=preflight(g,traces)['findings']
        self.assertEqual(len(findings),1)
        self.assertEqual(findings[0]['domain'],'AVDD 对 AGND')
        self.assertAlmostEqual(findings[0]['measurement']['value'],1.6)
        p['sourceMetadata']['manufacturer']='Different'
        self.assertEqual(check_loads(g,module,[[0,3.3,1.4]]),([],[]))

    def test_same_solver_same_model_different_intent(self):
        g=shunt();stamp=digest(g)
        args=dict(graph=g,input='vin',output='out',ground='gnd',analysis='dc',dc_start=1,dc_stop=12)
        a=run(args|dict(operating_conditions={'idDZ1':dict(mode='regulate',iz_min_A=.001)}))
        b=run(args|dict(operating_conditions={'idDZ1':dict(mode='clamp')}))
        self.assertEqual(a['netlist'],b['netlist'])
        self.assertEqual(a['samples'],b['samples'])
        self.assertEqual(stamp,digest(g))
        self.assertIn('zener_starved',codes(a['operating']))
        self.assertFalse(b['operating'])
        self.assertEqual(a['operating'][0]['axis_unit'],'V')
        self.assertGreater(len(a['operating'][0]['windows']),0)
        self.assertFalse(run(args|dict(analysis='ac',start=10,stop=1e4)).get('operating'))

    def test_transient_excess_and_current_meter(self):
        g=shunt()
        args=dict(graph=g,input='vin',output='out',ground='gnd',analysis='tran',amplitude=4,bias=6,
             wave='sin',cycles=3,hz=1000,operating_conditions={'idDZ1':dict(iz_min_A=.001,mode='regulate',power_W=.01)})
        v=run(args)
        self.assertIn('zener_power',codes(v['operating']))
        low=next(x for x in v['operating'] if x['code']=='zener_starved')
        self.assertGreaterEqual(low['window_count'],3)
        self.assertEqual(low['axis_unit'],'s')
        self.assertEqual(v['netlist'].lower().count('vamm2p2 '),1)

    def test_steady_valid_undervoltage_and_headroom(self):
        self.assertEqual(bench('chip',dict(vin_V=3.3))['status'],'measured')
        self.assertIn('supply_low',codes(bench('chip',dict(vin_V=2.4))['operating']))
        self.assertIn('supply_high',codes(bench('chip',dict(vin_V=5.6))['operating']))
        self.assertIn('absolute_supply',codes(bench('chip',dict(vin_V=6.5))['operating']))
        self.assertIn('ldo_dropout',codes(bench('ldo',{})['operating']))
        self.assertFalse(bench('ldo',dict(vin_V=4.2))['operating'])
        self.assertIn('ldo_insufficient',codes(bench('ldo',dict(vin_V=3))['operating']))


class ImmutableValidation(TestCase):
    def test_evidence_failure_and_incomplete_are_both_retained(self):
        p=component('U4','UNSUPPORTED',['VIN','VOUT','VN'],['src','out','gnd'],'ME6210A33M3G','MICRONE')
        g=dict(parts=[p],nets=p['nets'],source_sha256='a'*64,issues=[],erc=[],wires=[])
        with TemporaryDirectory() as tmp:
            store=Store(tmp)
            before=deepcopy(g)
            e=dict(kind='LDO',params={'target':3.3,'drop':.2,'limit':.1},source='test')
            eid=store.put('evidence',dict(identity=identity(p),entry=e,replacement=False))
            req=dict(part=p['id'],kind='LDO',evidence=eid)
            original=store.preview(g,req)
            self.assertEqual(original['result']['accuracy']['status'],'deviation')
            self.assertEqual(original['status'],'blocked')
            self.assertEqual(len(original['result']['accuracy']['unavailable']),2)
            point=next(t for t in original['result']['checks'] if t.get('criteria',{}).get('load_A')==.01)
            self.assertAlmostEqual(point['observed'],.201,places=5)
            self.assertFalse(point['passed'])
            self.assertFalse(original['result']['accuracy']['auto_adjusted'])
            revised=store.preview(g,req|dict(params=dict(drop=.19)))
            self.assertNotEqual(original['version'],revised['version'])
            self.assertEqual(store.inspect(g,original['version'])['draft']['params']['drop'],.2)
            self.assertEqual(store.get('evidence',eid)['entry'],e)
            self.assertEqual(g,before)
            self.assertEqual(len(store.validation_history(p)),2)
            store.decide(g,dict(version=revised['version'],ids=[p['id']],decision='reject',note='仍偏离压差范围'))
            q=operate('quality',g,dict(part=p['id']),store)['history']
            self.assertEqual(q[0]['last_decision'],'reject')
            self.assertEqual(q[0]['note'],'仍偏离压差范围')
            self.assertFalse(q[0]['in_library'])
            other=g|dict(source_sha256='b'*64)
            self.assertEqual(operate('quality',other,dict(part=p['id']),store)['history'][0]['note'],'')
            self.assertEqual(store.validation_history(p|dict(value='other',sourceMetadata={})),[])
            self.assertFalse(store.reusable(p))
            self.assertFalse('review_bindings' in g)

    def test_condition_reports_are_persisted_without_approval(self):
        with TemporaryDirectory() as tmp:
            store=Store(tmp);g=shunt()
            result=operate('run',g,dict(key='operating/zener',params={'vin_V':6}),store)
            self.assertIn('zener_starved',codes(result['operating']))
            record=operate('result',g,dict(run=result['record']['id'],full=True),store)
            self.assertEqual(result['operating'],record['operating'])
            self.assertFalse(g.get('review_bindings'))
