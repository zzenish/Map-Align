"""Evidence-aware routing copies, endpoint audit and coordinated junction preview.
SPDX-License-Identifier: GPL-3.0-or-later
All coordinates and distances use the local metric project CRS.
"""

from collections import Counter, defaultdict
from dataclasses import replace
import math, re
import numpy as np
from qgis.core import QgsPointXY
from . import engine as en, survey as s, survey_graph as sg, routes

ALLOW = {"", "yes", "public", "permissive", "designated"}
SPEED = dict(
    motorway=70,
    trunk=50,
    primary=40,
    secondary=35,
    tertiary=30,
    unclassified=20,
    residential=15,
    service=10,
    road=15,
    living_street=10,
    track=10,
)
LIMIT = dict(
    path=6,
    footway=6,
    track=8,
    unclassified=12,
    residential=10,
    service=8,
    primary=30,
    secondary=25,
    tertiary=16,
    trunk=30,
)
FIELDS = "layer bridge tunnel access motor_vehicle motorcar vehicle surface maxspeed oneway".split()


def allowed(tags):
    return all(
        tags.get(k, "").lower() in ALLOW
        for k in ("access", "vehicle", "motor_vehicle", "motorcar")
    ) and not any(
        en.truth(tags.get(k, ""))
        for k in (
            "barrier",
            "ford",
            "construction",
            "impassable",
            "oneway:conditional",
            "motor_vehicle:conditional",
            "access:conditional",
        )
    )


def normal(tags):
    return {str(k): str(v).strip().lower() for k, v in tags.items()}


def enrich(ds, ev):
    """Match both extremities in way order before transferring directional tags."""
    rows = []
    for k, e in list(ds.edges.items()):
        oid = ev.ids[k]
        w = ev.ways.get(oid, {})
        seq = w.get("nodes", [])
        tags = normal(w.get("tags", {}))
        a, b = [ev.matches(k, (p.x(), p.y())) for p in e.ends]
        exact = (
            len(a) == len(b) == 1 and a != b and seq.count(a[0]) == seq.count(b[0]) == 1
        )
        state = "ID_ONLY" if w else "UNMATCHED"
        data = dict(e.tags)
        conflict = []
        if exact:
            i, j = seq.index(a[0]), seq.index(b[0])
            if any(n not in ev.db for n in seq[min(i, j) : max(i, j) + 1]):
                exact = False
            else:
                coords = np.array([ev.db[n] for n in seq[min(i, j) : max(i, j) + 1]])
                # Do not apply another alignment's access or direction to a parallel way.
                alt = s.geom(coords)
                exact = (
                    abs(alt.length() - e.g.length()) < max(4, 0.06 * e.g.length())
                    and e.g.hausdorffDistance(alt) <= 5
                )
        if exact:
            state = "FORWARD" if i < j else "REVERSED"
            direction = (
                tags.get("oneway:motor_vehicle")
                or tags.get("oneway")
                or ("yes" if tags.get("junction") == "roundabout" else "")
            )
            if direction in ("1", "true", "yes", "-1", "reverse"):
                direction = (
                    "yes" if ((direction in ("1", "true", "yes")) == (i < j)) else "-1"
                )
            elif direction in ("0", "false", "no"):
                direction = "no"
            elif direction:
                conflict.append("oneway")
            tags["oneway"] = direction
            for f in FIELDS + [
                "junction",
                "ford",
                "barrier",
                "covered",
                "impassable",
                "construction",
                "oneway:conditional",
                "access:conditional",
                "motor_vehicle:conditional",
            ]:
                value = tags.get(f, "")
                old = data.get(f, "")
                if not value:
                    continue
                if f == "oneway":
                    if old in ("", "0", "0.0"):
                        data[f] = value
                    elif (old in ("-1", "reverse")) != (value == "-1") or en.truth(
                        old
                    ) != en.truth(value):
                        conflict.append(f)
                elif not old or (f in ("bridge", "tunnel") and not en.truth(old)):
                    data[f] = value
                elif (
                    f in ("access", "motor_vehicle", "vehicle", "motorcar")
                    and old in ALLOW
                    and value not in ALLOW
                ):
                    data[f] = value
                elif f == "layer" and old != value:
                    conflict.append(f)
            if tags.get("highway") and tags["highway"] != data.get("highway"):
                conflict.append(
                    "class"
                    if (tags["highway"] in SPEED) != (data.get("highway") in SPEED)
                    else "road_rank"
                )
            if tags.get("ref") and s.code(tags["ref"]) != s.code(data.get("ref", "")):
                conflict.append("ref")
        if set(conflict) - {"road_rank"}:
            data["rr_lock"] = "1"
            if any(f in conflict for f in ("oneway", "class", "layer")):
                data["motor_vehicle"] = "no"
        data["osm_key"] = oid
        data["direction_source"] = (
            "OSM"
            if exact and tags.get("oneway")
            else (
                "SOURCE"
                if e.tags.get("oneway") not in ("", "0", "0.0", None)
                else "UNKNOWN"
            )
        )
        if not allowed(data):
            data["rr_lock"] = "1"
            data["motor_vehicle"] = "no"
        if data.get("oneway", "") not in (
            "0",
            "0.0",
            "1",
            "no",
            "yes",
            "-1",
            "true",
            "false",
            "",
            "reverse",
        ):
            data["motor_vehicle"] = "no"
            conflict.append("direction")
        if (
            data["direction_source"] == "UNKNOWN"
            and data.get("junction") == "roundabout"
        ):
            data["oneway"] = "yes"

        ds.edges[k] = replace(e, tags=data)
        rows.append(
            dict(
                parent=k,
                raw_osm_id=e.tags.get("osm_id", ""),
                osm_key=oid,
                match=state,
                direction_source=data["direction_source"],
                conflict=",".join(sorted(set(conflict))),
                source_name=e.tags.get("name", ""),
                source_ref=e.tags.get("ref", ""),
                osm_name=tags.get("name", ""),
                osm_ref=tags.get("ref", ""),
                **{f: data.get(f, "") for f in FIELDS},
            )
        )
    return rows


