"""Shared vertex corroboration, grade controls, tentative missing links and route probes."""

from collections import defaultdict
from dataclasses import replace
import itertools, json, math, re
from pathlib import Path
import xml.etree.ElementTree as ET
import numpy as np
from qgis.core import (
    QgsPointXY,
    QgsProject,
    QgsCoordinateTransform,
    QgsCoordinateReferenceSystem,
)
from . import engine as en, routes, survey as s

BUNDLED = Path(__file__).parent / "samples" / "baitadi_osm.json"


def normalize_id(v):
    return re.sub(r"\.0+$", "", v.strip())


def vertices(edges):
    bypoint = defaultdict(list)
    for k, e in edges.items():
        coords = s.pts(e.g)
        for i, p in enumerate(coords):
            bypoint[p].append((k, i, i == 0 or i == len(coords) - 1))
    return bypoint


def xml_snapshot(path):
    loc = {}
    ways = {}
    attributes = {}
    with path.open("rb") as f:
        previous = b""
        for chunk in iter(lambda: f.read(65536), b""):
            if b"<!DOCTYPE" in previous + chunk or b"\x00" in chunk:
                raise ValueError("Supply plain OSM XML without a DTD.")
            previous = chunk[-12:]
    for event, e in ET.iterparse(path, events=("end",)):
        if e.tag not in ("node", "way", "relation"):
            continue
        tags = {v.get("k"): v.get("v") for v in e.findall("tag")}
        key = e.get("id")
        if e.tag == "node":
            loc[key] = float(e.get("lon")), float(e.get("lat"))
            if tags:
                attributes[key] = tags
        elif e.tag == "way" and tags.get("highway"):
            ways[key] = dict(
                nodes=[int(n.get("ref")) for n in e.findall("nd")], tags=tags
            )
        e.clear()
    if not ways or not loc:
        raise ValueError("OSM file has no highway ways or node coordinates.")
    return loc, ways, attributes


