"""Photographic evidence at the junction of a rolled arm and its adjoining panel.

Both functions work in pixels, with the outside of the arm on the left.
"""
import cv2
import numpy as np

from cap_visibility import covered_cap_edge


def shared_lower_edge(edges, arm, seat, rail, rgb):
    """Follow the lower cap contour to the piping on its inner side."""
    h, w = arm.shape
    width = np.ptp(rail[:, 0])
    x0, _, box_width, _ = cv2.boundingRect(arm)
    xs = np.arange(x0, x0 + box_width)
    lower = h - 1 - arm[::-1, xs].argmax(axis=0)
    peak = xs[lower >= lower.max() - 1].mean()
    profile = cv2.GaussianBlur(
        lower.astype(np.float32)[None, :], (0, 0), max(1, .035 * width)
    )[0]
    peak_y = profile[round(peak) - x0]
    if abs(peak_y - rail[:, 1].mean()) > .42 * width:
        return None

    turn = xs[(xs < peak - .13 * width) & (xs > peak - 1.1 * width)
              & (np.gradient(profile) > .80)]
    if not len(turn):
        return None
    corner = turn[-1] + 1
    near = np.flatnonzero((xs > corner - .17 * width) & (xs < corner + .20 * width))
    below = np.minimum(h-1, lower[near] + max(2, round(.035 * width)))
    contacts = xs[near][seat[below, xs[near]] > 0]
    if not len(contacts):
        return None

    # The part mask rounds the corner where the outer stem meets the skirt.
    # Intersect its tangents and require agreement with the adjacent fabric.
    wall = (xs > corner - .22 * width) & (xs < corner - .07 * width)
    base = (xs > corner + .06 * width) & (xs < corner + .23 * width)
    if min(wall.sum(), base.sum()) < 3:
        return None
    wall_m, wall_b = np.polyfit(xs[wall], lower[wall], 1)
    base_m, base_b = np.polyfit(xs[base], lower[base], 1)
    if wall_m - base_m < .65:
        return None
    left = round((base_b - wall_b) / (wall_m - base_m))
    if abs(left - contacts[0]) > .18 * width or left - x0 < .16 * width:
        return None

    segments = np.asarray(edges.lines) * edges.size
    delta = segments[:, 1] - segments[:, 0]
    ends = segments[np.arange(len(segments)), segments[:, :, 1].argmax(axis=1)]
    tips = ends[(abs(delta[:, 0]) < .6 * abs(delta[:, 1])) & (abs(delta[:, 1]) > max(3, .055 * width))
                & (abs(ends[:, 0]-peak) < .24 * width) & (abs(ends[:, 1]-peak_y) < .12 * width)]
    if not len(tips):
        return None
    inner = tips[np.linalg.norm(tips - [peak, peak_y], axis=1).argmin()]
    if not .32 * width < inner[0] - left < 1.4 * width:
        return None
    probes = np.linspace(left, round(inner[0]), 39)
    seed = np.stack([probes, np.interp(probes, xs, profile)], axis=1)
    under = np.rint(seed + [0, max(3, .08 * width)]).astype(int)
    if under[:, 1].max() >= h or seat[under[:, 1], under[:, 0]].mean() < .78:
        return None
    # Check the original contact before the tracker can snap to an occluding edge.
    if covered_cap_edge(rgb, seed):
        return None
    path = edges.follow(seed / edges.size, max(3, round(.07 * width)))
    if path is None or np.linalg.norm(path[-1] * edges.size - inner) > .12 * width:
        return None
    return cv2.approxPolyDP(
        np.float32(path * edges.size), max(1, width * .012), False
    ).reshape(-1, 2)