def check_bridge(g, info, ev, edges, byroad):
    a, b = info["parents"].split("|")
    corridor = byroad.get(a)
    tags = normal(ev.ways[info["osm"]]["tags"])
    if not corridor or corridor is not byroad.get(b):
        return "Different corridors"
    if not 5 < g.length() <= 60:
        return "Outside the 5–60 m bridge range"
    if (
        not allowed(tags)
        or en.truth(tags.get("tunnel", ""))
        or en.truth(tags.get("junction", ""))
    ):
        return "Check access, grade or roundabout"
    if tags.get("oneway:motor_vehicle", "") not in ("", "no", "false", "0"):
        return "Check motor direction"
    if not all(
        allowed(normal(ev.tags.get(str(n), {}))) for n in ev.ways[info["osm"]]["nodes"]
    ):
        return "OSM node access needs review"
    ps = g.asPolyline()
    for k, i, p in ((a, 0, ps[0]), (b, 1, ps[-1])):
        e = edges[k]
        side = e.side(p)
        if (
            e.risk
            or e.structure
            or side is None
            or not allowed(e.tags)
            or not sg.motor(e)
        ):
            return "Endpoint or access conflict"
        if (
            e.tags.get("highway") != tags.get("highway")
            or s.code(e.tags.get("ref", "")) != corridor.ref
        ):
            return "Class or reference conflict"
        v = en.unit(p, g.interpolate(g.length() - 4 if i else 4).asPoint())
        if en.dot(v, e.direction(side)) > -0.70:
            return "Approach heading mismatch"
    xx = np.array(s.pts(g))
    t = np.linspace(0, g.length(), 2 + math.ceil(g.length()))
    probes = s.interp(xx, s.chainage(xx), t)
    z, q = corridor.idx.project(probes)
    if abs(abs(z[-1] - z[0]) - g.length()) > max(3, 0.20 * g.length()):
        return "Survey chainage mismatch"
    if np.min(np.diff(z) * np.sign(z[-1] - z[0])) < -0.01:
        return "Survey folds back"
    if np.max(np.linalg.norm(probes - q, axis=1)) > 6:
        return "Outside survey corridor"
    return ""


def filter_links(links, ev, edges, cs):
    byroad = {k: c for c in cs for k in c.roads}
    for g, r in links:
        if r["action"] != "BRIDGE_TRIAL":
            continue
        why = check_bridge(g, r, ev, edges, byroad)
        if why:
            r.update(action="CHECK_BRIDGE", note=why + ". Excluded.")
        else:
            r["note"] = (
                "Two OSM endpoints, bridge, class, headings and survey agree. Confirm current access before approval."
            )


def approved(trial, network, links, ids):
    keys = {d["osm"]: d["key"] for g, d in links if d["action"] == "BRIDGE_TRIAL"}
    wanted = set(filter(None, re.split(r"[ ,;]+", str(ids or "").strip())))
    if len(keys) != sum(d["action"] == "BRIDGE_TRIAL" for g, d in links) and wanted:
        raise ValueError("Ambiguous bridge ID. Review individual intervals.")
    if not wanted <= set(keys) or any(not x.isdigit() for x in wanted):
        raise ValueError(
            "Unknown or ineligible bridge ID. Use only reviewed OSM bridge IDs listed as BRIDGE_TRIAL."
        )
    result = network.copy()
    for uid in sorted(wanted):
        k = keys[uid]
        e = trial[k]
        if e.s == e.t or k in result:
            raise ValueError("Inconsistent approved link")
        result[k] = replace(e, history="REVIEWED_BRIDGE")
    return result


def components(edges):
    parents = {}

    def find(k):
        parents.setdefault(k, k)
        while k != parents[k]:
            parents[k] = parents[parents[k]]
            k = parents[k]
        return k

    for e in edges.values():
        parents[find(e.s)] = find(e.t)
    return len({find(k) for k in parents})


def node_catalog(edges):
    store = defaultdict(list)
    coord = {}
    for k, e in edges.items():
        for n, p in zip(e.ids, e.ends):
            if n in coord and en.dist(coord[n], p) > 1e-7:
                raise ValueError("Node has inconsistent coordinates " + n)
            coord[n] = p
            store[n].append(k)
    return [
        dict(
            node=n,
            x=coord[n].x(),
            y=coord[n].y(),
            degree=len(v),
            edges="|".join(sorted(v)),
        )
        for n, v in sorted(store.items())
    ]


