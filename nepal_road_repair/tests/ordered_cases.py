"""Regression tests for alignment, coverage and motor graph checks. QGIS Python."""

from qgis.core import QgsApplication
import numpy as np
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nepal_road_repair import ordered as o, engine as en, survey as s

app = QgsApplication([], False)
app.initQgis()


def edge(k, a, b, coords, **kw):
    tags = dict(highway="primary", route_moto="1")
    tags.update(kw)
    return en.Edge(k, a, b, s.geom(coords), tags, [])


corr = s.Corridor("S", 1, [("test", [(0.0, 3.0), (400.0, 3.0)])])
hold = o.ranges("S_1:65-140", [corr])
for value in ["wrong:0-1", "S_1:140-65", "S_1:2-500", "S_1:50-70,S_1:65-68"]:
    try:
        o.ranges(value, [corr])
    except ValueError:
        pass
    else:
        raise AssertionError(value)
x = [(float(a), 0.0) for a in range(0, 251, 10)]
for coords in (x, x[::-1]):
    edge1 = edge("a", "a", "b", coords)
    trial, peak, mode = o.fit(corr, edge1, {(190.0, 0.0)}, 2.0, Counter(), {}, hold)
    pts = s.pts(trial)
    assert (
        mode == "CANDIDATE"
        and 1.0 < peak <= 2.0
        and pts[0] == coords[0]
        and pts[-1] == coords[-1]
    )
    assert (190.0, 0.0) in pts and all(
        abs(y) < 1e-8 for xx, y in pts if 65 <= xx <= 140
    )
    assert all(abs(y) <= 2 for xx, y in pts)
for flags in [
    dict(bridge="1"),
    dict(tunnel="yes"),
    dict(route_moto="0"),
    dict(locked="true"),
    dict(access="private"),
]:
    assert (
        o.fit(corr, edge("b", "a", "b", x, **flags), set(), 5.0, Counter(), {})[0]
        is None
    )
states = [
    (np.array([2 * i, 400 - 2 * i]), np.array([1.0, 0.5 if i % 2 else 1.5]))
    for i in range(30)
]
assert np.allclose(o.decode(states, 2, 1)[1], np.arange(0, 60, 2))
assert np.allclose(o.decode(states, 2, -1)[1], 400 - np.arange(0, 60, 2))
assert (
    o.decode([(np.array([0.0]), np.zeros(1)), (np.array([100.0]), np.zeros(1))], 4, 1)
    is None
)
parallel = s.Corridor(
    "H", 1, [("bend", [(0.0, 0.0), (250.0, 0.0), (250.0, 5.0), (0.0, 5.0)])]
)
amb = edge("w", "a", "b", [(x, 2.5) for x in range(0, 161, 10)])
assert o.fit(parallel, amb, set(), 5.8, Counter(), {})[0] is None
g = {
    "a": edge("a", "u", "v", [(0.0, 0.0), (40.0, 0.0)], oneway="yes"),
    "b": edge("b", "s", "t", [(130.0, 0.0), (140.0, 0.0)]),
}
assert sorted(a[0] for a in o.route_flags(g)) == ["MOTOR_ISLAND", "ONEWAY_CHECK"]
g["c"] = edge("c", "v", "u", [(40.0, 0.0), (0.0, 0.0)], oneway="yes")
assert [a[0] for a in o.route_flags(g)] == ["MOTOR_ISLAND"]
corr.roads = ["a"]
assert len(list(o.coverage([corr], g))) == 1
split = edge("a.001", "u", "v", [(0.0, 0.0), (40.0, 0.0)])
split.parent = "a"
assert len(list(o.coverage([corr], {"a.001": split}))) == 1
print(
    "PASS  forward/reverse, protected spans, locks, cap, continuity, competing bends, islands, one-way returns, coverage"
)
