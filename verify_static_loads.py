"""Static current fixtures use public identifiers and synthetic graphs, never a user's design."""
from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest import TestCase,mock

from designlab.api import operate
from designlab.static_dc import run
from designlab.static_loads import catalog,compare,milliamps,research,resolve,suggest,verify_fact
from designlab.static_plan import plan
from designlab.review import Store
from verify_static_dc import graph,part,request


def chip(mpn='INA226AIDGST',brand='TI',roles='VS GND',nets='3V3 GND'):
    p=part('U1','UNSUPPORTED',mpn,roles,nets)
    p['sourceMetadata']=dict(mpn=mpn,manufacturer=brand,package='test')
    return p


def choice(v):
    return dict(current_key=v['key'],params=dict(load_mA=v['mA']))


class Currents(TestCase):
    def test_units_and_invalid_limits(self):
        for token,value in [('160 nA',.00016),('1 µA',.001),('10 μA',.01),('2 uA',.002),('2 mA',2),('0.1 A',100)]:
            self.assertEqual(milliamps(token),value)
        for token in ['1','3.3V','2 MA','nan','0.1-2 mA','-4 mA']:
            with self.assertRaises(ValueError):milliamps(token)

    def test_identity_and_modes(self):
        self.assertEqual(catalog(chip(brand='other')),[])
        self.assertEqual(catalog(chip('INA226AIDGSTX')),[])
        self.assertEqual(catalog(chip()|dict(review=dict(replacement='other'))),[])
        rows=catalog(chip())
        self.assertEqual([r['mA'] for r in rows],[.33,.42,.0005,.002])
        self.assertEqual(suggest(rows,'active'),rows[0]['key'])
        self.assertIsNone(suggest(rows,'idle'))
        self.assertIsNone(suggest(rows[1:],'active'))
        self.assertIsNone(suggest(catalog(chip(brand='')),'active'))
        self.assertIsNone(suggest(catalog(chip('SHT30-DIS-B10KS','SENSIRION')),'active'))

    def test_load_evidence_survives_and_manual_edit_removes_attribution(self):
        p=chip();g=graph(p);before=deepcopy(g)
        x=catalog(p)[0];a=request(g,edits={'U1':choice(x)})
        r=run(g,a)
        self.assertEqual(r['loads'][0]['evidence']['key'],x['key'])
        self.assertAlmostEqual(r['rails'][0]['mA'],.33)
        a['edits']['U1']['params']['load_mA']=1
        with self.assertRaises(ValueError):run(g,a)
        del a['edits']['U1']['current_key']
        self.assertIsNone(run(g,a)['loads'][0]['evidence'])
        self.assertEqual(g,before)

    def test_test_bias_and_shared_domain_never_auto_selected(self):
        p=chip('ES8311','EVEREST-SEMI','AVDD DVDD PVDD AGND DGND','3V3 3V3 3V3 GND GND')
        x=catalog(p)[0];self.assertIsNone(suggest([x],'active'))
        g=graph(p);r=run(g,request(g,edits={'U1':choice(x)}))
        self.assertTrue(any('分轨' in w['reason'] for w in r['alerts']))
        p=chip('NS4150C','NSIWAY','VP GND','3V3 GND')
        g=graph(p);r=run(g,request(g,edits={'U1':choice(catalog(p)[0])}))
        self.assertTrue(any('3.6 V' in w['reason'] for w in r['alerts']))

    def test_switched_return_and_different_supply_connection(self):
        p=chip('CH340K','WCH','VP V3 GND EP','3V3 X RET GND')
        q=part('Q1','M','NMOS','D G S','RET CTRL GND')
        g=graph(p,q);x=catalog(p)[0]
        self.assertIsNone(suggest([x],'active'))
        a=request(g,edits={'U1':choice(x)})
        self.assertEqual(run(g,a)['loads'],[])
        a['edits']['Q1']=dict(params=dict(state='on',ron=.05))
        r=run(g,a)
        self.assertAlmostEqual(r['volts']['RET'],.0002)
        self.assertAlmostEqual(r['loads'][0]['volts'],3.2998)
        self.assertAlmostEqual(r['rails'][0]['mA'],4)
        a['edits']['Q1']['params']['state']='off'
        self.assertEqual(run(g,a)['loads'],[])

    def test_compare_keeps_manual_scenario_and_peripheral_load(self):
        p=chip();g=graph(p,part('R1','R','10k','1 2','3V3 GND'))
        a=request(g,edits={'U1':dict(params=dict(load_mA=7))})
        before=deepcopy(a)
        r=compare(g,a|dict(id='U1',keys=[v['key'] for v in catalog(p)]))
        self.assertEqual(a,before)
        self.assertEqual([round(c['rails'][0]['mA'],5) for c in r['cases']],[.66,.75,.3305,.332])
        self.assertAlmostEqual(run(g,a)['rails'][0]['mA'],7.33)
        with self.assertRaises(ValueError):compare(g,a|dict(id='U1',keys=['bad','bad']))

    def test_unsupported_and_opt_in(self):
        p=chip('MYSTERY99','Other');g=graph(p)
        with TemporaryDirectory() as root:
            store=Store(root);a=dict(revision=plan(g)['revision'])
            with mock.patch('designlab.web_reader.structured') as online:
                r=operate('static_loads',g,a,store)
                self.assertIn('补交',r['rows'][0]['reason'])
                self.assertIsNone(r['rows'][0]['suggested'])
                with self.assertRaises(ValueError):operate('static_loads',g,a|dict(online=True,id='U1'),store)
                online.assert_not_called()
            with self.assertRaises(ValueError):operate('static_loads',g,dict(revision='stale'),store)

    def test_live_search_validation_and_cache(self):
        p=chip();url='https://www.ti.com/lit/ds/symlink/ina226.pdf'
        fact=dict(mode='active',label='正常',quote='IQ Quiescent current 330 uA',column='typ',token='330 uA',
                  page=6,condition='3.3 V')
        doc={1:[(1,'INA226AIDGST')],6:[(3,fact['quote'])]}
        receipt=dict(searches=1)
        data=dict(proposal=dict(sources=[dict(mpn='INA226AIDGST',url=url,facts=[fact])]),receipt=receipt)
        with TemporaryDirectory() as tmp,mock.patch('designlab.web_reader.structured',return_value=data) as ai,\
             mock.patch('designlab.citations.material',return_value=b'%PDF-test'),\
             mock.patch('designlab.citations.parse',return_value=doc),\
             mock.patch('designlab.citations.table_column',return_value={'column':'typ'}):
            store=Store(tmp)
            result=research(p,store)
            self.assertEqual(result['state'],'located')
            self.assertTrue(research(p,store)['cached'])
            self.assertEqual(ai.call_count,1)
            self.assertNotIn('3V3',ai.call_args.args[0].decode())
            o=result['options'][0]
            self.assertEqual(resolve(p,o['key'],store),o)
            with self.assertRaises(ValueError):resolve(chip('UNKNOWN'),o['key'],store)
            with self.assertRaises(ValueError):verify_fact(b'',doc,fact|dict(column='max'),url)
            with self.assertRaises(ValueError):verify_fact(b'',doc,fact|dict(token='330 mA'),url)
            with self.assertRaises(ValueError):verify_fact(b'',doc,fact|dict(page=7),url)
            self.assertIsNone(suggest([o],'active'))

    def test_voltage_and_output_ratings_are_not_current(self):
        for quote in ('Output current 300 mA','Supply current absolute maximum 300 mA','Current leakage 300 mA'):
            fact=dict(mode='active',label='正常',quote=quote,column='max',token='300 mA',page=6,condition='5 V')
            with self.assertRaises(ValueError):verify_fact(b'',{6:[(1,quote)]},fact,'https://www.ti.com/x.pdf')
