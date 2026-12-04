"""Verify a transverse rolled-cap proposal against the piping and its two uprights."""
import cv2
import numpy as np


def trace_ridge(response):
    """Find a continuous ridge with at most one pixel of vertical drift per column."""
    rows, columns = response.shape
    index = np.arange(rows)
    total = np.clip(response[:, 0], 0, 32)
    parent = np.zeros((rows, columns), np.int32)
    for column in range(1, columns):
        padded = np.pad(total, 1, constant_values=-np.inf)
        scores = np.stack((padded[:-2] - 2, total, padded[2:] - 2))
        previous = scores.argmax(axis=0)
        parent[:, column] = index + previous - 1
        total = scores[previous, index] + np.clip(response[:, column], 0, 32)
    route = np.empty(columns, np.int32)
    route[-1] = total.argmax()
    for column in range(columns - 1, 0, -1):
        route[column - 1] = parent[route[column], column]
    return route


def _junction(gray, lines, seed_x, span, seam_y):
    candidates = []
    for pair in lines:
        top, end = pair[np.argsort(pair[:, 1])]
        dx, dy = end - top
        if dy < max(5, .21 * span) or abs(dx) > .8 * dy:
            continue
        if abs(end[0] - seed_x) > .19 * span:
            continue
        gap = seam_y(end[0]) - end[1]
        if not -1.5 <= gap <= max(3, .085 * span):
            continue
        x = end[0] + dx / dy * gap
        y = seam_y(x)
        cost = abs(gap) + .15 * abs(x - seed_x)
        candidates.append((cost, x, y, dx / dy))
    if not candidates:
        return None
    candidates.sort()
    best = np.array(candidates[0][1:3])
    for cost, x, y, _ in candidates[1:]:
        if cost - candidates[0][0] > 1:
            break
        if np.linalg.norm(best - [x, y]) > max(3, .065 * span):
            return None
    # A welt may show both flanks of one upright. Use their center when the
    # two measured endings fall within one piping width of each other.
    close = [point for point in candidates if np.linalg.norm(best-point[1:3]) <= 3
             and point[0] <= candidates[0][0] + 2.5]
    x, y, slope = np.mean(close, axis=0)[1:]
    # An edge detector can land on either side of a dark stitching groove.
    # Recenter on a trough only when both lips are visible up the wall.
    heights = np.linspace(-min(16, .30*span), -3, 11).astype(np.float32)
    offsets = np.linspace(-2, 2, 17, dtype=np.float32)
    xm = (x + slope*heights[:, None] + offsets).astype(np.float32)
    ym = np.broadcast_to((y+heights)[:, None], xm.shape).astype(np.float32)
    left, center, right = (cv2.remap(gray, xm + dx, ym, cv2.INTER_LINEAR).astype(float)
                           for dx in (-2, 0, 2))
    groove = np.quantile(np.minimum(left-center, right-center), .25, axis=0)
    deepest = groove.argmax()
    if 0 < deepest < len(offsets)-1 and groove[deepest] >= 15:
        x += offsets[deepest]
    return np.array([x, seam_y(x)])


def verify_transverse_welt(rgb, ends):
    """Return unchanged, unresolved, or a photographed welt between two wall contacts."""
    ends = np.asarray(ends, dtype=float)
    right_cap = ends[:, 0].mean() > rgb.shape[1] / 2
    if right_cap:
        ends = ends.copy()
        ends[:, 0] = rgb.shape[1] - 1 - ends[:, 0]
        rgb = np.ascontiguousarray(rgb[:, ::-1])
    status, path = _verify_left_cap(rgb, ends)
    if right_cap and path is not None:
        path[:, 0] = rgb.shape[1] - 1 - path[:, 0]
        path = path[::-1]
    return status, path


