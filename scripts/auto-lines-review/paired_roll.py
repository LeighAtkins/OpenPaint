"""Recognize a rolled front cap from two visible fabric noses and their returning outlines."""
import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d

def _outer_nose(image, polygon):
    height, width = image.shape[:2]
    x0, y0 = polygon.min(axis=0)
    x1, y1 = polygon.max(axis=0)
    arm_width, arm_height = x1 - x0, y1 - y0
    if arm_width < 12 or arm_height < 24:
        return None
    mask = np.zeros((height, width), np.uint8)
    cv2.fillPoly(mask, [polygon.round().astype(np.int32)], 1)
    low = max(0, int(np.ceil(y0 + .08 * arm_height)))
    high = min(height - 1, int(y0 + .98 * arm_height))
    if low >= high:
        return None
    rows = np.arange(low, high + 1)
    exterior = np.argmax(mask[rows], axis=1)
    radius = max(3, .055 * arm_width)
    step = max(.75, arm_width / 170)
    offsets = np.arange(-radius, radius + .5 * step, step)
    cols = np.clip(np.rint(exterior[:, None] + offsets).astype(int), 0, width - 1)
    smooth = cv2.GaussianBlur(image, (0, 0), max(.85, .005 * arm_width))
    lab = cv2.cvtColor(smooth, cv2.COLOR_RGB2LAB).astype(np.float32)
    contrast = np.linalg.norm(cv2.Sobel(lab, cv2.CV_32F, 1, 0, ksize=3), axis=2)
    sampled = contrast[rows[:, None], cols]
    cost = -np.minimum(1, sampled / 85) + .22 * (offsets / radius) ** 2

    # Follow the same vertical material boundary through small mask registration errors.
    loss = cost[0].copy()
    predecessor = np.empty_like(cost, dtype=int)
    for j in range(1, len(rows)):
        travel = abs(exterior[j] - exterior[j - 1] + offsets[:, None] - offsets[None, :])
        energy = loss + (.22 / max(1, .009 * arm_width)) * travel
        predecessor[j] = energy.argmin(axis=1)
        loss = cost[j] + energy[np.arange(len(offsets)), predecessor[j]]
    selected = np.empty(len(rows), dtype=int)
    selected[-1] = loss.argmin()
    for j in range(len(rows) - 1, 0, -1):
        selected[j - 1] = predecessor[j, selected[j]]
    edge = gaussian_filter1d(cols[np.arange(len(rows)), selected].astype(float), max(1, .008 * arm_height))
    signal = sampled[np.arange(len(rows)), selected]
    zone = (rows >= y0 + .12 * arm_height) & (rows <= y0 + .70 * arm_height)
    if not np.any(zone):
        return None
    widest = np.median(rows[zone & (edge <= edge[zone].min() + .017 * arm_width)])
    levels = widest + np.array([0, .10, .20, .30, .40]) * arm_height
    if levels[-1] > high:
        return None
    x = np.interp(levels, rows, edge)
    # Both intervals have the same length. A straight splayed wall has equal setbacks.
    upper_inset = (x[2] - x[0]) / arm_width
    difference = (2 * x[2] - x[0] - x[4]) / arm_width
    quality = signal[(rows >= widest) & (rows <= levels[-1])]
    if min(x) <= 1.5 or np.mean(quality >= 24) < .80 or upper_inset < .10 or difference < .04:
        return None
    return widest, arm_width

def _distances(crop):
    gray = cv2.GaussianBlur(cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY), (0, 0), .8)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    tangent = (np.arctan2(gy, gx) + np.pi / 2) % np.pi
    edges = cv2.Canny(gray, 18, 48) > 0
    maps = []
    for i in range(12):
        aligned = abs(np.cos(tangent - i * np.pi / 12)) >= np.cos(np.deg2rad(24))
        maps.append(cv2.distanceTransform((~(aligned & edges)).astype(np.uint8), cv2.DIST_L2, 3))
    return np.asarray(maps)

def _crown_agrees(image, poly, nose):
    hh, ww = image.shape[:2]
    x0, y0 = poly.min(axis=0)
    x1, y1 = poly.max(axis=0)
    width, height = x1 - x0, y1 - y0
    scale = 112 / width
    left, top = int(max(0, x0 - .12 * width)), int(max(0, y0 - .08 * height))
    right, bottom = int(min(ww, x1 + .08 * width)), int(min(hh, y1 + .08 * height))
    crop = cv2.resize(image[top:bottom, left:right], None, fx=scale, fy=scale,
                      interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    p = (poly - [left, top]) * scale
    mask = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillPoly(mask, [p.round().astype(np.int32)], 1)
    outside = np.argmax(mask, axis=1)
    sy = np.arange(p[:, 1].min() + .08 * height * scale, p[:, 1].min() + .73 * height * scale, 2.6)
    sy = sy[mask.max(axis=1)[np.rint(sy).astype(int)] > 0]
    sy = sy[outside[np.rint(sy).astype(int)] < p[:, 0].min() + 16]
    maps = _distances(crop)
    angle = np.linspace(np.pi + .06, 2 * np.pi - .44, 29)
    width_grid, rise, tilt = np.meshgrid(np.arange(20, 78, 5), np.arange(.24, .76, .08), np.arange(-.45, .60, .15), indexing='ij')
    width_grid = width_grid.ravel()[:, None]
    x = .5 * width_grid * (1 + np.cos(angle))
    y = rise.ravel()[:, None] * width_grid * np.sin(angle) + tilt.ravel()[:, None] * x
    direction = np.round(np.arctan2(np.gradient(y, axis=1), np.gradient(x, axis=1)) * 12 / np.pi).astype(int) % 12
    best, best_y = -1, None
    for y0 in sy:
        for dx in (-2.2, 0, 2.2):
            xi = np.rint(outside[round(y0)] + dx + x).astype(int)
            yi = np.rint(y0 + y).astype(int)
            valid = (xi >= 0) & (yi >= 0) & (xi < crop.shape[1]) & (yi < crop.shape[0])
            distance = maps[direction, yi.clip(0, crop.shape[0] - 1), xi.clip(0, crop.shape[1] - 1)]
            distance[~valid] = 20
            quality = np.exp(-.5 * (distance / 1.5) ** 2)
            segments = np.stack([s.mean(axis=1) for s in np.array_split(quality, 3, axis=1)], axis=1)
            scores = .6 * segments.min(axis=1) + .4 * segments.mean(axis=1)
            i = scores.argmax()
            if scores[i] > best:
                best = float(scores[i])
                best_y = (y0 + y[i, 0]) / scale + top
    return best >= .75 and abs(best_y - nose[0]) <= .18 * nose[1]

def paired_roll_noses(rgb, detections):
    """Return True only with registered rounded front-cap evidence on both arms."""
    arms = []
    for side in (0, 1):
        owners = [(conf, poly) for cls, conf, poly in detections if cls == side and conf >= .22]
        if not owners:
            return False
        poly = np.asarray(max(owners, key=lambda row: row[0])[1], dtype=float).reshape(-1, 2).copy()
        if len(poly) < 3 or not np.isfinite(poly).all():
            return False
        image = rgb
        if side:
            poly[:, 0] = rgb.shape[1] - 1 - poly[:, 0]
            image = rgb[:, ::-1]
        nose = _outer_nose(image, poly)
        if nose is None:
            return False
        arms.append((image, poly, nose))
    return all(_crown_agrees(*arm) for arm in arms)
