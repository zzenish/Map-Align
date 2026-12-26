"""Read-only QGIS dock. All map comparisons use the layers from one run."""

from dataclasses import dataclass
from qgis.core import (
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsPointXY,
    QgsRectangle,
)
from qgis.gui import QgsVertexMarker
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QDockWidget,
    QWidget,
    QVBoxLayout,
    QLabel,
    QComboBox,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QAbstractItemView,
    QHeaderView,
    QButtonGroup,
)
from .window import button, row


@dataclass
class Site:
    kind: str
    ref: str
    metric: str
    detail: str
    point: QgsPointXY
    shape: str = ""

    def label(self):
        return {
            "FIT": "Survey fit",
            "SPLIT": self.shape + " junction",
            "NO_TURN": "Separate levels",
            "BRIDGE_TRIAL": "Bridge trial",
            "PROPOSED": "Tier " + self.shape + " move",
            "OFFSET_C": "Offset C",
            "OFFSET_B": "Offset B",
        }.get(self.kind, self.kind.replace("_", " ").capitalize())


def segment_ends(layer, point):
    """Count actual endpoints at this vertex, including both ends of a loop."""
    query = QgsFeatureRequest().setFilterRect(
        QgsRectangle.fromCenterAndSize(point, 0.04, 0.04)
    )
    query.setNoAttributes()
    count = 0
    for f in layer.getFeatures(query):
        g = f.geometry()
        for line in (g.asMultiPolyline() if g.isMultipart() else [g.asPolyline()]):
            if line:
                count += sum(t.distance(point) <= 0.002 for t in (line[0], line[-1]))
    return count


STYLE = """
QWidget#reviewBody {background:#f5f8f7;}
#reviewBody QLabel {font-size:13px;color:#183941;}
#reviewBody QLabel#stats {background:#102d35;color:#dcfff7;font-size:14px;
    font-weight:600;padding:12px;border-radius:4px;}
#reviewBody QLabel#status {font-size:16px;font-weight:600;}
#reviewBody QLabel#legend {font-weight:600;background:#e2eeeb;padding:7px;border-radius:3px;}
#reviewBody QLineEdit, #reviewBody QComboBox, #reviewBody QTableWidget {
    font-size:13px;color:#16373e;background:white;border:1px solid #cbdad8;
    selection-background-color:#006f65;selection-color:white;alternate-background-color:#edf5f3;}
#reviewBody QComboBox, #reviewBody QLineEdit {min-height:26px;padding-left:6px;}
#reviewBody QTableWidget::item:selected {background:#006f65;color:white;}
#reviewBody QHeaderView::section {background:#e1eeec;font-size:12px;color:#24484c;
    padding:7px;border:none;font-weight:600;}
#reviewBody QPushButton {border:1px solid #bad1cc;background:white;color:#133a40;
    border-radius:4px;padding:7px 9px;font-size:13px;}
#reviewBody QPushButton:hover {border-color:#008170;}
#reviewBody QPushButton:checked {background:#006f65;border-color:#006f65;color:white;font-weight:bold;}
#reviewBody QPushButton:disabled {color:#8ba4a0;background:#edf2f1;}
"""


