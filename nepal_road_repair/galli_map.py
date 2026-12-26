"""Reusable, relative-path project and a styled layer group in the current project."""

from qgis.core import (
    Qgis,
    QgsProject,
    QgsVectorLayer,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsSingleSymbolRenderer,
    QgsCategorizedSymbolRenderer,
    QgsRendererCategory,
    QgsReferencedRectangle,
    QgsBookmark,
)
from qgis.PyQt.QtGui import QColor


def symbol(color, size, point=False, dash=False):
    if point:
        return QgsMarkerSymbol.createSimple(
            dict(
                color=color,
                size=str(size),
                outline_color="#ffffff",
                outline_width="0.28",
            )
        )
    return QgsLineSymbol.createSimple(
        dict(
            color=color,
            width=str(size),
            capstyle="round",
            joinstyle="round",
            line_style="dash" if dash else "solid",
        )
    )


def layers(path, project, active=True):
    """Load only validated layers. Never clear the caller's project."""
    gp = path / "road_repair.gpkg"
    loaded = {}
    for key in (
        "reviewed_edges",
        "reviewed_nodes",
        "survey_candidate",
        "junction_moves",
        "end_audit",
        "review_queue",
        "link_review",
        "junctions",
        "offsets",
        "controls",
        "open_ends",
        "matched",
        "original",
        "survey",
        "network",
        "bridge_test",
        "route_checks",
        "scan_before",
        "scan_after",
    ):
        l = QgsVectorLayer(str(gp) + "|layername=" + key, key, "ogr")
        if not l.isValid() or l.featureCount() < 0:
            raise ValueError("Cannot read result layer " + key)
        loaded[key] = l
    import json

    meta = json.loads((path / "summary.json").read_text(encoding="utf-8"))
    mode = meta.get("mode", "SURVEY")
    if mode == "ORDERED":
        extra = QgsVectorLayer(
            str(gp) + "|layername=fit_examples", "fit_examples", "ogr"
        )
        if not extra.isValid():
            raise ValueError("Cannot load survey fit examples.")
        loaded["fit_examples"] = extra
    if mode == "IMAGE":
        checks = QgsVectorLayer(
            str(gp) + "|layername=image_checks", "image_checks", "ogr"
        )
        if not checks.isValid():
            raise ValueError("Cannot load the image checks.")
        loaded["image_checks"] = checks
    root = project.layerTreeRoot().insertGroup(
        0, "Nepal Road Repair • " + path.name if active else "GalliMaps • Survey repair"
    )

    root.setCustomProperty("nepalRoadRepair/run", str(path.name))

    def add(g, key, title, col, size, visible=False, dash=False, category=None):
        l = loaded[key]
        l.setName(title)
        l.setReadOnly(True)
        point = l.geometryType() == Qgis.GeometryType.Point
        if category:
            field, values = category
            cats = [
                QgsRendererCategory(k, symbol(c, size, point, dash), label)
                for k, c, label in values
            ]
            l.setRenderer(QgsCategorizedSymbolRenderer(field, cats))
        else:
            line = symbol(col, size, point, dash)
            if key in {"original", "reviewed_edges", "survey_candidate", "survey"}:
                casing = symbol("#123039", size + 0.50, False, dash)
                line.insertSymbolLayer(0, casing.symbolLayer(0).clone())
            l.setRenderer(QgsSingleSymbolRenderer(line))
        project.addMapLayer(l, False)
        node = g.insertLayer(0, l) if key == "junctions" else g.addLayer(l)
        node.setExpanded(False)
        node.setItemVisibilityChecked(visible)

    try:
        g = root.addGroup("00   Network review")
        primary = g
        if "fit_examples" in loaded:
            add(g, "fit_examples", "Survey fit samples", "#298f68", 2.3)
        add(g, "review_queue", "Ranked checks", "#dd5e22", 2.0)
        add(g, "end_audit", "Open ends over 0.5 m", "#c49b46", 1.6)
        add(g, "junction_moves", "Junction moves", "#c84873", 2.3)
        add(g, "reviewed_nodes", "Selected nodes", "#2366ac", 1.6)
        add(g, "reviewed_edges", "Selected network", "#00ccb3", 1.02)
        add(g, "survey_candidate", "Survey proposal", "#993c9a", 0.6)
        g = root.addGroup("01   Suggestions")
        add(
            g,
            "link_review",
            "Link proposals",
            "",
            1.22,
            True,
            True,
            (
                "action",
                [
                    ("BRIDGE_TRIAL", "#ff328d", "Trial bridge"),
                    ("CHECK_BRIDGE", "#923b75", "Check bridge"),
                    ("CHECK_LIMIT", "#8e6096", "Check sample limit"),
                    ("CHECK_SIDE", "#975b96", "Check side connection"),
                ],
            ),
        )
        add(
            primary,
            "junctions",
            "Junction decisions",
            "",
            3.8,
            category=(
                "decision",
                [
                    ("SPLIT", "#007966", "Split at existing vertex"),
                    ("NO_TURN", "#974fcc", "Grade protected"),
                    ("CHECK_GATE", "#d07218", "Check gate"),
                    ("CHECK_SITE", "#e3432b", "Check site"),
                ],
            ),
        )
        add(g, "offsets", "Discrepancies over 8 m", "#dc6225", 2.6)
        add(g, "open_ends", "Network open ends", "#a24937", 2.25)
        add(g, "controls", "Route controls", "#153862", 3.5)
        if "image_checks" in loaded:
            add(
                g,
                "image_checks",
                "Image support • review transitions",
                "",
                1.7,
                False,
                False,
                (
                    "state",
                    [
                        (key, c, key)
                        for key, c in [
                            ("SUPPORTED", "#009d77"),
                            ("WEAK", "#bf7e00"),
                            ("RIVAL", "#a12647"),
                            ("CENTRE", "#357890"),
                            ("HOLD", "#bb4a41"),
                            ("NO_COVER", "#aab0b6"),
                            ("PIN", "#33405b"),
                            ("TRANSITION", "#e7732b"),
                        ]
                    ],
                ),
            )
        g = root.addGroup("02   Compare roads")
        add(
            g,
            "matched",
            {
                "IMAGE": "RGB fit • verify",
                "PREVIEW": "Preview only • no imagery",
                "ORDERED": "Ordered fit",
                "TOPOLOGY": "Unshifted roads",
            }.get(mode, "Fitted roads"),
            "#008574",
            0.53,
            True,
        )
        add(g, "original", "Original roads", "#ff8c29", 1.02, True)
        add(
            g,
            "survey",
            "Highway survey",
            "#35a1ff",
            0.95,
            mode != "IMAGE",
            True,
        )
        g = root.addGroup("03   Routing")
        add(g, "network", "Network • no new links", "#107566", 0.62)
        add(g, "bridge_test", "Network + trial bridges", "#bf1b68", 0.66)
        add(g, "route_checks", "Route comparisons", "#365c84", 0.42)
        g = root.addGroup("04   Diagnostics")
        add(g, "scan_before", "Before repair", "#d06a38", 2)
        add(g, "scan_after", "After repair", "#207566", 2)
    except Exception:
        project.removeMapLayers(
            [l.id() for l in loaded.values() if project.mapLayer(l.id())]
        )
        project.layerTreeRoot().removeChildNode(root)
        raise
    return loaded


def portable(folder, views):
    project = QgsProject()
    project.setFilePathStorage(Qgis.FilePathType.Relative)
    loaded = layers(folder, project, False)
    crs = loaded["matched"].crs()
    project.setCrs(crs)
    project.setTitle("Nepal Road Repair 4.4 • GalliMaps")
    project.setBackgroundColor(QColor("#f2f5f5"))
    extent = loaded["matched"].extent()
    extent.scale(1.1)

    def view(label, rect):
        b = QgsBookmark()
        b.setGroup("Survey repair")
        b.setName(label)
        b.setExtent(QgsReferencedRectangle(rect, crs))
        project.bookmarkManager().addBookmark(b)

    view("01   Full network", extent)
    for i, (title, rect) in enumerate(views[:15], 2):
        view("%02d   " % i + title, rect)
    if views:
        extent = views[0][1]
    project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent, crs))
    if not project.write(str(folder / "Review.qgz")):
        raise OSError("Could not save the comparison project.")
    project.clear()
