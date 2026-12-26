"""U5 acceptance gates. Local source or the verified, reduced fixture required for native tests."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from designlab.scope_lab import (sheet, prepare, solve_many, bundle, replay, validate_edit,
                                 validate_state, compact, TOL)
from designlab.scope_sheet import sample_path, SNAPSHOT, SNAP_HASH, extract, sha
from designlab.scope_fixture import fixture
from editor_topology import compile_document


class Drawing(unittest.TestCase):
    def test_two_pages_bus_and_rotated_frame(self):
        _,doc=fixture()
        graph=compile_document(doc)
        a,b=graph['parts']
        self.assertEqual(a['nets'][:2],['D0','D1'])
        self.assertEqual(b['nets'][:2],['D0','D1'])
        self.assertNotEqual(a['nets'][2],b['nets'][2])
        for pg in doc['pages']:
            self.assertIn('采样数据',pg['notes'][0]['text'])
            self.assertEqual(pg['drawingFrames'][0]['points'],[(120,10),(120,-90),(-10,-90),(-10,10)])
            pg['drawingFrames']=[]
            pg['notes']=[]
        self.assertEqual(graph['wires'],compile_document(doc)['wires'])
        doc['pages'][0]['buses'][0]['members']=['D1']
        self.assertIn('bus-tap',[e['code'] for e in compile_document(doc)['erc']])

    def test_refuse_other_revisions_and_bad_edits(self):
        with self.assertRaises(ValueError):
            extract(b'not the reference')
        for value in [True,float('nan'),1e6,0,'10k','10\n.end',1.0011]:
            with self.assertRaises(ValueError):
                validate_edit(dict(model='TL072',load=True,R15=value,R4=20))


@unittest.skipUnless(sample_path().is_file() or SNAPSHOT.is_file(),'local scope fixture required')
class Scope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sheet=sheet()
        cls.edits=[dict(model='TL072',load=True,R15=a,R4=b) for a,b in ((10,20),(15,20),(20,20),(20,30))]
        cls.cases=solve_many(cls.edits,cls.sheet)
        cls.state=dict(edit=cls.edits[3],index=3,view=[320,-502,415,270],probes=['TP6','TP7','TP8'],
                       instrument=[340,-490],route='wire',trace='all',cursor=.003,hidden=False,
                       wires=dict(CH1='TP6',CH2='TP7',CH3='TP8',COM='AGND'))

    def test_source(self):
        s=self.sheet
        self.assertEqual(sha(compact(s).encode()),SNAP_HASH)
        self.assertEqual(s['counts'],dict(RECT=11,TEXT=18,LINE=182,COMPONENT=104))
        self.assertFalse(s['missing'])
        for name,count in s['counts'].items():
            self.assertEqual(s['svg'].count('data-kind="'+name+'"'),count)
        self.assertEqual(s['svg'].count('data-nc='),26)
        self.assertEqual(len(s['pins']),191)
        self.assertTrue(all(p['same'] for p in s['pins']))
        self.assertEqual(sum(p['net']=='FREQ' for p in s['pins']),5)
        self.assertEqual({p['num'] for p in s['pins'] if p['ref']=='U5'},set('12345678'))
        self.assertEqual(next(p['net'] for p in s['pins'] if p['ref']=='R4' and p['num']=='2'),'+5V')

    def test_gains_and_clipping(self):
        for i,c in enumerate(self.cases):
            self.assertEqual(len(c['waveform']['rows']),1208)
            self.assertAlmostEqual(c['metrics']['gain_pp'],[.5,.75,.831,1][i],delta=.001)
            self.assertAlmostEqual(c['points']['TP8']['mean'],[2.5,2.9166,3.3181,2.5][i],delta=.001)
            self.assertEqual(len(c['metrics']['clipping']),4 if i==2 else 0)
        self.assertAlmostEqual(self.cases[2]['metrics']['clipping'][0]['start'],.0006176,delta=1e-8)

    def test_only_target_resistor_changes(self):
        for i,ref in enumerate(('Rf','Rf','Rb1')):
            a,b=[c['netlist'].splitlines() for c in self.cases[i:i+2]]
            self.assertEqual([x.split()[0] for x,y in zip(a,b,strict=True) if x!=y],[ref])
        self.assertEqual(sha(compact(self.sheet).encode()),SNAP_HASH)

    def test_missing_load_and_faulty_probes(self):
        with self.assertRaisesRegex(ValueError,'待补条件'):
            prepare(self.sheet['parts'],self.edits[2]|dict(load=False))
        parts=deepcopy(self.sheet['parts'])
        next(p for p in parts if p['ref']=='TP8')['nets']=['GND']
        with self.assertRaisesRegex(ValueError,'TP8'):
            prepare(parts,self.edits[0])
        with self.assertRaises(ValueError):
            validate_state(self.state|dict(wires=self.state['wires']|{'COM':'GND'}),4)

    def test_separate_model(self):
        c=solve_many([self.edits[2]|dict(model='test')],self.sheet)[0]
        self.assertNotEqual(c['modelHash'],self.cases[2]['modelHash'])
        self.assertFalse(c['metrics']['clipping'])

    def test_round_trip_and_tamper(self):
        req=dict(history=list(map(compact,self.cases)),state=self.state)
        r=replay(bundle(req,self.sheet))
        self.assertEqual(r['state'],self.state)
        self.assertTrue(all(d['max_dt']<=TOL['time_s'] and d['max_dV']<=TOL['voltage_V'] for d in r['diffs']))
        modified=deepcopy(self.cases[0])
        modified['waveform']['rows'][20][2]+=.001
        req['history'][0]=compact(modified)
        with patch('designlab.scope_lab.solve_many',return_value=self.cases):
            with self.assertRaisesRegex(ValueError,'逐点'):
                replay(bundle(req,self.sheet))
            modified['netlist']+='\n.invalid'
            req['history'][0]=compact(modified)
            with self.assertRaisesRegex(ValueError,'网表'):
                replay(bundle(req,self.sheet))


if __name__=='__main__':
    unittest.main()
