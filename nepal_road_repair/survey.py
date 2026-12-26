"""Match differently segmented road/survey layers in a local metric CRS. No external runtime."""

from collections import defaultdict
from dataclasses import replace
import math
import re
import numpy as np
from qgis.core import QgsFeature, QgsPointXY, QgsSpatialIndex, QgsRectangle
from . import engine as en


def code(text):
    return re.sub(r"[\s_-]+", "", str(text).strip().upper())


def pts(g):
    return [(p.x(), p.y()) for p in g.asPolyline()]


def geom(points):
    return en.line([QgsPointXY(float(x), float(y)) for x, y in points])


def chainage(x):
    return np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(x, axis=0), axis=1))]


def interp(x, d, q):
    return np.column_stack((np.interp(q, d, x[:, 0]), np.interp(q, d, x[:, 1])))


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-10)


def ramp(x, a, b):
    u = np.clip((x - a) / (b - a), 0, 1)
    return u * u * (3 - 2 * u)


def runs(mask):
    diff = np.diff(np.r_[0, mask.astype(int), 0])
    return zip(np.flatnonzero(diff == 1), np.flatnonzero(diff == -1))


def gaussian(x, sigma):
    r = int(4 * sigma + 0.5)
    w = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    return np.column_stack(
        [np.convolve(np.pad(a, r, mode="symmetric"), w / w.sum(), "valid") for a in x.T]
    )


def separation(samples, anchors):
    ix = np.searchsorted(anchors, samples).clip(1, len(anchors) - 1)
    return np.minimum(abs(anchors[ix] - samples), abs(anchors[ix - 1] - samples))


class Segments:
    """An R-tree over individual segments, with exact line distance and projection."""

    def __init__(self, lines):
        coords = [np.asarray(x, dtype=float) for x in lines]
        self.origin = np.concatenate([x[:-1] for x in coords])
        self.delta = np.concatenate([np.diff(x, axis=0) for x in coords])
        self.len2 = np.sum(self.delta * self.delta, axis=1)
        self.length = np.sqrt(self.len2)
        self.start = np.concatenate([chainage(x)[:-1] for x in coords])
        self.idx = QgsSpatialIndex()
        for j in np.flatnonzero(self.len2 > 1e-14):
            f = QgsFeature()
            f.setId(int(j))
            p = self.origin[j]
            f.setGeometry(geom([p, p + self.delta[j]]))
            if not self.idx.addFeature(f):
                raise RuntimeError("Failed to index survey segments.")

    def project(self, x):
        # Exhaust all intersecting segments in a growing square. Only commit the
        # closest foot when its distance is within the square's inscribed disk.
        z = np.zeros(len(x))
        feet = np.zeros_like(x, dtype=float)
        work = np.arange(len(x))
        radius = 12.0
        while len(work):
            redo = []
            for start in range(0, len(work), 512):
                block = work[start : start + 512]
                hits = [
                    self.idx.intersects(
                        QgsRectangle(a - radius, b - radius, a + radius, b + radius)
                    )
                    for a, b in x[block]
                ]
                counts = np.array([len(v) for v in hits])
                redo.extend(block[counts == 0])
                if not counts.any():
                    continue
                row = np.repeat(block, counts)
                ii = np.fromiter(
                    (k for group in hits for k in group), dtype=np.int64, count=len(row)
                )
                u = (
                    np.sum((x[row] - self.origin[ii]) * self.delta[ii], axis=1)
                    / self.len2[ii]
                ).clip(0, 1)
                projected = self.origin[ii] + u[:, None] * self.delta[ii]
                err = np.sum((x[row] - projected) ** 2, axis=1)
                # Select the least-distance segment of each point, breaking ties by index.
                order = np.lexsort((ii, err, row))
                s = order[np.r_[True, np.diff(row[order]) != 0]]
                redo.extend(row[s[err[s] > radius * radius]])
                feet[row[s]] = projected[s]
                z[row[s]] = self.start[ii[s]] + u[s] * self.length[ii[s]]
            work = np.asarray(redo, dtype=int)
            radius *= 2
            if radius > 1e7:
                raise ValueError("No projected survey segment within range. Check CRS.")
        return z, feet

    def distance(self, x):
        return np.linalg.norm(x - self.project(x)[1], axis=1)


