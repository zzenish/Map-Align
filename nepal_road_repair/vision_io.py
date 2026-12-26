"""Audited image output, keeping the exact input graph and its attributes."""

from dataclasses import replace
from pathlib import Path
from qgis.core import (
    QgsMarkerSymbol,
    QgsLineSymbol,
    QgsSingleSymbolRenderer,
    QgsVectorLayer,
    QgsProject,
)
from . import engine as en, storage as io


def accept(ds, rows, chosen):
    new = dict(ds.edges)
    for k in chosen:
        f = rows[k]
        if f.status != "ADJUST" or f.geom is None:
            raise ValueError("Unsupported change: " + k)
        e = replace(new[k], g=f.geom, history="IMAGE_FIT")
        if e.ends != new[k].ends or e.ids != new[k].ids:
            raise ValueError("Endpoint changed: " + k)
        new[k] = e
    return new


def layers(ds, rows, chosen, image, limit, threshold):
    corrected = accept(ds, rows, chosen)
    nums = "peak_m span_m support_m score_in score_out radius_m min_score".split()
    audit = io.mem(
        "LineString",
        "ai_audit",
        ds.crs,
        io.fields("rr_id decision reason image_name " + " ".join(nums), nums),
    )

    def log():
        for k, r in rows.items():
            action = (
                ("APPLIED" if k in chosen else "DECLINED") if r.status == "ADJUST" else r.status
            )
            yield (
                ds.edges[k].g,
                [k, action, r.why, Path(image).name]
                + [
                    round(float(x), 4)
                    for x in (r.peak, r.moved, r.supported, r.before, r.after, limit, threshold)
                ],
            )

    io.populate(audit, log())
    points = io.mem(
        "Point",
        "road_hits",
        ds.crs,
        io.fields("rr_id ai_score right_m proposed applied", ("ai_score", "right_m")),
    )
    io.populate(
        points,
        (
            (en.pt(p), [k, b, d, "yes" if u else "no", "yes" if u and k in chosen else "no"])
            for k, f in rows.items()
            for p, b, d, u in (f.observed or [])
        ),
    )
    return [
        ("original", io.roads_layer(ds, ds.edges, "original")),
        ("corrected", io.roads_layer(ds, corrected, "corrected")),
        ("ai_audit", audit),
        ("road_hits", points),
    ]


def export(path, ds, rows, chosen, image, limit, threshold):
    return io.write_layers(path, layers(ds, rows, chosen, image, limit, threshold))


def style(layer, kind):
    if kind == "road_hits":
        symbol = QgsMarkerSymbol.createSimple(
            {
                "color": "255,217,52",
                "size": "1.15",
                "outline_color": "85,65,5",
                "outline_width": "0.15",
            }
        )
    else:
        color = {"original": "253,94,47", "corrected": "0,223,206", "ai_audit": "206,135,15"}[kind]
        symbol = QgsLineSymbol.createSimple(
            {"color": color, "width": ".50" if kind == "original" else ".32"}
        )
    layer.setRenderer(QgsSingleSymbolRenderer(symbol))


def add_results(path):
    project = QgsProject.instance()
    group = project.layerTreeRoot().insertGroup(0, "Image alignment • " + Path(path).stem)
    for name in ("road_hits", "corrected", "original", "ai_audit"):
        layer = QgsVectorLayer(str(path) + "|layername=" + name, name, "ogr")
        if not layer.isValid():
            raise ValueError("Output saved but failed to load " + name)
        style(layer, name)
        project.addMapLayer(layer, False)
        group.addLayer(layer).setItemVisibilityChecked(name in ("corrected", "original"))
    return group


def score_layer(path):
    from qgis.core import (
        QgsRasterLayer,
        QgsSingleBandPseudoColorRenderer,
        QgsRasterShader,
        QgsColorRampShader,
        Qgis,
    )
    from qgis.PyQt.QtGui import QColor

    layer = QgsRasterLayer(str(path), "Road evidence • " + Path(path).stem)
    if not layer.isValid():
        raise ValueError("Unable to load saved raster.")
    ramp = QgsColorRampShader()
    ramp.setColorRampType(Qgis.ShaderInterpolationMethod.Linear)
    ramp.setColorRampItemList(
        [
            QgsColorRampShader.ColorRampItem(n, QColor(*c), str(n))
            for n, c in [
                (0, (0, 0, 0, 0)),
                (45, (0, 0, 0, 0)),
                (60, (255, 207, 52, 80)),
                (80, (255, 162, 20, 170)),
                (100, (255, 66, 8, 235)),
            ]
        ]
    )
    shader = QgsRasterShader()
    shader.setRasterShaderFunction(ramp)
    layer.setRenderer(QgsSingleBandPseudoColorRenderer(layer.dataProvider(), 1, shader))
    return layer
