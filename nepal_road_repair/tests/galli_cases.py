"""Offline synthetic regression. No client data required. Run with QGIS-configured Python."""

import sys, tempfile, csv
from pathlib import Path
from osgeo import ogr, osr

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsProject,
    QgsVectorLayer,
)
from nepal_road_repair import galli

app = QgsApplication([], False)
app.initQgis()
sr = osr.SpatialReference()
sr.ImportFromEPSG(32644)
X, Y = 400000, 3200000


def shape(file, fields, rows):
    ds = ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(file))
    ll = ds.CreateLayer(file.stem, sr, ogr.wkbLineString, options=["ENCODING=UTF-8"])
    for f in fields:
        ll.CreateField(ogr.FieldDefn(f, ogr.OFTString))
    for values, pts in rows:
        z = ogr.Feature(ll.GetLayerDefn())
        for f, v in zip(fields, values):
            z.SetField(f, v)
        path = ogr.Geometry(ogr.wkbLineString)
        for x, y in pts:
            path.AddPoint_2D(X + x, Y + y)
        z.SetGeometry(path)
        assert ll.CreateFeature(z) == 0
    ll = None
    ds = None


def read(f):
    with f.open(encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


with tempfile.TemporaryDirectory() as tmp:
    p = Path(tmp) / "Road 42 नमुना"
    p.mkdir()
    road = p / "source roads.shp"
    high = p / "gps field.shp"
    fields = ["id", "ref", "osm_id", "osm_type", "route_moto", "bridge", "rr_lock", "oneway"]
    roads = [
        (["a", "AB-12", "11.0", "primary", "1", "0", "0", "1"], [(0, 0), (125, 0), (250, 0)]),
        (["b", "other", "12", "tertiary", "1", "0", "0", "0"], [(125, 0), (125, 60)]),
        (["c", "AB-12", "13", "primary", "1", "0", "1", "0"], [(250, 0), (350, 0)]),
        (["d", "AB-12", "14", "primary", "1", "1", "0", "0"], [(350, 0), (450, 0)]),
    ]
    shape(road, fields, roads)
    shape(
        high,
        ["road_refno", "link_code"],
        [(["AB12", "ii"], [(450, 3), (220, 3)]), (["AB12", "i"], [(0, 3), (220, 3)])],
    )
    orig = {f: f.read_bytes() for f in p.iterdir()}
    out, summary = galli.execute(road, high, p, cap=1.5, preview=True)
    assert summary["roads_changed"] == 1 and summary["split_sites"] == 0 and summary["held"] == 1
    log = read(out / "alignment.csv")
    assert float(log[0]["peak_m"]) <= 1.50001
    assert log[2]["decision"] == "PROTECTED" and log[3]["decision"] == "STRUCTURE_LOCK"
    assert (out / "road_preview.dbf").read_bytes() == road.with_suffix(".dbf").read_bytes()
    crs = QgsCoordinateTransform(
        QgsCoordinateReferenceSystem("EPSG:32644"),
        QgsCoordinateReferenceSystem("EPSG:4326"),
        QgsProject.instance(),
    )
    q = crs.transform(X + 125, Y)
    osm = p / "survey.osm"
    osm.write_text(
        f'<osm version="0.6"><node id="5" lat="{q.y()}" lon="{q.x()}"/><way id="11"><nd ref="5"/><tag k="highway" v="primary"/></way><way id="12"><nd ref="5"/><tag k="highway" v="tertiary"/></way></osm>'
    )
    out2, s = galli.execute(road, high, p, evidence=osm)
    assert s["split_sites"] == 1 and s["segments"] == 5 and out != out2
    graph = QgsVectorLayer(str(out2 / "road_repair.gpkg") + "|layername=network", "network", "ogr")
    assert [f["oneway"] for f in graph.getFeatures() if f["id"] == "a"] == ["1", "1"]
    assert all(f.read_bytes() == orig[f] for f in orig)
    print(
        "PASS. New route code, reversed survey links, locked road, bridge, oneway, lower shift limit, no evidence, local OSM and Unicode paths."
    )

    def expect(a, b, message):
        try:
            galli.execute(a, b, p)
        except ValueError as exc:
            assert message.lower() in str(exc).lower(), exc
        else:
            raise AssertionError(message)

    expect(road, road, "different")
    expect(high, road, "order")
    dup = p / "duplicates.shp"
    shape(dup, fields, [roads[0], roads[0]])
    expect(dup, high, "duplicate")
    far = p / "far.shp"
    shape(far, ["ref"], [(["AB12"], [(20, 1200), (100, 1200)])])
    expect(road, far, "geometry")
    far.with_suffix(".prj").unlink()
    expect(road, far, "missing")

    def stop(percent, label):
        if percent >= 96:
            raise InterruptedError("Cancel")

    try:
        galli.execute(road, high, p, progress=stop)
    except InterruptedError:
        pass
    else:
        raise AssertionError("Cancel failed")
    assert set(p.glob("RoadRepair_*")) == {out, out2}
    print(
        "PASS. Identical or swapped inputs, duplicate IDs, no overlap, missing projection, cancellation after export, fresh output directories."
    )
