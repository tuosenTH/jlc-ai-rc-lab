"""Regression checks for physical contacts and topology-guided simulation."""
from pathlib import Path
import unittest
from contact_models import identify
from solver import run


def sample(name):
    from circuit import parse_project
    return parse_project((Path(__file__).parent/'examples'/(name+'.eprj')).read_bytes())


class Contacts(unittest.TestCase):
    def test_only_supported_contact_maps(self):
        p=dict(kind='UNSUPPORTED',unresolved=['missing'],ref='SW1',value='FATAR_KEYBED',
               pin_numbers=['4','1','2','3'],nets=['a','b','c','d'])
        self.assertEqual(identify(p),'dual')
        self.assertIsNone(identify(p|dict(value='unknown')))
        self.assertIsNone(identify(p|dict(pin_numbers=['1','1','2','3'])))
        tp=p|dict(ref='TP3',value='TestPoint',pin_numbers=['1'],nets=['out'])
        self.assertEqual(identify(tp),'probe')
        self.assertIsNone(identify(tp|dict(value='IC')))

    def test_switch_transient(self):
        parts=[dict(id='s',ref='SW1',kind='CONTACT',nets=['a','b'],pin_numbers=['1','2'],
                    contact='spst',model_setting='pulse'),
               dict(id='r',ref='R1',kind='R',value='10k',nets=['b','g'])]
        graph=dict(issues=[],nets=['a','b','g'],parts=parts)
        task=dict(input='a',output='b',ground='g',analysis='tran',amplitude=0,bias=3.3,cycles=6,graph=graph)
        rows=run(task)['samples']
        for t,voltage in [(0.0005,0),(0.003,3.3),(0.0055,0)]:
            self.assertAlmostEqual(min(rows,key=lambda row:abs(row[0]-t))[2],voltage,delta=.001)
        with self.assertRaisesRegex(ValueError,'瞬态'):
            run(task|dict(analysis='ac'))
