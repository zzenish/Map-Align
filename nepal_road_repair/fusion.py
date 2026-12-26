"""Join image fits, track consensus and OSM comparisons. No source edits."""

from dataclasses import dataclass, replace
from pathlib import Path
import statistics as stats
import numpy as np
from qgis.core import QgsPointXY
from . import storage as io, engine as en, vision as vi, evidence as ev, bends, routes


@dataclass
class Proposal:
    kind: str
    fit: object
    rank: int
    votes: int
    gps_gain: object
    osm_gain: object
    reason: str
    default: bool

    @property
    def name(self):
        return self.kind + " / " + self.fit.key


def classify(e, c, observations, method):
    gps = []
    osm = []
    n = 0
    for _, q, t, a, b in observations:
        p = en.pt(QgsPointXY(*q))
        if c.geom.distance(p) < 0.5:
            continue
        for v, records in [(a, gps), (b, osm)]:
            if not v:
                continue
            if records is gps:
                n = max(n, v[1])
                if v[1] < 3 or v[2] > 2.5:
                    continue
            pt = en.pt(QgsPointXY(q[0] + v[0] * t[1], q[1] - v[0] * t[0]))
            records.append(e.g.distance(pt) - c.geom.distance(pt))
    gg = stats.median(gps) if len(gps) >= 3 else None
    og = stats.median(osm) if len(osm) >= 3 else None
    # A rank is a triage rule only. Agreement with the same source never counts twice.
    rank = round(36 + 26 * c.after + 16 * max(0, c.after - c.before)) if method != "GPS" else 56
    veto = gg is not None and gg < -0.8 and method != "GPS"
    if gg is not None and method != "GPS":
        rank += 15 if gg > 0.5 else -26 if veto else 0
    if og is not None:
        rank += 8 if og > 0.5 else -12 if og < -0.8 else 0
    auto = method == "RGB" and not veto and rank >= 46
    why = c.why
    if veto:
        why = "GPS conflicts with this fit. " + why
    if method == "GPS":
        if c.supported:
            change = c.after - c.before
            rank += 12 if change > 0.12 else -18 if change < -0.12 else 0
            why += (
                ". RGB gain"
                if change > 0.12
                else ". RGB conflict"
                if change < -0.12
                else ". RGB inconclusive"
            )
        else:
            why += ". No usable RGB check"
    if method == "BEND":
        rank = min(rank, 59)
    return Proposal(method, c, max(0, min(99, rank)), n, gg, og, why, auto)


