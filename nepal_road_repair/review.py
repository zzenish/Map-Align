"""Multi-source review, optional route control and CSV batch runner."""

from pathlib import Path
from collections import Counter
from qgis.core import (
    QgsProject,
    QgsVectorLayer,
    QgsRasterLayer,
    Qgis,
    QgsRectangle,
    QgsLineSymbol,
    QgsSingleSymbolRenderer,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QLabel,
    QVBoxLayout,
    QGridLayout,
    QWidget,
    QAbstractItemView,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QFileDialog,
    QProgressDialog,
    QLineEdit,
    QMessageBox,
)
from .window import button, row, note, spin, fill, CHECKED, UNCHECKED, ROOT
from . import storage as io, vision_io as vio, routes

TABLES = (
    "road_hits",
    "stations",
    "crossings",
    "missing_roads",
    "proposals",
    "corrected",
    "original",
    "comparison",
    "route_checks",
)


def show_result(path):
    project = QgsProject.instance()
    group = project.layerTreeRoot().insertGroup(0, "Road review • " + Path(path).stem)
    for name in TABLES:
        layer = QgsVectorLayer(str(path) + "|layername=" + name, name, "ogr")
        if not layer.isValid():
            raise ValueError("Saved but failed to load " + name)
        if name in ("original", "corrected", "road_hits"):
            vio.style(layer, name)
        if name in ("proposals", "missing_roads"):
            layer.setRenderer(
                QgsSingleSymbolRenderer(
                    QgsLineSymbol.createSimple({"color": "237,65,149", "width": ".6"})
                )
            )
        project.addMapLayer(layer, False)
        node = group.addLayer(layer)
        node.setExpanded(False)
        node.setItemVisibilityChecked(name in ("corrected", "original"))
    return group


