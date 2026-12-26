"""Stage C. Two parallel LDOs with a common resistive feed and individual thermal RCs."""

from math import ceil, expm1
from .scenario_timeline import number

VERSION = "parallel-ldo/1"
# V, A, ohm, F, K/W, J/K. Temperature coefficients referenced to 25 °C.
DEFAULT = dict(
    vin=5.0,
    ambient=45.0,
    wire=0.25,
    idle=0.04,
    load=0.44,
    aux=0.09,
    theta=65.0,
    capacity=0.20,
    limit=100.0,
    minimum=3.135,
    aux_min=1.71,
    dropout=0.20,
    iq=0.003,
    imax=0.65,
    dv=0.0016,
    diq=0.004,
    dlim=0.003,
    aux_theta=55.0,
    aux_capacity=0.28,
    aux_limit=100.0,
    duration=30.0,
    step=0.2,
    event=2.0,
    rise=0.01,
    embedded=False,
)
BOUNDS = dict(
    vin=(2.5, 6),
    ambient=(-20, 85),
    wire=(0, 2),
    idle=(0.001, 0.9),
    load=(0.001, 0.9),
    aux=(0.001, 0.35),
    theta=(5, 200),
    capacity=(0.02, 5),
    limit=(30, 150),
    minimum=(0.1, 3.3),
    aux_min=(0.1, 1.8),
    dropout=(0.1, 0.6),
    iq=(0, 0.02),
    imax=(0.1, 1),
    dv=(0, 0.002),
    diq=(0, 0.01),
    dlim=(0, 0.004),
    aux_theta=(5, 200),
    aux_capacity=(0.02, 5),
    aux_limit=(30, 150),
    duration=(5, 90),
    step=(0.1, 0.5),
    event=(0.1, 4),
    rise=(0.001, 0.03),
)
OPTIONAL = {
    "theta",
    "capacity",
    "aux_theta",
    "aux_capacity",
    "dv",
    "diq",
    "dlim",
    "limit",
    "minimum",
    "aux_limit",
    "aux_min",
}
COLUMNS = [
    "time_s",
    "source_V",
    "bus_V",
    "source_A",
    "U1_V",
    "U2_V",
    "U1_Tj_C",
    "U2_Tj_C",
    "U1_W",
    "U2_W",
    "U1_A",
    "U2_A",
    "U1_load_A",
    "U2_load_A",
    "feed_W",
    "U1_drop_V",
    "U1_iq_A",
    "U1_limit_A",
    "U1_cap_A",
    "U2_cap_A",
    "residual_W",
    "U1_mode",
    "U2_mode",
]
# A fixed, explicit fixture. No part-specific claims or implied PCB cooling.
FIXED = dict(
    target_V=[3.3, 1.8],
    pass_ohm=[0.12, 0.18],
    output_F=[47e-6, 22e-6],
    aux_drop_V=0.16,
    aux_iq_A=0.001,
    aux_imax_A=0.25,
    aux_coeff=[0.001, 0.003, 0.002],
    valid_C=[-20, 175],
    score_from_s=0.05,
)


def validate(raw):
    if not isinstance(raw, dict) or set(raw) - DEFAULT.keys():
        raise ValueError("实验字段无效")
    if raw.get("embedded") is not False:
        raise ValueError("须确认模型不含自热，禁止重复叠加热网络")
    p = {"embedded": False}
    for name, bounds in BOUNDS.items():
        x = raw.get(name)
        p[name] = None if x is None and name in OPTIONAL else number(x, name, *bounds)
    return p


def properties(p):
    missing = [key for key in OPTIONAL if p[key] is None]
    missing.sort()
    mode = "transient"
    notes = []
    if any(p[key] is None for key in ("capacity", "aux_capacity")):
        mode = "steady"
        notes.append("缺热容，仅计算负载切换后的稳态，不判断上电和瞬时峰值。")
    for name in ("theta", "aux_theta"):
        if p[name] is None:
            notes.append(
                ("U1" if name == "theta" else "U2")
                + " 缺热阻，结温未知，电气按 25 °C 参数估算。"
            )
    if any(p[k] is None for k in ("dv", "diq", "dlim")):
        notes.append("U1 缺温度特性，固定 25 °C 电气参数，只做单向温升估算。")
    if missing:
        notes.append("待补参数或判据 · " + ", ".join(missing))
    return mode, notes


def rail_data(p):
    return [
        (
            p["dropout"],
            p["iq"],
            p["imax"],
            (p["dv"], p["diq"], p["dlim"]),
            p["theta"],
            p["capacity"],
        ),
        (
            FIXED["aux_drop_V"],
            FIXED["aux_iq_A"],
            FIXED["aux_imax_A"],
            FIXED["aux_coeff"],
            p["aux_theta"],
            p["aux_capacity"],
        ),
    ]


