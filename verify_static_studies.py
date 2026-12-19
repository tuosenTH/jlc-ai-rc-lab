"""The DC library stores local inputs, not an approval, old results or a filename."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from copy import deepcopy
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from designlab.api import operate
from designlab.inventory import identity
from designlab.review import Store
from designlab.static_loads import catalog
from designlab.static_matrix import analyze, validated
from designlab.static_plan import demo
from designlab.static_select import search
from designlab.static_studies import (PREFIX, Shelf, StudyEvidence, encode, same_input, snapshot)
from verify_static_dc import graph, part, request
from verify_static_loads import chip, choice
from verify_static_matrix import matrix, profiles, resistor
from verify_static_select import tiny


def demo_inputs():
    g = demo()
    p = profiles(g)
    return g, {k: p[k] for k in ('revision','cases','targets')}


def with_trial(g, req):
    candidate = analyze(g, req)['choices'][0]
    return dict(req, trial={k: candidate[k] for k in ('batch','name','finding')})


def browser(data):
    return json.loads(json.dumps(data), parse_float=lambda n: int(float(n)) if float(n).is_integer() else float(n))


class Library(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = Shelf(self.folder/'library'/'studies.sqlite')
        self.g = resistor()
        self.req = tiny(self.g, 2.,3., tol=5.)

    def save(self, **kw):
        return self.db.save(self.g, kw.get('title','角点选值'), kw.get('description','本机试算'),
                            kw.get('request',self.req))

    def test_empty_list_and_failed_reads_leave_no_file(self):
        self.assertFalse(self.db.catalog()['items'])
        with self.assertRaises(ValueError):
            self.db.load('4'*64)
        with self.assertRaises(ValueError):
            self.db.archive('4'*64, True)
        self.assertFalse(self.db.path.parent.exists())

    def test_deduplication_and_immutable_reopen(self):
        a = self.save()
        b = self.save(title=' 角点选值 ')
        self.assertTrue(a['new'])
        self.assertFalse(b['new'])
        self.assertEqual(a['created'],b['created'])
        self.assertEqual(a['id'],b['id'])
        self.assertNotEqual(a['id'],self.save(description='其他测试')['id'])
        self.assertEqual(self.db.catalog()['total'],2)
        self.g['parts'][0]['value'] = '9k'
        self.req['cases'][0]['name'] = '其他'
        g,info = Shelf(self.db.path).load(a['id'])
        self.assertEqual(g['parts'][0]['value'],'1k')
        self.assertEqual(info['request']['cases'][0]['name'],'case0')
        self.assertEqual(info['mode'],'selection')
        self.assertNotIn('results', info)
        self.assertNotIn('candidates',info['request'])
        self.assertEqual(search(g,info['request'])['summary']['total'],18)

    def test_concurrent_same_record_has_one_creator(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            result = list(pool.map(lambda _: self.save(),range(4)))
        self.assertEqual(sum(x['new'] for x in result),1)
        self.assertEqual(len(set(v['id'] for v in result)),1)

    def test_across_restarts_and_archives(self):
        uid = self.save()['id']
        self.db.archive(uid,True)
        self.assertTrue(self.save()['archived'])
        self.assertTrue(Shelf(self.db.path).load(uid)[1]['archived'])
        self.db.archive(uid,False)
        self.assertFalse(self.db.catalog()['items'][0]['archived'])
        for bad in (None,1,'false',[],{}):
            with self.subTest(choice=bad),self.assertRaises(ValueError):
                self.db.archive(uid,bad)

    def test_bad_titles_and_descriptions_rejected(self):
        for title in ('', '  ', 'a\nb', 'x'*73, [], None):
            with self.subTest(name=title), self.assertRaises(ValueError):
                self.save(title=title)
        for desc in ('x'*521, 'a\tb', {}, None):
            with self.subTest(desc=type(desc)), self.assertRaises(ValueError):
                self.save(description=desc)
        self.assertTrue(self.save(title='项'*72,description='备'*520)['new'])

    def test_no_arbitrary_graph_path_or_result_from_request(self):
        for prop in ('graph','path','file','netlist','reading','results','ai','online'):
            with self.subTest(field=prop), self.assertRaises(ValueError):
                self.db.action('study_save',dict(request=self.req,title='test',**{prop:'raw'}),self.g,confirmed=True)
            with self.assertRaises(ValueError):
                self.save(request=self.req|{prop:'raw'})
        for g in (None,{},dict(self.g,pcb={'board':1})):
            with self.assertRaises(ValueError):
                snapshot(g,'a','',self.req)
        self.assertFalse(self.db.path.exists())

    def test_all_write_actions_require_confirmation(self):
        for op,p in [('study_save',dict(title='a',request=self.req)),('study_archive',dict(id='a'*64,archived=True))]:
            with self.subTest(action=op),self.assertRaisesRegex(ValueError,'确认'):
                self.db.action(op,p,self.g)
        self.assertFalse(self.db.path.exists())

    def test_save_has_no_context_or_credentials(self):
        g = dict(self.g,_boards=['other'],profile='unused',access_token='private',path='local-only',review_original='session')
        uid = self.db.save(g,'条目','',self.req)['id']
        stored,info = self.db.load(uid)
        self.assertEqual(stored,self.g)
        self.assertNotIn('private',encode(info))

    def test_structural_and_revision_integrity(self):
        uid = self.save()['id']
        with closing(self.db.connect()) as db,db:
            data=json.loads(db.execute('SELECT body FROM studies WHERE id=?',(uid,)).fetchone()[0])
            data['request']['revision']='0'*64
            changed=encode(data).encode('utf8')
            db.execute('UPDATE studies SET body=? WHERE id=?',(changed,uid))
        with self.assertRaisesRegex(ValueError,'校验'):
            self.db.load(uid)
        with self.assertRaisesRegex(ValueError,'损坏'):
            self.save()
        other=sha256(changed).hexdigest()
        with closing(self.db.connect()) as db,db:
            db.execute('UPDATE studies SET id=? WHERE id=?',(other,uid))
        with self.assertRaisesRegex(ValueError,'版本'):
            self.db.load(other)

    def test_query_offset_limit_and_bad_metadata(self):
        for bad in (True,-1,3.1,10**7,{},'0'):
            with self.assertRaises(ValueError):
                self.db.catalog(bad)
        with mock.patch('designlab.static_studies.PAGE',2):
            ids=[self.save(title=str(i))['id'] for i in range(4)]
            first,second=self.db.catalog(),self.db.catalog(2)
            self.assertEqual((first['total'],len(first['items']),len(second['items'])),(4,2,2))
            self.assertCountEqual([r['id'] for r in first['items']+second['items']],ids)
        with closing(self.db.connect()) as db,db:
            for value,uid in zip(('not-json','{}','null'),ids):
                db.execute('UPDATE studies SET meta=? WHERE id=?',(value,uid))
        result=self.db.catalog()
        self.assertEqual((result['skipped'],len(result['items'])),(3,1))
        self.assertIn('R1',result['index'][self.req['revision']]['refs'])
        self.assertIn('V',result['index'][self.req['revision']]['nets'])

    def test_corrupt_keys_and_project_scope(self):
        uid = self.save()['id']
        for bad in ('..','BAD',uid[:-1],uid+'0',uid.upper(),{},None):
            with self.assertRaises(ValueError):
                self.db.load(bad)
        for action in ('decide','undo','live','context','static_advice','static_review_ai','static_purpose','vendor'):
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.db.project(PREFIX+uid,action,{})
        for k in ('online','ai','configured','public_search'):
            with self.assertRaises(ValueError):
                self.db.project(PREFIX+uid,'static_loads',{k:True})
        self.assertEqual(self.db.project(PREFIX+uid,'static_plan',{}),self.g)

    def test_size_and_wrong_revision(self):
        with mock.patch('designlab.static_studies.MAX_BYTES',32), self.assertRaisesRegex(ValueError,'MiB'):
            self.save()
        for patch in (dict(revision='stale'),dict(cases=[]),dict(targets=[{'metric':'raw'}]),dict(trial={})):
            with self.subTest(keys=patch.keys()),self.assertRaises(ValueError):
                self.save(request=self.req|patch)

    def test_source_and_unknown_component_parameters(self):
        for field,x in [('gpio',{'missing':{'mode':'high'}}),('logic',{'missing':{}}),
                        ('edits',{'R1':{'params':{'fake':0}}}),('purposes',{'X':{}}),
                        ('sources',[{'net':'V','volts':1,'unknown':1}])]:
            payload=deepcopy(self.req)
            payload['cases'][-1]['scenario'][field]=x
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.save(request=payload)
        self.assertFalse(self.db.path.exists())

    def test_sweep_requires_related_constraint_and_one_resistor(self):
        with self.assertRaisesRegex(ValueError,'要求'):
            self.save(request=dict(self.req,targets=[]))
        for edit in (dict(open=True),dict(params=dict(ohm=2000))):
            p=deepcopy(self.req)
            p['cases'][0]['scenario']['edits']['R1']=edit
            with self.assertRaises(ValueError):
                self.save(request=p)

    def test_geometry_only_in_preview(self):
        g,p=demo_inputs()
        uid=self.db.save(g,'教学','',p)['id']
        preview=self.db.action('study_peek',dict(id=uid))
        self.assertEqual(len(preview['layout']['parts']),8)
        self.assertTrue(preview['layout']['wires'])
        self.assertTrue(all('dc' not in r for r in preview['layout']['parts']))
        self.assertNotIn('graph',preview)
        self.assertNotIn('request',preview['study'])
        self.assertNotIn('bindings',preview['layout'])
        self.assertNotIn('scenario',preview['cases'][0])
        self.assertEqual(len(preview['cases']),4)
        self.assertTrue(preview['study']['demo'])

    def test_blocked_case_is_valid_evidence(self):
        g=graph(part('LED1','LED','LED','A K','V GND'))
        p=matrix(g,request(g,{'V':3.3}),request(g,{'V':5}))
        uid=self.db.save(g,'直连反例','',p)['id']
        graph_copy,info=self.db.load(uid)
        self.assertEqual(analyze(graph_copy,info['request'])['summary']['before']['blocked'],2)

    def test_trial_crosses_browser_and_replays_identically(self):
        g,p=demo_inputs()
        p=with_trial(g,p)
        uid=self.db.save(g,'试算','',p)['id']
        wire=browser(self.db.load(uid)[1]['request'])
        self.assertNotEqual(validated(g,wire)[-1],p['trial']['batch'])
        copy=self.db.project(PREFIX+uid,'static_matrix',wire)
        self.assertEqual(analyze(copy,wire)['change'],analyze(g,p)['change'])
        self.assertEqual(self.db.save(copy,'试算','',wire)['id'],uid)
        wire['cases'][0]['scenario']['sources'][0]['volts']=4.5
        self.db.project(PREFIX+uid,'static_matrix',wire)
        with self.assertRaisesRegex(ValueError,'变化'):
            analyze(copy,wire)

    def test_no_fake_trial_keys_or_raw_edits(self):
        g,p=demo_inputs()
        p=with_trial(g,p)
        for patch in ({'batch':'1'*24},{'name':'missing'},{'finding':'0'*24},{'ohm':0}):
            with self.subTest(keys=patch.keys()),self.assertRaises(ValueError):
                self.db.save(g,'试算','',dict(p,trial=p['trial']|patch))

    def test_numeric_preservation_is_strict(self):
        self.assertTrue(same_input({'x':[5.,4]},{'x':[5,4.]}))
        for value in (True,'1',1.0000001,[1],{'k':1},None):
            self.assertFalse(same_input(1.,value))

    def test_selected_tolerance_endpoint_only(self):
        r=search(self.g,self.req)
        q=deepcopy(r['request'])
        cfg=q.pop('search')
        choice=dict(search=cfg,key=r['key'],ohm=1100.,corner='high')
        uid=self.save(request=dict(q,selection=choice))['id']
        g,info=self.db.load(uid)
        self.assertEqual(info['mode'],'comparison')
        self.assertEqual(analyze(g,info['request'])['change']['ohm'],1155)
        for patch in (dict(ohm=1199),dict(key='0'*24),dict(corner='invalid'),dict(ohm=False)):
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                self.save(request=dict(q,selection=choice|patch))

    def test_selected_external_fact_replays_without_online_or_history(self):
        from designlab.static_dc import run
        g=graph(chip())
        p=g['parts'][0]
        opt=catalog(p)[0]
        store=Store(self.folder/'local-review')
        code=store.put('static_current',dict(identity=identity(p),option=opt))
        q=request(g,edits={'U1':choice(dict(opt,key='web-'+code))})
        m=matrix(g,q,deepcopy(q))
        uid=self.db.save(g,'夹具','合成手册记录',m,store)['id']
        copy,info=self.db.load(uid)
        self.assertEqual(set(copy['_study_currents']),{code})
        with mock.patch('designlab.review.Store.get',side_effect=AssertionError('outside history')):
            args=dict(info['request'],project=PREFIX+uid)
            self.assertEqual(operate('static_matrix',copy,args)['summary']['before']['solved'],2)
            self.assertEqual(self.db.save(copy,'夹具','合成手册记录',info['request'])['id'],uid)
            copy['_study_currents'][code]['option']['mA']=999
            with self.assertRaises(ValueError):
                run(copy,q,store=StudyEvidence(copy))


class LocalService(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/'临时 项目库'
        self.launcher=Path(__file__).resolve().with_name('launch_studies.py')

    @contextmanager
    def launch(self, *, port=0, folder=None):
        import subprocess
        import sys
        env=dict(os.environ,RC_LAB_STUDY_DIR=str(folder or self.root))
        cmd=[sys.executable,'-X','utf8','-B',str(self.launcher),'--no-open','--port',str(port)]
        child=subprocess.Popen(cmd,env=env,cwd=self.root.parent,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                               encoding='utf8')
        try:
            line=child.stdout.readline()
            if 'ngspice' in line:
                line=child.stdout.readline()
            self.assertIn('http://127.0.0.1:',line)
            yield int(line.strip().split(':')[-1].split('/')[0]),child
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=10)
            child.stdout.close()

    def call(self, port, name, body=None, *, status=200, confirm=False, headers=None):
        conn=HTTPConnection('127.0.0.1',port,timeout=30)
        try:
            extra={'X-RC-Lab':'design','Content-Type':'application/json'}
            if confirm:
                extra['X-RC-Study']='confirm'
            if headers:
                extra.update(headers)
            if body is None:
                conn.request('GET',name,headers=extra)
            else:
                conn.request('POST','/design/'+name,json.dumps(body),extra)
            r=conn.getresponse()
            raw=r.read()
            self.assertEqual(r.status,status,raw[:300])
            if 'application/json' in r.getheader('Content-Type',''):
                return json.loads(raw)
            return raw.decode('utf8',errors='replace')
        finally:
            conn.close()

    def test_ready_page_does_not_create_library(self):
        with self.launch() as (port,_):
            self.assertIn('复算项目',self.call(port,'/studies'))
            self.assertIn('study_peek',self.call(port,'/studies.js'))
            self.assertIn('.sheetCanvas',self.call(port,'/studies.css'))
            self.assertEqual(self.call(port,'study_list',{})['total'],0)
            self.assertFalse(self.root.exists())
            self.call(port,'/work/static-studies/studies.sqlite',status=404)

    def test_json_and_explicit_write_headers(self):
        with self.launch() as (port,_):
            demo=self.call(port,'static_demo',{})
            p=demo_inputs()[1]
            req=dict(demo,title='HTTP',request=p)
            for headers in ({'Origin':'http://outside.invalid'},{'Host':'elsewhere.invalid'},
                            {'X-RC-Lab':'upload'},{'Content-Type':'text/plain'}):
                with self.subTest(headers=headers):
                    self.call(port,'study_save',req,status=400,confirm=True,headers=headers)
            self.call(port,'study_save',req,status=400)
            self.call(port,'study_save',dict(req,path='file'),status=400,confirm=True)
            self.call(port,'study_save',dict(req,graph={}),status=400,confirm=True)
            self.call(port,'study_save',dict(req,project='missing'),status=400,confirm=True)
            self.call(port,'study_list',[],status=400)
            self.call(port,'study_list',{'project':[]},status=400)
            self.assertEqual(self.call(port,'study_list',{})['total'],0)
            self.assertFalse(self.root.exists())

    def test_service_restart_without_browser_or_drawing_replays_saved_trial(self):
        g,p=demo_inputs()
        req=with_trial(g,p)
        expected=analyze(g,req)
        with self.launch() as (port,_):
            m=self.call(port,'static_demo',{})
            item=self.call(port,'study_save',dict(m,title='重启',description='会话独立',request=req),confirm=True)
            self.assertTrue(item['new'])
            self.assertTrue((self.root/'studies.sqlite').exists())
            self.assertEqual(self.call(port,'study_list',{})['total'],1)
        with self.launch() as (port,_):
            self.call(port,'static_plan',m,status=400)
            uid=item['id']
            peek=self.call(port,'study_peek',dict(id=uid))
            self.assertTrue(peek['layout']['parts'])
            opened=self.call(port,'study_open',dict(id=uid))
            self.assertEqual(opened['project'],PREFIX+uid)
            params=browser(opened['study']['request'])
            project=dict(project=opened['project'])
            result=self.call(port,'static_matrix',dict(params,**project,drawings=True))
            for field in ('batch','summary','trial','change','revision'):
                self.assertEqual(result[field],expected[field])
            self.assertTrue(result['geometry']['parts'])
            self.assertTrue(result['cases'][0]['before']['annotations'])
            duplicate=self.call(port,'study_save',dict(project,title='重启',description='会话独立',request=params),confirm=True)
            self.assertEqual(duplicate['id'],uid)
            self.assertFalse(duplicate['new'])
            self.call(port,'study_archive',dict(id=uid,archived=True),status=400)
            for value in (True,False):
                self.call(port,'study_archive',dict(id=uid,archived=value),confirm=True)
                self.assertIs(self.call(port,'study_list',{})['items'][0]['archived'],value)

    def test_saved_project_is_limited_to_local_dc_operations(self):
        g,p=demo_inputs()
        db=Shelf(self.root/'studies.sqlite')
        uid=db.save(g,'只读','',p)['id']
        with self.launch() as (port,_):
            args=dict(project=PREFIX+uid)
            self.assertEqual(self.call(port,'static_plan',args)['revision'],p['revision'])
            for action in ('find','prepare','decide','undo','live','demo','static_demo','static_review_ai','static_advice',
                           'static_purpose','report','quality','upload','vendor','context','catalog'):
                with self.subTest(action=action):
                    err=self.call(port,action,args,status=400,headers={'X-RC-Review':'confirm'})
                    self.assertIn('本机静态',err['error'])
            for field in ('configured','online','public_search','ai'):
                err=self.call(port,'static_loads',dict(args,**{field:True}),status=400)
                self.assertIn('本机静态',err['error'])
            self.assertEqual(db.catalog()['total'],1)

    def test_a_second_launch_reuses_only_the_same_library(self):
        with self.launch() as (port,first):
            with self.launch(port=port) as (again,duplicate):
                self.assertEqual(again,port)
                self.assertEqual(duplicate.wait(timeout=5),0)
            self.assertIsNone(first.poll())
            other=self.root.parent/'另一份库'
            with self.launch(port=port,folder=other) as (different,service):
                self.assertNotEqual(port,different)
                self.assertIsNone(service.poll())
                self.assertNotEqual(self.call(port,'/studies/instance'),self.call(different,'/studies/instance'))
                self.assertIn('复算项目',self.call(different,'/studies'))
