"""Local GalliMaps two-file workflow. Each execution owns exactly one new result directory."""

import csv, hashlib, json, math, shutil, struct, tempfile
from collections import Counter
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from qgis.core import (
    QgsCoordinateTransform,
    QgsProject,
    QgsGeometry,
    QgsPointXY,
    QgsVectorLayer,
    Qgis,
)
from . import storage as io, engine as en, survey as s, survey_graph as sg, galli_map


def bundle(path):
    p = Path(path).expanduser().resolve()
    if not p.is_file() or p.suffix.lower() != ".shp" or "|" in str(p):
        raise ValueError("Choose a local .shp file for each input.")
    files = {
        f.suffix.lower(): f
        for f in p.parent.iterdir()
        if f.is_file() and f.stem.casefold() == p.stem.casefold()
    }
    missing = [e for e in (".shp", ".shx", ".dbf", ".prj") if e not in files]
    if missing:
        raise ValueError(
            p.name
            + " is missing "
            + ", ".join(missing)
            + ". Keep the shapefile components together."
        )
    files = {
        e: f
        for e, f in files.items()
        if e in (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qpj")
    }
    if files[".shp"] != p:
        raise ValueError("Ambiguous shapefile names in " + str(p.parent))
    return files


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def columns(layer):
    return {n.lower(): n for n in layer.fields().names()}


def vector(files, title):
    layer = QgsVectorLayer(str(files[".shp"]), title, "ogr")
    if (
        not layer.isValid()
        or not layer.crs().isValid()
        or layer.geometryType() != Qgis.GeometryType.Line
    ):
        raise ValueError(title + " must contain lines with a valid projection.")
    if not 0 < layer.featureCount() <= 20000:
        raise ValueError("Use nonempty extracts up to 20,000 features.")
    return layer


def read(road, highway, progress):
    raw = vector(road, "Roads")
    sur = vector(highway, "Highway survey")
    cols = columns(raw)
    sc = columns(sur)
    if not all(n in cols for n in ("id", "ref")) or not (
        "road_refno" in sc or "ref" in sc
    ):
        raise ValueError(
            "Roads require id and ref. Highway requires road_refno or ref. Check the file order."
        )
    if "road_refno" in cols and "road_refno" not in sc:
        raise ValueError("The shapefiles appear reversed. Select roads first.")
    if any(io.detect(raw)[1:]):
        raise ValueError(
            "This workflow infers nodes from geometry. Use the topology tab for explicit node fields."
        )
    ds = io.load(raw, (cols["id"], "", ""))
    if sum(e.g.length() for e in ds.edges.values()) > 500000:
        raise ValueError("Use a smaller extract of up to 500 km of roads.")
    if len(ds.edges) != raw.featureCount():
        raise ValueError("Re-export the road shapefile without deleted rows.")

    def value(e, name):
        if name not in cols:
            return ""
        v = e.attrs[ds.fields.indexOf(cols[name])]
        return "" if io.QgsVariantUtils.isNull(v) else str(v).strip()

    for k, e in list(ds.edges.items()):
        tags = dict(
            e.tags, osm_id=value(e, "osm_id"), route_moto=value(e, "route_moto").lower()
        )
        tags["highway"] = value(e, "osm_type").lower() or tags.get("highway", "")
        if en.truth(value(e, "is_archive")):
            tags["rr_lock"] = "1"
        ds.edges[k] = replace(e, tags=tags)
    progress(4, "Reading the survey in " + ds.crs.authid())
    tr = QgsCoordinateTransform(sur.crs(), ds.crs, QgsProject.instance())
    features = []
    rows = []
    used = set()
    for f in sur.getFeatures():
        ref = s.code(io.value(f, sc.get("road_refno")) or io.value(f, sc.get("ref")))
        if not ref:
            raise ValueError("Highway route code is empty at feature " + str(f.id()))
        name = io.value(f, sc.get("link_code")) or "survey_" + str(f.id())
        if name in used:
            name += "_" + str(f.id())
        used.add(name)
        g = io.geometry(f, tr)
        features.append((ref, name, g))
        rows.append((g, f.attributes()))
    if not rows or sum(g.length() for g, _ in rows) > 500000:
        raise ValueError("Use a nonempty local survey up to 500 km.")
    if not set(s.code(e.tags.get("ref", "")) for e in ds.edges.values()).intersection(
        {v[0] for v in features}
    ):
        raise ValueError("No common route codes between the road and highway files.")
    layer = io.populate(io.mem("LineString", "survey", ds.crs, sur.fields()), rows)
    return raw, ds, layer, s.assemble(features)


def write_shapefile(raw, files, ds, matched, out):
    """Save geometry to new SHP/SHX; copy DBF only after proving one-to-one physical row order."""
    from osgeo import ogr

    with files[".dbf"].open("rb") as f:
        head = f.read(32)
        n, h, record = struct.unpack_from("<IHH", head, 4)
        if n != len(matched) or record < 1:
            raise ValueError(
                "DBF contains omitted rows. Re-export the original road layer first."
            )
        for i in range(n):
            f.seek(h + record * i)
            if f.read(1) != b" ":
                raise ValueError(
                    "Deleted or unreadable DBF record. Export the roads again."
                )
    driver = ogr.GetDriverByName("ESRI Shapefile")
    source = ogr.Open(str(files[".shp"]), 0)
    if source is None:
        raise ValueError("Cannot reopen source shapefile.")
    src = source.GetLayer(0)
    transform = QgsCoordinateTransform(ds.crs, raw.crs(), QgsProject.instance())
    dest = driver.CreateDataSource(str(out))
    if dest is None:
        raise ValueError("Cannot create the fitted shapefile.")
    layer = dest.CreateLayer(out.stem, src.GetSpatialRef(), ogr.wkbLineString)
    if layer is None:
        raise ValueError("Cannot create the fitted shapefile geometry.")
    layer.CreateField(ogr.FieldDefn("row_id", ogr.OFTInteger))
    order = []
    try:
        for i, f in enumerate(src):
            qf = raw.getFeature(i)
            k = io.value(qf, ds.keys[0])
            if f.GetFID() != i or not qf.isValid() or k not in matched:
                raise ValueError(
                    "Road record numbering is inconsistent. Re-export the source."
                )
            order.append(k)
            gf = ogr.Feature(layer.GetLayerDefn())
            gf.SetField(0, i)
            original = f.GetGeometryRef()
            if ogr.GT_Flatten(original.GetGeometryType()) == ogr.wkbMultiLineString:
                if original.GetGeometryCount() != 1:
                    raise ValueError("Multipart road " + k)
                original = original.GetGeometryRef(0)
            if matched[k].history == "KEEP":
                gf.SetGeometry(original)
            else:
                before = ds.edges[k].g.asPolyline()
                if len(before) != original.GetPointCount():
                    raise ValueError("Mismatched vertex count for " + k)
                lookup = {
                    (p.x(), p.y()): q[:2] for p, q in zip(before, original.GetPoints())
                }
                shape = ogr.Geometry(ogr.wkbLineString)
                for p in matched[k].g.asPolyline():
                    xy = lookup.get((p.x(), p.y()))
                    if xy is None:
                        q = transform.transform(p)
                        xy = (q.x(), q.y())
                    shape.AddPoint_2D(*xy)
                gf.SetGeometry(shape)
            if layer.CreateFeature(gf) != 0:
                raise ValueError("Could not write road " + k)
            gf = None
        if len(order) != n or len(set(order)) != n:
            raise ValueError("Record order validation failed.")
        layer.SyncToDisk()
    finally:
        layer = None
        dest = None
        src = None
        source = None
    for ext in (".prj", ".qpj", ".dbf", ".cpg"):
        if ext in files:
            shutil.copyfile(files[ext], out.with_suffix(ext))
    if digest(files[".dbf"]) != digest(out.with_suffix(".dbf")):
        raise ValueError("Attribute copy verification failed.")
    reopened = io.load(QgsVectorLayer(str(out), "check", "ogr"), ds.keys)
    if set(reopened.edges) != set(matched):
        raise ValueError("Fitted shapefile ID check failed.")
    for k, e in reopened.edges.items():
        before = ds.edges[k]
        after = matched[k]
        if e.attrs != before.attrs or e.ends != before.ends:
            raise ValueError("Attributes or endpoints changed for " + k)
        p = e.g.asPolyline()
        q = after.g.asPolyline()
        if len(p) != len(q) or any(en.dist(x, y) > 0.0001 for x, y in zip(p, q)):
            raise ValueError("Coordinate round-trip check failed for " + k)


def table(path, rows, fields=None):
    def safe(v):
        if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + v
        return v

    with path.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        if fields:
            w.writerow(fields)
            w.writerows([safe(v) for v in row] for row in rows)
        elif rows:
            names = list(rows[0])
            w.writerow(names)
            for row in rows:
                w.writerow([safe(row[k]) for k in names])


def make_layer(ds, name, kind, cols, rows, numeric=""):
    return (
        name,
        io.populate(io.mem(kind, name, ds.crs, io.fields(cols, numeric.split())), rows),
    )


def points_layer(ds, name, rows, cols, nums=""):
    return make_layer(
        ds,
        name,
        "Point",
        cols,
        (
            (en.pt(QgsPointXY(r["x"], r["y"])), [r[k] for k in cols.split()])
            for r in rows
        ),
        nums,
    )


def execute(
    roads,
    highway,
    output_dir,
    *,
    evidence=None,
    cap=5.8,
    progress=None,
    image=None,
    preview=False,
    approved_bridges="",
    side_roads=False,
    ordered_fit=False,
    hold_ranges="",
):
    """Return a verified result. Never overwrite a previous run or change either input."""
    from . import ordered

    fit_stats = Counter()
    if hold_ranges.strip() and not ordered_fit:
        raise ValueError("Review holds require ordered survey fit.")
    chains = {}
    if ordered_fit and (preview or image):
        raise ValueError("Use ordered survey fit separately from RGB and preview.")
    out = Path(output_dir).expanduser().resolve()
    if not out.is_dir():
        raise ValueError("Choose an existing output folder.")
    if not math.isfinite(cap) or not 0.5 <= cap <= 5.8:
        raise ValueError("Use a maximum shift between 0.5 and 5.8 m.")
    progress = progress or (lambda p, t: None)
    progress(0, "Checking the input files")
    road = bundle(roads)
    hw = bundle(highway)
    if road[".shp"].samefile(hw[".shp"]):
        raise ValueError("Choose two different shapefiles.")
    sources = [*road.values(), *hw.values(), Path(evidence) if evidence else sg.BUNDLED]
    if image and preview:
        raise ValueError("Choose the RGB mode or the two-vector preview, not both.")
    if image:
        if not Path(image).is_file():
            raise ValueError("Choose a local RGB GeoTIFF.")
        sources.append(Path(image))
    hashes = {path: digest(path) for path in sources}
    raw, ds, survey, cs = read(road, hw, progress)
    holds = ordered.ranges(hold_ranges, cs)
    progress(6, "Checking original geometry and graph")
    before, bc = en.scan(
        ds.edges,
        ends=True,
        progress=lambda a, b: progress(6 + 4 * a / b, "Checking original junctions"),
    )
    ev = sg.Evidence(evidence, ds)
    from . import hybrid

    schema = hybrid.enrich(ds, ev)
    bypt = sg.vertices(ds.edges)
    sites = ev.junctions(bypt, ds)
    shared = {p for p, links in bypt.items() if len(links) > 1}
    from . import centre, vision

    scene = vision.Scene(image, ds.crs) if image else None
    mode = "IMAGE" if scene else ("PREVIEW" if preview else "TOPOLOGY")
    if scene and cap < 2:
        raise ValueError("Use a search limit of at least 2 m with RGB.")
    if ordered_fit:
        mode = "ORDERED"
    img_rows = {}
    net = en.Network(ds.edges)

    def fitter(c, e, pins, limit):
        if ordered_fit:
            progress(24, "Matching survey in road order • " + e.key)
            return ordered.fit(c, e, pins, limit, fit_stats, chains, holds)
        if scene is None:
            if preview:
                return centre.preview(c, e, pins, limit)
            return None, 0.0, "NO_IMAGE"
        it = iter(range(1000000))

        def step():
            if next(it) % 5 == 0:
                progress(
                    15 + int(23 * len(img_rows) / len(ds.edges)),
                    "Reading road margins on " + e.key,
                )

        found = centre.find(e, scene, net, limit, 0.60, step, pins)
        img_rows[e.key] = found
        return found.geom, found.peak, ("CANDIDATE" if found.geom else found.status)

    proposals, audit, offsets = s.match(
        ds.edges, cs, shared, cap, progress, fitter=fitter
    )
    if scene and side_roads:
        for k, e in ds.edges.items():
            if (
                k in img_rows
                or audit[k]["decision"] != "NO_ROUTE"
                or e.tags.get("highway") not in hybrid.SPEED
                or not sg.motor(e)
            ):
                continue
            g, peak, reason = fitter(None, e, shared, cap)
            audit[k].update(decision=reason, peak_m=peak)
            if g is not None:
                proposals[k] = g
    if scene and not any(v.checks for v in img_rows.values()):
        raise ValueError(
            "No usable RGB coverage on eligible survey roads. Check footprint, CRS and masks."
        )
    if ordered_fit:
        progress(39, "Checking fitted spans against fixed survey stations")
        ordered.regressions(cs, ds.edges, proposals, audit, fit_stats, chains)
    matched, log = s.apply(ds.edges, proposals, audit, cap, progress)
    label = {
        "ORDERED": "ORDERED_FIT",
        "IMAGE": "IMAGE_FIT",
        "PREVIEW": "PREVIEW_ONLY",
        "TOPOLOGY": "KEEP",
    }[mode]
    changed = {k for k, e in matched.items() if e.history == "SURVEY_FIT"}
    for k in changed:
        audit[k]["decision"] = label
        matched[k] = replace(matched[k], history=label)
    offsets = [v for c in cs for k in c.roads for v in c.offsets(matched[k])]
    for k, e in matched.items():
        set_after = set(s.pts(e.g))
        if any(p in shared and p not in set_after for p in s.pts(ds.edges[k].g)):
            raise ValueError("A shared vertex moved on " + k)
    progress(52, "Checking shared vertices against OSM evidence")
    network = ev.split(matched)
    links = ev.gaps(matched, cs, ds)
    hybrid.filter_links(links, ev, matched, cs)
    trial = sg.trial_copy(ds, network, links, ev)
    progress(57, "Comparing routing and connectivity")
    controls, pairs, checks = sg.route_tests(cs, ds.edges, network, trial, links)
    motor = sg.reachability(ds.edges, network)
    after, ac = en.scan(
        network,
        ends=True,
        progress=lambda a, b: progress(58 + 6 * a / b, "Rechecking the routing copy"),
    )
    if ac > bc:
        raise ValueError(
            "The graph has more disconnected components after editing. No output committed."
        )
    stats = []
    stations = []
    for i, c in enumerate(cs):
        progress(65 + 10 * i / len(cs), "Measuring " + c.name + " at 5 m intervals")
        summary, values = c.measure(ds.edges, matched)
        stats.extend(summary)
        stations.extend(values)
    ends = [
        (
            en.pt(e.ends[side]),
            [
                e.parent,
                e.key,
                n,
                e.tags.get("highway", ""),
                e.tags.get("route_moto", ""),
            ],
        )
        for n, seq in en.Network(network).nodes.items()
        if len(seq) == 1
        for e, side in seq
    ]
    progress(76, "Building the output layers")
    layers = [
        (name, io.roads_layer(ds, rr, name))
        for name, rr in [
            ("original", ds.edges),
            ("matched", matched),
            ("network", network),
            ("bridge_test", trial),
        ]
    ]
    layers.extend(
        [
            ("survey", survey),
            ("scan_before", io.issue_layer(ds.crs, before, "scan_before")),
            ("scan_after", io.issue_layer(ds.crs, after, "scan_after")),
            points_layer(
                ds,
                "junctions",
                sites,
                "site decision form parents osm_node lon lat reason",
                "lon lat",
            ),
            points_layer(
                ds,
                "offsets",
                offsets,
                "corridor parent from_m to_m max_m survey_m",
                "from_m to_m max_m survey_m",
            ),
            make_layer(
                ds,
                "link_review",
                "LineString",
                "key parents action osm road_type ref length_m note",
                [(g, list(r.values())) for g, r in links],
                "length_m",
            ),
            make_layer(
                ds,
                "open_ends",
                "Point",
                "parent segment node road_type route_moto",
                ends,
            ),
            make_layer(
                ds,
                "controls",
                "Point",
                "corridor station node",
                [(en.pt(p), [c, i, n]) for p, c, i, n in controls],
            ),
            make_layer(
                ds,
                "route_checks",
                "MultiLineString",
                "corridor from_node to_node before_m trial_m result phase edges",
                [
                    (
                        QgsGeometry.fromMultiPolylineXY(ps) if ps else QgsGeometry(),
                        attrs,
                    )
                    for ps, attrs in checks
                ],
                "before_m trial_m",
            ),
        ]
    )

    def image_checks():
        for key, finding in img_rows.items():
            for m, x, y, state, score, shift, half in finding.checks or []:
                if state in ("TRANSITION", "SUPPORTED") and key not in changed:
                    state = "HOLD"
                yield dict(
                    parent=key,
                    chain_m=m,
                    x=x,
                    y=y,
                    state=state,
                    score=score,
                    peak_at_m=shift,
                    half_m=half,
                )

    if scene:
        layers.append(
            points_layer(
                ds,
                "image_checks",
                list(image_checks()),
                "parent chain_m state score peak_at_m half_m",
                "chain_m score peak_at_m half_m",
            )
        )
    extra, files, hybrid_summary, verified, alternate = hybrid.analyse(
        ds,
        ev,
        cs,
        sites,
        network,
        trial,
        links,
        controls,
        schema,
        audit,
        offsets,
        approved_bridges,
        progress,
        mode,
        intervals=holds,
    )
    layers.extend(extra)
    locations = ordered.samples(stations) if ordered_fit else []
    if ordered_fit:
        if any(b > a + 0.500001 for c, t, x, y, a, b in stations):
            raise ValueError(
                "A survey checkpoint worsened by over 0.5 m. No ordered fit committed."
            )
        baseline, _ = hybrid.split_levels(ev.split(ds.edges))
        for key, e in baseline.items():
            if (
                key not in verified
                or e.ids != verified[key].ids
                or e.tags != verified[key].tags
            ):
                raise ValueError(
                    "Fitting changed graph connectivity or access on " + key
                )
        if holds:
            for h in holds:
                if any(
                    abs(b - a) > 1.0e-5
                    for c, t, x, y, a, b in stations
                    if c == h["corridor"] and h["start_m"] <= t <= h["end_m"]
                ):
                    raise ValueError(
                        "An adjacent fit changed a protected checkpoint. Extend the hold interval before retrying."
                    )
            files["review_holds"] = holds
        if locations:
            files["fit_examples"] = locations
        layers.append(
            points_layer(
                ds,
                "fit_examples",
                locations,
                "site corridor chain_m old_m new_m gain_m",
                "chain_m old_m new_m gain_m",
            )
        )
        fit_stats["examples"] = len(locations)

    counts = Counter(v["decision"] for v in sites)
    info = dict(
        version="4.4.0",
        hybrid=hybrid_summary,
        ordered_fit=dict(fit_stats),
        hold_ranges=holds,
        include_side_roads=bool(scene and side_roads),
        crs=ds.crs.authid(),
        sources=[dict(filename=p.name, sha256=h) for p, h in hashes.items()],
        max_shift=cap,
        original_roads=len(matched),
        survey_links=survey.featureCount(),
        roads_changed=len(changed),
        mode=mode,
        image_stations=dict(Counter(r["state"] for r in image_checks())),
        fitted_file="road_preview.shp" if preview else "road_fitted.shp",
        osm_evidence=ev.source.name,
        osm_id_matches=ev.found,
        split_sites=counts["SPLIT"],
        protected=counts["NO_TURN"],
        held=len(sites) - counts["SPLIT"] - counts["NO_TURN"],
        segments=len(network),
        bridge_trials=len(trial) - len(network),
        open_ends=len(ends),
        components_before=bc,
        components_after=ac,
        offset_runs=len(offsets),
        motor_pairs=len(motor),
        motor_opened=sum(row["result"] == "OPENED" for row in motor),
        control_pairs=len(pairs),
        paths_before=sum(row["before_m"] is not None for row in pairs),
        paths_trial=sum(row["trial_m"] is not None for row in pairs),
        metrics=[v for v in stats if v["link"] == "ALL"],
    )
    staging = Path(
        tempfile.mkdtemp(
            prefix="RoadRepair_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_",
            dir=str(out),
        )
    )
    result = staging
    try:
        pending = staging / "INCOMPLETE.txt"
        pending.write_text(
            "Do not use. Processing or verification has not completed.",
            encoding="utf-8",
        )
        shp = staging / info["fitted_file"]
        progress(79, "Writing and verifying the fitted shapefile")
        write_shapefile(raw, road, ds, matched, shp)
        if ordered_fit:
            ordered.routing_shp(staging, ds, verified)
        gp = staging / "road_repair.gpkg"
        progress(84, "Saving GeoPackage layers and routing scenarios")
        io.write_layers(gp, layers, fresh_directory=True)
        for name, edges in [
            ("matched", matched),
            ("network", network),
            ("bridge_test", trial),
        ]:
            actual = io.load(
                QgsVectorLayer(str(gp) + "|layername=" + name, name, "ogr")
            )
            if set(actual.edges) != set(edges):
                raise ValueError("Output key mismatch in " + name)
            for k, e in edges.items():
                v = actual.edges[k]
                if (
                    v.ids != e.ids
                    or v.g.asWkb() != e.g.asWkb()
                    or (e.history != "TRIAL_ONLY" and v.attrs[7:] != e.attrs)
                ):
                    raise ValueError(
                        "GeoPackage verification failed for " + name + " " + k
                    )
        for name, edges in [
            ("survey_candidate", alternate),
            ("reviewed_edges", verified),
        ]:
            out_layer = QgsVectorLayer(str(gp) + "|layername=" + name, name, "ogr")
            if not out_layer.isValid() or out_layer.featureCount() != len(edges):
                raise ValueError("Graph row count mismatch")
            seen = set()
            for f in out_layer.getFeatures():
                e = edges[f["rr_id"]]
                if (
                    e.key in seen
                    or f["rr_from"] != e.s
                    or f["rr_to"] != e.t
                    or f.geometry().asWkb() != e.g.asWkb()
                ):
                    raise ValueError("Graph endpoint verification failed on " + e.key)
                seen.add(e.key)
            del out_layer
        for name, rows in files.items():
            if rows:
                table(staging / (name + ".csv"), rows)
        progress(94, "Saving audit and survey measurements")
        for name, rows in [
            ("alignment", list(audit.values())),
            ("passes", log),
            ("junctions", sites),
            ("large_offsets", sorted(offsets, key=lambda x: -x["max_m"])),
            ("links", [r for _, r in links]),
            ("routes", pairs),
            ("motor_pairs", motor),
            ("survey_summary", stats),
        ]:
            if rows:
                table(staging / (name + ".csv"), rows)
        if scene:
            table(staging / "image_checks.csv", list(image_checks()))
            table(
                staging / "image_audit.csv",
                [
                    dict(
                        parent=k,
                        decision=audit[k]["decision"],
                        reason=(
                            v.why if k in changed or not v.geom else "Topology guard"
                        ),
                        score_in=v.before,
                        score_out=v.after,
                        peak_m=v.peak,
                        supported_m=v.supported,
                    )
                    for k, v in img_rows.items()
                ],
            )
        table(
            staging / "survey_check.csv",
            stations,
            ["corridor", "chain_m", "x", "y", "before_m", "after_m"],
        )
        (staging / "summary.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf8",
        )
        note = Path(__file__).with_name("GALLIMAPS.md").read_text(encoding="utf8")
        (staging / "README.md").write_text(note, encoding="utf8")
        progress(96, "Building a portable QGIS review project")
        views = [
            (f"RGB • {k}", en.pt(v.focus).boundingBox().buffered(100))
            for k, v in img_rows.items()
            if v.focus is not None
        ][:3]
        views += [
            ("Trial bridge " + r["osm"], g.boundingBox().buffered(55))
            for g, r in links
            if r["action"] == "BRIDGE_TRIAL"
        ]
        for r in sorted(offsets, key=lambda v: -v["max_m"])[:5]:
            views.append(
                (
                    "Offset • " + r["parent"],
                    en.pt(QgsPointXY(r["x"], r["y"])).boundingBox().buffered(150),
                )
            )
        for site in sites:
            if site["decision"] != "SPLIT":
                views.append(
                    (
                        site["site"] + " • " + site["decision"],
                        en.pt(QgsPointXY(site["x"], site["y"]))
                        .boundingBox()
                        .buffered(65),
                    )
                )
        galli_map.portable(staging, views)
        progress(98, "Checking that both input files are unchanged")
        if any(digest(p) != h for p, h in hashes.items()):
            raise ValueError("An input changed during the run. Save edits and repeat.")
        from . import verify_results

        (staging / "feature_hashes.json").write_text(
            json.dumps(verify_results.features(gp), indent=2), encoding="utf8"
        )
        shutil.copyfile(
            Path(__file__).with_name("verify_results.py"), staging / "verify_results.py"
        )
        with (staging / "SHA256.txt").open("x", encoding="utf8") as manifest:
            for file in sorted(staging.iterdir()):
                if (
                    file.is_file()
                    and file.name
                    not in ("INCOMPLETE.txt", "SHA256.txt", "road_repair.gpkg")
                    and not file.name.endswith(("-wal", "-shm", "-journal"))
                ):
                    manifest.write(digest(file) + "  " + file.name + "\n")
        pending.unlink()
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return result, info
