"""Cross-sections, trace consensus, missing stretches and grade checks, in metres."""

from collections import defaultdict
from math import floor, hypot
import statistics as stats
import numpy as np
from qgis.core import QgsCoordinateTransform, QgsGeometry, QgsProject, QgsPointXY, Qgis
from . import engine as en, storage as io, vision as vi


class Index:
    """Uniform grid of segments. Every trip has at most one vote per station."""

    def __init__(self, layer, crs, gps=False):
        self.grid = defaultdict(list)
        self.lines = []
        self.gps = gps
        if layer is None:
            return
        if (
            not layer.isValid()
            or not layer.crs().isValid()
            or layer.geometryType() != Qgis.GeometryType.Line
            or layer.isEditable()
        ):
            raise ValueError("Select a saved line layer with a valid CRS for each evidence source.")
        tr = QgsCoordinateTransform(layer.crs(), crs, QgsProject.instance())
        seen = set()
        for f in layer.getFeatures():
            key = (
                (io.value(f, "trip_id") or io.value(f, "track_id") or str(f.id()))
                if gps
                else str(f.id())
            )
            accuracy = io.value(f, "accuracy_m")
            if gps and accuracy and float(accuracy) > 12:
                continue
            g = QgsGeometry(f.geometry())
            if g.isEmpty():
                continue
            if g.transform(tr) != Qgis.GeometryOperationResult.Success:
                raise ValueError("Transform failed for " + key)
            for seq in g.asMultiPolyline() if g.isMultipart() else [g.asPolyline()]:
                chunk = []
                for p in seq:
                    if chunk and gps and en.dist(chunk[-1], p) > 65:
                        self.add(chunk, key, seen)
                        chunk = []
                    if not chunk or en.dist(chunk[-1], p) > 0.12:
                        chunk.append(p)
                self.add(chunk, key, seen)
        if not self.lines:
            raise ValueError(
                "No usable line segments in "
                + layer.name()
                + ". For GPX use the tracks line layer."
            )

    def add(self, ps, key, seen):
        if len(ps) < 2:
            return
        sig = tuple((round(q.x(), 1), round(q.y(), 1)) for q in ps)
        if sig in seen or sig[::-1] in seen:
            return
        seen.add(sig)
        self.lines.append((key, en.line(ps)))
        for p, q in zip(ps, ps[1:]):
            x, y = p.x(), p.y()
            dx, dy = q.x() - x, q.y() - y
            l = hypot(dx, dy)
            if l < 0.1:
                continue
            if l > 50000:
                raise ValueError("Very long evidence segment. Check units and CRS.")
            item = (x, y, dx, dy, l, key)
            for a in range(
                floor((min(x, x + dx) - 14) / 32), floor((max(x, x + dx) + 14) / 32) + 1
            ):
                for b in range(
                    floor((min(y, y + dy) - 14) / 32), floor((max(y, y + dy) + 14) / 32) + 1
                ):
                    self.grid[a, b].append(item)

    def cuts(self, x, y, tx, ty, d=12.0):
        hits = {}
        blocked = set()
        for a, b, dx, dy, l, key in self.grid.get((floor(x / 32), floor(y / 32)), ()):
            den = tx * dx + ty * dy
            if abs(den) < 0.78 * l:
                continue
            u = ((x - a) * tx + (y - b) * ty) / den
            if not -0.00001 <= u <= 1.00001:
                continue
            z = (a + u * dx - x) * ty - (b + u * dy - y) * tx
            if abs(z) > d:
                continue
            if key in hits and abs(hits[key][0] - z) > 2.0:
                blocked.add(key)
            hits[key] = (z, 1 if den > 0 else -1)
        return [v for k, v in hits.items() if k not in blocked]

    def location(self, pos, t):
        vals = self.cuts(*pos, *t)
        if not vals:
            return None
        vals.sort(key=lambda r: abs(r[0]))
        if not self.gps:
            if (
                len(vals) > 1
                and abs(vals[0][0] - vals[1][0]) > 2
                and abs(vals[1][0]) - abs(vals[0][0]) < 3
            ):
                return None
            return vals[0][0], 1, 0.0, 0
        z = stats.median(x for x, _ in vals)
        mad = stats.median(abs(x - z) for x, _ in vals)
        kept = [v for v in vals if abs(v[0] - z) <= max(2.5, 2.5 * mad)]
        if not kept:
            return None
        return stats.median(x for x, _ in kept), len(kept), mad, len(set(d for _, d in kept))


def stations(e):
    xy = np.array([(p.x(), p.y()) for p in en.clean(e.g.asPolyline())])
    arc = np.r_[0, np.linalg.norm(np.diff(xy, axis=0), axis=1).cumsum()]
    s = np.linspace(0, arc[-1], max(3, int(np.ceil(arc[-1] / 4)) + 1))
    pos = vi.interpolate(arc, xy, s)
    t = vi.interpolate(arc, xy, s + 4) - vi.interpolate(arc, xy, s - 4)
    t /= np.maximum(0.001, np.linalg.norm(t, axis=1)[:, None])
    return xy, arc, s, pos, t


def spans(mask):
    z = np.diff(np.r_[0, mask.astype(int), 0])
    return zip(np.flatnonzero(z == 1), np.flatnonzero(z == -1))


