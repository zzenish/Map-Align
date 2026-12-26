"""A known analytic S-curve, an interior junction pin and no-data gap. No external inputs."""

import tempfile, sys
from pathlib import Path
import numpy as np
from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsFields,
    QgsPointXY,
)
from osgeo import gdal, osr

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nepal_road_repair import engine as en, vision, storage

app = QgsApplication([], False)
app.initQgis()
X, Y = 350000.0, 3071200.0
crs = QgsCoordinateReferenceSystem("EPSG:32645")


def axis(x):
    return 11 * np.sin((x - 35) * 0.033)


def scene(out, gap=False):
    pixels = 0.4
    x, y = np.meshgrid(
        (np.arange(920) + 0.5) * pixels, 70 - (np.arange(350) + 0.5) * pixels
    )
    r = gdal.GetDriverByName("GTiff").Create(str(out), 920, 350, 4, gdal.GDT_Byte)
    r.SetGeoTransform((X, pixels, 0, Y + 70, 0, -pixels))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32645)
    r.SetProjection(srs.ExportToWkt())
    rng = np.random.default_rng(2019)
    for channel, grass in enumerate([53, 95, 45], 1):
        v = np.where(abs(y - axis(x)) < 2.45, 174, grass) + rng.normal(0, 4, x.shape)
        r.GetRasterBand(channel).WriteArray(v.astype("uint8"))
    r.GetRasterBand(4).WriteArray(
        (np.where(abs(x - 105) < 8, 0, 255) if gap else np.full(x.shape, 255)).astype(
            "uint8"
        )
    )
    r = None


def pt(x, err=0):
    return QgsPointXY(X + float(x), Y + float(axis(x) + err))


def run(path, shift, pin=False):
    xs = np.arange(24, 345, 8)
    road = en.Edge("m", "a", "b", en.line([pt(x, shift) for x in xs]), {}, [])
    features = {"m": road}
    if pin:
        mid = pt(184, shift)
        features["s"] = en.Edge(
            "s", "c", "d", en.line([mid, QgsPointXY(mid.x(), mid.y() + 31)]), {}, []
        )
    ds = storage.Dataset(features, QgsFields(), crs, {}, "analytic", ("", "", ""))
    row = vision.detect(ds, path, 5.8, 0.60)["m"]
    assert row.status == "ADJUST", (row.status, row.why)
    g = row.geom
    assert g.isSimple() and g.isGeosValid()
    assert g.asPolyline()[0] == pt(24, shift) and g.asPolyline()[-1] == pt(344, shift)
    if pin:
        assert mid in g.asPolyline()
        assert not en.changes_crossings(en.Network(features), road, g)
        assert g.distance(en.pt(pt(104, shift))) < 0.01
    else:
        for l, h in [(48, 107), (120, 250), (261, 320)]:
            err = [g.distance(en.pt(pt(i))) for i in range(l, h)]
            print(
                l,
                h,
                "median, maximum",
                round(float(np.median(err)), 2),
                round(max(err), 2),
            )
            assert np.median(err) < 0.55 and max(err) < 1.2
    return g


with tempfile.TemporaryDirectory() as t:
    out = Path(t) / "curve.tif"
    scene(out)
    for displacement in (-3.2, 3.2):
        run(out, displacement)
    out = Path(t) / "gap.tif"
    scene(out, True)
    run(out, 3.2, True)
    print(
        "PASS. Both directions, first/middle/last windows, unchanged true endpoints, internal pin, crossing and no-data gap."
    )
