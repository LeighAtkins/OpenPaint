"""Read the crease on a rolled cap where the lower contour turns up onto a fold."""
import cv2
import numpy as np


def _interior_tangents(gray, origin, outer, inner, sigma):
    image = cv2.GaussianBlur(gray, (0, 0), sigma) if sigma else gray
    lines = cv2.createLineSegmentDetector().detect(image)[0]
    if lines is None:
        return []
    span = inner[0] - outer[0]
    candidates = []
    for segment in lines.reshape(-1, 2, 2) + origin:
        start, end = segment[np.argsort(segment[:, 0])]
        dx, dy = end - start
        if dx < .22 * span or abs(dy) > .5 * dx:
            continue
        station = ((start[0] + end[0]) / 2 - outer[0]) / span
        if not .25 < station < .70:
            continue
        slope = dy / dx
        if abs(start[1] + slope * (outer[0] - start[0]) - outer[1]) <= max(2, .045 * span):
            candidates.append((start, end, slope))
    return candidates


def route_folded_hem(rgb, contour):
    """Return (has an upward return, confirmed transverse route in working pixels)."""
    pts = np.asarray(contour)
    peak = pts[:, 1].argmax()
    if peak == 0 or peak == len(pts) - 1:
        return False, None, None
    outer, inner = pts[[0, peak]]
    span = inner[0] - outer[0]
    if span < 24 or pts[-1, 0] - inner[0] < .08 * span or inner[1] - pts[-1, 1] < 1.:
        return False, None, None

    origin = np.maximum(0, np.rint(outer - [.40 * span, .50 * span])).astype(int)
    far = np.minimum(rgb.shape[1::-1], np.rint(inner + [.40 * span, .50 * span])).astype(int)
    gray = cv2.cvtColor(rgb[origin[1]:far[1], origin[0]:far[0]], cv2.COLOR_RGB2GRAY)
    xs = outer[0] + np.linspace(0, 1, round(span) + 1) * span
    proposed = []
    fine = _interior_tangents(gray, origin, outer, inner, 0)
    coarse = _interior_tangents(gray, origin, outer, inner, 1)
    for start, end, slope in fine:
        for other_start, other_end, other_slope in coarse:
            left = max(start[0], other_start[0])
            right = min(end[0], other_end[0])
            if right - left < .20 * span or abs(slope - other_slope) * span > 2.5:
                continue
            x = (left + right) / 2
            y = start[1] + slope * (x - start[0])
            other_y = other_start[1] + other_slope * (x - other_start[0])
            if abs(y - other_y) > 1.25:
                continue
            # Join both measured tips smoothly through the photographed interior
            # crease, preserving its local position and direction.
            tangent_line = (y + other_y) / 2 + (slope + other_slope) / 2 * (xs - x)
            fraction = (xs - x) / np.where(xs < x, x - outer[0], inner[0] - x)
            offset = np.where(xs < x, outer[1] - tangent_line[0], inner[1] - tangent_line[-1])
            proposed.append(tangent_line + fraction**2 * offset)
    if not proposed or np.ptp(proposed, axis=0).max() > 2:
        return True, None, None
    ys = np.mean(proposed, axis=0)
    xm = (xs - origin[0])[None, :].astype(np.float32)
    ym = (ys - origin[1])[None, :].astype(np.float32)
    if xm.min() < 0 or xm.max() >= gray.shape[1]-1 or ym.min() < 3 or ym.max() >= gray.shape[0]-4:
        return True, None, None
    smooth = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), .7)
    above, on, below = [cv2.remap(smooth, xm, ym + d, cv2.INTER_LINEAR)[0] for d in (-3, 0, 3)]
    responses = (below - above, (above + below) / 2 - on)
    evidence = np.array([[np.median(section) for section in np.array_split(v, 9)] for v in responses])
    # Fabric colors can reverse contrast on the interior. Require a step or
    # groove in every section and consistent cap-to-apron contrast at the ends.
    tips = evidence[0, [0, -1]]
    if abs(evidence).max(axis=0).min() < 5 or min(abs(tips)) < 6 or tips.prod() <= 0:
        return True, None, None
    route = np.column_stack((xs, ys))
    steps, grooves = evidence
    # A patterned band may reverse the step. Follow one common groove from
    # the incoming flank, through the entire band, to the outgoing flank.
    flipped = np.flatnonzero(steps * tips[0] < 0)
    for band in np.split(flipped, np.flatnonzero(np.diff(flipped) > 1) + 1):
        if not len(band):
            continue
        first, last = max(0, band[0]-1), min(len(steps)-1, band[-1]+1)
        crease = grooves[first:last+1]
        if max(crease.min(), -crease.max()) < 5:
            return True, route, dict(reason="The cap crease loses its identity at a fabric contrast change.",
                                     fraction=[float(first / len(steps)), float((last+1) / len(steps))])
    return True, route, None
