from pathlib import Path
import hashlib, json, math, sys, tempfile, unittest
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1];sys.path.insert(0,str(ROOT))
from contest_eda import inspect_project,parity,protel,snapshot
from circuit import magnitude
from solver import solve_deck
REF=ROOT/'verification/RC-lowpass-EDA.net'
P100=ROOT/'examples/RC-lowpass.eprj'
P200=ROOT/'examples/RC-lowpass-200n.eprj'

def transfer():
    comp=protel(REF.read_text(encoding='utf-8-sig'))
    assert set(comp)=={'R1','C1'}
    nodes={'IN':'ni','OUT':'no','GND':'0'};cards=[]
    for r,k in comp.items():
        assert set(k['pins'])=={'1','2'}
        cards.append('%s %s %s %.14g'%(r,nodes[k['pins']['1']],nodes[k['pins']['2']],magnitude(k['value'],r[0])))
    def gains(cards):
        v,_=solve_deck(['RC reference','VTEST ni 0 AC 1',*cards,'.ac dec 100 10 100000','.end'],['frequency','no'])
        return [n.real for n in v['frequency']],v['no']
    f,x=gains(cards);_,y=gains(['R1 ni no 1000','C1 no 0 100n'])
    cutoff=1/(2*math.pi*1e3*100e-9)
    return {'frequencyPoints':len(f),'maxComplexDifferenceVsHandDeck':max(abs(a-b) for a,b in zip(x,y)),'maxComplexDifferenceVsTheory':max(abs(a-1/(1+1j*(n/cutoff))) for n,a in zip(f,x)),'theoryCutoffHz':cutoff,'source':'Original Protel2 design netlist + explicit test source, not an official simulation netlist','sourceSha256':hashlib.sha256(REF.read_bytes()).hexdigest()}

class Cases(unittest.TestCase):
    def test_reference(self):
        b=protel(REF.read_text(encoding='utf-8-sig'))
        self.assertEqual(parity(inspect_project(P100)['parts'],b),{'match':True,'checkedComponents':2,'checkedPins':4,'differences':[]})
        self.assertEqual(parity(inspect_project(P200)['parts'],b)['differences'],[{'ref':'C1','nativeValue':'200nF','officialValue':'100nF'}])
    def test_pin_swap_and_units(self):
        a=inspect_project(P100)['parts'];b=protel(REF.read_text(encoding='utf-8-sig'))
        a[0]['value']='1000Ω';self.assertTrue(parity(a,b)['match'])
        a[0]['pins']={'1':'OUT','2':'IN'};self.assertFalse(parity(a,b)['match'])
    def test_duplicate_pin(self):
        s=REF.read_text(encoding='utf-8-sig').replace('C1-1 C-1','R1-1 C-1')
        with self.assertRaises(ValueError):protel(s)
    def test_manifest(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'example.eprj3';p.write_text(json.dumps({'format':'folder','profile':{'sheets':{'p':{'title':'P1','schematic_uuid':'s'}},'schematics':{'s':{'name':'Design'}}}}))
            with self.assertRaisesRegex(ValueError,'esch2'):inspect_project(p)
            (Path(t)/'second.eprj3').write_bytes(p.read_bytes())
            with self.assertRaisesRegex(ValueError,'恰有一个'):snapshot(t)
    def test_legacy_folder_manifest(self):
        from import_eprj3 import import_eprj3
        cfg=b'{"type":"DOCHEAD","ticket":1}||{"docType":"SCH","uuid":"left"}|\n'
        sheet=b'{"type":"DOCHEAD","ticket":2}||{"docType":"SCH_PAGE","uuid":"page01"}|\n'
        files={'Legacy.eprj3':b'{"format":"folder","name":"Legacy","config":"legacy records"}',
               'sch/Left/Left.ecfg':cfg,'sch/Left/First.esch2':sheet}
        imported=import_eprj3(files)
        self.assertEqual(imported['pages'][0]['id'],'s_page01')
        self.assertEqual(imported['pages'][0]['schematicGroup'],'Left')
        files['sch/Left/Second.esch2']=sheet
        with self.assertRaisesRegex(ValueError,'重复'):
            import_eprj3(files)

    def test_group_selection_precedes_compilation(self):
        import base64
        from native_eda import import_web_document
        files={'multi.eprj3':b'{"format":"folder","config":"native"}'}
        for group in ('Left','Right'):
            files[f'sch/{group}/{group}.ecfg']=b'{"type":"DOCHEAD"}||{"docType":"SCH","uuid":"group"}|'
            for page in ('A','B'):
                head=json.dumps({'docType':'SCH_PAGE','uuid':group+page})
                files[f'sch/{group}/{page}.esch2']=('{"type":"DOCHEAD"}||'+head+'|').encode()
        body={'name':'multi','files':{k:base64.b64encode(v).decode() for k,v in files.items()}}
        def request(**kw):
            return json.dumps(body|kw).encode()
        choices=import_web_document('eprj3',request(),editor=False)
        self.assertEqual([g['name'] for g in choices['schematicGroups']],['Left','Right'])
        self.assertEqual(len(import_web_document('eprj3',request(),editor=True)['pages']),4)
        for mode in (True,False):
            doc=import_web_document('eprj3',request(schematicGroup='Right'),editor=mode)
            self.assertEqual([p['id'] for p in doc['pages']],['s_RightA','s_RightB'])
            self.assertEqual(doc['rootPageId'],'s_RightA')
        with self.assertRaisesRegex(ValueError,'重新选择'):
            import_web_document('eprj3',request(schematicGroup='missing'),editor=False)

    def test_live_blocker_and_active_tab_guard(self):
        from unittest.mock import patch
        from contest_eda import collect,live
        off={'hasCurrent':False,'state':'notLoaded','active':None,'sheets':[],'pcbs':[]}
        with patch('contest_eda.checked',return_value=off) as inv:
            out=collect(P100,'sid',None,None,False);self.assertEqual(inv.call_count,1)
            self.assertTrue(all(x['status']=='unavailable' for x in out['exports'].values()))
        visible=dict(off,hasCurrent=True,state='ready',active={'id':'other'},sheets=[{'id':'page'}])
        with patch('contest_eda.checked',return_value=visible) as inv:
            collect(P100,'sid',None,None,True);self.assertEqual(inv.call_count,1)
        with patch('contest_eda.cli',return_value=[]) as cmd:
            with self.assertRaisesRegex(ValueError,'未找到唯一'):live(P100,reuse=True)
            cmd.assert_called_once_with('session','list')
    def test_numerics(self):
        v=transfer();self.assertGreater(v['frequencyPoints'],100);self.assertLess(v['maxComplexDifferenceVsTheory'],1e-8);self.assertLess(v['maxComplexDifferenceVsHandDeck'],1e-8)
if __name__=='__main__':
    if '--metrics' in sys.argv:print(json.dumps(transfer(),indent=2))
    else:unittest.main()

