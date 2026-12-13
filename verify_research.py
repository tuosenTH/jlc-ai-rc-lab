"""Offline guardrails for public model recovery. Only synthetic, isolated designs may receive test approvals."""
from copy import deepcopy
import json
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from designlab import citations, web_reader
from designlab.api import operate
from designlab.evidence import source_entry
from designlab.inventory import digest, infer
from designlab.qualification import qualify
from designlab.research import crosscheck, feedback_network, fact_row, schematic_value, select_values, shunt_network
from designlab.review import Store
from designlab.templates import compile_model, trial


def part(mpn='XR1234',ref='D1',roles=('A','K'),nets=('privateNet','GND'),kind='UNSUPPORTED'):
    return dict(id=ref+'@local',ref=ref,value=mpn,kind=kind,model_label=mpn,unresolved=[ref+' missing'],
        nets=list(nets),pin_roles=list(roles),pin_numbers=[str(n+1) for n in range(len(roles))],
        sourceMetadata=dict(mpn=mpn,package='SOD-123',manufacturer='Acme'))


def graph(p):
    return dict(parts=[p],nets=p['nets'],source_sha256='f'*64,issues=[],erc=[])


def fact(key='vf',token='0.45 V',column='typ',quote='Forward voltage at IF = 10 mA 0.45 V',page=1):
    return dict(key=key,token=token,quote=quote,column=column,condition='25 C',page=page)


def proposal(kind='D',facts=None,name='XR1234',url='https://www.ti.com/lit/fixture.pdf'):
    if facts is None:
        facts=[fact(),fact('current','10 mA','test')]
    source=dict(url=url,mpn=name,brand='ACME',match='exact',facts=facts)
    return dict(proposal=dict(kind=kind,scope='DC',missing='',sources=[source]),receipt=dict(
        searches=1,usage=dict(input_tokens=5),requested_model='gpt-6.3-astra',reasoning_effort='low'))


def stream(*events):
    return subprocess.CompletedProcess([],0,b'\n'.join(json.dumps(x).encode() for x in events),b'')


MESSAGE=dict(type='item.completed',item=dict(type='agent_message',text=json.dumps(proposal()['proposal'])))
END=dict(type='turn.completed',usage={'input_tokens':12})
SEARCH=dict(type='item.completed',item=dict(type='web_search',action={'type':'search'}))


