"""Engine tests for models, true V2 EPRJ roles, phase and rail limits."""
import math,sqlite3,tempfile,unittest
from contextlib import closing
from itertools import count
from pathlib import Path
from tools.make_samples import ROOT,STYLES,attr,build,encode,ident,symbol
from circuit import parse_project,EDUCATIONAL_MODELS
from solver import run

RECIPE={'U':(('OUT',20,0),('VN',0,-20),('POS',-20,10),('VP',0,20),('NEG',-20,-10)),
        'M':(('G',-20,0),('B',0,-20),('D',20,20),('S',20,-20))}
def fixture(parts):
    with tempfile.TemporaryDirectory() as d:
        fn=Path(d)/'powered.eprj';build(fn)
        with closing(sqlite3.connect(fn)) as db, db:
            project=db.execute('select uuid from projects').fetchone()[0]
            for name in ('components','devices','attributes'):db.execute('delete from '+name)
            ids=count(1)
            rows=[['DOCTYPE','SCH','1.1'],['HEAD',{'originX':0,'originY':0,'version':'2','maxId':1000}],*STYLES]
            for i,(ref,model,nets) in enumerate(parts,1):
                k=ref[0];x=i*180;y=200
                sid,did=ident(ref+'/symbol'),ident(ref+'/device')
                if k=='R':
                    pin_names=[('1',-20,0),('2',20,0)]
                    body=symbol(k)
                else:
                    pin_names=RECIPE[k]
                    body=[['DOCTYPE','SYMBOL','1.1'],['HEAD',{'symbolType':2,'originX':0,'originY':0,'version':'0.13.0'}],
                          *STYLES,['PART',k+'.1',{'BBOX':[-20,-20,20,20]}]]
                    for j,(name,nx,ny) in enumerate(pin_names,1):
                        pin=f'e{10*j}'
                        body.extend([['PIN',pin,1,None,nx,ny,10,0,None,0,0,1],
                                     attr(10*j+1,pin,'NUMBER',str(j)),attr(10*j+2,pin,'NAME',name)])
                db.execute('insert into components(uuid,title,display_title,description,ticket,project_uuid,docType,dataStr) values(?,?,?,?,1,?,2,?)',
                           (sid,k,k,'',project,encode(body)))
                db.execute('insert into devices(uuid,title,display_title,description,ticket,project_uuid,symbol_type) values(?,?,?,?,1,?,2)',
                           (did,model,model,'',project))
                n=next(ids);cp=f'e{n}'
                rows.extend([['COMPONENT',cp,k+'.1',x,y,0,0,{},0],
                             attr(next(ids),cp,'Symbol',sid),attr(next(ids),cp,'Device',did),
                             attr(next(ids),cp,'Designator',ref),attr(next(ids),cp,'Value',model)])
                for name,px,py in pin_names:
                    n=next(ids);wp=f'e{n}';xx=x+px;yy=y+py
                    endx=xx+(25 if px>0 else -25 if px<0 else 0);endy=yy+(20 if py>=0 else -20) if px==0 else yy
                    rows.extend([['WIRE',wp,[[xx,yy,endx,endy]],'line',0],attr(next(ids),wp,'NET',nets[name])])
            db.execute('update documents set dataStr=? where docType=1',(encode(rows),))
        return parse_project(fn.read_bytes())

def operating(graph,**kwargs):
    assert graph['issues']==[],graph['issues']
    return run(dict(graph=graph,input='IN',output='OUT',ground='GND',supply='VCC',supply_V=5,**kwargs))

def op_fixture(model='GENERIC-OPAMP-1',vp='VCC',vn='GND'):
    return fixture([('U1',model,dict(POS='IN',NEG='OUT',VP=vp,VN=vn,OUT='OUT')),
                    ('R1','10k',{'1':'OUT','2':'GND'}),('R2','1M',{'1':'VCC','2':'GND'})])

def inverter():
    return fixture([('M1','GENERIC-NMOS-1',dict(D='OUT',G='IN',S='GND',B='GND')),
                    ('M2','GENERIC-PMOS-1',dict(D='OUT',G='IN',S='VCC',B='VCC')),
                    ('R1','1M',{'1':'OUT','2':'GND'})])

def result_column(result,name):
    return result['columns'].index(name)