def wall_crossing(mask, gray, x, y, span, step, outside):
    """Refine a mask crossing using continuous photo contrast up the stem wall."""
    h, w = mask.shape
    rows = np.linspace(y - .26 * span, y - .04 * span, 19).astype(int)
    if rows.min() < 0 or rows.max() >= h:
        return None
    hits = [np.flatnonzero(mask[row]) for row in rows]
    if any(len(hit) == 0 for hit in hits):
        return None
    boundary = np.array([hit[0 if outside else -1] for hit in hits])
    shifts = np.arange(-int(.16 * span), int(.16 * span) + 1)
    probes = np.clip(boundary[:, None] + shifts, step, w - step - 1)
    gradient = gray[rows[:, None], probes + step] - gray[rows[:, None], probes - step]
    contrast = np.maximum(np.quantile(gradient, .22, axis=0), np.quantile(-gradient, .22, axis=0))
    best = np.argmax(contrast - 1.5 * abs(shifts) / max(1, .1 * span))
    if contrast[best] < 2.5:
        return None
    return int(np.clip(x + shifts[best], 0, w - 1))


def apron_piping(edges, arm, apron, rail):
    """Intersect a continuous apron piping run with both photographed stem walls."""
    h, w = arm.shape
    width = np.ptp(rail[:, 0])
    seed_x, seed_y = rail.mean(axis=0)
    seed_x = round(seed_x)
    if not 0 <= seed_x < w:
        return None
    x0, y0, _, box_height = cv2.boundingRect(arm)
    segments = np.asarray(edges.lines) * edges.size
    delta = segments[:, 1] - segments[:, 0]
    middle = segments.mean(axis=1)
    candidates = segments[(abs(delta[:, 1]) < .26 * abs(delta[:, 0])) & (abs(delta[:, 0]) > .58 * width)
                          & (middle[:, 0] > seed_x - .5 * width) & (middle[:, 0] < seed_x + 3 * width)]
    gray = cv2.GaussianBlur(edges.luma, (0, 0), max(1., width * .022))
    xs = np.arange(w)
    step = max(2, round(.035 * width))
    routes = []
    for a, b in candidates:
        slope = (a[1]-b[1]) / (a[0]-b[0])
        y = a[1] + (seed_x-a[0]) * slope
        if abs(y - seed_y) > .58 * width or not y0 <= y <= y0 + box_height - .25 * width:
            continue
        ys = np.clip(np.rint(y + (xs-seed_x) * slope).astype(int), 0, h-1)
        on_arm = arm[ys, xs] > 0
        if not on_arm[seed_x] or on_arm[:seed_x+1].all() or on_arm[seed_x:].all():
            continue
        left = seed_x - np.argmin(on_arm[:seed_x+1][::-1]) + 1
        end = seed_x + np.argmin(on_arm[seed_x:]) - 1
        span = end - left
        if not .45 * width < span < 1.45 * width or left-x0 < .16 * width or end+2*span >= w:
            continue
        apron_x = end + int(.3 * span)
        if not apron[ys[apron_x], apron_x]:
            continue
        above = max(0, ys[seed_x] - max(3, round(.19 * width)))
        if arm[above, left:end].mean() <= .55:
            continue

        # A real continuous seam gives the same polarity across the cap and
        # the adjacent apron. A printed flower can give a strong local edge.
        tx = np.linspace(left + .05 * span, end + 1.60 * span, 101).astype(int)
        ty = ys[tx]
        upper, center, lower = gray[np.maximum(0, ty-step), tx], gray[ty, tx], gray[np.minimum(h-1, ty+step), tx]
        ridge = center - (upper + lower) * .5
        response = np.stack([upper-lower, lower-upper, ridge, -ridge])
        bands = [np.quantile(band, .25, axis=1) for band in np.array_split(response, 4, axis=1)]
        signal = np.max(np.min(bands, axis=0))
        if signal < 3.2:
            continue
        outer = wall_crossing(arm, gray, left, ys[left], span, step, True)
        inner = wall_crossing(arm, gray, end, ys[end], span, step, False)
        if outer is None or inner is None or outer >= inner:
            continue
        routes.append((signal - .6 * abs(y-seed_y)/width,
                       np.array([[outer, ys[outer]], [inner, ys[inner]]])))
    if not routes:
        return None
    routes.sort(key=lambda item: -item[0])
    best, route = routes[0]
    if any(score > .75 * best and np.linalg.norm(other-route, axis=1).max() > .1 * width
           for score, other in routes[1:]):
        return None
    return route
