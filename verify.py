import math
import re
import sqlite3
import unittest
from pathlib import Path
from circuit import parse_project,records
from solver import run
from tools.make_samples import encode

ROOT=Path(__file__).resolve().parent
def fixture(name='RC-lowpass'):
    return (ROOT/'examples'/(name+'.eprj')).read_bytes()
def sweep(graph,**settings):
    task=dict(input='IN',output='OUT',ground='GND',start=10,stop=1e5)
    return run(dict(graph=graph,**(task|settings)))
def variant(change):
    db=sqlite3.connect(':memory:')
    try:
        db.deserialize(fixture())
        rows=records(db.execute('select dataStr from documents').fetchone()[0])
        change(rows)
        db.execute('update documents set dataStr=?',(encode(rows),));db.commit()
        return parse_project(db.serialize())
    finally:db.close()

class Verification(unittest.TestCase):
    def test_editor_pin_mapping(self):
        graph=parse_project(fixture())
        actual={(net,p['ref']+'-'+number) for p in graph['parts'] for number,net in zip(p['pin_numbers'],p['nets'])}
        native=(ROOT/'verification/RC-lowpass-EDA.net').read_text('utf-8-sig')
        expected=set()
        for group in re.findall(r'^\(\n(.*?)^\)',native,re.M|re.S):
            name,*pins=group.strip().splitlines()
            expected.update((name.strip(),pin.split()[0]) for pin in pins)
        self.assertEqual(actual,expected)
    def test_import_and_ac(self):
        for name,cap in [('RC-lowpass',100),('RC-lowpass-200n',200)]:
            g=parse_project(fixture(name))
            self.assertEqual({p['ref']:set(p['nets']) for p in g['parts']},{'R1':{'IN','OUT'},'C1':{'OUT','GND'}})
            r=sweep(g)
            self.assertEqual(len(r['samples']),401)
            self.assertAlmostEqual(r['cutoff'],1/(2*math.pi*1000*cap*1e-9),delta=.2)
            print(name,round(r['cutoff'],3),'Hz')
    def test_edit_and_reference(self):
        g=parse_project(fixture())
        cap=next(p for p in g['parts'] if p['ref']=='C1')
        self.assertAlmostEqual(sweep(g,values={cap['id']:'200nF'})['cutoff'],795.77,delta=.2)
        self.assertTrue(all(abs(p[1])<1e-8 for p in sweep(g,output='IN')['samples']))
        with self.assertRaises(ValueError):sweep(g,ground='')
        with self.assertRaisesRegex(ValueError,'C1'):sweep(g,values={cap['id']:'invalid'})
    def test_highpass(self):
        r=sweep(parse_project(fixture('RC-highpass')))
        self.assertIsNone(r['cutoff'])
        self.assertGreater(r['samples'][-1][1]-r['samples'][0][1],40)
    def test_model_missing(self):
        def change(rows):
            next(r for r in rows if r[0]=='ATTR' and r[3:5]==['Designator','C1'])[4]='U1'
        with self.assertRaisesRegex(ValueError,'U1'):sweep(variant(change))
    def test_bare_cross_and_tee(self):
        def change(rows):
            rows.extend([['WIRE','cross',[[180,190,180,210]],'line',0],
                         ['ATTR','tag','cross','NET','CROSS'],
                         ['WIRE','tee',[[175,200,175,211]],'line',0]])
        g=variant(change)
        self.assertEqual([w['net'] for w in g['wires'][-2:]],['CROSS','OUT'])
    def test_rename(self):
        def change(rows):
            for r in rows:
                if r[0]=='ATTR' and r[3:5]==['NET','OUT']:r[4]='测点一'
        self.assertAlmostEqual(sweep(variant(change),output='测点一')['cutoff'],1591.55,delta=.2)
if __name__=='__main__':unittest.main()
