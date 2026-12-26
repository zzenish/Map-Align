"""Baitadi counterfactual. Remove only the external bridge evidence, retain the survey."""

import json, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from qgis.core import QgsApplication
from nepal_road_repair import galli, survey_graph as sg

app = QgsApplication([], False)
app.initQgis()
base = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as temp:
    dst = Path(temp)
    roads = base / "sample_road.shp"
    guide = base / "sample_highway.shp"
    meta = json.loads(sg.BUNDLED.read_text())
    assert meta[1].pop("252694248")["tags"]["bridge"] == "yes"
    xml = dst / "subset.json"
    xml.write_text(json.dumps(meta))
    folder, data = galli.execute(roads, guide, dst, evidence=xml)
    assert (
        data["bridge_trials"] == 0 and data["paths_trial"] == data["paths_before"] == 11
    )
    assert all(r["length_m"] is None for r in data["hybrid"]["directed_controls"])
    assert "POSSIBLE_GAP" in (folder / "review_queue.csv").read_text(encoding="utf8")
    try:
        galli.execute(roads, guide, dst, evidence=xml, approved_bridges="252694248")
    except ValueError as exc:
        assert "ineligible" in str(exc)
    else:
        raise AssertionError("Missing evidence did not block approval")
    assert list(dst.glob("RoadRepair_*")) == [folder]
print(
    "PASS. Removing one OSM bridge left the survey intact, the route disconnected and the manual override blocked."
)