def directed(edges):
    motor = {
        k: e
        for k, e in edges.items()
        if sg.motor(e) and allowed(e.tags) and e.tags.get("highway") in SPEED
    }
    g = routes.graph(motor)
    weighted = defaultdict(list)
    for u, arcs in g.items():
        for v, m, k in arcs:
            e = motor[k]
            vmax = SPEED[e.tags["highway"]]
            if re.fullmatch(r"[1-9][0-9]{0,2}", e.tags.get("maxspeed", "")):
                vmax = min(vmax, int(e.tags["maxspeed"]))
            weighted[u].append((v, 3.6 * m / vmax, k))
    return weighted


def proof(controls, network, scenario, reviewed):
    out = []
    groups = defaultdict(list)
    for p, c, i, n in controls:
        groups[c].append(n)
    for name, ns in groups.items():
        if len(ns) < 2:
            continue
        for label, edges in [
            ("network", network),
            ("bridge_test", scenario),
            ("reviewed_edges", reviewed),
        ]:
            # Use the same controls in both directions. Keep the user’s motor eligibility.
            adj = directed(edges)
            for a, b in ((ns[0], ns[-1]), (ns[-1], ns[0])):
                cost, seq = routes.shortest(adj, a, b)
                out.append(
                    dict(
                        corridor=name,
                        scenario=label,
                        from_node=a,
                        to_node=b,
                        length_m=(
                            sum(edges[k].g.length() for k in seq)
                            if cost is not None
                            else None
                        ),
                        model_seconds=cost,
                        bridge_ids="|".join(
                            k
                            for k in seq
                            if edges[k].history in ("TRIAL_ONLY", "REVIEWED_BRIDGE")
                        ),
                        edges="|".join(seq),
                    )
                )
    for i in range(0, len(out), 6):
        for j in (0, 1):
            if out[i + j]["length_m"] is not None and any(
                out[i + n + j]["length_m"] is None for n in (2, 4)
            ):
                raise ValueError("A directed corridor control lost access")
    return out


def endpoint_audit(edges, links, ev, progress):
    net = en.Network(edges)
    rows = []
    possible = {
        en.xykey(p): r["action"]
        for g, r in links
        for p in (g.asPolyline()[0], g.asPolyline()[-1])
    }
    for j, e in enumerate(edges.values()):
        if j % 50 == 0:
            progress(75, "Classifying open ends and short stubs")
        for i, p in enumerate(e.ends):
            if not net.leaf(e, i):
                continue
            point = en.pt(p)
            near = sorted(
                (v.g.distance(point), v.key)
                for v in net.near(point, 60)
                if e.key != v.key
            )
            d, key = near[0] if near and near[0][0] <= 60 else (None, "")
            if d is not None and d <= 0.5:
                continue
            kind = "OPEN_END"
            angle = None
            if d is not None:
                other = edges[key]
                q = other.g.nearestPoint(point).asPoint()
                dot = -en.dot(e.direction(i), en.unit(p, q))
                angle = math.degrees(math.acos(min(1, max(-1, dot))))
                kind = "NEAR_MISS" if d <= 30 else "DISTANT_END"
                if e.structure or other.structure:
                    kind = "GRADE_CHECK"
                elif d <= 15:
                    if any(
                        en.dist(p, a) < 15 and other.side(a) is None
                        for a in en.crossing_points(e.g.intersection(other.g))
                    ):
                        kind = "POSSIBLE_OVERSHOOT"
                    elif angle < 32:
                        kind = "POSSIBLE_UNDERSHOOT"
            if en.truth(e.tags.get("boundary", "")):
                kind = "BOUNDARY"
            lonlat = ev.geo.transform(p)
            rows.append(
                dict(
                    parent=e.key,
                    side=i,
                    road_type=e.tags.get("highway", ""),
                    kind=kind,
                    candidate=possible.get(e.ids[i], ""),
                    near_id=key,
                    gap_m=d,
                    angle_deg=angle,
                    x=p.x(),
                    y=p.y(),
                    lon=lonlat.x(),
                    lat=lonlat.y(),
                )
            )
    return rows


def tier(d, cap=5.8):
    return "A" if d <= cap else "B" if d <= 30 else "C"


def crossing_conflicts(original, after, moved):
    """Compare exact intersection sets, allowing only a common endpoint to migrate."""
    a, b = en.Network(original), en.Network(after)
    bad = set()
    seen = set()
    for k, new in after.items():
        if new is original[k]:
            continue
        other = {r.key for r in a.near(original[k].g, 0.01)} | {
            r.key for r in b.near(new.g, 0.01)
        }
        for u in sorted(other - {k}):
            pair = tuple(sorted((k, u)))
            if pair in seen:
                continue
            seen.add(pair)
            old = original[k].g.intersection(original[u].g)
            now = new.g.intersection(after[u].g)
            if old.lastError() or now.lastError():
                bad.update(pair)
                continue
            if old.isEmpty() and now.isEmpty():
                continue
            expected = {
                moved.get(en.xykey(p), (p.x(), p.y())) for p in en.crossing_points(old)
            }
            actual = {(p.x(), p.y()) for p in en.crossing_points(now)}
            if (
                old.length() > 0
                or now.length() > 0
                or not expected
                or expected != actual
            ):
                bad.update(pair)
    return bad


