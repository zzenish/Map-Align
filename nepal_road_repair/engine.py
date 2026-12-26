"""Deterministic road checks. No application state or input modification.
All geometry reaching this module is 2D in a local metric CRS.
SPDX-License-Identifier: GPL-3.0-or-later
"""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from math import hypot, isfinite

from qgis.core import (
    Qgis,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsSpatialIndex,
    QgsWkbTypes,
)

EPS = 0.001


def pt(p):
    return QgsGeometry.fromPointXY(p)


def line(ps):
    return QgsGeometry.fromPolylineXY(ps)


def dist(p, q):
    return hypot(p.x() - q.x(), p.y() - q.y())


def unit(p, q):
    d = dist(p, q)
    return ((q.x() - p.x()) / d, (q.y() - p.y()) / d) if d > 1e-8 else (0.0, 0.0)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def xykey(p):
    return "xy_%.6f_%.6f" % (p.x(), p.y())


def truth(v):
    return str(v).lower() not in ("", "no", "false", "0", "none", "null", "f", "n")


def clean(ps):
    x = []
    for p in ps:
        if not x or dist(x[-1], p) > 1e-7:
            x.append(p)
    return x


def crossing_points(geom):
    if geom.isEmpty():
        return []
    if geom.type() == Qgis.GeometryType.Point:
        return geom.asMultiPoint() if geom.isMultipart() else [geom.asPoint()]
    if QgsWkbTypes.flatType(geom.wkbType()) == Qgis.WkbType.GeometryCollection:
        return [p for part in geom.asGeometryCollection() for p in crossing_points(part)]
    return []


def seg(g, start, end):
    return QgsGeometry(g.constGet().curveSubstring(start, end)).asPolyline()


@dataclass
class Edge:
    key: str
    s: str
    t: str
    g: object
    tags: dict
    attrs: list
    parent: str = ""
    history: str = ""

    def __post_init__(self):
        if not self.parent:
            self.parent = self.key
        self.ends = (
            QgsPointXY(self.g.constGet().startPoint()),
            QgsPointXY(self.g.constGet().endPoint()),
        )
        self.ids = (self.s, self.t)
        self.bridge = truth(self.tags.get("bridge", ""))
        self.tunnel = truth(self.tags.get("tunnel", ""))
        z = self.tags.get("layer", "") or self.tags.get("level", "")
        self.level = z or ("1" if self.bridge else "-1" if self.tunnel else "")
        self.structure = self.bridge or self.tunnel or self.level not in ("", "0", "0.0")
        self.simple = self.g.isSimple()
        self.risk = (
            not self.simple
            or any(
                truth(self.tags.get(k, ""))
                for k in ("boundary", "barrier", "ford", "covered", "junction", "locked", "rr_lock")
            )
            or any(
                self.tags.get(k, "") not in ("", "yes", "permissive", "designated", "public")
                for k in ("access", "motor_vehicle", "motorcar")
            )
            or self.tags.get("highway", "")
            in (
                "steps",
                "proposed",
                "construction",
                "path",
                "footway",
                "cycleway",
                "motorway",
                "motorway_link",
            )
            or self.tags.get("highway", "").endswith("_link")
            or self.s == self.t
        )

    def side(self, p):
        return next((i for i, q in enumerate(self.ends) if dist(p, q) <= EPS), None)

    def direction(self, i):
        return unit(
            self.ends[i],
            self.g.interpolate(
                min(6, self.g.length() * 0.45)
                if i == 0
                else self.g.length() - min(6, self.g.length() * 0.45)
            ).asPoint(),
        )

    def move(self, i, p, n):
        ps = self.g.asPolyline()
        ps[-i] = p
        return replace(self, g=line(clean(ps)), s=self.s if i else n, t=n if i else self.t)


@dataclass
class Issue:
    code: str
    p: object
    edges: tuple
    reason: str
    value: object = None
    action: str = ""
    auto: bool = False
    data: dict = field(default_factory=dict)
    status: str = "Review"

    @property
    def keys(self):
        return tuple(e.key for e in self.edges)


