"""Test whether the fitted tape enters a compact, photographically distinct material."""
import cv2
import numpy as np


def _boundary_is_distinct(lab, contour, minor_axis):
    ring = np.vstack((contour[:, 0], contour[0, 0]))
    arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(ring, axis=0), axis=1))]
    stations = np.linspace(0, arc[-1], 48, endpoint=False)
    points = np.column_stack([np.interp(stations, arc, v) for v in ring.T])
    tangent = np.roll(points, -2, axis=0) - np.roll(points, 2, axis=0)
    normal = tangent[:, [1, 0]] * [-1, 1]
    normal /= np.maximum(.1, np.linalg.norm(normal, axis=1, keepdims=True))
    spread = np.clip(.16 * minor_axis, 2, 4)

    def colors(direction):
        positions = np.float32(points + direction * spread * normal)[:, None]
        return cv2.remap(lab, positions, None, cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REPLICATE)[:, 0]

    difference = colors(1) - colors(-1)
    light_and_color = np.linalg.norm(difference, axis=1)
    chroma = np.linalg.norm(difference[:, 1:], axis=1)
    return np.quantile(light_and_color, .25) >= 12 and np.quantile(chroma, .25) >= 4


def crosses_stable_material(rgb, path):
    """Return True if a compact color region crosses the proposed C2 in working pixels."""
    path = np.asarray(path, dtype=float)
    if len(path) < 2:
        return False
    length = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    span = length[-1]
    if span < 15:
        return False
    stations = np.arange(0, span + .5, 1.)
    samples = np.column_stack([np.interp(stations, length, c) for c in path.T])
    low = np.maximum(0, np.floor(samples.min(0) - 35).astype(int))
    high = np.minimum(rgb.shape[1::-1], np.ceil(samples.max(0) + 36).astype(int))
    if (high - low < 10).any():
        return False
    crop = rgb[low[1]:high[1], low[0]:high[0]]
    height, width = crop.shape[:2]
    local = np.rint(samples - low).astype(int)
    lab = cv2.GaussianBlur(cv2.cvtColor(crop, cv2.COLOR_RGB2LAB).astype(np.float32), (0, 0), .85)
    light, a, b = cv2.split(cv2.GaussianBlur(lab, (0, 0), 1.2))
    # MSER finds connected regions stable across intensity thresholds. Looking
    # in chroma and brightness lets texture interrupt individual edge pixels.
    channels = (light, (a - 100) * 4, (b - 96) * 3,
                .55 * light + 1.1 * (b - 128), light - .9 * (b - 128))
    detector = cv2.MSER_create(4, 45, max(250, min(3100, int(.17 * span**2))), .37, .12)
    seen = set()
    for channel in channels:
        regions, boxes = detector.detectRegions(np.clip(channel, 0, 255).astype(np.uint8))
        for pixels, box in zip(regions, boxes):
            x, y, w, h = box
            minor = min(w, h)
            if minor < 9 or max(w, h) > min(3 * minor, 65, .40 * span + 8):
                continue
            if x < 3 or y < 3 or x + w > width - 3 or y + h > height - 3:
                continue
            if tuple(box) in seen or len(pixels) < .5 * w * h:
                continue
            within = local[(local[:, 0] >= x) & (local[:, 0] < x + w) &
                           (local[:, 1] >= y) & (local[:, 1] < y + h)]
            if not len(within):
                continue
            origin = np.array([x - 1, y - 1])
            mask = np.zeros((h + 2, w + 2), np.uint8)
            px, py = (pixels - origin).T
            mask[py, px] = 1
            sx, sy = (within - origin).T
            distance = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
            if distance[sy, sx].max() < min(2.3, .15 * minor):
                continue
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            contour = max(contours, key=cv2.contourArea)
            if cv2.contourArea(contour) < .78 * cv2.contourArea(cv2.convexHull(contour)):
                continue
            seen.add(tuple(box))
            if _boundary_is_distinct(lab, contour + origin, minor):
                return True
    return False
