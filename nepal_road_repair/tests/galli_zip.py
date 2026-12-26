"""Clean QGIS plugin loader + real Baitadi file regression. Args: ZIP input_dir new_test_dir."""

import sys
import tempfile
from pathlib import Path

import os

profile = tempfile.TemporaryDirectory()
os.environ["XDG_CONFIG_HOME"] = profile.name
os.environ["QGIS_CUSTOM_CONFIG_PATH"] = profile.name
from qgis import utils
from qgis.core import Qgis, QgsCoordinateReferenceSystem, QgsProject, QgsApplication
from qgis.gui import QgsMapCanvas
from qgis.PyQt.QtWidgets import QMainWindow


class Iface:
    def __init__(self):
        self.main = QMainWindow()
        self.main.resize(1280, 800)
        self.canvas = QgsMapCanvas()
        self.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
        self.main.setCentralWidget(self.canvas)
        self.activeid = None
        self.bar = self.main.addToolBar("Test")
        self.menu = self.main.menuBar().addMenu("Plugins")

    def mainWindow(self):
        return self.main

    def addToolBarIcon(self, a):
        self.bar.addAction(a)

    def removeToolBarIcon(self, a):
        self.bar.removeAction(a)

    def addPluginToMenu(self, name, a):
        self.menu.addAction(a)

    def removePluginMenu(self, name, a):
        self.menu.removeAction(a)

    def mapCanvas(self):
        return self.canvas

    def activeLayer(self):
        return QgsProject.instance().mapLayer(self.activeid or "")

    def setActiveLayer(self, l):
        self.activeid = l.id()


app = QgsApplication([], True, profile.name)
app.initQgis()
tmpdir = tempfile.TemporaryDirectory()
name = "nepal_road_repair"
zipfile = sys.argv[1]
utils.HOME_PLUGIN_PATH = tmpdir.name
sys.path.insert(0, tmpdir.name)
iface = Iface()
utils.iface = iface
utils.plugin_paths = [tmpdir.name]
import pyplugin_installer
from pyplugin_installer import installer
from qgis.core import QgsSettingsTree


class Manager:
    def clearPythonPluginMetadata(self):
        self.metadata = {}

    def addPluginMetadata(self, m):
        print("metadata", m["id"], m["version_installed"], m["error"])
        self.metadata[m["id"]] = m

    def reloadModel(self):
        pass

    def pushMessage(self, *args):
        print(*args)


manager = Manager()
iface.pluginManagerInterface = lambda: manager
from qgis.core import (
    QgsSettingsEntryBool,
    QgsSettingsEntryString,
    QgsSettingsEntryStringList,
)

node = QgsSettingsTree.node(
    "plugin-manager"
) or QgsSettingsTree.treeRoot().createChildNode("plugin-manager")
definitions = [
    QgsSettingsEntryBool(k, node, False)
    for k in (
        "automatically-check-for-updates",
        "allow-experimental",
        "allow-deprecated",
    )
    if not node.childSetting(k)
]
if not node.childSetting("last-zip-directory"):
    definitions.append(QgsSettingsEntryString("last-zip-directory", node, ""))
if not node.childSetting("seen-plugins"):
    definitions.append(QgsSettingsEntryStringList("seen-plugins", node, []))
installer.repositories.setCheckingOnStart(False)
assert installer.HOME_PLUGIN_PATH == tmpdir.name
pyplugin_installer.instance().installFromZipFile(zipfile)
assert name in utils.available_plugins
assert name in utils.plugins
assert tmpdir.name in sys.modules[name].__file__
plugin = utils.plugins[name]
plugin.action.trigger()
app.processEvents()
print("Loaded from ZIP using QGIS plugin loader", Qgis.QGIS_VERSION)
d = plugin.dlg


from qgis.PyQt.QtWidgets import QFileDialog
from qgis.core import QgsVectorLayer
import json, hashlib, time, shutil, traceback

source = Path(sys.argv[2]).resolve()
output = Path(sys.argv[3]).resolve()
output.mkdir(exist_ok=False)
tab = d.galli
assert tab == d.tabs.currentWidget()
errors = []


def error(exc):
    errors.append(str(exc) + " " + traceback.format_exc())


d.error = error
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
inputs = {p: sha(p) for p in source.glob("sample_*")}
old, folders = QFileDialog.getOpenFileName, QFileDialog.getExistingDirectory
try:

    def choose(*args):
        return str(
            source
            / ("sample_highway.shp" if "highway" in args[1] else "sample_road.shp")
        ), "Shapefile"

    QFileDialog.getOpenFileName = choose
    QFileDialog.getExistingDirectory = lambda *args: str(output)
    tab.browse("roads")
    assert tab.paths["highway"].text().endswith("sample_highway.shp")
    tab.browse("highway")
    tab.browse("output")
finally:
    QFileDialog.getOpenFileName, QFileDialog.getExistingDirectory = old, folders
