"""Model coverage, provenance and enable trace regression cases. Only synthetic circuits."""
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from designlab.api import operate
from designlab.current_models import record, binding, ti_sheet, extract
from designlab.static_coverage import demo, report
from designlab.static_dc import run
from designlab.static_loads import compare, catalog
from designlab.static_plan import plan
from designlab.static_studies import Shelf


def sample():
    g = demo()
    d = plan(g)
    return g,dict(ground='GND',revision=d['revision'],sources=d['sources'],edits={})


def parameter(**kwargs):
    return dict(dict(token='0.125 mA',origin='estimate',test_V=3.3,condition='室温，输出开路',
                     reference='演练数据',mode='active',pdf_sha256='',page=None),**kwargs)


class Coverage(unittest.TestCase):
    def setUp(self):
        self.g,self.sc = sample()

    def audit(self,mode='active'):
        return operate('static_coverage',self.g,dict(scenario=self.sc,mode=mode))

    def item(self,pid,mode='active'):
        return next(r for r in self.audit(mode)['rows'] if r['id']==pid)

    def source(self,net,volts):
        self.sc['sources'].append(dict(net=net,volts=volts,role='signal'))

    def test_counts_and_readonly(self):
        before = deepcopy((self.g,self.sc))
        data = self.audit()
        self.assertEqual((self.g,self.sc),before)
        self.assertEqual(data['counts'],dict(total=5,eligible=5,modeled=2,included=1,chips=3,loads=3,
                         applied=0,ready=1,omitted=3,controls=2,unresolved=1))
        self.assertEqual(data['pages']['原图'],data['counts'])
        self.assertEqual(len(set(v['id'] for v in data['rows'])),5)

    def test_demo_anchors_and_native_pin_order(self):
        from designlab.dc_drawing import layout
        page=layout(self.g)
        self.assertEqual(page['unplaced'],[])
        self.assertTrue(page['wires'])
        for part in page['parts']:
            for net,pin in zip(part['nets'],part['pins']):
                self.assertTrue(any(w['net']==net and pin in (w['a'],w['b']) for w in page['wires']))

    def test_mcp_coverage_reads_flat_or_nested_input(self):
        from lab_control import Lab
        from rc_mcp import call
        with TemporaryDirectory() as tmp:
            lab=Lab(Path(tmp),Path(tmp))
            original=deepcopy(self.g)
            lab.projects['temp']=(self.g,None)
            args=dict(action='static_coverage',project='temp',offset=1)
            for payload in (dict(scenario=self.sc,mode='idle'),self.sc):
                out=call(lab,'rc_design',dict(args,scenario=json.dumps(payload),mode='idle'))
                self.assertEqual(out['metrics']['total'],5)
                self.assertEqual(out['task']['mode'],'idle')
                self.assertEqual(out['task']['rows'][0]['ref'],'U2')
            self.assertEqual(self.g,original)

    def test_board_pin_hints_require_an_explicit_drive(self):
        p=self.g['parts'][2]
        p.update(value='LC-OPEN-BK7258-MOD',sourceMetadata=dict(mpn='LC-OPEN-BK7258-MOD',sku='C55863540'),
                 pin_roles=['GND','3V3','P22','P23'],pin_numbers=['1','2','6','7'],nets=['GND','3V3','EN','CTRL'])
        d=plan(self.g)
        self.sc['revision']=d['revision']
        pin=next(x for x in d['gpio_pins'] if x['role']=='P22')
        self.assertTrue(pin['board_hint'])
        self.assertEqual(pin['supply'],'3V3')
        self.assertEqual(self.item('U2')['controls'][0]['gpio'][0]['mode'],None)
        self.sc['gpio']={pin['key']:dict(mode='low',ohm=10)}
        self.assertEqual(self.item('U2')['controls'][0]['status'],'off')
        self.sc['gpio'][pin['key']]['mode']='high'
        self.assertEqual(self.item('U2')['controls'][0]['status'],'on')
        p['sourceMetadata']['sku']='other'
        self.assertFalse(plan(self.g)['gpio_pins'])

    def test_current_typical_direct_only(self):
        item = self.item('U1')['ready']
        self.assertEqual(item['mA'],.33)
        self.sc['edits']['U1'] = dict(params=dict(load_mA=item['mA']),current_key=item['key'])
        r = self.audit()
        self.assertEqual(r['counts']['applied'],1)
        self.assertEqual(r['counts']['modeled'],3)
        self.assertEqual(r['counts']['ready'],0)
        self.assertAlmostEqual(next(v['mA'] for v in r['rails'] if v['net']=='3V3'),.33)
        self.assertEqual(self.item('U1')['origin'],'手册')
        self.assertIn('模式不同',' '.join(self.item('U1','sleep')['reasons']))

    def test_zero_and_open_preserved(self):
        self.sc['edits']={'U1':dict(params=dict(load_mA=0)),'U2':dict(open=True)}
        self.assertEqual(self.audit()['counts']['eligible'],4)
        self.assertEqual(self.item('U1')['actual_mA'],0)
        self.assertFalse(self.item('U1')['ready'])
        self.assertEqual(self.item('U2')['controls'][0]['status'],'unknown')

    def test_missing_and_unpowered(self):
        self.sc['sources']=[dict(net='5V',volts=5)]
        self.sc['edits']['U1']=dict(params=dict(load_mA=.3))
        x = self.item('U1')
        self.assertIsNone(x['actual_mA'])
        self.assertTrue(x['modeled'])
        self.assertFalse(x['included'])
        self.assertFalse(x['ready'])

    def test_bad_mode_and_revision(self):
        for mode in [None,'standby',[]]:
            with self.assertRaises(ValueError):
                self.audit(mode)
        self.sc['revision']='other'
        with self.assertRaises(ValueError):
            self.audit()

    def test_export_replays_only_validated_inputs(self):
        snapshot=self.audit()
        self.assertEqual(snapshot['format'],'rc-coverage-v1')
        self.assertEqual(snapshot['scenario'],self.sc)
        self.assertEqual(snapshot['sheet'],self.g['sheet'])
        snapshot['rows'][0]['actual_mA']=500
        snapshot['rails'].clear()
        again=report(self.g,dict(replay=snapshot))
        self.assertEqual(again,self.audit())
        snapshot['scenario']['sources'][0]['volts']=.7
        with self.assertRaises(ValueError):
            report(self.g,dict(replay=snapshot))
        self.assertNotEqual(self.sc,snapshot['scenario'])
        for invalid in (False,{},dict(format='X'),dict(self.audit(),revision='new')):
            with self.assertRaises(ValueError):
                report(self.g,dict(replay=invalid))

    def test_inventory_before_source_choice(self):
        self.sc['sources']=[]
        data=self.audit()
        self.assertTrue(data['blocked'])
        self.assertEqual(data['counts']['total'],5)
        self.assertEqual(data['counts']['ready'],0)
        self.assertTrue(all(x['actual_mA'] is None for x in data['rows']))
        with self.assertRaises(ValueError):
            run(self.g,self.sc)

    def test_no_implicit_output_for_unconfirmed_manual_pin(self):
        self.g['parts'][0]['sourceMetadata']['pins']=[dict(number='1',name='VS',nc=True)]
        self.sc['revision']=plan(self.g)['revision']
        row=self.item('U1')
        self.assertFalse(row['binding'])
        self.assertFalse(row['ready'])
        self.assertTrue(any('未连接' in a or '脚序' in a for a in row['reasons']))

    def test_blocked_has_no_fictitious_currents(self):
        self.source('3V3',3.3)
        r=self.audit()
        self.assertTrue(r['blocked'])
        self.assertFalse(r['solved'])
        self.assertEqual(r['counts']['included'],0)
        self.assertEqual(r['counts']['ready'],0)

    def test_control_path_and_thresholds(self):
        t=self.item('U2')['controls'][0]
        self.assertEqual(t['paths'][0]['steps'][0]['ref'],'R1')
        self.assertEqual(t['thresholds']['low'],.5)
        self.assertEqual(t['status'],'on')
        self.assertEqual(self.item('U3')['controls'][0]['status'],'unknown')
        self.source('EN',1)
        for v,s in [(1,'on'),(.5,'off'),(.75,'unknown'),(-.1,'unknown'),(6,'unknown')]:
            self.sc['sources'][-1]['volts']=v
            self.assertEqual(self.item('U2')['controls'][0]['status'],s)

    def test_source_range_disables_thresholds(self):
        next(v for v in self.sc['sources'] if v['net']=='5V')['volts']=.8
        self.assertEqual(self.item('U2')['controls'][0]['status'],'unknown')

    def test_unknown_pin_name_does_not_imply_mode(self):
        self.source('CTRL',3.3)
        control=self.item('U3')['controls'][0]
        self.assertEqual(control['status'],'unknown')
        self.assertIsNone(control['thresholds'])
        self.assertAlmostEqual(control['volts'],3.3)

    def test_no_cross_page_short(self):
        self.g['nets'].append('s_ffff:CTRL')
        self.sc['revision']=plan(self.g)['revision']
        self.source('s_ffff:CTRL',3.3)
        ctrl=self.item('U3')['controls'][0]
        self.assertEqual(ctrl['other_nets'],['s_ffff:CTRL'])
        self.assertIsNone(ctrl['volts'])

    def test_bounded_candidates(self):
        p=self.g['parts'][1]
        options=catalog(p)
        self.assertEqual(len(options),8)
        self.assertTrue(all(x['partial'] and x['caution'] for x in options))
        self.assertIsNone(self.item('U2','idle')['ready'])
        self.assertIsNone(self.item('U2','sleep')['ready'])
        self.assertEqual(options[0]['mA'],.0087)
        self.assertEqual(options[0]['test_V'],5)
        self.assertEqual(options[0]['required_control_V'],5)
        self.assertEqual(options[3]['token'],'4.5 µA')

    def test_control_mismatch_warns(self):
        opt=catalog(self.g['parts'][1])[0]
        self.sc['edits']['U2']=dict(params=dict(load_mA=opt['mA']),current_key=opt['key'])
        self.source('EN',0)
        self.assertIn('控制脚与手册',' '.join(self.item('U2')['reasons']))

    def test_mismatch_blocks_document(self):
        part=self.g['parts'][1]
        for kind,bad in [('manufacturer','other'),('package','wrong'),('sku','C0'),('mpn','TPS22918DBVT')]:
            self.assertIsNone(ti_sheet(dict(part,sourceMetadata=dict(part['sourceMetadata'],**{kind:bad}))))
        self.assertEqual(catalog(dict(part,pin_roles=list(reversed(part['pin_roles'])))),[])
        self.assertEqual(catalog(dict(part,pending_roles=['VIN'])),[])
        self.assertEqual(catalog(dict(part,review={'replacement':'x'})),[])

    def test_single_return_condition(self):
        next(s for s in self.sc['sources'] if s['net']=='3V3')['volts']=3.2
        self.assertFalse(self.item('U1')['ready'])
        self.assertIn('测试电压',' '.join(self.item('U1')['reasons']))

    def test_multiple_units_same_ref(self):
        self.g['parts'][2]['ref']='U2'
        self.sc['revision']=plan(self.g)['revision']
        self.assertEqual(sum(v['ref']=='U2' for v in self.audit()['rows']),2)


