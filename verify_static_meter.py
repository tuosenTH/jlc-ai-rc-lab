"""DC measuring sheets use generated fixtures. No row here claims a hardware observation."""
from copy import deepcopy
import csv
from decimal import Decimal
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from designlab.api import operate
from designlab.static_meter import build, model_value
from designlab.static_plan import plan
from designlab.static_readings import (FIXED, EDITABLE, OUTPUT, MAX_BYTES, compare, parse_csv,
                                       parse_records, quantity, safe)
from designlab.static_select import search
from designlab.static_studies import Shelf
from verify_static_dc import graph, part, request
from verify_static_matrix import matrix, resistor
from verify_static_power import mcu, set_gpio
from verify_static_select import tiny
from verify_static_studies import browser, demo_inputs, with_trial


def decode(text):
    return list(csv.reader(io.StringIO(text.removeprefix('\ufeff'), newline='')))


def encode(rows, delimiter=','):
    buf = io.StringIO(newline='')
    csv.writer(buf, delimiter=delimiter).writerows(rows)
    return buf.getvalue()


def voltage(a='V', b='GND'):
    return dict(kind='voltage', a=a, b=b)


def compute(v, reading, absolute='', relative='', unit='V'):
    return compare(dict(unit=unit, model=v, case='Case', label='meter', a='P', b='N'),
                   dict(reading=reading, absolute=absolute, relative=relative, note=''))


def simple():
    g = resistor()
    return g, dict(scenario=request(g, {'V': 5.}))


class Quantities(TestCase):
    def test_explicit_and_implicit_units(self):
        for text, unit, expected in [
                ('-35.2 mV','V','-.0352'), ('12.','mA','12'), ('0.0025 A','mA','2.5'),
                ('-3.50e2 μA','mA','-.35'), ('−1.5µV','V','-.0000015'), ('2％','%','2'),
                ('250nA','mA','.00025'), ('1e-8 V','V','1e-8'), ('+.09  %','%','.09'),
                ('10 nV','V','.00000001'), ('','mA',None)]:
            with self.subTest(text=text):
                self.assertEqual(quantity(text,unit), None if expected is None else Decimal(expected))

    def test_invalid_units_numbers_range_and_formulas(self):
        for token in ['3 A','mV','3 mv','5 kV','4.1V+0.3V','1,2','=2','+1*12','@cmd',
                      '5e309','5e-999','NaN','inf','4.2±0.1','2\x00','\t3','1\n',' 3\r','1_000',
                      '1'*19,'9999999999999','0.'+'0'*79,'０.８',True,{},2.2,None]:
            with self.subTest(token=token), self.assertRaises(ValueError):
                quantity(token,'V')
        for text, unit in [('-0.2 mV','V'),('10001%','%'),('1mA','%'),('3v','mA')]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                quantity(text,unit,tolerance=True)

    def test_closed_bound_and_negative_reference(self):
        a = compute(-.08,'-82.6 mV','1 mV','2%')
        self.assertEqual((a['delta'],a['error'],a['percent'],a['allowed'],a['verdict']),
                         (-.0026,.0026,3.25,.0026,'inside'))
        self.assertEqual(compute(-.08,'-82.600001 mV','1mV','2')['verdict'],'outside')
        self.assertEqual(compute(8,'8000 μA','0','0','mA')['verdict'],'inside')
        self.assertEqual(compute(8,'8.00001','','0','mA')['verdict'],'outside')

    def test_zero_floor_and_unrated(self):
        self.assertEqual(compute(0,'0','','10')['verdict'],'absolute_needed')
        self.assertIsNone(compute(0,'0','0.1','10')['percent'])
        self.assertEqual(compute(0,'-2mV','2mV','10')['verdict'],'inside')
        self.assertEqual(compute(0,'1mV','0')['verdict'],'outside')
        self.assertEqual(compute(1,'1000mV')['verdict'],'unrated')
        self.assertEqual(compute(1,'','1mV')['verdict'],'pending')
        self.assertEqual(compute(None,'1.2','0.2')['verdict'],'unavailable')
        self.assertIsNone(compute(None,'1.2','0.2')['allowed'])
        self.assertEqual(model_value(2.4e-14),2.4e-14)
        self.assertIsNone(model_value(float('inf')))

    def test_formula_escaping_only_on_free_text(self):
        for text in ['=3+2','+5V','-2V','@test',' \t=2','\ufeff=3','\u00a0@f']:
            self.assertTrue(safe(text).startswith("'"))
        self.assertEqual(safe('R1, R2'),'R1, R2')


