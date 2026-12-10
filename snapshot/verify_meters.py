import cmath,math,unittest
from pathlib import Path
from circuit import parse_project
from solver import parse_meters,run
ROOT=Path(__file__).resolve().parent
def fixture(name):return parse_project((ROOT/'examples'/f'{name}.eprj').read_bytes())
def vm(key='VM1',plus='OUT',minus='GND'):return dict(id=key,type='voltage',plus=plus,minus=minus)
def am(part,pin=0,key='AM1'):return dict(id=key,type='current',part=part['id'],pin=pin)
def pm(key='PM1'):return dict(id=key,type='supply')
def solve(g,**opts):return run(dict(graph=g,input='IN',output='OUT',ground='GND',**opts))
def branch(g,ref,pin_net):
    part=next(p for p in g['parts'] if p['ref']==ref)
    return part,part['nets'].index(pin_net)
def simple_supply():
    return {'issues':[],'nets':['IN','OUT','GND','VCC'],'parts':[
        {'id':'ele1','ref':'R1','kind':'R','value':'1k','nets':['VCC','GND']},
        {'id':'ele2','ref':'R2','kind':'R','value':'1k','nets':['IN','OUT']},
        {'id':'ele3','ref':'R3','kind':'R','value':'1k','nets':['OUT','GND']}]}
