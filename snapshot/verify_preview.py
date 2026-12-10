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
