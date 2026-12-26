"""The same real RGB scene and OSM way as rgb_corridor, with a synthetic off-image control road."""

from pathlib import Path
from osgeo import ogr
import tempfile, sys, csv
from qgis.core import QgsApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nepal_road_repair import galli
from rgb_corridor import prepare

app = QgsApplication([], False)
app.initQgis()
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    tif = prepare(root)
    for name in ("guide", "road"):
        ds = ogr.Open(str(root / (name + ".shp")), 1)
        l = ds.GetLayer()
        f = l.GetFeature(0)
        g = ogr.CreateGeometryFromWkt(
            "LINESTRING (353500 3070900,353530 3070900,353600 3070900)"
        )
        if name == "road":
            f.SetField("ref", "LOCAL")
            assert l.SetFeature(f) == 0
            f.SetFID(-1)
            f.SetField("id", "control")
            f.SetField("ref", "TEST")
            f.SetGeometry(g)
            assert l.CreateFeature(f) == 0
        else:
            f.SetGeometry(g)
            assert l.SetFeature(f) == 0
        f = l = ds = None
    try:
        galli.execute(root / "road.shp", root / "guide.shp", root, image=tif)
    except ValueError as exc:
        assert "coverage" in str(exc)
    else:
        raise AssertionError("Side road selected without explicit request")
    folder, info = galli.execute(
        root / "road.shp", root / "guide.shp", root, image=tif, side_roads=True
    )
    assert info["roads_changed"] == 1 and info["include_side_roads"]
    rows = list(csv.DictReader((folder / "alignment.csv").open(encoding="utf-8-sig")))
    assert rows[0]["decision"] == "IMAGE_FIT" and rows[1]["decision"] != "IMAGE_FIT"
print(
    "PASS. Side-road option alone includes a real satellite-covered road. Uncovered control stays fixed."
)