class Interchange(TestCase):
    def setUp(self):
        self.g, self.q = simple()
        self.r = build(self.g,self.q)
        self.rows = decode(self.r['template_csv'])
        self.items = {r['id']:r for r in self.r['rows']}
        self.id = self.rows[1][1]

    def test_bom_empty_template_and_locked_columns(self):
        self.assertTrue(self.r['template_csv'].startswith('\ufeff'))
        self.assertEqual(self.rows[0],[*FIXED,*EDITABLE])
        self.assertEqual(decode(self.r['report_csv'])[0],[*FIXED,*EDITABLE,*OUTPUT])
        self.assertEqual(self.r['origin'],'blank')
        self.assertEqual(self.r['counts']['filled'],0)
        self.assertTrue(all(row[-4:]==['']*4 for row in self.rows[1:]))
        self.assertNotIn('仿真值',self.r['template_csv'])

    def test_reorder_delimiter_blanks_and_omitted(self):
        self.rows[1][-4:] = ['5002mV','1 mV','0.02%','引号 "A", 乙']
        self.rows[2][-4:] = ['.004 A','','','']
        for delimiter in ',;\t':
            text = '\ufeff'+encode([self.rows[0],[],self.rows[2],self.rows[1],[]],delimiter)
            r = build(self.g,dict(self.q, csv=text,origin='exercise'))
            self.assertEqual([x['verdict'] for x in r['rows']],['inside','unrated'])
            self.assertEqual([x['measured'] for x in r['rows']],[5.002,4.])
            self.assertEqual(r['input_sha256'],sha256(text.encode()).hexdigest())
            self.assertEqual(r['rows'][0]['raw']['note'],'引号 "A", 乙')
            self.assertEqual(r['template_csv'],self.r['template_csv'])
        one = build(self.g,dict(self.q,csv=encode(self.rows[:2]),origin='exercise'))
        self.assertEqual((one['counts']['omitted'],one['counts']['pending']),(1,1))
        self.assertIsNone(one['rows'][1]['measured'])

    def test_malformed_or_incompatible_csv(self):
        for i in range(len(FIXED)):
            rows = deepcopy(self.rows)
            rows[1][i] += 'x'
            with self.subTest(column=FIXED[i]), self.assertRaises(ValueError):
                parse_csv(encode(rows),self.items)
        for invalid in [encode(self.rows[:1]),encode(self.rows+[self.rows[1]]),
                        encode(self.rows+[['x']]),encode(self.rows[1:]),'bad','',None,
                        self.r['report_csv'],self.r['template_csv']+'"\n','a'*MAX_BYTES+'x','\x00']:
            with self.subTest(value=str(invalid)[:30]),self.assertRaises(ValueError):
                parse_csv(invalid,self.items)

    def test_origin_and_metadata(self):
        row = dict(id=self.id,reading='4.998 V')
        for patch in [{},dict(origin='bench'),dict(origin='invalid'),dict(origin=[]),
                      dict(origin='bench',source=' \n'),dict(origin='exercise',source='x'*181)]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                build(self.g,dict(self.q,records=[row],**patch))
        # This is a synthetic validation of the attribution field only.
        result = build(self.g,dict(self.q,records=[row],origin='bench',source='synthetic metadata test'))
        self.assertIn('用户标注',result['origin_label'])
        self.assertEqual(result['source'],'synthetic metadata test')
        self.assertEqual(build(self.g,dict(self.q,origin='bench',source='no readings'))['origin'],'blank')

    def test_csv_roundtrip_and_no_formula_execution(self):
        record = dict(id=self.id,reading='-20mV',absolute='2mV',relative='1%',note='=2+2')
        report = build(self.g,dict(self.q,records=[record],origin='exercise',source='@example'))
        cells = decode(report['report_csv'])[1]
        self.assertEqual(cells[-1],"'@example")
        self.assertEqual(cells[len(FIXED):len(FIXED)+4],['-20mV','2mV','1%',"'=2+2"])
        again = build(self.g,dict(self.q,csv=report['readings_csv'],origin='exercise'))
        self.assertEqual(again['rows'],report['rows'])
        with self.assertRaises(ValueError):
            build(self.g,dict(self.q,records=[dict(record,reading='=1+2')],origin='exercise'))

    def test_reject_duplicate_or_forged_records(self):
        one = dict(id=self.id,reading='2')
        for entries in [None,{},[one,one],[{}],[dict(one,model=2)],[dict(one,id=[])],
                        [dict(one,id='bad')],[dict(one,note='x'*201)],[dict(one,reading=1)]]:
            with self.subTest(records=entries), self.assertRaises(ValueError):
                parse_records(entries,self.items)
        with self.assertRaises(ValueError):
            build(self.g,dict(self.q,csv=self.r['template_csv'],records=[one]))

    def test_wrong_sheet_revision_and_scenario(self):
        for update in [dict(sheet='DC-old'),dict(scenario=request(self.g,{'V':5.01})),
                       dict(probes=[voltage('GND','V')]),dict(scenario=dict(self.q['scenario'],revision='x'))]:
            with self.subTest(fields=list(update)),self.assertRaises(ValueError):
                build(self.g,self.q|dict(sheet=self.r['sheet'],csv=self.r['template_csv'])|update)
        self.g['parts'][0]['value']='4k7'
        with self.assertRaises(ValueError):
            build(self.g,dict(scenario=request(self.g,{'V':5.}),csv=self.r['template_csv']))

    def test_browser_number_equivalence_only(self):
        self.assertEqual(build(self.g,browser(self.q))['sheet'],self.r['sheet'])
        q = deepcopy(self.q)
        q['scenario']['sources'][0]['volts']=5.00000001
        self.assertNotEqual(build(self.g,q)['sheet'],self.r['sheet'])


