"""Recover the wide end, narrow end and straight wing of an L-shaped seat cushion."""

import cv2
import numpy as np

from cushion_outline import trace_ridge_offsets


def _iou(first, second):
    overlap = np.prod(np.maximum(0, np.minimum(first[1], second[1]) - np.maximum(first[0], second[0])))
    area = np.prod(first[1] - first[0]) + np.prod(second[1] - second[0])
    return overlap / max(area - overlap, 1e-9)


def _refine_owner(rgb, box, detections):
    candidates = []
    for index, (kind, confidence, points) in enumerate(detections):
        if kind not in (2, 3) or confidence < .35 or len(points) < 3:
            continue
        extent = np.stack([points.min(axis=0), points.max(axis=0)])
        score = _iou(box, extent)
        if score > .76:
            candidates.append((score, index, points))
    if not candidates:
        return None
    _, index, owner = max(candidates, key=lambda item: item[0])
    # Detector masks can crop off a substantial part of the front edge.
    # Retain the central cloth and register the surrounding band to the photo.
    radius = max(5, int(.095 * min(np.ptp(owner, axis=0))))
    low = np.maximum(0, np.floor(owner.min(axis=0)).astype(int) - radius - 2)
    high = np.minimum(rgb.shape[1::-1], np.ceil(owner.max(axis=0)).astype(int) + radius + 2)
    crop = rgb[low[1]:high[1], low[0]:high[0]]
    mask = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(owner-low)], 1)
    inside = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    outside = cv2.distanceTransform(1-mask, cv2.DIST_L2, 5)
    region = np.where(inside > radius, cv2.GC_FGD, np.where(mask, cv2.GC_PR_FGD,
                      np.where(outside <= radius, cv2.GC_PR_BGD, cv2.GC_BGD))).astype(np.uint8)
    if not np.any(region == cv2.GC_FGD) or not np.any(region == cv2.GC_BGD):
        return None
    cv2.setRNGSeed(0)
    cv2.grabCut(crop, region, None, None, None, 4, cv2.GC_INIT_WITH_MASK)
    contours = cv2.findContours(region % 2, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    if not contours:
        return None
    poly = max(contours, key=cv2.contourArea)[:, 0] + low
    if (poly.min(0) <= 2).any() or (poly.max(0) >= np.array(rgb.shape[1::-1])-3).any():
        return None
    return index, poly


def _corners(poly):
    perimeter = cv2.arcLength(poly.astype(np.float32), True)
    for fraction in (.008, .011, .014, .017, .020, .024):
        corners = cv2.approxPolyDP(poly.astype(np.float32), perimeter*fraction, True)[:, 0]
        if len(corners) != 6:
            continue
        sides = np.roll(corners, -1, axis=0) - corners
        cross = np.roll(sides[:, 0], 1)*sides[:, 1] - np.roll(sides[:, 1], 1)*sides[:, 0]
        inside = np.flatnonzero(cross*np.median(cross) < 0)
        if len(inside) != 1:
            continue
        corners = np.roll(corners, -inside[0], axis=0)
        if np.linalg.norm(corners[1]-corners[0]) > np.linalg.norm(corners[-1]-corners[0]):
            corners = corners[[0, 5, 4, 3, 2, 1]]
        # Inside elbow, wing shoulder, wide wing corner, opposite wide corner,
        # opposite narrow corner, narrow corner on the elbow side.
        sides = np.roll(corners, -1, axis=0) - corners
        lengths = np.linalg.norm(sides, axis=1)
        unit = sides / lengths[:, None]
        if (max(abs(np.sum(unit*np.roll(unit, 1, axis=0), axis=1))) < .51
                and .09 < lengths[0]/lengths[2] < .40
                and .35 < lengths[4]/lengths[2] < .92
                and .23 < lengths[1]/lengths[3] < .76):
            return corners
    return None


def _arc(poly, start, end):
    first, last = [np.argmin(np.linalg.norm(poly-p, axis=1)) for p in (start, end)]
    length = len(poly)
    forward, backward = (last-first) % length, (first-last) % length
    offsets = np.arange(forward+1) if forward < backward else -np.arange(backward+1)
    arc = poly[(first+offsets) % length]
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(arc, axis=0), axis=1))]
    samples = np.linspace(0, distance[-1], 101)
    return np.stack([np.interp(samples, distance, arc[:, i]) for i in (0, 1)], axis=1)