class DeviceConditions(unittest.TestCase):
    """Order-code, physical connection and scenario checks for additional families."""
    def setUp(self):
        self.g, self.sc = sample()

    def device(self, code, roles, nets, *, maker='TI', package='', sku='', numbers=None):
        p = self.g['parts'][1]
        p.update(value=code, pin_roles=roles.split(), nets=nets.split(),
                 sourceMetadata=dict(mpn=code,manufacturer=maker,package=package,sku=sku))
        p['pin_numbers'] = numbers or [str(i+1) for i in range(len(p['nets']))]
        self.g['nets'] = sorted({n for x in self.g['parts'] for n in x['nets']})
        self.sc['revision'] = plan(self.g)['revision']
        return p

    def row(self, mode='active'):
        r = report(self.g,dict(scenario=self.sc,mode=mode))
        return next(x for x in r['rows'] if x['ref']=='U2')

    def test_usb_uart_identity_and_power(self):
        p=self.device('CH340C','GND TXD RXD V3 D+ D- NC. OUT# CTS# DSR# RI# DCD# DTR# RTS# R232 VP',
                      'GND TX RX 3V3 DP DN N1 N2 N3 N4 N5 N6 N7 N8 GND 3V3',maker='WCH',package='SOP-16',sku='C84681')
        self.assertEqual([x['mA'] for x in catalog(p)],[4,12,.04,.15])
        self.assertEqual(self.row()['ready']['mA'],4)
        self.assertEqual(self.row('sleep')['ready']['mA'],.04)
        self.assertFalse(catalog(dict(p,nets=[*p['nets'][:3],'ALT',*p['nets'][4:]])))
        for k,v in [('sku','C0'),('package','SOP-8'),('manufacturer','other')]:
            self.assertFalse(catalog(dict(p,sourceMetadata=dict(p['sourceMetadata'],**{k:v}))))

    def test_hub_pin_numbering_is_package_specific(self):
        p=self.device('CH334P','XO XI DM4 DP4 DM3 DP3 DM2 DP2 DM1 DP1 DMU DPU RESET#/CDP PGANG V5 VDD33 GND',
                      'XO XI A B C D E F H I J K RESET PG 3V3 3V3 GND',maker='WCH',package='QFN-16(3x3)',sku='C5373042')
        self.assertEqual([x['mA'] for x in catalog(p)],[85,42,25,21,20,.3,.12,.4])
        self.assertFalse(self.row()['ready'])
        self.assertFalse(catalog(dict(p,pin_numbers=[*p['pin_numbers'][:-3],'19','20','25'])))
        self.assertFalse(catalog(dict(p,nets=[*p['nets'][:-3],'5V','3V3','GND'])))

    def test_flash_maximum_only_read_is_not_a_default(self):
        p=self.device('W25Q128JVSIQ','CS# DO IO2 GND DI CLK IO3 VP','CS DO IO2 GND DI CLK IO3 3V3',
                      maker='WINBOND',sku='C97521')
        opts=catalog(p)
        self.assertEqual([v['mA'] for v in opts if v['mode']=='active'],[15,18,20])
        self.assertTrue(all(v['column']=='max' for v in opts if v['mode']=='active'))
        self.assertFalse(self.row()['ready'])
        self.assertFalse(self.row('idle')['ready'])
        self.assertFalse(catalog(dict(p,pin_roles=list(reversed(p['pin_roles'])))))

    def test_active_low_switch_and_voltage_range(self):
        p=self.device('TPS2552DBVR','IN GND EN FAULT ILIM OUT','5V GND EN FAULT ILIM AUX')
        row=self.row('sleep')
        self.assertEqual(row['controls'][0]['status'],'off')
        self.assertTrue(row['controls'][0]['thresholds']['active_low'])
        self.assertIsNone(row['ready'])
        self.assertIn('6.5 V',' '.join(row['reasons']))
        self.sc['sources'].append(dict(net='EN',volts=0,role='signal'))
        self.assertEqual(self.row()['controls'][0]['status'],'on')
        self.sc['sources'][-1]['volts']=.9
        self.assertEqual(self.row()['controls'][0]['status'],'unknown')
        self.assertEqual([x['mA'] for x in catalog(p) if x['mode']=='sleep'],[.0001,.001])

    def test_tps25820_reference_and_charge_input(self):
        p=self.device('TPS25820DSSR','IN IN CHG EN FAULT# SINK# POL# REF CC1 GND CC2 OUT GND',
                      '5V 5V GND 5V F S P REF CC1 GND CC2 AUX GND')
        row=self.row()
        self.assertEqual(row['controls'][0]['status'],'on')
        self.assertFalse(row['ready'])
        self.assertTrue(any(x['mA']==.21 for x in row['options']))
        self.assertTrue(any('REF' in why for why in row['reasons']))
        self.assertFalse(catalog(dict(p,nets=['3V3',*p['nets'][1:]])))

    def test_boost_is_not_a_linear_regulator(self):
        self.device('TPS61023DRLR','FB EN VIN GND SW VOUT','FB 3V3 3V3 GND SW AUX')
        row=self.row()
        self.assertNotEqual(row['kind'],'LDO')
        self.assertFalse(row['modeled'])
        self.assertIn('升压',' '.join(row['reasons']))
        self.assertFalse(any(s['owner']=='U2' for s in plan(self.g)['sources']))

    def test_no_connect_and_raw_pin_conflict(self):
        p=self.g['parts'][1]
        meta=p['sourceMetadata']
        meta['pins']=[dict(number=n,name=r,nc=False) for n,r in zip(p['pin_numbers'],p['pin_roles'])]
        self.assertTrue(ti_sheet(p))
        meta['pins'][2]['nc']=True
        self.assertIsNone(ti_sheet(p))
        meta['pins'][2].update(nc=False,name='OUT')
        self.assertFalse(catalog(p))
        meta['pins'][2]['name']='ON'
        meta['pins'][0]['nc']=True
        self.assertFalse(binding(p,plan(self.g)['items'][1]))

    def test_control_test_conditions_separate_from_logic(self):
        self.sc['sources'].append(dict(net='EN',volts=3.3,role='signal'))
        row=self.row('idle')
        self.assertEqual(row['controls'][0]['status'],'on')
        self.assertIn('ON',' '.join(row['reasons']))
        self.assertTrue(any('5 V' in why for why in row['reasons']))
        self.assertFalse(row['ready'])