def target(c, e, p):
    """Local orientation plus a search for similarly close, remote chainages."""
    a = e.g.lineLocatePoint(en.pt(QgsPointXY(*p)))
    d = np.array([max(0, a - 10), a, min(e.g.length(), a + 10)])
    xy = np.array(
        [(q.x(), q.y()) for q in (e.g.interpolate(float(x)).asPoint() for x in d)]
    )
    z, q = c.idx.project(xy)
    dist = float(np.linalg.norm(q[1] - xy[1]))
    dot = abs(
        float(np.dot(s.unit((xy[2] - xy[0])[None])[0], s.unit((q[2] - q[0])[None])[0]))
    )
    if dist > 30:
        return q[1], dist, "ABOVE_30"
    if (
        abs(z[2] - z[0]) > 2 * (d[2] - d[0])
        or dot < 0.77
        or abs(z[2] - z[0]) < 0.45 * (d[2] - d[0])
    ):
        return q[1], dist, "DIRECTION"
    idx = c.idx
    r = dist + 3
    ids = idx.idx.intersects(en.pt(QgsPointXY(*p)).boundingBox().buffered(r))
    for j in ids:
        u = float(
            np.clip(np.dot(xy[1] - idx.origin[j], idx.delta[j]) / idx.len2[j], 0, 1)
        )
        if (
            abs(idx.start[j] + u * idx.length[j] - z[1]) > max(35, 2 * r)
            and np.linalg.norm(idx.origin[j] + u * idx.delta[j] - xy[1]) <= r
        ):
            return q[1], dist, "RIVAL_ARM"
    return q[1], dist, ""


def deform(e, c, moves, cap):
    """Piecewise linear displacement field. All source breakpoints are evaluated.
    Convex interpolation bounds every intervening point by the peak vertex shift.
    """
    ends = np.array([[p.x(), p.y()] for p in e.ends])
    delta = np.array([moves.get(n, p) for n, p in zip(e.ids, ends)]) - ends
    if c is None and not np.any(delta):
        return e, 0.0
    xy = np.asarray(s.pts(e.g))
    d = s.chainage(xy)
    if d[-1] < 1 or np.min(np.diff(d)) <= 1e-7:
        return None, 0.0
    t = np.linspace(0, d[-1], max(3, 1 + math.ceil(d[-1] / 2)))
    pos = s.interp(xy, d, t)
    shift = np.zeros_like(pos)
    if c is not None and d[-1] > 6:
        z, q = c.idx.project(pos)
        err = np.linalg.norm(q - pos, axis=1)
        grd = np.gradient(z, t)
        sign = 1 if c.positions[e.parent][-1] >= c.positions[e.parent][0] else -1
        ok = (err <= cap) & (grd * sign > 0.32) & (grd * sign < 2.1)
        # Reject reversals and ambiguous chainage jumps in a neighbourhood.
        if np.any(~ok):
            ix = np.where(~ok)[0]
            w = s.ramp(s.separation(t, np.r_[t[ix], t[ix[-1]]]), 0, 10)
        else:
            w = np.ones(len(t))
        shift = s.gaussian((q - pos) * w[:, None], 1.9) * w[:, None]
        shift[err > cap] = 0
    # Zero-derivative transitions to a common target on every arm.
    radius = np.minimum(
        0.5 * d[-1], np.maximum(13, 3.0 * np.linalg.norm(delta, axis=1) + 8)
    )
    for i, x in enumerate([t, d[-1] - t]):
        w = s.ramp(x, 0, radius[i])[:, None]
        shift = w * shift + (1 - w) * delta[i]
    grid = np.unique(np.r_[d, t])
    base = s.interp(xy, d, grid)
    change = s.interp(shift, t, grid)
    if c is not None:
        # Positions whose source lies outside the tier remain held.
        err = c.idx.distance(base)
        change[err > cap + 1e-7] = 0
    end = base + change
    for i in [0, -1]:
        end[i] = moves.get(e.ids[i], ends[i])
    peak = float(np.max(np.linalg.norm(end - base, axis=1)))
    if peak < 1e-5:
        return e, 0.0
    if peak > cap + 1e-6:
        return None, peak
    u = np.diff(base, axis=0)
    v = np.diff(end, axis=0)
    valid = np.linalg.norm(u, axis=1) > 1e-5
    if np.any(
        np.sum(u[valid] * v[valid], axis=1) < 0.16 * np.sum(u[valid] ** 2, axis=1)
    ):
        return None, peak
    g = s.geom(
        end[
            np.r_[True, np.linalg.norm(np.diff(end, axis=0), axis=1) > 1e-8]
            | (grid == grid[-1])
        ]
    )
    if (
        not g.isGeosValid()
        or not g.isSimple()
        or not 0.74 <= g.length() / d[-1] <= 1.30
    ):
        return None, peak
    return (
        replace(
            e,
            g=g,
            s=en.xykey(g.asPolyline()[0]),
            t=en.xykey(g.asPolyline()[-1]),
            history="SURVEY_REVIEW_" + tier(peak),
        ),
        peak,
    )


