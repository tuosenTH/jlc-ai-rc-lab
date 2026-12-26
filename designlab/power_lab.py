"""Local electrothermal bench, sample-grid search and deterministic project replay."""

import json
from .electrothermal import DEFAULT, FIXED, VERSION, BOUNDS, validate, compare_steps
from .inventory import digest
from .scenario_timeline import number

GRID = dict(
    inputs=[3.6, 4.2, 5.0], temperatures=[25.0, 55.0], start=0.1, stop=0.8, intervals=7
)
TOL = 0.005
MAX_POINTS = 150


def measure(raw):
    p = validate(raw)
    run = compare_steps(p)
    check = run["check"]
    result = run["result"]
    if check and not check["stable"] and result["status"] != "error":
        result["status"] = "unknown"
        result["notes"].append("半步长复核未通过，不能据此确定边界。")
    return dict(params=p, version=VERSION, model=FIXED, **run)


def grid_spec(raw):
    if not isinstance(raw, dict) or set(raw) != set(GRID):
        raise ValueError("扫描字段不完整")
    out = {}
    for key, param in [("inputs", "vin"), ("temperatures", "ambient")]:
        vals = raw[key]
        if not isinstance(vals, list) or not 1 <= len(vals) <= 4:
            raise ValueError("输入电压与环境温度各填 1 至 4 个值")
        out[key] = sorted(set(number(x, param, *BOUNDS[param]) for x in vals))
    for k in ("start", "stop"):
        out[k] = number(raw[k], k, *BOUNDS["load"])
    n = raw["intervals"]
    if type(n) is not int or not 1 <= n <= 16 or out["stop"] <= out["start"]:
        raise ValueError("负载需从小到大，分 1 至 16 段")
    if (n + 1) * len(out["inputs"]) * len(out["temperatures"]) > 96:
        raise ValueError("初始网格最多 96 点，请减少分段或工况")
    return dict(**out, intervals=n)


def opposite(a, b):
    return {a["status"], b["status"]} == {"pass", "fail"}


def scan(raw, spec):
    p = validate(raw)
    s = grid_spec(spec)
    groups = []
    count = 0

    def point(v, t, x):
        nonlocal count
        count += 1
        run = measure(dict(p, vin=v, ambient=t, load=x))
        r = run["result"]
        return dict(
            load=x,
            status=r["status"],
            metrics=r["metrics"],
            reasons=r["reasons"],
            notes=r["notes"],
            error=r["error"],
            check=run["check"],
            residual_W=r["residual_W"],
            trace_sha256=digest(r["rows"]),
        )

    n = s["intervals"]
    loads = [s["start"] + (s["stop"] - s["start"]) * j / n for j in range(n)] + [
        s["stop"]
    ]
    for v in s["inputs"]:
        for t in s["temperatures"]:
            groups.append(
                dict(vin=v, ambient=t, points=[point(v, t, x) for x in loads])
            )
    # Breadth first so all observed transitions get a chance before the budget runs out.
    for _ in range(9):
        added = False
        for group in groups:
            pts = group["points"]
            extra = []
            for a, b in zip(pts, pts[1:]):
                if (
                    count < MAX_POINTS
                    and opposite(a, b)
                    and b["load"] - a["load"] > TOL + 1e-12
                ):
                    extra.append(
                        point(
                            group["vin"], group["ambient"], (a["load"] + b["load"]) / 2
                        )
                    )
                    added = True
            pts.extend(extra)
            pts.sort(key=lambda x: x["load"])
        if not added:
            break
    for g in groups:
        pts = g["points"]
        g["edges"] = [
            dict(left=i, right=i + 1, width_A=b["load"] - a["load"])
            for i, (a, b) in enumerate(zip(pts, pts[1:]))
            if opposite(a, b)
        ]
    return dict(
        spec=s,
        groups=groups,
        count=count,
        budget=MAX_POINTS,
        tolerance_A=TOL,
        unresolved=sum(
            x["status"] in ("unknown", "error") for g in groups for x in g["points"]
        ),
    )


def normalize(value):
    """Browsers serialize integral JSON floats as integers."""
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if type(value) in (float, int):
        return float(value) if value else 0.0
    return value


def handle(action, data):
    if action == "default":
        return dict(params=DEFAULT, grid=GRID, bounds=BOUNDS, version=VERSION)
    if not isinstance(data, dict):
        raise ValueError("需要实验对象")
    if action == "run":
        return measure(data.get("params"))
    if action == "scan":
        return scan(data.get("params"), data.get("grid"))
    if action == "replay":
        if data.get("version") != VERSION:
            raise ValueError("实验版本不匹配")
        result = measure(data.get("params"))
        if data.get("scan") is not None:
            result["scan"] = scan(result["params"], data["scan"]["spec"])
        if data != result or digest(normalize(data)) != digest(normalize(result)):
            raise ValueError("数据或求解结果不同，未替换当前实验")
        return result
    raise ValueError("未知实验操作")


if __name__ == "__main__":
    import sys
    from pathlib import Path

    r = handle("replay", json.loads(Path(sys.argv[1]).read_text("utf-8-sig")))
    print(
        VERSION,
        r["result"]["status"],
        len(r["result"]["rows"]),
        "rows",
        r.get("scan", {}).get("count", 0),
        "scan points",
        digest(r),
    )