class Corridor:
    def __init__(self, ref, number, lines):
        self.ref = ref
        self.name = ref + "_" + str(number)
        self.links = []
        path = []
        for name, points in lines:
            start = len(path) - 1 if path else 0
            path.extend(points[1:] if path else points)
            self.links.append((name, start, len(path) - 1))
        self.g = geom(path)
        if not self.g.isSimple() or self.g.length() < 1 or path[0] == path[-1]:
            raise ValueError(
                "Survey "
                + ref
                + " folds onto itself or is closed. Use a simple open corridor."
            )
        self.xy = np.array(path)
        self.d = chainage(self.xy)
        self.idx = Segments([self.xy])
        self.roads = []
        self.connectors = []
        self.positions = {}
        self.controls = []

    def endpoints(self, edge):
        x = np.array([(p.x(), p.y()) for p in edge.ends])
        return self.idx.project(x)[0]

    def score(self, g):
        if not self.g.boundingBox().buffered(45).intersects(g.boundingBox()):
            return None
        x = np.array(pts(g))
        d = chainage(x)
        t = np.linspace(0, d[-1], max(4, 1 + math.ceil(d[-1] / 25)))
        sample = interp(x, d, t)
        z, q = self.idx.project(sample)
        err = np.linalg.norm(q - sample, axis=1)
        ratio = abs(z[-1] - z[0]) / d[-1]
        if d[-1] < 34 and np.max(err) < 8:
            return float(np.median(err))
        if ratio < 0.55 or ratio > 1.65 or np.mean(err <= 30) < 0.55:
            return None
        return float(np.median(err))

    def fit(self, e, shared, cap):
        xy = pts(e.g)
        coords = np.array(xy)
        d = chainage(coords)
        if np.any(np.diff(d) < 1e-7):
            return None, 0, "REPEATED_VERTEX"
        t = np.linspace(0, d[-1], 1 + int(np.ceil(d[-1] / 2)))
        pos = interp(coords, d, t)
        z, q = self.idx.project(pos)
        dif = q - pos
        dist = np.linalg.norm(dif, axis=1)
        direction = np.sign(z[-1] - z[0])
        dt = unit(interp(coords, d, t + 6) - interp(coords, d, t - 6))
        ht = (
            unit(interp(self.xy, self.d, z + 6) - interp(self.xy, self.d, z - 6))
            * direction
        )
        angle = (ht * dt).sum(axis=1)
        v = np.gradient(z, t) * direction
        pins = [i for i, p in enumerate(xy) if i in (0, len(xy) - 1) or p in shared]
        locks = separation(t, d[pins])
        ok = (
            (dist < 8)
            & (angle > 0.88)
            & (v > -0.02)
            & (v < 2.1)
            & (z > 3)
            & (z < self.d[-1] - 3)
        )
        targets = np.zeros(len(t))
        for i, j in runs(ok):
            if t[j - 1] - t[i] < 34:
                continue
            targets[i:j] = ramp(t[i:j] - t[i], 0, 15) * ramp(t[j - 1] - t[i:j], 0, 15)
        bound = targets * ramp(locks, 3, 23)
        shift = gaussian(dif, 2.7) * bound[:, None] * 0.86
        shift *= np.minimum(1, cap / np.maximum(np.linalg.norm(shift, axis=1), 1e-8))[
            :, None
        ]
        improvement = dist - self.idx.distance(pos + shift)
        shift *= ramp(improvement, 0.08, 0.65)[:, None]
        shift = gaussian(shift, 1.35) * ramp(bound, 0, 0.11)[:, None]
        extra = (np.linalg.norm(shift, axis=1) > 0.01) & (separation(t, d) > 1)
        all_d = np.sort(np.r_[t[extra], d])
        old = interp(coords, d, all_d)
        delta = interp(shift, t, all_d)
        original = np.searchsorted(all_d, d)
        old[original] = coords
        delta[original[pins]] = 0
        delta[np.linalg.norm(delta, axis=1) < 0.01] = 0
        length = np.linalg.norm(delta, axis=1)
        peak = float(np.max(length))
        if peak < 0.20:
            return None, 0, "LOW_SUPPORT"
        trial = geom((old + delta)[np.isin(all_d, d) | (length > 0.001)])
        if not (
            trial.isSimple()
            and trial.isGeosValid()
            and 0.975 < trial.length() / e.g.length() < 1.025
        ):
            return None, 0, "SHAPE_HOLD"
        return trial, peak, "CANDIDATE"

    def offsets(self, e):
        x = np.array(pts(e.g))
        d = chainage(x)
        t = np.linspace(0, d[-1], 1 + math.ceil(d[-1] / 5))
        pos = interp(x, d, t)
        z, q = self.idx.project(pos)
        err = np.linalg.norm(q - pos, axis=1)
        for i, j in runs(err > 8):
            if j - i >= 3:
                p = i + np.argmax(err[i:j])
                yield dict(
                    corridor=self.name,
                    parent=e.key,
                    from_m=float(t[i]),
                    to_m=float(t[j - 1]),
                    max_m=float(err[p]),
                    x=float(pos[p, 0]),
                    y=float(pos[p, 1]),
                    survey_m=float(z[p]),
                )

    def measure(self, before, after):
        keys = self.roads + self.connectors
        if not keys:
            return [], []
        low = min(min(self.positions[k]) for k in keys)
        high = max(max(self.positions[k]) for k in keys)
        z = np.arange(math.ceil(low / 5) * 5, high, 5.0)
        if not len(z):
            return [], []
        xy = interp(self.xy, self.d, z)
        a, b = [
            Segments([pts(edges[k].g) for k in keys]).distance(xy)
            for edges in [before, after]
        ]
        stat = []
        for link, i, j in [("ALL", 0, -1)] + self.links:
            mask = (z >= self.d[i]) & (z < self.d[j])
            if not mask.any():
                continue
            aa, bb = a[mask], b[mask]
            stat.append(
                dict(
                    corridor=self.name,
                    link=link,
                    points=len(aa),
                    median_before=float(np.median(aa)),
                    median_after=float(np.median(bb)),
                    p95_before=float(np.percentile(aa, 95)),
                    p95_after=float(np.percentile(bb, 95)),
                    closer=int(sum(aa - bb > 0.5)),
                    farther=int(sum(bb - aa > 0.5)),
                    similar=int(sum(abs(bb - aa) <= 0.5)),
                )
            )
        return stat, [
            (self.name, float(v), float(p[0]), float(p[1]), float(o), float(n))
            for v, p, o, n in zip(z, xy, a, b)
        ]


