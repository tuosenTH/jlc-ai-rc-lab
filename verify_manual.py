"""Local PDF fallback, typed evidence selection, and project binding."""
from pathlib import Path
import importlib.util
import os
import tempfile
import unittest
from unittest.mock import patch

from circuit import parse_project
from manual_model import build, inspect, reuse
from sheet_service import binding_preview, apply_candidate, save_local
from solver import run

ROOT=Path(__file__).resolve().parent


def pdf(text):
    import fitz
    with fitz.open() as doc:
        doc.new_page().insert_text((40,60),text)
        return doc.tobytes()


def request(raw,mpn,kind,meaning,tokens):
    data=inspect(raw,dict(mpn=mpn,kind=kind))
    fields={}
    for field in data['fields']:
        prefix=tokens[field['key']]
        row=next(row for row in field['rows'] if any(v.startswith(prefix) for v in row['values']))
        fields[field['key']]={'id':row['id'],'value':next(v for v in row['values'] if v.startswith(prefix))}
    return dict(mpn=mpn,kind=kind,pdf_sha256=data['pdf_sha256'],
                confirmed=True,meaning=meaning,fields=fields)


@unittest.skipUnless(importlib.util.find_spec('fitz'),'需要 PyMuPDF 解析测试手册')
class ManualTests(unittest.TestCase):
    def diode(self):
        raw=pdf('B0520W\nForward voltage Vf at If = 0.5 A      0.385        0.430        0.510 V\nTa = 25 C')
        cmd=request(raw,'B0520W','D','最大值',dict(vf='0.385',temp='25',**{'if':'0.5'}))
        return raw,cmd

    def test_utf8_browser_request_with_local_windows_encoding(self):
        import base64,json,subprocess,sys
        raw=pdf('QA4148\nForward voltage  VF mV  IF=200mA  1000\nAmbient Temperature 25°C')
        cmd=request(raw,'QA4148','D','最大值',{'vf':'1000','if':'200','temp':'25'})
        body=dict(manual=cmd,pdf_data=base64.b64encode(raw).decode())
        worker=subprocess.run([sys.executable,'-B','model_lab_worker.py','build'],cwd=ROOT,
            env=dict(os.environ,PYTHONIOENCODING='gbk'),check=True,capture_output=True,
            input=json.dumps(body,ensure_ascii=False).encode('utf8'),timeout=30)
        result=json.loads(worker.stdout)
        self.assertEqual(result.get('status'),'model_ready',result.get('worker_error'))
        self.assertEqual(result['product']['category'],'二极管')
        self.assertEqual(result['spec']['meaning'],'最大值')

    def test_unit_before_forward_condition(self):
        raw=pdf('QA4148\nForward voltage  VF mV  IF=200mA  1000\nAmbient Temperature 25 C')
        cmd=request(raw,'QA4148','D','最大值',{'vf':'1000','if':'200','temp':'25'})
        result=build(raw,cmd)
        self.assertAlmostEqual(result['spec']['expected'],1)
        self.assertAlmostEqual(result['check']['actual'],1,places=4)

    def test_no_shop_bind_rectifier_and_reload(self):
        raw,cmd=self.diode()
        result=build(raw,cmd)
        self.assertEqual(result['status'],'model_ready')
        self.assertAlmostEqual(result['check']['actual'],.385,places=5)
        graph=parse_project((ROOT/'examples/Datasheet-rectifier.eprj').read_bytes())
        part=next(p for p in graph['parts'] if p['unresolved'])
        self.assertEqual(binding_preview(graph,part['id'],result)['status'],'ready')
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,RC_LAB_GENERATED_DIR=folder):
            save_local(result)
            loaded=reuse('B0520W')
            self.assertEqual(result['product']['code'],loaded['product']['code'])
            self.assertEqual(loaded['spec']['deck'],result['spec']['deck'])
        changed=apply_candidate(graph,part['id'],result)
        self.assertTrue(graph['issues'])
        self.assertFalse(changed['issues'])
        outcome=run(dict(graph=changed,input='IN',output='OUT',ground='GND',analysis='tran',amplitude=2))
        self.assertTrue(1.6<max(row[2] for row in outcome['samples'])<2)

    def test_wrong_model_changed_pdf_and_unknown_parameter_are_rejected(self):
        raw,cmd=self.diode()
        with self.assertRaisesRegex(ValueError,'完整型号'):
            build(raw,cmd|{'mpn':'B0540W'})
        with self.assertRaisesRegex(ValueError,'重新读取'):
            build(pdf('B0520W\nDifferent table'),cmd)
        with self.assertRaisesRegex(ValueError,'重新读取'):
            build(raw,cmd|{'confirmed':False})
        cmd['fields']['vf']['value']='0.42 V'
        with self.assertRaisesRegex(ValueError,'PDF'):
            build(raw,cmd)

    def test_fill_missing_resistor_in_existing_graph(self):
        graph=parse_project((ROOT/'examples/RC-lowpass.eprj').read_bytes())
        part=next(p for p in graph['parts'] if p['kind']=='R')
        part.update(value='',identities=['QA123'],unresolved=['R1 缺少阻值'])
        graph['issues']=part['unresolved']+['另一项检查仍待处理']
        raw=pdf('QA123\nNominal resistance 1 kOhm')
        candidate=build(raw,request(raw,'QA123','R','标称值',{'value':'1'}))
        changed=apply_candidate(graph,part['id'],candidate)
        self.assertEqual(changed['issues'],['另一项检查仍待处理'])
        self.assertEqual(changed['parts'][graph['parts'].index(part)]['value'],'1000.0')
        self.assertEqual(part['value'],'')
        changed['issues'].clear()
        result=run(dict(graph=changed,input='IN',output='OUT',ground='GND',start=10,stop=1e5))
        self.assertAlmostEqual(result['cutoff'],1591.55,places=1)

    def test_other_typed_families(self):
        examples=[
            ('R','Nominal resistance = 10 kOhm',{'value':'10'},'标称值',False),
            ('C','Nominal capacitance = 100 nF',{'value':'100'},'标称值',False),
            ('L','Nominal inductance = 1 uH',{'value':'1'},'标称值',False),
            ('Q','PNP\nCurrent gain hFE 275 at VCE=-1 V, IC=-50 mA\nTa=25 C',
             {'polarity':'PNP','gain':'275','vce':'-1','ic':'-50','temp':'25'},'典型值',False),
            ('M','N-CHANNEL\nRDS(on) 12 mOhm at VGS=4.5 V',
             {'channel':'N','ron':'12','vgs':'4.5'},'最大值',True),
            ('OP','Gain bandwidth GBW = 3 MHz',{'gbw':'3'},'典型值',True),
        ]
        for kind,text,fields,meaning,lab_only in examples:
            with self.subTest(kind=kind):
                raw=pdf('QA123\n'+text)
                result=build(raw,request(raw,'QA123',kind,meaning,fields))
                self.assertTrue(result['check']['passed'],result['check'])
                self.assertEqual(result['spec']['lab_only'],lab_only)


if __name__=='__main__':
    unittest.main()
