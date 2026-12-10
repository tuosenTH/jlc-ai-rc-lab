"""Regression tests for model miss, evidence-based generation, revision and safe reuse."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from collections import Counter
from circuit import parse_project
from solver import run
from sheet_service import lookup,execute,apply_candidate,save_local,restore_local
from sheet_models import FAMILIES

ROOT=Path(__file__).parent
class EvidenceTests(unittest.TestCase):
    def test_store_restore(self):
        raw=(ROOT/'examples/Datasheet-rectifier.eprj').read_bytes()
        g=parse_project(raw)
        missing=next(p for p in g['parts'] if p.get('unresolved'))
        item=execute(lookup('C7428000'),False)
        wrong=execute(lookup('C266551'),False)
        with self.assertRaises(ValueError):apply_candidate(g,missing['id'],wrong)
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,RC_LAB_GENERATED_DIR=temp):
            self.assertTrue(restore_local(g)['issues'])
            save_local(item);fixed=restore_local(parse_project(raw))
            self.assertFalse(fixed['issues']);self.assertTrue(g['issues'])
            r=run(dict(graph=fixed,input='IN',output='OUT',ground='GND',analysis='tran',amplitude=2))
            self.assertTrue(1.6<max(row[2] for row in r['samples'])<2)
    def test_conflicting_source_blocked(self):
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,RC_LAB_GENERATED_DIR=temp):
            for code in ('C2836082','C111205'):
                with self.assertRaises(ValueError):save_local(execute(lookup(code),False))
            self.assertFalse(list(Path(temp).glob('*')))
    def test_product_count_and_evidence(self):
        items=json.loads((ROOT/'datasheet_lab/results.json').read_text('utf8'))
        self.assertEqual(len({i['code'] for i in items}),170)
        self.assertEqual(Counter(i['template'] for i in items),Counter({k:10 for k in FAMILIES}))
        self.assertTrue(all(i['passed'] and i['evidence'] and i['url'].startswith('https://item.szlcsc.com/') for i in items))
    @unittest.skipUnless(all(importlib.util.find_spec(module) for module in ("fitz","requests","bs4")),
                         "安装资料读取依赖后复验 PDF 工况")
    def test_pdf_columns_and_temperature(self):
        import fitz
        from link_model_assistant import run_query

        for header,status in [('Typical values at 75 C','insufficient'),
                              ('Typical values at 25 C','insufficient'),
                              ('Maximum values at 75 C','insufficient'),
                              ('Maximum values at 25 C','model_ready')]:
            with self.subTest(header=header),fitz.open() as doc:
                doc.new_page().insert_text((40,60),'BAT46JFILM\nForward voltage drop\n'+header+
                                          '\nIF = 1 mA 0.30 V\nIF = 10 mA 0.45 V\nIF = 100 mA 0.62 V')
                result=run_query('C111205',ai=False,wants=True,pdf=doc.tobytes())
                self.assertEqual(result['status'],status)
                if status=='model_ready':
                    self.assertEqual(result['spec']['assurance'],'datasheet_checked')
                    self.assertEqual(result['spec']['pdf_evidence'][1]['temperature_C'],25)
                    del result['spec']['pdf_evidence'][1]['temperature_C']
                    with self.assertRaisesRegex(ValueError,'温度'):
                        save_local(result)

    def test_manual_refinements(self):
        folder=ROOT/'work/datasheets/pdf'
        for code in ('C2836082','C111205'):
            file=folder/(code+'.pdf')
            if not file.is_file():self.skipTest('请先运行 tools/prepare_pdf_checks.py')
            p=lookup(code);r=execute(p,False,file.read_bytes());self.assertTrue(r['check']['passed'])
            self.assertTrue(r['spec']['pdf_evidence'])
        wrong=folder/'C111205.pdf'
        with self.assertRaisesRegex(ValueError,'型号'):execute(lookup('C2836082'),False,wrong.read_bytes())

if __name__=='__main__':unittest.main()
