"""Local, directed length checks. No turn table or external router is required."""

from collections import defaultdict
from heapq import heappush, heappop
from . import engine as en, storage as io
from qgis.core import QgsGeometry


def graph(roads):
    adj = defaultdict(list)
    for k, e in roads.items():
        a = e.tags
        if (
            any(
                a.get(f, "") in ("no", "private", "customers", "agricultural", "forestry")
                for f in ("motorcar", "motor_vehicle", "access")
            )
            or en.truth(a.get("barrier", ""))
            or a.get("highway")
            in ("steps", "path", "pedestrian", "footway", "cycleway", "construction", "proposed")
        ):
            continue
        d = a.get("oneway", "") or ("yes" if a.get("junction") == "roundabout" else "")
        if d not in ("-1", "reverse"):
            adj[e.s].append((e.t, e.g.length(), k))
        if d not in ("1", "true", "yes"):
            adj[e.t].append((e.s, e.g.length(), k))
    return adj


def shortest(adj, start, end):
    heap = [(0.0, start)]
    dist = {start: 0.0}
    prev = {}
    while heap:
        d, n = heappop(heap)
        if n == end:
            path = []
            while n != start:
                n, key = prev[n]
                path.append(key)
            return d, path[::-1]
        if dist[n] < d:
            continue
        for v, w, k in adj.get(n, []):
            if d + w < dist.get(v, float("inf")):
                dist[v] = d + w
                prev[v] = (n, k)
                heappush(heap, (d + w, v))
    return None, []


def examples(roads, keys, maximum=48):
    links = defaultdict(set)
    for e in roads.values():
        links[e.s].add(e.t)
        links[e.t].add(e.s)
    pairs = []
    for k in sorted(keys) + sorted(roads):
        e = roads[k]
        a = next(iter(sorted(links[e.s] - {e.t})), e.s)
        b = next(iter(sorted(links[e.t] - {e.s})), e.t)
        if a == b:
            a, b = e.ids
        if a != b and (a, b) not in pairs:
            pairs.extend([(a, b), (b, a)])
        if len(pairs) >= maximum:
            break
    return pairs


def compare(before, after, pairs):
    g, h = graph(before), graph(after)
    results = []
    for a, b in pairs:
        d, first = shortest(g, a, b)
        z, last = shortest(h, a, b)
        state = (
            "DISCONNECTED"
            if z is None and d is not None
            else "OPENED"
            if z is not None and d is None
            else "NO_PATH"
            if d is None
            else "REROUTED"
            if first != last
            else "SAME_PATH"
        )
        results.append((a, b, d, z, state, first, last))
    return results


def layer(crs, before, after, pairs):
    nums = ("before_m", "after_m", "delta_m")
    l = io.mem(
        "MultiLineString",
        "route_checks",
        crs,
        io.fields("from_node to_node before_m after_m delta_m result phase edges", nums),
    )

    def generate():
        for a, b, d, z, state, first, last in compare(before, after, pairs):
            for phase, roads, seq in [("before", before, first), ("after", after, last)]:
                parts = [roads[k].g.asPolyline() for k in seq]
                yield (
                    QgsGeometry.fromMultiPolylineXY(parts) if parts else QgsGeometry(),
                    [
                        a,
                        b,
                        d,
                        z,
                        z - d if z is not None and d is not None else None,
                        state,
                        phase,
                        ",".join(seq),
                    ],
                )

    return io.populate(l, generate())
