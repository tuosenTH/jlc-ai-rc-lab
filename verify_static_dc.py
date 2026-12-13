"""DC regressions use isolated scenarios, no model approvals or online requests."""
from copy import deepcopy
from unittest import TestCase,mock

from designlab.dc_layout import page_hints,native_shapes
from designlab.static_plan import plan,demo
from designlab.static_dc import run
from designlab.api import operate


def part(ref,kind,value,roles,nets):
    return dict(ref=ref,id=ref,kind=kind,value=value,pin_roles=roles.split(),nets=nets.split(),
                pin_numbers=[str(i+1) for i in range(len(roles.split()))],unresolved=[])


def graph(*items):
    return dict(parts=list(items),nets=sorted({n for p in items for n in p['nets']}),erc=[],issues=[],wires=[])


def request(g,drives=None,edits=None):
    d=plan(g)
    sources=d['sources'] if drives is None else [dict(net=n,volts=v) for n,v in drives.items()]
    return dict(revision=d['revision'],ground='GND',sources=sources,edits=edits or {})


class Layout(TestCase):
    def test_explicit_wins_and_overlap(self):
        a=part('R1','R','10k','1 2','V GND');a.update(x=50,y=50)
        shape=dict(id='a',title='原有标题',x=0,y=0,w=100,h=100)
        pg=dict(parts=[a],regions=[shape],notes=[dict(x=30,y=20,text='另一个标题',fontSize=40)])
        self.assertEqual(page_hints(pg)['R1']['title'],'原有标题')
        pg['regions'].append(dict(shape,id='b',title='另一框'))
        self.assertEqual(page_hints(pg)['R1']['source'],'overlap')
        a.update(x=150)
        self.assertFalse(page_hints(pg))

    def test_non_electrical_loop_and_unclosed_wire(self):
        lines={str(i):dict(startX=x,startY=y,endX=a,endY=b) for i,(x,y,a,b) in enumerate(
            [(0,0,100,0),(100,0,100,100),(100,100,0,100),(0,100,0,0)])}
        shapes=native_shapes(dict(LINE=lines),lambda x,y:(x,y))
        self.assertEqual(len(shapes),1)
        lines['0']['lineGroup']='wire'
        self.assertFalse(native_shapes(dict(LINE=lines),lambda x,y:(x,y)))

    def test_annotation_does_not_change_current(self):
        g=demo();before=deepcopy(g)
        a=request(g,edits={'U2':dict(params=dict(load_mA=8))})
        r=run(g,a)
        self.assertEqual(before,g)
        self.assertAlmostEqual(r['rails'][0]['mA'],10.35)
        self.assertAlmostEqual(r['volts']['VLOAD'],3.22)
        self.assertEqual(r['states']['Q1'],'active')
        a['edits']['R1']=dict(group='重新归组')
        r2=run(g,a)
        self.assertEqual(r['netlist'],r2['netlist'])
        self.assertAlmostEqual(r2['rails'][0]['modules']['重新归组'],8)
        self.assertNotEqual(r['rails'][0]['modules'],r2['rails'][0]['modules'])

    def test_ai_suggests_without_modifying(self):
        g=demo();before=deepcopy(g)
        with mock.patch('astra_reader.choose',return_value=dict(selected='理想稳压输出',codex={})) as choose:
            x=operate('static_advice',g,dict(id='U1',ai=True))
            self.assertEqual(x['kind'],'LDO')
            self.assertNotIn('3V3',choose.call_args.args[0])
        self.assertEqual(g,before)