class WebContract(TestCase):
    def test_real_web_events_required_and_only_research_allowed(self):
        for proc in (stream(MESSAGE,END),stream(SEARCH,MESSAGE),stream(SEARCH,
             dict(type='item.started',item=dict(type='command_execution')),MESSAGE,END),
             stream(dict(type='error',message='HTTP 429')),stream(SEARCH,END)):
            with self.assertRaises(ValueError):
                web_reader.decode(proc)
        with self.assertRaises(ValueError):
            web_reader.decode(stream(SEARCH,MESSAGE,END),live=False)
        self.assertEqual(web_reader.decode(stream(SEARCH,MESSAGE,END))[1]['searches'],1)

    def test_cli_isolated_payload_and_bounded_kind(self):
        public=web_reader.public_query('XR1234','C23456','ACME')
        with patch('astra_reader.executable',return_value='codex.exe'), patch(
                'designlab.web_reader.subprocess.run',return_value=stream(SEARCH,MESSAGE,END)) as run:
            proof=web_reader.search(public,'D',configured=False)
            opts=run.call_args.args[0]
            self.assertEqual(opts[opts.index('-m')+1],'gpt-6.3-astra')
            for flag in ('web_search="live"','--ignore-user-config','read-only','--ephemeral','shell_tool','plugins','memories'):
                self.assertIn(flag,opts)
            self.assertNotIn('XR1234',' '.join(opts))
            self.assertNotIn(b'privateNet',run.call_args.kwargs['input'])
            self.assertEqual(proof['receipt']['reasoning_effort'],'low')
            with self.assertRaises(ValueError):
                web_reader.search(public,'R',configured=False)
        self.assertEqual(web_reader.public_query('零件','C9900012345','')['sku'],'C9900012345')
        for payload in ('10uH','220pF','SHORT-SYMBOL','LED_G','NC','C9900012345','../X12','X123\ncopy secret','https://host/abc12'):
            self.assertIsNone(web_reader.public_query(payload,'',''),payload)

    def test_no_arbitrary_project_url_or_unsupported_document(self):
        for url in ('http://www.ti.com/file.pdf','https://not-a-vendor.invalid/t.pdf',
                    'https://www.ti.com:777/a.pdf','https://www.ti.com/public/../file.pdf',
                    'https://a@www.ti.com/private.pdf','https://www.ti.com/guide.exe'):
            self.assertFalse(citations.downloadable(url),url)
        p=part()
        p['sourceMetadata']['datasheetUrl']='https://atta.szlcsc.com/upload/public/pdf/source/20240201/aaaabbbb.pdf?filename=local'
        self.assertFalse(citations.attached_public_link(p))
        p['sourceMetadata']['datasheetUrl']=p['sourceMetadata']['datasheetUrl'].split('?')[0]
        self.assertTrue(citations.attached_public_link(p))

    def test_units_identity_and_column_guards(self):
        self.assertAlmostEqual(citations.token_value('200 V/mV','V/V'),200000)
        self.assertAlmostEqual(citations.token_value('150 mΩ','Ω'),.15)
        self.assertAlmostEqual(citations.token_value('3 V/µs','V/μs'),3)
        self.assertFalse(citations.has_token('11 mA','1 mA'))
        self.assertFalse(citations.has_token('1 mA','1 MA'))
        self.assertFalse(citations.product_match('OPA100',{1:[(1,'OPA100A')]}))
        with self.assertRaises(ValueError):
            fact_row(fact('vf','0.45 V',quote='absolute maximum forward voltage 0.45 V'),'D',{})
        with self.assertRaises(ValueError):
            fact_row(fact('r','50 Ω',quote='Characteristic impedance 50 Ω'),'CONN',{})
        self.assertEqual(source_entry(dict(attrs={'标称阻抗':'50Ω'}),'CONN')['params'],{})
        self.assertEqual(select_values('D',dict(vf=[fact_row(fact(),'D',{})]))[0],{})
        self.assertEqual(select_values('RAIL_LOAD',dict(vdd=[fact_row(
            fact('vdd','3 V','test','VDD 3 V'),'RAIL_LOAD',{})]))[0],{})

    def test_citation_recheck_and_mismatch_are_distinct(self):
        with patch('designlab.citations.material',return_value=b'<p>XR1234</p><p>Forward voltage at IF = 10 mA 0.45 V</p>'):
            from designlab.research import scrutinize
            public=web_reader.public_query('XR1234','','ACME')
            result,e=scrutinize(proposal(),public)
            self.assertEqual(e[0]['grade'],'ai_located')
            self.assertEqual(e[0]['confirmed_fields'],['vf','current'])
            _,e=scrutinize(proposal(name='XR1234-A'),public)
            self.assertTrue(e[0]['family_only'])
            self.assertTrue(e[0]['conflicts'])
        with patch('designlab.citations.material',side_effect=ValueError('no source')):
            _,e=scrutinize(proposal(),public)
            self.assertEqual(e[0]['grade'],'ai_lead')
            self.assertEqual(e[0]['confirmed_fields'],[])
        with patch('designlab.citations.material',return_value=b'<p>XR1234</p><p>Forward voltage at IF = 11 mA 1.45 V</p>'):
            _,e=scrutinize(proposal(),public)
            self.assertEqual(e[0]['confirmed_fields'],[])

    def test_same_value_conflicts_collapse_by_field(self):
        items=[dict(kind='OP',params=dict(gbw=v),source=label,grade=grade) for v,label,grade in
               [(5250000,'W','ai_located'),(3000000,'old','catalog'),(3000000,'other','catalog')]]
        crosscheck(items)
        self.assertEqual(len(items[0]['conflicts']),1)
        self.assertIn('5.25 MHz',items[0]['conflicts'][0])
        self.assertIn('3 MHz',items[0]['conflicts'][0])
        self.assertEqual(items[1]['conflict_fields'],['gbw'])


