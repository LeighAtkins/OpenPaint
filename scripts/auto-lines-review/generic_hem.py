"""Reject visible-face hems with evidence of a cropped or changing panel owner."""
import cv2
import numpy as np


def background_conflicts(rgb, hem, across, detections):
    """Withhold the hem and dependent tips only if two matting fits agree."""
    height, width = rgb.shape[:2]
    points = np.asarray(hem.get("curvePoints", []), dtype=float)
    if points.ndim != 2 or points.shape[1] != 2 or len(points) < 2:
        return []
    points *= [width, height]
    arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    if not np.isfinite(arc[-1]) or arc[-1] < 1:
        return []
    stations = np.linspace(0, arc[-1], 101)
    xs, ys = np.rint([np.interp(stations, arc, axis) for axis in points.T]).astype(int)
    xs, ys = xs.clip(0, width - 1), ys.clip(0, height - 1)
    owner = None
    support = 0
    for _, confidence, polygon in detections:
        if confidence < .25:
            continue
        mask = np.zeros((height, width), np.uint8)
        poly = np.rint(polygon).astype(np.int32)
        cv2.fillPoly(mask, [poly], 1)
        near = cv2.dilate(mask, np.ones((9, 9), np.uint8))
        agreement = np.mean(near[ys, xs])
        if agreement >= .8 and agreement > support:
            owner, support = mask, agreement
    if owner is None:
        return []
    _, _, part_width, part_height = cv2.boundingRect(owner)
    scale = min(part_width, part_height)
    inset = cv2.distanceTransform(owner, cv2.DIST_L2, 5)
    outset = cv2.distanceTransform(1 - owner, cv2.DIST_L2, 5)
    exterior = None
    tolerance = max(5, .024 * scale)
    for erosion in (.13, .20):
        seeds = np.where(owner, cv2.GC_PR_FGD, cv2.GC_PR_BGD).astype(np.uint8)
        seeds[inset > erosion * scale] = cv2.GC_FGD
        seeds[outset > .10 * scale] = cv2.GC_BGD
        if np.sum(seeds == cv2.GC_FGD) < 100 or np.sum(seeds == cv2.GC_BGD) < 100:
            return []
        cv2.setRNGSeed(177)
        cv2.grabCut(rgb, seeds, None, np.zeros((1, 65)), np.zeros((1, 65)), 4, cv2.GC_INIT_WITH_MASK)
        distances = cv2.distanceTransform(1 - seeds % 2, cv2.DIST_L2, 5)
        exterior = distances if exterior is None else np.minimum(exterior, distances)
        outside = exterior[ys, xs] > tolerance
        # Fifteen consecutive stations must lie well outside the photo-derived
        # boundary. A fuzzy corner alone provides insufficient evidence.
        if np.max(np.convolve(outside.astype(int), np.ones(15, int), "valid")) < 15:
            return []
    conflicts = ["Hem"]
    if across is not None:
        for x, y in ((across["x1"], across["y1"]), (across["x2"], across["y2"])):
            ix = int(np.clip(round(x * width), 0, width - 1))
            iy = int(np.clip(round(y * height), 0, height - 1))
            # Reject only an endpoint sharing the unsupported hem region.
            beside_hem = np.hypot(xs - ix, ys - iy) <= tolerance
            if np.any(outside & beside_hem) and exterior[iy, ix] > 2 * tolerance:
                conflicts.append("Across")
                break
    return conflicts


def hem_conflict(line, size, detections):
    width, height = size
    points = np.asarray(line.get("curvePoints", []), dtype=float)
    if points.ndim != 2 or points.shape[1] != 2 or len(points) < 2:
        return None
    points = points * [width, height]
    arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    if not np.isfinite(arc[-1]) or arc[-1] < 1:
        return None
    stations = np.linspace(0, arc[-1], 101)
    xs, ys = np.rint([np.interp(stations, arc, axis) for axis in points.T]).astype(int)
    xs = xs.clip(0, width - 1)
    ys = ys.clip(0, height - 1)
    tol = max(3, round(.012 * min(size)))
    scores = []
    for _, confidence, poly in detections:
        if confidence < .35:
            continue
        mask = np.zeros((height, width), np.uint8)
        cv2.fillPoly(mask, [np.rint(poly).astype(np.int32)], 1)
        for idx in (0, -1):
            x, y = xs[idx], ys[idx]
            if min(x, width - 1 - x) > tol:
                continue
            strip = mask[:, :tol+1] if x < width/2 else mask[:, -tol-1:]
            edge_rows = np.flatnonzero(strip.any(axis=1))
            if (len(edge_rows) and abs(edge_rows[-1] - y) <= 2*tol
                    and np.count_nonzero(abs(edge_rows-y) <= 5*tol) >= 2*tol):
                return "cropped-hem"
        local = np.zeros(len(stations))
        for i, (x, y) in enumerate(zip(xs, ys)):
            column = mask[:, x]
            material = np.flatnonzero(column)
            if not len(material):
                continue
            bottom = material[-1]
            distance = abs(bottom - y)
            if distance > 2*tol:
                continue
            gaps = np.flatnonzero(column[:bottom+1] == 0)
            depth = bottom - (gaps[-1] if len(gaps) else -1)
            local[i] = confidence * min(depth, .45*height) / (1 + distance/(2*tol))
        scores.append(local)
    if len(scores) < 2:
        return None
    scores = np.asarray(scores)
    winners = np.where(scores.max(axis=0) > 0, scores.argmax(axis=0), -1)
    # Sustained runs of different owners are evidence of a bridge. An isolated
    # overlap at one end or an unassigned corner alone cannot establish this.
    owners = []
    for votes in (winners[3:23], winners[-23:-3]):
        counts = np.bincount(votes[votes >= 0])
        if not len(counts) or counts.max() < 15:
            return None
        owners.append(counts.argmax())
    return "cross-panel-hem" if owners[0] != owners[1] else None
