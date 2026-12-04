"""Reject an inner-arm A1 span on a visibly wider, raised fixed back."""
import cv2
import numpy as np


def stops_inside_raised_back(size, detections, ends):
    """Both shoulders must contradict the proposed outer back width."""
    ends = np.asarray(ends, dtype=float) * size
    if not np.isfinite(ends).all() or (ends < 0).any() or (ends >= size).any():
        return False
    ends = ends[np.argsort(ends[:, 0])]
    span = ends[1, 0] - ends[0, 0]
    width, height = size
    if span < .16 * width:
        return False
    center_x, center_y = np.rint(ends.mean(axis=0)).astype(int)
    if center_x >= width or center_y >= height:
        return False

    arms = [[], []]
    backs = []
    for cls, confidence, points in detections:
        if cls not in (0, 1, 3) or confidence < .45 or len(points) < 3:
            continue
        polygon = np.asarray(points, np.float32)
        if cls in (0, 1):
            arms[int(cls)].append(polygon)
        elif cv2.pointPolygonTest(polygon, (float(center_x), float(center_y)), False) >= 0:
            mask = np.zeros((height, width), np.uint8)
            cv2.fillPoly(mask, [np.rint(polygon).astype(np.int32)], 1)
            backs.append(mask)
    if len(backs) != 1 or any(len(side) != 1 for side in arms):
        return False
    back = backs[0]
    spine = np.flatnonzero(back[:, center_x])
    if len(spine) < 2 or np.ptp(spine) <= .10 * height:
        return False

    for side, (x, y) in enumerate(ends):
        arm = arms[side][0]
        crest = arm[:, 1].min()
        if (crest - spine[0] < .15 * np.ptp(spine) or abs(y - crest) > .07 * span
                or cv2.pointPolygonTest(arm, (x, y), True) < -.025 * span):
            return False
        # Immediately above the crown, a connected band of this same back face
        # must continue past the returned endpoint by more than mask uncertainty.
        outward_x = round(x + (1 if side else -1) * max(3, .02 * span))
        top = max(0, round(y - .045 * span))
        bottom = round(y - .01 * span)
        if not 0 <= outward_x < width or bottom - top < 3:
            return False
        left, right = sorted((center_x, outward_x))
        band = back[top:bottom, left:right + 1]
        if np.mean(band.all(axis=1)) < .75:
            return False
    return True