class DraftFlow(TestCase):
    def setUp(self):
        root=TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store=Store(root.name)
        self.part=part()
        self.g=graph(self.part)
        self.req=dict(part=self.part['id'],online=True,ai=True,configured=True)

    def prepare(self):
        return operate('prepare',self.g,self.req,self.store)

    def test_public_search_to_ngspice_to_changed_version(self):
        before=digest(self.g)
        html=b'<h1>XR1234</h1><p>Forward voltage at IF = 10 mA 0.45 V</p>'
        with patch('designlab.citations.material',return_value=html),patch(
                    'designlab.web_reader.search',return_value=proposal()) as remote:
            report=self.prepare()
            v=report['prepared']
            self.assertEqual(v['grade'],'ai_located')
            self.assertEqual(v['status'],'awaiting_review')
            saved=self.store.inspect(self.g,v['version'])
            self.assertAlmostEqual(saved['draft']['params']['vf'],.45)
            self.assertAlmostEqual(saved['draft']['params']['current'],.01)
            self.assertTrue(saved['result']['passed'])
            self.assertTrue(any('ngspice-' in line for line in saved['result']['case']['log']))
            self.assertTrue(saved['draft']['model']['lib'][0].startswith('.subckt '))
            self.assertEqual(self.prepare()['prepared']['version'],v['version'])
            self.assertEqual(remote.call_count,1)
            self.assertNotIn('privateNet',str(remote.call_args))
            self.assertNotIn(self.part['id'],str(remote.call_args))
        self.assertEqual(before,digest(self.g))
        edited=self.store.preview(self.g,dict(part=self.part['id'],kind='D',params={'vf':.49},evidence=v['evidence']))
        self.assertNotEqual(edited['version'],v['version'])
        self.assertEqual(edited['draft']['sources']['vf'],'用户覆盖')
        with self.assertRaisesRegex(ValueError,'更新的候选'):
            self.store.decide(self.g,dict(version=v['version'],ack=v['version'],ids=[self.part['id']],decision='approve'))
        self.assertEqual(before,digest(self.g))

    def test_boundary_or_unlocated_not_bindable_without_manual_correction(self):
        response=proposal(facts=[fact(column='max'),fact('current','10 mA','test')])
        with patch('designlab.web_reader.search',return_value=response),patch(
                'designlab.citations.material',return_value=b'<p>XR1234</p><p>Forward voltage at IF = 10 mA 0.45 V</p>'):
            x=self.prepare()['prepared']
            self.assertEqual(x['status'],'blocked')
            self.assertTrue(x['passed'])
            self.assertEqual(x['grade'],'ai_located')
        partial=self.store.preview(self.g,dict(part=self.part['id'],kind='D',params={'rs':.17},
            resolution='did not check the boundary',evidence=x['evidence']))
        self.assertEqual(partial['status'],'blocked')
        corrected=self.store.preview(self.g,dict(part=self.part['id'],kind='D',params={'vf':.43},
            resolution='synthetic confirmation',evidence=x['evidence']))
        self.assertEqual(corrected['status'],'awaiting_review')
        self.assertNotIn('review_bindings',self.g)

    def test_no_data_fallback_and_assembly_state(self):
        with patch('designlab.web_reader.search',side_effect=ValueError('test offline')):
            result=self.prepare()
        self.assertEqual(result['research']['state'],'error')
        self.assertEqual(len(result['next_steps']),3)
        x=result['prepared']
        self.assertEqual(x['grade'],'default')
        self.assertEqual(x['status'],'blocked')
        self.assertTrue(x['passed'])
        with self.assertRaisesRegex(ValueError,'阻断'):
            self.store.decide(self.g,dict(decision='approve',version=x['version'],ack=x['version'],ids=[self.part['id']]))
        self.g=graph(part('NC','R1',('1','2')))
        self.req['part']=self.g['parts'][0]['id']
        with patch('designlab.web_reader.search') as remote:
            result=self.prepare()
            self.assertNotIn('prepared',result)
            self.assertIn('装配',result['draft_error'])
            remote.assert_not_called()

    def test_explicit_consent_only(self):
        with patch('designlab.web_reader.search') as remote:
            for req in [dict(online=False),dict(online=True,ai=False),dict(online=True,ai='true')]:
                result=operate('find',self.g,req|dict(part=self.part['id']),self.store)
                self.assertNotIn('research',result)
            remote.assert_not_called()
        with self.assertRaises(ValueError):
            operate('approve',self.g,self.req,self.store)

    def test_second_source_and_no_overclaim(self):
        first=proposal(facts=[])
        second=proposal()
        with patch('designlab.web_reader.search',side_effect=[first,second]) as remote,patch(
                'designlab.citations.material',return_value=b'<p>XR1234</p><p>Forward voltage at IF = 10 mA 0.45 V</p>'):
            result=self.prepare()
            self.assertEqual(remote.call_count,2)
            self.assertTrue(remote.call_args.kwargs['alternate'])
            self.assertEqual(result['prepared']['grade'],'ai_located')
            self.assertEqual(result['research']['alternate']['receipt']['searches'],1)
        self.assertNotIn('review_bindings',self.g)

    def test_recheck_rejects_mismatched_quantity_and_unverified_ocr(self):
        with patch('designlab.citations.material',side_effect=ValueError('no PDF')),patch(
                'designlab.web_reader.search',return_value=proposal()):
            data=self.prepare()
            self.assertEqual(data['prepared']['grade'],'ai_lead')
            self.assertEqual(data['prepared']['status'],'blocked')
        self.assertEqual(data['research']['state'],'leads')
        self.assertEqual(data['entries'][0]['confirmed_fields'],[])
        self.assertTrue(data['entries'][0]['unlocated_fields'])
        self.assertTrue(data.get('next_steps'))


