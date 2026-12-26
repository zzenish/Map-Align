"""Bounded, bidirectional sequence matching for surveyed corridors.

All distances are in metres in the GalliMaps working CRS. The ideas of matching
in both directions and fitting between anchors come from the user-supplied
fix_alignment.py. This implementation uses PyQGIS and NumPy only.
"""

import math
import numpy as np
from qgis.core import QgsRectangle
from . import survey as s


def observations(c, xy, radius=35.0):
    """Exact perpendicular projections. Keep separate minima along switchbacks."""
    idx = c.idx
    for x, y in xy:
        ids = idx.idx.intersects(
            QgsRectangle(x - radius, y - radius, x + radius, y + radius)
        )
        if not ids:
            yield None
            continue
        ids = np.asarray(ids, dtype=int)
        delta = idx.delta[ids]
        off = np.array([x, y]) - idx.origin[ids]
        u = (np.sum(off * delta, axis=1) / idx.len2[ids]).clip(0, 1)
        error = np.linalg.norm(off - u[:, None] * delta, axis=1)
        m = idx.start[ids] + u * idx.length[ids]
        keep = []
        for j in np.lexsort((m, error)):
            if error[j] > radius or len(keep) >= 8:
                break
            if all(abs(m[j] - m[q]) > 10 for q in keep):
                keep.append(j)
        yield (m[keep], error[keep]) if keep else None


def decode(states, step, sign):
    """Viterbi minimum negative log score with a hard no-teleport constraint."""
    costs = 0.5 * (states[0][1] / 5.0) ** 2
    back = []
    for i in range(1, len(states)):
        delta = sign * (states[i][0][:, None] - states[i - 1][0][None, :])
        loss = np.abs(delta - step) / 3 + 4 * np.maximum(-delta, 0)
        loss[(delta < -1.0) | (delta > 2.5 * step + 1)] = np.inf
        table = costs[None, :] + loss
        back.append(table.argmin(axis=1))
        costs = table.min(axis=1) + 0.5 * (states[i][1] / 5.0) ** 2
        if not np.isfinite(costs).any():
            return None
    j = int(costs.argmin())
    cost = float(costs[j])
    path = [j]
    for b in reversed(back):
        j = int(b[j])
        path.append(j)
    return cost, np.array([r[0][j] for r, j in zip(states, reversed(path))])


def matched(c, xy, step):
    """Break at missing observations. A failed transition only holds its neighbourhood."""
    states = list(observations(c, xy))
    z = np.full(len(xy), np.nan)
    blocked = np.ones(len(xy), bool)

    def solve(i, j):
        if j - i < 9:
            return
        tries = [
            v for sign in (1, -1) if (v := decode(states[i:j], step, sign)) is not None
        ]
        if not tries:
            mid = (i + j) // 2
            solve(i, mid - 1)
            solve(mid + 1, j)
            return
        _, path = min(tries, key=lambda v: v[0])
        z[i:j] = path
        for ii, chosen in enumerate(path, i):
            m, err = states[ii]
            best = err[np.argmin(abs(m - chosen))]
            blocked[ii] = np.any((np.abs(m - chosen) > 32) & (err <= best + 3))

    for i, j in s.runs(np.array([v is not None for v in states])):
        solve(int(i), int(j))
    return z, blocked


def ranges(text, corridors):
    """Parse named survey intervals in metres. Reject unknown or mistyped ranges."""
    import re

    known = {c.name: c for c in corridors}
    out = []
    for entry in text.split(","):
        if not entry.strip():
            continue
        match = re.fullmatch(
            r"(.+?):\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)", entry.strip()
        )
        if not match or match[1].strip() not in known:
            raise ValueError(
                "Use survey ranges like NH03_1:20900-21265. Available corridors: "
                + ", ".join(known)
            )
        name = match[1].strip()
        c = known[name]
        a, b = float(match[2]), float(match[3])
        if not 0 <= a < b <= c.d[-1]:
            raise ValueError(f"Invalid hold on {name}. Use 0 to {c.d[-1]:.1f} metres.")
        if any(
            r["corridor"] == name and a <= r["end_m"] and b >= r["start_m"] for r in out
        ):
            raise ValueError("Combine overlapping hold intervals.")
        x, y = s.interp(c.xy, c.d, [(a + b) / 2])[0]
        out.append(dict(corridor=name, start_m=a, end_m=b, x=float(x), y=float(y)))
    return out


