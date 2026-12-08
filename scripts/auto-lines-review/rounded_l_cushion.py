"""Recover printed CC-RL tapes from the individual photographed cushion perimeter.

Corners follow the cushion clockwise or counterclockwise from the single recess:
recess, shoulder, wide wing tip, opposite wide tip, opposite narrow tip, narrow
tip on the recessed side. Both adjacent tape segments use the same registered
junction. C is an inferred broad-face slice; D requires separate boxing evidence.
"""

from itertools import combinations

import cv2
import numpy as np

from box_front_edge import registered_box_owner
from cap_visibility import covered_cap_edge
from l_chaise import _iou


def _unit(v):
    return v / max(np.linalg.norm(v), 1e-9)


def _sample_arc(p, v, w, n=121):
    i, j = [np.argmin(np.linalg.norm(p - a, axis=1)) for a in [v, w]]
    forward, back = (j - i) % len(p), (i - j) % len(p)
    off = np.arange(forward + 1) if forward < back else -np.arange(back + 1)
    pts = p[(i + off) % len(p)]
    ds = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    return np.column_stack([np.interp(np.linspace(0, ds[-1], n), ds, x) for x in pts.T])


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _six_corners(poly):
    perimeter = cv2.arcLength(poly, True)
    for frac in np.linspace(0.008, 0.036, 34):
        q = cv2.approxPolyDP(poly, frac * perimeter, True)[:, 0].astype(float)
        if len(q) != 6:
            continue
        ed = np.roll(q, -1, axis=0) - q
        turn = _cross(np.roll(ed, 1, axis=0), ed)
        inside = np.flatnonzero(turn * np.median(turn) < 0)
        if len(inside) != 1:
            continue
        v = np.roll(q, -inside[0], axis=0)
        if np.linalg.norm(v[1] - v[0]) > np.linalg.norm(v[-1] - v[0]):
            v = v[[0, 5, 4, 3, 2, 1]]
        lengths = np.linalg.norm(np.roll(v, -1, axis=0) - v, axis=1)
        width = lengths[2]
        if not (
            0.055 < lengths[0] / width < 0.43
            and 0.09 < lengths[1] / lengths[3] < 0.72
            and 0.44 < lengths[4] / width < 0.93
        ):
            continue
        return v


def _robust_line(p):
    use = p.copy()
    for i in range(3):
        orient = _unit(np.linalg.svd(use - use.mean(0), full_matrices=False)[2][0])
        if orient @ (p[-1] - p[0]) < 0:
            orient = -orient
        m = np.median(use, axis=0)
        r = abs(_cross(p - m, orient))
        keep = r < max(1.5, np.quantile(r, 0.75))
        if keep.sum() < 4:
            break
        use = p[keep]
    return m, orient


def _shoulder_geometry(poly, v):
    # Independent tangent lines before and after the return. Both fits exclude the rounded elbow.
    path = _sample_arc(poly, v[5], v[1], 201)
    width = np.linalg.norm(v[2] - v[3])
    L = np.sum(np.linalg.norm(np.diff(path, axis=0), axis=1))
    D = np.linalg.norm(v[1] - v[0])
    ns = max(8, round(0.45 * D / L * len(path)))
    long = path[13:85]
    short = path[-ns - 2 : -2]
    a, u = _robust_line(long)
    b, w = _robust_line(short)
    sh = _cross(u, w)
    if abs(sh) < 0.55:
        return
    point = a + u * (_cross(b - a, w) / sh)
    dists = np.linalg.norm(path - point, axis=1)
    imin = dists.argmin()
    d1 = abs(_cross(path - a, u))
    d2 = abs(_cross(path - b, w))
    dist = np.minimum(d1, d2)
    cum = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    active = (dist > 0.007 * width) & (abs(cum - cum[imin]) < 0.18 * L)
    return dict(
        relief=dists[imin] / width, breadth=active.sum() / len(path) * L / width, returnAt=imin, len=width
    )


