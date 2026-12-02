"""Visible exterior routes on a cushion with two rounded T returns (CC-RT)."""
import cv2
import numpy as np


def rounded_t_paths(rgb, instance, lines, edges, detections):
    if instance.get("svgCode") != "CC-RT" or not {"A", "B"} <= lines.keys():
        return {}
    size = edges.size
    bbox = np.array(instance["bbox"]).reshape(2, 2) * size
    owners = []
    for cls, confidence, poly in detections:
        if cls not in (2, 3) or confidence < .35 or len(poly) < 3:
            continue
        extent = np.stack([poly.min(axis=0), poly.max(axis=0)])
        if np.max(np.abs((extent-bbox)/size)) < .07:
            owners.append((confidence, poly))
    if not owners:
        return {}

    _, owner = max(owners, key=lambda item: item[0])
    # Only the narrow band on the selected instance can change membership.
    # The crop includes known background on every available side.
    lo = np.maximum(0, np.floor(owner.min(axis=0)).astype(int)-12)
    hi = np.minimum(size, np.ceil(owner.max(axis=0)).astype(int)+13)
    if np.min(hi-lo) < 32:
        return {}
    x, y = lo
    crop = rgb[y:hi[1], x:hi[0]]
    mask = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(owner-lo)], 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
    core = cv2.erode(mask, kernel)
    band = cv2.dilate(mask, kernel)
    region = np.where(core, cv2.GC_FGD, np.where(mask, cv2.GC_PR_FGD,
                      np.where(band, cv2.GC_PR_BGD, cv2.GC_BGD))).astype(np.uint8)
    if not core.any() or not np.any(region == cv2.GC_BGD):
        return {}
    cv2.grabCut(crop, region, None, None, None, 3, cv2.GC_INIT_WITH_MASK)
    contours, _ = cv2.findContours(region % 2, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return {}
    poly = max(contours, key=cv2.contourArea).reshape(-1, 2) + lo
    low, high = poly.min(axis=0), poly.max(axis=0)
    if ((low < 2).any() or (high >= size-2).any()
            or np.max(np.abs((np.stack([low, high])-bbox)/size)) > .06):
        return {}

    def midpoint(line):
        return np.array([(line["x1"]+line["x2"])/2, (line["y1"]+line["y2"])/2]) * size

    # Raw widths establish orientation only. All six corners come from the
    # photograph. Positive lateral points to guide-left when facing its diagram.
    axis = midpoint(lines["A"]) - midpoint(lines["B"])
    if np.linalg.norm(axis) < .09 * min(size):
        return {}
    axis /= np.linalg.norm(axis)
    depth = poly @ axis
    lateral = poly @ [axis[1], -axis[0]]
    if min(np.ptp(depth), np.ptp(lateral)) < 12:
        return {}
    corner_weight = np.ptp(depth) / np.ptp(lateral)
    depth = (depth-depth.min())/np.ptp(depth)
    lateral = (lateral-lateral.min())/np.ptp(lateral)

    def vertex(eligible, merit):
        indices = np.flatnonzero(eligible)
        return indices[np.argmax(merit[indices])] if len(indices) else None

    corners = {}
    for side in (-1, 1):
        outward = side*lateral
        stem = vertex(depth < .18, outward - .70*depth)
        rim = vertex(depth > .75, outward + corner_weight*depth)
        shoulder = vertex((depth > .35) & (outward > outward.max()-.065), outward - .72*depth)
        if stem is None or rim is None or shoulder is None:
            return {}
        extension = outward[shoulder] - outward[stem]
        if not (.12 < extension < .43 and .35 < depth[shoulder] < .89 and depth[rim]-depth[shoulder] > .07):
            return {}
        corners[side] = stem, rim, shoulder

    paths = {}
    left_stem, left_rim, _ = corners[-1]
    right_stem, right_rim, right_shoulder = corners[1]
    for label, start, end in (("A", left_rim, right_rim), ("B", left_stem, right_stem),
                              ("F", right_shoulder, right_stem)):
        count = len(poly)
        forward, backward = (end-start) % count, (start-end) % count
        offsets = np.arange(forward+1) if forward < backward else -np.arange(backward+1)
        arc = poly[(start+offsets) % count]
        if len(arc) < 8:
            continue
        distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(arc, axis=0), axis=1))]
        samples = np.linspace(0, distance[-1], 75)
        seed = np.column_stack([np.interp(samples, distance, arc[:, k]) for k in (0, 1)]) / size
        fitted = edges.follow(seed, max(2, round(.008 * min(size))))
        if fitted is None or min(edges.support(s) for s in np.array_split(fitted, 6)) < .55:
            continue
        paths[label] = cv2.approxPolyDP(
            np.float32(fitted*size), max(1, .002*min(size)), False
        ).reshape(-1, 2)/size
    return paths