class Records(unittest.TestCase):
    def setUp(self):
        self.g,self.sc=sample()

    def make(self,pid='U3',**fields):
        return operate('static_record',self.g,dict(scenario=self.sc,id=pid,record=parameter(**fields),create=True))

    def apply(self,pid='U3',**fields):
        data=self.make(pid,**fields)
        self.sc['edits'][pid]=dict(load_record=data['record'],params=dict(load_mA=data['mA']))
        return data['record']

    def test_user_sources(self):
        for origin in ['estimate','manual','measured']:
            self.apply(origin=origin,page=2 if origin=='manual' else None)
            row=next(r for r in report(self.g,dict(scenario=self.sc))['rows'] if r['id']=='U3')
            self.assertEqual(row['evidence']['personal']['origin'],origin)
            self.assertAlmostEqual(row['actual_mA'],.125)
            self.assertTrue(row['origin'].startswith('个人'))

    def test_reject_changed_values(self):
        record=self.apply()
        record['token']='8 mA'
        with self.assertRaises(ValueError):
            run(self.g,self.sc)
        record['token']='0.125 mA'
        self.sc['edits']['U3']['params']['load_mA']=2
        with self.assertRaises(ValueError):
            run(self.g,self.sc)

    def test_unknown_fields(self):
        for invalid in [dict(origin='datasheet'),dict(mode='operating'),dict(page=21),dict(test_V=True),
                        dict(origin='measured',test_V=None),dict(origin='manual',page=False),
                        dict(token='1 V'),dict(reference=''),dict(condition='a\nb'),dict(pdf_sha256='???'),
                        dict(unknown='bad'),dict(origin='manual',page=1,pdf_sha256='x'*64)]:
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                self.make(**invalid)

    def test_record_transfer(self):
        item=self.apply()
        clone=deepcopy(self.g)
        p=clone['parts'][2]
        p['id']='new'
        p['ref']='U67'
        row=plan(clone)['items'][2]
        self.assertEqual(record(p,row,item),item)
        for field in ['manufacturer','package','mpn']:
            bad=deepcopy(p)
            bad['sourceMetadata'][field]='another'
            with self.assertRaises(ValueError):
                record(bad,row,item)
        with self.assertRaises(ValueError):
            record(p,dict(row,ports={'supply':'GND','return':'3V3'}),item)
        self.assertIsNone(binding(dict(p,pin_numbers=['1','1','2']),row))

    def test_ambiguous_net(self):
        self.g['quarantine']=dict(nets=['CTRL'])
        with self.assertRaises(ValueError):
            self.make()

    def test_manual_pair(self):
        self.sc['edits']['U3']=dict(load=['3V3','GND'])
        r=self.apply()
        self.sc['edits']['U3']['load']=['3V3','GND']
        self.assertAlmostEqual(run(self.g,self.sc)['loads'][0]['mA'],.125)
        self.sc['edits']['U3']['load']=['CTRL','GND']
        with self.assertRaises(ValueError):
            run(self.g,self.sc)

    def test_compare_is_disjoint(self):
        self.apply('U1')
        saved=deepcopy(self.sc)
        out=compare(self.g,dict(self.sc,id='U1',keys=[v['key'] for v in catalog(self.g['parts'][0])[:2]]))
        self.assertEqual(len(out['cases']),2)
        self.assertEqual(self.sc,saved)
        self.sc['edits']['U1']['current_key']=catalog(self.g['parts'][0])[0]['key']
        with self.assertRaises(ValueError):
            run(self.g,self.sc)

    def test_snapshot_without_local_storage(self):
        first=deepcopy(self.sc)
        self.apply(test_V=3.0)
        with TemporaryDirectory() as d:
            shelf=Shelf(Path(d)/'test.sqlite')
            entry=shelf.save(self.g,'test','',dict(revision=self.sc['revision'],cases=[
                dict(name='initial',scenario=first),dict(name='with current',scenario=self.sc)]))
            graph,data=shelf.load(entry['id'])
            sc=data['request']['cases'][1]['scenario']
            result=run(graph,sc)
            self.assertEqual(result['loads'][0]['evidence']['personal']['reference'],'演练数据')
            self.assertIn('与耗流测试电压',' '.join(x['reason'] for x in result['alerts']))

    def test_pdf_leads(self):
        raw=b'%PDF-1.5'
        lines=['DEMO-LOAD','IQ Quiescent current 35 uA','IQ Quiescent current IOUT = 0 A',
               'ISD Shutdown current 0.1 2 µA','IDD Sleep current 5 mA max','Output current 5 A',
               'Operating current 1100 nA','IQ Quiescent current IOUT = 2 mA','ICC = 3 mA to 5 mA']
        with patch('designlab.citations.parse',return_value={1:list(enumerate(lines,1))}):
            out=extract(self.g,dict(id='U3',pdf=b64encode(raw).decode()))
            self.assertEqual(out['sha256'],sha256(raw).hexdigest())
            self.assertEqual([v['token'] for v in out['rows'] if v['token']],['35 uA','1100 nA'])
            self.assertEqual(out['rows'][0]['mode'],'idle')
            self.assertEqual(out['verified'],[])
            self.assertFalse(extract(self.g,dict(id='U1',pdf=b64encode(raw).decode()))['rows'])

    def test_invalid_pdf(self):
        for bad in ('test','%%%%',1,[],None):
            with self.assertRaises(ValueError):
                extract(self.g,dict(id='U3',pdf=bad))

    def test_ranges_decimal_commas_and_conditions_are_not_values(self):
        lines=['DEMO-LOAD','IQ 1,250 uA','IDD current 3.2 / 5.6 mA','IQ 1 to 4 uA',
               'IQ min. 3 uA','Standby current IL = 15 mA','IQ (Iout1 = 25 mA)',
               'IQ Quiescent current 2.50 μA']
        with patch('designlab.citations.parse',return_value={2:list(enumerate(lines,1))}):
            out=extract(self.g,dict(id='U3',pdf=b64encode(b'%PDF-declared').decode()))
            self.assertEqual([v['token'] for v in out['rows'] if v['token']],['2.50 μA'])

    def test_readable_real_text_layer(self):
        try:
            import fitz
        except ImportError:
            self.skipTest('PyMuPDF not installed')
        with fitz.open() as pdf:
            page=pdf.new_page()
            page.insert_text((50,55),'DEMO-LOAD')
            page.insert_text((50,80),'IQ Quiescent current 190 uA')
            data=pdf.tobytes()
        result=operate('static_extract',self.g,dict(id='U3',pdf=b64encode(data).decode()))
        self.assertEqual(result['rows'][0]['token'],'190 uA')
        self.assertEqual(result['rows'][0]['page'],1)

\n