def fit(c, e, shared, cap, stats, chains, holds=()):
    """Rebuild supported spans between fixed shared nodes, with smooth tapers."""
    from .hybrid import allowed
    from .survey_graph import motor

    if e.structure or e.risk or not allowed(e.tags) or not motor(e):
        return None, 0.0, "LOCKED"
    raw = s.pts(e.g)
    x = np.asarray(raw)
    d = s.chainage(x)
    if np.any(np.diff(d) < 1.0e-5):
        return None, 0.0, "DUPLICATE"
    t = np.linspace(0, d[-1], max(10, 1 + int(np.ceil(d[-1] / 4))))
    step = t[1]
    src = s.interp(x, d, t)
    z, rival = matched(c, src, step)
    valid = np.isfinite(z)
    if valid.sum() < 9:
        return None, 0.0, "NO_SEQUENCE"
    nearest = np.nan_to_num(z)
    tgt = s.interp(c.xy, c.d, nearest)
    err = np.linalg.norm(tgt - src, axis=1)
    tangent = s.unit(s.interp(x, d, t + 6) - s.interp(x, d, t - 6))
    heading = s.unit(
        s.interp(c.xy, c.d, nearest + 6) - s.interp(c.xy, c.d, nearest - 6)
    )
    slope = np.gradient(z, t)
    agreement = np.sum(heading * tangent, axis=1) * np.sign(slope)
    ok = (
        valid
        & ~rival
        & (err <= 8.0)
        & (np.abs(slope) >= 0.4)
        & (np.abs(slope) <= 1.65)
        & (agreement >= 0.86)
        & (nearest > 3)
        & (nearest < c.d[-1] - 3)
    )
    active = [h for h in holds if h["corridor"] == c.name]
    if active:
        z0, _ = c.idx.project(src)
        for hold in active:
            for seq in (nearest, z0):
                ok &= (seq < hold["start_m"] - 25) | (seq > hold["end_m"] + 25)
    stats["stations"] += len(t)
    stats["ordered"] += int(valid.sum())
    stats["ambiguous"] += int((rival & valid).sum())
    anchors = d[
        [i for i, p in enumerate(raw) if i == 0 or i == len(raw) - 1 or p in shared]
    ]
    # Densification adds points only inside accepted runs. Keep untouched vertices exact.
    ts = np.unique(np.r_[d, t])
    xx = s.interp(x, d, ts)
    disp = np.zeros_like(xx)
    n = 0
    for i, j in s.runs(ok):
        if t[j - 1] - t[i] < 28 or not (
            np.all(np.diff(z[i:j]) > 0) or np.all(np.diff(z[i:j]) < 0)
        ):
            continue
        a, b = np.searchsorted(ts, [t[i], t[j - 1]])
        ss = ts[a : b + 1]
        zz = np.interp(ss, t[i:j], z[i:j])
        delta = s.interp(c.xy, c.d, zz) - xx[a : b + 1]
        # Smooth the displacement field on a uniform grid (not the road itself).
        smooth = s.gaussian(tgt[i:j] - src[i:j], 0.85)
        delta = 0.70 * delta + 0.30 * s.interp(smooth, t[i:j], ss)
        delta *= np.minimum(
            1.0, (cap - 0.015) / np.maximum(np.linalg.norm(delta, axis=1), 1.0e-9)
        )[:, None]
        f = s.ramp(np.minimum(ss - ss[0], ss[-1] - ss), 0, 19) * s.ramp(
            s.separation(ss, anchors), 3, 22
        )
        disp[a : b + 1] = delta * f[:, None]
        n += 1
    if not n:
        return None, 0.0, "NO_CLEAR_SPAN"
    # Local rollback on unsupported turns. Avoid kinks made by very close new samples.
    original = np.isin(ts, d)

    def build():
        # Preserve the zero-shift boundary of each run even inside a long
        # source segment. Otherwise interpolation can leak into a held interval.
        active = np.linalg.norm(disp, axis=1) > 1.0e-9
        ends = active | np.r_[False, active[:-1]] | np.r_[active[1:], False]
        keep = original | (ends & (s.separation(ts, d) > 0.6))
        y = (xx + disp)[keep]
        y[original[keep]] = x + disp[original]
        return y, ts[keep]

    for _ in range(4):
        y, u = build()
        a = s.unit(np.diff(s.interp(x, d, u), axis=0))
        b = s.unit(np.diff(y, axis=0))
        turns = (b[1:] * b[:-1]).sum(axis=1)
        old = (a[1:] * a[:-1]).sum(axis=1)
        risk = np.where((turns < 0.86) & (turns < old - 0.045))[0] + 1
        if len(risk) == 0:
            break
        for k in risk:
            disp *= s.ramp(abs(ts - u[k]), 6, 24)[:, None]
    else:
        return None, 0.0, "TURN_HOLD"
    trial = s.geom(y)
    peak = float(np.linalg.norm(disp, axis=1).max())
    if peak < 0.2 or not trial.isSimple() or abs(trial.length() / d[-1] - 1) > 0.035:
        return None, 0.0, "SHAPE_HOLD"
    stats["proposed_spans"] += n
    chains[e.key] = u
    return trial, peak, "CANDIDATE"