class Evidence:
    def __init__(self, path, ds):
        self.source = Path(path) if path else BUNDLED
        if self.source.stat().st_size > 80 * 1024**2:
            raise ValueError("Export a smaller local OSM evidence file.")
        if self.source.suffix.lower() == ".json":
            loc, self.ways, self.tags = json.loads(
                self.source.read_text(encoding="utf8")
            )
        else:
            loc, self.ways, self.tags = xml_snapshot(self.source)
        self.metric = QgsCoordinateTransform(
            QgsCoordinateReferenceSystem("EPSG:4326"), ds.crs, QgsProject.instance()
        )
        self.geo = QgsCoordinateTransform(
            ds.crs, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance()
        )
        self.db = {}
        self.ids = {
            k: normalize_id(e.tags.get("osm_id", "")) for k, e in ds.edges.items()
        }
        self.found = sum(v in self.ways for v in self.ids.values())
        if self.found:
            for k, p in loc.items():
                q = self.metric.transform(float(p[0]), float(p[1]))
                self.db[int(k)] = (q.x(), q.y())
        self.node_sets = {
            k: set(self.ways[k]["nodes"])
            for k in set(self.ids.values())
            if k in self.ways
        }

    def matches(self, k, p):
        return [
            i
            for i in self.node_sets.get(self.ids[k], ())
            if i in self.db and math.dist(self.db[i], p) < 0.10
        ]

    def junctions(self, bypoint, ds):
        self.sites = []
        self.cuts = defaultdict(set)
        self.ends = {}
        for p, rows in sorted(bypoint.items()):
            if len(rows) == 1 and rows[0][2]:
                k = rows[0][0]
                for n in self.matches(k, p):
                    self.ends[n] = (k, p)
            if len(rows) < 2 or all(terminal for k, i, terminal in rows):
                continue
            keys = [k for k, i, t in rows]
            es = [ds.edges[k] for k in keys]
            matched = set.intersection(*(set(self.matches(k, p)) for k in keys))
            wt = [self.ways.get(self.ids[k], {}).get("tags", {}) for k in keys]
            nt = [self.tags.get(str(n), {}) for n in matched]
            node = str(next(iter(matched))) if len(matched) == 1 else ""
            if any(e.structure for e in es):
                action = "NO_TURN"
                reason = "Keep separate. A bridge, tunnel or level tag is present."
            elif len(set(keys)) != len(rows) or any(
                not e.simple
                or e.s == e.t
                or any(
                    en.truth(e.tags.get(tag, ""))
                    for tag in (
                        "rr_lock",
                        "boundary",
                        "locked",
                        "barrier",
                        "ford",
                        "junction",
                        "covered",
                    )
                )
                or any(
                    e.tags.get(tag, "")
                    not in ("", "yes", "designated", "public", "permissive")
                    for tag in ("access", "motorcar", "motor_vehicle")
                )
                for e in es
            ):
                action = "CHECK_SITE"
                reason = "Repeated geometry, access restriction or locked parent."
            elif any("barrier" in tags for tags in wt + nt):
                action = "CHECK_GATE"
                reason = "A barrier or gate needs an access decision."
            elif any(
                any(
                    tag in z
                    for tag in (
                        "layer",
                        "bridge",
                        "tunnel",
                        "access",
                        "ford",
                        "level",
                        "covered",
                    )
                )
                or z.get("motor_vehicle") in ("private", "no")
                for z in wt + nt
            ):
                action = "CHECK_SITE"
                reason = "Check the OSM grade or access tags."
            elif not node or len({self.ids[k] for k in keys}) != len(keys):
                action = "CHECK_SITE"
                reason = "No unique common OSM node at this shared coordinate."
            elif any(
                min(
                    e.g.lineLocatePoint(en.pt(QgsPointXY(*p))),
                    e.g.length() - e.g.lineLocatePoint(en.pt(QgsPointXY(*p))),
                )
                < 0.25
                for e, (k, i, t) in zip(es, rows)
                if not t
            ):
                action = "CHECK_SITE"
                reason = "Splitting creates a very short segment."
            else:
                action = "SPLIT"
                reason = "Coincident vertex and common OSM node. Source routing flags retained."
                for k, i, t in rows:
                    if not t:
                        self.cuts[k].add(p)
            q = self.geo.transform(*p)
            self.sites.append(
                dict(
                    site="J%03d" % (len(self.sites) + 1),
                    decision=action,
                    form="T" if any(t for k, i, t in rows) else "X",
                    parents="|".join(keys),
                    osm_node=node,
                    x=p[0],
                    y=p[1],
                    lon=q.x(),
                    lat=q.y(),
                    reason=reason,
                )
            )
        return self.sites

    def split(self, edges):
        result = {}
        for k, e in edges.items():
            xy = s.pts(e.g)
            marks = [j for j, p in enumerate(xy) if p in self.cuts[k]]
            if len(marks) != len(self.cuts[k]):
                raise ValueError("Missing split point on " + k)
            marks = [0] + marks + [len(xy) - 1]
            total = 0
            for j, (a, b) in enumerate(zip(marks, marks[1:]), 1):
                key = k + ".%03d" % j
                g = s.geom(xy[a : b + 1])
                u = en.xykey(QgsPointXY(*xy[a]))
                v = en.xykey(QgsPointXY(*xy[b]))
                if len(marks) > 2 and (g.length() < 0.05 or u == v or not g.isSimple()):
                    raise ValueError("Unsafe split on " + k)
                total += g.length()
                result[key] = replace(
                    e,
                    key=key,
                    parent=k,
                    g=g,
                    s=u,
                    t=v,
                    history=e.history + (" SPLIT" if len(marks) > 2 else ""),
                )
            if abs(total - e.g.length()) > 1e-5:
                raise ValueError("Split length check failed on " + k)
        return result

    def gaps(self, edges, corridors, ds):
        """Collect outside ways only when incident nodes match this input, never by proximity alone."""
        if not self.found:
            return []
        byroad = {k: c for c in corridors for k in c.roads}
        existing = set(self.ids.values())
        net = en.Network(edges)
        suggestions = []
        used = set()
        for uid, w in self.ways.items():
            if uid in existing:
                continue
            ns = w["nodes"]
            tags = w["tags"]
            ref = s.code(tags.get("ref", ""))
            hits = [(i, n) for i, n in enumerate(ns) if n in self.ends]
            if not hits:
                continue
            pairs = list(zip(hits, hits[1:]))
            if len(hits) == 1 and len(ns) > 1:
                i, n = hits[0]
                k, p = self.ends[n]
                c = byroad.get(k)
                if c is None or ref != c.ref or i not in (0, len(ns) - 1):
                    continue
                chain = ns if i == 0 else ns[::-1]
                if not all(z in self.db for z in chain):
                    continue
                points = [p] + [self.db[z] for z in chain[1:]]
                g = s.geom(points)
                if not g.isSimple() or not 1 < g.length() <= 5000:
                    continue
                if np.median(c.idx.distance(np.array(points))) > 30:
                    continue
                suggestions.append(
                    (
                        g,
                        dict(
                            key="osm_" + uid,
                            parents=k,
                            action="CHECK_LIMIT",
                            osm=uid,
                            road_type=tags.get("highway", ""),
                            ref=ref,
                            length_m=g.length(),
                            note="Possible continuation beyond sample. Verify extent and access. Excluded.",
                        ),
                    )
                )
            for j, ((i, n), (end, m)) in enumerate(pairs):
                (a, p), (b, q) = self.ends[n], self.ends[m]
                if a == b or p == q or not all(z in self.db for z in ns[i : end + 1]):
                    continue
                g = s.geom([p] + [self.db[z] for z in ns[i + 1 : end]] + [q])
                if not g.isSimple() or not 0.5 < g.length() <= 5000:
                    continue
                action = "CHECK_SIDE"
                why = "One OSM way joins two open ends. Verify current geometry and access. Excluded."
                c = byroad.get(a)
                is_bridge = en.truth(tags.get("bridge", ""))
                if is_bridge:
                    action = "CHECK_BRIDGE"
                    why = "Bridge evidence needs manual review. Excluded."
                if (
                    is_bridge
                    and c
                    and c is byroad.get(b)
                    and ref == c.ref
                    and g.length() <= 250
                    and not used.intersection((n, m))
                    and all(motor(edges[k]) and not edges[k].structure for k in (a, b))
                    and not any(
                        tags.get(k) in ("no", "private", "restricted")
                        for k in ("motorcar", "motor_vehicle", "access")
                    )
                    and tags.get("oneway", "no") in ("no", "false", "0")
                    and not any(
                        self.tags.get(str(z), {}).get("barrier")
                        for z in ns[i : end + 1]
                    )
                ):
                    crosses = {
                        e.key: g.intersection(e.g)
                        for e in net.near(g, 0.01)
                        if e.g.intersects(g)
                    }
                    ps = s.pts(g)
                    xx = np.array(ps)
                    probes = s.interp(
                        xx,
                        s.chainage(xx),
                        np.linspace(0, g.length(), 2 + math.ceil(g.length())),
                    )
                    if (
                        set(crosses) == {a, b}
                        and crosses[a].isGeosEqual(en.pt(QgsPointXY(*p)))
                        and crosses[b].isGeosEqual(en.pt(QgsPointXY(*q)))
                        and max(c.idx.distance(probes)) <= 6
                        and not any(
                            g.intersects(v)
                            for v, d in suggestions
                            if d["action"] == "BRIDGE_TRIAL"
                        )
                    ):
                        action = "BRIDGE_TRIAL"
                        why = "Both ends, bridge tag and survey agree. Trial assumes two-way access. Check inventory."
                        used.update([n, m])
                key = "osm_" + uid + ("_" + str(j + 1) if len(pairs) > 1 else "")
                suggestions.append(
                    (
                        g,
                        dict(
                            key=key,
                            parents=a + "|" + b,
                            action=action,
                            osm=uid,
                            road_type=tags.get("highway", ""),
                            ref=ref,
                            length_m=g.length(),
                            note=why,
                        ),
                    )
                )
        return suggestions


