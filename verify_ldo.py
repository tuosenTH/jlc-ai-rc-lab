"""Regression tests for opt-in datasheet dropout studies."""
from copy import deepcopy
from unittest import TestCase

from designlab.ldo_bench import stand
from designlab.ldo_curves import Curve
from designlab.static_meter import build
from designlab.static_plan import plan
from designlab.static_regulation import run


def part(ref, kind, value, roles, nets, numbers, *, meta=None, unresolved=None):
    row = dict(ref=ref, id=ref, kind=kind, value=value, pin_roles=roles,
               pin_numbers=numbers, nets=nets, unresolved=unresolved or [],
               pending_roles=[])
    if meta:
        row['sourceMetadata'] = meta
    return row


def radio_ldo_graph(load='22R'):
    meta = dict(mpn='ME6210A33M3G', manufacturer='MICRONE(南京微盟)',
                package='SOT-23', sku='C236680')
    u4 = part('U4', 'UNSUPPORTED', 'ME6210A33M3G',
              ['VIN', 'VOUT', 'VSS'], ['VIN', 'OUT', 'GND'], ['3', '2', '1'],
              meta=meta, unresolved=['U4 类型 UNSUPPORTED 尚未接入求解器'])
    r1 = part('R1', 'R', load, ['P', 'N'], ['OUT', 'GND'], ['1', '2'])
    return dict(parts=[u4, r1], nets=['VIN', 'OUT', 'GND'],
                erc=[], issues=[], wires=[])


def scenario(graph, source_v=3.4):
    data = plan(graph)
    return data, dict(
        revision=data['revision'], ground='GND',
        sources=[dict(net='VIN', volts=source_v),
                 dict(net='OUT', owner='U4', volts=3.3)],
        edits={}, gpio={}, purposes={}, logic={})


class CurveTests(TestCase):
    def test_lookup_uses_table_and_bounded_interpolation(self):
        graph = radio_ldo_graph()
        data = plan(graph)
        item = next(x for x in data['ldos'] if x['ref'] == 'U4')
        curve = Curve.make(item, 'typ')
        self.assertEqual(curve.lookup(.1), (.1, 'table', [100.]))
        value, source, bracket = curve.lookup(.15)
        self.assertAlmostEqual(value, .15)
        self.assertEqual(source, 'linear')
        self.assertEqual(bracket, [100., 200.])

    def test_lookup_rejects_outside_datasheet_range(self):
        graph = radio_ldo_graph()
        item = next(x for x in plan(graph)['ldos'] if x['ref'] == 'U4')
        curve = Curve.make(item, 'typ')
        with self.assertRaisesRegex(ValueError, '范围外'):
            curve.lookup(.008)
        with self.assertRaisesRegex(ValueError, '范围外'):
            curve.lookup(.25)


class BenchTests(TestCase):
    def test_me6210_typical_and_max_points_replay(self):
        graph = radio_ldo_graph()
        item = next(x for x in plan(graph)['ldos'] if x['ref'] == 'U4')
        typical = stand(item, 'typ')
        maximum = stand(item, 'max')
        self.assertEqual(typical['counts'], dict(crossings=3, voltages=2403, loads=39))
        self.assertEqual(maximum['counts'], dict(crossings=3, voltages=2403, loads=39))
        self.assertEqual([round(x['extracted_mV'], 6) for x in typical['checks']],
                         [10., 100., 200.])
        self.assertEqual([round(x['extracted_mV'], 6) for x in maximum['checks']],
                         [13., 130., 260.])


class CircuitTests(TestCase):
    def test_resistive_load_is_coupled_to_dropout(self):
        graph = radio_ldo_graph()
        _, q = scenario(graph)
        result = run(graph, dict(scenario=q, model=dict(part='U4', column='typ')))
        row = result['cases'][0]
        self.assertEqual(result['counts']['solved'], 1)
        self.assertEqual(row['state'], 'dropout')
        self.assertAlmostEqual(row['coupled']['output_mA'], 147.8260869565)
        self.assertAlmostEqual(row['coupled']['out_V'], 3.25217391304348)
        self.assertAlmostEqual(row['coupled']['drop_mV'], 147.8260869565)
        self.assertAlmostEqual(row['coupled']['residual_V'], 0.)

    def test_missing_upstream_is_blocked_without_filling_voltage(self):
        graph = radio_ldo_graph()
        _, q = scenario(graph)
        q['sources'] = [q['sources'][1]]
        result = run(graph, dict(scenario=q, model=dict(part='U4', column='typ')))
        row = result['cases'][0]
        self.assertEqual(row['state'], 'blocked')
        self.assertIn('上游', row['blocked'])
        self.assertIsNone(row['coupled'])

    def test_meter_uses_recomputed_voltage_and_keeps_ldo_provenance(self):
        graph = radio_ldo_graph()
        _, q = scenario(graph)
        result = build(graph, dict(scenario=q, side='ldo',
                                   regulation=dict(part='U4', column='typ')))
        self.assertEqual(result['side'], 'ldo')
        self.assertIn('U4 · 典型压差模型', result['side_label'])
        values = {(row['a'], row['b']): row['model'] for row in result['rows']}
        self.assertAlmostEqual(values[('VIN', 'GND')], 3.4)
        self.assertAlmostEqual(values[('OUT', 'GND')], 3.25217391304348)
        self.assertAlmostEqual(values[('VIN', 'OUT')], .14782608695652)

    def test_original_graph_is_not_mutated(self):
        graph = radio_ldo_graph()
        before = deepcopy(graph)
        _, q = scenario(graph)
        run(graph, dict(scenario=q, model=dict(part='U4', column='max')))
        self.assertEqual(graph, before)


if __name__ == '__main__':
    import unittest
    unittest.main()
