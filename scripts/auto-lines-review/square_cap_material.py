"""Recover a missing square C2 from photographed crown, wall and hem contacts."""

import cv2
import numpy as np


def tangent(lab, tip, direction, normal, span):
    distances = np.linspace(0.055 * span, 0.18 * span, 35)
    offsets = np.arange(-round(0.06 * span), round(0.06 * span) + 1)
    points = (
        tip + distances[:, None, None] * direction + offsets[None, :, None] * normal
    )

    def bank(delta):
        coords = (points + delta * normal).astype("f")
        return cv2.remap(lab, coords[:, :, 0], coords[:, :, 1], cv2.INTER_LINEAR)

    if not np.all((points >= 3) & (points < np.array(lab.shape[1::-1]) - 3)):
        return None
    contrasts = np.linalg.norm(bank(2) - bank(-2), axis=2)
    best = (contrasts - 0.45 * abs(offsets)).argmax(1)
    samples = points[np.arange(len(best)), best]
    vx, vy, x, y = cv2.fitLine(
        samples.astype("f"), cv2.DIST_HUBER, 0, 0.01, 0.01
    ).ravel()
    return np.array([x, y]), np.array([vx, vy])


def silhouette(lab, arm, sign, top, foot):
    mask = np.zeros(lab.shape[:2], np.uint8)
    cv2.fillPoly(mask, [arm.astype("int32")], 1)
    span = np.linalg.norm(foot - top)
    radius = round(0.09 * span)
    ys = np.arange(
        max(round(top[1] - 0.07 * span), np.min(arm[:, 1]).astype(int)),
        min(round(foot[1] + 0.06 * span), np.max(arm[:, 1]).astype(int)) + 1,
    )
    offsets = np.arange(-radius, radius + 1)
    if not len(ys) or ys.min() < 0 or ys.max() >= len(mask):
        return []
    bounds = [np.flatnonzero(mask[y]) for y in ys]
    if any(not len(row) for row in bounds):
        return []
    base = np.array([row[0 if sign == 1 else -1] for row in bounds])
    xx = base[:, None] + sign * offsets
    if xx.min() - radius - 8 < 0 or xx.max() + radius + 8 >= lab.shape[1]:
        return []

    def pixel(shift):
        return lab[ys[:, None], np.clip(xx + sign * shift, 0, lab.shape[1] - 1)]

    ext = np.median([pixel(-radius - i)[:, radius] for i in range(2, 9)], axis=0)

    def distance(a, b):
        return np.linalg.norm(a - b, axis=-1)

    owner = np.median([pixel(radius + i)[:, radius] for i in range(2, 9)], axis=0)
    cost = (
        0.43 * abs(offsets)
        - np.minimum(28, distance(pixel(2), pixel(-2)))
        + 0.45 * np.minimum(35, distance(pixel(-3), ext[:, None]))
        + 0.9 * np.minimum(35, distance(pixel(5), owner[:, None]))
    )
    # Smooth the x-coordinate of the path, including the mask slope at each row.
    idx = np.arange(len(offsets))
    state = cost[0]
    parents = []
    for i in range(1, len(ys)):
        prev = np.clip(
            idx[None, :] + sign * (base[i] - base[i - 1]) + np.arange(-1, 2)[:, None],
            0,
            len(idx) - 1,
        )
        delta = abs(xx[i][None, :] - xx[i - 1][prev])
        c = state[prev] + 2.5 * delta
        parent = prev[c.argmin(0), idx]
        parents.append(parent)
        state = cost[i] + c.min(0)
    path = [int(state.argmin())]
    for parent in reversed(parents):
        path.append(parent[path[-1]])
    cols = xx[np.arange(len(ys)), path[::-1]]
    xy = np.c_[cols, ys]
    # A round-over offers several nearby turn pixels. Select the observed point
    # closest to the tangent intersection rather than drawing to empty space.
    first = np.argmin(distance(xy, top))
    last = np.argmin(distance(xy, foot))
    return xy[first : last + 1]


