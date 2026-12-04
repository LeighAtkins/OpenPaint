"""Refine the detected arm independently of the tape, then test the complete tape."""
import cv2
import numpy as np


def arm_mask(shape, polygon):
    mask = np.zeros(shape[:2], np.uint8)
    return cv2.fillPoly(mask, [np.rint(polygon).astype(np.int32)], 1)


def texture_owner(rgb, prior, seed_shift=0):
    """Segment the whole arm from color and weave. No tape coordinates enter this fit."""
    x, y, w, h = cv2.boundingRect(prior)
    if min(w, h) < 8:
        return None
    radius = max(3, round(5 * max(prior.shape) / 644))
    x0, y0 = max(0, x - radius*3), max(0, y - radius*3)
    x1, y1 = min(prior.shape[1], x+w+radius*3), min(prior.shape[0], y+h+radius*3)
    crop = prior[y0:y1, x0:x1]
    if seed_shift:
        width = 2*abs(seed_shift) + 1
        offset = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (width, width))
        crop = (cv2.erode if seed_shift < 0 else cv2.dilate)(crop, offset)
    from square_material_contour import material_mask
    refined = material_mask(rgb[y0:y1, x0:x1], crop)
    if refined is None:
        return None
    mask = np.zeros_like(prior)
    mask[y0:y1, x0:x1] = refined
    return mask


def route_support(mask, route):
    arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(route, axis=0), axis=1))]
    pts = np.column_stack([np.interp(np.linspace(0, arc[-1], 101), arc, coord) for coord in route.T])
    tangent = np.gradient(pts, axis=0)
    outward = np.column_stack([tangent[:, 1], -tangent[:, 0]]) / np.maximum(np.linalg.norm(tangent, axis=1)[:, None], 1e-6)
    def sample(array, points):
        x, y = np.clip(np.rint(points).astype(int), 0, np.array(mask.shape[::-1])-1).T
        return array[y, x]
    outside = sample(cv2.distanceTransform(1-mask, cv2.DIST_L2, 5), pts)
    # The end sections have their own junction checks. Along the upright, a
    # short normal should have fabric on the inside and room on the outside.
    straddles = (sample(mask, pts-3*outward) == 1) & (sample(mask, pts+3*outward) == 0)
    return dict(outside=int(np.sum(outside > 1)), maximumSpillPx=float(outside.max()),
                failedBoundaryStations=int(np.sum(~straddles[1:-1])))


def verify_owner(rgb, observation, polygon, route):
    primary = arm_mask(rgb.shape, polygon)
    priors = {"square": primary}
    for prompt in ("armrest", "front face of sofa arm"):
        best = None
        best_iou = .70
        for instance in observation["masks"].get(prompt, []):
            mask = arm_mask(rgb.shape, instance["points"])
            iou = np.sum(mask & primary) / np.sum(mask | primary)
            if iou >= best_iou:
                best_iou, best = iou, mask
        if best is None:
            return None, {"reason": "The photographed arm lacks a matching arm-face mask."}
        priors[prompt] = best
    checks = {}
    selected = None
    for name, mask in priors.items():
        for shift in ((0, -2, 2) if name == "square" else (0,)):
            owner = texture_owner(rgb, mask, shift)
            if owner is None:
                return None, {"reason": "The upholstery could not be separated from the room."}
            score = route_support(owner, route)
            checks[f"{name}/{shift}"] = score
            if score["outside"] > 2 or score["failedBoundaryStations"] > 2:
                return None, dict(reason="The proposed C2 does not consistently follow the photographed arm boundary.",
                                  fits=checks)
            if name == "square" and shift == 0:
                selected = owner
    return selected, dict(reason="The photographed edge is stable across the arm and face mask fits.", fits=checks)
