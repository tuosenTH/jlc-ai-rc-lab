"""Ensure DC annotations are read-only, pin-specific and independent of a reference's spelling."""
from copy import deepcopy
from unittest import TestCase

from designlab.api import operate
from designlab.dc_drawing import drawing
from designlab.static_plan import demo
from verify_static_dc import graph,part,request


def resistor(pid,reverse=False):
    p=part('R1','R','1k','1 2','GND V' if reverse else 'V GND')
    return dict(p,id=pid,x=30,y=15,pins=[[10,15],[50,15]],pageId=pid,instance=[pid])


class Drawing(TestCase):
    def test_annotation_does_not_change_solver_or_input(self):
        g=demo();before=deepcopy(g)
        req=request(g,edits={'U2':dict(params=dict(load_mA=8))})
        regular=operate('static_run',g,req)
        result=operate('static_run',g,dict(req,drawing=True))
        view=result.pop('drawing')
        self.assertEqual(result['netlist'],regular['netlist'])
        self.assertEqual(result['volts'],regular['volts'])
        self.assertEqual(g,before)
        self.assertEqual(len(view['parts']),8)
        rows={p['id']:p for p in view['parts']}
        self.assertAlmostEqual(rows['R1']['dc']['loss'],.64)
        self.assertEqual(rows['R1']['dc']['flow'][0]['arrow'],[0,1])
        self.assertEqual(rows['Q1']['symbol_order'],[1,0,2])
        self.assertEqual(rows['Q1']['dc']['state'],'active')
        self.assertEqual(len(rows['Q1']['dc']['flow']),2)
        self.assertIsNone(rows['U1']['dc']['loss'])

    def test_reverse_flow_same_ref_and_changed_scenario(self):
        g=graph(resistor('a'),resistor('b',True))
        a=request(g,{'V':3.3},edits={'b':dict(params=dict(ohm=330))})
        r=operate('static_run',g,a|dict(drawing=True))
        p,q=r['drawing']['parts']
        self.assertEqual(p['ref'],q['ref'])
        self.assertEqual(q['value'],'330 Ω')
        self.assertEqual(g['parts'][1]['value'],'1k')
        self.assertEqual(q['dc']['flow'][0]['arrow'],[1,0])
        self.assertAlmostEqual(q['dc']['flow'][0]['mA'],10)
        self.assertAlmostEqual(p['dc']['loss'],10.89)
        self.assertNotEqual(r['drawing']['stamp'],operate('static_run',g,request(g,{'V':3.3})|dict(drawing=True))['drawing']['stamp'])

    def test_ambiguous_current_does_not_create_arrows(self):
        p=part('U1','UNSUPPORTED','ES8311','AVDD DVDD PVDD AGND DGND','V V V GND GND')
        p.update(x=80,y=40,pins=[[i*10,40] for i in range(5)])
        g=graph(p)
        req=request(g,{'V':3.3},edits=dict(U1=dict(params=dict(load_mA=8))))
        r=operate('static_run',g,req|dict(drawing=True))
        dc=r['drawing']['parts'][0]['dc']
        self.assertEqual(len(dc['flow']),1)
        self.assertIsNone(dc['flow'][0]['arrow'])
        self.assertAlmostEqual(dc['loss'],26.4)

    def test_unknown_and_zero_are_distinct(self):
        g=demo();r=operate('static_run',g,request(g)|dict(drawing=True))
        parts={x['id']:x for x in r['drawing']['parts']}
        self.assertIsNone(parts['U2']['dc']['loss'])
        self.assertTrue(parts['U2']['dc']['missing'])
        self.assertTrue(parts['R1']['dc']['flow'])
        self.assertIsNone(parts['R1']['dc']['flow'][0]['arrow'])

    def test_no_geometry_is_reported(self):
        g=graph(part('R','R','1k','1 2','V GND'))
        r=operate('static_run',g,request(g,{'V':3.3}))
        self.assertNotIn('drawing',r)
        self.assertEqual(drawing(g,r)['unplaced'],['R'])

    def test_severe_warning_is_attached_to_its_instance(self):
        g=demo()
        a=request(g,edits={'U2':dict(params=dict(load_mA=8)),'U1':dict(params=dict(limit_mA=2))})
        r=operate('static_run',g,a|dict(drawing=True))
        rows={p['id']:p for p in r['drawing']['parts']}
        self.assertEqual(rows['U1']['dc']['level'],'high')
        self.assertLess(rows['U1']['dc']['stage']['margin_mA'],0)
        self.assertIsNone(rows['R1']['dc']['level'])
