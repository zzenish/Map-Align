import sys
import tempfile
from pathlib import Path

from pyplugin_installer.unzip import unzip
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


app = QgsApplication([], True)
app.initQgis()
tmpdir = tempfile.TemporaryDirectory()
name = "nepal_road_repair"
zipfile = sys.argv[1]
unzip(zipfile, tmpdir.name)
sys.path.insert(0, tmpdir.name)
iface = Iface()
utils.iface = iface
utils.plugin_paths = [tmpdir.name]
utils.updateAvailablePlugins()
assert name in utils.available_plugins
assert utils.loadPlugin(name) and utils.startPlugin(name)
assert tmpdir.name in sys.modules[name].__file__
plugin = utils.plugins[name]
plugin.action.trigger()
app.processEvents()
print("Loaded from ZIP using QGIS plugin loader", Qgis.QGIS_VERSION)
d = plugin.dlg


def fail(e):
    raise e


d.error = fail
d.tabs.setCurrentIndex(0)
d.open_sample()
app.processEvents()
d.grab().save("legacy_ui/inputs.png") if Path("legacy_ui").is_dir() else None
print("source", d.source.currentText(), d.ref.currentText(), flush=True)
d.run_scan()
d.zoom()
app.processEvents()
d.grab().save("legacy_ui/review.png") if Path("legacy_ui").is_dir() else None
print(d.chosen(), d.summary.text())
with tempfile.TemporaryDirectory() as tmp:
    print(d.write(Path(tmp) / "e.gpkg"))
    d.clear()
    assert not d.chosen()
    d.stage()
    assert len(d.chosen()) == 2
    d.search.setText("OFFSET")
    assert sum(not d.table.isRowHidden(j) for j in range(len(d.issues))) == 1
    d.search.clear()
    d.automatic()
    assert len(d.chosen()) == 5
    d.tabs.setCurrentIndex(0)
    d.ex.setChecked(False)
    d.place.setCurrentIndex(1)
    d.open_sample()
    d.run_scan()
    print(d.summary.text())
    assert len(d.issues) == 10
    d.tabs.setCurrentIndex(2)
    a = d.ai
    a.demo()
    a.run()
    print("AI", a.summary.text(), a.chosen())
    assert a.chosen() == {"341574651_28"}
    app.processEvents()
    if Path("legacy_ui").exists():
        d.grab().save("legacy_ui/ai.png")
    a.check(False)
    assert not a.chosen()
    a.check(True)
    from nepal_road_repair import vision_io as vio

    target = Path(tmp) / "images.gpkg"
    group = vio.add_results(a.write(target))
    assert len(group.children()) == 4
    try:
        a.write(target)
        raise AssertionError("Overwrite allowed")
    except ValueError:
        pass
    a.score.setValue(0.75)
    assert not a.out.isEnabled()
    from qgis.PyQt.QtWidgets import QFileDialog

    original = QFileDialog.getSaveFileName
    try:

        def choose(*args):
            return str(Path(tmp) / "scan.tif"), "GeoTIFF"

        QFileDialog.getSaveFileName = choose
        a.map_image()
        assert (Path(tmp) / "scan.tif").is_file()
        print("Independent raster scan OK")
    finally:
        QFileDialog.getSaveFileName = original
    d.tabs.setCurrentIndex(3)
    hub = d.board
    hub.example()
    hub.analyse()
    print("Multi-source proposals", hub.names)
    assert len(hub.chosen()) == 1
    assert any("BEND" in k for k in hub.names)
    hub.table.item(hub.names.index("BEND / 341574651_28"), 0).setCheckState(
        __import__("qgis.PyQt.QtCore", fromlist=["Qt"]).Qt.CheckState.Checked
    )
    assert hub.chosen() == {"BEND / 341574651_28"}
    hub.preview()
    hub.simulate()
    print(d.footer.text())
    from nepal_road_repair.review import show_result

    assert len(show_result(hub.write(Path(tmp) / "north.gpkg")).children()) == 9
    hub.demo.setCurrentIndex(2)
    hub.example()
    hub.analyse()
    print("GPS + imagery + OSM", hub.info.text(), flush=True)
    assert any(n.startswith("GPS") for n in hub.names) and len(hub.result.gaps) > 0
    hub.simulate()
    app.processEvents()
    if Path("legacy_ui").exists():
        d.grab().save("legacy_ui/board.png")
    hub.pick(False)
    assert not hub.chosen()
    hub.pick(True)
    # An ambiguous scene can have no default RGB edit. Restore exactly the
    # authorised defaults, and explicitly exercise a manual review selection.
    assert hub.chosen() == set(hub.result.defaults)
    if not hub.chosen():
        hub.table.item(0, 0).setCheckState(
            __import__("qgis.PyQt.QtCore", fromlist=["Qt"]).Qt.CheckState.Checked
        )
        assert hub.chosen() == {hub.names[0]}
        hub.pick(False)
        assert hub.chosen()==set()
    hub.write(Path(tmp) / "panel.gpkg")
    QgsProject.instance().clear()
assert utils.unloadPlugin(name)
app.processEvents()
tmpdir.cleanup()
print("Plugin UI OK")
