"""Experimental DC finite-volume extraction from one *actual* rectilinear copper fill.

Input is explicit geometry and finite-length edge contacts, not a KiCad zone outline.
This module is deliberately not used as a fallback for unparsed PCB geometry.
Coordinates in mm, copper thickness in um, resistivity in ohm m at test temperature.
Requires NumPy and SciPy only on invoking the solver.
"""
from __future__ import annotations
from collections import deque
from itertools import combinations
import math


class PlaneGeometryError(ValueError):
    """Input unsupported, ambiguous, disconnected, or solution not qualified."""


def _bad(msg):
    raise PlaneGeometryError(msg)


def _pos(v, label):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        _bad(label + " must be a finite positive number")
    return float(v)


def _pairs(r):
    return list(zip(r, r[1:] + r[:1]))


def _hit(s, t):
    # For two axis-parallel segments, intersect iff both bounding intervals overlap.
    def ext(seg, d):
        a, b = seg
        return min(a[d], b[d]), max(a[d], b[d])
    return all(max(ext(s, d)[0], ext(t, d)[0]) <= min(ext(s, d)[1], ext(t, d)[1])
               for d in (0, 1))


def _axis(s):
    a, b = s
    return (a[0] == b[0]) != (a[1] == b[1])


def _inside(pt, ring):
    # Ray in positive x; intended for cell centers or tested non-touching rings.
    x, y = pt
    return sum(1 for (a, b) in _pairs(ring) if a[0] == b[0] and a[0] > x
               and min(a[1], b[1]) <= y < max(a[1], b[1])) % 2 == 1


def _read_geometry(doc, pitch, *, multiport=False):
    def snap(p):
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            _bad("invalid XY coordinate")
        out = []
        for v in p:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                _bad("non-numeric XY coordinate")
            val = v / pitch
            if not math.isfinite(val) or abs(val) > 1e8 or abs(val-round(val)) > 1e-7:
                _bad("all coordinates must lie on the requested coarsest grid; no silent snapping")
            out.append(int(round(val)))
        return tuple(out)
    def ring(raw):
        if not isinstance(raw, (tuple, list)) or not 4 <= len(raw) <= 257:
            _bad("expected 4..256 explicit rectilinear vertices")
        r = [snap(p) for p in raw]
        if r[0] == r[-1]:
            r.pop()
        if len(set(r)) != len(r) or not 4 <= len(r) <= 256:
            _bad("repeated vertex, multiple contours, or invalid ring")
        segs = _pairs(r)
        if not all(_axis(s) for s in segs):
            _bad("only nonzero orthogonal straight edges supported")
        for i, s in enumerate(segs):
            old, p, nxt = r[i-1], r[i], r[(i+1) % len(r)]
            # Require simple corners; eliminates fold-backs and ambiguous redundant points.
            if (old[0] == p[0] == nxt[0]) or (old[1] == p[1] == nxt[1]):
                _bad("remove collinear or reversing ring vertices")
            for j in range(i + 1, len(segs)):
                if j != i+1 and (i, j) != (0, len(segs)-1) and _hit(s, segs[j]):
                    _bad("self-intersecting or pinched ring")
        return r
    if not doc.get("outer_mm") or "holes_mm" not in doc:
        _bad("explicit filled outer ring and holes list required")
    rawholes = doc["holes_mm"]
    if not isinstance(rawholes, list) or len(rawholes) > 32:
        _bad("invalid or excessive holes")
    outer = ring(doc["outer_mm"])
    holes = [ring(r) for r in rawholes]
    if sum(map(len, [outer]+holes)) > 512:
        _bad("model exceeds bounded geometry size")
    for a, b in combinations([outer]+holes, 2):
        if any(_hit(s, t) for s in _pairs(a) for t in _pairs(b)):
            _bad("contours touch or intersect; disconnected/pinched copper not supported")
    for i, h in enumerate(holes):
        if not _inside(h[0], outer) or any(_inside(h[0], h2) for j, h2 in enumerate(holes) if i != j):
            _bad("hole outside fill, nested ring/island, or ambiguous topology")
    ports = doc.get("contacts")
    if not isinstance(ports, list) or not 2 <= len(ports) <= (8 if multiport else 2):
        _bad("expected 2..8 (two in scalar mode) explicitly specified edge contacts")
    out = []
    for port in ports:
        if not isinstance(port, dict) or set(port) != {"name", "edge_mm"}:
            _bad("contact requires name and edge_mm only")
        edge = port["edge_mm"]
        if not isinstance(edge, list) or len(edge) != 2:
            _bad("contact must be a finite segment")
        seg = tuple(snap(p) for p in edge)
        name = port["name"]
        if not isinstance(name, str) or not name.strip() or not _axis(seg):
            _bad("invalid contact name or zero/nonrectilinear contact")
        out.append((name, seg))
    for a,b in combinations(out, 2):
        if a[0] == b[0] or _hit(a[1],b[1]):
            _bad("contacts must be distinct with disjoint edges/endpoints")
    return outer, holes, out


