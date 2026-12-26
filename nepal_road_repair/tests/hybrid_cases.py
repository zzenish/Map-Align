"""Test false bridges, one-way arcs, class caps, endpoint faults and grade splits."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from types import SimpleNamespace
from dataclasses import replace
from qgis.core import QgsApplication
from nepal_road_repair import hybrid as h, survey as s, engine as en

app = QgsApplication([], False)
app.initQgis()


def edge(k, pts, **kw):
    g = s.geom(pts)
    t = {"ref": "P1", "highway": "primary", "route_moto": "1", **kw}
    return en.Edge(
        k, en.xykey(g.asPolyline()[0]), en.xykey(g.asPolyline()[-1]), g, t, []
    )


def bridge_dir(roads, g, tag=None, node=None):
    ev = SimpleNamespace(
        ways={
            "87": {
                "nodes": [1, 2],
                "tags": {"highway": "primary", "bridge": "yes", **(tag or {})},
            }
        },
        tags={"1": node or {}},
    )
    return h.check_bridge(g, dict(parents="a|b", osm="87"), ev, roads, {"a": c, "b": c})


c = s.Corridor("P1", 1, [("a", [(0, 0), (150, 0)])])
a = edge("a", [(0, 0), (50, 0)])
b = edge("b", [(92, 0), (150, 0)])
g = s.geom([(50, 0), (92, 0)])
edges = {"a": a, "b": b}
assert not bridge_dir(edges, g)
for tag in [
    {"access": "private"},
    {"barrier": "gate"},
    {"highway": "secondary"},
    {"oneway:motor_vehicle": "yes"},
    {"access:conditional": "yes @ (Mo-Fr)"},
    {"tunnel": "yes"},
]:
    assert bridge_dir(edges, g, tag)
assert bridge_dir(edges, g, node={"barrier": "gate"})
assert bridge_dir({"a": edge("a", [(50, 50), (50, 0)]), "b": b}, g)
assert bridge_dir(edges, s.geom([(50, 0), (71, 9), (92, 0)]))
assert bridge_dir(edges, s.geom([(50, 0), (111, 0)]))
assert not set(h.approved(edges, edges, [], "")).difference(edges)
try:
    h.approved(edges, edges, [], "87")
except ValueError:
    pass
else:
    raise AssertionError("Unproven bridge passed")
print(
    "PASS. Class, heading, access, tunnel, survey excursion, length and explicit bridge evidence."
)
cross = [
    edge("l", [(-20, 0), (0, 0)]),
    edge("r", [(0, 0), (20, 0)]),
    edge("t", [(0, 20), (0, 0)], bridge="1"),
    edge("b", [(0, 0), (0, -20)], bridge="1"),
]
sep, log = h.split_levels({e.key: e for e in cross})
assert len(log) == 1 and log[0]["decision"] == "SEPARATED"
assert (
    sep["t"].t == sep["b"].s and sep["l"].t == sep["r"].s and sep["l"].t != sep["t"].t
)
assert not h.split_levels({e.key: e for e in cross[:2]})[1]
assert h.split_levels({e.key: e for e in cross[:3]})[1][0]["decision"] == "CHECK_LEVEL"
for ow in ("yes", "-1"):
    ax = replace(a, tags=dict(a.tags, oneway=ow))
    adj = h.directed({"a": ax})
    assert bool(adj.get(a.s)) == (ow == "yes") and bool(adj.get(a.t)) == (ow == "-1")
assert not h.directed({"a": replace(a, tags=dict(a.tags, highway="path"))})
assert not h.directed({"a": replace(a, tags=dict(a.tags, access="private"))})
assert not h.directed({"a": replace(a, tags=dict(a.tags, route_moto="0"))})
print(
    "PASS. Four-arm grade separation, ramp hold, reversed directions, footpaths, private and nonmotor exclusions."
)
ev = SimpleNamespace(geo=SimpleNamespace(transform=lambda p: p))
ends = h.endpoint_audit(
    {"a": a, "near": edge("near", [(58, -20), (58, 20)])}, [], ev, lambda *v: None
)
assert any(z["kind"] == "POSSIBLE_UNDERSHOOT" for z in ends)
ends = h.endpoint_audit(
    {"a": a, "near": edge("near", [(46, -20), (46, 20)])}, [], ev, lambda *v: None
)
assert any(z["kind"] == "POSSIBLE_OVERSHOOT" for z in ends)
assert [h.tier(x) for x in [5.8, 5.801, 30, 30.001]] == ["A", "B", "B", "C"]
assert h.crossing_conflicts(edges, {"a": edge("a", [(0, 0), (114, 0)]), "b": b}, {})
print("PASS. Stub, short end, exact tier boundaries and unintended crossing rejection.")