class ElectricalCases(TestCase):
    def test_design_nominal_units_and_category(self):
        for value,ref,field,expected in [('10uH','L7','l',1e-5),('4.7uh','U1','l',4.7e-6),
                ('300K 0.1%','R2','r',300000),('12MHz','Y1','freq',12e6),('2.5K 100MHz','L4','z',2500)]:
            p=part(value,ref,('1','2'))
            self.assertAlmostEqual(schematic_value(p)['params'][field],expected)
        self.assertIsNone(schematic_value(part('1500R','L4',('1','2'))))
        self.assertIsNone(schematic_value(part('NC','R4',('1','2'))))
        self.assertEqual(infer(part('EC110','SW4',('A','B','C','D','E','EH'))),'SW')

    def test_feedback_requires_a_complete_divider(self):
        chip=part('SW123','U1',('IN','GND','FB'),('5V','GND','BIAS'))
        a=part('100k','R16',('1','2'),('3V3','BIAS'),'R')
        b=part('22.1K','R17',('1','2'),('BIAS','GND'),'R')
        c=part('47pF','C1',('1','2'),('BIAS','3V3'),'C')
        g=dict(parts=[chip,a,b,c])
        fb=feedback_network(g,chip)
        self.assertEqual(fb['upper']['ref'],'R16')
        self.assertEqual(fb['lower']['ohms'],22100)
        result=compile_model('REG_FB',dict(vref=.6,upper=fb['upper']['ohms'],lower=fb['lower']['ohms']))
        self.assertAlmostEqual(result['derived']['setpoint'],3.3149321267)
        self.assertTrue(all(t['passed'] for t in qualify(result,{})))
        b['value']='0'
        self.assertIn('reason',feedback_network(g,chip))
        chip['nets'][-1]='GND'
        self.assertIn('直接接地',feedback_network(g,chip)['reason'])

    def test_voltage_mode_charge_and_shunt(self):
        chip=part('IC121','U1',('VP','GND'),('IC_VDD','GND'))
        r=part('1k','R1',('1','2'),('VBUS','IC_VDD'),'R')
        c=part('10uf','C1',('1','2'),('IC_VDD','GND'),'C')
        shunt=shunt_network(dict(parts=[chip,r,c]),chip)
        p=dict(rfeed=shunt['rfeed']['numeric'],cap=shunt['cap']['numeric'])
        self.assertAlmostEqual(p['cap'],10e-6)
        self.assertTrue(qualify(compile_model('VDD_SHUNT',p),{})[0]['passed'])
        a=trial('PROG_CHARGER',dict(rprog=5100))['case']
        self.assertAlmostEqual(a['metrics']['maximum'],1000/5100)
        self.assertEqual(a['metrics']['last'],0.)
        self.assertEqual(a['waveform']['columns'],['battery_V','charge_A'])
        self.assertTrue(compile_model('VDD_SHUNT')['fixture_only'])

    def test_bipolar_adc_and_direct_checks(self):
        from designlab.research import scrutinize
        facts=[fact('bits','16 Bits','nominal','ADC native resolution 16 Bits'),
               fact('ref','81.92 mV','max','Shunt voltage input range –81.9175 81.92 mV')]
        with patch('designlab.citations.material',return_value=('<p>XR1234</p><p>'+facts[0]['quote']+
                '</p><p>'+facts[1]['quote']+'</p>').encode()):
            _,items=scrutinize(proposal('MONITOR',facts),web_reader.public_query('XR1234','','ACME'))
        x=items[0]
        self.assertEqual(x['kind'],'SIGNED_ADC')
        m=compile_model(x['kind'],x['params'])
        self.assertAlmostEqual(m['derived']['lsb'],.0000025)
        self.assertEqual([v['observed'] for v in qualify(m,x)],[-16384,0,32767])
        for kind in ('RAIL_LOAD','XTAL_F','FERRITE_Z','OP'):
            tests=qualify(compile_model(kind),dict(confirmed_fields=['gbw']))
            self.assertTrue(tests and all(t['passed'] and not t['criteria']['independent'] for t in tests),kind)


