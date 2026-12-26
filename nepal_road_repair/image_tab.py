"""Satellite AI tab. The input vectors and imagery are read-only."""

from qgis.core import QgsProject, QgsRasterLayer, QgsVectorLayer, Qgis, QgsRectangle
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLabel,
    QComboBox,
    QProgressDialog,
    QFileDialog,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QAbstractItemView,
    QGridLayout,
)
from . import storage as io, vision_io as vio
from .window import button, fill, row, spin, note, CHECKED, UNCHECKED, ROOT


class ImageTab(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.project = QgsProject.instance()
        self.data = None
        self.rows = {}
        self.keys = []
        a = QVBoxLayout(self)
        a.addLayout(
            row(
                QLabel("<b>Fit roads to visible pavement</b>"),
                1,
                button("Load satellite demo", self.demo),
                button("Refresh layers", self.refresh),
            )
        )
        a.addWidget(
            note(
                "Use a local 8-bit RGB GeoTIFF at 1 m/pixel or finer. Read the date and check registration first. This run uses no reference layer."
            )
        )
        self.roads = QComboBox()
        self.image = QComboBox()
        self.eid = QComboBox()
        self.src = QComboBox()
        self.dst = QComboBox()
        for c in (self.roads, self.image, self.eid, self.src, self.dst):
            c.setMinimumContentsLength(10)
            c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        grid = QGridLayout()
        for i, (label, c) in enumerate([("Road layer", self.roads), ("RGB image", self.image)]):
            grid.addWidget(QLabel(label), i, 0)
            grid.addWidget(c, i, 1, 1, 5)
        for i, (label, c) in enumerate(
            [("Edge ID", self.eid), ("From", self.src), ("To", self.dst)]
        ):
            grid.addWidget(QLabel(label), 2, 2 * i)
            grid.addWidget(c, 2, 2 * i + 1)
            grid.setColumnStretch(2 * i + 1, 1)
        a.addLayout(grid)
        self.radius = spin(2, 10, 6)
        self.score = spin(0.45, 0.95, 0.60)
        self.score.setSingleStep(0.05)
        self.score.setSuffix("")
        a.addLayout(
            row(
                QLabel("Search each side"),
                self.radius,
                QLabel("Min. strip score"),
                self.score,
                1,
                button("Scan image only…", self.map_image),
                button("Detect & align".replace("&", "&&"), self.run, True),
            )
        )
        self.summary = note(
            "The detector searches along existing roads. Intersections and endpoints stay fixed."
        )
        a.addWidget(self.summary)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Use", "Edge ID", "Decision", "Peak m", "Span m", "Reason"]
        )
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.cellDoubleClicked.connect(self.zoom)
        self.table.itemChanged.connect(self.tally)
        a.addWidget(self.table, 1)
        self.out = button("Save aligned copy…", self.save, True)
        a.addLayout(
            row(
                button("Zoom to road", self.zoom),
                button("Select proposals", lambda: self.check(True)),
                button("Clear", lambda: self.check(False)),
                1,
                self.out,
            )
        )
        a.addWidget(
            note(
                "Inspect the cyan preview against the original road. Untick doubtful edits. Keep the source and validate results before routing."
            )
        )
        self.roads.currentIndexChanged.connect(self.change_fields)
        for c in [self.eid, self.src, self.dst, self.image]:
            c.currentIndexChanged.connect(self.invalidate)
        for c in [self.radius, self.score]:
            c.valueChanged.connect(self.invalidate)
        self.project.cleared.connect(self.invalidate)
        self.refresh()

    def refresh(self, *_):
        old = self.roads.currentData()
        im = self.image.currentData()
        layers = list(self.project.mapLayers().values())
        fill(
            self.roads,
            [
                (l.name(), l.id())
                for l in layers
                if isinstance(l, QgsVectorLayer)
                and l.isValid()
                and l.geometryType() == Qgis.GeometryType.Line
            ],
            old,
        )
        fill(
            self.image,
            [(l.name(), l.id()) for l in layers if isinstance(l, QgsRasterLayer) and l.isValid()],
            im,
        )
        if old != self.roads.currentData() or not old:
            self.change_fields()
        if im != self.image.currentData():
            self.invalidate()

    def change_fields(self, *_):
        l = self.project.mapLayer(self.roads.currentData() or "")
        cols = [(k, k) for k in l.fields().names()] if l else []
        for w, k, h in zip(
            (self.eid, self.src, self.dst),
            io.detect(l) if l else ("", "", ""),
            ("Feature ID", "Infer XY", "Infer XY"),
        ):
            fill(w, [(h, "")] + cols, k)
        self.invalidate()

    def invalidate(self, *_):
        self.data = None
        self.keys = []
        self.rows = {}
        self.table.setRowCount(0)
        self.out.setEnabled(False)
        self.summary.setText("Check the inputs and run detection. The whole road layer is read.")

    def demo(self, *_):
        try:
            path = ROOT / "samples" / "North"
            img = QgsRasterLayer(str(path.with_suffix(".tif")), "North • WorldView-3 • 27 Apr 2015")
            v = QgsVectorLayer(
                str(path.with_suffix(".geojson")), "North • OSM • 23 Dec 2026", "ogr"
            )
            if not img.isValid() or not v.isValid():
                raise ValueError("Demo data unavailable.")
            vio.style(v, "original")
            group = self.project.layerTreeRoot().insertGroup(0, "North • Historical hill-road demo")
            for layer in (v, img):
                self.project.addMapLayer(layer, False)
                group.addLayer(layer)
            self.refresh()
            self.roads.setCurrentIndex(self.roads.findData(v.id()))
            self.change_fields()
            self.image.setCurrentIndex(self.image.findData(img.id()))
            self.radius.setValue(6)
            self.score.setValue(0.6)
            self.host.zoom_rect(img.extent(), img.crs())
            self.host.footer.setText(
                "2015 © DigitalGlobe / contributors of Open Imagery Network, CC BY 4.0. Roads © OpenStreetMap contributors, ODbL. Historical exercise only."
            )
        except Exception as err:
            self.host.error(err)

    def run(self, *_):
        if self.host.busy:
            return
        self.invalidate()
        self.host.busy = True
        progress = QProgressDialog("Scoring road profiles…", "Cancel", 0, 100, self)
        progress.setMinimumDuration(250)
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)

        def tick(i, n):
            progress.setValue(int(i * 99 / max(1, n)))
            if progress.wasCanceled():
                raise InterruptedError()

        try:
            try:
                from . import vision
            except ImportError as e:
                raise ValueError(
                    "Install QGIS with its matching Python GDAL and NumPy packages. " + str(e)
                )
            img = self.project.mapLayer(self.image.currentData() or "")
            if img is None or img.providerType() != "gdal":
                raise ValueError("Choose a local RGB GeoTIFF in the project.")
            self.file = img.source().split("|")[0]
            data = io.load(
                self.project.mapLayer(self.roads.currentData() or ""),
                tuple(w.currentData() or "" for w in (self.eid, self.src, self.dst)),
                progress=tick,
            )
            results = vision.detect(data, self.file, self.radius.value(), self.score.value(), tick)
            self.rows = results
            self.data = data
            self.keys = sorted(
                results,
                key=lambda k: (
                    ["ADJUST", "REVIEW", "KEEP", "HOLD"].index(results[k].status),
                    -results[k].moved,
                    k,
                ),
            )
            self.table.blockSignals(True)
            self.table.setRowCount(len(self.keys))
            for i, k in enumerate(self.keys):
                f = results[k]
                for j, value in enumerate(
                    ("", k, f.status, f"{f.peak:.1f}", f"{f.moved:.0f}", f.why)
                ):
                    it = QTableWidgetItem(value)
                    it.setToolTip(value)
                    if f.status == "ADJUST":
                        it.setForeground(QColor("#008779"))
                        if j == 0:
                            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                            it.setCheckState(CHECKED)
                    self.table.setItem(i, j, it)
            self.table.blockSignals(False)
            self.table.selectRow(0)
            self.tally()
            self.out.setEnabled(True)
            self.zoom()
            self.host.footer.setText(
                "Double-click a row to zoom and flash its geometry. Saved results include both versions, image hits and a decision log."
            )
        except InterruptedError:
            self.host.footer.setText("Image run cancelled. No output written.")
        except Exception as err:
            self.invalidate()
            self.host.error(err)
        finally:
            self.table.blockSignals(False)
            progress.close()
            self.host.busy = False

    def chosen(self):
        return {
            k
            for i, k in enumerate(self.keys)
            if self.rows[k].status == "ADJUST" and self.table.item(i, 0).checkState() == CHECKED
        }

    def tally(self, *_):
        if self.data:
            count = sum(len(f.observed or []) for f in self.rows.values())
            self.summary.setText(
                f"<b>{len(self.chosen())} selected</b> of {len(self.keys)} roads · {count:,} image hits. ADJUST is a proposal. Other roads stay unchanged."
            )

    def check(self, state):
        self.table.blockSignals(True)
        for i, k in enumerate(self.keys):
            if self.rows[k].status == "ADJUST":
                self.table.item(i, 0).setCheckState(CHECKED if state else UNCHECKED)
        self.table.blockSignals(False)
        self.tally()

    def zoom(self, *_):
        j = self.table.currentRow()
        if j < 0 or not self.data:
            return
        f = self.rows[self.keys[j]]
        g = f.geom or self.data.edges[f.key].g
        p = f.focus
        box = (
            QgsRectangle(p.x() - 56, p.y() - 56, p.x() + 56, p.y() + 56)
            if p
            else g.boundingBox().buffered(15)
        )
        self.host.zoom_rect(box, self.data.crs)
        c = self.host.iface.mapCanvas()
        if hasattr(c, "flashGeometries"):
            c.flashGeometries(
                [g], self.data.crs, QColor("#00ffdf"), QColor(0, 231, 215, 60), 3, 900
            )

    def write(self, path):
        if not self.data:
            raise ValueError("Run detection first.")
        return vio.export(
            path,
            self.data,
            self.rows,
            self.chosen(),
            self.file,
            self.radius.value(),
            self.score.value(),
        )

    def save(self, *_):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save image alignment", "image_alignment.gpkg", "GeoPackage (*.gpkg)"
        )
        if not path:
            return
        if not path.lower().endswith(".gpkg"):
            path += ".gpkg"
        try:
            written = self.write(path)
            vio.add_results(written)
            self.host.footer.setText(
                f"Saved {len(self.chosen())} edits. Cyan is corrected, orange is original. "
                + written
            )
        except Exception as err:
            self.host.error(err)

    def map_image(self, *_):
        if self.host.busy:
            return
        img = self.project.mapLayer(self.image.currentData() or "")
        if not img or img.providerType() != "gdal":
            self.host.error(ValueError("Select a local RGB GeoTIFF. No vector input is needed."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "New 2 m road evidence raster", "image_scores.tif", "GeoTIFF (*.tif)"
        )
        if not path:
            return
        if not path.lower().endswith((".tif", ".tiff")):
            path += ".tif"
        self.host.busy = True
        progress = QProgressDialog(
            "Scanning eight directions without road vectors…", "Cancel", 0, 100, self
        )
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(200)

        def tick(i, n):
            progress.setValue(int(99 * i / n))
            if progress.wasCanceled():
                raise InterruptedError()

        try:
            from . import vision

            output = vision.heatmap(img.source().split("|")[0], path, tick)
            out = vio.score_layer(output)
            self.project.addMapLayer(out)
            self.host.zoom_rect(out.extent(), out.crs())
            self.host.footer.setText(
                "Orange marks strong centre evidence. Field edges and roofs can also score highly. Hide this layer to check the image."
            )
        except InterruptedError:
            self.host.footer.setText("Scan cancelled. No output written.")
        except Exception as err:
            self.host.error(err)
        finally:
            progress.close()
            self.host.busy = False