class Network:
    def __init__(self, roads):
        self.roads = roads
        self.nodes = defaultdict(list)
        self.idx = QgsSpatialIndex()
        self.arr = []
        for e in sorted(roads.values(), key=lambda e: e.key):
            for i, n in enumerate(e.ids):
                self.nodes[n].append((e, i))
            f = QgsFeature()
            f.setId(len(self.arr))
            f.setGeometry(e.g)
            if not self.idx.addFeature(f):
                raise ValueError("Index failed on " + e.key)
            self.arr.append(e)

    def near(self, g, r):
        return [self.arr[j] for j in sorted(self.idx.intersects(g.boundingBox().buffered(r)))]

    def leaf(self, e, i):
        return len(self.nodes[e.ids[i]]) == 1

    def can_reach(self, node, targets, limit=250):
        # Protect local detours and near-parallel arms in a small adjacent subgraph.
        import heapq

        best = {node: 0}
        queue = [(0, node)]
        while queue:
            d, n = heapq.heappop(queue)
            if best[n] < d:
                continue
            if n in targets:
                return True
            for e, i in self.nodes[n]:
                t = e.ids[1 - i]
                dd = d + e.g.length()
                if dd <= limit and dd < best.get(t, float("inf")):
                    best[t] = dd
                    heapq.heappush(queue, (dd, t))
        return False


def compatible(a, b):
    return not (a.structure or b.structure or a.risk or b.risk)


def consent(e):
    return e.tags.get("rr_join", "") in ("yes", "true", "1")


def changes_crossings(net, e, g, exclude=()):
    for b in net.near(g, 0.01) + net.near(e.g, 0.01):
        if b.key == e.key or b.key in exclude:
            continue
        old = e.g.intersection(b.g)
        new = g.intersection(b.g)
        if old.lastError() or new.lastError():
            return True
        if old.isEmpty() and new.isEmpty():
            continue
        if old.isEmpty() != new.isEmpty() or not old.isGeosEqual(new):
            return True
    return False