class MeterTests(unittest.TestCase):
    def test_legacy_and_unavailable(self):
        g=fixture('RC-lowpass')
        old=solve(g,analysis='ac',start=100,stop=10000)
        explicit=solve(g,analysis='ac',start=100,stop=10000,meters=[])
        self.assertEqual(set(old)|{'meters'},set(explicit))
        self.assertNotIn('meters',old)
        self.assertEqual(explicit['meters'],[])
        result=solve(g,analysis='ac',start=100,stop=10000,meters=[vm(),pm()])
        self.assertEqual(old['samples'],result['samples'])
        self.assertEqual(old['netlist'],result['netlist'])
        w=result['meters'][1]
        self.assertIsNone(w['point']);self.assertEqual(w['readings'],[]);self.assertEqual(w['series'],[])
        self.assertIn('独立供电',w['note'])
    def test_ac_differential_and_branch_phasors(self):
        graph=fixture('RC-lowpass')
        resistor,pin=branch(graph,'R1','IN')
        out=solve(graph,analysis='ac',start=100,stop=10000,meters=[vm(plus='IN',minus='OUT'),am(resistor,pin),am(resistor,pin,'AM2'),vm('VM0','GND','GND')])
        voltage,current,current2,zero=out['meters']
        self.assertEqual(voltage['axis'],'frequency_Hz')
        self.assertEqual(voltage['readings'][1]['unit'],'°');self.assertEqual(current['readings'][0]['unit'],'A')
        self.assertEqual(current['series'],current2['series'])
        self.assertEqual(out['netlist'].count('\nvamm'),1)
        for v,a,z in zip(voltage['series'],current['series'],zero['series']):
            f=v[0];theory=1-1/(1+2j*math.pi*f*1e-4)
            self.assertAlmostEqual(v[1],abs(theory),places=8)
            self.assertAlmostEqual(v[2],math.degrees(cmath.phase(theory)),places=7)
            self.assertAlmostEqual(a[1],abs(theory)/1000,places=10)
            self.assertAlmostEqual(a[2],math.degrees(cmath.phase(theory)),places=7)
            self.assertAlmostEqual(z[1],0,places=12);self.assertAlmostEqual(z[2],0,places=12)
        self.assertEqual(voltage['point'],voltage['series'][-1][0])
    def test_dc_supply_delivery_and_absorption(self):
        g=simple_supply()
        for volts,expected in [(5,.005),(-5,-.005)]:
            deck=solve(g,analysis='dc',dc_start=-1,dc_stop=1,supply='VCC',supply_V=volts,meters=[pm(),vm(plus='GND',minus='OUT')])
            power,voltage=deck['meters']
            self.assertEqual(power['axis'],'drive_V')
            self.assertAlmostEqual(power['point'],1)
            for x in power['series']:
                self.assertAlmostEqual(x[1],volts);self.assertAlmostEqual(x[2],expected);self.assertAlmostEqual(x[3],.025)
            self.assertAlmostEqual(voltage['readings'][0]['value'],-.5);self.assertAlmostEqual(voltage['readings'][0]['max'],.5)
        # Ideal test source drives current back into a different fixed supply through R1.
        g['parts'][0]['nets']=['VCC','IN']
        f=solve(g,analysis='dc',dc_start=5.5,dc_stop=6,supply='VCC',supply_V=5,meters=[pm()])
        self.assertAlmostEqual(f['meters'][0]['readings'][1]['value'],-.001)
        self.assertAlmostEqual(f['meters'][0]['readings'][2]['value'],-.005)
    def test_ac_supply_is_dc_point_with_bias(self):
        g=simple_supply();g['parts'][0]['nets']=['VCC','IN']
        f=solve(g,analysis='ac',start=500,stop=10000,bias=1.5,supply='VCC',supply_V=5,meters=[pm(),vm()])
        w=f['meters'][0]
        self.assertEqual(w['axis'],'operating_point');self.assertIn('偏置直流工作点',w['note'])
        self.assertEqual(len(w['series']),1)
        self.assertAlmostEqual(w['readings'][1]['value'],.0035)
        self.assertAlmostEqual(w['readings'][2]['value'],.0175)
        self.assertIn('.ac dec',f['netlist']);self.assertNotIn('\n.op',f['netlist'])
    def test_am_after_semantic_reordering_and_existing_diode_probe(self):
        g=fixture('Diode-rectifier');d=next(p for p in g['parts'] if p['kind']=='D')
        self.assertEqual(d['pin_roles'],['A','K'])
        d['nets'].reverse();d.update(pending_roles=['A','K'],pin_roles=['1','2'])
        w=solve(g,analysis='tran',hz=1000,amplitude=2,pin_mapping={d['id']:['K','A']},meters=[am(d,0,'AMK'),am(d,1,'AMA')])
        col=w['columns'].index(d['ref']+'.ID_mA')
        self.assertEqual(w['netlist'].count('\nvsense'),1)
        for a,b,c in zip(w['meters'][0]['series'],w['meters'][1]['series'],w['samples']):
            self.assertAlmostEqual(a[1],-b[1],places=8)
            self.assertAlmostEqual(b[1]*1000,c[col],places=8)
        self.assertGreater(w['meters'][1]['readings'][0]['max'],.0005)
    def test_capacitor_am_meter_transient(self):
        g=fixture('RC-lowpass');c1,pin=branch(g,'C1','OUT')
        w=solve(g,analysis='tran',hz=1000,amplitude=1,cycles=4,meters=[am(c1,pin),vm()])['meters']
        self.assertEqual(w[0]['axis'],'time_s');self.assertAlmostEqual(w[0]['point'],.004)
        self.assertLess(w[0]['readings'][0]['min'],-.0005)
        self.assertGreater(w[0]['readings'][0]['max'],.0005)
    def test_input_validation(self):
        g=simple_supply()
        for value in ({},[vm()]*9,[vm(),vm()],[vm(plus='INVALID')],[am(g['parts'][0],True)],
                      [am(g['parts'][0],-1)],[am({'id':'missing'},0)],[dict(id='VM1',type='not-valid')]):
            with self.subTest(value=value),self.assertRaises(ValueError):parse_meters(value,g)
    def test_generic_u_rail_measurement_uses_original_net(self):
        graph={'issues':[],'nets':['IN','OUT','GND','VCC'],'parts':[
            {'id':'u','ref':'U1','kind':'U','value':'GENERIC-OPAMP-1','nets':['IN','OUT','VCC','GND','OUT']},
            {'id':'r','ref':'R1','kind':'R','value':'10k','nets':['OUT','GND']}]}
        s=solve(graph,analysis='dc',dc_start=1,dc_stop=4,supply='VCC',supply_V=5,meters=[am(graph['parts'][0],2),pm()])
        self.assertAlmostEqual(s['samples'][200][2],2.5,places=3)
        self.assertIn('功耗没有建模',s['meters'][1]['note'])
        self.assertAlmostEqual(s['meters'][0]['readings'][0]['value'],0,places=9)
if __name__=='__main__':unittest.main()
