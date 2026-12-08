"""Identify a pair of tapered slab walls that continue to the upholstered apron."""
import cv2
import numpy as np


def _wall_slope(gray, polygon, side):
    h, w = gray.shape
    p = np.clip(np.asarray(polygon, dtype=np.int32), [0, 0], [w-1, h-1]).astype(np.int32)
    x, y, width, height = cv2.boundingRect(p)
    if height < 50 or width < 6:
        return None
    mask = np.zeros((height, width), np.uint8)
    cv2.fillPoly(mask, [p-np.array([x, y], dtype=np.int32)], 1)
    present = mask.any(axis=1)
    ys = y + np.flatnonzero(present)
    outward = mask if side < 0 else mask[:, ::-1]
    offset = outward[present].argmax(axis=1)
    wall = side*(x + (offset if side < 0 else width-1-offset))
    top = ys[wall.argmax()]
    foot = np.percentile(ys, 98)
    span = foot - top
    if span < .56*len(ys):
        return None
    central = (ys > top+.10*span) & (ys < foot-.10*span)
    if central.sum() < 20:
        return None
    slope, intercept = np.polyfit(ys[central], wall[central], 1)
    residual = np.quantile(abs(wall[central]-slope*ys[central]-intercept), .95)
    if not .085 < -slope < .38 or residual > .022*span:
        return None

    # Check for a genuine fabric/background transition throughout the fit.
    stations = np.linspace(top+.12*span, foot-.08*span, 41)
    xs = (slope*stations+intercept)[:, None]*side + np.linspace(-.025, .025, 21)*span
    rows = np.rint(stations).astype(int)[:, None]
    def bank(shift):
        cols = np.clip(np.rint(xs+shift).astype(int), 0, w-1)
        return gray[rows, cols]
    contrast = abs(bank(.014*span)-bank(-.014*span))
    if np.quantile(contrast.max(axis=1), .12) < 10:
        return None
    return float(-slope)


def paired_slab_walls(rgb, detections):
    """Both side walls must slope inward to the same apron with similar perspective."""
    width = rgb.shape[1]
    bases = [p for cls, confidence, p in detections if cls == 3 and confidence > .55
             and np.ptp(p[:, 0]) > .36*width and p[:, 0].min() < width/2 < p[:, 0].max()]
    if not bases:
        return False
    hem = max(np.quantile(p[:, 1], .95) for p in bases)
    arms = [p for cls, confidence, p in detections if cls in (0, 1) and confidence > .55
            and abs(np.quantile(p[:, 1], .95)-hem) < .22*np.ptp(p[:, 1])]
    if len(arms) != 2:
        return False
    arms.sort(key=lambda p: np.median(p[:, 0]))
    if not np.median(arms[0][:, 0]) < width/2 < np.median(arms[1][:, 0]):
        return False
    gray = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32), (0, 0), .8)
    left = _wall_slope(gray, arms[0], -1)
    right = _wall_slope(gray, arms[1], 1)
    return left is not None and right is not None and abs(left-right) < .10