def _verify_left_cap(rgb, ends):
    a, b = np.asarray(sorted(ends, key=lambda point: point[0]), dtype=float)
    span = b[0] - a[0]
    if span < 16:
        return "unresolved", None
    xs = np.arange(np.ceil(a[0]), np.floor(b[0]) + 1)
    t = (xs - xs[0]) / np.ptp(xs)
    ys = np.interp(xs, [a[0], b[0]], [a[1], b[1]])
    radius = min(16, max(5, round(.19 * span)))
    offsets = np.arange(-radius, radius + 1)
    h, w = rgb.shape[:2]
    if xs.min() < 0 or xs.max() >= w or ys.min() < radius + 4 or ys.max() >= h - radius - 4:
        return "unresolved", None
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    smooth = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), .8)
    ym = (ys + offsets[:, None]).astype(np.float32)
    xm = np.broadcast_to(xs, ym.shape).astype(np.float32)
    center, above, below = (cv2.remap(smooth, xm, ym + dy, cv2.INTER_LINEAR) for dy in (0, -2.5, 2.5))
    middle = (t >= .15) & (t <= .85)
    # A blurred or covered tape can have a strong edge elsewhere in the strip.
    # Require some local boundary at both ends and along the proposed crossing.
    local_contrast = np.max(abs(above - below)[radius-2:radius+3], axis=0)
    if any(np.median(chunk) < 4 for chunk in np.array_split(local_contrast, 7)):
        return "unresolved", None
    for response in (np.minimum(center - above, center - below), np.minimum(above - center, below - center)):
        row = trace_ridge(response)
        strength = response[row, np.arange(len(xs))]
        active = middle & (strength > 5)
        if active.sum() < .70 * middle.sum() or np.median(strength[middle]) < 10:
            continue
        # Fit across the interior where a cap meets the apron. Junctions are
        # independently located on upright edges and never supplied by this fit.
        coefficients = np.polyfit(t[active], ys[active] + offsets[row[active]], 2)
        residual = ys[active] + offsets[row[active]] - np.polyval(coefficients, t[active])
        if np.sqrt(np.mean(residual ** 2)) > 1 or abs(coefficients[0])/4 < max(2, .055 * span):
            continue
        fitted = np.polyval(coefficients, t)
        if np.min(np.abs((fitted - ys)[[0, -1]])) < max(2, .05 * span):
            continue
        if np.median(np.abs((fitted - ys)[middle])) > .10 * span:
            continue
        def seam_y(x):
            return np.polyval(coefficients, (x - xs[0]) / np.ptp(xs))

        x0, x1 = max(0, int(a[0] - span)), min(w, int(b[0] + span) + 1)
        y0, y1 = max(0, int(min(ys) - span)), min(h, int(max(ys) + radius + 6))
        detected = cv2.createLineSegmentDetector().detect(gray[y0:y1, x0:x1])[0]
        if detected is None:
            return "unresolved", None
        walls = detected.reshape(-1, 2, 2) + [x0, y0]
        left, right = (_junction(gray, walls, point[0], span, seam_y) for point in (a, b))
        if left is None or right is None:
            return "unresolved", None
        stations = np.linspace(left[0], right[0], max(3, round(right[0] - left[0]) + 1))
        path = np.column_stack((stations, seam_y(stations)))
        # Recheck the curve against actual pixels after fitting, including its
        # ends. A fitted arc must never bridge a disappearing welt.
        sample_y = np.rint(seam_y(xs) - ys).astype(int) + radius
        if sample_y.min() < 0 or sample_y.max() >= len(offsets):
            return "unresolved", None
        support = response[sample_y, np.arange(len(xs))]
        inside = (xs >= left[0]) & (xs <= right[0])
        if inside.sum() < 12:
            return "unresolved", None
        ridge_sections = np.array([np.median(chunk) for chunk in np.array_split(support[inside], 7)])
        gradient = abs(above - below)
        ix = np.arange(len(xs))
        flank = np.maximum.reduce([gradient[np.clip(sample_y+j, 0, 2*radius), ix] for j in (-1, 0, 1)])
        # At a junction the raised welt may turn into a single crease. Require
        # its transverse edge throughout, and an actual ridge reaching one end.
        if (max(ridge_sections[[0, -1]]) < 4 or np.sum(ridge_sections > 4) < 5
                or any(np.median(chunk) < 5 for chunk in np.array_split(flank[inside], 7))):
            return "unresolved", None
        return "supported", path
    sections = np.array([np.median(chunk) for chunk in np.array_split((above - below)[radius], 7)])
    consistent = max(np.min(sections), np.min(-sections)) >= 3
    return ("unchanged" if consistent else "unresolved"), None