def regressions(cs, edges, candidates, audit, stats, chains):
    """Pin neighbourhoods of samples worse by >0.5 m. Never retain a failing edit."""
    for c in cs:
        for k in c.roads:
            if k not in candidates:
                continue
            e = edges[k]
            low, high = sorted(c.positions[k])
            t = np.arange(
                max(0, math.ceil((low - 125) / 5) * 5), min(c.d[-1], high + 125), 5.0
            )
            if not len(t):
                del candidates[k]
                audit[k].update(decision="COVERAGE_HOLD", peak_m=0.0)
                continue
            xy = s.interp(c.xy, c.d, t)
            before = s.Segments([s.pts(e.g)])
            m, feet = before.project(xy)
            dist = np.linalg.norm(xy - feet, axis=1)
            trial = candidates[k]
            for iteration in range(4):
                new = s.Segments([s.pts(trial)]).distance(xy)
                bad = (new > dist + 0.50) & (dist < 65)
                if not bad.any():
                    break
                stats["taper_passes"] += 1
                # Refit against original vertices only in the neighbourhood at risk.
                ox = np.asarray(s.pts(e.g))
                od = s.chainage(ox)
                y = np.array(s.pts(trial))
                # All original vertices are retained; vertices between them have
                # fixed input chainages recorded when constructing the fit.
                if k not in chains:
                    break
                u = chains[k]
                base = s.interp(ox, od, u)
                w = s.ramp(s.separation(u, np.sort(np.r_[m[bad], m[bad]])), 8, 35)
                q = base + (y - base) * w[:, None]
                q[w == 1] = y[w == 1]
                q[np.isin(u, od) & (w == 0)] = ox[np.isin(od, u[w == 0])]
                trial = s.geom(q)
            if (
                bad.any()
                or not trial.isSimple()
                or abs(trial.length() / e.g.length() - 1) > 0.035
                or (new + 0.5 < dist).sum() == 0
            ):
                del candidates[k]
                audit[k].update(decision="REGRESSION_HOLD", peak_m=0.0)
            else:
                candidates[k] = trial
                audit[k]["peak_m"] = float(e.g.hausdorffDistanceDensify(trial, 0.2))


