"""Protocol, credential isolation, local branches and value parsing."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler,HTTPServer
import json
import sys
import threading
import unittest

import ai_provider
from circuit import magnitude
from passive_sections import discover,simulate
from simulation_agent import example,run_agent
from tools.check_mcp import Client,check_baseline


class LocalHTTP(BaseHTTPRequestHandler):
    def log_message(self,*args):pass

    def do_POST(self):
        auth=self.headers.get('Authorization')
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.received.append((auth,self.path,body))
        payload=json.dumps(dict(model='fixture',choices=[dict(message=dict(content=self.server.option))])).encode()
        self.send_response(200)
        self.send_header('Content-Length',str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class API(unittest.TestCase):
    def test_http_selection_and_review_without_key_in_result(self):
        with HTTPServer(('127.0.0.1',0),LocalHTTP) as s:
            s.received=[];s.option='A'
            thread=threading.Thread(target=s.serve_forever,daemon=True)
            thread.start()
            try:
                cfg=dict(base=f'http://127.0.0.1:{s.server_port}/v1',model='fixture',key='only-test-value')
                r=run_agent(dict(demo='filter',provider='api',question='检查RC低通'),api=cfg)
                self.assertTrue(r['provider']['called'] and r['provider']['accepted'])
                self.assertEqual(r['review']['api']['option'],'A')
                self.assertEqual(len(s.received),2)
                auth,path,body=s.received[0]
                self.assertEqual(auth,'Bearer only-test-value')
                self.assertEqual(path,'/v1/chat/completions')
                self.assertNotIn('graph',str(body))
                self.assertNotIn(cfg['key'],json.dumps(r))
                s.option='A and text'
                with self.assertRaisesRegex(ValueError,'合法选项'):
                    ai_provider.choose('x',['a'],cfg)
            finally:
                s.shutdown()
                thread.join()

    def test_never_use_environment_key_for_web_host(self):
        with patch.dict('os.environ',RC_LAB_API_KEY='unrelated'):
            for url in ['https://api.example.com','http://api.example.com','https://a:b@example.com','http://localhost:8800?x=y']:
                with self.assertRaises(ValueError):
                    ai_provider.configuration(dict(base=url,model='foo',key=''))

    def test_cloudflare_workers_ai(self):
        base='https://api.cloudflare.com/client/v4/accounts/'+'a'*32+'/ai/v1'
        model='@cf/deepseek-ai/deepseek-v4.1-flash-1017'
        config=dict(base=base,key='test-only',model=model)
        self.assertEqual(ai_provider.configuration(config)[:2],(base+'/chat/completions',model))
        with self.assertRaisesRegex(ValueError,'Cloudflare'):
            ai_provider.configuration(config|dict(base=base[:-2]+'run/'+model))
        with self.assertRaises(ValueError):
            ai_provider.configuration(config|dict(model='@cf/'))

    def test_external_plain_http_not_accepted(self):
        with self.assertRaises(ValueError):
            ai_provider.configuration(dict(base='http://example.org',model='m',key='fake'))


class Sections(unittest.TestCase):
    def test_values(self):
        for raw,kind,expected in [('4R7','R',4.7),('10R','R',10),('100NF','C',1e-7),('0.1UF','C',1e-7),('2PF','C',2e-12)]:
            self.assertAlmostEqual(magnitude(raw,kind),expected,places=15)
        for raw in ['0R','NC','1k/NC','10R12R']:
            with self.assertRaises(ValueError):magnitude(raw,'R')

    def test_aggregate_and_load(self):
        g=example('filter')
        cap=next(p for p in g['parts'] if p['kind']=='C')
        g['parts'].append(cap|dict(ref='C77',id='other'))
        m,=discover(g)
        r=simulate(m,voltage=2,load_ohm=1000)
        self.assertAlmostEqual(r['metrics']['tau_s'],.0001)
        self.assertAlmostEqual(r['metrics']['expected_steady_V'],1)
        self.assertLess(r['metrics']['max_error_V'],1e-4)

    def test_do_not_cut_feedback(self):
        g=example('filter')
        g['parts'].append(dict(ref='U1',kind='UNSUPPORTED',nets=['IN','OUT'],pin_numbers=['3','5']))
        self.assertFalse(discover(g))

    def test_regression_floor(self):
        self.assertTrue(check_baseline(dict(groups=[]),[dict(sha256='x',group='test')]))


class Protocol(unittest.TestCase):
    def test_process_tools_and_scope(self):
        with TemporaryDirectory() as folder:
            client=Client(Path(folder),Path(folder))
            try:
                self.assertIn('rc_experiment',{t['name'] for t in client.tools})
                with self.assertRaises(RuntimeError):client.call('open',file='../other.eprj')
                project=client.call('open',file='demo:filter')['project']
                with self.assertRaises(RuntimeError):client.call('diagnose',project=project,provider='api',question='检查RC')
                bad=client.call('recommend',project=project,question='检查R404',provider='codex_astra')
                self.assertFalse(bad['provider']['called'])
                self.assertIsNone(bad['module'])
                a=client.call('section',project=project,module='M1',values={'C1':'200nF'})
                b=client.call('section',project=project,module='M1')
                self.assertAlmostEqual(a['metrics']['tau_s'],2*b['metrics']['tau_s'])
                self.assertEqual(len(client.call('waveform',run_id=b['run_id'],limit=3)['rows']),3)
                with self.assertRaises(RuntimeError):client.call('waveform',run_id='../test')
                with self.assertRaises(RuntimeError):client.call('section',project=project,module='M1',values={'R1':'0'})
            finally:client.close()

@unittest.skipUnless(sys.platform=='win32','Windows current-user settings')
class SavedSettings(unittest.TestCase):
    def test_local_profile_and_opt_in(self):
        from api_settings import action,active,path
        with TemporaryDirectory() as folder,patch.dict('os.environ',LOCALAPPDATA=folder):
            data=dict(base='https://example.org/v1',model='demo',key='fake-test-key')
            saved=action('save',data)
            self.assertNotIn(data['key'],json.dumps(saved))
            self.assertNotIn(data['key'].encode(),path().read_bytes())
            self.assertIsNone(active(mcp=True))
            self.assertEqual(active(identifier=saved['identifier']),data)
            edit=dict(data,identifier=saved['identifier'],reuse=True,key='',share=True)
            with self.assertRaises(ValueError):
                action('save',dict(edit,base='https://example.com/v1'))
            updated=action('save',edit)
            self.assertEqual(active(mcp=True),data)
            with self.assertRaises(ValueError):
                active(identifier=saved['identifier'])
            self.assertFalse(action('clear',updated)['configured'])
            self.assertFalse(path().exists())

class ModelDirectory(unittest.TestCase):
    def test_compatible_address(self):
        import io
        from api_settings import action
        listing={'data':[{'id':'z'},{'id':'a'},{'id':'a'},None,{'id':'key-test-only'},{}]}
        with patch('api_settings.read',return_value=None),patch('urllib.request.build_opener') as op:
            op.return_value.open.return_value=io.BytesIO(json.dumps(listing).encode())
            answer=action('models',dict(base='https://example.org/v1/chat/completions/',key='key-test-only'))
            req=op.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url,'https://example.org/v1/models')
            self.assertEqual(req.get_method(),'GET')
            self.assertEqual(req.get_header('Authorization'),'Bearer key-test-only')
            self.assertEqual(answer['models'],['a','z'])

    def test_cloudflare_pages(self):
        import io
        from ai_provider import list_models
        name='@cf/zai-org/glm-4.7-flash'
        base='https://api.cloudflare.com/client/v4/accounts/'+'a'*32+'/ai'
        pages=[{'success':True,'result':[{'name':n,'id':'metadata-id'}],'result_info':{'total_pages':2}}
               for n in (name,'@cf/google/gemma-4-26b-a4b-it')]
        with patch('urllib.request.build_opener') as op:
            op.return_value.open.side_effect=[io.BytesIO(json.dumps(p).encode()) for p in pages]
            result=list_models(dict(base=base+'/v1',key='fake-value'))
            self.assertTrue(result['cloudflare'])
            self.assertEqual(len(result['models']),2)
            self.assertIn(name,result['models'])
            for i,call in enumerate(op.return_value.open.call_args_list,1):
                url=call.args[0].full_url
                self.assertTrue(url.startswith(base+'/models/search?task=Text%20Generation'))
                self.assertTrue(url.endswith('&page='+str(i)))

    def test_saved_key_bound_to_address(self):
        import io
        from api_settings import action
        saved=dict(base='https://example.org/v1',key='fake-secret',model='some-model',identifier='old')
        with patch('api_settings.read',return_value=saved),patch('urllib.request.build_opener') as op:
            args=dict(identifier='old',base=saved['base'],key='',reuse=True)
            with self.assertRaises(ValueError):
                action('models',dict(args,base='https://example.net/v1'))
            op.assert_not_called()
            op.return_value.open.return_value=io.BytesIO(b'{"data":[{"id":"example"}]}')
            self.assertEqual(action('models',args)['models'],['example'])
            self.assertEqual(op.return_value.open.call_args.args[0].get_header('Authorization'),'Bearer fake-secret')

    def test_unavailable_or_malformed_directory(self):
        from ai_provider import list_models
        import urllib.error
        import io
        with patch('urllib.request.build_opener') as op:
            op.return_value.open.side_effect=[urllib.error.HTTPError('https://example.org',403,'denied',{},None),
                                               io.BytesIO(b'not JSON'),io.BytesIO(b'{"data":[]}')]
            for message in ['403','JSON','ID']:
                with self.assertRaisesRegex(ValueError,message):
                    list_models(dict(base='https://example.org/v1',key='fake-secret'))
