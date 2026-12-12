"""V3 regression. Every approval is synthetic and isolated in a temporary directory."""
from copy import deepcopy
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from circuit import parse_project
from solver import run
from designlab.inventory import inventory,digest,pin_plan
from designlab.templates import TYPES,trial
from designlab.review import Store
from designlab.evidence import resolve,read_input,feature
from designlab.vendor import preflight
from designlab.api import operate


def board():
    g=parse_project(Path('examples/Datasheet-rectifier.eprj').read_bytes())
    p=g['parts'][0]
    p['sourceMetadata']=dict(mpn='B0520W',sku=p['sku'],manufacturer='NH',package='SOD-123')
    g['source_sha256']='a'*64
    return g


def approve(store,g,d,save=False):
    return store.decide(g,dict(decision='approve',version=d['version'],ids=d['draft']['ids'],
                                ack=d['version'],save=save))


class Review(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store=Store(self.folder.name)
        self.g=board()
        self.p=self.g['parts'][0]
        self.id=self.p['id']

    def test_m01_scope_and_reuse(self):
        g=self.g
        alt=deepcopy(self.p)
        alt.update(id='D2-ID',ref='D2')
        rev=deepcopy(alt)
        rev.update(id='D3-ID',ref='D3')
        rev['sourceMetadata']['mpn']+='A'
        g['parts'].extend([alt,rev])
        self.assertEqual(len(inventory(g)['groups']),2)
        grouped=operate('batch',g,{},self.store)
        self.assertEqual(grouped['items'][0]['ids'],[self.id,alt['id']])
        self.assertEqual(grouped['items'][1]['status'],'conflict')
        with self.assertRaises(ValueError):
            self.store.preview(g,dict(part=self.id,ids=[self.id,rev['id']]))
        d=self.store.preview(g,dict(part=self.id,ids=[self.id,alt['id']]))
        self.assertIsNone(self.store.reusable(alt))
        changed=approve(self.store,g,d,True)
        self.assertEqual(changed['parts'][2]['kind'],'X')
        self.assertEqual(changed['parts'][3]['kind'],'D')
        self.assertIsNone(self.store.reusable(rev))
        another=board()
        another['source_sha256']='b'*64
        new=another['parts'][0]
        saved=self.store.lookup(new)['entries'][0]
        self.assertEqual(saved['prior'],d['version'])
        d2=self.store.preview(another,dict(part=self.id,evidence=saved['id']))
        self.assertNotEqual(d['version'],d2['version'])
        self.assertNotIn('review',new)
        self.assertFalse(approve(self.store,another,d2)['issues'])
        new['sourceMetadata']['package']='SOD-323'
        self.assertIsNone(self.store.reusable(new))

    def test_m02_boundaries(self):
        p=deepcopy(self.p);p['sku']='C987654321'
        p['sourceMetadata'].update(mpn='NEW-PART-1999',sku=p['sku'])
        self.assertEqual(resolve(p)['status'],'offline')
        with patch('shop_evidence.fetch_by_code',side_effect=ConnectionError('offline')):
            report=resolve(p,online=True)
            self.assertEqual(report['status'],'network')
            self.assertEqual(len(report['remedies']),3)
        p['sku']='';p['sourceMetadata']['sku']=''
        self.assertEqual(resolve(p,online=True)['status'],'not_found')
        p['sourceMetadata']['mpn']='TL072IP'
        self.assertEqual(resolve(p)['status'],'family')
        self.assertEqual(resolve(self.p,query='C111205')['status'],'conflict')

    def test_m03_three_routes_and_real_solver(self):
        s=self.store
        proof=s.upload(self.p,'D',dict(text='B0520W\n正向压降 350 mV\n正向电流 200 mA'))
        self.assertAlmostEqual(proof['params']['vf'],.35)
        self.assertAlmostEqual(proof['params']['current'],.2)
        alternate=s.lookup(self.p,query='C47018524')['entries'][0]
        for source in [proof,{},alternate]:
            req=dict(part=self.id,kind='D',evidence=source.get('id'),params={'n':1.5})
            original=deepcopy(self.g)
            d=s.preview(self.g,req)
            self.assertEqual(d['status'],'awaiting_review')
            self.assertEqual(self.g,original)
            s.decide(self.g,dict(decision='reject',version=d['version'],ids=[self.id]))
            with self.assertRaises(ValueError):
                approve(s,self.g,d)
            d=s.preview(self.g,req)
            new=approve(s,self.g,d)
            self.assertEqual(self.g,original)
            solved=run(dict(graph=new,input='IN',output='OUT',ground='GND',analysis='dc',dc_start=0,dc_stop=2))
            self.assertGreater(len(solved['samples']),300)
            self.assertTrue(.1<solved['samples'][-1][2]<2)
            self.assertEqual(digest(s.undo(new,d['version'])),digest(original))

    def test_m04_every_open_template(self):
        from sheet_models import FAMILIES
        self.assertTrue(set(FAMILIES)<=TYPES.keys())
        for k,spec in TYPES.items():
            with self.subTest(kind=k):
                result=trial(k)
                self.assertTrue(result['passed'])
                metrics=result['case']['metrics']
                self.assertGreater(metrics['maximum'],metrics['minimum'])
                self.assertGreater(metrics['samples'],20)
                for key,field in spec['fields'].items():
                    with self.assertRaises(ValueError):
                        trial(k,{key:field['max']*2+1})
        self.assertAlmostEqual(trial('R')['case']['metrics']['last'],2.5)
        self.assertLess(trial('SW',{'closed':0})['case']['metrics']['last'],1e-4)
        self.assertLess(trial('LDO',{'limit':.01})['case']['metrics']['last'],1.001)

    def test_m05_new_versions_and_rollback(self):
        d=self.store.preview(self.g,dict(part=self.id,params={'rs':.2}))
        new=approve(self.store,self.g,d)
        edit=self.store.preview(new,dict(part=self.id,params={'rs':.1}))
        with self.assertRaises(ValueError):
            self.store.decide(new,dict(decision='approve',version=edit['version'],ids=[self.id],ack=d['version']))
        with self.assertRaises(ValueError):
            self.store.decide(new,dict(decision='approve',version=edit['version'],ids=[self.id],ack=edit['version'],params={}))
        new2=approve(self.store,new,edit)
        self.assertEqual(digest(self.store.undo(new2,edit['version'])),digest(new))
        bad=self.store.preview(self.g,dict(part=self.id,mapping={'A':'1','K':'2'}))
        self.assertEqual(bad['status'],'blocked')
        with self.assertRaises(ValueError):
            approve(self.store,self.g,bad)
        altered=deepcopy(self.g)
        altered['parts'][0]['sourceMetadata']['package']='new'
        with self.assertRaises(ValueError):
            approve(self.store,altered,d)

    def test_m06_internal_regulator_and_conflicts(self):
        self.assertEqual(feature('芯片内部稳压仅供内核')['key'],'internal')
        self.assertEqual(feature('稳压输出可外供电')['key'],'external')
        self.assertEqual(feature('芯片自带稳压')['key'],'ambiguous')
        self.assertEqual(feature('仅供去耦电容')['key'],'bypass')
        self.assertEqual(feature('开漏输出')['changes'],dict(open=1))
        report=read_input(dict(text='ZX-1\n输出电压 3.3 V\n输出电压 5.0 V\n压差 160 mV'),'LDO','ZX-1')
        self.assertTrue(report['matched'] and report['conflicts'])
        self.assertEqual(report['params'],dict(drop=.16))

    def test_t01_model_preflight(self):
        info=preflight(b'.subckt foo in out\n.include other.lib\nX1 in out foo2\n.ends foo')
        self.assertFalse(info['executable'])
        self.assertEqual(info['dependencies'][0]['name'],'other.lib')
        self.assertGreaterEqual(len(info['unsupported']),2)
        card=preflight(b'.model small NPN (IS=1e-14 BF=220 VAF=100)')
        self.assertEqual(card['params']['beta'],220)
        self.assertFalse(card['executable'])
        self.assertTrue(preflight(b'.subckt foo a b\n.control\nquit\n.endc\n.ends')['unsupported'])
        from verify_mixed import amplifier
        g=amplifier()
        for i,p in enumerate(g['parts']):
            p['id']=str(i)
        plan=pin_plan(g,'0','OP')
        self.assertFalse(plan['problems'])
        self.assertEqual(plan['mapping']['VP'],'8')
        g['parts'][0]['pin_roles'][0]='IN2-'
        self.assertTrue(pin_plan(g,'0','OP')['problems'])
        g['parts'][1]['pin_numbers'].remove('8')
        self.assertTrue(pin_plan(g,'0','OP')['problems'])