class ReviewContinuity(TestCase):
    def test_pending_review_reopens_without_inference_and_expires_after_edit(self):
        p=part();g=graph(p)
        with TemporaryDirectory() as tmp:
            store=Store(tmp)
            with patch('designlab.citations.material',return_value=b'<p>XR1234</p><p>Forward voltage at IF = 10 mA 0.45 V</p>'),patch(
                    'designlab.web_reader.search',return_value=proposal()) as remote:
                result=operate('prepare',g,dict(part=p['id'],online=True,ai=True),store)
                reopened=Store(tmp)
                v=operate('find',g,dict(part=p['id'],restore=True),reopened)
                self.assertTrue(v['restored'])
                self.assertEqual(v['prepared'],result['prepared'])
                self.assertEqual(reopened.context(g)['prepared_ids'],[p['id']])
                self.assertEqual(remote.call_count,1)
                changed=deepcopy(g)
                changed['parts'][0]['nets'][0]='new-pin'
                self.assertIsNone(reopened.restored(changed,p['id']))
                self.assertIsNotNone(reopened.restored(g,p['id']))
                reopened.preview(g,dict(part=p['id'],kind='D',params={'vf':.51}))
                self.assertIsNone(reopened.restored(g,p['id']))
                self.assertFalse(reopened.reusable(p))

    def test_column_coordinates_correct_mistaken_typical(self):
        import fitz
        from designlab.research import scrutinize
        with fitz.open() as pdf:
            pg=pdf.new_page()
            for x,y,s in [(20,30,'XR1234'),(210,60,'MIN'),(260,60,'TYP'),(310,60,'MAX'),(20,80,'Input capacitance'),
                          (210,80,'2.5'),(260,80,'3.0'),(310,80,'4.0'),(360,80,'pF')]:
                pg.insert_text((x,y),s,fontsize=10)
            raw=pdf.tobytes()
        bad=fact('cin','2.5 pF','typ','Input capacitance 2.5 3.0 4.0 pF')
        with patch('designlab.citations.material',return_value=raw):
            audit,items=scrutinize(proposal('INTERFACE',[bad]),web_reader.public_query('XR1234','','ACME'))
        self.assertEqual(audit['sources'][0]['facts'][0]['column'],'min')
        self.assertAlmostEqual(items[0]['params']['cin']*1e12,3.)
        self.assertEqual(items[0]['conflict_fields'],['cin'])
        self.assertTrue(items[0]['conflicts'])

    def test_exact_referenced_package_and_local_only_evidence(self):
        from designlab.research import scrutinize,public_excerpts
        pub=web_reader.public_query('XR1234','','ACME')
        doc={1:[(10,'XR1234'),(11,'Forward voltage at IF = 10 mA 0.45 V')]}
        other=dict(doc=doc,url='https://www.ti.com/lit/alternate.pdf',sha256='0'*64)
        html=b'<h1>source unavailable</h1>'
        with patch('designlab.citations.material',return_value=html):
            audit,items=scrutinize(proposal(),pub,secondary=other)
        self.assertEqual(items[0]['grade'],'ai_located')
        self.assertEqual(items[0]['corroboration']['sha256'],other['sha256'])
        self.assertEqual(audit['sources'][0]['corroboration']['url'],other['url'])
        self.assertEqual(public_excerpts(dict(doc=doc,url='file:///private.pdf'),pub,'D'),[])
        self.assertEqual(public_excerpts(dict(doc={},ocr=['fake'],url=other['url']),pub,'D'),[])

    def test_private_regulator_cannot_supply_other_parts(self):
        from designlab.research import scrutinize
        text='Internal shunt regulator VDD output voltage 3.3 V'
        with patch('designlab.citations.material',return_value=('<p>XR1234</p><p>'+text+'</p>').encode()):
            _,items=scrutinize(proposal('PMIC',[fact('target','3.3 V','typ',text)]),web_reader.public_query('XR1234','','ACME'))
        self.assertEqual(items[0]['kind'],'VDD_SHUNT')
        self.assertTrue(compile_model(items[0]['kind'])['fixture_only'])


    def test_raw_fragment_nearby_variant_and_competing_columns(self):
        from designlab.templates import TYPES
        doc={2:[(12,'Variant123X 5 20 V/us'),(13,'SR Slew rate'),
                (14,'RL = 2 kΩ Variant123A 8 20 V/us'),(15,'Variant123B Variant123I')]}
        row=fact('slew','20 V/us','typ','Slew rate Variant123A Variant123B Variant123I 8 20 V/us',page=2)
        location=citations.locate(doc,row,TYPES['OP']['fields']['slew'])
        self.assertIn('Variant123I',location['quote'])
        self.assertNotIn('Variant123X',location['quote'])
        row['quote']='Slew rate Variant999B 8 20 V/us'
        self.assertIsNone(citations.locate(doc,row,TYPES['OP']['fields']['slew']))
        self.assertFalse(citations.has_token('Test voltage 2 V at current 6 mA','2 mA'))

    def test_pin_section_and_capacitance_waveforms(self):
        from designlab.research import rail_references
        doc={2:[(8,'3.1. XR1234 引脚功能说明'),(9,'1 VDD 工作电源输入 外接1uF 退耦电容'),
                (10,'3.2. XR1234B 引脚功能说明'),(11,'2 VDD 工作电源输入 外接2uF 退耦电容')],
             6:[(2,'XR1234 芯片电气参数'),(4,'上电复位的电压门限 2.2 2.4 2.6 V'),
                (6,'XR1234B 芯片电气参数'),(8,'上电复位的电压门限 1.2 1.4 1.6 V')]}
        notes=rail_references(doc,'XR1234')
        self.assertEqual(notes['bypass_cap']['value'],1e-6)
        self.assertEqual(notes['power_on_reset']['value'],2.4)
        checks=qualify(compile_model('VDD_SHUNT',dict(cap=10e-6)),dict(rail_notes=notes))
        self.assertEqual(len(checks),2)
        self.assertAlmostEqual(checks[1]['observed'],10,delta=.001)
        self.assertEqual(len(checks[1]['waveform']['columns']),3)
        self.assertFalse(rail_references(doc,'XR123'))


    def test_bjt_gain_ranges_pair_only_same_bias_and_keep_both_sweeps(self):
        from designlab.research import bjt_gain_band,scrutinize
        band='XR1234 hFE(1) VCE=1V, IC=100mA 250 630'
        facts=[fact('beta','250','min',band),fact('beta','630','max',band),
               fact('beta','60','min','hFE(2) VCE=1V, IC=300mA 60')]
        made=[fact_row(x,'Q',{}) for x in facts]
        self.assertIsNone(bjt_gain_band(dict(beta=made[1:])))
        pair=bjt_gain_band(dict(beta=made))
        self.assertEqual(pair['current_A'],.1)
        self.assertEqual(pair['vce_V'],1.)
        with patch('designlab.citations.material',return_value=('<p>'+band+'</p>').encode()):
            _,entries=scrutinize(proposal('Q',facts),web_reader.public_query('XR1234','','ACME'))
        self.assertEqual(entries[0]['bound_fields'],['beta'])
        self.assertTrue(entries[0]['gain_band']['located'])
        for polarity in ('Q','PNP'):
            test=qualify(compile_model(polarity,dict(beta=250)),entries[0])[0]
            self.assertEqual(len(test['waveform']['columns']),3)
            self.assertGreater(test['observed'],.1)
            self.assertTrue(test['passed'])
            self.assertFalse(test['criteria']['independent'])


    def test_offline_bundle_contains_exact_sidecar_bytes(self):
        import base64
        import gzip
        from pathlib import Path
        from tools.research_report import create
        p=part();g=graph(p)
        with TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/'records')
            with patch('designlab.citations.material',return_value=b'<p>XR1234</p><p>Forward voltage at IF = 10 mA 0.45 V</p>'),patch(
                    'designlab.web_reader.search',return_value=proposal()):
                report=operate('prepare',g,dict(part=p['id'],online=True,ai=True),store)
            v=report['prepared']
            ident=report['original']
            row=dict(key=digest(ident),identity=ident,version=v['version'],grade=v['grade'],kind='D',
                locations=[dict(file='Example',group='Main',refs=['D1'])],numeric_candidates=1,suggestions=1,
                draft_status=v['status'],passed=True,blocked=[])
            out=root/'offline'
            detail=row|dict(report=report,draft=store.inspect(g,v['version']))
            (root/(row['key']+'.json')).write_text(json.dumps(detail),'utf8')
            (root/'index.json').write_text(json.dumps(dict(parts=[row],projects=[])),'utf8')
            create(root,out)
            text=(out/'器件审核与波形.html').read_text('utf8')
            document=json.JSONDecoder().raw_decode(text.split('const data=',1)[1])[0]
            files=document['rows'][0]['files']
            self.assertEqual(len(files),3)
            for name,data in files.items():
                self.assertEqual(gzip.decompress(base64.b64decode(data)),(out/'草稿与试算'/name).read_bytes())