def section(e, gps, osm, net, limit):
    xy, arc, s, pos, t = stations(e)
    found = []
    valid = np.zeros(len(s), bool)
    z = np.zeros(len(s))
    counts = np.zeros(len(s), int)
    for i, (q, unit) in enumerate(zip(pos, t)):
        a = gps.location(q, unit) if gps.lines else None
        b = osm.location(q, unit) if osm.lines else None
        if a:
            counts[i] = a[1]
            if a[1] >= 3 and a[2] <= 2.5 and abs(a[0]) <= limit:
                z[i] = a[0]
                valid[i] = True
        if a or b:
            found.append((i, q, unit, a, b))
    if e.risk or e.structure or arc[-1] < 34 or arc[-1] > 12000 or valid.sum() < 5:
        return found, None
    valid &= (s > 6) & (s < arc[-1] - 6)
    valid[1:-1] &= (t[2:] * t[:-2]).sum(axis=1) > 0.84
    for j in np.flatnonzero(valid):
        p = en.pt(QgsPointXY(*pos[j]))
        if any(r.key != e.key and r.g.distance(p) < limit + 3 for r in net.near(p, limit + 3)):
            valid[j] = False
    delta = np.zeros(len(s))
    for a, b in spans(valid):
        if b - a < 5:
            continue
        v = z[a:b]
        if np.max(np.abs(np.diff(v))) > 3 or np.median(abs(v)) < 1.4:
            continue
        v = vi.smooth(v, 2)
        ramp = np.minimum(np.arange(1, b - a + 1), np.arange(b - a, 0, -1)) * 1.15
        delta[a:b] = np.clip(v, -ramp, ramp)
    if (abs(delta) > 0.5).sum() < 5:
        return found, None
    u = np.unique(np.r_[arc, s])
    off = t[:, ::-1] * [1, -1] * delta[:, None]
    points = vi.interpolate(arc, xy, u) + vi.interpolate(s, off, u)
    g = en.line(en.clean([QgsPointXY(*p) for p in points]))
    if (
        not g.isSimple()
        or not g.isGeosValid()
        or abs(g.length() / arc[-1] - 1) > 0.07
        or en.changes_crossings(net, e, g)
    ):
        return found, None
    r = vi.Finding(
        e.key,
        "ADJUST",
        "Repeated GPS consensus, verify capture and access",
        geom=g,
        moved=float((abs(delta) >= 0.5).sum() * (s[1] - s[0])),
        peak=float(abs(delta).max()),
        focus=QgsPointXY(*pos[np.argmax(abs(delta))]),
    )
    return found, r


def missing(net, osm, gps, scene, progress=None):
    # Find unmapped contiguous line runs. Never insert a routable edge based on this evidence.
    candidates = []
    signatures = set()
    for source, index in [("OSM", osm), ("GPS", gps)]:
        for j, (key, g) in enumerate(index.lines):
            if progress and j % 50 == 0:
                progress()
            if g.length() < 28 or g.length() > 50000 or not net.near(g, 80):
                continue
            s = np.linspace(0, g.length(), int(g.length() / 5) + 2)
            ps = [g.interpolate(float(z)).asPoint() for z in s]
            mask = []
            for q in ps:
                p = en.pt(q)
                mask.append(not any(e.g.distance(p) < 12 for e in net.near(p, 12)))
            for a, b in spans(np.array(mask)):
                if b - a < 7:
                    continue
                cut = en.line(ps[a:b])
                mid = ps[(a + b) // 2]
                sig = (round(mid.x() / 15), round(mid.y() / 15))
                if sig in signatures:
                    continue
                arr = np.array([(p.x(), p.y()) for p in ps[a:b]])
                t = np.gradient(arr, axis=0)
                t /= np.maximum(np.linalg.norm(t, axis=1)[:, None], 0.001)
                votes = []
                for x, u in zip(arr, t):
                    m = gps.location(x, u) if gps.lines else None
                    votes.append(m[1] if m and abs(m[0]) <= 6 and m[2] <= 3 else 0)
                n = int(np.median(votes))
                if source == "GPS" and n < 3:
                    continue
                fraction = None
                if scene:
                    rgb = []
                    for z in range(0, len(t), 64):
                        p, ok = scene.score(
                            arr[z : z + 64], t[z : z + 64], np.array([-2.0, 0.0, 2.0])
                        )
                        rgb.extend(p[ok].max(axis=1).tolist())
                    if rgb:
                        fraction = round(float(np.mean(np.array(rgb) >= 0.60)), 3)
                signatures.add(sig)
                candidates.append(
                    (
                        cut,
                        [
                            source,
                            key,
                            n,
                            fraction,
                            round(cut.length(), 2),
                            "Inspect coverage, grade and legal access",
                        ],
                    )
                )
    return candidates


def crossings(net):
    rows = []
    for k, e in net.roads.items():
        for f in net.near(e.g, 0.01):
            if f.key <= k:
                continue
            for p in en.crossing_points(e.g.intersection(f.g)):
                i = e.side(p)
                j = f.side(p)
                linked = i is not None and j is not None and e.ids[i] == f.ids[j]
                different = (e.level or "0") != (f.level or "0")
                if different and linked:
                    n = len(net.nodes[e.ids[i]])
                    status = "LEVEL_CONFLICT" if n >= 4 else "CHECK_APPROACH"
                elif different:
                    status = "GRADE_SEPARATED"
                elif linked:
                    continue
                elif e.structure or f.structure:
                    status = "STRUCTURE_REVIEW"
                else:
                    status = "UNKNOWN_GRADE"
                rows.append(
                    (
                        en.pt(p),
                        [
                            k,
                            f.key,
                            status,
                            e.level or "0",
                            f.level or "0",
                            "yes" if linked else "no",
                        ],
                    )
                )
    return rows