def assemble(features):
    """Merge end-matched survey links. Reject ambiguous branching rather than jumping branches."""
    groups = defaultdict(list)
    for ref, label, g in features:
        ps = [(p.x(), p.y()) for p in en.clean(g.asPolyline())]
        if len(ps) < 2 or not g.isSimple():
            raise ValueError("Check the geometry of survey link " + label)
        groups[ref].append((label, ps))
    result = []
    for ref, lines in groups.items():
        endpoints = defaultdict(list)
        for i, (_, ps) in enumerate(lines):
            for p in (ps[0], ps[-1]):
                endpoints[p].append(i)
        if any(len(v) > 2 for v in endpoints.values()):
            raise ValueError(
                "Branching survey for "
                + ref
                + ". Export a single carriageway for each route code."
            )
        unused = set(range(len(lines)))
        count = 0
        for start, links in endpoints.items():
            if len(links) != 1 or links[0] not in unused:
                continue
            p = start
            ordered = []
            while True:
                options = [j for j in endpoints[p] if j in unused]
                if not options:
                    break
                j = options[0]
                unused.remove(j)
                label, ps = lines[j]
                if ps[0] != p:
                    ps = ps[::-1]
                ordered.append((label, ps))
                p = ps[-1]
            count += 1
            result.append(Corridor(ref, count, ordered))
        if unused:
            raise ValueError(
                "Closed or duplicated survey for "
                + ref
                + ". Supply distinct open links."
            )
    return result