class References(TestCase):
    def test_direction_test_pins_and_reverse_supply(self):
        g = graph(part('R1','R','1k','1 2','V W'),part('R2','R','2k','1 2','GND W'),
                  part('TP1','TERMINAL','','P','V'),part('TP-02','UNSUPPORTED','','P','GND'),
                  part('TP3','R','1T','1 2','V GND'))
        q = dict(scenario=request(g,{'V':5,'W':2}),probes=[
            voltage('V','W'),voltage('W','V'),dict(kind='resistor',id='R2'),
            dict(kind='rail',net='V'),dict(kind='rail',net='W')])
        saved=deepcopy((g,q))
        result=operate('static_meter',g,q)
        self.assertEqual((g,q),saved)
        rows=result['rows']
        for r,value in zip(rows,[3,-3,-1,3,-2]):
            self.assertAlmostEqual(r['model'],value)
        self.assertEqual(rows[0]['pads_a'],['TP1'])
        self.assertEqual(rows[2]['pads_a'],['TP-02'])
        self.assertEqual(decode(result['template_csv'])[1][8],'TP1')
        self.assertEqual(rows[4]['a'],'外部电源')
        self.assertEqual(rows[4]['b'],'W')

    def test_unknown_current_is_not_zero(self):
        g = graph(part('U2','UNSUPPORTED','UNDEFINED','VCC GND','V GND'))
        q = dict(scenario=request(g,{'V':3.3}))
        r = build(g,q)
        self.assertEqual(r['counts']['no_model'],1)
        rail = next(x for x in r['rows'] if x['label']=='边界电流')
        self.assertIsNone(rail['model'])
        self.assertIn('U2',rail['missing'])
        self.assertIn('不能作为总电流基准',rail['reason'])
        r = build(g,dict(q,records=[dict(id=rail['id'],reading='2mA',absolute='10')],origin='exercise'))
        self.assertEqual((r['counts']['unavailable'],r['counts']['inside']),(1,0))

    def test_floating_gpio_distinct_from_zero(self):
        g = graph(mcu())
        low = dict(request(g),gpio=set_gpio(g,'low'))
        floating = dict(request(g),gpio=set_gpio(g,'z'))
        q = dict(matrix=matrix(g,floating,low),probes=[voltage('Y')])
        r = build(g,q)
        self.assertEqual([x['model'] for x in r['rows']],[None,0.])
        self.assertEqual(r['counts']['no_model'],1)
        self.assertTrue(all(x['partial'] for x in r['rows']))

    def test_source_resistance_actual_terminal_voltage(self):
        g = resistor()
        a = request(g,{'V':5})
        a['sources'][0].update(role='signal',series_ohm=1000)
        r = build(g,dict(scenario=a))
        self.assertEqual([x['model'] for x in r['rows']],[2.5,2.5])
        self.assertEqual(r['rows'][1]['a'],'外部信号')

    def test_unavailable_rail_and_removed_branch(self):
        g = graph(part('R1','R','1k','1 2','V GND'),part('R2','R','2k','1 2','U GND'))
        a,b = request(g,{'V':5,'U':1}),request(g,{'U':1},dict(R1=dict(open=True)))
        r = build(g,dict(matrix=matrix(g,a,b),probes=[dict(kind='rail',net='V'),dict(kind='resistor',id='R1')]))
        self.assertEqual([x['model'] for x in r['rows']],[5,5,None,None])
        self.assertTrue(r['rows'][-1]['partial'])

    def test_blocked_case_retains_position(self):
        g = graph(part('D1','LED','LED','A K','V GND'))
        case = request(g,{'V':5})
        r = build(g,dict(scenario=case))
        self.assertFalse(r['cases'][0]['solved'])
        self.assertTrue(r['cases'][0]['blocked'])
        self.assertTrue(all(x['model'] is None for x in r['rows']))
        self.assertTrue(all(x['reason']==r['cases'][0]['blocked'] for x in r['rows']))

    def test_selection_and_counterfactual_cannot_share_ids(self):
        g = resistor()
        task = tiny(g,2,3,tol=5)
        chosen = search(g,task)['selection']
        q = {k:v for k,v in task.items() if k!='search'}
        packet = dict(q,selection=dict(chosen,ohm=1200,corner='high'))
        a = build(g,dict(matrix=packet,focus_resistor='R1'))
        b = build(g,dict(matrix=packet,side='after',focus_resistor='R1'))
        self.assertEqual(a['rows'][1]['model'],2.)
        self.assertAlmostEqual(b['rows'][1]['model'],2/1.26)
        self.assertEqual(b['change']['ohm'],1260)
        self.assertNotEqual(a['sheet'],b['sheet'])
        with self.assertRaises(ValueError):
            build(g,dict(matrix=packet,side='after',csv=a['template_csv']))
        with self.assertRaises(ValueError):
            build(g,dict(matrix=dict(q, selection=dict(chosen,ohm=1111)),side='after'))

    def test_trial_is_rederived_and_non_mutating(self):
        g,q = demo_inputs()
        p = with_trial(g,q)
        old = deepcopy((g,p))
        after = build(g,dict(matrix=p,side='after',probes=[dict(kind='resistor',id='R3')]))
        before = build(g,dict(matrix=p,probes=after['probes']))
        self.assertEqual((g,p),old)
        self.assertEqual(after['change']['resistor'],'R3')
        self.assertGreater(after['rows'][0]['model'],before['rows'][0]['model'])
        with self.assertRaisesRegex(ValueError,'复算建议'):
            build(g,dict(matrix=dict(p,trial=dict(p['trial'],finding='bad')),side='after'))
        self.assertEqual(build(g,dict(matrix=q,probes=before['probes']))['sheet'],before['sheet'])

    def test_wrong_unsupported_or_duplicate_probes(self):
        g,q = simple()
        for probes in [[],None,[voltage()]*17,[voltage(),voltage()],[voltage('V','V')],[voltage('N')],
                       [dict(kind='rail',net='GND')],[dict(kind='resistor',id='x')],[dict(kind='ammeter')],
                       [dict(kind='voltage',a='V',b='GND',value='1.2')],[{'kind':[]}],[None]]:
            with self.subTest(probes=probes), self.assertRaises(ValueError):
                build(g,dict(q,probes=probes))
        for extra in [dict(focus_resistor='X'),dict(side='after'),dict(matrix={}),
                      dict(model=2.),dict(online=True),dict(netlist='.end'),dict(ai=True)]:
            with self.subTest(patch=extra),self.assertRaises(ValueError):
                build(g,q|extra)
        for req in [{},dict(matrix={'targets':[],'results':{}}),dict(matrix=[],side='before')]:
            with self.assertRaises(ValueError):
                build(g,req)

    def test_saved_trial_browser_roundtrip_and_library_not_edited(self):
        g,p = demo_inputs()
        q = with_trial(g,p)
        with TemporaryDirectory() as tmp:
            shelf = Shelf(Path(tmp)/'checks.sqlite')
            uid = shelf.save(g,'test','',q)['id']
            db = shelf.path.read_bytes()
            key = 'study:'+uid
            req = dict(project=key,matrix=browser(q),side='after')
            graph_copy = shelf.project(key,'static_meter',req)
            a = operate('static_meter',graph_copy,req)
            self.assertEqual(a['sheet'],build(g,dict(matrix=q,side='after'))['sheet'])
            req.update(records=[dict(id=a['rows'][0]['id'],reading='6V')],origin='exercise')
            self.assertEqual(operate('static_meter',graph_copy,req)['counts']['filled'],1)
            self.assertEqual(shelf.path.read_bytes(),db)
            with self.assertRaises(ValueError):
                shelf.project(key,'static_meter',dict(req,online=True))

    def test_mcp_local_report_and_graph_immutability(self):
        from lab_control import Lab
        from rc_mcp import call
        with TemporaryDirectory() as tmp:
            lab = Lab(Path(tmp), Path(tmp))
            g,q = simple()
            old = deepcopy(g)
            lab.projects['probe']=(g,None)
            def send(req):
                return call(lab,'rc_design',dict(action='static_meter',project='probe',scenario=json.dumps(req)))
            a = send(q)
            row = a['task']['rows'][0]
            b = send(dict(q,origin='exercise',records=[dict(id=row['id'],reading='4990mV',absolute='10mV')]))
            self.assertEqual(b['metrics']['inside'],1)
            self.assertEqual(b['task']['origin'],'exercise')
            full = json.loads(Path(b['report']).read_text('utf8'))['static_result']
            self.assertEqual(full['sheet'],a['task']['sheet'])
            self.assertIn('软件演练',full['report_csv'])
            self.assertEqual(g,old)
            with self.assertRaises(ValueError):
                send(dict(q,ai=True))


