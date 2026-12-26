"""Headless QGIS verification. Pass an empty output folder to retain the GeoPackages."""

import hashlib
import heapq
import json
import math
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base.parent))
from nepal_road_repair import storage as io
from nepal_road_repair.engine import Edge, Network, line, repair, replace, scan
from nepal_road_repair.window import sample
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsPointXY,
    QgsProject,
    QgsVectorLayer,
)


def dijkstra(roads, s):
    g = defaultdict(list)
    for e in roads.values():
        length = e.g.length()
        g[e.s].append((e.t, length))
        g[e.t].append((e.s, length))
    best = {s: 0}
    q = [(0, s)]
    while q:
        d, n = heapq.heappop(q)
        if d > best[n]:
            continue
        for t, length in g[n]:
            nd = d + length
            if nd < best.get(t, math.inf):
                best[t] = nd
                heapq.heappush(q, (nd, t))
    return best


def layer(path, name):
    l = QgsVectorLayer(str(path) + "|layername=" + name, name, "ogr")
    assert l.isValid()
    return l


def auto(roads, issues):
    return repair(roads, issues, [j for j, v in enumerate(issues) if v.auto])


def write_check(path, ds, output, issues, rem):
    io.export(path, ds, output, issues, rem)
    h = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        io.export(path, ds, output, issues, rem)
    except ValueError:
        pass
    else:
        raise AssertionError("overwrite not prevented")
    assert h == hashlib.sha256(path.read_bytes()).hexdigest()
    for k, records in [
        ("original", ds.edges),
        ("corrected", output),
        ("audit", issues),
        ("remaining", rem),
    ]:
        assert layer(path, k).featureCount() == len(records)
    saved = io.load(layer(path, "corrected")).edges
    assert set(output) == set(saved)
    for k, e in output.items():
        assert saved[k].ids == e.ids and saved[k].g.asWkb() == e.g.asWkb()
    return saved


