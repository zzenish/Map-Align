"""Regional job runner and country-scale indexed vector tiling. GeoPackage output only."""

from pathlib import Path
import csv, hashlib, json, re, math
from dataclasses import replace
from qgis.core import (
    QgsVectorLayer,
    QgsRectangle,
    QgsCoordinateTransform,
    QgsProject,
    QgsFeatureRequest,
    QgsCoordinateReferenceSystem,
)
from . import storage as io, fusion


def write_grid(roads, manifest, osm="", gps="", image="", metres=4000):
    """One row for each occupied square. Occupancy is computed from envelopes, never by cutting lines."""
    if metres < 250:
        raise ValueError("Use tiles of at least 250 m.")
    layer = QgsVectorLayer(roads, "country", "ogr")
    if not layer.isValid() or not layer.crs().isValid():
        raise ValueError("Invalid source for tiling")
    if not io.detect(layer)[0]:
        raise ValueError("Supply stable unique edge_id values.")
    dst = QgsCoordinateReferenceSystem("EPSG:32645")
    tr = QgsCoordinateTransform(layer.crs(), dst, QgsProject.instance())
    boxes = set()
    for f in layer.getFeatures(QgsFeatureRequest().setNoAttributes()):
        if not f.hasGeometry():
            continue
        b = tr.transformBoundingBox(f.geometry().boundingBox())
        if max(b.width(), b.height()) > 200000:
            raise ValueError("Check CRS or split exceptionally long edges before tiling.")
        for x in range(math.floor(b.xMinimum() / metres), math.floor(b.xMaximum() / metres) + 1):
            for y in range(
                math.floor(b.yMinimum() / metres), math.floor(b.yMaximum() / metres) + 1
            ):
                boxes.add((x * metres, y * metres))
    with open(manifest, "x", encoding="utf8", newline="") as h:
        w = csv.writer(h)
        w.writerow(["job", "roads", "image", "gps", "osm", "scores", "tile45"])
        for x, y in sorted(boxes):
            w.writerow(
                [f"tile_{x}_{y}", roads, image, gps, osm, "", f"{x} {y} {x + metres} {y + metres}"]
            )
    return len(boxes)


def clipped(path, rect):
    if not path:
        return None
    layer = QgsVectorLayer(path, Path(path.split("|")[0]).stem, "ogr")
    if not layer.isValid() or not layer.crs().isValid():
        raise ValueError("Cannot open " + path)
    if not rect:
        return layer
    tr = QgsCoordinateTransform(
        QgsCoordinateReferenceSystem("EPSG:32645"), layer.crs(), QgsProject.instance()
    )
    req = QgsFeatureRequest().setFilterRect(tr.transformBoundingBox(rect.buffered(80)))
    mem = layer.materialize(req)
    mem.setName(layer.name())
    return mem if mem.featureCount() else None


def load_job(row, progress=None):
    rect = QgsRectangle(*map(float, row["tile45"].split())) if row.get("tile45") else None
    roads = clipped(row["roads"], rect)
    if not roads:
        return
    if roads.featureCount() > 20000:
        raise ValueError("Too many edges. Use a smaller tile.")
    keys = (
        (row.get("key", ""), row.get("source", ""), row.get("target", ""))
        if row.get("key")
        else None
    )
    ds = io.load(roads, keys)
    if rect:
        if not ds.keys[0]:
            raise ValueError("Tiled runs require a stable edge ID.")
        tr = QgsCoordinateTransform(
            ds.crs, QgsCoordinateReferenceSystem("EPSG:32645"), QgsProject.instance()
        )
        for k, e in list(ds.edges.items()):
            if not rect.contains(tr.transformBoundingBox(e.g.boundingBox()).buffered(45)):
                ds.edges[k] = replace(e, tags={**e.tags, "rr_lock": "1"})
    gps = clipped(row.get("gps"), rect)
    osm = clipped(row.get("osm"), rect)
    if not (row.get("image") or gps or osm or row.get("scores")):
        if rect:
            return
        raise ValueError("No evidence input")
    return fusion.Run(
        ds,
        row.get("image"),
        gps,
        osm,
        row.get("scores"),
        float(row.get("radius") or 6),
        float(row.get("threshold") or 0.60),
        progress,
    )