def electrical(source, ramp, wire, rails, tj, conductance, yc, previous):
    """Solve capacitor companion circuits and monotonically increasing feed KCL."""
    terms = []
    iq_sum = 0.0
    for i, (drop, iq, imax, k, theta, _) in enumerate(rails):
        delta = tj[i] - 25 if theta is not None and None not in k else 0.0
        if delta:
            drop += delta * k[0]
            iq *= 1 + delta * k[1]
            imax *= 1 - delta * k[2]
        iq *= ramp
        iq_sum += iq
        z = 1 / (yc[i] + conductance[i])
        base = previous[i] * yc[i] * z
        slope = 1 / (FIXED["pass_ohm"][i] + z)
        target = ramp * FIXED["target_V"][i]
        terms.append((drop, iq, imax, base, z, slope, target))

    lo, hi = 0.0, source
    bus = source
    for attempt in range(56):
        total = iq_sum
        derivative = 1.0
        branch = []
        for drop, iq, imax, base, z, slope, target in terms:
            head = bus - drop
            requested = (min(target, head) - base) * slope
            current = max(0.0, min(imax, requested))
            total += current
            if 0 < requested < imax and head < target:
                derivative += wire * slope
            mode = (
                "截止"
                if requested <= 0
                else "限流"
                if requested >= imax
                else "掉压"
                if head < target
                else "稳压"
            )
            branch.append((base + z * current, current, iq, drop, imax, mode))
        residual = bus + wire * total - source
        if abs(residual) < 1e-11:
            return bus, total, branch
        if residual > 0:
            hi = bus
        else:
            lo = bus
        nxt = bus - residual / derivative
        bus = nxt if attempt < 6 and lo < nxt < hi else (lo + hi) / 2
    raise ArithmeticError("公共输入节点电流未收敛")


def timeline(p, refine):
    """Land exactly on ramp end and load edge. Resolve both short transients."""
    t = 0.0
    for stop, dt in [
        (p["rise"], p["rise"] / 160),
        (p["rise"] + 0.002, 0.00005),
        (0.05, 0.002),
        (p["event"], p["step"]),
        (p["event"] + 0.002, None),
        (p["duration"], p["step"]),
    ]:
        if dt is None:
            # Split the same geometric intervals for the half-step check.
            h = 0.5e-6
            while t < stop:
                end = min(stop, t + h)
                for j in range(1, refine):
                    yield t + (end - t) * j / refine
                yield end
                t = end
                h *= 1.035
            continue
        n = max(1, ceil((stop - t) / dt)) * refine
        for j in range(1, n + 1):
            yield stop if j == n else t + (stop - t) * j / n
        t = stop


def advance(p, rails, source, ramp, g, dt, previous, old, steady):
    # Backward Euler for output capacitors. Exact thermal update for held end power.
    yc = [0.0, 0.0] if steady else [c / dt for c in FIXED["output_F"]]
    gains = [
        0 if not r else 1.0 if steady else -expm1(-dt / (r * c)) for *_, r, c in rails
    ]
    tj = old[:]
    last = None
    for it in range(1, 81):
        bus, total, b = electrical(source, ramp, p["wire"], rails, tj, g, yc, previous)
        power = [(bus - v) * a + bus * iq for v, a, iq, *_ in b]
        target = [
            old[i] + gains[i] * (p["ambient"] - old[i] + (rails[i][4] or 0) * power[i])
            for i in (0, 1)
        ]
        electric = (bus, total, b[0][0], b[1][0], b[0][1], b[1][1])
        if (
            last
            and max(abs(x - y) for x, y in zip(last, electric)) < 1e-9
            and max(abs(x - y) for x, y in zip(tj, target)) < 1e-7
        ):
            if any(t > FIXED["valid_C"][1] for t in target):
                raise ArithmeticError("结温超出合成模型范围（175 °C）")
            return bus, total, b, power, target, it
        last = electric
        weight = 0.5 if steady or it > 5 else 1.0
        tj = [a + weight * (z - a) for a, z in zip(tj, target)]
        if max(tj) > 500:
            break
    raise ArithmeticError("电热迭代未收敛，检查热阻、负载与步长")