def motor(e):
    return e.tags.get("route_moto", "") in ("1", "yes", "true", "1.0") or e.history in (
        "TRIAL_ONLY",
        "REVIEWED_BRIDGE",
    )


def trial_copy(ds, network, leads, ev=None):
    result = network.copy()
    for g, info in leads:
        if info["action"] != "BRIDGE_TRIAL":
            continue
        k = info["key"]
        ps = g.asPolyline()
        values = {
            "osm_id": info["osm"],
            "bridge": 1,
            "osm_type": info["road_type"],
            "ref": info["ref"],
        }
        tags = dict(ev.ways[info["osm"]]["tags"]) if ev else {}
        for field, value in (
            ("route_moto", 1),
            ("layer", tags.get("layer")),
            ("oneway", 0),
        ):
            if value is not None:
                values[field] = value
        tags.update(
            bridge="1",
            highway=info["road_type"],
            ref=info["ref"],
            osm_key=info["osm"],
            route_moto="1",
            direction_source="ASSUMED",
        )
        result[k] = en.Edge(
            k,
            en.xykey(ps[0]),
            en.xykey(ps[-1]),
            g,
            tags,
            [values.get(n.lower()) for n in ds.fields.names()],
            k,
            "TRIAL_ONLY",
        )
    return result


def route_tests(cs, source, network, trial, leads):
    controls = []
    pairs = []
    checks = []
    for c in cs:
        keys = set(c.roads + c.connectors)
        if not keys:
            continue
        coords = {
            n: p
            for k in keys
            for n, p in zip(source[k].ids, source[k].ends)
            if motor(source[k])
        }
        if len(coords) < 2:
            continue
        z = c.idx.project(np.array([(p.x(), p.y()) for p in coords.values()]))[0]
        stations = dict(zip(coords, z))
        wanted = [0, c.d[-1]] + [c.d[i] for _, i, j in c.links[1:]]
        chosen = {
            min(stations, key=lambda v: (abs(stations[v] - u), v)) for u in wanted
        }
        # Derive control points from the input, so withholding external bridge
        # evidence cannot quietly shrink the set of route tests.
        occurrences = defaultdict(int)
        for k in keys:
            if motor(source[k]):
                for node in source[k].ids:
                    occurrences[node] += 1
        chosen.update(node for node, n in occurrences.items() if n == 1)
        bridges = {
            d["key"]
            for g, d in leads
            if d["action"] == "BRIDGE_TRIAL" and set(d["parents"].split("|")) <= keys
        }
        for k in bridges:
            chosen.update(trial[k].ids)
        chosen = sorted(chosen, key=lambda n: (stations[n], n))
        if len(chosen) > 16:
            chosen = [chosen[i] for i in np.linspace(0, len(chosen) - 1, 16, dtype=int)]
        controls.extend(
            (coords[n], c.name, str(i + 1), n) for i, n in enumerate(chosen)
        )
        before = {k: e for k, e in network.items() if e.parent in keys and motor(e)}
        after = {**before, **{k: trial[k] for k in bridges}}
        tests = list(itertools.combinations(chosen, 2))
        if any(
            e.tags.get("oneway", "") in ("yes", "1", "true", "-1", "reverse")
            for e in before.values()
        ):
            tests += [(b, a) for a, b in tests]
        for a, b, old, new, status, first, last in routes.compare(before, after, tests):
            pairs.append(
                dict(
                    corridor=c.name,
                    from_node=a,
                    to_node=b,
                    before_m=old,
                    trial_m=new,
                    result=status,
                )
            )
            for phase, net, seq in [
                ("network", before, first),
                ("bridge_test", after, last),
            ]:
                checks.append(
                    (
                        [net[k].g.asPolyline() for k in seq],
                        [c.name, a, b, old, new, status, phase, ",".join(seq)],
                    )
                )
    return controls, pairs, checks