class MapReview(QDockWidget):
    def __init__(self, tab):
        super().__init__("Nepal Road Repair 4.4", tab.host.iface.mainWindow())
        self.setObjectName("NepalRoadRepairMapReview")
        self.tab, self.project = tab, tab.host.project
        self.canvas = tab.host.iface.mapCanvas()
        self.ids = {k: v.id() for k, v in tab.loaded.items()}
        self.groups = []
        self.active = False
        self.marker = None
        self.saved = {}
        self.current = None
        self.count_cache = {}
        self.rows = []
        self.items = self.read()
        self.setMinimumWidth(368)
        body = QWidget()
        body.setObjectName("reviewBody")
        self.setWidget(body)
        self.setStyleSheet(STYLE)
        box = QVBoxLayout(body)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(8)

        def label(name):
            item = QLabel()
            item.setObjectName(name)
            item.setWordWrap(True)
            item.setTextFormat(Qt.TextFormat.PlainText)
            box.addWidget(item)
            return item

        self.stats = label("stats")
        self.stats.setText(
            f"{len(self.items[2])} repaired junctions    /    {len(self.items[0])} pending"
        )
        self.filter = QComboBox()
        for title, sites in zip(
            [
                "Pending review",
                "Faults • offsets and gaps",
                "Repaired junctions",
                "Protected crossings",
                "Proposed moves",
                "Aligned roads • sample sites",
            ],
            self.items,
        ):
            self.filter.addItem(f"{title}   ({len(sites)})")
        box.addWidget(self.filter)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a site, road ID or check")
        self.search.setClearButtonEnabled(True)
        box.addWidget(self.search)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Check", "Site / ID", "Measure"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setMinimumHeight(100)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.table.setColumnWidth(1, 103)
        self.table.setColumnWidth(2, 90)
        box.addWidget(self.table, 1)
        self.prev = button("Previous", lambda: self.step(-1))
        self.next = button("Next", lambda: self.step(1))
        self.position = QLabel()
        box.addLayout(row(self.prev, 1, self.position, 1, self.next))
        self.status = label("status")
        self.note = label("note")
        self.note.setMinimumHeight(52)
        self.before = button("Before", self.compare)
        self.after = button("Inspect", self.compare)
        self.group = QButtonGroup(self)
        for btn in (self.before, self.after):
            btn.setCheckable(True)
            self.group.addButton(btn)
        self.after.setChecked(True)
        box.addLayout(row(self.before, self.after))
        self.legend = label("legend")
        self.zoom_btn = button("Zoom to site", self.zoom)
        box.addLayout(row(self.zoom_btn, button("Back to setup", self.back)))
        self.filter.currentIndexChanged.connect(self.change)
        self.search.textChanged.connect(self.populate)
        self.table.currentCellChanged.connect(self.select)
        self.canvas.destinationCrsChanged.connect(self.mark)
        self.project.layersWillBeRemoved.connect(self.removing)
        self.visibilityChanged.connect(self.visibility)

    def read(self):
        pending = [
            Site(k, str(i), d, str(n), rect.center())
            for _, k, i, d, n, rect in self.tab.checks
        ]
        faults = [
            r
            for r in pending
            if r.kind in ("NEAR_MISS", "POSSIBLE_GAP") or r.kind.startswith("OFFSET_")
        ]
        splits, protected, proposals = [], [], []
        for f in self.tab.loaded["junctions"].getFeatures():
            k = f["decision"]
            if k not in ("SPLIT", "NO_TURN"):
                continue
            obj = Site(
                k,
                str(f["site"]),
                "Split" if k == "SPLIT" else "No turn",
                str(f["parents"]).replace("|", " + "),
                f.geometry().asPoint(),
                str(f["form"]),
            )
            (splits if k == "SPLIT" else protected).append(obj)
        for f in self.tab.loaded["junction_moves"].getFeatures():
            if f["decision"] == "PROPOSED":
                proposals.append(
                    Site(
                        "PROPOSED",
                        str(f["site"]),
                        "%.2f m" % f["move_m"],
                        str(f["parents"]).replace("|", " + "),
                        f.geometry().asPoint(),
                        str(f["tier"]),
                    )
                )
        result = (pending, faults, splits, protected, proposals)
        if "fit_examples" in self.tab.loaded:
            examples = []
            for f in self.tab.loaded["fit_examples"].getFeatures():
                a, b, m = f["old_m"], f["new_m"], f["chain_m"]
                text = (
                    f"{f['corridor']}  •  survey km {m/1000:.3f}\n"
                    f"Distance to survey: {a:.2f} → {b:.2f} m. "
                    "Check the pavement independently."
                )
                examples.append(
                    Site(
                        "FIT",
                        str(f["site"]),
                        "%.2f m" % f["gain_m"],
                        text,
                        f.geometry().asPoint(),
                    )
                )
            result += (sorted(examples, key=lambda x: x.ref),)
        return result

    def nodes(self):
        tree = self.project.layerTreeRoot()
        return {k: tree.findLayer(uid) for k, uid in self.ids.items()}

    def removing(self, removed):
        if any(uid in removed for uid in self.ids.values()):
            self.finish()
            self.hide()
            self.tab.map_button.setEnabled(False)
            self.tab.zoom_button.setEnabled(False)
            self.tab.loaded = {}
            self.tab.tell(
                "A review layer was removed. Run repair again to rebuild the map."
            )

    def visibility(self, visible):
        if not visible:
            self.finish()
        elif not self.active and self.tab.loaded:
            self.start()

    def start(self, pending=None):
        if not self.active:
            nodes = self.nodes()
            if not all(nodes.values()):
                raise ValueError("Result layers were removed. Run repair again.")
            self.saved = {k: n.itemVisibilityChecked() for k, n in nodes.items()}
            # Do not draw output from earlier plugin runs over this comparison.
            self.groups = []
            active_group = nodes["original"].parent().parent()
            for group in self.project.layerTreeRoot().children():
                if not group.customProperty("nepalRoadRepair/run", ""):
                    continue
                self.groups.append((group, group.itemVisibilityChecked()))
                group.setItemVisibilityChecked(group == active_group)
                if group == active_group:
                    for branch in group.children():
                        if hasattr(branch, "findLayers"):
                            self.groups.append((branch, branch.itemVisibilityChecked()))
                            branch.setItemVisibilityChecked(True)
            self.active = True
        if pending is not None:
            self.filter.blockSignals(True)
            self.filter.setCurrentIndex(0)
            self.filter.blockSignals(False)
            self.clear_search()
            self.after.setChecked(True)
        self.populate(
            index=pending if pending is not None else max(0, self.table.currentRow())
        )
        QTimer.singleShot(60, self.zoom)

    def finish(self):
        self.active = False
        self.clear_marker()
        if self.saved:
            for k, n in self.nodes().items():
                if n and k in self.saved:
                    n.setItemVisibilityChecked(self.saved[k])
            self.saved = {}
        for group, checked in self.groups:
            try:
                group.setItemVisibilityChecked(checked)
            except RuntimeError:
                pass  # QGIS already deleted a group during project close.
        self.groups = []

    def closeEvent(self, event):
        self.finish()
        super().closeEvent(event)

    def back(self):
        self.hide()
        self.tab.host.show()
        self.tab.host.raise_()

    def clear_search(self):
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)

    def change(self, *_):
        self.clear_search()
        self.after.setChecked(True)
        self.populate()

    def populate(self, *_, index=0):
        key = self.search.text().casefold().strip()
        self.rows = [
            r
            for r in self.items[self.filter.currentIndex()]
            if key
            in " ".join([r.ref, r.kind, r.label(), r.metric, r.detail]).casefold()
        ]
        self.table.blockSignals(True)
        self.table.horizontalHeaderItem(2).setText(
            "Gain" if self.filter.currentIndex() == 5 else "Measure"
        )
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.rows))
        for j, site in enumerate(self.rows):
            for col, value in enumerate((site.label(), site.ref, site.metric)):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value + " • " + site.detail)
                self.table.setItem(j, col, cell)
        self.table.blockSignals(False)
        if self.rows:
            self.table.selectRow(min(index, len(self.rows) - 1))
        else:
            self.select(-1)

    def step(self, delta):
        i = self.table.currentRow() + delta
        if 0 <= i < len(self.rows):
            self.table.selectRow(i)

    def select(self, i, *_):
        self.current = self.rows[i] if 0 <= i < len(self.rows) else None
        self.prev.setEnabled(i > 0)
        self.next.setEnabled(0 <= i < len(self.rows) - 1)
        self.position.setText(
            f"{i+1} of {len(self.rows)}" if self.current else "No matches"
        )
        for b in (self.before, self.after, self.zoom_btn):
            b.setEnabled(bool(self.current))
        if not self.current:
            self.clear_marker()
            self.status.setText("No matching sites")
            self.legend.clear()
            self.note.setText("Try a different search or category.")
            return
        self.compare()
        self.zoom()

    def compare(self, *_):
        r = self.current
        if not self.active or not r:
            return
        view = {"original"}
        mode = "Inspect"
        title, desc, legend = (
            "Pending review",
            r.detail,
            "Orange roads  /  marked check",
        )
        if r.kind == "FIT":
            mode = "After"
            title = (
                ("Original" if self.before.isChecked() else "Aligned")
                + "   /   "
                + r.ref
            )
            view = {"reviewed_edges"}
            legend = "Teal fit  /  ring on survey sample"
        elif r.kind == "SPLIT":
            mode = "After"
            title = f"Repaired   /   {r.ref}   /   {r.shape} junction"
            if r.ref not in self.count_cache:
                self.count_cache[r.ref] = tuple(
                    segment_ends(self.tab.loaded[k], r.point)
                    for k in ("original", "reviewed_edges")
                )
            a, b = self.count_cache[r.ref]
            desc = f"Roads {r.detail}\nSegment ends at this vertex: {a} → {b}. The split keeps the shared vertex in place."
            view = {"reviewed_edges", "junctions"}
            legend = "Teal network  /  dots show junction decisions"
        elif r.kind == "MOTOR_ISLAND":
            title = "Motor island   /   " + r.metric
            view = {"reviewed_edges"}
            legend = "Network extent requires local review"
        elif r.kind == "SURVEY_COVERAGE":
            title = "Survey coverage   /   " + r.metric
            view.add("survey")
            legend = "Orange original  /  blue survey"
        elif r.kind == "REVIEW_HOLD":
            mode, title = "Check hold", "Review hold   /   " + r.metric
            view.add("survey")
            legend = "Orange roads retained  /  blue survey"
        elif r.kind == "NO_TURN":
            mode, title = "Network", "Protected   /   " + r.ref
            desc = (
                "Roads "
                + r.detail
                + "\nThe crossing stays separate. No connecting turn was added."
            )
            view = {"reviewed_edges", "junctions"}
            legend = "Teal network  /  purple crossing"
        elif r.kind in {"PROPOSED", "JUNCTION_B", "SURVEY_REGRESSION"}:
            mode = "Proposal"
            if r.kind == "PROPOSED":
                title = "Proposed   /   " + r.ref + "   /   " + r.metric
                desc = f"Roads {r.detail}\nTier {r.shape} survey alternative. Verify all arms before moving this junction."
            view.add("survey_candidate")
            legend = "Orange original  /  purple proposal"
        elif r.kind in {"BRIDGE_TRIAL", "CHECK_SIDE", "CHECK_BRIDGE", "CHECK_LIMIT"}:
            mode = "Trial link" if r.kind == "BRIDGE_TRIAL" else "Inspect link"
            title += "   /   " + r.metric
            view.add("link_review")
            legend = "Pink dashes show a link under review"
        elif r.kind.startswith("OFFSET_"):
            title = "Flagged offset   /   " + r.metric
            mode = "Survey"
            view.add("survey")
            legend = "Orange original  /  blue survey"
        elif r.kind == "NEAR_MISS":
            title = "Possible gap   /   " + r.metric
            desc = (
                r.detail[0].upper() + r.detail[1:]
                if r.detail
                else "Check before joining."
            )
            view.add("end_audit")
            legend = "Orange roads  /  ring marks the open end"
        elif (
            r.kind in {"TRANSITION", "RIVAL", "NO_COVER", "HOLD", "WEAK"}
            and "image_checks" in self.ids
        ):
            view.update({"image_checks", "matched"})
            legend = "Fitted roads  /  image station checks"
        else:
            view.add("review_queue")
        self.after.setText(mode)
        if self.before.isChecked():
            view, legend = {"original"}, "Orange roads  /  original linework"
        if r.kind == "SPLIT" and self.before.isChecked():
            title = f"Original   /   {r.ref}   /   {r.shape} junction"
        self.status.setText(title)
        self.note.setText(desc)
        self.legend.setText(legend)
        for k, node in self.nodes().items():
            if node:
                node.setItemVisibilityChecked(k in view)
        self.mark()
        self.canvas.refresh()

    def clear_marker(self):
        if self.marker is not None:
            self.canvas.scene().removeItem(self.marker)
            self.marker = None

    def mark(self, *_):
        if not self.current or not self.active:
            return
        dst = self.canvas.mapSettings().destinationCrs()
        if not dst.isValid():
            return
        pt = QgsCoordinateTransform(self.tab.crs, dst, self.project).transform(
            self.current.point
        )
        if not self.marker:
            self.marker = QgsVertexMarker(self.canvas)
            self.marker.setIconType(
                QgsVertexMarker.ICON_CIRCLE
                if hasattr(QgsVertexMarker, "ICON_CIRCLE")
                else QgsVertexMarker.IconType.ICON_CIRCLE
            )
            self.marker.setIconSize(36)
            self.marker.setPenWidth(3)
        self.marker.setColor(
            QColor("#0b3546" if self.before.isChecked() else "#ffdc50")
        )
        self.marker.setCenter(pt)

    def zoom(self, *_):
        if self.active and self.current:
            r = self.current
            radius = 22 if r.kind in {"SPLIT", "NEAR_MISS", "FIT"} else 40
            if r.kind in {"BRIDGE_TRIAL", "CHECK_SIDE", "CHECK_LIMIT", "CHECK_BRIDGE"}:
                radius = (
                    max(45, float(r.metric.split()[0]) * 0.68)
                    if r.metric.endswith(" m")
                    else 60
                )
            if r.kind in ("REVIEW_HOLD", "SURVEY_COVERAGE"):
                radius = max(radius, float(r.metric.split()[0]) * 0.54)
            if r.kind.startswith("OFFSET_") and r.metric.endswith(" m"):
                radius = max(21, 1.3 * float(r.metric.split()[0]))
            self.tab.host.zoom_rect(
                QgsRectangle.fromCenterAndSize(r.point, 2 * radius, 2 * radius),
                self.tab.crs,
            )
            self.mark()
