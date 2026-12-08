"""Test whether a photographed object interrupts two independently visible crown flanks."""

import numpy as np
import cv2


def sample(im, x, y):
    x, y = np.broadcast_arrays(x, y)
    return cv2.remap(
        im,
        x.astype("f"),
        y.astype("f"),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )


def length(v):
    return np.linalg.norm(v, axis=-1)


def shoulder(lab, cx, cy, height, sign):
    r = np.clip(0.22 * height, 22, 53)
    start = np.clip(0.12 * height, 12, 23)
    dist = np.linspace(start, r, 21)
    ds = np.arange(-min(22, 0.10 * height), min(22, 0.10 * height) + 0.1, 0.5)
    x = cx + sign * dist[None, :]
    out = []
    for slope in np.linspace(-0.43, 0.43, 15):
        y = cy + ds[:, None] + slope * dist[None, :]
        a, b, c, d, e, g, k = [
            sample(lab, x, y + t) for t in (-4, -2, -0.8, 0.8, 2, 4, 8)
        ]
        vect = d - c
        wide = e - b
        pol = (vect * wide).sum(axis=-1) / np.maximum(length(wide), 1)
        edge = (
            np.minimum(1.6 * length(vect), length(wide))
            + 0.25 * (length(a - k) - length(g - k))
            - 0.35 * np.maximum(0, -pol)
        )
        groups = np.stack(
            [np.median(v, axis=1) for v in np.array_split(edge, 4, axis=1)], axis=-1
        )
        score = (
            0.42 * np.quantile(groups, 0.2, axis=-1)
            + 0.58 * np.median(groups, axis=-1)
            - 0.07 * abs(ds)
        )
        for j, v in enumerate(score):
            out.append((float(v), float(cy + ds[j]), float(slope), groups[j]))
    out.sort(key=lambda v: -v[0])
    return out


