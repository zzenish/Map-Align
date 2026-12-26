"""Local reconstruction of severe turns over a vector-free score raster."""

import heapq, math
import numpy as np
from osgeo import gdal
from qgis.core import QgsCoordinateReferenceSystem, QgsPointXY
from . import engine as en, vision as vi


class Grid:
    def __init__(self, path, crs):
        src = gdal.Open(str(path))
        if not src or src.RasterCount != 1 or src.RasterXSize * src.RasterYSize > 1300000:
            raise ValueError("Use the local 2 m output from Scan image only.")
        self.x, r, rx, self.y, ry, h = src.GetGeoTransform()
        actual = QgsCoordinateReferenceSystem()
        actual.createFromWkt(src.GetProjection())
        if (
            actual != crs
            or (r, rx, ry, h) != (2.0, 0.0, 0.0, -2.0)
            or src.GetRasterBand(1).GetNoDataValue() != 255
        ):
            raise ValueError(
                "Score file must be the 2 m image-only output in the same local UTM as the working roads."
            )
        a = src.ReadAsArray().astype(float)
        if not np.isin(a, np.r_[0:101, 255]).all():
            raise ValueError("Invalid score values.")
        self.grid = np.where(a <= 100, a / 100.0, -1)

    def index(self, p):
        return int(math.floor((p[0] - self.x) / 2)), int(math.floor((self.y - p[1]) / 2))

    def point(self, i, j):
        return (self.x + 2 * i + 1, self.y - 2 * j - 1)

    def value(self, p):
        i, j = self.index(p)
        return (
            self.grid[j, i] if 0 <= j < self.grid.shape[0] and 0 <= i < self.grid.shape[1] else -1.0
        )

    def path(self, points):
        idx = np.array([self.index(p) for p in points])
        low = np.maximum(0, idx.min(axis=0) - 21)
        high = np.minimum(self.grid.shape[::-1], idx.max(axis=0) + 22)
        if np.any(high <= low):
            return
        vals = self.grid[low[1] : high[1], low[0] : high[0]]
        cells = np.full(vals.shape, 1e3)
        y, x = np.indices(vals.shape)
        for i, j in idx - low:
            cells = np.minimum(cells, (x - i) ** 2 + (y - j) ** 2)
        costs = 1 + 32 * (1 - np.clip(vals, 0, 1)) ** 2 + 0.0004 * cells
        costs[(vals < 0) | (cells > 400)] = np.inf
        begin, goal = tuple(idx[0] - low), tuple(idx[-1] - low)
        if any(not (0 <= a < vals.shape[1] and 0 <= b < vals.shape[0]) for a, b in (begin, goal)):
            return
        heap = [(0.0, begin)]
        d = {begin: 0}
        prev = {}
        moves = [(i, j, math.hypot(i, j)) for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j]
        while heap:
            cost, u = heapq.heappop(heap)
            if u == goal:
                break
            if cost > d[u]:
                continue
            for i, j, k in moves:
                a, b = v = (u[0] + i, u[1] + j)
                if not 0 <= a < vals.shape[1] or not 0 <= b < vals.shape[0]:
                    continue
                z = cost + costs[b, a] * k
                if z < d.get(v, np.inf):
                    d[v] = z
                    prev[v] = u
                    heapq.heappush(heap, (z, v))
        if goal not in prev:
            return
        u = goal
        coords = []
        while u != begin:
            coords.append(self.point(*(np.array(u) + low)))
            u = prev[u]
        if len(coords) < 14:
            return
        p = np.array(coords[::-1])
        p = np.column_stack([vi.smooth(v, 2) for v in p.T])
        p[0] = points[0]
        p[-1] = points[-1]
        return p


def turns(g):
    length = g.length()
    s = np.linspace(0, length, int(length / 2) + 2)
    p = np.array([[v.x(), v.y()] for v in (g.interpolate(float(z)).asPoint() for z in s)])
    a = p[16:-16] - p[:-32]
    b = p[32:] - p[16:-16]
    cos = (a * b).sum(axis=1) / np.maximum(
        0.01, np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1)
    )
    return s, p, np.flatnonzero(cos < -0.16) + 16


