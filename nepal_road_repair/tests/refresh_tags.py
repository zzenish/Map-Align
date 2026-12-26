"""Optional pyosmium tool. Use nepal-261223.osm.pbf and a writable copy of baitadi_osm.json as arguments."""

import json, osmium, collections
from pathlib import Path
import sys

path = Path(sys.argv[2])
loc, ways, nt = json.loads(path.read_text())
keys = set(
    "highway name name:en ref surface layer bridge tunnel access motor_vehicle motorcar oneway junction service ford covered maxspeed barrier vehicle construction impassable motorcycle smoothness tracktype oneway:motor_vehicle access:conditional motor_vehicle:conditional oneway:conditional".split()
)
cnt = collections.Counter()
for w in osmium.FileProcessor(sys.argv[1], osmium.osm.WAY).with_filter(
    osmium.filter.IdFilter(list(map(int, ways)))
):
    key = str(w.id)
    assert ways[key]["nodes"] == [p.ref for p in w.nodes]
    tags = {t.k: t.v for t in w.tags if t.k in keys}
    if tags.get("ref") == "NH03" or any(
        k in tags for k in ("oneway", "vehicle", "access", "barrier", "motor_vehicle")
    ):
        print(key, tags)
    ways[key]["tags"] = tags
    cnt.update(tags.keys())
print(cnt)
assert cnt["highway"] == len(ways)
path.write_text(json.dumps([loc, ways, nt], separators=(",", ":"), ensure_ascii=False))
