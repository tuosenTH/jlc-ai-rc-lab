"""Stage C gates for a synthetic bench. No hardware data required."""

from copy import deepcopy
from math import exp
import unittest
from unittest.mock import patch

from designlab.electrothermal import (
    DEFAULT,
    FIXED,
    advance,
    rail_data,
    solve,
    compare_steps,
    validate,
    timeline,
)
from designlab.power_lab import handle, measure, scan, GRID, opposite
from designlab.static_power import dissipation
from designlab.thermal import solve as thermal_solve


class ThermalBench(unittest.TestCase):
    def test_analytic_constant_power(self):
        p = DEFAULT | dict(dv=0.0, diq=0.0, dlim=0.0, wire=0.0)
        g = [0.1, 0.05]
        # Start at the exact electrical DC solution so only temperature evolves.
        previous = [
            v / (1 + r * y) for v, r, y in zip(FIXED["target_V"], FIXED["pass_ohm"], g)
        ]
        power = dissipation(
            "ldo",
            dict(vin_V=5, vout_V=previous[0], current_A=g[0] * previous[0], iq_A=0.003),
        )
        old = [45.0, 45.0]
        for i in range(1, 31):
            bus, total, b, q, old, it = advance(
                p, rail_data(p), 5.0, 1.0, g, 1.0, previous, old, False
            )
            self.assertAlmostEqual(q[0], power, places=11)
            self.assertAlmostEqual(
                old[0], 45 + 65 * power * (1 - exp(-i / 13)), places=10
            )
        reference = thermal_solve(
            [[0, power], [30, power]],
            dict(
                Rtheta_JA=65,
                Rtheta_JC=6,
                Ctheta=0.2,
                copper_mm2=100,
                pcb_factor=1,
                limit_C=100,
                source="test",
                conditions="test",
                package="fixture",
            ),
            45,
        )
        self.assertAlmostEqual(old[0], reference["Tj_peak"], places=10)

    def test_kcl_power_energy_and_thermal_update(self):
        r = solve(DEFAULT)
        self.assertEqual(r["status"], "pass")
        self.assertLess(r["residual_W"], 1e-9)
        self.assertLess(abs(r["energy"]["residual_J"]), 1e-9)
        self.assertGreater(r["energy"]["numerical_J"], 0)
        for prev, x in zip(r["rows"], r["rows"][1:]):
            self.assertEqual(len(x), len(r["columns"]))
            self.assertAlmostEqual(x[1] - x[2], x[3] * 0.25, places=9)
            self.assertAlmostEqual(x[10], x[12] + x[18], places=9)
            self.assertAlmostEqual(x[11], x[13] + x[19], places=9)
            self.assertAlmostEqual(
                x[8], x[2] * (x[10] + x[16]) - x[4] * x[10], places=10
            )
            self.assertAlmostEqual(
                x[6],
                45
                + x[8] * 65
                + (prev[6] - 45 - x[8] * 65) * exp(-(x[0] - prev[0]) / 13),
                places=9,
            )

    def test_active_set_bus_and_load_coupling(self):
        a = solve(DEFAULT | dict(vin=3.6, aux=0.01))
        b = solve(DEFAULT | dict(vin=3.6, aux=0.22))
        self.assertLess(b["metrics"][0]["low_V"], a["metrics"][0]["low_V"])
        self.assertTrue(b["metrics"][0]["dropout"])
        self.assertLess(b["residual_W"], 1e-8)

    def test_limits_and_hot_feedback(self):
        a = solve(DEFAULT | dict(load=0.55, ambient=55))
        b = solve(DEFAULT | dict(load=0.55, ambient=55, dv=0, diq=0, dlim=0))
        self.assertIn("U1 欠压", a["reasons"])
        self.assertTrue(a["metrics"][0]["limited"])
        self.assertNotIn("U1 欠压", b["reasons"])
        self.assertGreater(a["rows"][-1][15], 0.2)
        self.assertGreater(a["rows"][-1][16], 0.003)
        self.assertLess(a["rows"][-1][17], 0.65)
        self.assertIn("U2 欠压", solve(DEFAULT | dict(aux=0.32))["reasons"])
        self.assertIn("U2 结温到限", solve(DEFAULT | dict(aux_limit=50))["reasons"])

    def test_steps_and_event_alignment(self):
        for vin, load in [(5, 0.44), (3.4, 0.8), (3.6, 0.45)]:
            p = DEFAULT | dict(vin=vin, load=load)
            run = compare_steps(p)
            self.assertTrue(run["check"]["stable"])
            self.assertLess(run["check"]["delta_V"], 0.005)
            self.assertLess(run["check"]["delta_C"], 0.1)
            self.assertEqual(list(timeline(p, 1)), list(timeline(p, 2))[1::2])
            rows = run["result"]["rows"]
            self.assertEqual(rows[0][4:6], [0.0, 0.0])
            self.assertLess(run["result"]["metrics"][0]["t90_s"], 0.02)
            self.assertIn(p["event"], [x[0] for x in rows])
            self.assertEqual(rows[-1][0], p["duration"])

    def test_incomplete_model_never_grants_pass(self):
        for key in [
            "capacity",
            "aux_capacity",
            "theta",
            "aux_theta",
            "dv",
            "diq",
            "dlim",
            "minimum",
            "limit",
        ]:
            p = DEFAULT.copy()
            del p[key]
            r = solve(p)
            self.assertEqual(r["status"], "unknown")
            self.assertIn(key, str(r["notes"]))
            if "capacity" in key:
                self.assertEqual(r["mode"], "steady")
                self.assertEqual(len(r["rows"]), 1)
                self.assertIsNone(r["rows"][0][0])
            if key == "theta":
                self.assertIsNone(r["metrics"][0]["peak_C"])
                self.assertIsNotNone(r["metrics"][1]["peak_C"])
            if key == "dv":
                self.assertEqual(r["rows"][-1][17], 0.65)

    def test_invalid_parameters_and_double_heating(self):
        for delta in (
            dict(embedded=True),
            dict(wire=-1),
            dict(load=True),
            dict(iq=None),
            dict(vin=float("nan")),
            dict(duration=5000),
            dict(cmd="run"),
        ):
            with self.assertRaises(ValueError):
                validate(DEFAULT | delta)

    def test_partial_trace_is_not_a_verdict(self):
        r = solve(DEFAULT | dict(ambient=85, theta=200, capacity=0.02, load=0.7, vin=6))
        self.assertEqual(r["status"], "error")
        self.assertTrue(r["error"])
        self.assertTrue(0 < r["rows"][-1][0] < 30)
        with patch(
            "designlab.power_lab.compare_steps",
            return_value=dict(result=solve(DEFAULT), check=dict(stable=False)),
        ):
            self.assertEqual(measure(DEFAULT)["result"]["status"], "unknown")

    def test_boundary_is_an_adjacent_pair(self):
        grid = GRID | dict(inputs=[5], temperatures=[55])
        data = scan(DEFAULT, grid)
        g = data["groups"][0]
        self.assertEqual(len(g["edges"]), 1)
        edge = g["edges"][0]
        a, b = [g["points"][edge[k]] for k in ("left", "right")]
        self.assertTrue(opposite(a, b))
        self.assertLessEqual(edge["width_A"], 0.005)
        self.assertEqual(a["status"], "pass")
        self.assertIn("U1 结温到限", b["reasons"])
        self.assertLess(a["metrics"][0]["peak_C"], 100)
        self.assertGreaterEqual(b["metrics"][0]["peak_C"], 100)

    def test_unknowns_and_budget(self):
        grid = GRID | dict(inputs=[5], temperatures=[55], intervals=2)
        d = scan(DEFAULT | dict(dv=None), grid)
        self.assertEqual(d["groups"][0]["edges"], [])
        self.assertEqual(d["unresolved"], 3)
        for bad in [
            dict(intervals=20),
            dict(inputs=[]),
            dict(start=0.85),
            dict(temperatures=[None]),
        ]:
            with self.assertRaises(ValueError):
                scan(DEFAULT, grid | bad)

    def test_project_replay_and_wrong_trace(self):
        r = handle("run", dict(params=DEFAULT))
        self.assertEqual(handle("replay", deepcopy(r)), r)
        r["result"]["rows"][2][5] += 0.001
        with self.assertRaises(ValueError):
            handle("replay", r)
