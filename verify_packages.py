"""Tests of public pin reading, electrical assembly and manual review on entirely synthetic graphs."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from designlab.api import operate
from designlab.assembly import SCHEMES,prepare_choices,extra_lines
from designlab.inventory import identity,pin_plan,digest
from designlab.package_checks import check_package
from designlab.pin_reader import verify,prompt,compatible
from designlab.recommend import recommendations,operating_notes
from designlab.review import Store
from designlab.templates import compile_model,trial


def part(ref,roles,nets,kind='UNSUPPORTED',value='XY1234',nums=None):
    nums=nums or list(map(str,range(1,len(roles)+1)))
    return dict(id='private-'+ref,ref=ref,kind=kind,value=value,nets=nets,pin_numbers=nums,pin_roles=roles,
        unresolved=[ref+' missing'] if kind=='UNSUPPORTED' else [],sku='C12345',
        sourceMetadata=dict(mpn=value,manufacturer='ACME',package='SOT23-'+str(len(roles)),
            pins=[dict(number=n,name=r,nc=r=='NC') for n,r in zip(nums,roles)]))


def circuit(p,*others):
    return dict(sheet='test',parts=[p,*others],issues=list(p.get('unresolved',[])),erc=[],wires=[],
              nets=list(dict.fromkeys(n for q in [p,*others] for n in q['nets'])),source_sha256='a'*64)


def proof_for(p,op='charge',signal=None):
    pins=p['sourceMetadata']['pins']
    sources=[dict(number=k['number'],name=k['name'],page=1,line=j+1) for j,k in enumerate(pins)]
    doc=dict(public=dict(mpn='XY1234',brand='ACME',sku='C12345'),sha256='f'*64,url='https://www.ti.com/example.pdf',
             rows=[[1,j+1,s['number']+' '+s['name']+' Pin function'] for j,s in enumerate(sources)])
    doc['rows'][0][2]+=' '+dict(charge='constant current',step_down='feedback',logic='input',bias='power').get(op,'')
    blocks=[dict(op=op,pins=signal or p['pin_numbers'],page=1,line=1,description='synthetic block')]
    data=dict(proposal=dict(sources=sources,blocks=blocks,package=p['sourceMetadata']['package'],limitations='test'),receipt={'usage':{}})
    return doc,data


def charge_example():
    ic=part('U7',['CHRG','GND','VCC','BAT','PROG'],['led','GND','vin','cell','set'],nums=['1','2','4','3','5'])
    r=part('R16',['1','2'],['set','GND'],'R','5100')
    return circuit(ic,r)


def propose(store,g,kind,values,op,proof=None):
    p=g['parts'][0]
    if proof is None:
        doc,data=proof_for(p,op)
        proof=verify(doc,data,p)
    e=dict(kind=kind,params=values,mpn='XY1234',grade='ai_located',source='synthetic fixture',confirmed_fields=list(values))
    e['id']=store.put('evidence',dict(identity=identity(p),entry=e.copy(),replacement=False))
    r=dict(query=dict(mpn='XY1234',sku='C12345'),entries=[e],log=[],status='found')
    with patch('designlab.pin_reader.research_pins',return_value=proof):
        report=prepare_choices(store,g,p,r,read_pins=True)
    return report['entries'][0]


class PinReader(unittest.TestCase):
    def test_text_and_direction(self):
        self.assertTrue(compatible('IN1−','1IN-'))
        self.assertTrue(compatible('OUT1','1OUT'))
        self.assertTrue(compatible('#HOLD-OR-#REST/IO3','IO3'))
        self.assertFalse(compatible('IN+','IN-'))
        self.assertFalse(compatible('VCC-','VCC+'))
        self.assertFalse(compatible('CS','/CS'))
        p=charge_example()['parts'][0];doc,result=proof_for(p)
        self.assertNotIn('private-',prompt(doc).decode())
        self.assertNotIn('led',prompt(doc).decode())
        result['proposal']['sources'][0]['name']='BAD'
        result['proposal']['sources'][1]['line']=45678
        t=verify(doc,result,p)
        self.assertNotIn('1',t['pins'])
        self.assertNotIn('2',t['pins'])
        self.assertEqual(len(t['rejected']),2)

    def test_combined_rows_do_not_swap_pins(self):
        p=part('X1',['CC2','CC1'],['D1','D2'])
        doc,data=proof_for(p)
        doc['rows']=[[1,1,'1，2 CC1,CC2 bidirectional']]
        for x,label in zip(data['proposal']['sources'],['CC1','CC2']):
            x.update(name=label,line=1)
        proof=verify(doc,data,p)
        plan=pin_plan(circuit(p),p['id'],'SHUNT11',proof=proof)
        self.assertEqual(plan['suggested']['CC2'],'1')
        self.assertEqual(plan['audit']['matched'],0)
        self.assertTrue(all(x['state']=='group' for x in plan['audit']['rows']))

    def test_open_output_is_not_nc_and_wrong_function_blocks(self):
        p=part('U8',['IN+','IN-','VCC','GND','OUT'],['ip','im','vp','0','floating'])
        p['sourceMetadata']['pins'][-1]['nc']=True
        g=circuit(p)
        plan=pin_plan(g,p['id'],'COMP')
        self.assertEqual(plan['mapping']['OUT'],'5')
        self.assertFalse(plan['physical']['5']['nc'])
        self.assertTrue(plan['physical']['5']['no_wire'])
        self.assertFalse(plan['problems'])
        g['parts'].append(part('R5',['1','2'],['floating','GND'],'R','1k'))
        self.assertTrue(pin_plan(g,p['id'],'COMP')['problems'])

    def test_duplicate_pad_and_swapped_label(self):
        g=charge_example();p=g['parts'][0];doc,data=proof_for(p)
        doc['rows'][0][2]='1 BAT output'
        data['proposal']['sources'][0]['name']='BAT'
        proof=verify(doc,data,p)
        self.assertTrue(pin_plan(g,p['id'],'CHARGE5',proof=proof)['problems'])
        p['pin_numbers'][0]='2'
        self.assertTrue(pin_plan(g,p['id'],'CHARGE5')['problems'])

    def test_joined_mos_pads(self):
        p=part('Q2',['S','S','S','G','D','D','D','D','D'],['v','v','v','g','d','d','d','d','d'])
        self.assertFalse(pin_plan(circuit(p),p['id'],'MOS_P9')['problems'])
        p['nets'][-1]='other'
        self.assertTrue(pin_plan(circuit(p),p['id'],'MOS_P9')['problems'])


class AssemblyFlow(unittest.TestCase):
    def setUp(self):
        directory=TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store=Store(directory.name)

    def test_every_package_runs(self):
        for k in SCHEMES:
            with self.subTest(k=k):
                result=trial(k)
                self.assertGreater(result['case']['metrics']['samples'],20)
                self.assertTrue(all(x['passed'] for x in check_package(result['model'],{})))

    def test_physical_programming_and_review(self):
        g=charge_example();before=digest(g)
        entry=propose(self.store,g,'PROG_CHARGER',dict(target=4.2,kprog=1000,rprog=5100),'charge')
        self.assertEqual(entry['kind'],'CHARGE5')
        req=dict(part=g['parts'][0]['id'],kind=entry['kind'],evidence=entry['id'])
        first=self.store.preview(g,req)
        self.assertEqual(first['status'],'awaiting_review')
        self.assertEqual(first['draft']['plans'][req['part']]['mapping']['VCC'],'4')
        self.assertEqual(first['result']['circuit']['context']['components'][0]['ref'],'R16')
        self.assertAlmostEqual(first['result']['circuit']['metric']['maximum'],1000/5100,places=5)
        self.assertFalse(any('5100' in line for line in first['draft']['model']['lib']))
        second=self.store.preview(g,req|dict(params={'rprog':10200}))
        self.assertAlmostEqual(second['result']['circuit']['metric']['maximum'],1000/10200,places=5)
        self.assertNotEqual(first['version'],second['version'])
        self.assertEqual(before,digest(g))
        self.assertEqual(second['status'],'blocked')
        self.assertTrue(second['result']['circuit']['context']['components'][0]['changed'])
        selected=self.store.preview(g,req)
        v=selected['version'];ids=[req['part']]
        with self.assertRaises(ValueError):
            self.store.decide(g,dict(ids=ids,version=v,decision='approve'))
        bound=self.store.decide(g,dict(ids=ids,version=v,ack=v,decision='approve'))
        self.assertEqual(bound['parts'][0]['pin_numbers'],['1','2','3','4','5'])
        self.assertEqual(bound['parts'][0]['nets'],['led','GND','cell','vin','set'])
        self.assertEqual(bound['parts'][1]['value'],'5100')
        from designlab.local import run
        from designlab.inventory import source_revision
        solved=run(bound,dict(ids=[q['id'] for q in bound['parts']],revision=source_revision(bound),
                   input='cell',output='set',ground='GND',supply='vin',supply_V=5,
                   analysis='dc',dc_start=3.1,dc_stop=4.4))
        self.assertEqual(solved['status'],'measured')
        self.assertAlmostEqual(solved['cases'][0]['waveform']['rows'][0][2],1.,places=6)
        self.assertEqual(self.store.undo(bound,v),g)
        self.assertEqual(digest(g),before)

    def test_missing_table_and_partial_ports_remain_blocked(self):
        g=charge_example()
        e=propose(self.store,g,'PROG_CHARGER',dict(target=4.2,kprog=1000),'charge',{})
        x=self.store.preview(g,dict(part=g['parts'][0]['id'],kind=e['kind'],evidence=e['id']))
        self.assertEqual(x['status'],'blocked')
        p=part('U9',['/CS','DO/IO1','IO2','GND','DI/IO0','CLK','IO3','VCC'],['n'+str(i) for i in range(8)])
        g=circuit(p)
        e=propose(self.store,g,'INTERFACE',dict(cin=6e-12),'logic')
        self.assertEqual(e['kind'],'SPI8')
        draft=self.store.preview(g,dict(part=p['id'],kind=e['kind'],evidence=e['id']))
        self.assertTrue(draft['result']['passed'])
        self.assertEqual(draft['status'],'blocked')
        self.assertTrue(draft['draft']['model']['fixture_only'])
        with self.assertRaises(ValueError):
            self.store.decide(g,dict(ids=[p['id']],version=draft['version'],ack=draft['version'],decision='approve'))

    def test_controlled_network_is_recompiled_from_verified_pins(self):
        p=part('U9',['SDA','ADDR','ALERT','SCL','VDD','nRESET','R','VSS','EP'],
               ['sda','0','al','scl','3V3','3V3','0','0','0'])
        doc,report=proof_for(p,'bias',['5','8'])
        report['proposal']['blocks'].append(dict(op='open_drain',pins=['1','8'],page=1,line=1,description='open drain'))
        doc['rows'][0][2]+=' SDA open-drain'
        e=propose(self.store,circuit(p),'RAIL_LOAD',dict(vdd=3.3,iq=.0006),'bias',verify(doc,report,p))
        self.assertEqual(e['network']['branches'],[dict(op='open_drain',port='SDA',reference='GND')])
        x=compile_model(e['kind'],e['params'],network=e['network'])
        self.assertTrue(any(s.startswith('SodSDA ') for s in x['lib']))
        self.assertFalse(any(s.startswith('SodSCL ') for s in x['lib']))
        tests=check_package(x,e)
        self.assertGreater(tests[0]['observed'],3.29)
        self.assertLess(tests[1]['observed'],.03)
        bad=deepcopy(e['network'])
        bad['branches'][0]['port']='SDA\n.extra'
        with self.assertRaises(ValueError):
            compile_model(e['kind'],e['params'],network=bad)
        with self.assertRaises(ValueError):
            extra_lines('SENSOR_BUS9',x['params'],{'branches':e['network']['branches']*2})

    def test_recommendation_prefers_evidence_and_flags_supply(self):
        p=part('U1',['IN+','IN-','VCC+','VCC-','OUT'],['a','b','+5V','-5V','y'])
        e=dict(kind='OP',source='A',mpn='XY1234',manufacturer='ACME',params=dict(gbw=5.25e6),
               confirmed_fields=['gbw'],rows=dict(gbw=[dict(value=5.25e6,column='typ',condition='±15 V')]))
        alternate=dict(kind='OP',source='B',family_only=True,params=dict(gbw=3e6))
        rec=recommendations(p,alternate,[alternate,e])
        operating_notes(circuit(p),p,'OP',rec)
        self.assertEqual(rec['gbw']['suggested'],5.25e6)
        self.assertIn('±15',rec['gbw']['application_gap'])
        self.assertEqual(alternate['params']['gbw'],3e6)


    def test_selected_value_and_source_must_match(self):
        p=part('D1',['A','K'],['in','GND'])
        g=circuit(p)
        e=dict(source='synthetic',kind='D',params=dict(vf=.55,current=.01),recommendations={
            'vf':dict(choices=[dict(value=.45,source='independent numeric source',page=5)])})
        eid=self.store.put('evidence',dict(identity=identity(p),entry=e,replacement=False))
        req=dict(part=p['id'],kind='D',evidence=eid,params={'vf':.45},selected_options={'vf':0})
        v=self.store.preview(g,req)
        self.assertEqual(v['draft']['selected_sources']['vf']['page'],5)
        self.assertEqual(v['draft']['params']['vf'],.45)
        with self.assertRaisesRegex(ValueError,'实际试算值'):
            self.store.preview(g,req|dict(params={'vf':.53}))
        with self.assertRaises(ValueError):
            self.store.preview(g,req|dict(selected_options={'vf':-1}))

    def test_package_mismatch_and_ambiguous_branch_never_pass(self):
        g=charge_example();p=g['parts'][0]
        doc,data=proof_for(p)
        data['proposal']['package']='SOIC-8'
        proof=verify(doc,data,p)
        self.assertTrue(proof['package_mismatch'])
        self.assertTrue(pin_plan(g,p['id'],'CHARGE5',proof=proof)['problems'])
        g['parts'].append(part('R17',['1','2'],['set','GND'],'R','10000'))
        e=propose(self.store,g,'PROG_CHARGER',dict(target=4.2,kprog=1000,rprog=5100),'charge')
        v=self.store.preview(g,dict(part=p['id'],kind='CHARGE5',evidence=e['id']))
        self.assertEqual(v['status'],'blocked')
        self.assertIsNone(v['result']['circuit'])

    def test_buck_takes_feedback_from_the_imported_pin(self):
        ic=part('U5',['BS','GND','FB','EN','IN','LX'],['boot','GND','fb','en','5V','sw'])
        def passive(ref,a,b,value,kind='R'):
            return part(ref,['1','2'],[a,b],kind,value)
        g=circuit(ic,passive('R1','fb','out','10k'),passive('R2','fb','GND','10k'),
                  passive('R3','5V','en','100k'),passive('L1','sw','out','1uH','L'))
        doc,x=proof_for(ic,'step_down')
        x['proposal']['blocks'].append(dict(op='enable',pins=['4'],page=1,line=4,description='Enable'))
        proof=verify(doc,x,ic)
        item=dict(kind='REG_FB',source='synthetic evidence',mpn='XY1234',grade='ai_located',
                  params={'vref':.8,'upper':10000,'lower':10000},feedback={'output':'out'})
        item['id']=self.store.put('evidence',dict(identity=identity(ic),entry=item.copy(),replacement=False))
        report=dict(query={'mpn':'XY1234'},entries=[item],log=[],status='found')
        with patch('designlab.pin_reader.research_pins',return_value=proof):
            e=prepare_choices(self.store,g,ic,report,read_pins=True)['entries'][0]
        req=dict(kind=e['kind'],evidence=e['id'],part=ic['id'])
        v=self.store.preview(g,req)
        self.assertEqual(v['status'],'awaiting_review')
        self.assertAlmostEqual(v['result']['circuit']['metric']['last'],1.6,delta=.005)
        self.assertTrue(v['draft']['model']['network']['branches'])
        v2=self.store.preview(g,req|dict(params={'upper':20000}))
        self.assertAlmostEqual(v2['result']['circuit']['metric']['last'],2.4,delta=.005)
        self.assertEqual(v2['status'],'blocked')
        active=self.store.preview(g,req)
        new=self.store.decide(g,dict(version=active['version'],ids=[ic['id']],ack=active['version'],decision='approve',save=True))
        self.assertEqual(new['parts'][0]['generated']['subckt'],active['draft']['model']['lib'])
        other=deepcopy(g);other['source_sha256']='c'*64
        other['parts'][1]['value']='20k'
        other['parts'][1]['ref']='R901'
        source=self.store.lookup(other['parts'][0])['entries'][0]
        self.assertNotIn('upper',source['params'])
        new_trial=self.store.preview(other,dict(part=ic['id'],kind='BUCK6',evidence=source['id']))
        self.assertEqual(new_trial['draft']['params']['upper'],20000)
        self.assertIn('R901',new_trial['draft']['sources']['upper'])
        self.assertAlmostEqual(new_trial['result']['circuit']['metric']['last'],2.4,delta=.005)
        self.assertFalse('review_bindings' in g)


    def test_package_dimensions_are_not_lead_counts(self):
        from designlab.pin_reader import package_key
        for a,b in [('SOIC-8-208MIL','8-pin SOIC 208-mil (SS)'),('WSON-8-EP(5X6)','8-pad WSON 6x5-mm'),
                    ('VSSOP-10-0.5MM','DGS 10-Pin VSSOP'),('6-Lead SC70','SC-70-6'),
                    ('SOT-23-5','SOT23-5')]:
            self.assertEqual(package_key(a),package_key(b))
        self.assertNotEqual(package_key('SOIC-16'),package_key('SOIC-8'))
        self.assertNotEqual(package_key('SOT-23-6'),package_key('SOT23-5'))
        self.assertEqual(package_key('WSON 6x5-mm'),('WSON',None))