def _sample(image, points):
    coords = points.astype(np.float32).reshape(-1, 1, 2)
    values = cv2.remap(image, coords[:, :, 0], coords[:, :, 1], cv2.INTER_LINEAR,
                       borderMode=cv2.BORDER_REPLICATE)
    return values.reshape(points.shape[:-1] + image.shape[2:])


def _material_delta(first, second):
    return np.sqrt(((first[..., 0]-second[..., 0])*.35)**2
                   + np.sum((first[..., 1:]-second[..., 1:])**2, axis=-1))


def _convex_contact(poly, corner, width):
    # A soft end corner turns outwards. If its local silhouette doubles back
    # into the cloth, another object or an unresolved fold can own that contact.
    index = np.argmin(np.linalg.norm(poly-corner, axis=1))
    radius = max(8, round(.10*width))
    arc = poly[(index+np.arange(-radius, radius+1)) % len(poly)]
    hull = cv2.convexHull(arc)
    recess = [cv2.pointPolygonTest(hull, tuple(map(float, point)), True) for point in arc]
    return np.quantile(recess, .95) < .012*width


def _width_tape(lab, poly, corners, a, b):
    width = np.linalg.norm(corners[2]-corners[3])
    if not all(_convex_contact(poly, point, width) for point in corners[[a, b]]):
        return None
    path = _arc(poly, corners[a], corners[b])
    radius = .022*np.linalg.norm(path[-1]-path[0])
    tangent = np.gradient(path, axis=0)
    tangent /= np.maximum(1e-6, np.linalg.norm(tangent, axis=1, keepdims=True))
    inward = np.stack([-tangent[:, 1], tangent[:, 0]], axis=1)
    if inward[50] @ (corners.mean(axis=0)-path[50]) < 0:
        inward = -inward
    cloth = np.median(_sample(lab, path[12:89:4]+2.8*radius*inward[12:89:4]), axis=0)
    interior = _sample(lab, path+1.25*radius*inward)
    exterior = _sample(lab, path-.78*radius*inward)
    difference = _material_delta(interior, cloth)
    contrast = _material_delta(interior, exterior)
    bad = np.flatnonzero((difference > 18) | (contrast < 3))
    if any(len(run) >= 4 for run in np.split(bad, np.where(np.diff(bad)>1)[0]+1)):
        return None
    if any(np.quantile(difference[s], .75)>15 or np.median(contrast[s])<5
           for s in (slice(0, 6), slice(-6, None))):
        return None
    return path


def _wing_tape(luma, lab, corners):
    start, end = corners[1:3]
    length = np.linalg.norm(end-start)
    axis = (end-start)/length
    inward = np.array([-axis[1], axis[0]])
    if inward @ (corners.mean(axis=0)-(start+end)/2) < 0:
        inward = -inward
    gap = max(2, round(.008*length))
    steps = np.arange(-round(.030*length), round(.115*length)+1)
    base = np.linspace(start, end, 101)
    grid = base[:, None, :] + steps[None, :, None]*inward
    ridge = (_sample(luma, grid-gap*inward)+_sample(luma, grid+gap*inward))/2 - _sample(luma, grid)
    cloth = np.median(_sample(lab, base[12:89]+.15*length*inward), axis=0)
    visible = ((_material_delta(_sample(lab, grid+2*gap*inward), cloth) < 16)
               & (_material_delta(_sample(lab, grid-2*gap*inward), cloth) < 16))
    indices = (np.arange(len(grid)), trace_ridge_offsets(np.clip(ridge, -9, 13)-18*(~visible), steps))
    path, strength, valid = grid[indices], ridge[indices], visible[indices]
    votes = (strength > 1.7) & valid
    if (np.median(strength) < 2.8 or not np.all(valid[2:-2])
            or min(votes[k:k+11].mean() for k in range(0, 91, 3)) < .18
            or not all(votes[s].any() for s in (slice(0, 5), slice(-5, None)))):
        return None
    # A straight wing can curve softly around either contact. A sharp lateral
    # detour through a nearby tuft or around a hidden stitch is a different rail.
    bend = np.linalg.norm(path[5:-5] - (path[:-10]+path[10:])/2, axis=1)
    if max(bend) > .024*length:
        return None
    ends = np.flatnonzero(valid)
    return path[ends[0]:ends[-1]+1]