class OperatingPoint(TestCase):
    def test_empty_load_does_not_prove_zero(self):
        g=demo();r=run(g,request(g))
        self.assertFalse(r['complete'])
        self.assertIn('U2',[x['ref'] for x in r['missing']])
        self.assertTrue(r['solved'])

    def test_saturation_and_cutoff(self):
        g=demo();g['parts'][6]['value']='2k'
        a=request(g,edits={'U2':dict(params=dict(load_mA=8))})
        r=run(g,a)
        self.assertAlmostEqual(r['rails'][0]['mA'],9.9)
        self.assertAlmostEqual(r['volts']['OUT'],.2)
        self.assertEqual(r['states']['Q1'],'sat')
        g['parts'][5]['nets'][0]='GND'
        r=run(g,request(g,edits=a['edits']))
        self.assertAlmostEqual(r['rails'][0]['mA'],8.33,places=6)
        self.assertEqual(r['states']['Q1'],'off')

    def test_diode_and_zener(self):
        g=graph(part('R','R','1k','1 2','V O'),part('D','LED','LED','A K','O GND'))
        r=run(g,request(g,{'V':3.3}))
        self.assertAlmostEqual(r['rails'][0]['mA'],1.3,places=4)
        self.assertEqual(r['states']['D'],'forward')
        g['parts'][1]=part('DZ','ZENER','ZENER','K A','O GND')
        r=run(g,request(g,{'V':6},dict(DZ=dict(params=dict(vz=5.1,minimum_mA=1)))))
        self.assertAlmostEqual(r['volts']['O'],5.1,places=4)
        self.assertEqual(r['states']['DZ'],'reverse')
        self.assertEqual(r['alerts'][0]['severity'],'high')

    def test_mos_switch(self):
        g=graph(part('R','R','1k','1 2','V O'),part('Q','M','NMOS','D G S','O EN GND'))
        r=run(g,request(g,{'V':3.3},dict(Q=dict(params={'state':'on'}))))
        self.assertAlmostEqual(r['rails'][0]['mA'],3300/1000.05)
        r=run(g,request(g,{'V':3.3},dict(Q=dict(params={'state':'off'}))))
        self.assertAlmostEqual(r['rails'][0]['mA'],0)

    def test_adj_and_upstream(self):
        g=graph(part('U','UNSUPPORTED','LM317','IN OUT ADJ','VIN OUT ADJ'),
                part('R1','R','240','1 2','OUT ADJ'),part('R2','R','720','1 2','ADJ GND'))
        d=plan(g)
        self.assertEqual(d['sources'][0]['volts'],5)
        a=request(g,edits={'U':dict(params=dict(iq_mA=1))})
        a['sources'].append(dict(net='VIN',volts=8))
        r=run(g,a)
        self.assertAlmostEqual(r['rails'][1]['mA'],1+5000/960)
        self.assertAlmostEqual(r['volts']['ADJ'],3.75)

    def test_disallow_parallel_regulators(self):
        g=demo();g['parts'].append(dict(g['parts'][0],id='U9',ref='U9'))
        with self.assertRaises(ValueError):run(g,request(g,{'3V3':3.3}))

    def test_stale_and_bad_settings(self):
        g=demo();a=request(g)
        for update in [dict(revision='older'),dict(ground='bad'),dict(sources=a['sources']*2),
                       dict(edits={'Q1':dict(params=dict(beta=float('nan')))}),
                       dict(edits={'Q1':dict(params=dict(beta=-1))}),dict(edits={'Q1':dict(load=['OUT','fake'])})]:
            with self.assertRaises(ValueError):run(g,a|update)

    def test_comparator_pull_and_opamp(self):
        g=graph(part('U','UNSUPPORTED','LM393','IN+ IN- OUT VP GND','A B Y V GND'),
                part('R1','R','10k','1 2','V Y'))
        for a,expected in [(2,3.3),(1,3.3/10001)]:
            r=run(g,request(g,dict(A=a,B=1.5,V=3.3)))
            self.assertAlmostEqual(r['volts']['Y'],expected,places=5)
        g=graph(part('U','UNSUPPORTED','LM358','IN+ IN- OUT VP GND','A Y Y V GND'),
                part('R1','R','10k','1 2','Y GND'))
        r=run(g,request(g,dict(A=1.2,V=5)))
        self.assertAlmostEqual(r['volts']['Y'],1.2,places=4)

    def test_manual_load_and_omission(self):
        g=graph(part('U','UNSUPPORTED','unidentified','1 2','V GND'))
        d=run(g,request(g,dict(V=3.3),dict(U=dict(load=['V','GND'],params={'load_mA':7}))))
        self.assertAlmostEqual(d['rails'][0]['mA'],7)
        self.assertEqual(run(g,request(g,dict(V=3.3),dict(U=dict(open=True))))['flows'],[])

    def test_pnp_and_tl431(self):
        g=graph(part('Q','PNP','PNP','B C E','B C V'),part('RB','R','130k','1 2','B GND'),
                part('RC','R','1k','1 2','C GND'))
        r=run(g,request(g,dict(V=3.3)))
        self.assertAlmostEqual(r['volts']['C'],2)
        self.assertAlmostEqual(r['rails'][0]['mA'],2.02)
        g=graph(part('U','UNSUPPORTED','TL431','A K REF','GND K F'),part('R1','R','1k','1 2','V K'),
                part('R2','R','10k','1 2','K F'),part('R3','R','10k','1 2','F GND'))
        r=run(g,request(g,dict(V=9)))
        self.assertEqual(r['states']['U'],'regulate')
        self.assertAlmostEqual(r['volts']['K'],4.99,places=4)

    def test_common_input_comparator_does_not_claim_low(self):
        g=graph(part('U','UNSUPPORTED','LM393','IN+ IN- OUT VP GND','A A Y V GND'),
                part('R1','R','10k','1 2','V Y'))
        r=run(g,request(g,dict(V=3.3,A=1)))
        self.assertFalse(r['complete'])
        self.assertEqual(r['missing'][0]['ref'],'U')
        self.assertNotIn('U',r['states'])

    def test_reflected_power_not_double_counted(self):
        g=demo()
        a=request(g,edits={'U2':dict(params=dict(load_mA=8)),'U1':dict(params=dict(iq_mA=.1,drop=.2,limit_mA=50))})
        a['sources'].append(dict(net='VIN',volts=5))
        r=run(g,a)
        self.assertAlmostEqual(r['rails'][1]['mA'],10.45)
        self.assertAlmostEqual(sum(r['modules'].values()),52.25)
        a['sources'][1]['volts']=3.1
        self.assertEqual(run(g,a)['alerts'][0]['severity'],'high')

    def test_auto_group_and_explicit_group(self):
        g=demo()
        for p in g['parts'][1:]:p.pop('dc_region')
        d=plan(g)
        self.assertEqual(d['origins'],dict(frame=1,auto=7))
        self.assertEqual(d['items'][0]['group_name'],'稳压电源')
        r=run(g,request(g,edits={'U2':dict(params=dict(load_mA=8))}))
        self.assertAlmostEqual(r['rails'][0]['mA'],10.35)

    def test_mcp_readonly(self):
        import json,tempfile
        from pathlib import Path
        from rc_mcp import call
        from lab_control import Lab
        with tempfile.TemporaryDirectory() as tmp:
            lab=Lab(Path(tmp),Path(tmp))
            g=demo();before=deepcopy(g);lab.projects['id']=(g,None)
            d=call(lab,'rc_design',dict(project='id',action='static_plan'))['task']
            a=request(g,edits={'U2':dict(params=dict(load_mA=8))})
            self.assertEqual(d['revision'],a['revision'])
            r=call(lab,'rc_design',dict(project='id',action='static_run',scenario=json.dumps(a)))
            self.assertAlmostEqual(r['metrics']['rails'][0]['mA'],10.35)
            self.assertEqual(g,before)


    def test_scene_resistor_updates_feedback_and_does_not_override_manual(self):
        g=graph(part('U','UNSUPPORTED','LM317','IN OUT ADJ','VIN OUT ADJ'),
                part('R1','R','240','1 2','OUT ADJ'),part('R2','R','720','1 2','ADJ GND'))
        a=request(g,edits={'R2':dict(params=dict(ohm=240))})
        self.assertAlmostEqual(run(g,a)['volts']['OUT'],2.5)
        a['sources'][0].update(manual=True,volts=3.0)
        r=run(g,a)
        self.assertAlmostEqual(r['volts']['OUT'],3.0)
        self.assertTrue(any('分压' in w['reason'] or '反馈' in w['reason'] for w in r['alerts']))
        self.assertEqual(g['parts'][2]['value'],'720')

    def test_static_mode_sweep_keeps_original_unchanged(self):
        g=demo()
        a=request(g,edits={'R4':dict(params=dict(ohm=2000)),'U2':dict(params=dict(load_mA=8))})
        self.assertEqual(run(g,a)['states']['Q1'],'sat')
        self.assertEqual(run(g,request(g))['states']['Q1'],'active')
        self.assertEqual(g['parts'][6]['value'],'1k')
