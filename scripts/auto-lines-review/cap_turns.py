"""Follow a continuous lower cap edge into both uprights in working pixels."""
import cv2
import numpy as np


def _half(contour, start, direction, side, center, tip, span):
    # Read the photographed contour outwards from the middle of the cap.
    index = (start + direction * np.arange(min(len(contour), round(1.6 * span)))) % len(contour)
    path = contour[index]
    distances = np.r_[0., np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    stations = np.arange(0., distances[-1], 1.)
    if len(stations) < span * .5:
        return None
    points = np.array([np.interp(stations, distances, col) for col in path.T]).T
    reach = (points[:, 0] - center[0]) * side
    upright = np.flatnonzero((abs(points[:, 0] - tip[0]) < .20 * span) &
                             (points[:, 1] < tip[1] - .16 * span))
    if not len(upright):
        return None
    stop = upright[0]
    if np.min(np.diff(reach[:stop + 1]), initial=0) < -.75:
        return None
    # The junction is where local travel turns from predominantly across
    # the cap to predominantly up its wall. Average the tangent over a
    # short arc to avoid firing on a single stair-step in a pixel edge.
    radius = max(3, round(.045 * span))
    indices = np.arange(radius, stop - radius + 1)
    tangent = points[indices + radius] - points[indices - radius]
    rising = -tangent[:, 1] > side * tangent[:, 0]
    turns = indices[rising & (abs(points[indices, 0] - tip[0]) < .16 * span)]
    if not len(turns):
        return None
    end = turns[0]
    if stop <= end or np.mean(rising[indices >= end]) < .8:
        return None
    return points[:end + 1]


def _boundary(gray, ends, sigma):
    a, b = ends
    span = b[0] - a[0]
    center = (a + b) / 2
    blurred = cv2.GaussianBlur(gray, (0, 0), sigma)
    edges = cv2.Canny(blurred, 14, 35, L2gradient=True)
    candidates = []
    for contour in cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)[0]:
        contour = contour[:, 0].astype(float)
        if len(contour) < span or np.ptp(contour[:, 0]) < .8 * span:
            continue
        offset = np.linalg.norm(contour - center, axis=1)
        starts = np.flatnonzero((contour[:, 0] == round(center[0])) &
                                (offset <= max(3, .06 * span)))
        for start in starts:
            for direction in (-1, 1):
                left = _half(contour, start, direction, -1, center, a, span)
                right = _half(contour, start, -direction, 1, center, b, span)
                if left is None or right is None:
                    continue
                path = np.vstack((left[::-1], right[1:]))
                candidates.append((offset[start], path))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    best = candidates[0][1]
    if any(np.linalg.norm(p[[0, -1]] - best[[0, -1]], axis=1).max() > 3 for _, p in candidates):
        return None
    return best


def rolled_base_turns(rgb, ends):
    """Require a continuous cap boundary at two scales and a dark seam along it."""
    h, w = rgb.shape[:2]
    ends = np.array(sorted(ends, key=lambda p: p[0]), dtype=float)
    span = ends[1, 0] - ends[0, 0]
    if span < 20 or abs(np.diff(ends[:, 1])[0]) > .35 * span:
        return None
    x0, y0 = np.maximum(0, np.floor(ends.min(axis=0) - .45 * span)).astype(int)
    x1, y1 = np.minimum([w, h], np.ceil(ends.max(axis=0) + .45 * span)).astype(int)
    gray = cv2.cvtColor(rgb[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
    tips = ends - [x0, y0]
    paths = [_boundary(gray, tips, sigma) for sigma in (1., 2.)]
    if any(p is None for p in paths):
        return None
    fine, coarse = paths
    if np.max(np.linalg.norm(fine[[0, -1]] - coarse[[0, -1]], axis=1)) > max(3, .04 * span):
        return None
    # The Canny edge is on the lower lip. Locate the dark piping between
    # the two fabric panels independently at every station.
    xs = np.linspace(fine[0, 0], fine[-1, 0], round(span) + 1)
    ys = np.interp(xs, fine[:, 0], fine[:, 1])
    if np.max(abs(ys-np.interp(xs, coarse[:, 0], coarse[:, 1]))) > max(3, .04*span):
        return None
    offsets = np.arange(-3.5, 3.51, .5)[:, None]
    xm = np.broadcast_to(xs, (len(offsets), len(xs))).astype('f')
    ym = (ys + offsets).astype('f')
    smooth = cv2.GaussianBlur(gray.astype('f'), (0, 0), .8)
    up, middle, down = [cv2.remap(smooth, xm, ym+dy, cv2.INTER_LINEAR) for dy in (-3, 0, 3)]
    strength = (up + down) * .5 - middle
    indices = strength.argmax(axis=0)
    signal = strength[indices, np.arange(len(xs))]
    if min(np.quantile(chunk, .25) for chunk in np.array_split(signal, 9)) < 6:
        return None
    trough = ys + offsets[indices, 0]
    ys = cv2.GaussianBlur(trough[None, :], (0, 0), 1.2)[0]
    return np.column_stack((xs + x0, ys + y0))