def scan(roads, refs=None, radius=6.0, limit=2.0, cap=8.0, ends=False, progress=None):
    """Produce ordered candidates. Never mutate the geometry of an input edge."""
    net = Network(roads)
    issues = []
    refs = refs or {}

    def add(*a, **kw):
        issues.append(Issue(*a, **kw))

    for n, parts in sorted(net.nodes.items()):
        if len(parts) < 2:
            continue
        pairs = [e.ends[i] for e, i in parts]
        p = pairs[0]
        spread = max(dist(p, q) for q in pairs)
        group = tuple(e for e, i in parts)
        if spread > EPS:
            anchor = max(pairs, key=lambda r: sum(dist(r, q) <= EPS for q in pairs))
            bad = [(e, i) for e, i in parts if dist(e.ends[i], anchor) > EPS]
            if len(bad) == 1 and len(parts) >= 3:
                e, i = bad[0]
                gap = dist(e.ends[i], anchor)
                eligible = (
                    gap <= radius
                    and gap < 0.35 * e.g.length()
                    and all(not x.risk and not x.structure for x in group)
                )
                if eligible:
                    g = e.move(i, anchor, n).g
                    eligible = g.isSimple() and not changes_crossings(
                        net, e, g, {x.key for x in group}
                    )
                add(
                    "NODE_DRIFT",
                    e.ends[i],
                    (e,) + tuple(x for x in group if x != e),
                    "Same node ID. Two or more incident endpoints agree on the target."
                    if eligible
                    else "Shared ID has inconsistent coordinates. Check grade, export and orientation.",
                    gap,
                    "anchor" if eligible else "",
                    eligible,
                    dict(i=i, target=anchor),
                )
            else:
                add(
                    "NODE_DRIFT",
                    p,
                    group,
                    "Inconsistent endpoint positions for one graph ID. No reliable consensus.",
                    spread,
                )
            continue
        if len(parts) >= 3 and len({e.level or "0" for e, i in parts}) > 1:
            groups = defaultdict(list)
            for e, i in parts:
                groups[e.level or "0"].append((e, i))
            # At a normal abutment the bridge joins an approach. Do not disconnect it.
            straight = len(groups) == 2 and all(
                len(g) == 2 and dot(*[e.direction(i) for e, i in g]) < -0.86
                for g in groups.values()
            )
            structured = [
                g
                for g in groups.values()
                if all(e.bridge for e, i in g) or all(e.tunnel for e, i in g)
            ]
            ok = (
                straight
                and len(structured) == 1
                and "0" in groups
                and all(not x.risk for x in group)
                and all(not x.structure for x, i in groups["0"])
                and len(set(x.key for x in group)) == 4
            )
            if ok:
                primary = list(groups.values())
                ok = abs(dot(*[g[0][0].direction(g[0][1]) for g in primary])) < 0.88
            add(
                "LEVEL_NODE",
                p,
                group,
                "Two through roads share an ID at different levels. Separate the structure and retain both straight paths."
                if ok
                else "Mixed levels at a node. Check for a ramp or bridge approach.",
                None,
                "separate" if ok else "",
                ok,
                dict(node=n, members=structured[0] if ok else []),
            )
    # Components are undirected. A local crop cannot prove disconnection at national scale.
    seen = set()
    comps = []
    for start in sorted(net.nodes):
        if start in seen:
            continue
        todo = [start]
        seen.add(start)
        ids = set()
        while todo:
            n = todo.pop()
            for e, i in net.nodes[n]:
                ids.add(e.key)
                other = e.ids[1 - i]
                if other not in seen:
                    seen.add(other)
                    todo.append(other)
        comps.append(ids)
    for c in sorted(comps, key=len, reverse=True)[1:]:
        if any(truth(roads[k].tags.get("boundary", "")) for k in c):
            continue
        e = roads[min(c)]
        add(
            "ISLAND",
            e.ends[0],
            (e,),
            f"Component with {len(c)} edge(s) outside the largest component. Check the extract boundary and access.",
        )
    for j, e in enumerate(net.arr):
        if progress and j % 32 == 0:
            progress(j, len(net.arr))
        if not e.simple:
            add(
                "SELF_CROSS",
                e.ends[0],
                (e,),
                "Self-intersection. Check possible grade separation or tracing errors.",
            )
        if e.key in refs:
            ref = refs[e.key]
            ps = ref.asPolyline()
            if dist(ps[0], e.ends[0]) + dist(ps[-1], e.ends[1]) > dist(ps[-1], e.ends[0]) + dist(
                ps[0], e.ends[1]
            ):
                ps.reverse()
            delta = max(dist(ps[0], e.ends[0]), dist(ps[-1], e.ends[1]))
            d = e.g.hausdorffDistanceDensify(ref, 0.2)
            if d < 0 or not isfinite(d):
                raise ValueError("Could not measure " + e.key)
            if d > limit:
                ps[0], ps[-1] = e.ends
                alt = line(clean(ps))
                ok = (
                    delta <= min(0.5, limit)
                    and d <= cap
                    and not e.risk
                    and not e.structure
                    and alt.isSimple()
                    and 0.75 < alt.length() / e.g.length() < 1.30
                    and not changes_crossings(net, e, alt)
                )
                # Locate an actual high residual for the map marker.
                worst = max(
                    (
                        (pt(x).distance(b), x)
                        for a, b in ((ref, e.g), (e.g, ref))
                        for x in a.asPolyline()
                    ),
                    key=lambda t: t[0],
                )
                add(
                    "OFFSET",
                    worst[1],
                    (e,),
                    "Paired trusted line differs. Preserve the two existing graph endpoints."
                    if ok
                    else "Check pairing, accuracy, endpoints, displacement limit, new crossings or restrictions.",
                    d,
                    "realign" if ok else "",
                    ok,
                    dict(geom=alt),
                )
        for b in net.near(e.g, EPS):
            if b.key <= e.key or not e.g.intersects(b.g):
                continue
            g = e.g.intersection(b.g)
            if g.lastError():
                raise ValueError("Intersection failed at " + e.key)
            if g.length() > EPS:
                add(
                    "OVERLAP",
                    g.centroid().asPoint(),
                    (e, b),
                    "Shared linework. Check duplicate geometry or intentional shared use.",
                    g.length(),
                )
                continue
            points = crossing_points(g)
            for p in points:
                a1, a2 = e.side(p), b.side(p)
                if a1 is not None and a2 is not None and e.ids[a1] == b.ids[a2]:
                    continue
                if (e.level or "0") != (b.level or "0") and (e.structure or b.structure):
                    continue
                safe = compatible(e, b) and len(points) == 1 and not set(e.ids) & set(b.ids)
                if a1 is not None and a2 is not None:
                    if net.leaf(b, a2) and not net.leaf(e, a1):
                        x, y, i, h = b, e, a2, a1
                    else:
                        x, y, i, h = e, b, a1, a2
                    ok = safe and net.leaf(x, i) and not net.can_reach(x.ids[i], set(y.ids))
                    add(
                        "ID_BREAK",
                        p,
                        (x, y),
                        "Coincident endpoints with different IDs. Verify the intended transfer.",
                        0.0,
                        "connect" if ok else "",
                        ok and consent(x),
                        dict(i=i, target=p, end=h),
                    )
                    continue
                if a1 is not None or a2 is not None:
                    x, y, i = (e, b, a1) if a1 is not None else (b, e, a2)
                    ok = (
                        safe
                        and net.leaf(x, i)
                        and not net.can_reach(x.ids[i], set(y.ids))
                        and cut_ok(y, p)
                    )
                    add(
                        "T_JUNCTION",
                        p,
                        (x, y),
                        "End on a line without a shared endpoint. Confirm access and grade before splitting.",
                        0.0,
                        "connect" if ok else "",
                        ok and consent(x),
                        dict(i=i, target=p, end=None),
                    )
                    continue
                tails = []
                for x, y in ((e, b), (b, e)):
                    at = x.g.lineLocatePoint(pt(p))
                    for i, d in enumerate((at, x.g.length() - at)):
                        if EPS < d <= radius and net.leaf(x, i):
                            tails.append((d, x, y, i))
                if tails:
                    d, x, y, i = min(tails, key=lambda a: a[0])
                    ok = (
                        safe
                        and len(tails) == 1
                        and d < 0.35 * x.g.length()
                        and cut_ok(y, p)
                        and not net.can_reach(x.ids[i], set(y.ids))
                        and transverse(x, i, y, p)
                    )
                    if ok:
                        a = trimmed(x, i, p)
                        ok = not changes_crossings(net, x, a, [y.key])
                    add(
                        "OVERSHOOT",
                        p,
                        (x, y),
                        "Short tail beyond the crossing. Verify that it is not a driveway or continuing road.",
                        d,
                        "trim" if ok else "",
                        ok and consent(x),
                        dict(i=i, target=p, end=None),
                    )
                else:
                    ok = safe and cut_ok(e, p) and cut_ok(b, p)
                    add(
                        "CROSSING",
                        p,
                        (e, b),
                        "Lines cross without a common graph node. Confirm a legal at-grade junction.",
                        0.0,
                        "split" if ok else "",
                        ok and consent(e) and consent(b),
                    )
        # Keep one proposal per dangling endpoint. Competing targets stay review-only.
        for i, p in enumerate(e.ends):
            if not net.leaf(e, i):
                continue
            cand = []
            pg = pt(p)
            for b in net.near(pg, radius):
                if b.key == e.key or set(e.ids) & set(b.ids):
                    continue
                d = pg.distance(b.g)
                if d <= EPS or d > radius or e.g.intersects(b.g):
                    continue
                q = b.g.nearestPoint(pg).asPoint()
                cand.append((d, b, q))
            if not cand:
                if ends:
                    add(
                        "END",
                        p,
                        (e,),
                        "Degree-one end. Check access, closure and boundary. No connection assumed.",
                    )
                continue
            d, b, q = min(cand, key=lambda a: a[0])
            h = b.side(q)
            # Several segments meeting at one actual node are one target.
            unique = all(
                dist(r, q) < EPS
                and (
                    x.key == b.key
                    or (h is not None and x.side(r) is not None and x.ids[x.side(r)] == b.ids[h])
                )
                for _, x, r in cand
            )
            caution = ""
            if not unique:
                caution = "Competing target roads."
            elif not all(compatible(e, x) for _, x, _ in cand):
                caution = "Access, structure, boundary or shape protection."
            elif d > 0.35 * e.g.length():
                caution = "Gap too large for this stub."
            elif dot(e.direction(i), unit(p, q)) > -0.88:
                caution = "Heading inconsistent. Possible parallel road."
            elif h is None and (not transverse(e, i, b, q) or not cut_ok(b, q)):
                caution = "Possible parallel road or tiny split."
            elif net.can_reach(e.ids[i], set(b.ids)):
                caution = "A nearby path exists. Possible switchback."
            elif any(
                line([p, q]).intersects(x.g)
                for x in net.near(line([p, q]), EPS)
                if x != e and x.key not in {it[1].key for it in cand}
            ):
                caution = "Connector would cross another feature."
            add(
                "NEAR_END" if caution else "UNDERSHOOT",
                p,
                (e, b),
                caution or "End points toward a unique nearby road. Verify access and grade.",
                d,
                "" if caution else "extend",
                not caution and consent(e),
                dict(i=i, target=q, end=h),
            )
    # A single missing link often generates two reciprocal end-to-end alerts.
    # Prefer the authorised direction. Do not discard distinct sites between one pair.
    final = []
    links = {}
    for v in issues:
        if v.code == "UNDERSHOOT" and v.data.get("end") is not None:
            k = tuple(sorted((xykey(v.p), xykey(v.data["target"])))) + tuple(sorted(v.keys))
            if k in links:
                if v.auto and not final[links[k]].auto:
                    final[links[k]] = v
                continue
            links[k] = len(final)
        final.append(v)
    return final, len(comps)


