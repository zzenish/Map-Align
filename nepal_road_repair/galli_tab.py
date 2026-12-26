"""Direct GalliMaps file selection, progress, validation and local review."""

from pathlib import Path
from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QGridLayout,
    QCheckBox,
    QFileDialog,
    QLabel,
    QLineEdit,
    QProgressDialog,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
)
from . import galli, galli_map
from .window import button, row, note, spin


class Input(QLineEdit):
    def __init__(self, suffixes):
        super().__init__()
        self.suffixes = suffixes
        self.setAcceptDrops(True)
        self.setClearButtonEnabled(True)

    def local(self, event):
        paths = event.mimeData().urls()
        if len(paths) == 1 and paths[0].isLocalFile():
            p = Path(paths[0].toLocalFile())
            if (not self.suffixes and p.is_dir()) or (
                p.is_file() and p.suffix.lower() in self.suffixes
            ):
                return str(p)
        return None

    def dragEnterEvent(self, e):
        if self.local(e):
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dropEvent(self, e):
        p = self.local(e)
        if p:
            self.setText(p)
            e.acceptProposedAction()
        else:
            super().dropEvent(e)


class GalliTab(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.message = "Local files only. Each run creates a new folder. Your source layers remain unchanged."
        v = QVBoxLayout(self)
        v.setSpacing(8)
        v.addWidget(
            note(
                "<b>Check pavement and network connections</b> &nbsp; • &nbsp; Select both .shp files. Keep .shx, .dbf and .prj beside each one."
            )
        )
        form = QGridLayout()
        v.addLayout(form)
        self.paths = {}
        for i, (key, title, hint, ext) in enumerate(
            [
                (
                    "roads",
                    "Roads",
                    "sample_road.shp  •  GalliMaps road records",
                    [".shp"],
                ),
                (
                    "highway",
                    "Highway survey",
                    "sample_highway.shp  •  measured reference",
                    [".shp"],
                ),
                (
                    "image",
                    "Road imagery",
                    "Local RGB GeoTIFF  •  leave blank for topology checks",
                    [".tif", ".tiff"],
                ),
                ("output", "Save in", "Choose an existing folder for the results", []),
                (
                    "evidence",
                    "OSM  (optional)",
                    "Built-in Baitadi snapshot  •  or choose local .osm XML",
                    [".osm", ".xml", ".json"],
                ),
            ]
        ):
            edit = Input(ext)
            edit.setPlaceholderText(hint)
            self.paths[key] = edit
            form.addWidget(QLabel(title), i, 0)
            form.addWidget(edit, i, 1)
            form.addWidget(
                button("Browse…", lambda checked=False, k=key: self.browse(k)), i, 2
            )
            edit.textChanged.connect(self.changed)
        form.setColumnStretch(1, 1)
        self.preview = QCheckBox(
            "Survey preview only  •  no imagery required, for review"
        )
        self.sides = QCheckBox("Include side roads with RGB")
        self.sides.setEnabled(False)
        self.sides.toggled.connect(self.changed)
        self.ordered = QCheckBox("Ordered survey fit")
        self.ordered.setToolTip(
            "Align supported road interiors to the survey. Keep endpoints and structures fixed."
        )
        self.preview.setText("Survey preview only")
        self.preview.toggled.connect(
            lambda on: self.ordered.setChecked(False) if on else None
        )
        self.ordered.toggled.connect(
            lambda on: self.preview.setChecked(False) if on else None
        )
        self.ordered.toggled.connect(self.changed)
        v.addLayout(row(self.ordered, 1, self.preview, 1, self.sides))
        self.holds = QLineEdit()
        self.holds.setPlaceholderText(
            "Keep original • optional ranges in m, e.g. NH03_1:20900-21265"
        )
        self.holds.setEnabled(False)
        self.holds.setToolTip(
            "Use the corridor name and survey distances from fit_examples.csv. Separate ranges with commas."
        )
        self.holds.textChanged.connect(self.changed)
        self.ordered.toggled.connect(self.holds.setEnabled)
        for name in ("roads", "highway"):
            self.paths[name].textChanged.connect(lambda *args: self.holds.clear())
        v.addLayout(row(QLabel("Review holds"), self.holds))
        self.approved = QLineEdit()
        self.approved.setPlaceholderText(
            "Optional OSM bridge IDs, only after access and structure checks"
        )
        self.approved.textChanged.connect(self.changed)
        for name in ("roads", "highway", "evidence", "image"):
            self.paths[name].textChanged.connect(lambda *args: self.approved.clear())
        self.preview.toggled.connect(
            lambda checked: self.approved.clear() if checked else None
        )
        self.preview.toggled.connect(
            lambda checked: self.approved.setEnabled(not checked)
        )
        v.addLayout(row(QLabel("Reviewed bridges"), self.approved))
        self.preview.toggled.connect(self.changed)

        def image_mode(text):
            if text.strip():
                self.preview.setChecked(False)
                self.ordered.setChecked(False)
            self.ordered.setEnabled(not bool(text.strip()))
            self.sides.setEnabled(bool(text.strip()))
            self.preview.setEnabled(not bool(text.strip()))

        self.paths["image"].textChanged.connect(image_mode)
        self.cap = spin(0.5, 5.8, 5.8)
        self.cap.valueChanged.connect(self.changed)
        self.go = button("Run repair", self.run, True)
        self.load_button = button("Load run…", self.reopen)
        self.open_button = button("Results folder", self.folder)
        self.dock = None
        self.map_button = button("Map review", self.open_dock, True)
        self.zoom_button = button("View site", self.zoom)
        v.addLayout(
            row(
                QLabel("Maximum shift"),
                self.cap,
                1,
                self.load_button,
                self.open_button,
                self.go,
            )
        )
        self.overview = note("")
        self.overview.setTextFormat(Qt.TextFormat.PlainText)
        self.overview.setStyleSheet(
            "background:#e8f5f1;color:#104840;padding:9px;border-radius:4px;"
        )
        v.addWidget(self.overview)
        self.table = QTableWidget(0, 4)
        self.table.setMinimumHeight(107)
        self.table.setHorizontalHeaderLabels(
            ["Review", "ID or site", "Distance", "Decision"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.Stretch
        )
        self.table.cellDoubleClicked.connect(self.zoom)
        v.addWidget(self.table, 1)
        v.addLayout(
            row(
                note("Double-click a check or open Map review to compare repairs."),
                1,
                self.zoom_button,
                self.map_button,
            )
        )
        self.reset()

    def dispose(self):
        dock, self.dock = self.dock, None
        if dock is not None:
            dock.finish()
            self.host.iface.removeDockWidget(dock)
            dock.deleteLater()

    def open_dock(self, *_, pending=None):
        if not self.result or not self.loaded:
            return
        try:
            from .map_review import MapReview

            if not self.dock:
                self.dock = MapReview(self)
                self.host.iface.addDockWidget(
                    Qt.DockWidgetArea.RightDockWidgetArea, self.dock
                )
            self.dock.show()
            self.dock.raise_()
            self.dock.start(pending)
            self.host.hide()
        except Exception as exc:
            self.dispose()
            self.host.error(exc)

    def reset(self):
        self.dispose()
        self.loaded = {}
        self.map_button.setEnabled(False)
        self.result = None
        self.views = []
        self.table.setRowCount(0)
        self.open_button.setEnabled(False)
        self.zoom_button.setEnabled(False)
        self.overview.setText(
            "Select Ordered survey fit for bounded road alignment. Leave all options off for topology only. Add an RGB image for image fitting."
        )

    def changed(self, *_):
        if self.result:
            self.reset()

    def browse(self, key):
        default = self.paths[key].text().strip()
        if not default and self.paths["roads"].text():
            default = str(Path(self.paths["roads"].text()).parent)
        if key == "output":
            name = QFileDialog.getExistingDirectory(self, "Save results in", default)
        else:
            filt = (
                "RGB GeoTIFF (*.tif *.tiff *.TIF *.TIFF)"
                if key == "image"
                else (
                    "OSM data (*.osm *.xml *.json)"
                    if key == "evidence"
                    else "ESRI Shapefile (*.shp *.SHP)"
                )
            )
            name = QFileDialog.getOpenFileName(self, "Select " + key, default, filt)[0]
        if not name:
            return
        self.paths[key].setText(name)
        if key == "roads":
            f = Path(name)
            other = f.with_name("sample_highway.shp")
            if (
                f.stem.lower() == "sample_road"
                and other.is_file()
                and not self.paths["highway"].text()
            ):
                self.paths["highway"].setText(str(other))
            if not self.paths["output"].text():
                self.paths["output"].setText(str(f.parent))

    def reopen(self, *_, directory=None):
        """Open a completed, intact 4.2 / 4.4 run without executing external code."""
        import json
        from .verify_results import verify

        if self.host.busy:
            return
        choice = directory or QFileDialog.getExistingDirectory(
            self,
            "Select the result folder containing summary.json and road_repair.gpkg",
        )
        if not choice:
            return
        try:
            folder = Path(choice)
            meta = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
            if not str(meta.get("version", "")).startswith(("4.2.", "4.3.", "4.4.")):
                raise ValueError(
                    "Choose a Nepal Road Repair 4.2, 4.3 or 4.4 output folder."
                )
            verify(folder)
            self.reset()
            self.approved.clear()
            self.result = folder
            self.show_output(meta, reopening=True)
            self.open_button.setEnabled(True)
            self.tell(
                "Viewing saved results from "
                + str(folder)
                + ". Run repair uses the input fields above."
            )
            self.open_dock()
        except Exception as exc:
            self.host.error(exc)

    def folder(self, *_):
        if self.result:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.result)))

    def zoom(self, *_):
        i = self.table.currentRow()
        if i < 0 or not self.views:
            return
        if hasattr(self.host.iface, "addDockWidget"):
            return self.open_dock(pending=i)
        self.host.zoom_rect(self.views[i], self.crs)

    def tell(self, text):
        self.message = text
        self.host.footer.setText(text)

    def run(self, *_):
        if self.host.busy:
            return
        args = {k: e.text().strip().strip('"') for k, e in self.paths.items()}
        if not all(args[v] for v in ("roads", "highway", "output")):
            self.tell("Choose both shapefiles and the output folder first.")
            return
        self.reset()
        self.host.busy = True
        self.go.setEnabled(False)
        self.load_button.setEnabled(False)
        dlg = QProgressDialog("Validating inputs…", "Cancel", 0, 100, self)
        dlg.setWindowTitle("Nepal Road Repair 4.4")
        dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)

        def tick(p, label):
            dlg.setLabelText(label)
            dlg.setValue(int(p))
            QApplication.processEvents()
            if dlg.wasCanceled():
                raise InterruptedError()

        try:
            self.result, info = galli.execute(
                args["roads"],
                args["highway"],
                args["output"],
                evidence=args["evidence"] or None,
                cap=self.cap.value(),
                progress=tick,
                image=args["image"] or None,
                preview=self.preview.isChecked(),
                ordered_fit=self.ordered.isChecked(),
                hold_ranges=self.holds.text() if self.ordered.isChecked() else "",
                approved_bridges=self.approved.text().strip(),
                side_roads=self.sides.isChecked(),
            )
            dlg.close()
            self.open_button.setEnabled(True)
            self.tell("Saved in " + str(self.result))
            self.show_output(info)
        except InterruptedError:
            self.tell("Cancelled. No completed results were written.")
        except Exception as exc:
            if self.result:
                self.host.error(
                    ValueError(
                        "Files saved in "
                        + str(self.result)
                        + ". Map preview failed. "
                        + str(exc)
                    )
                )
            else:
                self.host.error(exc)
        finally:
            self.host.busy = False
            self.go.setEnabled(True)
            self.load_button.setEnabled(True)
            dlg.close()
            dlg.deleteLater()

    def show_output(self, info, reopening=False):
        layers = galli_map.layers(self.result, self.host.project)
        if not reopening and info["mode"] == "IMAGE":
            from qgis.core import QgsRasterLayer

            path = self.paths["image"].text().strip().strip('"')
            raster = QgsRasterLayer(path, "Road imagery • " + Path(path).name)
            if raster.isValid():
                pr = self.host.project
                pr.addMapLayer(raster, False)
                pr.layerTreeRoot().children()[0].addLayer(raster)
        self.host.iface.setActiveLayer(layers["matched"])
        self.crs = layers["matched"].crs()
        summary = (
            f"{info['roads_changed']}/{info['original_roads']} roads moved   •   Splits {info['split_sites']}   •   Segments {info['segments']}   •   {info['bridge_trials']} trial bridge"
            + ("" if info["bridge_trials"] == 1 else "s")
        )
        if len(info["metrics"]) == 1:
            a = info["metrics"][0]
            summary += f"\nSurvey median {a['median_before']:.2f} → {a['median_after']:.2f} m    •    {info['offset_runs']} offsets to review"
        if not info["osm_id_matches"]:
            summary += "\nNo matching OSM IDs. Unconfirmed junctions remain unchanged."
        summary = (
            {
                "ORDERED": "Ordered survey fit • verify on site",
                "TOPOLOGY": "Original positions retained",
                "PREVIEW": "SURVEY PREVIEW ONLY",
                "IMAGE": "RGB fit • inspect transitions",
            }[info["mode"]]
            + "   /   "
            + summary
        )
        if info["mode"] == "IMAGE":
            c = info["image_stations"]
            summary += f"\nRGB stations   •   {c.get('SUPPORTED', 0)} supported    •    {c.get('TRANSITION', 0)} transitions    •    {c.get('RIVAL', 0)} competing paths    •    {c.get('NO_COVER', 0)} uncovered"
        details = info["hybrid"]
        summary += f"\n{details['near_misses']} near misses   •   {len(details['approved_keys'])} bridges selected   •   {sum(details['planned_moves'].values())} junction moves for review"
        self.overview.setText(summary)
        items = []

        def add(order, feature, title, name, note, d=None):
            ext = feature.geometry().boundingBox()
            pad = max(45.0, max(ext.width(), ext.height()) * 0.35)
            items.append(
                (
                    order,
                    title,
                    name,
                    "%.2f m" % d if d is not None else "—",
                    note,
                    ext.buffered(pad),
                )
            )

        for f in layers["review_queue"].getFeatures():
            val = f["metres"]
            add(
                int(f["priority"]),
                f,
                f["kind"],
                f["parent"],
                f["detail"],
                float(val) if isinstance(val, (float, int)) else None,
            )
        if "image_checks" in layers:
            last = {}
            for f in layers["image_checks"].getFeatures():
                label = f["state"]
                if label not in ("TRANSITION", "RIVAL", "HOLD", "WEAK", "NO_COVER"):
                    continue
                key = (f["parent"], label)
                if key in last and f["chain_m"] - last[key] < 60:
                    continue
                last[key] = f["chain_m"]
                add(
                    2,
                    f,
                    label,
                    f["parent"],
                    f"Check at {f['chain_m']:.0f} m along source road. See image_checks for every station.",
                )
                if len(items) > 2000:
                    break
        items.sort(
            key=lambda v: (
                v[0],
                -float(v[3].split()[0]) if v[0] == 3 and v[3] != "—" else 0,
            )
        )
        self.checks = items
        self.loaded = layers
        self.info = info
        self.map_button.setEnabled(True)
        self.table.setRowCount(len(items))
        for j, (_, title, name, d, note_, rect) in enumerate(items):
            self.views.append(rect)
            for i, text in enumerate(
                [title.replace("_", " ").capitalize(), name, d, note_]
            ):
                cell = QTableWidgetItem(str(text))
                cell.setToolTip(str(text))
                self.table.setItem(j, i, cell)
        self.zoom_button.setEnabled(bool(items))
        if items:
            self.table.selectRow(0)
        self.host.zoom_rect(layers["matched"].extent(), self.crs)
