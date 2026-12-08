"""Resolve two parallel piping runs on a rolled cap above an upholstered apron."""
import cv2
import numpy as np


def _upper_cord(gray, outer, inner):
    span = inner[0] - outer[0]
    xs = np.arange(round(outer[0] + .08 * span), round(inner[0] - .06 * span))
    slope = (inner[1] - outer[1]) / span + np.linspace(-.14, .14, 25)
    radius = max(3, .1 * span)
    offsets = np.arange(-radius, radius + .25, .25)
    slopes, shifts = np.meshgrid(slope, offsets)
    center = (outer + inner) / 2
    ys = center[1] + shifts.reshape(-1, 1) + slopes.reshape(-1, 1) * (xs - center[0])
    if xs.min() < 0 or xs.max() >= gray.shape[1] or ys.min() < 2 or ys.max() >= gray.shape[0] - 2:
        return None
    xm = np.broadcast_to(xs, ys.shape).astype(np.float32)
    upper, crest, lower = [
        cv2.remap(gray, xm, (ys + dy).astype(np.float32), cv2.INTER_LINEAR)
        for dy in (-1.25, 0., 1.25)
    ]
    brightness = np.minimum(crest - upper, crest - lower)
    # Both cords must persist across the face, even over a printed motif.
    bands = [np.median(part, axis=1) for part in np.array_split(brightness, 5, axis=1)]
    score = np.min(bands, axis=0).reshape(slopes.shape)
    best = score.max(axis=1)
    peaks = 1 + np.flatnonzero((best[1:-1] > best[:-2]) & (best[1:-1] >= best[2:]) & (best[1:-1] > 4))
    if len(peaks) != 2:
        return None
    top, bottom = peaks
    if not 1.5 <= offsets[bottom] - offsets[top] <= 5 or best[top:bottom].min() > 0:
        return None
    m = slope[score[top].argmax()]
    if abs(m - slope[score[bottom].argmax()]) * span > 2:
        return None
    c = center[1] + offsets[top] - m * center[0]
    contenders = (score > .8 * best[top]) & (shifts < offsets[peaks].mean())
    for x in (outer[0], inner[0]):
        ys = center[1] + shifts[contenders] + slopes[contenders] * (x - center[0])
        if np.max(abs(ys - (m*x + c))) > 2:
            return None
    return m, c


def _exterior_continues(gray, junction, tilt, span):
    rows = np.linspace(-.50*span, -.14*span, 21).astype(np.float32)[:, None]
    shifts = np.arange(-8, 9, dtype=np.float32)[None, :]
    wx = (junction[0] + tilt*rows + shifts).astype(np.float32)
    wy = np.broadcast_to(junction[1] + rows, wx.shape).astype(np.float32)
    if wx.min() < 2 or wx.max() >= gray.shape[1]-2 or wy.min() < 0 or wy.max() >= gray.shape[0]:
        return False
    contrast = cv2.remap(gray, wx+2, wy, cv2.INTER_LINEAR) - cv2.remap(gray, wx-2, wy, cv2.INTER_LINEAR)
    support = np.maximum(np.quantile(contrast, .2, axis=0), np.quantile(-contrast, .2, axis=0))
    aligned = support[6:11].max()
    return aligned >= max(8, .8*support.max())


def upper_apron_contacts(rgb, ends):
    """Find the upper cord and both photographed wall contacts, outer wall on the left."""
    a, b = np.array(sorted(ends, key=lambda p: p[0]))
    span = b[0] - a[0]
    if span < 20 or abs(b[1] - a[1]) > .28*span:
        return None
    x0, y0 = np.maximum(0, np.rint(a - .9*span)).astype(int)
    x1, y1 = np.minimum(rgb.shape[1::-1], np.rint(b + .7*span)).astype(int)
    gray = cv2.cvtColor(rgb[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
    smooth = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), .6)
    ends = np.array([a, b]) - [x0, y0]
    cord = _upper_cord(smooth, *ends)
    if cord is None:
        return None
    segments = cv2.createLineSegmentDetector().detect(gray)[0]
    if segments is None:
        return None
    slope, intercept = cord
    contacts = []
    for side, tip in enumerate(ends):
        candidates = []
        for segment in segments.reshape(-1, 2, 2):
            top, bottom = segment[np.argsort(segment[:, 1])]
            dx, dy = bottom - top
            if dy < .15*span or abs(dx) > .6*dy:
                continue
            t = (slope*bottom[0] + intercept - bottom[1]) / (dy - slope*dx)
            point = bottom + t*np.array([dx, dy])
            gap = point[1] - bottom[1]
            distance = abs(point[0] - tip[0])
            if not -2 <= gap <= .11*span or distance >= .14*span:
                continue
            if side == 0 and not _exterior_continues(smooth, point, dx/dy, span):
                continue
            candidates.append((abs(gap) + .3*distance, point))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        cost, contact = candidates[0]
        if any(np.linalg.norm(other-contact) > 3 for s, other in candidates if s < cost+1.5):
            return None
        contacts.append(contact + [x0, y0])
    return np.array(contacts)