class PoweredModels(unittest.TestCase):
    def test_parser_orders_roles_nets_and_scopes(self):
        o=op_fixture()
        p=o['parts'][0]
        self.assertEqual(p['pin_roles'],['POS','NEG','VP','VN','OUT'])
        self.assertEqual(p['pin_numbers'],['3','5','4','2','1'])
        self.assertEqual(p['nets'],['IN','OUT','VCC','GND','OUT'])
        self.assertEqual((p['kind'],p['model_type']),('U','OPAMP'))
        self.assertIn('教学',p['model_scope'])
        m=inverter()
        self.assertEqual(m['parts'][1]['pin_roles'],['D','G','S','B'])
        self.assertEqual(m['parts'][1]['nets'],['OUT','IN','VCC','VCC'])
        self.assertEqual((m['parts'][1]['kind'],m['parts'][1]['model_type']),('M','PMOS'))
    def test_wrong_family_not_allowed(self):
        g=op_fixture('GENERIC-PMOS-1')
        self.assertTrue(g['parts'][0]['unresolved'])
        self.assertNotIn('model_scope',g['parts'][0])
    def test_op_amp_requires_real_rails(self):
        with self.assertRaisesRegex(ValueError,'VP'):
            operating(op_fixture(vn='VCC'),analysis='dc')
        with self.assertRaisesRegex(ValueError,'2–15 V'):
            run(dict(graph=op_fixture(),input='IN',output='OUT',ground='GND',analysis='dc',supply='VCC',supply_V=1))
        with self.assertRaisesRegex(ValueError,'VP'):
            run(dict(graph=op_fixture(),input='IN',output='OUT',ground='GND',analysis='dc'))
    def test_op_amp_ac_closed_loop(self):
        signal=operating(op_fixture(),analysis='ac',bias=2.5,start=100,stop=4e6)
        gain=min(signal['samples'],key=lambda row:abs(row[0]-1000))[1]
        self.assertLess(abs(gain),.06)
        self.assertTrue(.95e6<signal['cutoff']<1.05e6,signal['cutoff'])
        print('op-amp 1 kHz gain dB / unity bandwidth Hz',gain,signal['cutoff'])
    def test_op_amp_transient_follows_and_clips(self):
        s=operating(op_fixture(),analysis='tran',hz=1000,amplitude=2.6,bias=2.5)
        core=[x for x in s['samples'] if 2.7<x[1]<3.6]
        self.assertLess(max(abs(x[1]-x[2]) for x in core),.02)
        low,high=min(x[2] for x in s['samples']),max(x[2] for x in s['samples'])
        self.assertTrue(.09<low<.12 and 4.86<high<4.92,(low,high))
        self.assertTrue(all(abs(x[result_column(s,'U1.VSUPPLY_V')]-5)<1e-8 for x in s['samples']))
        print('op-amp clipping min/max V',low,high)
    def test_comparator_dc_numerical_threshold(self):
        g=fixture([('U1','GENERIC-COMP-1',dict(POS='IN',NEG='REF',VP='VCC',VN='GND',OUT='OUT')),
                   ('R1','10k',{'1':'VCC','2':'REF'}),('R2','10k',{'1':'REF','2':'GND'}),('R3','10k',{'1':'OUT','2':'GND'})])
        result=operating(g,analysis='dc',dc_start=0,dc_stop=5)
        rows=result['samples']
        lo,hi=rows[0][2],rows[-1][2]
        mid=min(rows,key=lambda p:abs(p[2]-(lo+hi)/2))[1]
        self.assertTrue(.08<lo<.12 and 4.83<hi<4.92 and abs(mid-2.5)<.02,(lo,hi,mid))
        print('comparator low/high/threshold V',lo,hi,mid)
    def test_nmos_pmos_cmos_dc_and_signed_observables(self):
        s=operating(inverter(),analysis='dc',dc_start=0,dc_stop=5)
        rows=s['samples'];lo,hi=rows[-1][2],rows[0][2]
        self.assertTrue(lo<.03 and hi>4.97,(lo,hi))
        threshold=min(rows,key=lambda p:abs(p[2]-2.5))[1]
        self.assertTrue(2.15<threshold<2.85,threshold)
        p=result_column(s,'M2.ID_mA')
        self.assertLess(rows[0][p],0)
        self.assertGreater(max(x[result_column(s,'M1.ID_mA')] for x in rows),.05)
        self.assertAlmostEqual(rows[0][result_column(s,'M2.VGS_V')],-5,places=4)
        print('CMOS 5 V output low/high, switching input V',lo,hi,threshold)
    def test_nmos_pmos_cmos_transient(self):
        s=operating(inverter(),analysis='tran',wave='pulse',hz=1000,amplitude=2.5,bias=2.5)
        rows=s['samples'];samples=[x for x in rows if .0001<x[0]<.00045]
        self.assertGreater(len(samples),40)
        self.assertLess(max(x[2] for x in samples),.03)
        samples=[x for x in rows if .0006<x[0]<.0009]
        self.assertGreater(min(x[2] for x in samples),4.97)

if __name__=='__main__':unittest.main()