def test_visibility(rgb, tip, foot):
    cx, cy = tip
    H = foot[1] - cy
    hh, ww = rgb.shape[:2]
    if H < 42 or min(cx, ww - cx, cy, hh - cy) < 24:
        return False, {"reason": "insufficient neighborhood"}
    lab = cv2.cvtColor(
        cv2.GaussianBlur(rgb, (0, 0), 0.45).astype("f") / 255.0, cv2.COLOR_RGB2LAB
    )
    flanks = [shoulder(lab, cx, cy, H, sign) for sign in (-1, 1)]
    peaks = [side[0] for side in flanks]
    if abs(peaks[0][1] - peaks[1][1]) > max(7, 0.043 * H):
        return False, {"reason": "flanks project to separate edges"}
    profiles = []
    for side in flanks:
        pr = {}
        for row in side:
            pr.setdefault(round(row[1], 3), row)
        profiles.append(pr)
    scores = []
    for k in profiles[0]:
        a, b = profiles[0][k], profiles[1][k]
        ratios = [a[0] / max(1, peaks[0][0]), b[0] / max(1, peaks[1][0])]
        if min(ratios) < 0.82:
            continue
        scores.append(
            (min(ratios) + 0.17 * sum(ratios) - 0.015 * (abs(a[2]) + abs(b[2])), k)
        )
    if not scores:
        return False, {"reason": "no compatible projected crown"}
    key = max(scores)[1]
    sL, yL, mL, cL = profiles[0][key]
    sR, yR, mR, cR = profiles[1][key]
    d = {
        "shoulderScores": [round(sL, 2), round(sR, 2)],
        "projectedY": [round(yL, 2), round(yR, 2)],
    }

    def keep(tag):
        return False, {**d, "reason": tag}

    if (
        min(sL, sR) < 9
        or min(np.min(cL), np.min(cR)) < 4
        or abs(yL - yR) > max(2.6, 0.020 * H)
    ):
        return keep("flanks inconclusive or disagree")
    # Measure around the predicted physical join, independent of whether the proposed A3 endpoint moved onto a patch rim.
    rx = max(18, min(39, round(0.23 * H)))
    offsets = np.arange(-rx, rx + 1)
    x = cx + offsets
    y = (yL + yR) / 2 + np.where(offsets < 0, -mL, mR) * offsets
    radius = 1.5
    dx = np.arange(-radius, radius + 0.1, 0.5)
    X = x[:, None] + np.zeros_like(dx)
    Y = y[:, None] + dx
    a, b, c, e, f = [sample(lab, X, Y + t) for t in (-3, -1.2, 0, 1.2, 3)]
    # An edge must persist toward the interior of the back for at least several pixels.
    strength = np.minimum(length(e - b) * 1.4, length(f - a))
    support = strength.max(axis=-1)
    # Find a trough at the center relative to both nearest independent, continuously visible banks.
    mid = rx
    vcenter = float(np.median(support[mid - 1 : mid + 2]))
    local = 1
    if vcenter > min(sL, sR) * 0.63:
        return keep("the physical edge remains visible under the line")

    def borders():
        for l in range(mid - 2, max(0, mid - int(0.19 * H) - 1), -1):
            if np.median(support[max(0, l - 3) : l + 1]) < max(6, 0.48 * sL):
                continue
            for r in range(mid + 2, min(len(support), mid + int(0.19 * H) + 1)):
                if np.median(support[r : min(len(support), r + 4)]) < max(6, 0.48 * sR):
                    continue
                lo, hi = l + 1, r
                if hi <= lo:
                    continue
                gutter = support[lo:hi]
                outside = min(
                    float(np.median(support[max(0, l - 3) : l + 1])),
                    float(np.median(support[r : r + 4])),
                )
                if (
                    np.quantile(gutter, 0.55) > outside * 0.48
                    or vcenter > outside * 0.51
                ):
                    continue
                yield l, r, outside, float(np.median(gutter))

    from functools import lru_cache

    @lru_cache(None)
    def wall(bound, sgn):
        # One bank of a post may resemble the room or the cloth. Require an edge
        # across the join and compare the same material change just above or just below.
        xy = np.arange(x[bound] - 2.5, x[bound] + 2.6, 0.5)
        yy = np.interp(xy, x, y)
        dy = np.array([-6, -4, -2, -0.8, 0.8, 2, 4, 6])
        X = xy[:, None] + np.zeros_like(dy)
        Y = yy[:, None] + dy
        u = sample(lab, X - 1.15, Y)
        v = sample(lab, X + 1.15, Y)
        wide = sample(lab, X - 2.35, Y) - sample(lab, X + 2.35, Y)
        val = length(v - u)
        cohere = (wide * (u - v)).sum(axis=-1) / np.maximum(length(wide), 1)
        n = 0.5 * (val + cohere)
        rank = np.maximum(
            np.quantile(n[:, :5], 0.3, axis=1), np.quantile(n[:, 3:], 0.3, axis=1)
        )
        j = int(rank.argmax())
        return float(rank[j]), float(xy[j])

    best = None
    for l, r, strong, weak in borders():
        bl, xl = wall(l, -1)
        br, xr = wall(r, 1)
        if not xl + 1 < cx < xr - 1 or min(bl, br) < 5:
            continue
        merit = min(bl, br) + 0.20 * (strong - weak) - 0.04 * (r - l)
        if best is None or merit > best[0]:
            best = (merit, xl, xr, bl, br, strong, weak)
    d.update(centerScore=round(vcenter, 2))
    if best is None:
        return keep("no two physical interruption walls")
    merit, xl, xr, bl, br, strong, weak = best
    d.update(
        walls=[round(xl, 2), round(xr, 2)],
        wallStrength=[round(bl, 2), round(br, 2)],
        flank=round(strong, 2),
        gap=round(weak, 2),
    )
    return True, {**d, "reason": "two crown flanks disappear behind a bounded crossing"}


def abstain_occluded_front_a3(rgb, result):
    """Remove an existing A3 when both crown flanks meet a bounded interruption at its station."""
    if result.get("view") not in ("front", "front_standard") or result.get(
        "reviewGuide"
    ) not in (
        "square-front",
        "square-front-flush",
        "sloped-front-sb",
        "sloped-front-hb",
        "rolled-front",
    ):
        return False
    lines = result.get("lines") or []
    matches = [(i, line) for i, line in enumerate(lines) if line.get("label") == "A3"]
    if len(matches) != 1:
        return False
    i, line = matches[0]
    if (
        line.get("isCurve")
        or line.get("points")
        or line.get("curvePoints")
        or not all(k in line for k in ("x1", "y1", "x2", "y2"))
    ):
        return False
    h, w = rgb.shape[:2]
    xy = np.array([[line["x1"], line["y1"]], [line["x2"], line["y2"]]], dtype=float) * [
        w,
        h,
    ]
    if (
        not np.isfinite(xy).all()
        or (xy < 0).any()
        or (xy >= [w, h]).any()
        or xy[1, 1] <= xy[0, 1]
        or abs(xy[1, 0] - xy[0, 0]) > 0.09 * (xy[1, 1] - xy[0, 1])
    ):
        return False
    hidden, _ = test_visibility(rgb, *xy)
    if not hidden:
        return False
    result["lines"] = [line for j, line in enumerate(lines) if j != i]
    unresolved = list(result.get("unresolvedLabels") or [])
    if "A3" not in unresolved:
        unresolved.append("A3")
    result["unresolvedLabels"] = unresolved
    return True
