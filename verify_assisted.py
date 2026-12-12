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

    def test_active_stages_and_ambiguous_ground(self):
        from analysis_plan import suggestions
        from verify_powered import fixture,op_fixture
        op=op_fixture()
        mos=fixture([('M1','GENERIC-NMOS-1',dict(D='OUT',G='IN',S='GND',B='GND')),
                     ('R1','10k',{'1':'OUT','2':'VCC'})])
        for graph,kind in [(op,'opamp'),(mos,'mos')]:
            plan=suggestions(graph)[0]
            self.assertEqual(plan['kind'],kind)
            self.assertEqual(plan['settings']['supply'],'VCC')
            self.assertTrue(run(dict(graph=graph,**plan['settings']))['samples'])
        op['parts'].append(dict(kind='R',ref='R4',nets=['VCC','AGND']))
        self.assertEqual(suggestions(op),[])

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

class TraceStudy(unittest.TestCase):
    @staticmethod
    def board(name='before.epcb2'):
        import hashlib
        from pcb_import import parse_pcb
        raw=(Path(__file__).parent/'verification'/'contest-pcb'/name).read_bytes()
        return parse_pcb(raw)|dict(source_sha256=hashlib.sha256(raw).hexdigest())

    config=dict(net='VCC',source='J1.1',load='J2.1',height_mm=.2,er=4.2,voltage=3.3,
                reference_plane=True,resistance_ohm=4700,load_pf=100,edge_ns=1,limit_ns=300)

    def test_schematic_pin_pairing_and_timing_margin(self):
        from contest_circuit import load_fixture
        from pcb_trace import match_rc,execute
        project=self.board('i2c-test.epcb2')
        graph=load_fixture('i2c')['graph']
        match=match_rc(graph,project['pcb'])
        self.assertEqual((match['source'],match['load']),('R1.2','CBUS.2'))
        self.assertAlmostEqual(match['resistance_ohm'],4700)
        self.assertAlmostEqual(match['load_pf'],100)
        settings=self.config|dict(net='SDA',source='R1.2',load='CBUS.2',resistance_ohm=3400)
        result=execute(project,settings)
        self.assertTrue(result['ideal']['within_limit'])
        self.assertFalse(result['routed']['within_limit'])
        project['pcb']['pads'][1]['net']='SCL'
        with self.assertRaisesRegex(ValueError,'四个'):
            match_rc(graph,project['pcb'])

    def test_analytic_rise_and_segment_continuity(self):
        import math
        from pcb_trace import execute
        for case in ('before.epcb2','before.kicad_pcb','after.epcb2'):
            with self.subTest(case=case):
                project=self.board(case)
                result=execute(project,self.config)
                total=result['total']
                width=.5 if case.startswith('after') else .25
                self.assertAlmostEqual(total['length_mm'],60)
                self.assertAlmostEqual(total['resistance_ohm'],1.72e-8*.06/(width*.001*35e-6))
                self.assertAlmostEqual(result['ideal']['rise_ns'],470*math.log(7/3),delta=.01)
                tau=4700*(100e-12+total['capacitance_F'])
                self.assertAlmostEqual(result['routed']['rise_ns'],tau*math.log(7/3)*1e9,delta=.1)
                self.assertFalse(result['routed']['within_limit'])
                self.assertAlmostEqual(total['inductance_H']*total['capacitance_F']/total['delay_s']**2,1,places=7)

    def test_route_input_and_reverse(self):
        from pcb_trace import extract
        project=self.board()
        segments,total=extract(project,self.config|dict(source='J2.1',load='J1.1'))
        self.assertEqual(segments[0]['start'],[80.,40.])
        self.assertEqual(segments[-1]['end'],[20.,40.])
        self.assertEqual(total['length_mm'],60.)
        for config in (dict(reference_plane=False),dict(load='J2.2'),dict(er=0),dict(height_mm=None)):
            with self.assertRaises(ValueError):
                extract(project,self.config|config)
        project['pcb']['segments'].pop(1)
        with self.assertRaisesRegex(ValueError,'不连续'):
            extract(project,self.config)

    def test_unsupported_topology(self):
        from pcb_trace import extract
        project=self.board()
        project['pcb']['zones']=1
        with self.assertRaisesRegex(ValueError,'覆铜'):
            extract(project,self.config)
        project=self.board()
        project['pcb']['vias'].append({'net':'VCC'})
        with self.assertRaisesRegex(ValueError,'过孔'):
            extract(project,self.config)
        project=self.board()
        project['pcb']['segments'].append(dict(net='VCC',layer='F.Cu',width=.25,
                                               start=[35.,40.],end=[35.,25.]))
        with self.assertRaisesRegex(ValueError,'分支'):
            extract(project,self.config)
