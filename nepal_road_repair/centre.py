"""4.1 cross-section and constrained curve solver. CPU, NumPy, projected metres."""

import numpy as np
from qgis.core import QgsPointXY
from . import engine as en, survey as s


def banks(rgb, prob):
    """Contrast on BOTH sides at the same half-width. Suppress a lone cut slope or a roof edge."""
    y = rgb.mean(axis=-1)
    color = rgb.mean(axis=-2)
    g = y.mean(axis=-1)
    mid = g[:, :, 6:9].mean(axis=2)
    evidence = np.zeros_like(mid)
    width = np.zeros_like(mid)
    for h in (2, 3, 4, 5):
        # Matched step edges straddling the test centre at an equal distance.
        def edge(sign):
            inner = g[:, :, 7 + sign * (h - 1)]
            flank = g[:, :, 7 + sign * (h + 1)]
            outer = g[:, :, 7 + sign * (h + 2)]
            return 0.65 * (inner - flank) + 0.35 * (mid - outer)

        l, r = edge(1), edge(-1)
        strength = np.minimum(abs(l), abs(r))
        balance = strength / (np.maximum(abs(l), abs(r)) + 0.012)
        sides = s.ramp(strength, 0.014, 0.112) * (0.58 + 0.42 * balance)
        sides *= np.where(l * r > 0, 1.0, 0.4)
        core = g[:, :, 8 - h : 7 + h]
        rough = core.std(axis=-1)
        same = np.exp(-np.maximum(rough - 0.042, 0) * 11)
        support = sides * same * (0.83 if h == 5 else 1.0)
        width = np.where(support > evidence, h, width)
        evidence = np.maximum(evidence, support)
    green = color[:, :, 7, 1] - 0.5 * (color[:, :, 7, 0] + color[:, :, 7, 2])
    strength = (0.55 * prob + 0.45 * evidence) * np.where(green > 0.085, 0.34, 1.0)
    strength[(prob <= 0) | (evidence < 0.04)] = 0
    return strength, width, evidence


def build(e, xy, arc, z, move, cap, fixed, step, active):
    """Smooth XY (including corners) on a uniform grid. Carry each immovable vertex exactly."""
    base = s.interp(xy, arc, z)
    tgt = base + move
    # Local quadratic regression (Savitzky-Golay) rounded with a positive kernel.
    # Preserve curve shape over a short window instead of rounding off each vertex independently.
    sg = np.column_stack(
        [
            np.convolve(
                np.pad(v, 3, mode="edge"),
                np.array([-2, 3, 6, 7, 6, 3, -2]) / 21,
                "valid",
            )
            for v in tgt.T
        ]
    )
    bend = s.gaussian(sg, 1.03) - tgt
    bend *= np.minimum(1, 0.8 / np.maximum(np.linalg.norm(bend, axis=1), 1e-10))[
        :, None
    ]
    shift = move + bend * active[:, None]
    amp = np.linalg.norm(shift, axis=1)
    shift *= np.minimum(1, cap / np.maximum(amp, 1e-9))[:, None]
    shift[~(active > 0)] = 0
    shift[amp < 0.012] = 0
    use = np.linalg.norm(shift, axis=1) > 0
    add = z[use | np.r_[False, use[:-1]] | np.r_[use[1:], False]]
    add = add[s.separation(add, arc) > 0.04]
    times = np.sort(np.r_[arc, add])
    delta = s.interp(shift, z, times)
    src = s.interp(xy, arc, times)
    org = np.searchsorted(times, arc)
    src[org] = xy
    delta[org[fixed]] = 0
    # Interpolate fitted positions on the resampled curve at non-anchor vertices.
    # This removes little saw teeth left by adding offsets to a coarse base.
    w = np.interp(arc, z, active)
    err = s.interp(base + shift, z, arc) - (xy + delta[org])
    err *= np.minimum(1, 0.65 / np.maximum(np.linalg.norm(err, axis=1), 1e-8))[:, None]
    delta[org] += err * w[:, None]
    delta[org[fixed]] = 0
    delta *= np.minimum(1, cap / np.maximum(np.linalg.norm(delta, axis=1), 1e-8))[
        :, None
    ]
    pt = src + delta
    # Roll back local folds, never let a segment turn back on itself.
    for _ in range(7):
        old = np.diff(src, axis=0)
        new = np.diff(pt, axis=0)
        bad = (new * old).sum(axis=1) < 0.22 * (old * old).sum(axis=1)
        if not bad.any():
            break
        ids = np.r_[bad, False] | np.r_[False, bad]
        delta[ids] *= 0.55
        pt = src + delta
    else:
        return None, 0.0
    if np.max(np.linalg.norm(delta, axis=1)) < 0.21:
        return None, 0.0
    g = s.geom(pt)
    if (
        not g.isSimple()
        or not g.isGeosValid()
        or abs(g.length() - arc[-1]) > min(0.08 * arc[-1], 0.16 * step * use.sum() + 2)
    ):
        return None, 0.0
    return g, float(np.linalg.norm(delta, axis=1).max())