class Board(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.project = QgsProject.instance()
        self.result = None
        self.names = []
        a = QVBoxLayout(self)
        self.demo = QComboBox()
        self.demo.addItems(
            ["North • switchback", "Araniko • GPS + satellite", "Araniko • 2016 vs 2026"]
        )
        a.addLayout(
            row(
                QLabel("<b>Road evidence</b>"),
                self.demo,
                button("Load demo", self.example),
                1,
                button("Refresh", self.refresh),
                button("Batch CSV…", self.batch),
            )
        )
        form = QGridLayout()
        self.inputs = {}
        for i, (key, label) in enumerate(
            [
                ("roads", "Roads"),
                ("image", "RGB image"),
                ("gps", "GPS lines"),
                ("osm", "OSM lines"),
                ("grid", "Bend scores"),
                ("key", "Edge ID"),
                ("source", "From node"),
                ("target", "To node"),
            ]
        ):
            c = self.inputs[key] = QComboBox()
            c.setMinimumContentsLength(12)
            c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            c.currentIndexChanged.connect(self.columns if key == "roads" else self.invalidate)
            f = 2 * (i % 2)
            form.addWidget(QLabel(label), i // 2, f)
            form.addWidget(c, i // 2, f + 1)
            form.setColumnStretch(f + 1, 1)
        a.addLayout(form)
        self.radius = spin(2, 10, 6)
        self.cut = spin(0.45, 0.95, 0.6)
        self.cut.setSingleStep(0.05)
        self.cut.setSuffix("")
        for w in (self.radius, self.cut):
            w.valueChanged.connect(self.invalidate)
        a.addLayout(
            row(
                QLabel("Search"),
                self.radius,
                QLabel("Min. strip score"),
                self.cut,
                1,
                button("Analyse roads", self.analyse, True),
            )
        )
        self.info = note("")
        a.addWidget(self.info)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Use", "Method", "Edge", "Rank", "Peak m", "Trips", "Evidence"]
        )
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.itemChanged.connect(self.update_row)
        self.table.cellDoubleClicked.connect(self.preview)
        a.addWidget(self.table, 1)
        self.out = button("Save reviewed copy…", self.save, True)
        a.addLayout(
            row(
                button("Flash proposal", self.preview),
                button("Defaults", lambda: self.pick(True)),
                button("Clear", lambda: self.pick(False)),
                1,
                self.out,
            )
        )
        self.start = QLineEdit()
        self.end = QLineEdit()
        self.start.setPlaceholderText("From node ID")
        self.end.setPlaceholderText("To node ID")
        a.addLayout(
            row(QLabel("Route test"), self.start, self.end, button("Compare routes", self.simulate))
        )
        a.addWidget(
            note(
                "GPS and BEND need review. A check replaces other options on the same edge. Rank is a review aid, not a probability."
            )
        )
        self.project.cleared.connect(self.invalidate)
        self.refresh()

    def value(self, k):
        return self.inputs[k].currentData() or ""

    def layer(self, k):
        return self.project.mapLayer(self.value(k))

    def refresh(self, *_):
        sets = {"roads": [], "image": []}
        for l in self.project.mapLayers().values():
            if (
                isinstance(l, QgsVectorLayer)
                and l.isValid()
                and l.geometryType() == Qgis.GeometryType.Line
            ):
                sets["roads"].append((l.name(), l.id()))
            if isinstance(l, QgsRasterLayer) and l.isValid() and l.providerType() == "gdal":
                sets["image"].append((l.name(), l.id()))
        for k in ("roads", "gps", "osm", "image", "grid"):
            old = self.value(k)
            atlas = sets["image" if k in ("image", "grid") else "roads"]
            fill(
                self.inputs[k],
                [("Choose a line layer" if k == "roads" else "None", "")] + atlas,
                old,
            )
            if self.value(k) != old:
                self.invalidate()
        self.columns()

    def columns(self, *_):
        l = self.layer("roads")
        fields = [(x, x) for x in l.fields().names()] if l else []
        for k, choice in zip(("key", "source", "target"), io.detect(l) if l else ("", "", "")):
            fill(
                self.inputs[k], [("Feature ID" if k == "key" else "Infer XY", "")] + fields, choice
            )
        self.invalidate()

    def invalidate(self, *_):
        self.result = None
        self.names = []
        self.table.setRowCount(0)
        self.out.setEnabled(False)
        self.info.setText(
            "Select at least one evidence layer. Use Scan image only to make a 2 m bend score raster."
        )

    def example(self, *_):
        try:
            idx = self.demo.currentIndex()
            name = "Highway" if idx else "North"
            base = ROOT / "samples"
            group = self.project.layerTreeRoot().insertGroup(0, self.demo.currentText())
            loaded = {}
            for key, suffix in [
                ("roads", "_2016.geojson" if idx == 2 else ".geojson"),
                ("osm", ".geojson"),
                ("gps", "_gps.geojson"),
                ("grid", "_scores.tif"),
                ("image", ".tif"),
            ]:
                if (key == "gps" and not idx) or (key == "osm" and idx != 2):
                    continue
                path = str(base / (name + suffix))
                l = (
                    QgsRasterLayer(path, name + " • " + key)
                    if suffix.endswith(".tif")
                    else QgsVectorLayer(path, name + " • " + key, "ogr")
                )
                if not l.isValid():
                    raise ValueError("Cannot open " + path)
                if key == "roads":
                    vio.style(l, "original")
                loaded[key] = l
                self.project.addMapLayer(l, False)
                group.addLayer(l).setItemVisibilityChecked(key in ("roads", "image"))
            self.refresh()
            for k in ("roads", "gps", "osm", "image", "grid"):
                self.inputs[k].setCurrentIndex(
                    self.inputs[k].findData(loaded[k].id() if k in loaded else "")
                )
            self.columns()
            self.radius.setValue(6.0)
            self.cut.setValue(0.60)
            self.host.zoom_rect(loaded["image"].extent(), loaded["image"].crs())
            self.host.footer.setText(
                "Historical imagery © DigitalGlobe 2015 / contributors of Open Imagery Network. Roads and GPS © OpenStreetMap contributors. Historical test."
            )
        except Exception as ex:
            self.host.error(ex)

    def execute(self, work):
        if self.host.busy:
            return
        self.host.busy = True
        prog = QProgressDialog("Preparing sources…", "Cancel", 0, 100, self)
        prog.setMinimumDuration(200)
        prog.setWindowModality(Qt.WindowModality.ApplicationModal)

        def tick(j, n, label="Analysing evidence…"):
            prog.setLabelText(label)
            prog.setValue(min(99, int(100 * j / n)))
            if prog.wasCanceled():
                raise InterruptedError()

        try:
            work(tick)
        except InterruptedError:
            self.host.footer.setText("Cancelled. Completed batch files are preserved.")
        except Exception as ex:
            self.host.error(ex)
        finally:
            prog.close()
            self.host.busy = False

    def analyse(self, *_):
        def work(tick):
            from . import fusion

            self.invalidate()
            if not self.layer("roads"):
                raise ValueError("Choose a target road layer.")
            paths = [self.layer(k).source() for k in ("roads", "osm", "gps") if self.layer(k)]
            if len(set(paths)) != len(paths):
                raise ValueError("Target, OSM and GPS must be different sources.")
            ds = io.load(
                self.layer("roads"),
                tuple(self.value(k) for k in ("key", "source", "target")),
                progress=tick,
            )

            def path(k):
                return self.layer(k).source().split("|")[0] if self.layer(k) else None

            self.result = fusion.Run(
                ds,
                path("image"),
                self.layer("gps"),
                self.layer("osm"),
                path("grid"),
                self.radius.value(),
                self.cut.value(),
                tick,
            )
            r = self.result
            self.names = sorted(
                r.proposals, key=lambda n: (r.proposals[n].fit.key, not r.proposals[n].default, n)
            )
            self.table.blockSignals(True)
            self.table.setRowCount(len(self.names))
            for i, n in enumerate(self.names):
                p = r.proposals[n]
                f = p.fit
                for j, v in enumerate(
                    ["", p.kind, f.key, str(p.rank), f"{f.peak:.1f}", str(p.votes), p.reason]
                ):
                    it = QTableWidgetItem(v)
                    it.setToolTip(p.reason + " • " + f.key)
                    if j == 1:
                        it.setForeground(QColor("#007b70" if p.default else "#ae5015"))
                    if j == 0:
                        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                        it.setCheckState(CHECKED if p.default else UNCHECKED)
                    self.table.setItem(i, j, it)
            self.table.blockSignals(False)
            self.out.setEnabled(True)
            if self.names:
                self.table.selectRow(0)
            pairs = r.pairs(self.chosen())
            if pairs:
                self.start.setText(pairs[0][0])
                self.end.setText(pairs[0][1])
            else:
                self.start.clear()
                self.end.clear()
            self.tally()
            self.host.footer.setText(
                "Double-click a proposal to flash it. Save to inspect missing roads, crossings and station evidence in QGIS."
            )

        self.execute(work)

    def chosen(self):
        return {
            n for i, n in enumerate(self.names) if self.table.item(i, 0).checkState() == CHECKED
        }

    def pick(self, auto):
        self.table.blockSignals(True)
        for i, n in enumerate(self.names):
            self.table.item(i, 0).setCheckState(
                CHECKED if auto and n in self.result.defaults else UNCHECKED
            )
        self.table.blockSignals(False)
        self.tally()

    def update_row(self, it):
        if it.column() != 0 or not self.result:
            return
        if it.checkState() == CHECKED:
            self.table.blockSignals(True)
            for j, n in enumerate(self.names):
                if (
                    j != it.row()
                    and self.result.proposals[n].fit.key
                    == self.result.proposals[self.names[it.row()]].fit.key
                ):
                    self.table.item(j, 0).setCheckState(UNCHECKED)
            self.table.blockSignals(False)
        self.tally()

    def tally(self):
        r = self.result
        if r:
            self.info.setText(
                f"<b>{len(self.chosen())} selected</b>   /   {len(self.names)} proposals   ·   {len(r.ds.edges)} edges   ·   {len(r.gaps)} missing-road leads   ·   {len(r.grades)} crossings"
            )

    def preview(self, *_):
        j = self.table.currentRow()
        if not self.result or j < 0:
            return
        p = self.result.proposals[self.names[j]]
        f = p.fit
        q = f.focus
        d = 125 if p.kind == "BEND" else 62
        self.host.zoom_rect(
            QgsRectangle(q.x() - d, q.y() - d, q.x() + d, q.y() + d), self.result.ds.crs
        )
        self.host.iface.mapCanvas().flashGeometries(
            [f.geom], self.result.ds.crs, QColor("#00fff0"), QColor(0, 255, 240, 35), 4, 850
        )
        self.host.footer.setText(
            p.reason
            + " • peak displacement "
            + str(round(f.peak, 2))
            + " m. Review the whole edge."
        )

    def pair(self):
        a, b = self.start.text().strip(), self.end.text().strip()
        if a not in self.result.net.nodes or b not in self.result.net.nodes or a == b:
            raise ValueError("Enter two different node IDs present in the source layer.")
        return a, b

    def simulate(self, *_):
        if not self.result:
            return
        try:
            a, b = self.pair()
            res = routes.compare(
                self.result.ds.edges, self.result.selected(self.chosen()), [(a, b)]
            )[0]

            def fmt(x):
                return f"{x:,.1f} m" if x is not None else "no path"

            self.host.footer.setText(
                f"{res[4]}    Before {fmt(res[2])}    /    After {fmt(res[3])}. Local directed distance only. No turn relations."
            )
        except Exception as ex:
            self.host.error(ex)

    def write(self, path):
        if not self.result:
            raise ValueError("Analyse the road layer first.")
        names = self.chosen()
        pairs = self.result.pairs(names)
        if self.start.text() or self.end.text():
            pair = self.pair()
            if pair not in pairs:
                pairs.insert(0, pair)
        return self.result.export(path, names, pairs)

    def save(self, *_):
        p, _ = QFileDialog.getSaveFileName(
            self, "Save reviewed copy", "review.gpkg", "GeoPackage (*.gpkg)"
        )
        if not p:
            return
        try:
            target = self.write(p if p.lower().endswith(".gpkg") else p + ".gpkg")
            show_result(target)
            self.host.footer.setText(
                "Saved "
                + str(len(self.chosen()))
                + " changes. Cyan is the output. Orange is the source. "
                + target
            )
        except Exception as ex:
            self.host.error(ex)

    def batch(self, *_):
        path, _ = QFileDialog.getOpenFileName(self, "Open local job manifest", "", "CSV (*.csv)")
        if not path:
            return
        root = QFileDialog.getExistingDirectory(self, "Output directory for job copies")
        if not root:
            return

        def work(tick):
            from . import jobs

            records, log = jobs.run(path, root, tick)
            counts = Counter(r[1] for r in records)
            msg = "   •   ".join(str(v) + " " + k.lower() for k, v in counts.items())
            self.host.footer.setText(msg + "   /   " + str(log))
            if counts["ERROR"]:
                QMessageBox.warning(self, "Batch job errors", msg + "\nSee " + str(log))

        self.execute(work)
