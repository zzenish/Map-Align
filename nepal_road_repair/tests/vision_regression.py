"""Closed-loop geometry and raster guard tests with a synthetic road in a metric CRS."""

import sys, tempfile, os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import numpy as np
from osgeo import gdal, osr
from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsPointXY, QgsFields
from nepal_road_repair import engine as en, vision as ai, storage as io, vision_io as vio

app = QgsApplication([], False)
app.initQgis()
crs = QgsCoordinateReferenceSystem("EPSG:32645")


def make(path, kind):
    grid = gdal.GetDriverByName("GTiff").Create(str(path), 600, 200, 4, gdal.GDT_Byte)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32645)
    grid.SetProjection(srs.ExportToWkt())
    r = 2.5 if kind == "coarse" else 0.4
    grid.SetGeoTransform((355000, r, 0, 3070000, 0, -r))
    rng = np.random.default_rng(124)
    for i, v in enumerate([52, 94, 39, 255], 1):
        z = np.full((200, 600), v, dtype=float)
        if i < 4:
            z[94:106, :] = 188
            z += rng.normal(0, 4, z.shape)
            if kind == "flat":
                z[:] = 126
            if kind == "dark":
                z[:] = 10
            if kind == "cloud":
                z[:] = 255
            if kind == "nodata":
                z[:] = 0
        if kind == "alpha" and i == 4:
            z[:] = 0
        grid.GetRasterBand(i).WriteArray(z.astype(np.uint8))
    grid = None


def edge(displacement=3.0, tags=None, key="test"):
    y = 3069960 + displacement
    return en.Edge(
        key,
        key + "a",
        key + "b",
        en.line([QgsPointXY(355022, y), QgsPointXY(355218, y)]),
        tags or {},
        [],
    )


def run(*edges):
    ds = io.Dataset({e.key: e for e in edges}, QgsFields(), crs, {}, "guard", ("", "", ""))
    return ds, ai.detect(ds, file)


with tempfile.TemporaryDirectory() as tmp:
    for case in ("road", "flat", "dark", "cloud", "nodata", "alpha", "coarse"):
        file = Path(tmp) / (case + ".tif")
        make(file, case)
        if case == "coarse":
            try:
                run(edge())
            except ValueError as err:
                assert "pixel size" in str(err)
            else:
                raise AssertionError("Coarse raster accepted")
        elif case != "road":
            assert run(edge())[1]["test"].geom is None, case
        else:
            for shift in [3.0, -3.0]:
                ds, r = run(edge(shift))
                old = ds.edges["test"]
                assert r["test"].status == "ADJUST"
                fixed = vio.accept(ds, r, {"test"})["test"]
                assert old.ends == fixed.ends and old.ids == fixed.ids
                newerror = fixed.g.distance(en.pt(QgsPointXY(355120, 3069960)))
                print("Offset, central residual", shift, newerror)
                assert newerror < 0.65
                assert vio.accept(ds, r, set())["test"].g.asWkb() == old.g.asWkb()
            assert run(edge(0))[1]["test"].geom is None
            assert all(f.geom is None for f in run(edge(), edge(-3, key="parallel"))[1].values())
            for key in (
                "bridge",
                "tunnel",
                "barrier",
                "boundary",
                "rr_lock",
                "covered",
                "ford",
                "junction",
                "layer",
            ):
                assert run(edge(tags={key: "1"}))[1]["test"].status == "HOLD", key
            try:
                ai.detect(ds, file, progress=lambda *_: (_ for _ in ()).throw(InterruptedError()))
            except InterruptedError:
                pass
            else:
                raise AssertionError("Cancel ignored")
            out = Path(tmp) / "empty.gpkg"
            blocked, res = run(edge(tags={"rr_lock": "1"}))
            vio.export(out, blocked, res, set(), file, 6, 0.6)
            assert out.is_file()
    print(
        "PASS. Aligned input, shifts, parallel roads, nine protected tags, flat, dark, cloud, nodata, alpha, coarse, cancel, empty output."
    )