def solve(raw, refine=1):
    p = validate(raw)
    mode, notes = properties(p)
    steady = mode == "steady"
    rails = rail_data(p)
    tj = [p["ambient"]] * 2
    volts = [0.0, 0.0]
    t0 = 0.0
    rows = []
    e_in = e_wire = e_load = e_chip = e_num = 0.0
    worst = 0.0
    iterations = 0
    if not steady:
        rows.append(
            [0.0] * 6
            + [p["ambient"] if r[4] else None for r in rails]
            + [0.0] * 7
            + [None, 0.0, None, 0.0, 0.0, 0.0, "截止", "截止"]
        )
    error = None
    for t in [None] if steady else timeline(p, refine):
        dt = 0 if steady else t - t0
        ramp = 1 if steady else min(t / p["rise"], 1.0)
        source = p["vin"] * ramp
        current = p["load"] if steady or t > p["event"] else p["idle"]
        g = [current / 3.3, p["aux"] / 1.8]
        try:
            bus, total, b, power, tj, it = advance(
                p, rails, source, ramp, g, dt, volts, tj, steady
            )
        except ArithmeticError as exc:
            error = str(exc)
            break
        iterations = max(it, iterations)
        v = [x[0] for x in b]
        load = [x * y for x, y in zip(v, g)]
        cap = (
            [0.0, 0.0]
            if steady
            else [(x - y) * c / dt for x, y, c in zip(v, volts, FIXED["output_F"])]
        )
        feed = p["wire"] * total**2
        loads = sum(x * y for x, y in zip(v, load))
        balance = (
            source * total
            - feed
            - sum(power)
            - loads
            - sum(x * y for x, y in zip(v, cap))
        )
        worst = max(worst, abs(balance))
        e_in += source * total * dt
        e_wire += feed * dt
        e_load += loads * dt
        e_chip += sum(power) * dt
        e_num += sum(
            0.5 * c * (x - y) ** 2 for c, x, y in zip(FIXED["output_F"], v, volts)
        )
        rows.append(
            [
                t,
                source,
                bus,
                total,
                *v,
                *[tj[i] if rails[i][4] else None for i in (0, 1)],
                *power,
                b[0][1],
                b[1][1],
                *load,
                feed,
                b[0][3],
                b[0][2],
                b[0][4],
                *cap,
                balance,
                b[0][5],
                b[1][5],
            ]
        )
        volts = v
        t0 = t
    stored = sum(0.5 * c * x * x for c, x in zip(FIXED["output_F"], volts))
    energy = (
        None
        if steady
        else dict(
            input_J=e_in,
            wire_J=e_wire,
            load_J=e_load,
            chip_J=e_chip,
            cap_J=stored,
            numerical_J=e_num,
            residual_J=e_in - e_wire - e_load - e_chip - stored - e_num,
        )
    )
    valid = rows if steady else [x for x in rows if x[0] >= FIXED["score_from_s"]]
    reasons = []
    metrics = []
    for i, (low, high) in enumerate(
        [(p["minimum"], p["limit"]), (p["aux_min"], p["aux_limit"])]
    ):
        vmin = min(valid, key=lambda x: x[4 + i]) if valid else None
        peak = max(rows, key=lambda x: x[6 + i]) if rows and rails[i][4] else None
        rise = next(
            (x[0] for x in rows if x[4 + i] >= 0.9 * FIXED["target_V"][i]), None
        )
        vm = vmin[4 + i] - low if vmin and low is not None else None
        tm = high - peak[6 + i] if peak and high is not None else None
        if vm is not None and vm < 0:
            reasons.append(f"U{i + 1} 欠压")
        if tm is not None and tm <= 0:
            reasons.append(f"U{i + 1} 结温到限")
        metrics.append(
            dict(
                low_V=vmin[4 + i] if vmin else None,
                low_s=vmin[0] if vmin else None,
                peak_C=peak[6 + i] if peak else None,
                peak_s=peak[0] if peak else None,
                t90_s=rise,
                margin_V=vm,
                margin_C=tm,
                dropout=any(x[21 + i] == "掉压" for x in valid),
                limited=any(x[21 + i] == "限流" for x in valid),
            )
        )
    if worst > 1e-7:
        error = "功率平衡误差超过 100 nW"
    status = "error" if error else "unknown" if notes else "fail" if reasons else "pass"
    return dict(
        status=status,
        mode=mode,
        notes=notes,
        reasons=reasons,
        error=error,
        metrics=metrics,
        iterations=iterations,
        residual_W=worst if iterations else None,
        energy=energy,
        columns=COLUMNS,
        rows=rows,
    )


def compare_steps(p):
    coarse = solve(p)
    if coarse["mode"] == "steady" or coarse["status"] == "error":
        return dict(result=coarse, check=None)
    fine = solve(p, 2)
    # Each coarse interval is split in two, including the electrical substeps.
    if fine["status"] == "error":
        return dict(result=coarse, check=dict(stable=False, error=fine["error"]))

    def diff(indices):
        return max(
            (
                abs(a[i] - b[i])
                for a, b in zip(coarse["rows"], fine["rows"][::2], strict=True)
                for i in indices
                if a[i] is not None
            ),
            default=None,
        )

    dv = diff((4, 5))
    dt = diff((6, 7))
    stable = (
        coarse["status"] == fine["status"]
        and coarse["reasons"] == fine["reasons"]
        and dv <= 0.005
        and dt is not None
        and dt <= 0.1
    )
    return dict(
        result=coarse,
        check=dict(
            stable=stable,
            delta_V=dv,
            delta_C=dt,
            fine_status=fine["status"],
            fine_samples=len(fine["rows"]),
        ),
    )
