"""Safety contract: a displayed verdict is the result of the existing binding checks, with no board writes."""
from copy import deepcopy
from pathlib import Path
import unittest
from circuit import parse_project
from sheet_service import lookup,execute,binding_preview
ROOT=Path(__file__).resolve().parent
class PreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph=parse_project((ROOT/'examples'/'Datasheet-rectifier.eprj').read_bytes())
        cls.part=next(p for p in cls.graph['parts'] if p['unresolved'])
        cls.good=execute(lookup('C7428000'),False)
    def test_ready_nonmutating(self):
        before=deepcopy(self.graph)
        self.assertEqual(binding_preview(self.graph,self.part['id'],self.good)['status'],'ready')
        self.assertEqual(self.graph,before)
    def test_needs_pins(self):
        g=deepcopy(self.graph);p=next(p for p in g['parts'] if p['id']==self.part['id'])
        p['pin_roles']=['1','2']
        check=binding_preview(g,p['id'],self.good)
        self.assertEqual(check['status'],'needs_pins');self.assertEqual(check['roles'],['A','K'])
        self.assertEqual(p['pin_roles'],['1','2'])
    def test_conflict_and_failed_test(self):
        for field,value in [('conflict','资料冲突'),('passed',False)]:
            r=deepcopy(self.good);r['spec' if field=='conflict' else 'check'][field]=value
            self.assertEqual(binding_preview(self.graph,self.part['id'],r)['status'],'blocked')
    def test_mismatch_and_expired(self):
        wrong=execute(lookup('C266551'),False)
        self.assertEqual(binding_preview(self.graph,self.part['id'],wrong)['status'],'blocked')
        self.assertEqual(binding_preview(None,self.part['id'],self.good)['status'],'expired')
    def test_unsupported_package(self):
        r=deepcopy(self.good);r['spec']['kind']='OP'
        check=binding_preview(self.graph,self.part['id'],r);self.assertEqual(check['status'],'blocked')
        self.assertIn('封装映射',check['reason'])

    def test_group_requires_identical_physical_mapping(self):
        from sheet_service import apply_matching
        parts=[]
        for i in range(1,7):
            part=deepcopy(self.part)
            part.update(id=f'p{i}',ref=f'D{i}',unresolved=[f'D{i} 缺模型'])
            part['sourceMetadata']={'manufacturer':'厂商 A','mpn':'B0520W','package':'SOD-123',
                                    'sku':part['sku'],'pins':[{'number':n} for n in part['pin_numbers']]}
            parts.append(part)
        parts[2]['sourceMetadata']['package']='SOD-323'
        parts[3]['pin_roles'].reverse()
        parts[4]['sourceMetadata']['pins'][0]['nc']=True
        parts[5]['sourceMetadata']['manufacturer']='厂商 B'
        graph={'parts':parts,'issues':[p['unresolved'][0] for p in parts]+['TP5 未连接']}
        batch=binding_preview(graph,'p1',self.good)['batch']
        self.assertEqual(batch['refs'],['D1','D2'])
        result,refs=apply_matching(graph,'p1',self.good,batch['revision'])
        self.assertEqual(refs,batch['refs'])
        self.assertEqual(result['issues'],graph['issues'][2:])
        self.assertEqual(len(graph['issues']),7)
        with self.assertRaisesRegex(ValueError,'已变化'):
            apply_matching(graph|{'simulation_sha256':'changed'},'p1',self.good,batch['revision'])

    def test_duplicate_pads_and_unconnected_networks(self):
        from pin_comparison import compare_pins
        graph={'parts':[dict(id='x',ref='CN1',pin_numbers=['1','2','3'],nets=['T0','N_auto_1','T1'],
                              sourceMetadata={'pins':[{'id':'2','number':'2','nc':True}]})]}
        board={'footprints':[{'ref':'CN1'}],
               'pads':[dict(ref='CN1',number=pin,net=net) for pin,net in
                       [('1','T0'),('1','T0'),('2',''),('3','T1'),('3','T2'),('4','GND')]]}
        result=compare_pins(graph,board)
        self.assertEqual((result['matched'],result['nc'],result['review']),(1,1,2))
        self.assertEqual(result['rows'][2]['status'],'引脚不唯一')
        self.assertEqual(result['rows'][3]['status'],'原理图缺少引脚')
