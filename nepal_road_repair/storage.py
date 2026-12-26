"""QGIS layers in, audited GeoPackage out. No provider writes on input."""

import json
import math
import uuid
from dataclasses import dataclass
from pathlib import Path

from qgis.core import (
    Qgis,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsField,
    QgsFieldConstraints,
    QgsFields,
    QgsGeometry,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsProject,
    QgsRendererCategory,
    QgsVariantUtils,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QMetaType
from qgis.PyQt.QtGui import QColor

from .engine import EPS, Edge, pt, xykey


@dataclass
class Dataset:
    edges: dict
    fields: object
    crs: object
    refs: dict
    name: str
    keys: tuple


def value(f, k):
    if not k or f.fields().indexOf(k) < 0:
        return ""
    a = f[k]
    return "" if QgsVariantUtils.isNull(a) else str(a).strip()


def detect(layer):
    cols = {x.lower(): x for x in layer.fields().names()}
    key = next((cols[k] for k in ("rr_id", "edge_id", "way_id", "id", "osm_id") if k in cols), "")
    for s, t in [
        ("rr_from", "rr_to"),
        ("src", "dst"),
        ("source", "target"),
        ("from_id", "to_id"),
        ("u", "v"),
    ]:
        if s in cols and t in cols:
            return key, cols[s], cols[t]
    return key, "", ""


def local_crs(layer):
    src = layer.crs()
    if not src.isValid():
        raise ValueError("The source CRS is missing. Assign its true CRS before analysis.")
    if (
        src.authid() != "EPSG:3857"
        and src.mapUnits() == Qgis.DistanceUnit.Meters
        and not src.isGeographic()
    ):
        return src
    t = QgsCoordinateTransform(
        src, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance()
    )
    p = t.transform(layer.extent().center())
    lon, lat = p.x(), p.y()
    if not -80 <= lat <= 84:
        raise ValueError("Choose an appropriate metric projected CRS.")
    zone = max(1, min(60, int((lon + 180) // 6) + 1))
    return QgsCoordinateReferenceSystem("EPSG:" + str((32600 if lat >= 0 else 32700) + zone))


def geometry(f, transform):
    g = QgsGeometry(f.geometry())
    if g.isNull() or g.isEmpty():
        raise ValueError("Empty geometry at feature " + str(f.id()))
    if QgsWkbTypes.hasZ(g.wkbType()) or QgsWkbTypes.hasM(g.wkbType()):
        raise ValueError("Use a separate 2D line copy. Z/M input is refused to prevent data loss.")
    if g.isMultipart():
        parts = g.asGeometryCollection()
        if len(parts) != 1:
            raise ValueError(
                "Convert multipart features to single parts and remap edge/node IDs. Feature "
                + str(f.id())
            )
        g = parts[0]
    if g.wkbType() != Qgis.WkbType.LineString:
        raise ValueError("Convert curves to 2D LineStrings first.")
    if g.transform(transform) != Qgis.GeometryOperationResult.Success:
        raise ValueError("CRS transform failed.")
    if not math.isfinite(g.length()) or g.length() <= EPS or not g.isGeosValid():
        raise ValueError("Invalid or zero-length geometry on " + str(f.id()))
    return g


def load(layer, keys=None, ref=None, ref_key=None, progress=None):
    if not layer or not layer.isValid():
        raise ValueError("Choose a valid line layer.")
    keys = keys or detect(layer)
    key, s, t = keys
    if bool(s) != bool(t) or len({k for k in keys if k}) != sum(bool(k) for k in keys):
        raise ValueError(
            "Choose separate edge, start and end fields, or leave both node fields blank."
        )
    if any(k and k not in layer.fields().names() for k in keys):
        raise ValueError("A selected input field is missing.")
    if layer.isEditable():
        raise ValueError("Finish editing the input before running this tool.")
    crs = local_crs(layer)
    tr = QgsCoordinateTransform(layer.crs(), crs, QgsProject.instance())
    rows = {}
    refs = {}
    cols = layer.fields().names()
    needed = set(
        "boundary bridge tunnel layer level barrier access motor_vehicle motorcar vehicle maxspeed junction highway service covered ford locked rr_lock rr_join oneway name ref surface".split()
    )
    for j, f in enumerate(layer.getFeatures()):
        if progress and j % 100 == 0:
            progress(j, max(1, layer.featureCount()))
        eid = value(f, key) if key else "fid_" + str(f.id())
        if not eid or eid in rows:
            raise ValueError(
                f"Missing or duplicate edge ID at feature {f.id()}. Choose a unique key or use feature IDs."
            )
        g = geometry(f, tr)
        u, v = (
            (value(f, s), value(f, t))
            if s
            else (xykey(g.asPolyline()[0]), xykey(g.asPolyline()[-1]))
        )
        if not u or not v:
            raise ValueError("Missing node IDs on " + eid)
        tags = {k.lower(): value(f, k).lower() for k in cols if k.lower() in needed}
        if tags.get("layer") in ("0.0", "0.00"):
            tags["layer"] = "0"
        rows[eid] = Edge(eid, u, v, g, tags, f.attributes(), value(f, "rr_parent") or eid, "")
    if not rows:
        raise ValueError("No line features in this layer.")
    if ref is not None:
        if ref.id() == layer.id() or not key:
            raise ValueError("A separate reference and a real matching edge ID are required.")
        rk = ref_key or key
        if not ref.isValid() or not ref.crs().isValid() or rk not in ref.fields().names():
            raise ValueError("Reference needs a valid CRS and matching ID column.")
        if ref.isEditable():
            raise ValueError("Finish editing the reference first.")
        rt = QgsCoordinateTransform(ref.crs(), crs, QgsProject.instance())
        for f in ref.getFeatures():
            eid = value(f, rk)
            if not eid or eid in refs or eid not in rows:
                raise ValueError(
                    "Reference IDs must be unique and present in roads. Check " + str(eid)
                )
            g = geometry(f, rt)
            if not g.isSimple():
                raise ValueError("Non-simple reference " + eid)
            refs[eid] = g
        if not refs:
            raise ValueError("Empty reference layer.")
    return Dataset(rows, QgsFields(layer.fields()), crs, refs, layer.name(), keys)


def mem(kind, name, crs, cols):
    layer = QgsVectorLayer(kind, name, "memory")
    layer.setCrs(crs)
    if not layer.dataProvider().addAttributes(cols):
        raise ValueError("Cannot create " + name)
    layer.updateFields()
    if len(layer.fields()) != len(cols):
        raise ValueError("Field names collide in " + name)
    return layer


def fields(names, nums=()):
    return [
        QgsField(n, QMetaType.Type.Double if n in nums else QMetaType.Type.QString)
        for n in names.split()
    ]


def populate(layer, records):
    buf = []
    provider = layer.dataProvider()
    for g, a in records:
        f = QgsFeature(layer.fields())
        f.setGeometry(g)
        f.setAttributes(a)
        buf.append(f)
        if len(buf) >= 1000:
            if not provider.addFeatures(buf)[0]:
                raise ValueError("Failed loading " + layer.name())
            buf = []
    if buf and not provider.addFeatures(buf)[0]:
        raise ValueError("Failed loading " + layer.name())
    layer.updateExtents()
    return layer


def roads_layer(ds, roads, name):
    # rr_* fields are the authoritative graph. Keep input keys as provenance.
    cols = fields("rr_id rr_from rr_to rr_parent rr_action rr_m", ("rr_m",))
    reserved = {f.name() for f in cols}
    taken = reserved | {"fid", "geom"}
    keep = []
    for i, f in enumerate(ds.fields):
        old = f.name()
        k = old.lower()
        col = QgsField(f)
        col.setConstraints(QgsFieldConstraints())
        # Keep prior run data as provenance. Authorisations are single-pass only.
        alias = "orig_" + old if k == "rr_join" else old
        while alias.lower() in taken:
            alias = "orig_" + alias
        col.setName(alias)
        cols.append(col)
        taken.add(alias.lower())
        keep.append(i)
    layer = mem("LineString", name, ds.crs, cols)
    return populate(
        layer,
        (
            (
                e.g,
                [e.key, e.s, e.t, e.parent, e.history, round(e.g.length(), 4)]
                + [e.attrs[i] for i in keep],
            )
            for e in roads.values()
        ),
    )


def issue_layer(crs, issues, name):
    layer = mem(
        "Point",
        name,
        crs,
        fields(
            "case_id issue edge_a edge_b all_edges metric_m action policy status reason",
            ("metric_m",),
        ),
    )
    return populate(
        layer,
        (
            (
                pt(v.p),
                [
                    str(j + 1),
                    v.code,
                    v.keys[0],
                    v.keys[1] if len(v.keys) > 1 else "",
                    json.dumps(v.keys, ensure_ascii=False),
                    v.value,
                    v.action or "inspect",
                    "auto" if v.auto else "manual" if v.action else "review",
                    v.status,
                    v.reason,
                ],
            )
            for j, v in enumerate(issues)
        ),
    )


def write_layers(path, layers, *, fresh_directory=False):
    dest = Path(path).expanduser().absolute()
    if dest.suffix.lower() != ".gpkg":
        raise ValueError("Use a new .gpkg filename.")
    if dest.exists():
        raise ValueError("File already exists. Choose a new name to preserve the existing data.")
    if not dest.parent.is_dir():
        raise ValueError("The output folder does not exist.")
    tmp = dest if fresh_directory else dest.with_name("road_repair_" + uuid.uuid4().hex + ".gpkg")
    try:
        for i, (name, layer) in enumerate(layers):
            opt = QgsVectorFileWriter.SaveVectorOptions()
            opt.driverName = "GPKG"
            opt.layerName = name
            opt.actionOnExistingFile = (
                QgsVectorFileWriter.CreateOrOverwriteLayer
                if i
                else QgsVectorFileWriter.CreateOrOverwriteFile
            )
            outcome = QgsVectorFileWriter.writeAsVectorFormatV3(
                layer, str(tmp), QgsProject.instance().transformContext(), opt
            )
            if outcome[0] != QgsVectorFileWriter.NoError:
                raise ValueError("Write failed for " + name + " " + str(outcome))
        for name, layer in layers:
            check = QgsVectorLayer(str(tmp) + "|layername=" + name, name, "ogr")
            if not check.isValid() or check.featureCount() != layer.featureCount():
                raise ValueError("Output verification failed on " + name)
            del check
        if not fresh_directory:
            if dest.exists():
                raise ValueError("Output already exists.")
            tmp.rename(dest)
    finally:
        if tmp != dest and tmp.exists():
            tmp.unlink()
    return str(dest)


def export(path, ds, roads, issues, remaining):
    from . import routes

    keys = {k for i in issues if i.status == "Applied" for k in i.keys if k in ds.edges}
    pairs = routes.examples(ds.edges, keys)
    return write_layers(
        path,
        [
            ("original", roads_layer(ds, ds.edges, "original")),
            ("corrected", roads_layer(ds, roads, "corrected")),
            ("audit", issue_layer(ds.crs, issues, "audit")),
            ("remaining", issue_layer(ds.crs, remaining, "remaining")),
            ("route_checks", routes.layer(ds.crs, ds.edges, roads, pairs)),
        ],
    )


def style(layer, kind):
    if kind in ("audit", "remaining"):
        cats = []
        for k, c in [
            ("Review", "#dd642a"),
            ("Not chosen", "#d3961b"),
            ("Conflict", "#a14caf"),
            ("Rejected", "#b72c37"),
            ("Applied", "#008571"),
        ]:
            sym = QgsMarkerSymbol.createSimple(
                {
                    "name": "circle",
                    "color": c,
                    "outline_color": "#ffffff",
                    "outline_width": ".35",
                    "size": "3.1",
                }
            )
            cats.append(QgsRendererCategory(k, sym, k))
        layer.setRenderer(QgsCategorizedSymbolRenderer("status", cats))
    elif kind == "corrected":
        cats = []
        for k in ("", "anchor", "extend", "trim", "connect", "split", "realign", "separate"):
            sym = QgsLineSymbol.createSimple(
                {"color": "#087b72" if k else "#334f61", "width": "1.12" if k else ".43"}
            )
            cats.append(QgsRendererCategory(k, sym, k or "Unchanged"))
        layer.setRenderer(QgsCategorizedSymbolRenderer("rr_action", cats))
    else:
        layer.renderer().symbol().setColor(QColor("#b4522e" if kind == "original" else "#284e68"))
        layer.renderer().symbol().setWidth(0.55)
    layer.triggerRepaint()


def load_outputs(path):
    project = QgsProject.instance()
    group = project.layerTreeRoot().insertGroup(0, "Road repair • " + Path(path).stem)
    result = []
    for k in ("remaining", "audit", "corrected", "original", "route_checks"):
        l = QgsVectorLayer(str(path) + "|layername=" + k, k, "ogr")
        if not l.isValid():
            raise ValueError("Could not reopen " + k)
        if k != "route_checks":
            style(l, k)
        project.addMapLayer(l, False)
        node = group.addLayer(l)
        node.setItemVisibilityChecked(k in ("remaining", "corrected"))
        node.setExpanded(False)
        result.append(l)
    return result