def verify(lab, route, sign, crown):
    path = np.asarray(route)
    if crown:
        path = path[::-1]
    x0, y0 = path[-1]
    h = abs(int(path[0, 1] - path[-1, 1]))
    direction = 1 if crown else -1  # into the fabric
    width = max(12, round(0.15 * h))
    radius = max(6, round(0.055 * h))
    ds = np.arange(width + 1)
    offsets = np.arange(-radius, radius + 1)
    row = y0 + offsets
    col = x0 + sign * ds
    if (
        row.min() < 4
        or row.max() + 4 >= lab.shape[0]
        or col.min() < 0
        or col.max() >= lab.shape[1]
    ):
        return {"supported": False}

    def bank(amount):
        return lab[(row + direction * amount)[None, :], col[:, None]]

    inner = bank(3)
    gradient = np.linalg.norm(bank(1) - bank(-1), axis=2)
    # The edge must leave the candidate face. A bright rug edge just beneath
    # the hem produces the opposite signed change relative to the textile.
    owner = np.median(bank(0)[:, (row - y0) * direction >= radius * 0.55], axis=1)

    def owner_dist(offset):
        return np.linalg.norm(bank(offset) - owner[:, None, :], axis=2)

    leaving = owner_dist(-1) - owner_dist(1)
    score = (
        np.minimum(gradient, 25) * 0.25
        + np.clip(leaving, -30, 30)
        - 0.55 * owner_dist(1)
        - 0.10 * abs(offsets)
    )
    prev = np.clip(
        np.arange(len(row))[None, :] + np.arange(-1, 2)[:, None], 0, len(row) - 1
    )
    state = score[-1]
    parents = []
    for s in score[-2::-1]:
        options = state[prev] - 1.8 * abs(np.arange(-1, 2))[:, None]
        best = options.argmax(0)
        parents.append(prev[best, np.arange(len(row))])
        state = s + options.max(0)
    k = state.argmax()
    track = [k]
    for parent in reversed(parents):
        k = parent[k]
        track.append(k)
    track = np.array(track)
    # Inspect the actual bend; intersection of extended tangents can lie outside.
    hemi = np.c_[col, row[track]]
    patch = ds <= max(3, round(0.035 * h))
    tail = path[-min(len(path), radius * 2) :]
    dist = np.linalg.norm(tail[:, None] - hemi[None, patch], axis=-1)
    a, b = np.unravel_index(dist.argmin(), dist.shape)
    values = gradient[ds, track]
    fabric = inner[ds, track]
    # A contrasting thin flap or second face leaves an abrupt colour transition
    # between the exterior and the rest of the transverse fabric bank.
    fabric_delta = float(
        np.linalg.norm(np.median(fabric[2:6], 0) - np.median(fabric[width // 2 :], 0))
    )
    support = float(np.median(values[2:]))
    # Estimate the seam independently on interior columns only. Search each
    # column without the corner prior or dynamic-programming trace.
    interior = ds >= max(5, round(0.06 * h))
    independent = gradient[interior].argmax(axis=1)
    strengths = gradient[interior, independent]
    projected = None
    if np.median(strengths) >= 4:
        samples = np.column_stack([col[interior], row[independent]]).astype("f")
        vx, vy, ax, ay = cv2.fitLine(samples, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        if abs(vx) > 0.85:
            residual = np.abs(samples[:, 1] - ay - (samples[:, 0] - ax) * vy / vx)
            if np.quantile(residual, 0.75) <= max(1.5, 0.012 * h):
                projected = float(abs(ay + (hemi[b, 0] - ax) * vy / vx - hemi[b, 1]))
    return dict(
        projectionError=projected,
        contact=hemi[b].tolist(),
        gap=float(dist[a, b]),
        medianGradient=support,
        nearGradient=float(np.median(values[:6])),
        bankDelta=fabric_delta,
        supported=bool(
            projected is not None
            and projected <= max(2.5, 0.02 * h)
            and support >= 4
            and np.median(values[:6]) >= 3
            and dist[a, b] <= 3
            and fabric_delta <= 11
        ),
    )


def material_margin(lab, path, sign):
    x, y = path.T
    height = y[-1] - y[0]
    if height < 25:
        return None

    def strip(lo, hi, side):
        offsets = np.arange(max(1, round(lo * height)), max(1, round(hi * height)) + 1)
        cols = x[:, None] + side * offsets
        if cols.min() < 0 or cols.max() >= lab.shape[1]:
            return None
        return np.median(lab[y[:, None], cols], axis=1)

    inside = strip(0.017, 0.035, sign)
    outside = strip(0.017, 0.035, -sign)
    fabric = strip(0.07, 0.11, sign)
    if any(a is None for a in (inside, outside, fabric)):
        return None
    difference = np.linalg.norm(outside - fabric, axis=1) - np.linalg.norm(
        inside - fabric, axis=1
    )
    stage = (y - y[0]) / height
    bins = [
        difference[(stage >= lo) & (stage < lo + 0.15)]
        for lo in np.linspace(0.05, 0.8, 6)
    ]
    if any(not len(b) for b in bins):
        return None
    return min(float(np.median(b)) for b in bins)


def recover(rgb, arm, side, evidence):
    if min(evidence["hem"], evidence["wall"]) < 3:
        return None
    sign = 1 if side == "left" else -1
    height = evidence["capHeight"]
    top, foot = np.asarray(evidence["top"]), np.asarray(evidence["foot"])
    if height < 25:
        return None
    smooth = cv2.cvtColor(
        cv2.GaussianBlur(rgb, (3, 3), 0.8).astype("f") / 255, cv2.COLOR_RGB2LAB
    )
    inward = np.array([sign, 0.0])
    wall = tangent(smooth, top, (foot - top) / height, inward, height)
    crown = tangent(smooth, top, inward, np.array([0.0, 1]), height)
    if wall is None or crown is None:
        return None
    a, u = wall
    b, v = crown
    mat = np.column_stack([u, -v])
    if abs(np.linalg.det(mat)) < 0.5:
        return None
    cross = a + u * np.linalg.solve(mat, b - a)[0]
    if np.linalg.norm(cross - evidence["secondTop"]) > max(2.5, 0.015 * height):
        return None
    xy = silhouette(smooth, arm, sign, cross, foot)
    if len(xy) < 0.7 * height:
        return None
    lab = cv2.cvtColor(rgb.astype("f") / 255, cv2.COLOR_RGB2LAB)
    ends = [verify(lab, xy, sign, crown) for crown in (True, False)]
    if not all(end["supported"] for end in ends):
        return None
    top, foot = [end["contact"] for end in ends]
    route = np.vstack([top, xy[(xy[:, 1] > top[1]) & (xy[:, 1] < foot[1])], foot])
    margin = material_margin(lab, route, sign)
    if margin is None or margin < 5:
        return None
    return route, dict(
        method="square-cap-material-70", minimumMaterialMargin=margin, contacts=ends
    )
