"""Refine one selected cushion mask within its photographic uncertainty band."""
import cv2
import numpy as np


def owned_outline(rgb, size, bbox, owner, radius=5):
    # Only the narrow band on the selected instance can change membership.
    # The crop includes known background on every available side.
    lo = np.maximum(0, np.floor(owner.min(axis=0)).astype(int)-12)
    hi = np.minimum(size, np.ceil(owner.max(axis=0)).astype(int)+13)
    if np.min(hi-lo) < 32:
        return None
    x, y = lo
    crop = rgb[y:hi[1], x:hi[0]]
    mask = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(owner-lo)], 1)
    diameter = 2 * radius + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (diameter, diameter))
    core = cv2.erode(mask, kernel)
    band = cv2.dilate(mask, kernel)
    region = np.where(core, cv2.GC_FGD, np.where(mask, cv2.GC_PR_FGD,
                      np.where(band, cv2.GC_PR_BGD, cv2.GC_BGD))).astype(np.uint8)
    if not core.any() or not np.any(region == cv2.GC_BGD):
        return None
    cv2.grabCut(crop, region, None, None, None, 3, cv2.GC_INIT_WITH_MASK)
    contours, _ = cv2.findContours(region % 2, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return None
    poly = max(contours, key=cv2.contourArea).reshape(-1, 2) + lo
    low, high = poly.min(axis=0), poly.max(axis=0)
    if ((low < 2).any() or (high >= size-2).any()
            or np.max(np.abs((np.stack([low, high])-bbox)/size)) > .06):
        return None

    return poly