def proposals(ds, ev, cs, sites, network, progress):
    """An isolated geometry scenario. Never authorise a survey-only correction."""
    byroad = {k: c for c in cs for k in c.roads}
    net = en.Network(network)
    moves = {}
    records = {}
    pins = set()
    eligible = {}
    for site in sites:
        p = site["x"], site["y"]
        node = en.xykey(QgsPointXY(*p))
        if site["decision"] != "SPLIT":
            pins.update(site["parents"].split("|"))
        if not any(k in byroad for k in site["parents"].split("|")):
            continue
        incident = net.nodes.get(node, [])
        parents = site["parents"].split("|")
        main = [k for k in parents if k in byroad]
        rest = [k for k in parents if k not in byroad]
        if len(main) != 1 or not rest:
            continue
        c = byroad[main[0]]
        q, dist, why = target(c, ds.edges[main[0]], p)
        if site["decision"] != "SPLIT":
            why = site["decision"]
        elif any(
            e.structure
            or not e.simple
            or not allowed(e.tags)
            or any(
                en.truth(e.tags.get(t, ""))
                for t in (
                    "rr_lock",
                    "boundary",
                    "locked",
                    "junction",
                    "covered",
                    "barrier",
                    "ford",
                )
            )
            for e, i in incident
        ):
            why = "LOCKED"
        elif any(
            dist > min(LIMIT.get(e.tags.get("highway"), 5.8), 0.32 * e.g.length())
            for e, i in incident
        ):
            why = "CLASS_OR_LENGTH_LIMIT"
        elif not incident:
            why = "UNRESOLVED"
        if not why and dist >= 0.05:
            moves[node] = tuple(np.round(q, 3))
        records[node] = dict(
            site=site["site"],
            parents=site["parents"],
            x=p[0],
            y=p[1],
            target_x=float(q[0]),
            target_y=float(q[1]),
            gap_m=dist,
            tier=tier(dist),
            decision=why or ("NEGLIGIBLE" if dist < 0.05 else "PROPOSED"),
            move_m=0.0,
        )
    # A shared vertex without a safe split pins its containing segment. Other segments
    # of the same parent remain eligible. This also preserves protected overpasses.
    protected = {(r["x"], r["y"]) for r in sites if r["decision"] != "SPLIT"}
    for k, e in network.items():
        if (
            e.structure
            or not e.simple
            or (e.parent in pins and set(s.pts(e.g)) & protected)
        ):
            eligible[k] = None
            for n in e.ids:
                if n in moves:
                    del moves[n]
                    records[n]["decision"] = "PROTECTED_NEIGHBOUR"
        else:
            eligible[k] = byroad.get(e.parent) if not e.risk else None
    rejected = set()
    new = {}
    peaks = {}
    dirty = set(network)
    # If any incident arm fails, restore its whole endpoint group and retry.
    for iteration in range(10):
        invalid = set()
        for index, k in enumerate(sorted(dirty)):
            if index % 40 == 0:
                progress(76, "Testing shared nodes and curve transitions")
            e = network[k]
            limit = LIMIT.get(e.tags.get("highway"), 5.8)
            if k in rejected:
                alt, peak = e, 0.0
            else:
                alt, peak = deform(e, eligible[k], moves, limit)
            if alt is None:
                invalid.add(k)
                alt = e
                peak = 0.0
            new[k] = alt
            peaks[k] = peak
        if not invalid:
            invalid = crossing_conflicts(network, new, moves)
        if not invalid:
            break
        dirty = set(invalid)
        for k in sorted(invalid):
            rejected.add(k)
            for n in network[k].ids:
                if n in moves:
                    moves.pop(n)
                    records[n]["decision"] = "GEOMETRY_HOLD"
                    dirty.update(v.key for v, i in net.nodes[n])
    else:
        new = network.copy()
        peaks = {k: 0.0 for k in new}
        for n in moves:
            records[n]["decision"] = "ROLLBACK"
        moves.clear()
    if len(
        {en.xykey(QgsPointXY(*moves[n])) if n in moves else n for n in net.nodes}
    ) != len(net.nodes):
        raise ValueError("Candidate would collapse distinct nodes.")
    for k, e in network.items():
        for n, p in zip(e.ids, new[k].ends):
            if en.xykey(p) != (en.xykey(QgsPointXY(*moves[n])) if n in moves else n):
                raise ValueError("Endpoint transfer failed at " + n)
    if components(new) != components(network):
        raise ValueError("Junction transfer changed connectivity")
    for n, p in moves.items():
        r = records[n]
        r["move_m"] = math.dist(p, (r["x"], r["y"]))
        r["target_x"], r["target_y"] = p
    return new, list(records.values()), peaks, rejected