def _mesh(outer, holes, ports, factor, gs, keep, pitch, multiport=False):
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import spsolve
    def scale(r):
        return [(x*factor, y*factor) for x, y in r]
    outer, holes = scale(outer), [scale(r) for r in holes]
    x0, x1 = min(x for x,y in outer), max(x for x,y in outer)
    y0, y1 = min(y for x,y in outer), max(y for x,y in outer)
    if (x1-x0)*(y1-y0) > 65000:
        _bad("bounding grid exceeds 65,000 cells per level")
    # Exact on these rectilinear cells: sort intersections on a row and fill alternating strips.
    vertical = [(a[0],min(a[1],b[1]),max(a[1],b[1]))
                for r in [outer]+holes for a,b in _pairs(r) if a[0] == b[0]]
    indices = {}
    for y in range(y0,y1):
        cuts = sorted(x for x,lo,hi in vertical if lo <= y < hi)
        if len(cuts) % 2:
            _bad("invalid fill scan")
        for a,b in zip(cuts[::2],cuts[1::2]):
            for x in range(a,b):
                indices[x,y] = len(indices)
    if not indices:
        _bad("empty fill")
    offsets = [(1,0),(-1,0),(0,1),(0,-1)]
    start = next(iter(indices))
    seen = {start}
    q = deque([start])
    while q:
        x,y = q.popleft()
        for dx,dy in offsets:
            p = x+dx,y+dy
            if p in indices and p not in seen:
                seen.add(p)
                q.append(p)
    if len(seen) != len(indices):
        _bad("isolated copper island(s)")
    del seen
    n = len(indices)
    rr,cc,ww = [],[],[]
    diag = np.zeros(n)
    # Assemble dimensionless conductances: a square of copper has G = t/rho.
    # Adjacent equipotential contact to cell center uses a half-square (G = 2t/rho).
    for (x,y), i in indices.items():
        for dx,dy in offsets:
            j = indices.get((x+dx,y+dy))
            if j is not None:
                rr.append(i); cc.append(j); ww.append(-1.0); diag[i] += 1
    term_cells = []
    rhs = np.zeros(n)
    for k, (_, seg) in enumerate(ports):
        (ax,ay),(bx,by) = scale(seg)
        if not(x0 <= ax <= x1 and x0 <= bx <= x1 and y0 <= ay <= y1 and y0 <= by <= y1):
            _bad("contact outside coupon envelope")
        if ax == bx:
            pairs = [((ax-1,y),(ax,y)) for y in range(min(ay,by), max(ay,by))]
        else:
            pairs = [((x,ay-1),(x,ay)) for x in range(min(ax,bx), max(ax,bx))]
        cells = []
        for pair in pairs:
            found = [indices[p] for p in pair if p in indices]
            if len(found) != 1:
                _bad("each contact face must be an actual exterior/void boundary, not inside or off copper")
            i = found[0]
            diag[i] += 2
            if k == 0:
                rhs[i] += 2
            cells.append(i)
        term_cells.append(cells)
    rr.extend(range(n)); cc.extend(range(n)); ww.extend(diag.tolist())
    matrix = coo_matrix((ww, (rr,cc)), shape=(n,n)).tocsr()
    if multiport:
        # Schur complement: Y = Gs [ D - B^T K^-1 B ]. Each RHS excites ONE
        # contact to 1 V while the others are grounded. All copper couples jointly.
        m = len(ports)
        B = np.zeros((n,m))
        D = np.zeros(m)
        for k, cells in enumerate(term_cells):
            for i in cells:
                B[i,k] += 2
            D[k] = 2*len(cells)
        basis = spsolve(matrix.tocsc(), B)
        Y = gs*(np.diag(D) - B.T@basis)
        ref = float(np.linalg.norm(Y, ord=np.inf))
        eps = 1e-8
        if not np.isfinite(Y).all() or not np.isfinite(basis).all() or ref <= 0:
            _bad("non-finite or zero multiport admittance")
        kcl = float(max(abs(Y.sum(axis=0)).max(), abs(Y.sum(axis=1)).max())/ref)
        symmetry = float(np.linalg.norm(Y-Y.T, ord=np.inf)/ref)
        residual = float(np.abs(matrix@basis-B).max())
        eiglo = float(np.linalg.eigvalsh((Y+Y.T)/2).min())
        if (kcl > eps or symmetry > eps or residual > eps or eiglo < -eps*ref or
                float(np.max(Y-np.diag(np.diag(Y)))) > eps*ref or
                np.min(basis) < -eps or np.max(basis) > 1+eps):
            _bad("multiport KCL/reciprocity/passivity or field/residual check failed")
        return dict(pitch_mm=pitch/factor, copper_cells=n, filled_area_mm2=n*(pitch/factor)**2,
                    admittance_S=Y.tolist(), relative_kcl_error=kcl,
                    relative_reciprocity_error=symmetry, max_normalized_cell_residual=residual)
    voltage = spsolve(matrix, rhs)
    if not np.isfinite(voltage).all() or voltage.min() < -1e-9 or voltage.max() > 1+1e-9:
        _bad("nonphysical or non-finite DC solve")
    current_in = 2*gs*sum(1-voltage[i] for i in term_cells[0])
    current_out = 2*gs*sum(voltage[i] for i in term_cells[1])
    if min(current_in, current_out) <= 0:
        _bad("zero terminal current")
    imbalance = abs(current_in-current_out) / max(current_in,current_out)
    residual = float(np.abs(matrix@voltage-rhs).max())
    if imbalance > 1e-8 or residual > 1e-8:
        _bad("current conservation or linear solution residual failed")
    result = dict(pitch_mm=pitch/factor, copper_cells=n, filled_area_mm2=n*(pitch/factor)**2,
                  resistance_ohm=float(1/current_in), terminal_currents_A_at_1V=[float(current_in),float(-current_out)],
                  relative_kcl_error=float(imbalance), max_normalized_cell_residual=residual)
    if keep:
        result["cell_field"] = [dict(center_mm=[(x+0.5)*pitch/factor,(y+0.5)*pitch/factor], V_at_1V=float(voltage[i]))
                                for (x,y),i in indices.items()]
    return result


