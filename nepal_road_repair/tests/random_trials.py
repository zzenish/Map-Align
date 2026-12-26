"""Reproducible random fault injections on four unmodified OSM extracts.
No fault locations are filtered based on detection results. One fault per run.
Run with a standalone Python interpreter configured for PyQGIS.
"""

import os
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base.parent))
from nepal_road_repair import storage
from nepal_road_repair.engine import (
    Network,
    dist,
    line,
    repair,
    replace,
    scan,
    seg,
    unit,
)
from qgis.core import QgsApplication, QgsPointXY, QgsVectorLayer


def experiment(ds, seed):
    rng = random.Random(seed)
    net = Network(ds.edges)
    branches = []
    bends = []
    caps = []
    for e in net.arr:
        for i, n in enumerate(e.ids):
            if len(net.nodes[n]) >= 3 and e.g.length() > 15:
                branches.append((e, i))
        ps = e.g.asPolyline()
        if len(ps) > 2 and e.g.length() > 40:
            bends.append((e, len(ps) // 2))
        d = 0
        sites = []
        for p, q in zip(ps, ps[1:]):
            le = dist(p, q)
            m = d + le / 2
            d += le
            if le >= 10 and min(m, e.g.length() - m) >= 17:
                sites.append(m)
        if sites:
            caps.append((e, sites[len(sites) // 2]))
    counts = defaultdict(Counter)
    for typ, pool in [("NODE_DRIFT", branches), ("OFFSET", bends), ("UNDERSHOOT", caps)]:
        for x, i in rng.sample(pool, 25):
            edges = dict(ds.edges)
            refs = {}
            trial = counts[typ]
            trial["trials"] += 1
            if typ == "NODE_DRIFT":
                p = x.ends[i]
                dx, dy = x.direction(i)
                edges[x.key] = x.move(i, QgsPointXY(p.x() + 1.5 * dx, p.y() + 1.5 * dy), x.ids[i])
            elif typ == "OFFSET":
                ps = x.g.asPolyline()
                p = ps[i]
                u, v = unit(ps[i - 1], ps[i + 1])
                ps[i] = QgsPointXY(p.x() - 4 * v, p.y() + 4 * u)
                edges[x.key] = replace(x, g=line(ps))
                refs[x.key] = x.g
            else:
                edges[x.key] = replace(x, t="fault_A", g=line(seg(x.g, 0, i - 3)))
                edges["fault_B"] = replace(
                    x, key="fault_B", s="fault_B", g=line(seg(x.g, i, x.g.length()))
                )
            issues, _ = scan(edges, refs)
            match = [
                (j, v)
                for j, v in enumerate(issues)
                if x.key in v.keys
                and (v.code == typ or (typ == "UNDERSHOOT" and v.code == "NEAR_END"))
            ]
            if match:
                trial["flagged"] += 1
            chosen = [j for j, v in enumerate(issues) if v.auto]
            trial["preselected"] += int(any(j in chosen for j, v in match))
            if typ == "UNDERSHOOT":
                # Model an editor authorising the known gap only if the detector permits it.
                chosen.extend(
                    j
                    for j, v in match
                    if v.action == "extend" and "fault_B" in v.keys and j not in chosen
                )
            out = repair(edges, issues, chosen)
            if not any(v.status == "Applied" for _, v in match):
                continue
            trial["applied"] += 1
            if typ == "UNDERSHOOT":
                a, b = out[x.key], out["fault_B"]
                good = (
                    a.t == b.s
                    and a.s == x.s
                    and b.t == x.t
                    and dist(a.ends[1], b.ends[0]) < 0.001
                    and abs(a.g.length() + b.g.length() - x.g.length()) < 0.001
                    and line(a.g.asPolyline() + b.g.asPolyline()[1:]).hausdorffDistance(x.g) < 0.001
                )
            else:
                good = out[x.key].g.hausdorffDistance(x.g) < 0.001 and out[x.key].ids == x.ids
            trial["restored"] += int(good)
    return counts


if __name__ == "__main__":
    app = QgsApplication([], False)
    app.initQgis()
    total = defaultdict(Counter)
    print("site,type,eligible_trials,flagged,preselected,applied,restored_to_1mm")
    for site in ("Pipal", "Dhankuta", "Naubise", "Tansen"):
        layer = QgsVectorLayer(str(base / "samples" / (site + ".geojson")), site, "ogr")
        rows = experiment(storage.load(layer), 20261224)
        for k, c in rows.items():
            total[k].update(c)
            print(
                site,
                k,
                *[c[a] for a in ("trials", "flagged", "preselected", "applied", "restored")],
                sep=",",
                flush=True,
            )
    for k, c in total.items():
        print(
            "TOTAL",
            k,
            *[c[a] for a in ("trials", "flagged", "preselected", "applied", "restored")],
            sep=",",
        )