def find(e, scene, net, limit, threshold, tick=None, shared=None):
    from .vision import Finding, path_fit, smooth

    def skip(why):
        return Finding(e.key, "HOLD", why)

    if e.risk or e.structure or not e.simple:
        return skip("Protected, structured or non-simple road")
    if e.g.length() < 26:
        return skip("Short edge with fixed ends")
    if not scene.extent.intersects(e.g.boundingBox()):
        return skip("Outside imagery")
    verts = s.pts(e.g)
    xy = np.asarray(verts)
    arc = s.chainage(xy)
    if np.min(np.diff(arc)) < 0.00001:
        return skip("Repeated vertex")
    if shared is None:
        shared = set()
        for other in net.near(e.g, 0.01):
            if e.key != other.key:
                shared.update(set(verts).intersection(s.pts(other.g)))
    pins = np.array([i in (0, len(xy) - 1) or v in shared for i, v in enumerate(verts)])
    n = int(np.ceil(arc[-1] / 1.65)) + 1
    z = np.linspace(0, arc[-1], n)
    step = z[1]
    pos = s.interp(xy, arc, z)
    t = s.unit(s.interp(xy, arc, z + 4) - s.interp(xy, arc, z - 4))
    normal = t[:, ::-1] * [1, -1]
    region = scene.extent
    inside = (
        (pos[:, 0] >= region.xMinimum())
        & (pos[:, 0] <= region.xMaximum())
        & (pos[:, 1] >= region.yMinimum())
        & (pos[:, 1] <= region.yMaximum())
    )
    if not inside.any():
        return skip("Outside imagery")
    shifts = np.linspace(-limit, limit, 2 * int(np.ceil(limit / 0.5)) + 1)
    centre = len(shifts) // 2
    idx = np.arange(n)
    scores = np.zeros((n, len(shifts)), dtype="f")
    width = np.zeros_like(scores)
    sides = np.zeros_like(scores)
    valid = np.zeros(n, bool)
    # Detect a credible alternative beyond the edit limit. Widen observation only.
    flank_shifts = np.arange(limit + 0.5, limit + 9.0, 1.0)
    flank_shifts = np.r_[-flank_shifts[::-1], flank_shifts]
    scout = np.zeros(n)
    for a, b in s.runs(inside):
        for j in range(a, b, 80):
            if tick:
                tick()
            sl = slice(j, min(j + 80, b))
            scores[sl], valid[sl], width[sl], sides[sl] = scene.score(
                pos[sl], t[sl], shifts, paired=True
            )
            outside, _, _, _ = scene.score(pos[sl], t[sl], flank_shifts, paired=True)
            scout[sl] = outside.max(axis=1)
    if valid.sum() < 10:
        return skip("Insufficient RGB coverage")
    locks = s.separation(z, arc[pins])
    dt = np.linalg.norm(np.gradient(t, axis=0), axis=1) / step
    unsafe = (locks < 2.4) | ~valid | (dt > 0.24) | (np.linalg.norm(t, axis=1) < 0.8)
    # Keep the normal search corridor inside local radius of curvature. Do not jump to another switchback.
    scores[dt[:, None] * np.abs(shifts[None, :]) > 0.64] = 0
    for other in net.near(e.g, limit + 3):
        if other.key == e.key or other.g.distance(e.g) > limit + 3:
            continue
        box = other.g.boundingBox().buffered(limit + 3)
        test = np.nonzero(
            valid
            & (pos[:, 0] >= box.xMinimum())
            & (pos[:, 0] <= box.xMaximum())
            & (pos[:, 1] >= box.yMinimum())
            & (pos[:, 1] <= box.yMaximum())
        )[0]
        for i in test:
            if other.g.distance(en.pt(QgsPointXY(*pos[i]))) <= limit + 2.5:
                unsafe[i] = True
    scores[unsafe] = 0
    j = path_fit(scores, shifts, step, unsafe)
    best = scores[idx, j]
    prior = scores[:, centre]
    alt = np.where(abs(shifts[None, :] - shifts[j, None]) >= 3, scores, 0).max(axis=1)
    sh = shifts[j]
    competitor = smooth(scout, 3) > smooth(best, 3) + 0.045
    conf = (
        (~competitor)
        & (best >= threshold - 0.055)
        & (best - alt > 0.1)
        & (sides[idx, j] > 0.19)
        & (abs(sh) < limit - 0.01)
        & ~unsafe
    )
    # Demand a sequence of matched centres, including support on both road margins.
    active = (
        (smooth(conf.astype(float), 5) > 0.39)
        & (smooth(best - prior, 5) > 0.103)
        & ~unsafe
    )
    active &= abs(sh) < limit - 0.01
    for a, b in s.runs(~active):
        if (
            0 < a < b < n
            and b - a <= 3
            and not unsafe[a:b].any()
            and abs(sh[a - 1] - sh[b]) <= 1.5
        ):
            active[a:b] = True
    sm = s.gaussian(
        np.column_stack([sh * np.maximum(0.08, best), np.maximum(0.08, best)]), 1.65
    )
    disp = sm[:, 0] / sm[:, 1]
    disp = np.clip(disp, sh - 0.85, sh + 0.85)
    weight = np.zeros(n)

    def evalat(offset):
        return np.array([np.interp(x, shifts, y) for x, y in zip(offset, scores)])

    for a, b in s.runs(active):
        if b - a < 13 or conf[a:b].sum() < 8:
            continue
        # A continuous high-confidence centre on both sides of the same
        # original cannot alternate sides abruptly. Quarantine unstable runs.
        if np.mean(competitor[a:b]) > 0.12:
            continue
        ok = conf[a:b]
        if np.mean(ok) < 0.45 or np.median(sides[idx[a:b], j[a:b]][ok]) < 0.32:
            continue
        if np.quantile(abs(disp[a:b]), 0.6) < 1.15:
            continue
        ramp = np.minimum(np.arange(1, b - a + 1), np.arange(b - a, 0, -1)) * step
        weight[a:b] = s.ramp(ramp, 0, max(7, 2.9 * max(abs(disp[a:b]))))
    weight *= s.ramp(locks, 2, 11)
    weight *= s.ramp(abs(disp), 0.35, 1.05)
    off = disp * weight
    corrected = evalat(off)
    for a, b in s.runs(weight > 0):
        mask = np.arange(a, b)[abs(off[a:b]) > 0.5]
        if (
            len(mask) < 6
            or np.mean(corrected[mask] - prior[mask]) < 0.13
            or np.mean(corrected[mask]) < 0.36
            or np.mean(corrected[mask] + 0.15 < prior[mask]) > 0.08
        ):
            weight[a:b] = 0
    # Carry a smooth derivative through handoffs to the unmodified line.
    off = disp * weight
    eased = s.gaussian((normal * off[:, None]), 1.7)
    move = abs(off) > 0.5
    r = Finding(e.key, "KEEP", "Weak, ambiguous or already centred", observed=[])
    r.supported = float(conf.sum() * step)
    r.checks = []
    mixed = (
        normal * off[:, None]
        + (eased - normal * off[:, None]) * s.ramp(weight, 0, 0.5)[:, None]
    )
    g, peak = (
        build(e, xy, arc, z, mixed, limit, pins, step, weight)
        if move.any()
        else (None, 0.0)
    )
    if g is not None:
        # Project the final, smoothed line back onto each measured cross-section.
        # A shift which has left the reliable road band cannot be accepted.
        moved_samples = np.flatnonzero(move)
        hit = s.Segments([s.pts(g)]).project(pos[moved_samples])[1]
        actual = np.sum((hit - pos[moved_samples]) * normal[moved_samples], axis=1)
        residual = abs(sh[moved_samples] - actual)
        credible = conf[moved_samples] & (weight[moved_samples] > 0.85)
        out = credible & (
            residual > np.maximum(1.0, width[moved_samples, j[moved_samples]] - 0.6)
        )
        scans = np.array(
            [np.interp(y, shifts, scores[i]) for y, i in zip(actual, moved_samples)]
        )
        r.moved = float(step * move.sum())
        r.peak = peak
        r.before = float(prior[move].mean())
        r.after = float(scans.mean())
        r.focus = QgsPointXY(*pos[np.argmax(abs(off))])
        if (
            out.any()
            or credible.sum() < 3
            or r.after - r.before < 0.1
            or r.after < 0.33
        ):
            r.status = "REVIEW"
            r.why = "Outside paired margins or insufficient final support"
        elif en.changes_crossings(net, e, g):
            r.status = "REVIEW"
            r.why = "Intersection would change"
        else:
            r.geom = g
            r.status = "ADJUST"
            r.why = "Matched road margins and continuous RGB path"
    elif move.any():
        r.status = "REVIEW"
        r.why = "Shape guard"
    for i in np.flatnonzero(conf):
        r.observed.append(
            (
                QgsPointXY(*(pos[i] + normal[i] * sh[i])),
                round(float(best[i]), 4),
                round(float(sh[i]), 2),
                bool(move[i]),
            )
        )
    # Include the beginning, middle and end, even for held and uncovered spans.
    for i in idx:
        state = (
            "NO_COVER"
            if not valid[i]
            else "PIN"
            if unsafe[i]
            else "RIVAL"
            if competitor[i]
            else "WEAK"
            if not conf[i]
            else "CENTRE"
        )
        if move[i] and r.geom is not None:
            state = "SUPPORTED" if weight[i] > 0.85 and conf[i] else "TRANSITION"
        r.checks.append(
            (
                float(z[i]),
                float(pos[i, 0]),
                float(pos[i, 1]),
                state,
                round(float(best[i]), 3),
                float(sh[i]),
                float(width[i, j[i]]),
            )
        )
    return r