def solve_sheet(spec, *, include_field=False):
    """Extract two-terminal R and optional normalized voltage field at 1 V, finest level.

    Three nested meshes (h, h/2, h/4) are required to have two successive
    relative changes below the requested tolerance; this is an empirical check,
    NOT an error bound or a validation against a physical board.
    """
    return _extract(spec, include_field=include_field, multiport=False)


def solve_multiport(spec):
    """Extract 2..8-port symmetric nodal DC Y [S] for one explicit filled sheet.
    I = Y @ V with currents into the copper. One potential reference must be
    provided by the enclosing circuit. No inferred KiCad terminal bindings.
    """
    return _extract(spec, include_field=False, multiport=True)


def _extract(spec, *, include_field, multiport):
    if not isinstance(spec, dict):
        _bad("expected explicit single-polygon sheet specification")
    required = {"geometry_kind", "thermal_geometry", "layer", "net", "outer_mm", "holes_mm", "contacts",
                "copper_thickness_um", "resistivity_ohm_m", "pitch_mm", "relative_tolerance"}
    if set(spec) != required:
        _bad("unsupported/missing sheet fields (no silently ignored zones, vias, islands, or pad contacts): " +
             ", ".join(sorted(set(spec) ^ required)))
    if spec["geometry_kind"] != "actual_filled_copper" or spec["thermal_geometry"] not in {
        "none_confirmed", "all_cutouts_and_spokes_explicit"}:
        _bad("actual post-clearance fill and known thermal geometry required; zone settings/outline not accepted")
    for key in ("net", "layer"):
        if not isinstance(spec[key], str) or not spec[key].strip():
            _bad("one explicit layer and one net required")
    pitch = _pos(spec["pitch_mm"],"pitch_mm")
    thickness = _pos(spec["copper_thickness_um"], "copper_thickness_um")
    rho = _pos(spec["resistivity_ohm_m"], "resistivity_ohm_m")
    tolerance = _pos(spec["relative_tolerance"], "relative_tolerance")
    if tolerance > 0.05:
        _bad("tolerance must be at most 5%")
    gs = thickness*1e-6/rho
    if not math.isfinite(gs) or not 0 < gs < 1e15:
        _bad("invalid sheet conductance")
    outer, holes, contacts = _read_geometry(spec, pitch, multiport=multiport)
    meshes = [_mesh(outer, holes, contacts, f, gs, include_field and f==4, pitch, multiport) for f in (1,2,4)]
    if multiport:
        import numpy as np
        Ys = [np.asarray(level["admittance_S"]) for level in meshes]
        changes = [float(np.linalg.norm(a-b, ord=np.inf)/np.linalg.norm(b, ord=np.inf)) for a,b in zip(Ys,Ys[1:])]
        if max(changes) > tolerance:
            _bad("multiport matrix mesh refinement did not meet tolerance: " + repr(changes))
        return dict(status="experimental_explicit_multiport_sheet_DC", net=spec["net"], layer=spec["layer"],
                    contacts=[n for n,e in contacts], admittance_S=meshes[-1]["admittance_S"],
                    equation="I_into_sheet = Y @ V_contacts", relative_mesh_changes_inf_norm=changes, levels=meshes,
                    scope="Explicit, uniform single-layer fill only; no auto-binding of real pads, traces, vias or zones.")
    changes = [abs(coarse["resistance_ohm"]/fine["resistance_ohm"]-1) for coarse,fine in zip(meshes,meshes[1:])]
    if max(changes) > tolerance:
        _bad("mesh refinement did not meet tolerance (changes = " + repr(changes) + "); specify a finer base grid")
    return dict(status="experimental_explicit_single_sheet_DC", net=spec["net"], layer=spec["layer"],
                contacts=[n for n,e in contacts], sheet_resistance_ohm=1/gs,
                resistance_ohm=meshes[-1]["resistance_ohm"], relative_mesh_changes=changes, levels=meshes,
                scope="One uniform resistive copper layer only; all uncontacted boundaries insulating. No automatic PCB zone, pad, via, or thermal extraction; no AC/EM or temperature solve.")


if __name__ == "__main__":
    import argparse
    import json
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input_json")
    ap.add_argument("--field", action="store_true", help="include finest cell-center voltages for unit excitation")
    ap.add_argument("--multiport", action="store_true", help="extract a joint 2..8-terminal nodal admittance matrix")
    args = ap.parse_args()
    if args.multiport and args.field:
        ap.error("--field is only for the two-terminal unit-excitation mode")
    with open(args.input_json, encoding="utf-8-sig") as f:
        spec = json.load(f)
    try:
        print(json.dumps(solve_multiport(spec) if args.multiport else solve_sheet(spec,include_field=args.field), indent=2, allow_nan=False))
    except PlaneGeometryError as exc:
        ap.exit(2, str(exc) + "\n")

