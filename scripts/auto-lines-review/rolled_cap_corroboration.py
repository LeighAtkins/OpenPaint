"""Corroborate a rolled-front section by extrapolating independent strips of its boundaries.

All input and output coordinates are full working-photo pixels. The candidate gives the
initial station and search window. Its center pixels are withheld from every strip fit.
"""

import cv2
import numpy as np


def _unit(a):
    return a / max(1e-6, float(np.linalg.norm(a)))


def _normal(a):
    return np.array([-a[1], a[0]])


def _sample(image, points):
    return cv2.remap(
        image,
        points[..., 0].astype("float32"),
        points[..., 1].astype("float32"),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _line(image, point, tangent, interval, width):
    # Parallel probe lines in an independent strip. Fit both intercept and slope,
    # so the proposed contact location does not fix where the extrapolation lands.
    t = np.arange(np.ceil(interval[0]), np.floor(interval[1]) + 1)
    if len(t) < 5:
        return None
    n = _normal(tangent)
    reach = max(4.0, min(10.0, 0.12 * width))
    offsets = np.arange(-reach, reach + 0.01, 0.5)
    slopes = np.arange(-0.5, 0.51, 0.1)
    centers, slope = np.meshgrid(offsets, slopes)
    offset = centers.reshape(-1, 1) + slope.reshape(-1, 1) * t
    pts = point + t[None, :, None] * tangent + offset[:, :, None] * n
    delta = _sample(image, pts + 1.5 * n) - _sample(image, pts - 1.5 * n)
    mean = np.mean(delta, axis=1)
    amp = np.linalg.norm(mean, axis=1)
    direction = mean / np.maximum(amp[:, None], 1.0)
    signed = np.sum(delta * direction[:, None, :], axis=2)
    low = np.percentile(signed, 25, axis=1)
    # Reward a signed transition that persists through the strip; the weak
    # displacement penalty only breaks close alternatives in the search window.
    quality = low - 0.55 * np.abs(centers.ravel()) - 3 * np.abs(slope.ravel())
    idx = int(np.argmax(quality))
    return (
        float(centers.ravel()[idx]),
        float(slope.ravel()[idx]),
        direction[idx],
        float(low[idx]),
    )


def _visible(image, point, tangent, strip, radius=2):
    n = _normal(tangent)
    t = np.arange(-radius, radius + 1.0)
    pts = point + t[:, None, None] * tangent + np.zeros((len(t), 1, 1))
    change = (_sample(image, pts + 1.5 * n) - _sample(image, pts - 1.5 * n))[:, 0, :]
    return (
        float(np.median(change @ strip[2])),
        float(np.linalg.norm(np.median(change, axis=0))),
    )


def _tip(image, tip, foot, width):
    axis = _unit(tip - foot)
    n = _normal(axis)
    gap = max(5.0, 0.13 * width)
    down = min(0.35 * width, np.linalg.norm(tip - foot) - 2)
    up = _line(image, tip, axis, (gap, 0.35 * width), width)
    under = _line(image, tip, axis, (-down, -gap), width)
    if up is None or under is None:
        return None
    estimated = tip + (up[0] + under[0]) * 0.5 * n
    direct = min(_visible(image, estimated, axis, s)[0] for s in (up, under))
    return dict(
        point=estimated.tolist(),
        distance=abs(up[0] - under[0]),
        amplitude=min(up[3], under[3]),
        polarity=float(up[2] @ under[2]),
        local=direct,
        contrastRatio=direct / max(1.0, min(up[3], under[3])),
    )


def _junction(image, foot, tip, other_foot, width):
    wall = _unit(tip - foot)
    hem = _unit(other_foot - foot)
    gap = max(5.0, 0.13 * width)
    # No fabricated continuation past the distal end: the physical wall and
    # lower hem each provide a separate approach to their common corner.
    a = _line(image, foot, wall, (gap, 0.36 * width), width)
    b = _line(image, foot, hem, (gap, 0.36 * width), width)
    if a is None or b is None:
        return None
    directions = [_unit(d + s[1] * _normal(d)) for d, s in [(wall, a), (hem, b)]]
    matrix = np.column_stack([_normal(d) for d in directions]).T
    if abs(np.linalg.det(matrix)) < 0.45:
        return None
    offsets = [
        s[0] * float(_normal(d) @ m) for d, s, m in zip([wall, hem], [a, b], matrix)
    ]
    estimate = foot + np.linalg.solve(matrix, offsets)
    # The hem can turn around the corner: check just inside both visible branches.
    evidence = [
        _visible(image, estimate + 3 * d, d, s, 1) for d, s in zip([wall, hem], [a, b])
    ]
    return dict(
        point=estimate.tolist(),
        distance=float(np.linalg.norm(estimate - foot)),
        amplitude=min(a[3], b[3]),
        local=min(v[0] for v in evidence),
        branchMagnitude=min(v[1] for v in evidence),
        contrastRatio=min(v[0] / max(1.0, s[3]) for v, s in zip(evidence, [a, b])),
    )


def observe(rgb, left, right):
    """Return strip-only estimates and separate withheld-center observations for each arm."""
    if left is None or right is None:
        return {}
    image = cv2.GaussianBlur(rgb.astype("float32"), (0, 0), 0.65)
    out = {}
    for side, row in [("left", left), ("right", right)]:
        tips = np.asarray(row["pathPx"], float)
        feet = np.asarray(row["footPx"], float)
        width = float(np.linalg.norm(tips[0] - tips[1]))
        for i, name in enumerate(("outer", "inner")):
            out[side + "-tip-" + name] = _tip(image, tips[i], feet[i], width)
            out[side + "-foot-" + name] = _junction(
                image, feet[i], tips[i], feet[1 - i], width
            )
    return out


def _native_detail(rgb, point, width):
    # Previously frozen localization criterion: report when the source pixel
    # lattice has insufficient native contrast to identify a precise contact.
    # A smooth arm/background transition can also be withheld by this gate.
    radius = max(4, int(np.ceil(0.08 * width)) + 3)
    xx, yy = np.meshgrid(
        np.arange(-radius, radius + 1) + round(point[0]),
        np.arange(-radius, radius + 1) + round(point[1]),
    )
    crop = rgb[yy.clip(0, rgb.shape[0] - 1), xx.clip(0, rgb.shape[1] - 1)].astype(
        "float32"
    )
    residual = crop - cv2.GaussianBlur(crop, (0, 0), 1.0)
    region = np.hypot(xx - point[0], yy - point[1]) < 0.08 * width
    if not region.any():
        return 0.0
    return float(np.percentile(np.sqrt(np.mean(residual**2, axis=-1))[region], 85))


def corroborate(rgb, left_row, right_row):
    """Return a JSON-safe decision, contact diagnostics, and printed-right routePx on acceptance.

    The reference station, broad part assignment and candidate face come from the upstream
    fit. This estimates local boundary locations; guide identity must be established by the
    caller. A manual route or an upstream C2 is never overwritten by this function.
    """
    if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8:
        return dict(accepted=False, reason="expected working uint8 RGB photo")
    size = np.asarray(rgb.shape[1::-1])
    for side, row in [("left", left_row), ("right", right_row)]:
        if not row or row.get("side", side) != side:
            return dict(accepted=False, reason="missing independent " + side + " cap")
        for key, shape in [
            ("pathPx", (2, 2)),
            ("footPx", (2, 2)),
            ("outerTurnPx", (2,)),
        ]:
            pts = np.asarray(row.get(key), float)
            if (
                pts.shape != shape
                or not np.isfinite(pts).all()
                or np.any(pts < 0)
                or np.any(pts >= size)
            ):
                return dict(accepted=False, reason="invalid " + side + " " + key)
    paths = np.asarray([left_row["pathPx"], right_row["pathPx"]], float)
    feet = np.asarray([left_row["footPx"], right_row["footPx"]], float)
    turns = np.asarray([left_row["outerTurnPx"], right_row["outerTurnPx"]], float)
    widths = np.linalg.norm(paths[:, 0] - paths[:, 1], axis=1)
    heights = np.linalg.norm(turns - feet[:, 0], axis=1)
    cross_tape = paths[1].mean(0) - paths[0].mean(0)
    cross_foot = feet[1].mean(0) - feet[0].mean(0)
    norm = np.linalg.norm(cross_tape) * np.linalg.norm(cross_foot)
    if min(*widths, *heights, norm) < 1e-6:
        return dict(accepted=False, reason="degenerate cap geometry")
    aspect = (widths[0] / heights[0]) / (widths[1] / heights[1])
    heading = np.degrees(np.arccos(np.clip(cross_tape @ cross_foot / norm, -1, 1)))
    if not (2 / 3 <= aspect <= 1.5 and heading <= 8):
        return dict(accepted=False, reason="opposite-cap geometry disagrees")
    evidence = observe(rgb, left_row, right_row)
    fail = []
    resolution = []
    for side, width, row in zip(("left", "right"), widths, (left_row, right_row)):
        for i, which in enumerate(("outer", "inner")):
            for kind in ("tip", "foot"):
                key = side + "-" + kind + "-" + which
                contact = evidence[key]
                if contact is None:
                    fail.append(key + " insufficient disjoint strip length")
                    continue
                original = (row["pathPx"] if kind == "tip" else row["footPx"])[i]
                loc = np.array(contact["point"])
                if np.any(loc < 0) or np.any(loc >= size):
                    fail.append(key + " intersection outside photo")
                    continue
                drift = float(np.linalg.norm(loc - original))
                contact["originalDisplacementPx"] = drift
                contact["nativeDetail"] = _native_detail(rgb, original, width)
                if contact["amplitude"] < 6.0 or drift > max(3.0, 0.08 * width):
                    fail.append(key + " strip-to-seed support insufficient")
                if kind == "tip" and (
                    contact["distance"] > max(2.5, 0.05 * width)
                    or contact["polarity"] < 0.25
                    or contact["local"] < 5
                    or contact["contrastRatio"] < 1 / 3
                ):
                    fail.append(key + " endpoint flanks disagree with held center")
                if kind == "foot" and contact["branchMagnitude"] < 5:
                    fail.append(key + " seam branches unobservable near junction")
                if contact["nativeDetail"] < 4:
                    resolution.append(key + " limited native photographic detail")
    accepted = not (fail or resolution)
    return dict(
        accepted=accepted,
        reason="strip fits and local contacts agree"
        if accepted
        else (fail + resolution)[0],
        routePx=[evidence["right-tip-" + key]["point"] for key in ("outer", "inner")]
        if accepted
        else None,
        flankChecksPassed=not fail,
        failures=fail + resolution,
        contacts=evidence,
    )