def preview(c, e, shared, cap):
    """Symmetric, bounded compromise between two noisy polylines. Explicit review only."""
    vertices = s.pts(e.g)
    xy = np.array(vertices)
    arc = s.chainage(xy)
    if np.min(np.diff(arc)) < 1e-6:
        return None, 0, "REPEATED_VERTEX"
    pins = np.array(
        [i in (0, len(xy) - 1) or p in shared for i, p in enumerate(vertices)]
    )
    z = np.linspace(0, arc[-1], 1 + int(np.ceil(arc[-1] / 1.5)))
    step = z[1]
    pos = s.interp(xy, arc, z)
    tang = s.unit(s.interp(xy, arc, z + 5) - s.interp(xy, arc, z - 5))
    t, q = c.idx.project(pos)
    ht = s.unit(s.interp(c.xy, c.d, t + 5) - s.interp(c.xy, c.d, t - 5)) * np.sign(
        t[-1] - t[0]
    )
    dx = q - pos
    dist = np.linalg.norm(dx, axis=1)
    agree = (ht * tang).sum(axis=1)
    ok = (agree > 0.63) & (dist < 15) & (t > 3) & (t < c.d[-1] - 3)
    raw = np.zeros(len(z))
    for a, b in s.runs(ok):
        if b - a < 6:
            continue
        raw[a:b] = s.ramp(agree[a:b], 0.63, 0.89) * s.ramp(dist[a:b], 0.12, 0.8)
    local = s.gaussian(np.column_stack((dx * raw[:, None], raw)), 4.0 / step)
    strength = s.ramp(local[:, 2], 0.17, 0.76) * s.ramp(
        s.separation(z, arc[pins]), 2, 16
    )
    strength *= s.ramp(agree, 0.35, 0.76) * s.ramp(16 - dist, 0, 3)
    # Half displacement, robustly shrink very large and inconsistent residuals.
    move = 0.46 * local[:, :2] / np.maximum(0.1, local[:, 2, None])
    move *= np.minimum(1, cap / np.maximum(np.linalg.norm(move, axis=1), 1e-9))[:, None]
    move = s.gaussian(move * strength[:, None], 2.9 / step)
    move *= s.ramp(s.separation(z, arc[pins]), 2, 9)[:, None]
    # A hard cut at one bad segment is itself a source of spikes. Decrease
    # influence continuously at uncertain observations and at actual shared nodes.
    cover = s.gaussian(ok[:, None].astype(float), 3.5 / step).ravel()
    qual = s.ramp(cover, 0.12, 0.80)
    move = s.gaussian(move * qual[:, None], 3.6 / step)
    anchors = s.ramp(s.separation(z, arc[pins]), 2, 13)
    move *= anchors[:, None]
    w = s.ramp(cover, 0.02, 0.48) * anchors
    # Fair the path itself, not just displacement vectors: remove angular vertices
    # using a short, bounded moving window. Do not translate along the tangent.
    desired = pos + move
    bend = s.gaussian(desired, 4.2 / step) - desired
    bend *= np.minimum(1, 1.18 / np.maximum(1e-8, np.linalg.norm(bend, axis=1)))[
        :, None
    ]
    move += bend * w[:, None]
    move *= w[:, None]
    # A tiny initial residual leaves little room to fair a corner. Dampen
    # any proposed motion that worsens agreement with the reference.
    err = c.idx.distance(pos + move)
    trust = s.ramp(dist - err, -0.08, 0.42)
    trust = s.gaussian(trust[:, None], 1.25).ravel()
    move *= trust[:, None]
    w *= trust
    # Limit successive motion, including at the ends of a guide interval.
    for _ in range(6):
        dv = np.linalg.norm(np.diff(move, axis=0), axis=1)
        high = np.r_[dv > 0.31 * step, False] | np.r_[False, dv > 0.31 * step]
        if not high.any():
            break
        move[high] = s.gaussian(move, 2.0)[high] * w[high, None]
    g, peak = build(e, xy, arc, z, move, cap, pins, step, w)
    if g is None:
        for factor in (0.8, 0.55, 0.35):
            g, peak = build(e, xy, arc, z, move * factor, cap, pins, step, w * factor)
            if g is not None:
                break
    if g is None:
        return None, 0, "SHAPE_HOLD"
    return g, peak, "CANDIDATE"
