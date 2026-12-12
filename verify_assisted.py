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

class Recognition(unittest.TestCase):
    def test_measurement_plans(self):
        from analysis_plan import suggestions
        from contest_circuit import load_fixture
        from contest_divider_closure import graph,demo_files
        for name,kind in [('RC-lowpass','filter'),('RC-highpass','filter'),
                          ('Diode-rectifier','rectifier'),('BJT-PNP','bjt'),('BJT-common-emitter','bjt')]:
            with self.subTest(name=name):
                g=sample(name)
                plan=next(p for p in suggestions(g) if p['kind']==kind)
                self.assertEqual(plan['settings']['ground'],'GND')
                self.assertTrue(run(dict(graph=g,**plan['settings']))['samples'])
        self.assertEqual(suggestions(load_fixture('i2c')['graph'])[0]['kind'],'i2c')
        self.assertEqual(suggestions(graph(demo_files()))[0]['kind'],'divider')

    def test_matrix_current_and_unrelated_nodes(self):
        from analysis_plan import suggestions
        parts=[dict(id='sw',ref='SW1',kind='CONTACT',contact='dual',model_setting='0',
                    pin_numbers=['1','2','3','4'],nets=['br','k1','mk','k2'])]
        for n in (1,2):
            parts.append(dict(id=f'd{n}',ref=f'D{n}',kind='D',value='GENERIC-SI-DIODE',
                              nets=['scan',f'k{n}'],pin_roles=['A','K']))
        g=dict(parts=parts,nets=['scan','br','mk','k1','k2'],issues=[])
        plan=suggestions(g)[0]
        self.assertEqual(plan['keys'][0]['rows'],['br','mk'])
        task=dict(graph=g,matrix=dict(ref='SW1',voltage=3.3,pull=10000,delay=1.5))
        result=run(task)
        row=min(result['samples'],key=lambda x:abs(x[0]-.0015))
        self.assertGreater(row[2],2)
        self.assertLess(abs(row[3]),.001)
        self.assertEqual(parts[0]['model_setting'],'0')
        with self.assertRaises(ValueError):
            run(task|dict(matrix=task['matrix']|dict(delay=-1)))
        parts[2]['nets'][0]='other'
        self.assertEqual(suggestions(g),[])