def survey_scores(cs, network, alternative, regressions):
    out = []
    for c in cs:
        keys = set(c.roads + c.connectors)
        if not keys:
            continue
        low = min(min(c.positions[k]) for k in keys)
        high = max(max(c.positions[k]) for k in keys)
        t = np.arange(math.ceil(low / 5) * 5, high, 5.0)
        if not len(t):
            continue
        x = s.interp(c.xy, c.d, t)
        aa, bb = [
            s.Segments(
                [s.pts(e.g) for e in edges.values() if e.parent in keys]
            ).distance(x)
            for edges in [network, alternative]
        ]
        for i, j in s.runs(bb - aa > 0.5):
            peak = i + int(np.argmax((bb - aa)[i:j]))
            regressions.append(
                dict(
                    corridor=c.name,
                    x=float(x[peak, 0]),
                    y=float(x[peak, 1]),
                    chain_m=float(t[peak]),
                    before_m=float(aa[peak]),
                    after_m=float(bb[peak]),
                    loss_m=float(bb[peak] - aa[peak]),
                )
            )
        for name, a in [("network", aa), ("survey_candidate", bb)]:
            out.append(
                dict(
                    corridor=c.name,
                    scenario=name,
                    points=len(a),
                    median_m=float(np.median(a)),
                    p95_m=float(np.percentile(a, 95)),
                    over10=int(np.sum(a > 10)),
                    over5=int(np.sum(a > 5)),
                    closer=int(np.sum(aa - a > 0.5)),
                    farther=int(np.sum(a - aa > 0.5)),
                )
            )
    return out


