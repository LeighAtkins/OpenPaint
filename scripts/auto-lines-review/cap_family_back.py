"""Recover the A3 crown where a patterned room gives way to smooth upholstery."""

import numpy as np


def cap_family_back_crown(rgb, line):
    """Return a corrected normalized upper y, or None without a supported transition."""
    if line.get("label") != "A3" or line.get("isCurve") or line.get("curvePoints") or line.get("points"):
        return None
    h, w = rgb.shape[:2]
    endpoints = np.array([line.get(k, np.nan) for k in ("x1", "y1", "x2", "y2")], dtype=float)
    if not np.isfinite(endpoints).all() or np.any((endpoints < 0) | (endpoints >= 1)):
        return None
    x, y, end_x, foot = endpoints * [w, h, w, h]
    height = foot - y
    if height < 50 or abs(x - end_x) > .09 * height:
        return None
    span = round(.30 * height)
    radius = round(.08 * height)
    bank = max(2, round(.024 * height))
    xs = np.arange(round(x) - span, round(x) + span + 1)
    if xs[0] < 0 or xs[-1] >= w or y - radius - 2 * bank < 0 or y + radius + 4 * bank >= h:
        return None
    # Track a sloping exterior across the window frame. A blind also produces a
    # sharp line, but retains strongly varying room colors immediately below it.
    offsets = xs - x
    best = None
    for slope in np.linspace(-.16, .16, 17):
        for cy in np.arange(y - radius, y + radius, .5):
            rows = np.rint(cy + slope * offsets).astype(int)
            before = rgb[rows - bank, xs].astype(float)
            after = rgb[rows + bank, xs].astype(float)
            fabric = rgb[rows + 2 * bank, xs].astype(float)
            deep = rgb[rows + 3 * bank, xs].astype(float)
            spread = lambda a: np.linalg.norm(np.percentile(a, 90, axis=0) - np.percentile(a, 10, axis=0))
            if spread(before) < 30 or max(spread(after), spread(fabric), spread(deep)) > 15:
                continue
            # Room can be lighter or darker on opposite sides of a window stile.
            # Require a sharp edge on both shoulders, and directly at the tape.
            step = np.linalg.norm(rgb[rows + 1, xs].astype(float) - rgb[rows - 1, xs], axis=1)
            support = [np.median(s) for s in np.array_split(step, 5)]
            if min(support) < 13 or np.median(step[span-2:span+3]) < 20:
                continue
            score = np.mean(support) + min(support)
            if best is None or score > best[0]:
                best = (score, cy)
    if best is None:
        return None
    return float(best[1] / h)