def rebuild(e, grid, net):
    if e.risk or e.structure or not 65 < e.g.length() < 6000:
        return None
    s, p, corners = turns(e.g)
    if not len(corners):
        return
    old = np.array([grid.value(q) for q in p])
    anchors = (old > 0.55) & (np.convolve(old, np.ones(7) / 7, mode="same") >= 0.40)
    best = None
    for group in np.split(corners, np.where(np.diff(corners) > 70)[0] + 1):
        a = group[0]
        b = group[-1]
        if b - a > 220:
            continue
        left = np.flatnonzero(anchors & (s < s[a] - 32) & (s > s[a] - 151) & (s > 5))
        right = np.flatnonzero(anchors & (s > s[b] + 32) & (s < s[b] + 151) & (s < s[-1] - 5))
        if not len(left) or not len(right):
            continue
        start = left[np.argmin(abs(s[left] - (s[a] - 135)))]
        end = right[np.argmin(abs(s[right] - (s[b] + 131)))]
        prev = old[start : end + 1]
        if (prev < 0).any() or prev.mean() > 0.58:
            continue
        new = grid.path(p[start : end + 1])
        if new is None:
            continue
        trial = en.line([QgsPointXY(*q) for q in new]).simplify(0.65)
        if trial.isEmpty() or trial.isMultipart():
            continue
        path = trial.asPolyline()
        path[0] = QgsPointXY(*p[start])
        path[-1] = QgsPointXY(*p[end])
        part = en.line(path)
        if not 0.73 < part.length() / (s[end] - s[start]) < 1.58:
            continue
        _, sample, h = turns(part)
        if not len(h):
            continue
        now = np.array([grid.value(q) for q in sample])
        gain = now.mean() - prev.mean()
        if (now < 0).any() or gain < 0.14 or now.mean() < 0.48:
            continue
        head = en.seg(e.g, 0, s[start])
        tail = en.seg(e.g, s[end], s[-1])
        out = en.line(en.clean(head[:-1] + path + tail[1:]))
        at_join = [(head[-2], path[0], path[1]), (path[-2], path[-1], tail[1])]
        if any(en.dot(en.unit(p, q), en.unit(q, r)) < 0.1 for p, q, r in at_join):
            continue
        if not out.isSimple() or not out.isGeosValid() or en.changes_crossings(net, e, out):
            continue
        peak = out.hausdorffDistanceDensify(e.g, 0.2)
        if not 3 < peak <= 42:
            continue
        if not best or gain > best[0]:
            best = (
                gain,
                vi.Finding(
                    e.key,
                    "ADJUST",
                    "Score-grid switchback. Check full turn before approving.",
                    geom=out,
                    moved=float(s[end] - s[start]),
                    before=float(prev.mean()),
                    after=float(now.mean()),
                    peak=peak,
                    focus=QgsPointXY(*p[(a + b) // 2]),
                ),
            )
    return best[1] if best else None


def unmapped(grid, net):
    """Trace elongated components of high scores outside the mapped network. Review leads only."""
    z = grid.grid
    good = z >= 0.66
    h, w = z.shape
    from qgis.core import QgsGeometry, QgsRectangle

    extent = QgsGeometry.fromRect(QgsRectangle(grid.x, grid.y - 2 * h, grid.x + 2 * w, grid.y))
    # Exclude a generous corridor around known roads using frequent samples.
    for e in net.near(extent, 20):
        g = e.g.intersection(extent.buffer(20, 4))
        if g.isEmpty():
            continue
        for part in g.asGeometryCollection() if g.isMultipart() else [g]:
            if part.length() < 0.12:
                continue
            for chain in np.arange(0, part.length() + 1, 3):
                p = part.interpolate(min(part.length(), float(chain))).asPoint()
                i, j = grid.index((p.x(), p.y()))
                if -7 <= i < w + 7 and -7 <= j < h + 7:
                    good[max(j - 7, 0) : j + 8, max(i - 7, 0) : i + 8] = False
    nodes = set(map(tuple, np.argwhere(good).tolist()))
    moves = [
        (i, j, math.hypot(i, j))
        for i in range(-2, 3)
        for j in range(-2, 3)
        if 0 < i * i + j * j <= 5
    ]

    def farthest(start, allowed):
        cost = {start: 0}
        prev = {}
        q = [(0, start)]
        while q:
            c, u = heapq.heappop(q)
            if cost[u] < c:
                continue
            for di, dj, t in moves:
                v = (u[0] + di, u[1] + dj)
                if v not in allowed:
                    continue
                if t >= 2 and (
                    z[u[0] + int(di / 2), u[1] + int(dj / 2)] < 0
                    or z[v[0] - int(di / 2), v[1] - int(dj / 2)] < 0
                ):
                    continue
                k = c + t * (1.5 - 0.5 * z[v])
                if k < cost.get(v, 1e10):
                    cost[v] = k
                    prev[v] = u
                    heapq.heappush(q, (k, v))
        return max(cost, key=cost.get), prev, cost

    results = []
    for key in sorted(nodes):
        if key not in nodes:
            continue
        a, _, cluster = farthest(key, nodes)
        nodes.difference_update(cluster)
        if len(cluster) < 18:
            continue
        b, prev, _ = farthest(a, cluster)
        px = [b]
        while px[-1] != a:
            px.append(prev[px[-1]])
        if len(px) < 16 or len(cluster) > 7 * len(px):
            continue
        line = en.line([QgsPointXY(*grid.point(j, i)) for i, j in px]).simplify(1.6)
        if line.isEmpty() or not line.isSimple() or line.length() < 60 or line.isMultipart():
            continue
        if any(line.distance(e.g) < 12 for e in net.near(line, 12)):
            continue
        results.append(
            (
                line,
                [
                    "GRID",
                    "component_" + str(len(results) + 1),
                    0,
                    None,
                    round(line.length(), 1),
                    "Image ridge away from input. Verify missing roads, paths, terraces and crop edges.",
                ],
            )
        )
    return results