def queue(ds, ev, cs, schema, audit, ends, moves, links, sites, offsets, approved_keys):
    out = []

    def push(xy, kind, priority, key, detail, metres=None):
        p = ev.geo.transform(float(xy[0]), float(xy[1]))
        out.append(
            dict(
                priority=priority,
                kind=kind,
                parent=key,
                metres=metres,
                detail=detail,
                x=float(xy[0]),
                y=float(xy[1]),
                lon=p.x(),
                lat=p.y(),
            )
        )

    for r in ends:
        if r["gap_m"] is not None and r["gap_m"] <= 30:
            push(
                (r["x"], r["y"]),
                r["kind"],
                2,
                r["parent"],
                r["road_type"]
                + " end near "
                + r["near_id"]
                + ". Check access and imagery before joining.",
                r["gap_m"],
            )
    known = {frozenset(r["parents"].split("|")) for g, r in links}
    byroad = {k: c for c in cs for k in c.roads}
    # A survey on its own may flag a break, never insert it.
    lookup = defaultdict(list)
    for r in ends:
        k = r["parent"]
        c = byroad.get(k)
        if c is None or r["gap_m"] is None:
            continue
        e = ds.edges[k]
        p = e.ends[r["side"]]
        cell = (int(p.x() // 60), int(p.y() // 60))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for other in lookup[(cell[0] + dx, cell[1] + dy)]:
                    u = other["parent"]
                    f = ds.edges[u]
                    if (
                        u == k
                        or byroad.get(u) is not c
                        or frozenset([k, u]) in known
                        or f.tags.get("highway") != e.tags.get("highway")
                    ):
                        continue
                    q = f.ends[other["side"]]
                    gap = en.dist(p, q)
                    if not 5 < gap <= 60:
                        continue
                    if (
                        en.dot(e.direction(r["side"]), en.unit(p, q)) > -0.70
                        or en.dot(f.direction(other["side"]), en.unit(q, p)) > -0.70
                    ):
                        continue
                    x = np.array([(p.x(), p.y()), (q.x(), q.y())])
                    z, feet = c.idx.project(x)
                    if np.max(np.linalg.norm(feet - x, axis=1)) <= 10 and abs(
                        abs(z[1] - z[0]) - gap
                    ) < max(3, 0.2 * gap):
                        push(
                            x.mean(axis=0),
                            "POSSIBLE_GAP",
                            1,
                            k + "|" + u,
                            "Survey spans open ends. Missing independent link evidence. No connection made.",
                            gap,
                        )
        lookup[cell].append(r)
    for g, r in links:
        if r["key"] not in approved_keys:
            p = g.interpolate(0.5 * g.length()).asPoint()
            push(
                (p.x(), p.y()),
                r["action"],
                0 if r["action"] == "BRIDGE_TRIAL" else 2,
                r["osm"],
                r["note"],
                r["length_m"],
            )
    for r in sites:
        if r["decision"] not in ("SPLIT", "NO_TURN"):
            push(
                (r["x"], r["y"]),
                r["decision"],
                1,
                r["site"],
                r["parents"] + ". " + r["reason"],
            )
    for r in offsets:
        push(
            (r["x"], r["y"]),
            "OFFSET_" + tier(r["max_m"]),
            1 if r["max_m"] > 30 else 3,
            r["parent"],
            "Survey difference. Inspect both approaches and possible rival bends.",
            r["max_m"],
        )
    for r in moves:
        if r["decision"] == "PROPOSED" and r["tier"] == "B":
            push(
                (r["x"], r["y"]),
                "JUNCTION_B",
                2,
                r["site"],
                "Large proposed move. Confirm side-road position using separate evidence.",
                r["move_m"],
            )
    names = defaultdict(set)
    one = {}
    for r in schema:
        k = r["parent"]
        e = ds.edges[k]
        ref = s.code(r["source_ref"])
        a = audit[k]
        xy = s.pts(e.g)[0]
        if r["conflict"]:
            push(
                xy,
                "OSM_CONFLICT",
                2,
                k,
                "Check "
                + r["conflict"]
                + " against OSM way "
                + r["osm_key"]
                + ". Keep the source attributes.",
            )
        if a["decision"] in ("OUTSIDE_OR_WEAK", "AMBIGUOUS"):
            push(
                xy,
                "UNMATCHED_REF",
                1,
                k,
                "Check "
                + ref
                + " on way "
                + r["osm_key"]
                + ". Reference and survey geometry disagree.",
            )
        if r["source_name"] and ref and any(c.ref == ref for c in cs):
            names[ref].add(r["source_name"])
            one[ref] = xy
    for ref, v in names.items():
        if len(v) > 1:
            push(
                one[ref],
                "NAME_CONFLICT",
                2,
                ref,
                "Multiple names under one route code. Check official route register. "
                + ", ".join(sorted(v)),
            )
    out.sort(key=lambda r: (r["priority"], -(r["metres"] or 0), r["parent"]))
    return out


def split_levels(network):
    """Fix an already shared four-arm overpass in the reviewed graph by ID only.
    Abutments, side ramps and conflicts remain human decisions.
    """
    current = network.copy()
    rows = []
    for node, parts in en.Network(network).nodes.items():
        if len(parts) < 3:
            continue
        groups = defaultdict(list)
        for e, i in parts:
            groups[e.level or "0"].append((e, i))
        if len(groups) < 2:
            continue
        different = [v for k, v in groups.items() if k != "0"]
        safe = (
            len(groups) == 2
            and "0" in groups
            and len(parts) == 4
            and len({e.key for e, i in parts}) == 4
            and all(
                len(v) == 2 and en.dot(*[e.direction(i) for e, i in v]) < -0.86
                for v in groups.values()
            )
            and all(not e.risk and allowed(e.tags) for e, i in parts)
            and (
                all(e.bridge for e, i in different[0])
                or all(e.tunnel for e, i in different[0])
            )
            and all(not e.structure for e, i in groups["0"])
            and abs(en.dot(*[v[0][0].direction(v[0][1]) for v in groups.values()]))
            < 0.88
        )
        p = parts[0][0].ends[parts[0][1]]
        if safe:
            for e, i in different[0]:
                new = "structure_" + node
                a = current[e.key]
                current[e.key] = replace(
                    a,
                    s=new if not i else a.s,
                    t=new if i else a.t,
                    history=a.history + " GRADE_SEPARATED",
                )
        rows.append(
            dict(
                node=node,
                decision="SEPARATED" if safe else "CHECK_LEVEL",
                parents="|".join(e.key for e, i in parts),
                x=p.x(),
                y=p.y(),
            )
        )
    return current, rows


def analyse(
    ds,
    ev,
    cs,
    sites,
    network,
    trial,
    links,
    controls,
    schema,
    audit,
    offsets,
    ids,
    progress,
    mode,
    intervals=(),
):
    from .galli import make_layer, points_layer
    from . import storage as io

    verified = approved(trial, network, links, ids)
    approved_keys = set(verified) - set(network)
    if mode == "PREVIEW" and approved_keys:
        raise ValueError(
            "Approve a bridge in the topology or RGB run, outside survey preview."
        )
    ends = endpoint_audit(ds.edges, links, ev, progress)
    # Survey conflation is a separate experiment on the original, never layered onto an RGB correction.
    baseline = ev.split(ds.edges)
    if mode == "PREVIEW":
        verified = baseline
    alt, moves, peaks, holds = proposals(ds, ev, cs, sites, baseline, progress)
    regressions = []
    scores = survey_scores(cs, baseline, alt, regressions)
    separated, level_rows = split_levels(network)
    separated_trial, _ = split_levels(trial)
    verified, _ = split_levels(verified)
    proof_rows = proof(controls, separated, separated_trial, verified)
    for k in approved_keys:
        if not any(
            r["scenario"] == "reviewed_edges" and k in r["edges"].split("|")
            for r in proof_rows
        ):
            raise ValueError(
                "No end-to-end motor route traverses the approved bridge. Review route coverage and direction."
            )

    todo = queue(
        ds, ev, cs, schema, audit, ends, moves, links, sites, offsets, approved_keys
    )
    if mode == "ORDERED":
        from .ordered import route_flags, coverage
        from itertools import chain

        for kind, parent, metres, point, note in chain(
            route_flags(verified), coverage(cs, network)
        ):
            geo = ev.geo.transform(point)
            todo.append(
                dict(
                    priority=2,
                    kind=kind,
                    parent=parent,
                    metres=metres,
                    detail=note,
                    x=point.x(),
                    y=point.y(),
                    lon=geo.x(),
                    lat=geo.y(),
                )
            )
    for h in intervals:
        p = ev.geo.transform(h["x"], h["y"])
        todo.append(
            dict(
                priority=1,
                kind="REVIEW_HOLD",
                parent=h["corridor"],
                metres=h["end_m"] - h["start_m"],
                detail="Original positions retained from %.0f to %.0f m along the survey. Verify with an independent source."
                % (h["start_m"], h["end_m"]),
                x=h["x"],
                y=h["y"],
                lon=p.x(),
                lat=p.y(),
            )
        )
    for r in level_rows:
        p = ev.geo.transform(r["x"], r["y"])
        todo.append(
            dict(
                priority=1,
                kind=r["decision"],
                parent=r["parents"],
                metres=None,
                detail="Check grade and ramp access. Use explicit node IDs in reviewed_edges.",
                x=r["x"],
                y=r["y"],
                lon=p.x(),
                lat=p.y(),
            )
        )
    for r in regressions:
        p = ev.geo.transform(r["x"], r["y"])
        todo.append(
            dict(
                priority=1,
                kind="SURVEY_REGRESSION",
                parent=r["corridor"],
                metres=r["loss_m"],
                detail="Candidate moves farther from survey near %.0f m. Retain original pending independent inspection."
                % r["chain_m"],
                x=r["x"],
                y=r["y"],
                lon=p.x(),
                lat=p.y(),
            )
        )
    todo.sort(key=lambda r: (r["priority"], -(r["metres"] or 0), r["parent"]))
    nodes = node_catalog(verified)
    node_catalog(alt)
    if components(verified) > components(separated):
        raise ValueError("Reviewed graph lost connectivity.")
    if any(not directed({k: verified[k]}) for k in approved_keys):
        raise ValueError("Approved bridge is not eligible under the motor profile.")
    logs = []
    for k, e in alt.items():
        logs.append(
            dict(
                segment=k,
                parent=e.parent,
                tier=tier(peaks[k]),
                action="ROLLBACK" if k in holds else e.history,
                peak_m=peaks[k],
                length_m=e.g.length(),
                scope="SURVEY_REVIEW",
            )
        )
    for k, e in verified.items():
        logs.append(
            dict(
                segment=k,
                parent=e.parent,
                tier="",
                action=e.history,
                peak_m=None,
                length_m=e.g.length(),
                scope="REVIEWED_EDGES",
            )
        )
    columns = (
        "rr_id rr_from rr_to rr_parent rr_action osm_key highway ref route_moto direction_source "
        + " ".join(FIELDS)
        + " length_m"
    )

    def attributes(e):
        return (
            [e.key, e.s, e.t, e.parent, e.history]
            + [e.tags.get(k, "") for k in columns.split()[5:-1]]
            + [e.g.length()]
        )

    layers = [
        make_layer(
            ds,
            "reviewed_edges",
            "LineString",
            columns,
            [(e.g, attributes(e)) for e in verified.values()],
            "length_m",
        ),
        points_layer(ds, "reviewed_nodes", nodes, "node degree edges", "degree"),
        io_view(ds, alt, io),
        points_layer(
            ds,
            "end_audit",
            ends,
            "parent side road_type kind candidate near_id gap_m angle_deg",
            "gap_m angle_deg",
        ),
        points_layer(
            ds,
            "review_queue",
            todo,
            "priority kind parent metres detail lon lat",
            "priority metres lon lat",
        ),
        points_layer(
            ds,
            "junction_moves",
            moves,
            "site parents decision tier gap_m move_m target_x target_y",
            "gap_m move_m target_x target_y",
        ),
    ]
    files = {
        "grade_audit": level_rows,
        "survey_regressions": regressions,
        "audit_log": logs,
        "review_queue": todo,
        "schema_audit": schema,
        "endpoint_audit": ends,
        "junction_transfers": moves,
        "directed_routes": proof_rows,
        "survey_comparison": scores,
        "reviewed_nodes": nodes,
    }
    summary = dict(
        source_ends_over_half_m=len(ends),
        near_misses=sum(r["gap_m"] is not None and r["gap_m"] <= 30 for r in ends),
        normalised_ids=sum(r["raw_osm_id"] != r["osm_key"] for r in schema),
        grade_splits=sum(t["decision"] == "SEPARATED" for t in level_rows),
        matched_shapes=sum(r["match"] in ("FORWARD", "REVERSED") for r in schema),
        class_or_tag_conflicts=sum(bool(r["conflict"]) for r in schema),
        unknown_direction=sum(r["direction_source"] == "UNKNOWN" for r in schema),
        approved_keys=sorted(approved_keys),
        reviewed_nodes=len(nodes),
        reviewed_edges=len(verified),
        reviewed_components=components(verified),
        baseline_components=components(separated),
        bridge_scenario_components=components(separated_trial),
        decision_rows=len(todo),
        transfer_decisions=dict(Counter(r["decision"] for r in moves)),
        planned_moves=dict(
            Counter(r["tier"] for r in moves if r["decision"] == "PROPOSED")
        ),
        survey_peak_m=max(peaks.values(), default=0),
        survey_segments_held=len(holds),
        survey_comparison=scores,
        directed_controls=[
            {k: v for k, v in r.items() if k != "edges"} for r in proof_rows
        ],
    )
    return layers, files, summary, verified, alt


def io_view(ds, alt, io):
    return ("survey_candidate", io.roads_layer(ds, alt, "survey_candidate"))