def cut_ok(e, p):
    d = e.g.lineLocatePoint(pt(p))
    return 0.25 < d < e.g.length() - 0.25


def transverse(x, i, y, p):
    at = y.g.lineLocatePoint(pt(p))
    v = unit(
        y.g.interpolate(max(0, at - 1)).asPoint(),
        y.g.interpolate(min(y.g.length(), at + 1)).asPoint(),
    )
    return abs(dot(x.direction(i), v)) < 0.88


def trimmed(e, i, p):
    a = e.g.lineLocatePoint(pt(p))
    ps = seg(e.g, 0, a) if i else seg(e.g, a, e.g.length())
    ps[-i] = p
    return line(clean(ps))


def repair(roads, issues, chosen):
    """Apply a non-conflicting set of proposals to a new network. Never edit in place."""
    result = dict(roads)
    used = set()
    removed = set()
    edited_keys = set()
    network = Network(roads)
    node_names = set(network.nodes)
    edge_names = set(roads)

    def fresh(name, store):
        key = name
        j = 1
        while key in store:
            j += 1
            key = name + "_" + str(j)
        store.add(key)
        return key

    def split(e, p, n):
        at = e.g.lineLocatePoint(pt(p))
        a = seg(e.g, 0, at)
        b = seg(e.g, at, e.g.length())
        a[-1] = p
        b[0] = p
        return [
            replace(e, key=fresh(e.key + "~1", edge_names), t=n, g=line(clean(a))),
            replace(e, key=fresh(e.key + "~2", edge_names), s=n, g=line(clean(b))),
        ]

    def name(j):
        return fresh("rr_n" + str(j + 1), node_names)

    for j, v in enumerate(issues):
        v.status = "Review" if not v.action else "Not chosen"
    # Trusted cases take priority. Hold overlapping changes for a new scan.
    for j in sorted(chosen, key=lambda i: (not issues[i].auto, i)):
        v = issues[j]
        action = v.action
        if not action:
            continue
        if used.intersection(v.keys):
            v.status = "Conflict"
            continue
        x = v.edges[0]
        data = v.data
        old = [x]
        new = []
        p = v.p
        if action == "realign":
            new = [replace(x, g=data["geom"])]
        elif action == "anchor":
            i = data["i"]
            new = [x.move(i, data["target"], x.ids[i])]
        elif action == "separate":
            n = name(j)
            old = []
            new = []
            for e, i in data["members"]:
                old.append(e)
                new.append(replace(e, s=e.s if i else n, t=n if i else e.t))
        elif action == "split":
            y = v.edges[1]
            n = name(j)
            old = [x, y]
            new = split(x, p, n) + split(y, p, n)
        elif action in ("connect", "trim", "extend"):
            y = v.edges[1]
            i = data["i"]
            q = data["target"]
            h = data["end"]
            if h is None:
                n = x.ids[i]
                old.append(y)
                new += split(y, q, n)
            else:
                n = y.ids[h]
                q = y.ends[h]
            if action == "trim":
                g = trimmed(x, i, q)
            elif action == "extend":
                ps = x.g.asPolyline()
                g = line(clean(ps + [q] if i else [q] + ps))
            else:
                g = x.move(i, q, n).g
            new.append(replace(x, g=g, s=x.s if i else n, t=n if i else x.t))
        if not new or any(
            e.g.isEmpty()
            or e.g.length() < 0.05
            or not e.simple
            or not e.g.isGeosValid()
            or e.s == e.t
            for e in new
        ):
            v.status = "Rejected"
            continue
        # Check interactions with previous edits in this batch.
        bad = False
        for e in new:
            for k in removed:
                if e.g.intersects(roads[k].g):
                    bad = True
                    break
            for k in edited_keys:
                if e.g.intersects(result[k].g):
                    bad = True
                    break
            if bad:
                break
        if bad:
            v.status = "Conflict"
            continue
        used.update(v.keys)
        for e in old:
            del result[e.key]
            removed.add(e.key)
        for e in new:
            result[e.key] = replace(e, history=(e.history + " " + action).strip())
            edited_keys.add(e.key)
        v.status = "Applied"
    return result