app.processEvents()
d.grab().save(str(output / "input.png"))
t = time.monotonic()
tab.go.click()
assert not errors, errors
print("UI run seconds", round(time.monotonic() - t, 2))
result = tab.result
assert result.exists() and tab.open_button.isEnabled() and tab.table.rowCount() >= 162
assert len(QgsProject.instance().mapLayers()) == 19
tab.zoom_button.click()
app.processEvents()
d.grab().save(str(output / "results.png"))
print(tab.overview.text(), flush=True)
assert sha(source / "sample_road.dbf") == sha(result / "road_fitted.dbf")
for p, h in inputs.items():
    assert p.exists() and sha(p) == h
m = json.loads((result / "summary.json").read_text())
for k, count in [
    ("original_roads", 238),
    ("roads_changed", 0),
    ("split_sites", 205),
    ("held", 5),
    ("protected", 2),
    ("segments", 449),
    ("bridge_trials", 1),
    ("components_after", 5),
    ("open_ends", 140),
    ("offset_runs", 114),
    ("motor_pairs", 1485),
    ("motor_opened", 321),
    ("control_pairs", 21),
    ("paths_before", 11),
    ("paths_trial", 21),
]:
    assert m[k] == count, (k, m[k])
assert m["metrics"][0]["points"] == 14872 and m["metrics"][0]["farther"] == 0
assert all(
    l.isValid() and l.featureCount() > 0
    for l in QgsProject.instance().mapLayers().values()
)
assert m["mode"] == "TOPOLOGY"
assert m["hybrid"]["near_misses"] == 20 and m["hybrid"]["normalised_ids"] == 238
assert (
    m["hybrid"]["source_ends_over_half_m"] == 136
    and m["hybrid"]["reviewed_edges"] == 449
)
assert (
    m["hybrid"]["planned_moves"].get("B", 0) > 0 and m["hybrid"]["survey_peak_m"] <= 30
)
assert m["hybrid"]["directed_controls"][0]["length_m"] is None
assert all(
    74590 < q["length_m"] < 74600 and q["bridge_ids"] == "osm_252694248"
    for q in m["hybrid"]["directed_controls"][2:4]
)
assert tab.table.rowCount() == m["hybrid"]["decision_rows"]
tab.approved.setText("252694248")
tab.go.click()
assert not errors, errors
explicit = json.loads((tab.result / "summary.json").read_text())["hybrid"]
assert explicit["reviewed_edges"] == 450 and explicit["approved_keys"] == [
    "osm_252694248"
]
assert all(74590 < q["length_m"] < 74600 for q in explicit["directed_controls"][-2:])
tab.approved.clear()
assert all(
    abs(row["median_before"] - row["median_after"]) < 1e-9 for row in m["metrics"]
)
tab.preview.setChecked(True)
tab.go.click()
assert not errors, errors
second = tab.result
assert second != result
prev = json.loads((second / "summary.json").read_text())
assert (
    prev["mode"] == "PREVIEW"
    and prev["roads_changed"] == 14
    and prev["split_sites"] == 205
)
assert (second / "road_preview.shp").exists() and not (
    second / "road_fitted.shp"
).exists()
print("Survey preview", prev["metrics"])
from rgb_corridor import prepare

demo = output / "demo"
demo.mkdir()
tif = prepare(demo)
for k, v in {
    "roads": demo / "road.shp",
    "highway": demo / "guide.shp",
    "image": tif,
}.items():
    tab.paths[k].setText(str(v))
assert not tab.preview.isChecked() and not tab.preview.isEnabled()
tab.go.click()
assert not errors, errors
rgb = json.loads((tab.result / "summary.json").read_text())
assert (
    rgb["mode"] == "IMAGE"
    and rgb["roads_changed"] == 1
    and rgb["image_stations"]["SUPPORTED"] > 0
)
assert any(ly.source() == str(tif) for ly in QgsProject.instance().mapLayers().values())
app.processEvents()
d.grab().save(str(output / "image.png"))
print("RGB interface passed", tab.overview.text())
QgsProject.instance().clear()
assert utils.unloadPlugin("nepal_road_repair")
app.processEvents()
new = output / "moved"
shutil.copytree(result, new)
p = QgsProject.instance()
assert p.read(str(new / "Review.qgz")) and len(p.mapLayers()) == 19
assert all(
    l.isValid()
    and str(new) in l.source()
    and len(list(l.getFeatures())) == l.featureCount()
    for l in p.mapLayers().values()
)
assert len(p.bookmarkManager().bookmarks()) >= 7
assert QgsVectorLayer(str(new / "road_fitted.shp"), "new", "ogr").featureCount() == 238
from nepal_road_repair.verify_results import verify

assert verify(new) > 15
print("PASS. Moved project opened without plugin, all layers and bookmarks resolved.")
p.clear()
app.processEvents()
tmpdir.cleanup()
profile.cleanup()