def run(manifest, directory, progress=None, observer=None):
    file = Path(manifest).resolve()
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    with file.open(encoding="utf-8-sig", newline="") as h:
        jobs = list(csv.DictReader(h))
    ids = [r.get("job", "") for r in jobs]
    if (
        not ids
        or len(set(i.lower() for i in ids)) != len(ids)
        or not all(re.fullmatch(r"[A-Za-z0-9_-]{1,72}", i) for i in ids)
    ):
        raise ValueError("Supply a nonempty job column with unique simple names.")
    results = []
    memo = {}

    def fingerprint(path):
        p = Path(path)
        st = p.stat()
        key = (p, st.st_size, st.st_mtime_ns)
        if key not in memo:
            sha = hashlib.sha256()
            with p.open("rb") as h:
                for b in iter(lambda: h.read(2**20), b""):
                    sha.update(b)
            memo[key] = sha.hexdigest()
        return memo[key]

    for i, row in enumerate(jobs):
        job = row["job"]
        gp = out / (job + ".gpkg")
        receipt = out / (job + ".done.json")

        def tick(j, n):
            if progress:
                progress(i + j / n, len(jobs), job)

        tick(0, 100)
        try:
            signatures = ["4.4.0"]
            for col in ("roads", "osm", "gps", "image", "scores"):
                if not row.get(col):
                    continue
                fname, sep, tail = row[col].partition("|")
                if sep and not re.fullmatch(r"layername=[^|]+", tail):
                    raise ValueError("Use only |layername=... in vector URIs")
                path = (file.parent / fname).resolve()
                if not path.is_file():
                    raise ValueError("Missing file " + str(path))
                if path.suffix.lower() not in (".tif", ".tiff", ".geojson", ".gpkg", ".gpx"):
                    raise ValueError("Use local GeoPackage, GeoJSON, GPX or GeoTIFF")
                row[col] = str(path) + sep + tail
                signatures.append(fingerprint(path))
            if row.get("roads") == row.get("osm"):
                raise ValueError("OSM and target inputs must differ")
            digest = hashlib.sha256(
                json.dumps([row, signatures], sort_keys=True).encode()
            ).hexdigest()
            if gp.exists() or receipt.exists():
                state = json.loads(receipt.read_text()) if receipt.exists() else {}
                if (
                    gp.is_file()
                    and state.get("input") == digest
                    and state.get("output") == fingerprint(gp)
                ):
                    results.append((job, "REUSED", state["selected"], ""))
                    continue
                raise ValueError("Output exists or inputs changed. Choose a fresh directory.")
            r = load_job(row, tick)
            if not r:
                results.append((job, "EMPTY", 0, ""))
                continue
            picks = set(r.defaults)
            if row.get("policy", "") == "review":
                picks.clear()
            elif row.get("policy", "") not in ("", "default"):
                raise ValueError("Use default or review policy.")
            if observer:
                observer(job, r, picks)
            r.export(gp, picks)
            receipt.write_text(
                json.dumps(dict(input=digest, output=fingerprint(gp), selected=len(picks))),
                encoding="utf8",
            )
            results.append((job, "SAVED", len(picks), ""))
            del r
        except InterruptedError:
            raise
        except Exception as ex:
            results.append((job, "ERROR", 0, str(ex)))
    for n in range(100000):
        log = out / ("batch_" + str(n) + ".csv")
        if not log.exists():
            break
    with log.open("x", encoding="utf8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["job", "status", "selected", "message"])
        w.writerows(results)
    return results, log