def _compact_obstructions(luma, width):
    # A second, closed object boundary touching the tape makes the junction
    # ambiguous even if segmentation retargets the route to the object's edge.
    edges = cv2.Canny(cv2.GaussianBlur(luma, (3, 3), .75), 28, 58)
    contours = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]
    output = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if not (.012*width)**2 < area < (.10*width)**2:
            continue
        _, _, w, h = cv2.boundingRect(contour)
        if area > .35*w*h and area > .83*cv2.contourArea(cv2.convexHull(contour)):
            output.append(contour)
    return output


def l_chaise_tapes(rgb, result, detections):
    instances = result.get("cushionInstances") or []
    if result.get("view") != "cushion":
        return None
    selected = result.get("activeCushionIndex")
    if isinstance(selected, int) or (isinstance(selected, str) and selected.isdigit()):
        instances = [inst for inst in instances if inst["index"] == int(selected)]
    if not instances or any(inst.get("svgCode") != "CC-L" for inst in instances):
        return None
    size = np.array(rgb.shape[1::-1])
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    smooth = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 1.15)
    boxes, owners, lines, missing = [], set(), [], []
    unique = []
    for inst in sorted(instances, key=lambda item: item["index"]):
        box = np.array(inst["bbox"]).reshape(2, 2)*size
        if not any(_iou(other, box) > .75 for other in boxes):
            boxes.append(box)
            unique.append(inst)
    for inst, box in zip(unique, boxes):
        paths = {}
        owner = _refine_owner(rgb, box, detections)
        if owner is not None and owner[0] not in owners:
            owners.add(owner[0])
            _, poly = owner
            corners = _corners(poly)
            if corners is not None:
                width = np.linalg.norm(corners[2]-corners[3])
                obstacles = _compact_obstructions(gray, width)
                paths = {"A": _width_tape(lab, poly, corners, 2, 3),
                         "B": _width_tape(lab, poly, corners, 4, 5),
                         "E": _wing_tape(smooth, lab, corners)}
                for label, path in paths.items():
                    if path is None:
                        continue
                    contact_radius = .032*width
                    if any(cv2.pointPolygonTest(c, tuple(p), True) >= -contact_radius
                           for c in obstacles for p in path[::2]):
                        paths[label] = None
        for base in "ABCDE":
            index = inst["index"]
            label = f"{base}{index+1}" if len(unique)>1 else base
            path = paths.get(base)
            if path is None:
                missing.append(label)
                continue
            points = cv2.approxPolyDP(path.astype(np.float32), max(.6, .001*min(size)), False)[:, 0]/size
            a, b = points[[0, -1]]
            source = ("Photographed stitch along the projecting wing between its shoulder and wide-end corner."
                      if base=="E" else "Cloth edge between the photographed end corners of the L cushion.")
            line = dict(label=label, x1=float(a[0]), y1=float(a[1]), x2=float(b[0]), y2=float(b[1]),
                        isCurve=len(points)>2, curvePoints=points.tolist(), geometrySource=source)
            if len(unique)>1:
                line.update(baseLabel=base, cushionIndex=index)
            lines.append(line)
    return ("l-chaise", lines, missing) if lines else None