class SchematicPins(TestCase):
    def test_original_numbers_survive_mirrored_part_and_geometry(self):
        g,q = simple()
        p = g['parts'][0]
        p.update(pin_numbers=['2','1'],pins=[[140,-70],[60,-70]],x=100,y=-70,
                 sourceMetadata=dict(pins=[dict(number='2'),dict(number='1')]))
        q = dict(scenario=request(g,{'V':5}),locate=True,focus_resistor='R1')
        source = deepcopy(g)
        r = build(g,q)
        self.assertEqual(g,source)
        self.assertEqual(len(r['drawing']['terminals']),2)
        for row in r['rows'][:2]:
            self.assertEqual([row[k]['label'] for k in ('contact_a','contact_b')],['R1.2','R1.1'])
            self.assertEqual([row[k]['index'] for k in ('contact_a','contact_b')],[0,1])
        self.assertEqual(decode(r['template_csv'])[1][-6:-4],['R1.2','R1.1'])
        self.assertNotIn('bindings',r['drawing'])
        self.assertEqual(build(g,dict(q,locate=False))['sheet'],r['sheet'])

    def test_visible_without_model_but_not_nc_or_unresolved(self):
        from designlab.static_contacts import index
        pad=part('TP8','UNSUPPORTED','','P','ADC')
        pad['unresolved']=['TP8 类型 UNSUPPORTED 尚未接入求解器']
        pad['sourceMetadata']=dict(pins=[dict(number='1',nc=False)])
        g=graph(pad)
        terminals,pads=index(g)
        self.assertEqual(pads['ADC'],['TP8'])
        self.assertEqual(terminals['ADC'][0]['label'],'TP8.1')
        for bad in [dict(pin_numbers=[]),dict(nets=['N/C']),dict(pending_roles=['P']),
                    dict(unresolved=['该节点未确认']),dict(sourceMetadata=dict(pins=[dict(number='2')])),
                    dict(sourceMetadata=dict(pins=[dict(number='1',nc=True)]))]:
            with self.subTest(update=bad):
                self.assertFalse(index(graph(dict(pad,**bad)))[0])
        self.assertFalse(index(dict(g,quarantine=dict(nets=['ADC'])))[1])

    def test_no_fake_coordinates_or_modified_pin_mapping(self):
        from designlab.static_contacts import index
        g,q = simple()
        self.assertFalse(build(g,dict(q,locate=True))['drawing']['terminals'])
        self.assertFalse(index(g,dict(kind='swap',part='R1'))[0])
        self.assertFalse(index(g,dict(kind='series',part='R1'))[0])
        self.assertEqual(len(index(g,dict(kind='resize',resistor='R1'))[0]),2)
        g['parts'][0]['pin_numbers']=['1','1']
        self.assertFalse(index(g)[0])

    def test_ambiguous_labels_and_edited_record_are_not_input(self):
        g,q = simple()
        for bad in [dict(locate='true'),dict(drawing={}),dict(context=q),dict(rows=[]),
                    dict(case_index=1),dict(counts={'inside':10}),dict(contact_a='R2.3')]:
            with self.subTest(update=bad),self.assertRaises(ValueError):
                build(g,q|bad)
        r=build(g,q)
        self.assertEqual(r['context'],q)
        for note in ["'=1+2","''@x","'plain"," =5",'-name','+formula','@cmd']:
            result=build(g,dict(q,records=[dict(id=r['rows'][0]['id'],note=note)]))
            again=build(g,dict(q,csv=result['readings_csv']))
            self.assertEqual(again['rows'][0]['raw']['note'],note.strip())
