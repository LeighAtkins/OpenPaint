"""Locate the meeting of a visible straight hem and its upright cloth boundary."""
import numpy as np
import cv2


def _edge_fit(lab, tip, tangent, normal, radius):
    # Fit away from the junction, then require the observed edge to reach it.
    stations = np.arange(2, radius + 1, dtype=float)
    offsets = np.arange(-radius, radius + 1)
    center = tip + stations[:, None, None] * tangent + offsets[None, :, None] * normal

    def sample(xy):
        grid = xy.astype(np.float32)
        return cv2.remap(lab, grid[..., 0], grid[..., 1], cv2.INTER_LINEAR)

    difference = sample(center + 1.75 * normal) - sample(center - 1.75 * normal)
    # Compete straight tracks in the local cross-section. A short uncorrelated
    # texture edge can have a high peak on one row but cannot define the turn.
    best = None
    for slope in np.linspace(-.5, .5, 11):
        for intercept in offsets[1:-1]:
            ix = np.rint(intercept + slope * stations).astype(int) + radius
            if ix.min() < 0 or ix.max() >= len(offsets):
                continue
            delta = difference[np.arange(len(stations)), ix]
            median = np.median(delta, axis=0)
            axis = median / max(np.linalg.norm(median), 1e-6)
            support = delta @ axis
            quality = np.quantile(support, .25) - .12 * abs(intercept)
            if best is None or quality > best[0]:
                best = (quality, intercept, slope, axis)
    if best is None or best[0] < 10:
        return None
    quality, intercept, slope, axis = best
    # Refine the line at individual gradient peaks, discarding isolated texture.
    prior = intercept + slope * stations
    signed = difference @ axis
    ix = np.argmax(np.where(abs(offsets[None, :] - prior[:, None]) <= 2,
                            signed, -np.inf), axis=1)
    supported = signed[np.arange(len(ix)), ix] >= 8
    if supported.mean() < .8:
        return None
    m, b = np.polyfit(stations[supported], offsets[ix[supported]], 1)
    if np.quantile(abs(offsets[ix[supported]] - (m * stations[supported] + b)), .8) > 1.5:
        return None
    return tip + b * normal, tangent + m * normal


def _junction(lab, tip, along, up, radius):
    if np.any(tip < 2 * radius) or np.any(tip >= np.array(lab.shape[1::-1]) - 2 * radius):
        return None
    hem = _edge_fit(lab, tip, along, up, radius)
    wall = _edge_fit(lab, tip, up, along, radius)
    if hem is None or wall is None:
        return None
    system = np.column_stack((hem[1], -wall[1]))
    if abs(np.linalg.det(system)) < .7:
        return None
    corner = hem[0] + hem[1] * np.linalg.solve(system, wall[0] - hem[0])[0]
    if np.linalg.norm(corner - tip) > radius * .8:
        return None

    # The same cloth must occupy the inside quadrant all the way to the
    # junction. Across each of its two arms there must be a different bank.
    h = hem[1] / np.linalg.norm(hem[1])
    w = wall[1] / np.linalg.norm(wall[1])

    def patch(tangent, normal, stations, offset):
        pts = corner + stations[..., None] * tangent + offset * normal
        return cv2.remap(lab, pts[..., 0].astype('float32'), pts[..., 1].astype('float32'), cv2.INTER_LINEAR)
    stations = np.arange(2., radius + 1)[None, :]
    for tangent, normal in ((h, w), (w, h)):
        inside = patch(tangent, normal, stations, 2.5)
        outside = patch(tangent, normal, stations, -2.5)
        deeper = patch(tangent, normal, stations, 5.)
        contrast = np.linalg.norm(inside - outside, axis=2)[0]
        texture = np.linalg.norm(inside - deeper, axis=2)[0]
        if np.min(contrast[:3]) < 7 or np.quantile(contrast - texture, .25) < 6:
            return None
    return corner


def snap_straight_hem(rgb, line):
    if not line or line.get("isCurve") or line.get("curvePoints"):
        return line
    size = np.array(rgb.shape[1::-1])
    pts = np.array([[line["x1"], line["y1"]], [line["x2"], line["y2"]]]) * size
    vector = pts[1] - pts[0]
    span = np.linalg.norm(vector)
    if span < 120 or abs(vector[1]) > .22 * abs(vector[0]):
        return line
    along = vector / span
    up = np.array([along[1], -along[0]]) * np.sign(along[0])
    radius = int(np.clip(round(.025 * span), 10, 22))
    lab = cv2.cvtColor(np.asarray(rgb, np.float32) / 255, cv2.COLOR_RGB2LAB)
    tips = [_junction(lab, tip, inward, up, radius) for tip, inward in zip(pts, (along, -along))]
    if any(tip is None for tip in tips):
        return line
    if np.max(np.linalg.norm(tips - pts, axis=1)) < 2:
        return line
    a, b = np.asarray(tips) / size
    return dict(line, x1=float(a[0]), y1=float(a[1]), x2=float(b[0]), y2=float(b[1]),
                geometrySource="observed rear hem and upright junctions",
                faceOwner="rear panel", physicalLandmarks=[
                    {"feature": "hem meets upright", "point": pt.tolist()} for pt in (a, b)
                ])
