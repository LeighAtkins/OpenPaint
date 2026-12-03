"""Recognize rising shoulders that change the printed meaning of square-arm measurements."""

import cv2
import numpy as np


def _stations(points, count):
    lengths = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    distances = np.linspace(0, lengths[-1], count)
    return np.column_stack([np.interp(distances, lengths, axis) for axis in points.T])


def _bend(points):
    p = _stations(points, 61)
    chord = p[-1] - p[0]
    length = np.linalg.norm(chord)
    if length < 1:
        return 0., 0.
    normal = chord[[1, 0]] * [1, -1] / length
    bow = np.abs((p[5:-5] - p[0]) @ normal).max() / length
    first, last = p[20] - p[4], p[-5] - p[-21]
    product = np.linalg.norm(first) * np.linalg.norm(last)
    turn = np.degrees(np.arccos(np.clip(first @ last / product, -1, 1))) if product > 0 else 0.
    return bow, turn


def _upper_outline(detections, crest, nose, across, down, reach):
    samples = _stations(crest, 25)
    owners = []
    for cls, confidence, polygon in detections:
        if cls not in (0, 1) or confidence < .45 or len(polygon) < 3:
            continue
        polygon = np.asarray(polygon, dtype=np.float32)
        supported = [cv2.pointPolygonTest(polygon, tuple(p), True) > -4 for p in samples]
        if np.mean(supported) > .86:
            owners.append((confidence, polygon))
    if not owners:
        return None
    _, owner = max(owners, key=lambda item: item[0])
    # Work in the arm's photographed axes. Camera roll and left/right
    # mirroring must not change which polygon edge represents the skyline.
    x = (owner - nose) @ across
    y = (owner - nose) @ down
    next_x, next_y = np.roll(x, -1), np.roll(y, -1)
    profile = []
    for station in np.linspace(.06, .93, 51) * reach:
        hits = ((x <= station) & (station < next_x)) | ((next_x <= station) & (station < x))
        if not hits.any():
            return None
        crossing = y[hits] + (station - x[hits]) * (next_y[hits] - y[hits]) / (next_x[hits] - x[hits])
        profile.append(nose + station * across + crossing.min() * down)
    return _stations(np.asarray(profile), 61)


def _visible_outline(rgb, profile, span):
    # A single offset registers the entire approximate mask edge to the photo.
    # Sample both sides of that edge in five independent intervals.
    sigma = min(2.5, max(.7, .004 * span))
    radius = max(2, .048 * span)
    spread = max(2, .018 * span)
    pad = int(np.ceil(radius + spread + 4 * sigma)) + 2
    h, w = rgb.shape[:2]
    x, y = np.maximum(0, np.floor(profile.min(0)).astype(int) - pad)
    right, bottom = np.minimum([w, h], np.ceil(profile.max(0)).astype(int) + pad + 1)
    if right <= x or bottom <= y:
        return False
    lab = cv2.cvtColor(rgb[y:bottom, x:right], cv2.COLOR_RGB2LAB).astype(np.float32)
    lab = cv2.GaussianBlur(lab, (0, 0), sigma)
    tangent = np.gradient(profile, axis=0)
    normal = tangent[:, ::-1] * [1, -1]
    normal /= np.maximum(.01, np.linalg.norm(normal, axis=1)[:, None])

    def sample(offset):
        p = (profile + offset * normal - [x, y]).astype(np.float32)
        return cv2.remap(lab, p[:, 0, None], p[:, 1, None], cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REPLICATE)[:, 0]

    best_score, visible = -np.inf, 0
    for offset in np.linspace(-radius, radius, 17):
        contrast = np.linalg.norm(sample(offset + spread) - sample(offset - spread), axis=1)
        bands = np.asarray([np.median(arc) for arc in np.array_split(contrast, 5)])
        score = np.quantile(bands, .25) - .4 * abs(offset)
        if score > best_score:
            best_score, visible = score, np.count_nonzero(bands > 10)
    return visible >= 4


def ambiguous_square_b2(rgb, b1_points, b2_points, detections):
    """Return whether the photographed shoulder makes the square-front arm labels ambiguous.

    Both routes are in working-image pixels, from the rear to the cap. A False
    result preserves the prior decision. This test cannot locate the sloped
    guide's shorter depth section or distinguish its short-back and high-back widths.
    """
    deck, crest = np.asarray(b1_points, dtype=float), np.asarray(b2_points, dtype=float)
    if any(p.ndim != 2 or p.shape[1] != 2 or len(p) < 2 or not np.isfinite(p).all() for p in (deck, crest)):
        return False
    rear, nose = crest[[0, -1]]
    if np.linalg.norm(deck[0] - rear) > np.linalg.norm(deck[-1] - rear) and np.linalg.norm(deck[-1] - nose) > np.linalg.norm(deck[0] - nose):
        deck = deck[::-1]
    cap = deck[-1] - nose
    front_height = np.linalg.norm(cap)
    span = np.linalg.norm(rear - nose)
    if front_height < 14 or span < 25:
        return False
    height_ratio = np.linalg.norm(deck[0] - rear) / front_height
    path_bend, path_turn = _bend(crest)
    taller_rear = height_ratio >= 1.2 and path_bend >= .05
    strong_curve = height_ratio >= .90 and path_bend >= .12 and path_turn >= 25
    if not (taller_rear or strong_curve):
        return False
    down = cap / front_height
    across = down[[1, 0]] * [1, -1]
    if (rear - nose) @ across < 0:
        across = -across
    reach = (rear - nose) @ across
    if reach < .26 * span:
        return False
    profile = _upper_outline(detections, crest, nose, across, down, reach)
    if profile is None:
        return False
    profile_bend, profile_turn = _bend(profile)
    first, last = profile[19] - profile[5], profile[-6] - profile[-20]
    if min(np.linalg.norm(first), np.linalg.norm(last)) < .01:
        return False
    upward_turn = (first / np.linalg.norm(first) - last / np.linalg.norm(last)) @ down
    rising = ((taller_rear and profile_bend >= .05 and upward_turn > .20)
              or (strong_curve and profile_turn >= 30 and upward_turn > .25))
    return bool(rising and _visible_outline(rgb, profile, span))
