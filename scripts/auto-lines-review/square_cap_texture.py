"""Locate a continuous fabric/room transition beside an already corroborated C2."""
import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d


def texture_wall(rgb, seed, owner_polygon):
    """Return a photo-supported wall for inspection and its unmodified mask spill."""
    path = np.asarray(seed, dtype=float)
    if len(path) < 8:
        return None
    # Supersample a small working-photo crop for subpixel profile integration.
    # This is the same exposure and does not add independent photographic detail.
    size = np.asarray(rgb.shape[1::-1])
    low = np.maximum(np.floor(path.min(axis=0) - 20).astype(int), 0)
    high = np.minimum(np.ceil(path.max(axis=0) + 20).astype(int), size)
    scale = 4
    crop = cv2.resize(rgb[low[1]:high[1], low[0]:high[0]], None, fx=scale, fy=scale,
                      interpolation=cv2.INTER_CUBIC)
    lab = cv2.cvtColor(crop, cv2.COLOR_RGB2LAB).astype(np.float32)
    luma = lab[:, :, 0]
    features = list(cv2.split(lab))
    for sigma in (.7, 2):
        energy = np.abs(luma - cv2.GaussianBlur(luma, (0, 0), sigma))
        features.append(cv2.GaussianBlur(energy, (0, 0), scale * .6))
    tangent = np.gradient(path, axis=0)
    lengths = np.linalg.norm(tangent, axis=1)
    if np.any(lengths < 1e-6):
        return None
    normal = np.column_stack((tangent[:, 1], -tangent[:, 0])) / lengths[:, None]
    offsets = np.arange(-8, 8.01, .25)
    grid = ((path - low + .5) * scale - .5)[:, None] + scale * offsets[None, :, None] * normal[:, None]
    x, y = np.moveaxis(grid.astype(np.float32), -1, 0)
    if x.min() < 0 or y.min() < 0 or x.max() >= crop.shape[1]-1 or y.max() >= crop.shape[0]-1:
        return None
    strips = np.stack([cv2.remap(f, x, y, cv2.INTER_LINEAR) for f in features], axis=-1)
    crossings = []
    for sigma in (1.5, 3):
        bands = gaussian_filter1d(strips, sigma=sigma, axis=0)
        left, right = bands[:, offsets < -5], bands[:, offsets > 5]
        spread = np.maximum(1, np.maximum(left.std(axis=1), right.std(axis=1)))
        cloth = left.mean(axis=1)
        direction = (right.mean(axis=1) - cloth) / spread
        separation = np.linalg.norm(direction, axis=1)
        if np.any(separation < 3):
            return None
        progress = np.sum((bands - cloth[:, None]) / spread[:, None] * direction[:, None], axis=-1)
        progress /= separation[:, None] ** 2
        positions = []
        for row in progress:
            candidates = np.flatnonzero((row[:-1] < .5) & (row[1:] >= .5))
            valid = []
            for j in candidates:
                pos = offsets[j]
                if abs(pos) >= 4:
                    continue
                inside = row[(offsets > pos - 3) & (offsets < pos - 1)]
                outside = row[(offsets < pos + 3) & (offsets > pos + 1)]
                if np.quantile(inside, .75) < .45 and np.quantile(outside, .25) > .55:
                    valid.append(pos + .25 * (.5 - row[j]) / (row[j+1] - row[j]))
            if len(valid) != 1:
                return None
            positions.append(valid[0])
        crossings.append(np.asarray(positions))
    if np.any(np.abs(crossings[0] - crossings[1]) >= 1):
        return None
    # Each junction was located separately. Keep the tips and blend through the
    # first few neighboring samples so a transverse correction cannot move them.
    rows = np.arange(len(path))
    shift = np.mean(crossings, axis=0) * np.clip(np.minimum(rows, rows[::-1]) / 4, 0, 1)
    route = path + shift[:, None] * normal
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.rint(owner_polygon).astype(np.int32)], 1)
    dist = cv2.distanceTransform(1 - mask, cv2.DIST_L2, 5)
    arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(route, axis=0), axis=1))]
    samples = np.column_stack([np.interp(np.linspace(0, arc[-1], 101), arc, c) for c in route.T])
    px = np.rint(samples).astype(int)
    spill = dist[px[:, 1], px[:, 0]]
    return route, dict(method="continuous-material-transition", supportedRows=len(route),
                       sampleCount=len(px), outsideByMoreThanOnePx=int(np.sum(spill > 1)),
                       maximumSpillPx=float(spill.max()))