class Run:
    def __init__(
        self,
        ds,
        image=None,
        gps=None,
        osm=None,
        scorefile=None,
        limit=6.0,
        threshold=0.60,
        progress=None,
    ):
        if len(ds.edges) > 20000 or sum(e.g.length() for e in ds.edges.values()) > 500000:
            raise ValueError("Partition the network into local jobs first.")
        if not any((image, gps, osm, scorefile)):
            raise ValueError("Choose at least one image, GPS, OSM or score input.")
        if not (2 <= limit <= 10 and 0.45 <= threshold <= 0.95):
            raise ValueError("Use a 2–10 m search and 0.45–0.95 strip score.")
        self.ds = ds
        self.limit = limit
        self.threshold = threshold
        self.image = Path(image).name if image else ""
        self.gpsname = gps.name() if gps else ""
        self.osmname = osm.name() if osm else ""
        self.gridname = Path(scorefile).name if scorefile else ""
        self.proposals = {}
        self.cuts = []
        self.compare = []
        self.hits = []
        self.summary = []
        self.net = net = en.Network(ds.edges)
        self.trace = tr = ev.Index(gps, ds.crs, True)
        self.ref = ref = ev.Index(osm, ds.crs)
        grid = bends.Grid(scorefile, ds.crs) if scorefile else None

        def tick(p):
            if progress:
                progress(int(p), 100)

        scene = vi.Scene(image, ds.crs) if image else None
        if grid:
            from qgis.core import QgsRectangle

            region = QgsRectangle(
                grid.x, grid.y - 2 * grid.grid.shape[0], grid.x + 2 * grid.grid.shape[1], grid.y
            )
            if not any(e.g.boundingBox().intersects(region) for e in ds.edges.values()):
                raise ValueError("Roads and bend grid do not overlap.")
            if (
                scene
                and max(
                    abs(region.xMinimum() - scene.extent.xMinimum()),
                    abs(region.yMinimum() - scene.extent.yMinimum()),
                    abs(region.xMaximum() - scene.extent.xMaximum()),
                    abs(region.yMaximum() - scene.extent.yMaximum()),
                )
                > 3
            ):
                raise ValueError(
                    "The bend grid must cover the same RGB image. Recreate it with Scan image only."
                )
        if scene and not any(e.g.boundingBox().intersects(scene.extent) for e in ds.edges.values()):
            raise ValueError("Raster and roads do not overlap.")
        for index, label in ((tr, "GPS"), (ref, "OSM")):
            if index.lines and not any(net.near(g, 80) for _, g in index.lines):
                raise ValueError(label + " evidence does not overlap this road network.")
        for i, (k, e) in enumerate(sorted(ds.edges.items())):

            def step():
                tick(5 + 80 * i / len(ds.edges))

            step()
            obs, gfit = ev.section(e, tr, ref, net, limit) if tr.lines or ref.lines else ([], None)
            fit = (
                vi.analyse(e, scene, net, limit, threshold, step)
                if scene
                else vi.Finding(k, "NO_RGB", "No image")
            )
            curve = (
                bends.rebuild(e, grid, net)
                if grid and not (fit.status == "HOLD" and "Outside" in fit.why)
                else None
            )
            if gfit and scene:
                old = []
                new = []
                for _, q, t, a, b in obs:
                    p = en.pt(QgsPointXY(*q))
                    if gfit.geom.distance(p) < 0.5:
                        continue
                    target = gfit.geom.nearestPoint(p).asPoint()
                    offset = (target.x() - q[0]) * t[1] - (target.y() - q[1]) * t[0]
                    scores, valid = scene.score(
                        np.array([q]), np.array([t]), np.array([0.0, offset])
                    )
                    if valid[0]:
                        old.append(scores[0, 0])
                        new.append(scores[0, 1])
                if len(old) >= 3:
                    gfit.supported = len(old)
                    gfit.before = float(np.mean(old))
                    gfit.after = float(np.mean(new))
            self.hits.extend((en.pt(p), [k, b, d]) for p, b, d, _ in (fit.observed or []))
            n_gps = []
            distances = []
            voters = []
            good = 0
            for _, q, t, a, b in obs:
                if a:
                    n_gps.append(abs(a[0]))
                    voters.append(a[1])
                    good += int(a[1] >= 3 and a[2] <= 2.5)
                if b:
                    distances.append(abs(b[0]))
                self.cuts.append(
                    (
                        en.pt(QgsPointXY(*q)),
                        [
                            k,
                            a[0] if a else None,
                            a[1] if a else 0,
                            a[2] if a else None,
                            a[3] if a else 0,
                            b[0] if b else None,
                        ],
                    )
                )
            self.compare.append(
                (
                    e.g,
                    [
                        k,
                        fit.status,
                        fit.why,
                        len(n_gps),
                        max(voters, default=0),
                        good,
                        stats.median(n_gps) if n_gps else None,
                        len(distances),
                        stats.median(distances) if distances else None,
                        round(fit.supported, 1),
                    ],
                )
            )
            for name, c in [("RGB", fit), ("GPS", gfit), ("BEND", curve)]:
                if c and c.geom is not None:
                    r = classify(e, c, obs, name)
                    self.proposals[r.name] = r
        tick(86)
        self.gaps = ev.missing(net, ref, tr, scene, lambda: tick(86))
        if grid:
            self.gaps.extend(bends.unmapped(grid, net))
        tick(92)
        self.grades = ev.crossings(net)
        tick(95)
        selected = set()
        # Keep alternative proposals per edge, but preselect only compatible images.
        for name in sorted(self.proposals, key=lambda x: -self.proposals[x].rank):
            r = self.proposals[name]
            if r.default:
                for b in net.near(r.fit.geom, limit * 2):
                    if "RGB / " + b.key not in selected:
                        continue
                    if collision(
                        ds.edges[r.fit.key].g,
                        b.g,
                        r.fit.geom,
                        self.proposals["RGB / " + b.key].fit.geom,
                    ):
                        r.default = False
                        r.reason = "Review nearby competing edit"
                        break
                if r.default:
                    selected.add(name)
        self.defaults = selected
        tick(100)

    def selected(self, names):
        new = dict(self.ds.edges)
        used = set()
        for name in sorted(names):
            r = self.proposals[name]
            k = r.fit.key
            e = self.ds.edges[k]
            if k in used:
                raise ValueError("Choose just one adjustment for " + k)
            used.add(k)
            updated = replace(e, g=r.fit.geom, history="FIT_" + r.kind)
            if (
                updated.ids != e.ids
                or updated.ends != e.ends
                or e.risk
                or e.structure
                or not updated.simple
                or not updated.g.isGeosValid()
            ):
                raise ValueError("Protected edge or unsafe geometry on " + k)
            new[k] = updated
        final = en.Network(new)
        for k in used:
            e = self.ds.edges[k]
            for b in final.near(new[k].g, 0.0) + self.net.near(e.g, 0.0):
                if b.key != k and collision(e.g, self.ds.edges[b.key].g, new[k].g, new[b.key].g):
                    raise ValueError(
                        "Crossing conflict on "
                        + k
                        + " with "
                        + b.key
                        + ". Clear one of the proposed edits."
                    )
        return new

    def pairs(self, chosen):
        return routes.examples(self.ds.edges, {self.proposals[n].fit.key for n in chosen})

    def export(self, dest, chosen, pairs=None):
        ds = self.ds
        corrected = self.selected(chosen)

        def layer(ty, name, cols, values, nums=""):
            return (
                name,
                io.populate(io.mem(ty, name, ds.crs, io.fields(cols, nums.split())), values),
            )

        report = []
        for name, p in self.proposals.items():
            r = p.fit
            report.append(
                (
                    r.geom,
                    [
                        name,
                        r.key,
                        p.kind,
                        "APPLIED" if name in chosen else "DEFERRED",
                        p.reason,
                        p.rank,
                        p.votes,
                        p.gps_gain,
                        p.osm_gain,
                        r.peak,
                        r.moved,
                        r.before if p.kind != "GPS" or r.supported else None,
                        r.after if p.kind != "GPS" or r.supported else None,
                        self.image,
                        self.gridname,
                        self.gpsname,
                        self.osmname,
                        self.limit,
                        self.threshold,
                    ],
                )
            )
        layers = [
            ("original", io.roads_layer(ds, ds.edges, "original")),
            ("corrected", io.roads_layer(ds, corrected, "corrected")),
            layer(
                "LineString",
                "proposals",
                "proposal rr_id method decision reason rank_score max_trips gps_gain osm_gain peak_m span_m score_in score_out image grid gps osm radius cutoff",
                report,
                "rank_score max_trips gps_gain osm_gain peak_m span_m score_in score_out radius cutoff",
            ),
            layer(
                "LineString",
                "comparison",
                "rr_id image_state reason gps_sites max_trips gps_strong median_gps_m osm_sites median_osm_m support_m",
                self.compare,
                "gps_sites max_trips gps_strong median_gps_m osm_sites median_osm_m support_m",
            ),
            layer(
                "Point",
                "stations",
                "rr_id gps_right_m trips mad_m directions osm_right_m",
                self.cuts,
                "gps_right_m trips mad_m directions osm_right_m",
            ),
            layer("Point", "road_hits", "rr_id response right_m", self.hits, "response right_m"),
            layer(
                "LineString",
                "missing_roads",
                "source ref_id median_trips image_fraction length_m note",
                self.gaps,
                "median_trips image_fraction length_m",
            ),
            layer("Point", "crossings", "road_a road_b class level_a level_b linked", self.grades),
            (
                "route_checks",
                routes.layer(ds.crs, ds.edges, corrected, pairs or self.pairs(chosen)),
            ),
        ]
        return io.write_layers(dest, layers)


def collision(a, b, x, y):
    i = a.intersection(b)
    j = x.intersection(y)
    return bool(
        i.lastError()
        or j.lastError()
        or (i.isEmpty() != j.isEmpty())
        or (not i.isEmpty() and not i.isGeosEqual(j))
    )
