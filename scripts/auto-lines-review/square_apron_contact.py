"""Identify a square front height that stopped at a detector's arm/apron split."""

import cv2
import numpy as np


def _nearby_apron(detections, shape, endpoint, width, height, inward, rows, edge_x):
    for cls, confidence, poly in detections:
        if cls != 3 or confidence < .6:
            continue
        if np.ptp(poly[:, 0]) < 2 * width or np.max(poly[:, 1]) - endpoint[1] < max(.75 * width, .10 * height):
            continue
        mask = np.zeros(shape, np.uint8)
        cv2.fillPoly(mask, [np.rint(poly).astype(np.int32)], 1)
        slab = mask[rows]
        outer = slab.argmax(1) if inward == 1 else shape[1] - 1 - slab[:, ::-1].argmax(1)
        gap = inward * (outer - edge_x) / width
        if np.mean((slab.sum(1) >= width) & (gap >= -.28) & (gap <= .72)) > .85:
            return True
    return False


def _sample(image, x, y):
    x, y = np.broadcast_arrays(x, y)
    return cv2.remap(image, np.float32(x), np.float32(y), cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE)


def _has_transverse_seam(rgb, endpoint, width, dx, inward):
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gray = cv2.GaussianBlur(gray, (0, 0), max(.8, .015 * width))
    along = np.linspace(.05 * width, .65 * width, 42)
    slopes = np.arange(-.60, .601, .04)[:, None]
    radius = max(3, .08 * width)
    spread = max(2, .04 * width)
    for shift in np.arange(-radius, radius + .5, 1):
        x = endpoint[0] + dx * shift + inward * along
        y = endpoint[1] + shift + slopes * along
        center = _sample(gray, x, y)
        for step in (spread, 1.7 * spread):
            above = _sample(gray, x, y - step)
            below = _sample(gray, x, y + step)
            ridge = (above + below) / 2 - center
            response = np.stack([above - below, below - above, ridge, -ridge])
            sections = [np.quantile(s, .24, axis=2) for s in np.array_split(response, 3, axis=2)]
            if np.min(sections, axis=0).max() >= 8:
                return True
    return False


def _continues_below_split(rgb, endpoint, width, dx, inward):
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    lab = cv2.GaussianBlur(lab, (0, 0), max(.75, .012 * width))
    y_offsets = np.linspace(-.33 * width, .92 * width, 64)[:, None]
    x_offsets = np.linspace(-.16 * width, .16 * width, 15)[None, :]
    x = endpoint[0] + dx * y_offsets + x_offsets
    y = endpoint[1] + y_offsets
    step = max(2, .06 * width)
    inside = _sample(lab, x + inward * step, y)
    outside = _sample(lab, x - inward * step, y)
    difference = inside - outside
    above = y_offsets.ravel() < -.08 * width
    middle = x_offsets.shape[1] // 2
    polarity = np.median(difference[above, middle], axis=0)
    contrast = np.linalg.norm(polarity)
    if contrast < 10:
        return False
    strength = np.einsum('ijk,k->ij', difference, polarity / contrast)

    # Track the same colour transition on a continuous wall. This allows
    # the photographed rim to curve outside the approximate arm-mask slope.
    scores = strength - .75 * abs(x_offsets)
    cost = abs(x_offsets.T - x_offsets)
    cost[cost > max(2, .055 * width)] = 1e5
    best = scores[0].copy()
    parents = []
    for row in scores[1:]:
        transitions = best[:, None] - cost
        parents.append(transitions.argmax(0))
        best = transitions.max(0) + row
    track = [int(best.argmax())]
    for parent in reversed(parents):
        track.append(parent[track[-1]])
    track.reverse()

    below = y_offsets.ravel() >= 0
    stations = np.arange(len(track))
    rail = strength[stations, track][below]
    if min(np.quantile(band, .22) for band in np.array_split(rail, 4)) <= 12:
        return False
    fabric = np.median(inside[above, middle], axis=0)
    background = np.median(outside[above, middle], axis=0)
    colors = inside[stations, track][below]
    on_cap = np.linalg.norm(colors - fabric, axis=1) < np.linalg.norm(colors - background, axis=1)
    return bool(on_cap.mean() > .85)


def blocked_square_apron(rgb, c2_points, crown_width_px, detections):
    """Veto a square-front C2 ending at an unsupported mask split. All coordinates are pixels.

    A real cross-seam can terminate the tape. Merely finding a nearby class-3
    apron cannot extend it. The outside wall must visibly continue below the
    proposed end before this function withholds the shortened line.
    """
    if crown_width_px is None:
        return False
    p = np.asarray(c2_points, dtype=float)
    width = float(crown_width_px)
    if p.ndim != 2 or p.shape[1] != 2 or len(p) < 2 or not np.isfinite(p).all() or not 10 <= width <= rgb.shape[1]:
        return False
    top, end = sorted(p[[0, -1]], key=lambda point: point[1])
    height = end[1] - top[1]
    if height < .8 * width:
        return False
    dx = (end[0] - top[0]) / height
    inward = 1 if end[0] < rgb.shape[1] / 2 else -1
    rows = np.arange(round(end[1] + .08 * width), round(end[1] + .95 * width))
    if not len(rows) or rows[0] < 1 or rows[-1] >= rgb.shape[0] - 2:
        return False
    parts = [(cls, conf, np.asarray(poly, dtype=np.float32)) for cls, conf, poly in detections
             if conf >= .45 and len(poly) >= 3]
    at_arm_end = any(
        cls in (0, 1) and abs(poly[:, 1].max() - end[1]) < max(6, .18 * width)
        and cv2.pointPolygonTest(poly, tuple(end), True) >= -max(5, .16 * width)
        for cls, _, poly in parts
    )
    edge_x = end[0] + dx * (rows - end[1])
    if not at_arm_end or not _nearby_apron(parts, rgb.shape[:2], end, width, height, inward, rows, edge_x):
        return False
    return (not _has_transverse_seam(rgb, end, width, dx, inward)
            and _continues_below_split(rgb, end, width, dx, inward))
