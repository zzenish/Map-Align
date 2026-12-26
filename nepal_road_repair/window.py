"""Main menu, two-stage review and GeoPackage export for Nepal Road Repair."""

import traceback
from collections import Counter
from datetime import datetime
from pathlib import Path

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

try:
    from qgis.PyQt.QtGui import QAction
except ImportError:
    from qgis.PyQt.QtWidgets import QAction
from qgis.core import (
    Qgis,
    QgsCoordinateTransform,
    QgsMessageLog,
    QgsProject,
    QgsRectangle,
    QgsVectorLayer,
)

from . import engine as en
from . import storage as io

ROOT = Path(__file__).resolve().parent
TITLE = "Nepal Road Repair"
CITIES = {
    "Pipal": "Pipal Bhanjyan",
    "Tansen": "Tansen",
    "Dhankuta": "Dhankuta",
    "Naubise": "Naubise",
}
CHECKED = Qt.CheckState.Checked
UNCHECKED = Qt.CheckState.Unchecked


class Plugin:
    def __init__(self, iface):
        self.iface = iface
        self.dlg = None
        self.action = None

    def initGui(self):
        self.action = QAction(QIcon(str(ROOT / "icon.svg")), TITLE, self.iface.mainWindow())
        self.action.triggered.connect(self.run)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu("&" + TITLE, self.action)

    def unload(self):
        if self.dlg:
            self.dlg.galli.dispose()
            self.dlg.close()
            self.dlg.deleteLater()
            self.dlg = None
        if self.action:
            self.iface.removePluginMenu("&" + TITLE, self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action.deleteLater()
            self.action = None

    def run(self):
        if not self.dlg:
            self.dlg = RoadDialog(self.iface)
        self.dlg.refresh()
        self.dlg.ai.refresh()
        self.dlg.show()
        self.dlg.raise_()
        self.dlg.activateWindow()


def note(text):
    n = QLabel(text)
    n.setWordWrap(True)
    return n


def row(*items):
    a = QHBoxLayout()
    for w in items:
        if isinstance(w, int):
            a.addStretch(w)
        else:
            a.addWidget(w)
    return a


def button(text, func, primary=False):
    b = QPushButton(text)
    b.clicked.connect(func)
    b.setAutoDefault(False)
    if primary:
        b.setObjectName("primary")
    return b


def spin(lo, hi, v):
    a = QDoubleSpinBox()
    a.setRange(lo, hi)
    a.setDecimals(2)
    a.setValue(v)
    a.setSuffix(" m")
    a.setSingleStep(0.5)
    return a


def fill(combo, rows, desired=None):
    combo.blockSignals(True)
    combo.clear()
    for txt, val in rows:
        combo.addItem(txt, val)
    combo.setCurrentIndex(max(0, combo.findData(desired)))
    combo.blockSignals(False)


def sample(key, exercise):
    root = ROOT / "samples"
    if key == "junctions":
        paths = [("junctions", "Simulated junctions"), ("junctions_ref", "Bend reference")]
    elif exercise:
        paths = [
            (key + "_exercise", CITIES[key] + " • practice faults"),
            (key + "_reference", CITIES[key] + " • paired reference"),
        ]
    else:
        paths = [("", CITIES[key] + " • OSM roads")]
    result = []
    for name, title in paths:
        src = (
            str(root / "exercises.gpkg") + "|layername=" + name
            if name
            else str(root / (key + ".geojson"))
        )
        l = QgsVectorLayer(src, title, "ogr")
        if not l.isValid():
            raise ValueError("Sample missing. Reinstall the complete plugin ZIP.")
        l.setReadOnly(True)
        io.style(l, "original" if name.endswith(("reference", "_ref")) else "input")
        if key != "junctions" and hasattr(l, "serverProperties"):
            l.serverProperties().setAttribution(
                "© OpenStreetMap contributors • Geofabrik • ODbL 1.0"
            )
        result.append(l)
    return result


class RoadDialog(QDialog):
    def __init__(self, iface):
        super().__init__(iface.mainWindow())
        self.iface = iface
        self.project = QgsProject.instance()
        self.setWindowTitle(TITLE + "  •  4.4")
        self.setWindowIcon(QIcon(str(ROOT / "icon.svg")))
        self.resize(960, 702)
        self.setMinimumSize(680, 520)
        self.setStyleSheet(
            "QLabel#hero{color:#ecfbff;background:#12384a;font-size:18px;font-weight:bold;padding:12px 16px;border-radius:6px;} QPushButton{padding:5px 10px;} QPushButton#primary{background:#007569;color:white;border-radius:4px;font-weight:bold;padding:8px 15px;} QPushButton#primary:hover{background:#005f55;} QPushButton#primary:disabled{background:#6d878e;} QComboBox,QDoubleSpinBox,QLineEdit{min-height:24px;}"
        )
        self.ds = None
        self.busy = False
        self.issues = []
        self.preview_id = None
        self.loaded_id = None
        layout = QVBoxLayout(self)
        hero = QLabel("Nepal Road Repair 4.4     /     Road network audit")
        hero.setObjectName("hero")
        layout.addWidget(hero)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        page = QWidget()
        self.tabs.addTab(page, "1   Input and checks")
        a = QVBoxLayout(page)
        a.addWidget(
            note(
                "<b>Try an offline sample</b> &nbsp; • &nbsp; © OpenStreetMap contributors, 23 Dec 2026 via Geofabrik"
            )
        )
        self.place = QComboBox()
        for k, v in CITIES.items():
            self.place.addItem(v, k)
        self.place.addItem("Junction lab (synthetic)", "junctions")
        self.ex = QCheckBox("Use practice faults + reference")
        self.ex.setChecked(True)
        self.place.currentIndexChanged.connect(
            lambda *_: self.ex.setEnabled(self.place.currentData() != "junctions")
        )
        a.addLayout(row(self.place, self.ex, 1, button("Load sample", self.open_sample)))
        a.addSpacing(6)
        a.addLayout(row(QLabel("<b>Road network</b>"), 1, button("Refresh layers", self.refresh)))
        self.source = QComboBox()
        self.key = QComboBox()
        self.src = QComboBox()
        self.dst = QComboBox()
        self.ref = QComboBox()
        self.refkey = QComboBox()
        for w in (self.source, self.ref, self.key, self.src, self.dst, self.refkey):
            w.setMinimumContentsLength(9)
            w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        a.addWidget(self.source)
        g = QGridLayout()
        for c, (t, w) in enumerate(
            [("Unique edge ID", self.key), ("Start node", self.src), ("End node", self.dst)]
        ):
            g.addWidget(QLabel(t), 0, c)
            g.addWidget(w, 1, c)
        g.addWidget(QLabel("Trusted matching centreline layer (optional)"), 2, 0, 1, 2)
        g.addWidget(QLabel("Reference ID"), 2, 2)
        g.addWidget(self.ref, 3, 0, 1, 2)
        g.addWidget(self.refkey, 3, 2)
        self.source.currentIndexChanged.connect(self.source_changed)
        self.ref.currentIndexChanged.connect(self.ref_changed)
        self.radius = spin(0.1, 50, 6)
        self.limit = spin(0.1, 30, 2)
        self.cap = spin(0.1, 100, 8)
        for c, (t, w) in enumerate(
            [
                ("Gap / tail search", self.radius),
                ("Offset alert above", self.limit),
                ("Max reference shift", self.cap),
            ]
        ):
            g.addWidget(QLabel(t), 4, c)
            g.addWidget(w, 5, c)
            g.setColumnStretch(c, 1)
        a.addLayout(g)
        self.ends = QCheckBox("Also list isolated degree-one ends (can be numerous)")
        a.addWidget(self.ends)
        a.addWidget(
            note(
                "Use an entire 2D line layer, one physical edge per row. Blank node fields infer identity from matching endpoints only. A reference must share the same IDs and extents."
            )
        )
        a.addStretch(1)
        a.addLayout(
            row(QLabel("Your input stays unchanged."), 1, button("Scan roads", self.run_scan, True))
        )
        p = QWidget()
        self.tabs.addTab(p, "2   Review and repair")
        self.tabs.setTabEnabled(1, False)
        b = QVBoxLayout(p)
        self.summary = note("")
        b.addWidget(self.summary)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by type, ID or action")
        self.search.textChanged.connect(self.filter_list)
        self.counter = QLabel()
        b.addLayout(
            row(
                self.search,
                button("Auto only", self.automatic),
                button("Stage gaps / tails", self.stage),
                button("Clear", self.clear),
                self.counter,
            )
        )
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Apply", "Case", "Finding", "m", "Decision", "Action", "Edge ID"]
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.currentCellChanged.connect(self.describe)
        self.table.cellDoubleClicked.connect(self.zoom)
        self.table.itemChanged.connect(self.tally)
        b.addWidget(self.table)
        self.detail = note("")
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setMinimumHeight(42)
        b.addWidget(self.detail)
        b.addLayout(
            row(
                button("Zoom to finding", self.zoom),
                button("Show points", self.add_preview),
                1,
                button("Save repaired copy…", self.save, True),
            )
        )
        b.addWidget(
            note(
                "Only checked cases are applied, including hidden rows. “Verify” requires your inspection. Locked cases stay in the audit. Each export starts from the scanned snapshot."
            )
        )
        from .image_tab import ImageTab

        self.ai = ImageTab(self)
        self.tabs.addTab(self.ai, "Satellite AI")
        self.tabs.currentChanged.connect(lambda i: self.ai.refresh() if i == 2 else None)
        from .review import Board

        self.board = Board(self)
        self.tabs.addTab(self.board, "Evidence review")
        self.tabs.currentChanged.connect(
            lambda i: self.board.refresh() if i == 3 and not self.board.result else None
        )
        from .galli_tab import GalliTab

        self.galli = GalliTab(self)
        self.tabs.addTab(self.galli, "GalliMaps")
        h = QTextBrowser()
        h.setOpenExternalLinks(True)
        h.setHtml((ROOT / "help.html").read_text(encoding="utf-8"))
        self.tabs.addTab(h, "Guide")
        self.footer = note("Load a sample or choose a project layer. No online services are used.")
        self.footer.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.footer)
        for w in (self.key, self.src, self.dst, self.refkey):
            w.currentIndexChanged.connect(self.invalidate)
        for w in (self.radius, self.limit, self.cap):
            w.valueChanged.connect(self.invalidate)
        self.ends.toggled.connect(self.invalidate)
        self.project.cleared.connect(self.project_reset)
        self.tabs.setCurrentWidget(self.galli)
        self.tabs.currentChanged.connect(self.hint_for_page)
        self.hint_for_page(self.tabs.currentIndex())
        self.refresh()

    def hint_for_page(self, *_):
        if self.tabs.currentWidget() == self.galli:
            self.footer.setText(self.galli.message)
        elif self.footer.text() == self.galli.message:
            self.footer.setText("Source files are kept unchanged. All processing is local.")

    def project_reset(self):
        self.galli.reset()
        self.invalidate()
        self.preview_id = None
        self.loaded_id = None

    def invalidate(self, *_):
        self.ds = None
        self.issues = []
        self.tabs.setTabEnabled(1, False)
        self.table.setRowCount(0)

    def refresh(self, *_):
        old = self.source.currentData()
        ref = self.ref.currentData()
        layers = [
            l
            for l in self.project.mapLayers().values()
            if isinstance(l, QgsVectorLayer)
            and l.isValid()
            and l.geometryType() == Qgis.GeometryType.Line
        ]
        active = self.iface.activeLayer()
        options = [(l.name() + "  ·  " + l.crs().authid(), l.id()) for l in layers]
        fill(self.source, options, old or (active.id() if active else None))
        fill(self.ref, [("No reference", None)] + options, ref)
        if old != self.source.currentData() or not old:
            self.source_changed()
        elif ref != self.ref.currentData():
            self.ref_changed()

    def source_changed(self, *_):
        self.invalidate()
        l = self.project.mapLayer(self.source.currentData() or "")
        cols = [(f, f) for f in l.fields().names()] if l else []
        for w, k, h in zip(
            (self.key, self.src, self.dst),
            io.detect(l) if l else ("", "", ""),
            ("Use feature ID", "Infer from XY", "Infer from XY"),
        ):
            fill(w, [(h, "")] + cols, k)
        fill(
            self.ref,
            [(self.ref.itemText(j), self.ref.itemData(j)) for j in range(self.ref.count())],
            None,
        )
        self.ref_changed()

    def ref_changed(self, *_):
        self.invalidate()
        l = self.project.mapLayer(self.ref.currentData() or "")
        fill(self.refkey, [(f, f) for f in l.fields().names()] if l else [], self.key.currentData())
        self.refkey.setEnabled(bool(l))

    def error(self, err):
        self.footer.setText("Operation stopped. " + str(err))
        QgsMessageLog.logMessage(traceback.format_exc(), TITLE, Qgis.MessageLevel.Warning)
        QMessageBox.warning(self, TITLE, str(err))

    def open_sample(self, *_):
        try:
            k = self.place.currentData()
            layers = sample(k, self.ex.isChecked())
            group = self.project.layerTreeRoot().insertGroup(
                0, "Road sample • " + self.place.currentText()
            )
            for l in layers:
                self.project.addMapLayer(l, False)
                group.addLayer(l)
            self.iface.setActiveLayer(layers[0])
            self.refresh()
            self.source.setCurrentIndex(self.source.findData(layers[0].id()))
            self.source_changed()
            if len(layers) > 1:
                self.ref.setCurrentIndex(self.ref.findData(layers[1].id()))
            self.zoom_rect(layers[0].extent(), layers[0].crs())
            self.footer.setText(
                ("Practice data with known errors. " if len(layers) > 1 else "OSM extract. ")
                + str(layers[0].featureCount())
                + " edges loaded. Select Scan roads."
            )
        except Exception as e:
            self.error(e)

    def zoom_rect(self, rect, crs):
        c = self.iface.mapCanvas()
        dst = c.mapSettings().destinationCrs()
        if not dst.isValid():
            dst = crs
        r = QgsCoordinateTransform(crs, dst, self.project).transformBoundingBox(rect)
        r.scale(1.1)
        c.setExtent(r)
        c.refresh()

    def zoom(self, *_):
        j = self.table.currentRow()
        if j >= 0 and self.ds and j < len(self.issues):
            p = self.issues[j].p
            d = max(25, self.radius.value() * 3)
            self.zoom_rect(QgsRectangle(p.x() - d, p.y() - d, p.x() + d, p.y() + d), self.ds.crs)
            if hasattr(self.iface.mapCanvas(), "flashGeometries"):
                self.iface.mapCanvas().flashGeometries([en.pt(p)], self.ds.crs)

    def run_scan(self, *_):
        if self.busy:
            return
        self.invalidate()
        self.busy = True
        progress = QProgressDialog("Reading road features…", "Cancel", 0, 100, self)
        progress.setMinimumDuration(300)
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)

        def tick(j, n, base, span):
            progress.setValue(int(base + span * j / max(1, n)))
            if progress.wasCanceled():
                raise InterruptedError()

        try:
            layer = self.project.mapLayer(self.source.currentData() or "")
            ref = self.project.mapLayer(self.ref.currentData() or "")
            if self.ref.currentData() and not ref:
                raise ValueError("Refresh the reference layer list.")
            keys = tuple(w.currentData() or "" for w in (self.key, self.src, self.dst))
            if self.cap.value() < self.limit.value():
                raise ValueError("Max reference shift must be at least the alert threshold.")
            data = io.load(
                layer, keys, ref, self.refkey.currentData(), lambda j, n: tick(j, n, 0, 30)
            )
            self.options = (
                self.radius.value(),
                self.limit.value(),
                self.cap.value(),
                self.ends.isChecked(),
            )
            progress.setLabelText("Checking nodes, geometry and intersections…")
            found, comps = en.scan(
                data.edges, data.refs, *self.options, progress=lambda j, n: tick(j, n, 30, 69)
            )
            self.ds = data
            self.issues = found
            self.loaded_id = layer.id()
            progress.setValue(100)
            self.summary.setTextFormat(Qt.TextFormat.PlainText)
            self.summary.setText(
                f"{data.name}   /   {data.crs.authid()}\n{len(data.edges):,} edges   •   {comps} components   •   {len(found)} findings   •   Reference pairs  {len(data.refs)}"
            )
            self.table.blockSignals(True)
            self.table.setRowCount(len(found))
            for j, v in enumerate(found):
                cols = [
                    "",
                    str(j + 1),
                    v.code,
                    "" if v.value is None else f"{v.value:.2f}",
                    "Auto" if v.auto else "Verify" if v.action else "Locked",
                    v.action or "inspect",
                    v.keys[0],
                ]
                for i, s in enumerate(cols):
                    w = QTableWidgetItem(s)
                    if i == 0 and v.action:
                        w.setFlags(w.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                        w.setCheckState(CHECKED if v.auto else UNCHECKED)
                    elif i == 0:
                        w.setText("—")
                    w.setToolTip(v.reason)
                    self.table.setItem(j, i, w)
            self.table.blockSignals(False)
            self.search.clear()
            self.filter_list()
            self.tabs.setTabEnabled(1, True)
            self.tabs.setCurrentIndex(1)
            self.tally()
            if found:
                self.table.setCurrentCell(0, 2)
                self.describe()
            else:
                self.detail.setText(
                    "No findings for these rules. Missing evidence and untested restrictions are still unknown."
                )
            self.footer.setText(
                "Double-click a row to zoom. Save to a new GeoPackage to run the repairs and recheck."
            )
            self.add_preview()
        except InterruptedError:
            self.footer.setText("Scan cancelled. No input was changed.")
        except Exception as err:
            self.error(err)
        finally:
            self.busy = False
            progress.close()
            progress.deleteLater()
            self.table.blockSignals(False)

    def add_preview(self, *_):
        if not self.ds:
            return
        if self.preview_id:
            prev = self.project.mapLayer(self.preview_id)
            if (
                prev
                and prev.customProperty("nepal_road_repair/temporary", False)
                and not prev.isEditable()
            ):
                self.project.removeMapLayer(prev.id())
        preview = io.issue_layer(self.ds.crs, self.issues, "Review points • " + self.ds.name)
        preview.setReadOnly(True)
        preview.setCustomProperty("skipMemoryLayersCheck", 1)
        preview.setCustomProperty("nepal_road_repair/temporary", True)
        io.style(preview, "audit")
        self.project.addMapLayer(preview)
        self.preview_id = preview.id()

    def filter_list(self, *_):
        s = self.search.text().strip().lower()
        for j, v in enumerate(self.issues):
            self.table.setRowHidden(j, s not in (" ".join((v.code, v.action, *v.keys))).lower())

    def describe(self, *_):
        j = self.table.currentRow()
        if j >= 0 and j < len(self.issues):
            v = self.issues[j]
            self.detail.setText(v.reason + "   Edges  " + ", ".join(v.keys)[:160])

    def chosen(self):
        return [
            j
            for j, v in enumerate(self.issues)
            if v.action and self.table.item(j, 0).checkState() == CHECKED
        ]

    def tally(self, *_):
        self.counter.setText(f"{len(self.chosen())} selected")

    def _pick(self, auto):
        self.table.blockSignals(True)
        for j, v in enumerate(self.issues):
            if v.action:
                self.table.item(j, 0).setCheckState(CHECKED if auto and v.auto else UNCHECKED)
        self.table.blockSignals(False)
        self.tally()

    def automatic(self, *_):
        self._pick(True)

    def stage(self, *_):
        # User explicitly opts in to inference for the visible subset.
        self.table.blockSignals(True)
        for j, v in enumerate(self.issues):
            if not self.table.isRowHidden(j) and v.action in ("extend", "trim"):
                self.table.item(j, 0).setCheckState(CHECKED)
        self.table.blockSignals(False)
        self.tally()
        self.footer.setText(
            "Geometric candidates staged. Check for barriers, access, hairpins and grade before saving."
        )

    def clear(self, *_):
        self._pick(False)

    def write(self, path):
        if self.ds is None:
            raise ValueError("Scan a network first.")
        selected = self.chosen()
        fixed = en.repair(self.ds.edges, self.issues, selected)
        remaining, n = en.scan(
            fixed, {k: r for k, r in self.ds.refs.items() if k in fixed}, *self.options
        )
        path = io.export(path, self.ds, fixed, self.issues, remaining)
        output = io.load_outputs(path)
        if self.preview_id and self.project.mapLayer(self.preview_id):
            node = self.project.layerTreeRoot().findLayer(self.preview_id)
            if node:
                node.setItemVisibilityChecked(False)
        self.iface.setActiveLayer(output[2])
        count = Counter(v.status for v in self.issues)
        text = f"{count['Applied']} repairs applied • {count['Conflict']} conflicts • {count['Rejected']} rejected • {len(remaining)} findings on recheck • {n} components."
        self.footer.setText(text + "  Saved to " + str(path))
        return text

    def save(self, *_):
        if not self.ds or self.busy:
            return
        if any(not self.issues[j].auto for j in self.chosen()):
            if (
                QMessageBox.question(
                    self,
                    TITLE,
                    "Have you verified access, grade and connectivity for every manually selected case? Only approve verified junctions.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
        proposed = Path.home() / datetime.now().strftime("roads_%Y%m%d_%H%M%S.gpkg")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save a new road package", str(proposed), "GeoPackage (*.gpkg)"
        )
        if not path:
            return
        if not path.lower().endswith(".gpkg"):
            path += ".gpkg"
        self.busy = True
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            msg = self.write(path)
        except Exception as e:
            self.error(e)
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.busy = False
        QMessageBox.information(
            self,
            TITLE,
            msg
            + "\n\nUse rr_id, rr_from and rr_to in the corrected layer. Original columns are retained for provenance. Inspect the audit and remaining layers before use.",
        )