def _sample_grid(im, grid):
    return cv2.remap(
        im,
        np.float32(grid[:, :, 0]),
        np.float32(grid[:, :, 1]),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _cloth_difference(a, b):
    return np.sqrt(((a[..., 0] - b[..., 0]) * 0.65) ** 2 + ((a[..., 1:] - b[..., 1:]) ** 2).sum(-1))


def _best_band(score, move, price):
    """Find a continuous best-scoring offset around a closed boundary.

    Run two laps so the second lap inherits a boundary condition from the first.
    """
    limit = score.shape[1]
    best = score[0].copy()
    parents = []
    cols = np.arange(limit)
    n = len(score)
    for i in range(1, 2 * n + 1):
        pad = np.pad(best, move, constant_values=-1e7)
        s = np.stack([pad[j : j + limit] - price * abs(j - move) for j in range(2 * move + 1)])
        ids = s.argmax(0)
        best = score[i % n] + s[ids, cols]
        parents.append(ids - move)
    out = [best.argmax()]
    for arr in reversed(parents):
        out.append(np.clip(out[-1] + arr[out[-1]], 0, limit - 1))
    ids = np.array(out[::-1])
    return ids[n : 2 * n]


def _rounded_l_geometry(v, s, p):
    opposite = _sample_arc(p, v[3], v[4])
    width = s["len"]
    deviation = np.quantile(abs(_cross(opposite[20:-15] - v[3], _unit(v[4] - v[3]))), 0.95) / width
    return (
        s["relief"] > 0.018
        and s["breadth"] > 0.065
        and deviation < 0.045
        and 0.53 < s["returnAt"] / 201 < 0.90
    )


def _resample(poly, n):
    dist = np.r_[0, np.cumsum(np.linalg.norm(np.diff(poly, axis=0), axis=1))]
    return np.stack([np.interp(np.linspace(0, dist[-1], n), dist, x) for x in poly.T], axis=1)


def _smooth_loop(p, sigma):
    n = min(len(p) // 2, int(4 * sigma) + 2)
    p = np.concatenate([p[-n:], p, p[:n]])
    return cv2.GaussianBlur(p[:, None, :], (1, 0), sigmaY=sigma, sigmaX=0)[n:-n, 0]


def _register_outline(im, poly, width):
    pp = np.vstack([poly, poly[0]])
    perimeter = np.linalg.norm(np.diff(pp, axis=0), axis=1).sum()
    spacing = max(1.5, 0.0038 * width)
    base = _resample(pp, round(perimeter / spacing) + 1)[:-1]
    base = _smooth_loop(base, max(1, 0.012 * width / spacing))
    tangent = np.roll(base, -1, axis=0) - np.roll(base, 1, axis=0)
    tangent /= np.maximum(1e-6, np.linalg.norm(tangent, axis=1, keepdims=True))
    inward = np.stack([-tangent[:, 1], tangent[:, 0]], axis=-1)
    if cv2.contourArea(poly, oriented=True) < 0:
        inward = -inward
    offsets = np.arange(-round(0.077 * width), round(0.06 * width) + 1)
    xy = base[:, None, :] + offsets[None, :, None] * inward[:, None, :]
    n = inward[:, None, :]
    lab = cv2.cvtColor(im, cv2.COLOR_RGB2LAB).astype(np.float32)
    smooth = cv2.GaussianBlur(lab, (0, 0), 1.1)
    gap = max(2, 0.005 * width)
    c = _sample_grid(smooth, xy)
    up = _sample_grid(smooth, xy + gap * n)
    down = _sample_grid(smooth, xy - gap * n)
    up2 = _sample_grid(smooth, xy + 2 * gap * n)
    down2 = _sample_grid(smooth, xy - 2 * gap * n)
    inside = _sample_grid(
        smooth, base[:, None, :] + (np.array([0.044, 0.057, 0.069]) * width)[None, :, None] * n
    )
    outside = _sample_grid(
        smooth, base[:, None, :] - (np.array([0.047, 0.062, 0.076]) * width)[None, :, None] * n
    )
    refin = np.median(inside, axis=1)[:, None, :]
    refout = np.median(outside, axis=1)[:, None, :]
    # Align a local cloth/background change, or a shared photographic crease when both materials look alike.
    signed = (
        _cloth_difference(up2, refout)
        - _cloth_difference(up2, refin)
        + _cloth_difference(down2, refin)
        - _cloth_difference(down2, refout)
    )
    edge = _cloth_difference(up, down)
    ridge = np.minimum(up[:, :, 0] - c[:, :, 0], down[:, :, 0] - c[:, :, 0])
    raw = (
        np.minimum(28, edge)
        + np.clip(0.5 * ridge, -3, 12)
        + 0.24 * np.clip(signed, -40, 40)
        - 0.095 * abs(offsets)
    )
    raw = cv2.GaussianBlur(raw, (1, 5), 1.15)
    ids = _best_band(raw, 3, 1.05)
    rows = np.arange(len(base))
    p = xy[rows, ids]
    return p, spacing


def _candidate_corners(poly):
    """Find six structural corners even when a rounded shoulder adds extra vertices."""
    span = min(np.ptp(poly, axis=0))
    perimeter = cv2.arcLength(poly, True)
    h = cv2.convexHull(poly, returnPoints=False)
    try:
        defs = cv2.convexityDefects(poly, h)
    except cv2.error:
        return []
    if defs is None or max(defs[:, 0, 3]) / 256 < 0.05 * span:
        return []
    raw = cv2.approxPolyDP(poly, 0.010 * perimeter, True)[:, 0].astype(float)
    if len(raw) < 6 or len(raw) > 13:
        return []
    allv = []
    view = _resample(np.vstack([poly, poly[0]]), 91)
    for ix in combinations(range(len(raw)), 6):
        q = raw[list(ix)]
        s = np.roll(q, -1, axis=0) - q
        turn = _cross(np.roll(s, 1, axis=0), s)
        jj = np.flatnonzero(turn * np.median(turn) < 0)
        if len(jj) != 1:
            continue
        v = np.roll(q, -jj[0], axis=0)
        if np.linalg.norm(v[1] - v[0]) > np.linalg.norm(v[-1] - v[0]):
            v = v[[0, 5, 4, 3, 2, 1]]
        dist = np.linalg.norm(np.roll(v, -1, axis=0) - v, axis=1)
        width = dist[2]
        if not (
            0.065 < dist[0] / width < 0.40
            and 0.095 < dist[1] / dist[3] < 0.72
            and 0.42 < dist[4] / width < 0.93
        ):
            continue
        if (
            abs(_unit(v[2] - v[3]) @ _unit(v[4] - v[5])) < 0.83
            or abs(_unit(v[3] - v[4]) @ _unit(v[5] - v[0])) < 0.82
            or abs(_unit(v[3] - v[2]) @ _unit(v[1] - v[2])) > 0.74
        ):
            continue
        d2 = np.sum(s**2, axis=1)
        t = np.clip(np.einsum("ijk,jk->ij", view[:, None, :] - q, s) / d2, 0, 1)
        err = np.linalg.norm(q + s * t[:, :, None] - view[:, None, :], axis=2).min(1)
        deg = np.average(err) / width + 0.4 * np.quantile(err, 0.95) / width
        if np.quantile(err, 0.98) > 0.080 * width:
            continue
        allv.append((deg, v))
    return sorted(allv, key=lambda it: it[0])[:12]


def _corner_fit(p, v, idx, width, step):
    ids = [np.argmin(np.linalg.norm(p - pt, axis=1)) for pt in v]
    i = ids[idx]
    left = ids[(idx - 1) % 6]
    right = ids[(idx + 1) % 6]
    N = len(p)
    fwd, bwd = min((left - i) % N, (right - i) % N), min((i - left) % N, (i - right) % N)
    # Derive the line fits from the straight sections belonging to each adjacent edge. The E edge is short.
    pts = []
    for sign, L in [(-1, bwd), (1, fwd)]:
        far = max(8, min(round(0.19 * width / step), round(L * 0.69)))
        near = max(4, min(round(0.080 * width / step), round(far * 0.37)))
        pp = p[(i + sign * np.arange(near, far + 1)) % N]
        a, di = _robust_line(pp)
        pts.append((a, di))
    (a, di), (b, do) = pts
    den = _cross(di, do)
    if abs(den) < 0.30:
        return
    ideal = a + di * _cross(b - a, do) / den
    if np.linalg.norm(ideal - v[idx]) > 0.13 * width:
        return
    ix = (
        i
        + np.arange(
            -min(round(0.15 * width / step), max(5, int(0.55 * bwd))),
            min(round(0.15 * width / step), max(5, int(0.55 * fwd))) + 1,
        )
    ) % N
    j = ix[np.argmin(np.linalg.norm(p[ix] - ideal, axis=1))]
    return j, ideal, np.linalg.norm(p[j] - ideal)


def _between(n, i, j):
    f = (j - i) % n
    b = (i - j) % n
    return (i + (np.arange(f + 1) if f < b else -np.arange(b + 1))) % n


def _piping_loop(im, p, indices, width, spacing):
    n = len(p)
    seed = _smooth_loop(p, max(1, 0.012 * width / spacing))
    tan = np.roll(seed, -1, axis=0) - np.roll(seed, 1, axis=0)
    tan /= np.maximum(1e-6, np.linalg.norm(tan, axis=1, keepdims=True))
    inward = np.column_stack([-tan[:, 1], tan[:, 0]])
    if cv2.contourArea(np.float32(p), oriented=True) < 0:
        inward = -inward
    roles = {"A": (3, 2), "B": (4, 5), "E": (2, 1), "F": (1, 5), "outer": (3, 4)}
    rail_indices = {k: _between(n, indices[a], indices[b]) for k, (a, b) in roles.items()}
    lab = cv2.cvtColor(im, cv2.COLOR_RGB2LAB).astype(np.float32)
    smooth = cv2.GaussianBlur(lab, (0, 0), max(0.75, 0.0016 * width))
    offset = np.arange(-max(4, round(0.010 * width)), round(0.042 * width) + 1)
    grid = seed[:, None, :] + offset[None, :, None] * inward[:, None, :]
    normal = inward[:, None, :]
    gap = max(1.55, 0.0048 * width)
    mid = _sample_grid(smooth, grid)
    inside = _sample_grid(smooth, grid + gap * normal)
    outside = _sample_grid(smooth, grid - gap * normal)
    far_inside = _sample_grid(smooth, grid + 2 * gap * normal)
    far_outside = _sample_grid(smooth, grid - 2 * gap * normal)
    edge = _cloth_difference(inside, outside)
    dark = np.minimum(inside[:, :, 0] - mid[:, :, 0], outside[:, :, 0] - mid[:, :, 0])
    bright = np.minimum(mid[:, :, 0] - inside[:, :, 0], mid[:, :, 0] - outside[:, :, 0])
    dark2 = np.minimum(far_inside[:, :, 0] - mid[:, :, 0], far_outside[:, :, 0] - mid[:, :, 0])
    bright2 = np.minimum(mid[:, :, 0] - far_inside[:, :, 0], mid[:, :, 0] - far_outside[:, :, 0])
    score = np.full((n, len(offset)), -20.0)
    evidence = np.zeros_like(score)
    for k, stations in rail_indices.items():
        if k == "A":
            ridge = np.maximum(bright, 0.72 * bright2)
            signal = ridge + 0.10 * edge
            limit = 0.035
            preferred = 0.015
            rate = 0.16
        elif k == "B":
            signal = np.maximum(dark, 0.7 * dark2) + 0.18 * edge
            limit = 0.018
            preferred = 0
            rate = 0.2
        else:
            signal = 0.62 * np.minimum(edge, 34) + np.clip(bright, -5, 14) * 0.60
            limit = 0.008
            preferred = 0.002
            rate = 0.75
        strength = cv2.GaussianBlur(signal, (1, 5), 1.15)
        evidence[stations] = strength[stations]
        score[stations] = np.where(
            (offset < limit * width) & (offset >= -0.007 * width),
            np.clip(strength[stations], -5, 22) - rate * abs(offset - preferred * width),
            -35,
        )
    ids = _best_band(score, 2, 1.4)
    rows = np.arange(n)
    q = grid[rows, ids]
    return q, evidence[rows, ids]


def _corner_station(p, i, v, width, spacing):
    # Find the center of the sustained angular change, using local tangents on both sides.
    # Bound tangent measurement on the short wing side by the nearest neighbouring junction.
    N = len(p)
    cn = _corner_fit(p, v, i, width, spacing)
    if cn is None:
        return
    j = cn[0]
    ang = 0.016 * width
    smooth = _smooth_loop(p, max(1, 0.009 * width / spacing))
    t = np.roll(smooth, -max(2, round(ang / spacing)), axis=0) - np.roll(
        smooth, max(2, round(ang / spacing)), axis=0
    )
    t /= np.maximum(1e-6, np.linalg.norm(t, axis=1, keepdims=True))
    hw = round(0.019 * width / spacing)
    bend = np.abs(_cross(np.roll(t, hw, axis=0), np.roll(t, -hw, axis=0)))
    ix = (j + np.arange(-round(0.060 * width / spacing), round(0.060 * width / spacing) + 1)) % N
    # A strong curvature maximum localises an outer turn independently of the bounding-box corner.
    hit = bend[ix] - 0.15 * np.linalg.norm(smooth[ix] - smooth[j], axis=1) / (0.06 * width)
    ix0 = ix[hit.argmax()]
    return ix0, smooth[ix0]


def _perimeter(im, poly, v, info):
    width = info["len"]
    p, spacing = _register_outline(im, poly, width)
    corn = {k: _corner_fit(p, v, k, width, spacing) for k in range(1, 6)}
    if not all(corn.values()):
        return
    q, response = _piping_loop(im, p, {k: c[0] for k, c in corn.items()}, width, spacing)
    nodes = {i: _corner_station(q, i, v, width, spacing) for i in range(1, 6)}
    nodes = {k: n for k, n in nodes.items() if n is not None}
    routes = {}
    support = {}
    for k, a, b in [("A", 3, 2), ("B", 4, 5), ("E", 2, 1), ("F", 1, 5)]:
        if a not in nodes or b not in nodes:
            continue
        indices = _between(len(p), nodes[a][0], nodes[b][0])
        ru = q[indices]
        routes[k] = ru
        support[k] = np.array([np.median(f) for f in np.array_split(response[indices], min(8, len(ru)))])
    return routes, support, dict(rough=p, top=q, nodes=nodes, spacing=spacing)


def _visible_corners(im, record, width):
    q = record["top"]
    rough = record["rough"]
    spacing = record["spacing"]
    out = {}
    for i, (j, p) in record["nodes"].items():
        # A locally convex sewn outer corner needs both incident edges and a visible
        # supporting wall. A foreign object can redirect one branch away from the other.
        h = max(6, round(0.12 * width / spacing))
        idx = (j + np.arange(-h, h + 1)) % len(q)
        curve = q[idx]
        v = p
        j2 = np.argmin(np.linalg.norm(rough - v, axis=1))
        sec = rough[(j2 + np.arange(-h, h + 1)) % len(q)]
        hull = cv2.convexHull(np.float32(sec))
        recess = np.quantile([cv2.pointPolygonTest(hull, tuple(k), True) for k in sec], 0.95)
        blocked = covered_cap_edge(im, curve)
        out[i] = bool(not blocked and recess <= 0.012 * width)
    return out


def _stripe_aligned_depth(im, c, paths, width):
    axis = _unit(c[1] - c[0])
    normal = np.array([-axis[1], axis[0]])
    length = np.linalg.norm(c[1] - c[0])
    gray = cv2.cvtColor(im, cv2.COLOR_RGB2GRAY)
    det = cv2.createLineSegmentDetector().detect(gray)[0]
    if det is None:
        return None
    seg = det[:, 0].reshape(-1, 2, 2)
    mid = seg.mean(1)
    along = (mid - c[0]) @ axis / length
    across = (mid - c[0]) @ normal
    v = seg[:, 1] - seg[:, 0]
    ext = np.linalg.norm(v, axis=1)
    v /= np.maximum(ext[:, None], 1e-6)
    v *= np.where(v @ axis < 0, -1, 1)[:, None]
    eligible = (
        (along > 0.08)
        & (along < 0.90)
        & (abs(across) < 0.16 * width)
        & (ext > 0.06 * length)
        & (v @ axis > 0.96)
    )
    if eligible.sum() < 4:
        return None
    offsets = across[eligible]
    dirs = v[eligible]
    weights = ext[eligible]
    slope = (dirs @ normal) / (dirs @ axis)
    if (
        np.ptp(offsets) < 0.08 * width
        or weights.sum() < length
        or np.quantile(slope, 0.80) - np.quantile(slope, 0.20) > 0.11
    ):
        return None
    slope = np.average(slope, weights=weights)
    target = c[0] + length * (axis + slope * normal)
    front = paths["A"]
    p = front[np.argmin(np.linalg.norm(front - target, axis=1))]
    if abs((p - c[1]) @ normal) > 0.075 * width:
        return None
    return np.stack([c[0], p])


def _body_midpoints(paths, p):
    rear = paths["B"]
    wide = paths["A"]
    stem = paths["F"][::-1]
    # Complete the *narrow body* rectangle using its long side. The projecting ear never contributes to the center.
    a, u = _robust_line(_resample(stem, 101)[8:51])
    b, direction = _robust_line(_resample(wide, 101)[33:68])
    den = _cross(u, direction)
    if abs(den) < 0.4:
        return
    virtual = a + u * _cross(b - a, direction) / den
    pos = np.argmin(np.linalg.norm(virtual - wide, axis=1))
    if not 0.40 < pos / (len(wide) - 1) < 0.95:
        return
    rect = np.float32([rear[0], rear[-1], wide[pos], wide[0]])
    # Projective midpoint of the narrow body, then snap the two crossings to the observed piping.
    H = cv2.getPerspectiveTransform(np.float32([[0, 0], [1, 0], [1, 1], [0, 1]]), rect)
    c = cv2.perspectiveTransform(np.float32([[[0.5, 0], [0.5, 1]]]), H)[0]
    out = np.stack(
        [
            _sample_arc[np.argmin(np.linalg.norm(_sample_arc - q, axis=1))]
            for _sample_arc, q in zip([rear, wide], c)
        ]
    )
    if min(cv2.pointPolygonTest(np.float32(p), tuple(q), True) for q in np.linspace(*out, 30)[2:-2]) < 1:
        return
    return out


def _tape_routes(rgb, contour, corners, geometry):
    width = geometry["len"]
    candidate = _perimeter(rgb, contour, corners, geometry)
    if candidate is None:
        return {}
    raw, strengths, evidence = candidate
    visible = _visible_corners(rgb, evidence, width)
    size = np.array(rgb.shape[1::-1])
    terminals = {"A": (3, 2), "B": (4, 5), "E": (2, 1), "F": (1, 5)}
    output = {}
    for label, points in raw.items():
        start, end = terminals[label]
        if not visible[start] or not visible[end]:
            continue
        border = np.min(np.minimum(points, size - 1 - points))
        if min(strengths[label]) >= 6 and border >= 0.012 * width and not covered_cap_edge(rgb, points):
            output[label] = points
    # C only needs local evidence where the slice touches the broad face. A
    # hidden corner on B need not hide that center crossing on the same rail.
    if (
        {"A", "F"} <= output.keys()
        and "B" in raw
        and len(strengths["B"]) > 4
        and min(strengths["B"][2:-2]) >= 6
    ):
        projected = _body_midpoints(raw, evidence["top"])
        if projected is not None:
            depth = _stripe_aligned_depth(rgb, projected, raw, width)
            if depth is not None and not covered_cap_edge(rgb, depth):
                half = max(5, round(0.068 * width / evidence["spacing"]))
                for edge, pt in zip(("B", "A"), depth):
                    curve = raw[edge]
                    idx = np.argmin(np.linalg.norm(curve - pt, axis=1))
                    local = curve[max(0, idx - half) : idx + half + 1]
                    if len(local) < 2 * half or covered_cap_edge(rgb, local):
                        break
                else:
                    output["C"] = depth
    return output


def rounded_l_paths(rgb, instance, detections):
    """Return normalized, unsuffixed paths, {} for verified geometry with no tape, or None for a different/unsupported owner."""
    if instance.get("svgCode") not in ("CC-L", "CC-RL") or instance.get("geom", {}).get("role") != "seat":
        return None
    bbox = np.asarray(instance.get("bbox", []), dtype=float)
    if bbox.shape != (4,) or not np.all(np.isfinite(bbox)) or np.any(bbox[2:] <= bbox[:2]):
        return None
    size = np.array(rgb.shape[1::-1])
    if max(size) > 1024:
        working_size = np.rint(size * 1024 / max(size)).astype(int)
        rgb = cv2.resize(rgb, tuple(working_size), interpolation=cv2.INTER_AREA)
        detections = [
            (role, conf, np.float32(np.asarray(poly) * working_size / size))
            for role, conf, poly in detections
        ]
        size = working_size
    box = bbox.reshape(2, 2) * size
    if min(box[1] - box[0]) < 48:
        return None
    owner = registered_box_owner(rgb, box, detections)
    if owner is None:
        return None
    poly = owner[0]
    if len(poly) < 12 or min(np.ptp(poly, axis=0)) < 45:
        return None
    first = _six_corners(poly)
    proposals = ([] if first is None else [first]) + [v for _, v in _candidate_corners(poly)]
    for corners in proposals:
        geometry = _shoulder_geometry(poly, corners)
        if geometry and _rounded_l_geometry(corners, geometry, poly):
            routes = _tape_routes(rgb, poly, corners, geometry)
            return {label: pts / size for label, pts in routes.items()}
    return None


_SOURCES = {
    "A": "Photographed piping across the wide end between the rounded face corners.",
    "B": "Photographed piping across the narrow end between its two corner turns.",
    "C": "Inferred depth slice near the center of the narrow body. Its direction follows the photographed fabric texture and its endpoints land on the front and rear piping.",
    "E": "Short outside edge of the projecting wing between the wide-end corner and the shared shoulder.",
    "F": "Photographed piping around the recessed shoulder and along the long side to the narrow end.",
}


def rounded_l_tapes(rgb, result, detections):
    """Return the review tuple only for positively identified rounded-L owners."""
    if result.get("view") != "cushion":
        return None
    instances = result.get("cushionInstances") or []
    selected = result.get("activeCushionIndex")
    explicit = isinstance(selected, int) or (isinstance(selected, str) and selected.isdigit())
    group_labels = not explicit and len(instances) > 1
    if explicit:
        instances = [v for v in instances if v.get("index") == int(selected)]
    size = np.array(rgb.shape[1::-1])
    lines, missing, boxes = [], [], []
    for member in sorted(instances, key=lambda v: v["index"]):
        if member.get("svgCode") not in ("CC-RL", "CC-L") or member.get("geom", {}).get("role") != "seat":
            continue
        bbox = np.asarray(member.get("bbox", []), dtype=float)
        if bbox.shape != (4,):
            continue
        box = bbox.reshape(2, 2)
        if any(_iou(box, other) > 0.75 for other in boxes):
            continue
        paths = rounded_l_paths(rgb, member, detections)
        if paths is None:
            continue
        boxes.append(box)
        index = member["index"]
        for base in "ABCDEF":
            label = f"{base}{index + 1}" if group_labels else base
            pts = paths.get(base)
            if pts is None:
                missing.append(label)
                continue
            compact = (
                cv2.approxPolyDP(np.float32(pts * size), max(0.45, 0.00065 * min(size)), False)[:, 0] / size
            )
            if len(compact) < 2:
                missing.append(label)
                continue
            a, b = compact[[0, -1]]
            lines.append(
                dict(
                    label=label,
                    baseLabel=base,
                    cushionIndex=index,
                    x1=float(a[0]),
                    y1=float(a[1]),
                    x2=float(b[0]),
                    y2=float(b[1]),
                    isCurve=len(compact) > 2,
                    curvePoints=compact.tolist(),
                    geometrySource=_SOURCES[base],
                )
            )
    if lines or (explicit and boxes):
        return "rounded-l", lines, missing
    return None