def reachability(source, network):
    before = {k: e for k, e in source.items() if motor(e)}
    after = {k: e for k, e in network.items() if motor(e)}
    nodes = sorted({v for e in before.values() for v in e.ids})
    if len(nodes) > 80:
        nodes = [nodes[i] for i in np.linspace(0, len(nodes) - 1, 80, dtype=int)]
    pairs = list(itertools.combinations(nodes, 2))
    if any(
        e.tags.get("oneway", "") in ("yes", "1", "true", "-1", "reverse")
        for e in before.values()
    ):
        pairs += [(b, a) for a, b in pairs]
    data = []

    def distances(adj, node):
        from heapq import heappop, heappush

        work = [(0.0, node)]
        dist = {node: 0.0}
        while work:
            d, u = heappop(work)
            if d != dist[u]:
                continue
            for v, w, k in adj.get(u, ()):
                if d + w < dist.get(v, math.inf):
                    dist[v] = d + w
                    heappush(work, (d + w, v))
        return dist

    old, new = routes.graph(before), routes.graph(after)
    targets = defaultdict(list)
    for a, b in pairs:
        targets[a].append(b)
    for u, others in targets.items():
        orig = distances(old, u)
        now = distances(new, u)
        for v in others:
            if v in orig and v not in now:
                raise ValueError(
                    "A reachable motor pair became disconnected. No files committed."
                )
            state = (
                "NO_PATH"
                if v not in now
                else ("OPENED" if v not in orig else "REACHABLE")
            )
            data.append(
                dict(
                    from_node=u,
                    to_node=v,
                    source_m=orig.get(v),
                    network_m=now.get(v),
                    result=state,
                )
            )
    return data