def samples(stations):
    """Strongest reduction per 100 m survey interval, one searchable map stop."""
    slots = {}
    for c, t, x, y, a, b in stations:
        diff = a - b
        key = (c, int(t // 100))
        if diff > 0.5 and (key not in slots or diff > slots[key]["gain_m"]):
            slots[key] = dict(
                site="", corridor=c, chain_m=t, x=x, y=y, old_m=a, new_m=b, gain_m=diff
            )
    rows = list(slots.values())
    for n, r in enumerate(rows, 1):
        r["site"] = "A%03d" % n
    return rows


def routing_shp(folder, ds, edges):
    """Export explicit graph IDs. Read the written data back, including identifiers."""
    from osgeo import ogr, osr
    from . import survey_graph as sg, hybrid

    path = folder / "routing_edges.shp"
    dst = ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(path))
    crs = osr.SpatialReference()
    crs.ImportFromWkt(ds.crs.toWkt())
    layer = dst.CreateLayer(
        "routing_edges", crs, ogr.wkbLineString, options=["ENCODING=UTF-8"]
    )
    attrs = [
        "rr_id",
        "rr_from",
        "rr_to",
        "rr_parent",
        "rr_action",
        "highway",
        "ref",
        "bridge",
        "tunnel",
        "layer",
        "oneway",
        "route_moto",
        "motor_ok",
        "direction",
        "osm_key",
        "access",
        "vehicle",
        "motorcar",
        "motor_veh",
    ]

    def fields(e):
        return (
            [e.key, e.s, e.t, e.parent, e.history]
            + [e.tags.get(k, "") for k in attrs[5:12]]
            + [
                str(
                    int(
                        sg.motor(e)
                        and hybrid.allowed(e.tags)
                        and e.tags.get("highway") in hybrid.SPEED
                    )
                )
            ]
            + [
                e.tags.get(k, "")
                for k in (
                    "direction_source",
                    "osm_key",
                    "access",
                    "vehicle",
                    "motorcar",
                    "motor_vehicle",
                )
            ]
        )

    values = {k: [str(v) for v in fields(e)] for k, e in edges.items()}
    for i, key in enumerate(attrs):
        width = max([8] + [len(row[i].encode("utf8")) for row in values.values()])
        if width > 254:
            raise ValueError("Shapefile width exceeded for " + key)
        col = ogr.FieldDefn(key, ogr.OFTString)
        col.SetWidth(width)
        if layer.CreateField(col) != 0:
            raise ValueError("Cannot write " + key)
    for k, e in edges.items():
        feat = ogr.Feature(layer.GetLayerDefn())
        for i, v in enumerate(values[k]):
            feat.SetField(i, v)
        feat.SetGeometry(ogr.CreateGeometryFromWkb(bytes(e.g.asWkb())))
        if layer.CreateFeature(feat) != 0:
            raise ValueError("Cannot write segment " + k)
        feat = None
    layer = None
    dst = None
    src = ogr.Open(str(path))
    layer = src.GetLayer(0)
    if layer.GetFeatureCount() != len(edges):
        raise ValueError("Incomplete routing file")
    for feat in layer:
        row = [str(feat.GetField(i) or "") for i in range(len(attrs))]
        k = row[0]
        xy = feat.GetGeometryRef().GetPoints()
        if row != values.pop(k) or xy != s.pts(edges[k].g):
            raise ValueError("Routing shapefile verification failed for " + k)
    if values:
        raise ValueError("Missing routing IDs")


def route_flags(graph):
    """Motor islands and directional dead ends. An extract boundary can be legitimate."""
    from collections import defaultdict
    from .hybrid import directed

    arcs = directed(graph)
    forward = defaultdict(set)
    back = defaultdict(set)
    around = defaultdict(set)
    incident = defaultdict(set)
    for a, links in arcs.items():
        for b, _, key in links:
            forward[a].add(b)
            back[b].add(a)
            around[a].add(b)
            around[b].add(a)
            incident[a].add(key)
            incident[b].add(key)

    def seen(root, adj):
        visited = {root}
        stack = [root]
        while stack:
            current = stack.pop()
            for node in adj[current] - visited:
                visited.add(node)
                stack.append(node)
        return visited

    order = []
    marked = set()
    for root in sorted(around):
        if root in marked:
            continue
        stack = [(root, False)]
        while stack:
            node, finish = stack.pop()
            if finish:
                order.append(node)
            elif node not in marked:
                marked.add(node)
                stack.append((node, True))
                stack.extend(
                    (child, False) for child in forward[node] if child not in marked
                )
    label = {}
    for root in reversed(order):
        if root in label:
            continue
        stack = [root]
        label[root] = root
        while stack:
            for child in back[stack.pop()]:
                if child not in label:
                    label[child] = root
                    stack.append(child)
    groups = []
    done = set()
    for node in sorted(around):
        if node in done:
            continue
        group = seen(node, around)
        done.update(group)
        keys = sorted({k for n in group for k in incident[n]})
        total = sum(graph[k].g.length() for k in keys)
        groups.append((total, keys))
        # A flagged edge permits no return path. Iterate only directional edges.
        for key in keys:
            edge = graph[key]
            if edge.tags.get("oneway") not in ("1", "true", "yes", "-1", "reverse"):
                continue
            u, v = edge.ids
            if edge.tags.get("oneway") in ("-1", "reverse"):
                u, v = v, u
            if label[u] != label[v]:
                yield (
                    "ONEWAY_CHECK",
                    edge.parent,
                    None,
                    edge.g.interpolate(edge.g.length() / 2).asPoint(),
                    "No motor return path in this extract. Check direction and coverage.",
                )
    groups.sort(reverse=True)
    for total, keys in groups[1:]:
        edge = graph[keys[0]]
        yield (
            "MOTOR_ISLAND",
            edge.parent,
            total,
            edge.ends[0],
            "Separate motor component. Check the extract boundary and local access.",
        )


def coverage(corridors, edges):
    """Also check beyond the matched chainage window. Never infer a new link."""
    from qgis.core import QgsPointXY

    for c in corridors:
        keys = c.roads + c.connectors
        z = np.arange(0, c.d[-1], 5.0)
        xy = s.interp(c.xy, c.d, z)
        weak = np.ones(len(z), bool)
        if keys:
            parents = set(keys)
            index = s.Segments(
                [s.pts(e.g) for e in edges.values() if e.parent in parents]
            )
            # Only a bounded distance test is necessary here.
            for i, (x, y) in enumerate(xy):
                ids = index.idx.intersects(QgsRectangle(x - 30, y - 30, x + 30, y + 30))
                if not ids:
                    continue
                v = xy[i] - index.origin[ids]
                delta = index.delta[ids]
                t = ((v * delta).sum(1) / index.len2[ids]).clip(0, 1)
                weak[i] = np.min(np.linalg.norm(v - delta * t[:, None], axis=1)) > 30
        for a, b in s.runs(weak):
            if z[b - 1] - z[a] >= 100:
                yield (
                    "SURVEY_COVERAGE",
                    c.name,
                    float(z[b - 1] - z[a]),
                    QgsPointXY(*xy[(a + b) // 2]),
                    "Survey interval with no matched road within 30 m. Verify coverage before adding any link.",
                )
