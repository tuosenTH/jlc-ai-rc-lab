"""End-to-end device acceptance tests with independent physical bounds."""
import math
import unittest
from pathlib import Path

from circuit import CATALOG,model_available,parse_project
from solver import run
import sqlite3
from circuit import records
from tools.make_samples import encode

ROOT=Path(__file__).parent
def simulate(name, mode, **kwargs):
    g=parse_project((ROOT/'examples'/(name+'.eprj')).read_bytes())
    task=dict(graph=g,input='IN',output='OUT',ground='GND',analysis=mode,
              supply='VCC' if 'VCC' in g['nets'] else '',start=10,stop=1e5)
    return run(task|kwargs)

class Devices(unittest.TestCase):
    def test_rectifier(self):
        r=simulate('Diode-rectifier','tran',amplitude=2,bias=0)
        rows=r['samples'];peak=max(p[2] for p in rows)
        self.assertTrue(1.2<peak<1.5)
        self.assertLess(max(abs(p[2]) for p in rows if p[1]<-1),.001)
        self.assertLess(max(abs(p[2]-p[3]) for p in rows),.002) # 1 kΩ: volts match mA
    def test_gain(self):
        for name,bias in [('BJT-common-emitter',1),('BJT-PNP',4)]:
            rows=simulate(name,'tran',bias=bias,amplitude=.03)['samples']
            lo=min(rows,key=lambda p:p[1]);hi=max(rows,key=lambda p:p[1])
            gain=(hi[2]-lo[2])/(hi[1]-lo[1])
            self.assertTrue(-10<gain<-1)
    def test_switch(self):
        rows=simulate('BJT-common-emitter','tran',wave='pulse',bias=2.5,amplitude=2.5)['samples']
        self.assertLess(min(p[2] for p in rows if p[1]>4.9),.2)
        self.assertGreater(max(p[2] for p in rows if p[1]<.1),4.9)
    def test_regions(self):
        r=simulate('BJT-common-emitter','dc')
        self.assertEqual([x['name'] for x in r['channels']][-2:],['Q1.VCE','Q1.VBE'])
        rows=r['samples'];off,linear,sat=[min(rows,key=lambda p:abs(p[0]-v)) for v in (0,1,5)]
        self.assertLess(abs(off[3]),.001)
        self.assertGreater(linear[5],linear[6]);self.assertGreater(linear[6],.5)
        self.assertLess(sat[5],.2);self.assertGreater(sat[6]-sat[5],.4)
    def test_pin_mapping(self):
        d=parse_project((ROOT/'examples/Diode-rectifier.eprj').read_bytes())
        diode=next(p for p in d['parts'] if p['kind']=='D')
        self.assertEqual(diode['pin_numbers'],['2','1'])
        self.assertEqual(diode['nets'],['IN','OUT'])
        q=parse_project((ROOT/'examples/BJT-common-emitter.eprj').read_bytes())
        bjt=next(p for p in q['parts'] if p['kind']=='Q')
        self.assertEqual(bjt['pin_numbers'],['3','1','2'])
        self.assertEqual(bjt['nets'],['OUT','BASE','GND'])
    def test_model_inventory(self):
        for model in ('GENERIC-SI-DIODE','GENERIC-NPN-1','GENERIC-PNP-1'):
            self.assertTrue(model_available(model),model)
        self.assertTrue(all(len(v['dc_endpoints_V'])==2 and len(v['sha256'])==64 for v in CATALOG.values()))
    def test_missing_model_is_reported_at_import(self):
        from unittest.mock import patch
        with patch('circuit.model_available',return_value=False):
            g=parse_project((ROOT/'examples/Diode-rectifier.eprj').read_bytes())
        diode=next(p for p in g['parts'] if p['kind']=='D')
        self.assertEqual(diode['value'],'GENERIC-SI-DIODE')
        self.assertIn('缺少对应仿真模型',diode['unresolved'][0])

    def test_numeric_pin_mapping(self):
        db=sqlite3.connect(':memory:')
        db.deserialize((ROOT/'examples/BJT-common-emitter.eprj').read_bytes())
        uid,raw=db.execute("select uuid,dataStr from components where title='Q'").fetchone()
        symbol=records(raw)
        for row in symbol:
            if row[0]=='ATTR' and row[3]=='NAME':row[4]='PIN'
        db.execute('update components set dataStr=? where uuid=?',(encode(symbol),uid));db.commit()
        graph=parse_project(db.serialize());db.close()
        task=dict(graph=graph,input='IN',output='OUT',ground='GND',supply='VCC',analysis='dc')
        part=next(p for p in graph['parts'] if p['kind']=='Q')
        with self.assertRaisesRegex(ValueError,'引脚角色'):run(task)
        with self.assertRaisesRegex(ValueError,'引脚角色'):run(task|{'pin_mapping':{part['id']:['B','B','E']}})
        manual=run(task|{'pin_mapping':{part['id']:['B','E','C']}})
        self.assertEqual(manual['samples'],simulate('BJT-common-emitter','dc')['samples'])

if __name__=='__main__':unittest.main()
