"""Independent physical and fail-closed regressions; --real optionally reads installed EDA project."""
from pathlib import Path
import copy,json,math,os,re,sys,unittest
from unittest.mock import patch
HERE=Path(__file__).resolve().parent; ROOT=HERE.parents[1];sys.path.insert(0,str(ROOT))
from contest_circuit import execute,load_fixture,digest
from circuit import magnitude
RC=dict(analysis='rc_cutoff',input='IN',output='OUT',ground='GND',resistor_ref='R1',capacitor_ref='C1')
I2C=dict(analysis='i2c_rise',signal='SDA',ground='GND',pullup_ref='R1',supply_V=3.3,pullup_candidates_ohm=[4700,2200],limit_ns=300)
REAL='--real' in sys.argv
if REAL:sys.argv.remove('--real')
class Physical(unittest.TestCase):
    def test_independent_protel_nets_and_values(self):
        txt=(ROOT/'verification'/'RC-lowpass-EDA.net').read_text(encoding='utf-8-sig')
        self.assertTrue(txt.startswith('PROTEL NETLIST 2.0'));expected={};values={}
        for block in re.findall(r'(?ms)^\(\s*\n(.*?)^\)',txt):
            net,*pins=block.strip().splitlines()
            for pin in pins:
                ref,n=pin.strip().split()[0].rsplit('-',1);expected[ref,n]=net.strip()
        for block in re.findall(r'(?ms)^\[\s*\n(.*?)^\]',txt):
            p=block.strip().splitlines();values[p[p.index('Designator')+1]]=p[p.index('Value')+1]
        a,b=load_fixture('rc100'),load_fixture('rc200');self.assertNotEqual(a['source_files'],b['source_files'])
        for project in (a,b):
            seen={(p['ref'],n):net for p in project['graph']['parts'] for n,net in zip(p['pin_numbers'],p['nets'])}
            self.assertEqual(len(expected),4);self.assertEqual(seen,expected)
        for p in a['graph']['parts']:self.assertEqual(magnitude(p['value'],p['kind']),magnitude(values[p['ref']],p['kind']))
    def test_independent_native_revision(self):
        for name,want in [('rc100',1591.55),('rc200',795.77)]:
            out=execute(RC,load_fixture(name));self.assertEqual(out['status'],'completed',out.get('error'))
            c,=out['cases'];self.assertAlmostEqual(c['metrics']['cutoff_Hz'],want,delta=2)
            self.assertGreater(len(c['waveform']['rows']),300);self.assertTrue(any('ngspice-' in l for l in c['log']))
    def test_unknown_short_wrong_nominal(self):
        g=load_fixture('rc100')['graph']
        for t in [dict(RC,output='BAD'),dict(RC,output='IN'),dict(RC,resistance_ohm=2000)]:self.assertEqual(execute(t,g)['status'],'needs_input')
        g['parts'].append(dict(ref='U2',kind='UNSUPPORTED',nets=['OUT','GND']));self.assertEqual(execute(RC,g)['status'],'needs_input')
    def test_loaded_passband(self):
        g=load_fixture('rc100')['graph'];g['parts'].append(dict(ref='R2',kind='R',value='1k',nets=['OUT','GND']))
        c,=execute(RC,g)['cases'];self.assertAlmostEqual(c['metrics']['cutoff_Hz'],3183.10,delta=2)
        self.assertAlmostEqual(c['metrics']['low_frequency_gain_dB'],-6.0206,places=3);self.assertIn('Rload0',c['netlist'])
    def test_i2c_real_edges(self):
        out=execute(dict(I2C,bus_capacitance_pF=100),load_fixture('i2c'))
        self.assertEqual(out['status'],'completed',out.get('error'));self.assertEqual([c['verdict'] for c in out['cases']],['fail','pass'])
        for c,want in zip(out['cases'],[398.23,186.41]):
            m=c['metrics'];self.assertAlmostEqual(m['rise_ns'],want,delta=.1);self.assertEqual(m['sink_check'],'unknown')
            self.assertAlmostEqual(m['t70_ns']-m['t30_ns'],m['rise_ns']);self.assertIn('Sod sda 0 gate 0 OD',c['netlist'])
    def test_corner_and_sink(self):
        out=execute(dict(I2C,bus_capacitance_range_pF=[50,200],sink_mA=.8,vol_max_V=.4),load_fixture('i2c'))
        self.assertEqual(out['status'],'completed',out.get('error'));self.assertEqual([c['verdict'] for c in out['cases']],['pass','fail','pass','fail'])
        self.assertEqual([c['metrics']['sink_check'] for c in out['cases']],['pass','pass','fail','fail'])
    def test_incomplete(self):
        g=load_fixture('i2c');self.assertEqual(execute(I2C,g)['status'],'needs_input')
        t=dict(I2C,bus_capacitance_pF=100);del t['limit_ns']
        self.assertEqual(execute(t,g)['status'],'needs_input')
        self.assertEqual(execute(dict(t,mode='fast',limit_ns=1000),g)['status'],'invalid')
        self.assertEqual(execute(dict(t,mode='fast',bus_capacitance_range_pF=[50,150]),g)['status'],'invalid')
    def test_no_solver_no_substitute(self):
        with patch.dict(os.environ,{'NGSPICE_DLL':str(HERE/'nonexistent.dll')}):out=execute(RC,load_fixture('rc100'))
        self.assertEqual(out['status'],'solver_failed');self.assertFalse(out['cases'])
    @unittest.skipUnless(REAL,'run --real to read additional local EDA project')
    def test_read_only_external_native_project(self):
        from import_eprj3 import import_eprj3
        from editor_topology import compile_document
        p=Path.home()/'Documents'/'LCEDA-Pro'/'projects'/'EDA CLI 验证样板 - RC 分压滤波'
        files={x.relative_to(p).as_posix():x.read_bytes() for x in p.rglob('*') if x.is_file() and x.suffix in ('.eprj3','.esch2','.esym2','.edev2')}
        g=compile_document(import_eprj3(files));project={'name':p.name,'source_files':{k:digest(v) for k,v in files.items()},'graph':g}
        out=execute(dict(RC,input='VIN',output='VOUT'),project);self.assertEqual(out['status'],'completed',out.get('error'))
        c,=out['cases'];self.assertEqual(c['parameters']['loads_ohm'],{'R2':10000.});self.assertAlmostEqual(c['metrics']['cutoff_Hz'],1750.7044,delta=2)
        dest=HERE/'evidence'/'external-loaded-rc';dest.mkdir(parents=True,exist_ok=True)
        (dest/'report.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
if __name__=='__main__':unittest.main(verbosity=2)