def match(edges, corridors, shared, cap, progress, fitter=None):
    grouped = defaultdict(list)
    for c in corridors:
        grouped[c.ref].append(c)
    candidates = {}
    audit = {}
    offsets = []
    for i, (k, e) in enumerate(edges.items()):
        if i % 20 == 0:
            progress(13 + 27 * i / len(edges), "Matching roads to survey links")
        row = audit[k] = dict(
            parent=k,
            ref=e.tags.get("ref", ""),
            corridor="",
            decision="NO_ROUTE",
            peak_m=0.0,
            length_in=e.g.length(),
            length_out=e.g.length(),
        )
        cs = grouped.get(code(row["ref"]), [])
        if not cs:
            continue
        matches = [(v, c) for c in cs if (v := c.score(e.g)) is not None]
        matches.sort(key=lambda pair: pair[0])
        if not matches:
            row["decision"] = "OUTSIDE_OR_WEAK"
            continue
        if len(matches) > 1 and matches[1][0] - matches[0][0] < 3:
            row["decision"] = "AMBIGUOUS"
            continue
        c = matches[0][1]
        c.roads.append(k)
        c.positions[k] = c.endpoints(e)
        row["corridor"] = c.name
        if fitter is None:
            offsets.extend(c.offsets(e))
        if e.structure:
            row["decision"] = "STRUCTURE_LOCK"
            continue
        if e.risk or e.tags.get("route_moto") in ("0", "no", "false"):
            row["decision"] = "PROTECTED"
            continue
        if e.g.length() < 34:
            row["decision"] = "SHORT"
            continue
        trial, peak, reason = (
            c.fit(e, shared, cap) if fitter is None else fitter(c, e, shared, cap)
        )
        row["decision"] = reason
        if trial is not None:
            candidates[k] = trial
            row["peak_m"] = peak
    if not any(c.roads for c in corridors):
        raise ValueError(
            "No route and geometry match. Check the layer order, route references, coverage and CRS."
        )
    # A short legacy link between two matched road ends participates in diagnostics only.
    for c in corridors:
        ends = {v for k in c.roads for v in edges[k].ids}
        for k, e in edges.items():
            if (
                audit[k]["corridor"]
                or e.structure
                or e.risk
                or e.g.length() > 100
                or not all(n in ends for n in e.ids)
            ):
                continue
            if e.tags.get("route_moto") in ("0", "no", "false") or e.tags.get(
                "highway"
            ) not in (
                "primary",
                "secondary",
                "trunk",
                "tertiary",
            ):
                continue
            if (
                c.score(e.g) is not None
                and max(c.idx.distance(np.array(pts(e.g)))) <= 8
            ):
                audit[k].update(corridor=c.name, decision="CONNECTOR_CHECK_ONLY")
                c.connectors.append(k)
                c.positions[k] = c.endpoints(e)
    return candidates, audit, offsets


def apply(edges, candidates, audit, cap, progress):
    remaining = dict(candidates)
    passed = []
    current = dict(edges)
    for n in range(1, len(candidates) + 1):
        if not remaining:
            break
        progress(
            40 + 11 * (1 - len(remaining) / len(candidates)),
            f"Checking proposed edits • pass {n}",
        )
        issues, _ = en.scan(current, remaining, cap=cap + 0.01, limit=0.19)
        chosen = {
            i
            for i, x in enumerate(issues)
            if x.code == "OFFSET" and x.auto and x.action == "realign"
        }
        current = en.repair(current, issues, chosen)
        moved = set()
        for item in issues:
            if item.code != "OFFSET":
                continue
            key = item.keys[0]
            passed.append(
                dict(pass_no=n, parent=key, distance_m=item.value, status=item.status)
            )
            if item.status == "Applied":
                moved.add(key)
                audit[key].update(
                    decision="SURVEY_FIT", length_out=current[key].g.length()
                )
        for k in moved:
            remaining.pop(k)
        if not moved:
            break
    for k in remaining:
        audit[k].update(decision="GUARD_HOLD", peak_m=0.0)
    net = en.Network(current)
    for k, v in current.items():
        if v.ends != edges[k].ends or v.ids != edges[k].ids:
            raise ValueError("Endpoint changed on " + k)
        if audit[k]["decision"] == "SURVEY_FIT":
            # Compare every old and new intersecting pair, including interactions across passes.
            keys = {e.key for e in net.near(v.g, cap + 0.1)} | {
                e.key for e in net.near(edges[k].g, cap + 0.1)
            }
            for b in keys - {k}:
                a0 = edges[k].g.intersection(edges[b].g)
                a1 = v.g.intersection(current[b].g)
                if (
                    a0.lastError()
                    or a1.lastError()
                    or not ((a0.isEmpty() and a1.isEmpty()) or a0.isGeosEqual(a1))
                ):
                    raise ValueError(
                        "Changed intersection between "
                        + k
                        + " and "
                        + b
                        + ". No output committed."
                    )
        current[k] = replace(
            v, history="SURVEY_FIT" if audit[k]["decision"] == "SURVEY_FIT" else "KEEP"
        )
    return current, passed
