"""Optional regeneration from Geofabrik nepal-261223.osm.pbf using pyosmium 4.
Usage: python extract_osm.py nepal-261223.osm.pbf new_output_directory
Produces ODbL data. Preserve the attribution and provenance in samples/NOTICE.txt.
"""

import collections
import json
import math
import sys
from pathlib import Path

import osmium as osm

SITES = {
    "Pipal Bhanjyan": (85.9320214, 27.2614453, 4.0),
    "Tansen": (83.5469084, 27.866366, 2.9),
    "Dhankuta": (87.3451034, 26.9825083, 3.1),
    "Naubise": (85.1517512, 27.7170972, 3.0),
}
KEEP = set(
    "motorway trunk primary secondary tertiary unclassified residential living_street service road track motorway_link trunk_link primary_link secondary_link tertiary_link".split()
)
FIELDS = "highway name ref surface layer bridge tunnel access motor_vehicle motorcar oneway junction service ford covered".split()


def run(path, dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    sites = {k: [] for k in SITES}
    zones = [
        (
            k,
            x - r / (111.32 * math.cos(math.radians(y))),
            y - r / 110.57,
            x + r / (111.32 * math.cos(math.radians(y))),
            y + r / 110.57,
        )
        for k, (x, y, r) in SITES.items()
    ]
    fences = set()
    for n in osm.FileProcessor(path, osm.osm.NODE).with_filter(
        osm.filter.KeyFilter("barrier", "ford")
    ):
        fences.add(n.id)
    p = (
        osm.FileProcessor(path, osm.osm.NODE | osm.osm.WAY)
        .with_locations()
        .with_filter(osm.filter.EntityFilter(osm.osm.WAY))
        .with_filter(osm.filter.KeyFilter("highway"))
    )
    print(p.header.get("osmosis_replication_timestamp"), flush=True)
    for w in p:
        if w.tags["highway"] not in KEEP or w.tags.get("area") == "yes" or len(w.nodes) < 2:
            continue
        loc = w.nodes[0].location
        if not loc.valid():
            continue
        x, y = loc.lon, loc.lat
        for k, x0, y0, x1, y1 in zones:
            if x < x0 - 0.20 or x > x1 + 0.20 or y < y0 - 0.20 or y > y1 + 0.20:
                continue
            # Keep sequences of original nodes within the rectangle, without invented boundary vertices.
            attrs = {tag: w.tags.get(tag, "") for tag in FIELDS}
            seq = []
            for i, n in enumerate(w.nodes):
                if n.location.valid() and x0 <= n.lon <= x1 and y0 <= n.lat <= y1:
                    seq.append((i, n.ref, n.lon, n.lat))
                else:
                    if len(seq) >= 2:
                        sites[k].append((w.id, attrs, seq, len(w.nodes)))
                    seq = []
            if len(seq) >= 2:
                sites[k].append((w.id, attrs, seq, len(w.nodes)))
    for k, ways in sites.items():
        degree = collections.Counter(n[1] for _, _, seq, _ in ways for n in seq)
        features = []
        for wid, attrs, seq, nn in ways:
            s = 0
            for i in range(1, len(seq)):
                if i < len(seq) - 1 and degree[seq[i][1]] == 1 and seq[i][1] not in fences:
                    continue
                chunk = seq[s : i + 1]
                s = i
                pts = [a[2:] for a in chunk]
                if len(set(pts)) < 2:
                    continue
                props = {
                    "edge_id": str(wid) + "_" + str(chunk[0][0]),
                    "src": str(chunk[0][1]),
                    "dst": str(chunk[-1][1]),
                    "osm_way": str(wid),
                    **attrs,
                    "barrier": "yes" if any(n[1] in fences for n in chunk) else "",
                    "boundary": "yes"
                    if (chunk[0] == seq[0] and seq[0][0] != 0)
                    or chunk[-1][0] == seq[-1][0]
                    and seq[-1][0] != nn - 1
                    else "",
                }
                features.append(
                    dict(
                        type="Feature",
                        properties=props,
                        geometry=dict(type="LineString", coordinates=pts),
                    )
                )
        print(k, len(ways), len(features), flush=True)
        obj = dict(
            type="FeatureCollection",
            name=k,
            attribution="© OpenStreetMap contributors | ODbL 1.0 | Geofabrik 2026-12-23",
            features=features,
        )
        dest.joinpath(k.split()[0] + ".geojson").write_text(
            json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )


if __name__ == "__main__":
    run(*sys.argv[1:3])