def trials(out):
    xyz = QgsCoordinateReferenceSystem("EPSG:4326")
    facts = []
    expected = json.loads((base / "samples" / "known_faults.json").read_text())
    for key in ["Pipal", "Tansen", "Dhankuta", "Naubise"]:
        sample_file = base / "samples" / (key + ".geojson")
        raw_hash = hashlib.sha256(sample_file.read_bytes()).hexdigest()
        src = sample(key, False)[0]
        ds = io.load(src)
        issues, n = scan(ds.edges)
        unchanged = auto(ds.edges, issues)
        assert not any(i.status == "Applied" for i in issues)
        write_check(out / (key + "_OSM.gpkg"), ds, unchanged, issues, scan(unchanged)[0])
        stats = dict(
            site=key,
            sha256=raw_hash,
            utm=ds.crs.authid(),
            edges=len(ds.edges),
            km=round(sum(x.g.length() for x in ds.edges.values()) / 1000, 4),
            components=n,
            flags=dict(Counter(i.code for i in issues)),
            automatic=0,
        )
        tr = QgsCoordinateTransform(ds.crs, xyz, QgsProject.instance())
        stats["places"] = [
            dict(
                code=v.code,
                edges=v.keys,
                lon=round(tr.transform(v.p).x(), 7),
                lat=round(tr.transform(v.p).y(), 7),
                note=v.reason,
            )
            for v in issues
        ]
        before, ref = sample(key, True)
        training = io.load(before, ref=ref)
        alerts, k = scan(training.edges, training.refs)
        fixed = auto(training.edges, alerts)
        done = {v.code: v.keys[0] for v in alerts if v.status == "Applied"}
        assert done == {tp: record[0] for tp, record in expected[key].items()}
        rem, comp = scan(fixed, training.refs)
        assert n == comp and Counter(j.code for j in rem) == Counter(j.code for j in issues)
        assert not any(i.auto for i in rem)
        saved = write_check(out / (key + "_exercise.gpkg"), training, fixed, alerts, rem)
        assert (
            abs(
                sum(x.g.length() for x in ds.edges.values())
                - sum(x.g.length() for x in saved.values())
            )
            < 0.001
        )
        assert hashlib.sha256(sample_file.read_bytes()).hexdigest() == raw_hash
        nodes = Network(ds.edges).nodes
        assert not set(nodes) - set(Network(saved).nodes)
        # Compare every reachable baseline destination from 12 deterministic landmarks.
        checks = 0
        for start in sorted(nodes)[:: max(1, len(nodes) // 12)][:12]:
            original = dijkstra(ds.edges, start)
            now = dijkstra(saved, start)
            assert set(original) == set(now) & set(nodes)
            for dest, d in original.items():
                if dest != start:
                    assert abs(d - now[dest]) < 0.001
                    checks += 1
        stats["practice"] = dict(
            findings=len(alerts), applied=done, remaining=len(rem), path_comparisons=checks
        )
        facts.append(stats)
        print(key, stats["edges"], stats["km"], len(issues), stats["practice"])
    (out / "results.json").write_text(json.dumps(facts, indent=2), encoding="utf-8")
    print(
        "TOTAL undirected path comparisons:", sum(x["practice"]["path_comparisons"] for x in facts)
    )
    return facts


def safeguards(out):
    src, ref = sample("junctions", True)
    ds = io.load(src, ref=ref)
    issues, n = scan(ds.edges, ds.refs)
    fixed = auto(ds.edges, issues)
    assert sum(i.status == "Applied" for i in issues) == 6
    rem, n = scan(fixed, ds.refs)
    fixed = write_check(out / "junctions.gpkg", ds, fixed, issues, rem)
    for a, b, was, now in [
        ("As", "At", 1, 1),
        ("Bn", "Be", 0, 1),
        ("Cn", "Cw", 0, 1),
        ("Dn", "De", 0, 1),
        ("En", "Ee", 1, 0),
        ("Ew", "Ee", 1, 1),
        ("En", "Es", 1, 1),
        ("Fn", "Fw", 0, 0),
        ("Gw", "Ge", 0, 1),
        ("Hn", "He", 0, 0),
        ("Iw", "Ie", 1, 1),
    ]:
        assert (b in dijkstra(ds.edges, a)) == was and (b in dijkstra(fixed, a)) == now
    assert dijkstra(fixed, "Iw")["Ie"] > 98
    assert all(not a.action for a in rem if a.keys[0][0] in ("H", "I"))
    assert io.detect(layer(out / "junctions.gpkg", "corrected")) == ("rr_id", "rr_from", "rr_to")
    try:
        io.load(src, ("src", "src", "dst"))
    except ValueError:
        pass
    else:
        raise AssertionError("duplicate fields")

    def ed(key, src, dst, arr, tags={}):
        return Edge(key, src, dst, line([QgsPointXY(x, y) for x, y in arr]), tags, [])

    a = ed("m", "w", "e", [(-20, 0), (20, 0)])
    b = ed("b", "n", "b", [(0, 23), (0, 3)])
    c = ed("c", "q", "c", [(12, 25), (12, 2)])
    road = {"m": a, "b": b, "c": c}
    alerts, _ = scan(road)
    assert len([v for v in alerts if v.action == "extend"]) == 2
    assert not any(v.auto for v in alerts)
    change = repair(road, alerts, [j for j, v in enumerate(alerts) if v.action])
    assert Counter(v.status for v in alerts)["Conflict"] == 1
    assert sum(v.status == "Applied" for v in alerts) == 1
    assert len(change) == 4
    for tag in (
        {"barrier": "yes"},
        {"access": "private"},
        {"tunnel": "yes"},
        {"boundary": "yes"},
        {"rr_lock": "yes"},
    ):
        protected = replace(b, tags=tag)
        assert not any(z.action for z in scan({"m": a, "b": protected})[0])
    cross = ed("x", "v", "d", [(0, 20), (0, -20)])
    assert all(not v.auto for v in scan({"m": a, "x": cross})[0])
    # Reversed reference order, excessive shift, and intersections introduced by a proposed move.
    ref1 = line([QgsPointXY(20, 0), QgsPointXY(0, 4), QgsPointXY(-20, 0)])
    assert any(v.auto for v in scan({"m": a}, {"m": ref1})[0])
    assert not any(v.auto for v in scan({"m": a}, {"m": ref1}, cap=3)[0])
    assert not any(v.auto for v in scan({"m": a, "b": b}, {"m": ref1})[0])
    print(
        "PASS: six junction-lab fixes, eleven path checks, protected ends, conflicting edits, field guards and reversed references."
    )


if __name__ == "__main__":
    app = QgsApplication([], False)
    app.initQgis()
    print("QGIS", Qgis.QGIS_VERSION)
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tmp)
        dest.mkdir(exist_ok=True, parents=True)
        trials(dest)
        safeguards(dest)
