"""Regression tests for trajectory voting, OSM comparison, route checks and tile export."""

import os, sys, tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsPointXY, QgsFields
from nepal_road_repair import engine as en, storage as io, jobs, routes, fusion

app = QgsApplication([], False)
app.initQgis()
crs = QgsCoordinateReferenceSystem("EPSG:32645")


def line(*xy):
    return en.line([QgsPointXY(352000 + x, 3070000 + y) for x, y in xy])


def layer(name, lines):
    return io.populate(io.mem("LineString", name, crs, io.fields("trip_id")), lines)


e = en.Edge("e", "a", "b", line((0, 0), (200, 0)), {"oneway": "yes"}, [])
d = io.Dataset({"e": e}, QgsFields(), crs, {}, "road", ("", "", ""))
tracks = [
    (line(*[(x, y) for x in range(0, 201, 15)]), [str(j)])
    for j, y in enumerate([3.0, 3.2, 3.5, 10.9])
]
repeats = layer("duplicate", [(tracks[0][0], [str(j)]) for j in range(5)])
assert not fusion.Run(d, gps=repeats).proposals
gps = layer("gps", tracks)
osm = layer("reference", [(line((10, 3), (190, 3)), ["O"]), (line((10, 41), (180, 41)), ["extra"])])
r = fusion.Run(d, gps=gps, osm=osm)
assert len(r.gaps) == 1 and "GPS / e" in r.proposals and not r.defaults
new = r.selected({"GPS / e"})
assert abs(new["e"].g.distance(en.pt(QgsPointXY(352100, 3070003)))) < 0.6
assert new["e"].ends == e.ends and new["e"].g.asWkb() != e.g.asWkb()
assert [c[4] for c in routes.compare(d.edges, new, [("a", "b"), ("b", "a")])] == [
    "SAME_PATH",
    "NO_PATH",
]
assert routes.compare(d.edges, {}, [("a", "b")])[0][4] == "DISCONNECTED"
for tags, grade in [
    ({"bridge": "yes"}, "GRADE_SEPARATED"),
    ({"tunnel": "yes"}, "GRADE_SEPARATED"),
    ({}, "UNKNOWN_GRADE"),
]:
    b = en.Edge("x", "c", "d", line((93, -40), (93, 40)), tags, [])
    assert fusion.ev.crossings(en.Network({"x": b, "e": e}))[0][1][2] == grade
for t in ["bridge", "tunnel", "rr_lock", "boundary", "barrier"]:
    locked = en.Edge("e", "a", "b", e.g, {t: "1"}, [])
    ds = io.Dataset({"e": locked}, QgsFields(), crs, {}, "road", ("", "", ""))
    assert not fusion.Run(ds, gps=gps).proposals
print(
    "PASS. GPS outlier and duplicate handling, OSM missing line, fixed ends, three grade cases, directed routing and protected tags."
)
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cp = Path(__file__).resolve().parents[1] / "samples"
    src = str(cp / "Highway_2016.geojson")
    osm_source = str(cp / "Highway.geojson")
    n = jobs.write_grid(
        src, root / "tiles.csv", osm=osm_source, gps=str(cp / "Highway_gps.geojson"), metres=1000
    )
    assert n > 1
    res, _ = jobs.run(root / "tiles.csv", root / "copy")
    assert any(x[1] == "SAVED" for x in res) and not any(x[1] == "ERROR" for x in res), res
    reuse, _ = jobs.run(root / "tiles.csv", root / "copy")
    assert all(x[1] in ("EMPTY", "REUSED") for x in reuse), reuse
    with open(root / "fault.csv", "w") as f:
        f.write(
            "job,roads,osm\nbad,does_not_exist.geojson,b.geojson\ngood,"
            + src
            + ","
            + osm_source
            + "\n"
        )
    run, _ = jobs.run(root / "fault.csv", root / "other")
    assert [x[1] for x in run] == ["ERROR", "SAVED"]
    file = root / "other/good.gpkg"
    file.write_bytes(file.read_bytes() + b"changed")
    assert jobs.run(root / "fault.csv", root / "other")[0][1][1] == "ERROR"
    print(
        "PASS.",
        n,
        "tiles from the highway sample, empty-window handling, resume, failed job isolation and modified-output guard.",
    )
