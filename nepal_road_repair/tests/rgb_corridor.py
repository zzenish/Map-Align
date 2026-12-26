"""Real Nepal RGB + real OSM line. A synthetic survey is deliberately biased in opposite directions."""

from qgis.core import QgsApplication, QgsVectorLayer, QgsProject
from pathlib import Path
import tempfile, sys, csv
from osgeo import ogr, osr

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nepal_road_repair import galli, storage

if __name__ == "__main__":
    app = QgsApplication([], False)
    app.initQgis()


def prepare(path, shift=3):
    sample = Path(__file__).resolve().parents[1] / "samples"
    layer = QgsVectorLayer(str(sample / "North.geojson"), "original", "ogr")
    ds = storage.load(layer)
    src = ds.edges["341574651_28"]
    sr = osr.SpatialReference()
    sr.ImportFromEPSG(32645)
    for name in ("road", "guide"):
        f = ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(
            str(path / (name + ".shp"))
        )
        ll = f.CreateLayer(name, sr, ogr.wkbLineString, options=["ENCODING=UTF-8"])
        for fd in ["id", "ref", "osm_type", "route_moto"]:
            ll.CreateField(ogr.FieldDefn(fd, ogr.OFTString))
        z = ogr.Feature(ll.GetLayerDefn())
        for field, val in zip(
            ["id", "ref", "osm_type", "route_moto"],
            [src.key, "TEST", "unclassified", "1"],
        ):
            z.SetField(field, val)
        geom = ogr.Geometry(ogr.wkbLineString)
        for a in src.g.asPolyline():
            geom.AddPoint_2D(a.x(), a.y() + (shift if name == "guide" else 0))
        z.SetGeometry(geom)
        assert ll.CreateFeature(z) == 0
        ll = None
        f = None
    return sample / "North.tif"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        current = []
        for shift in [-3, 3]:
            dst = p / str(shift)
            dst.mkdir()
            tif = prepare(dst, shift)
            out, info = galli.execute(dst / "road.shp", dst / "guide.shp", p, image=tif)
            print(
                info["mode"],
                info["image_stations"],
                info["roads_changed"],
                info["metrics"],
            )
            assert (
                info["roads_changed"] == 1 and info["image_stations"]["SUPPORTED"] > 8
            )
            rows = list(
                csv.DictReader((out / "image_checks.csv").open(encoding="utf-8-sig"))
            )
            assert rows and float(rows[0]["chain_m"]) == 0
            pr = QgsProject.instance()
            assert pr.read(str(out / "Review.qgz")) and len(pr.mapLayers()) == 20
            assert (
                len(rows)
                == pr.mapLayersByName("Image support • review transitions")[
                    0
                ].featureCount()
            )
            pr.clear()
            current.append((out / "road_fitted.shp").read_bytes())
            assert (out / "road_fitted.dbf").read_bytes() == (
                dst / "road.dbf"
            ).read_bytes()
            assert current[-1] != (dst / "road.shp").read_bytes()
        assert current[0] == current[1]
        print(
            "PASS. Opposite guide errors give identical imagery-driven geometry and layer audit."
        )
