"""Identify the arm on the upholstered deck when a loose component stands beside it."""

import cv2
import numpy as np
from rolled_welt import trace_ridge


def attached_pair(shape, detections, deck_ends):
    """Resolve competing arm detections by their contact with the same central panel."""
    h, w = shape[:2]
    deck_ends = np.array(sorted(deck_ends, key=lambda p: p[0]))
    span = np.ptp(deck_ends[:, 0])
    if span < 0.30 * w:
        return None
    arms = [
        [
            (i, np.asarray(p, np.float32))
            for i, (c, q, p) in enumerate(detections)
            if c == side and q >= 0.4
        ]
        for side in (0, 1)
    ]
    if not all(arms):
        return None
    panels = []
    for c, q, p in detections:
        if c not in (2, 3) or q < 0.4 or np.ptp(p[:, 0]) < 0.8 * span:
            continue
        panel = np.zeros((h, w), np.uint8)
        cv2.fillPoly(panel, [np.int32(p)], 1)
        if cv2.pointPolygonTest(p, tuple(deck_ends.mean(axis=0)), True) >= -3:
            panels.append(panel)
    if not panels:
        return None
    selected = []
    detached = []
    for side, owners in enumerate(arms):
        end = deck_ends[side]
        candidates = []
        for i, poly in owners:
            x, y, width, _height = cv2.boundingRect(poly)
            foot = float(np.max(poly[:, 1]))
            if abs(foot - end[1]) > max(4, 0.12 * width):
                continue
            if cv2.pointPolygonTest(poly, tuple(end), True) < -max(4, 0.12 * width):
                continue
            mask = np.zeros((h, w), np.uint8)
            cv2.fillPoly(mask, [poly.astype(np.int32)], 1)
            cols = np.flatnonzero(mask[max(0, int(foot - max(2, 0.05 * width)))])
            if len(cols) < 10:
                continue
            below = round(foot + max(3, 0.08 * width))
            if below >= h or not any(np.mean(p[below, cols]) >= 0.70 for p in panels):
                continue
            candidates.append((i, x + width / 2, foot, width))
        if len(candidates) != 1:
            return None
        i, cx, foot, width = candidates[0]
        selected.append(i)
        for other, poly in owners:
            if other == i:
                continue
            x, y, ow, oh = cv2.boundingRect(poly)
            outward = (cx - x - ow / 2) * (1 if side == 0 else -1)
            if outward < 0.25 * width or y + oh < foot + 0.20 * width:
                return None
            detached.append(other)
    return selected, detached


def deck_contact(rgb, poly, deck_end, side):
    """Follow the transverse cap crease to its contact with the adjoining deck edge."""
    h, w = rgb.shape[:2]
    if side == 1:
        poly = poly.copy()
        poly[:, 0] = w - 1 - poly[:, 0]
        deck_end = [w - 1 - deck_end[0], deck_end[1]]
        rgb = np.ascontiguousarray(rgb[:, ::-1])
    x, _y, width, _height = cv2.boundingRect(poly)
    foot = float(np.max(poly[:, 1]))
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.int32(poly)], 1)
    cols = np.flatnonzero(mask[max(0, round(foot - 0.05 * width))])
    if len(cols) < 12:
        return None
    span = np.ptp(cols)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    x0, x1 = max(0, x - round(0.22 * width)), min(w, x + round(1.9 * width))
    y0, y1 = max(0, round(foot - 0.92 * width)), min(h, round(foot + 0.37 * width))
    # Detect on the original photo lattice. A one-pixel change in a predicted
    # crop must not shift the line detector's sampling grid.
    lines = cv2.createLineSegmentDetector().detect(gray)[0]
    if lines is None:
        return None
    walls = [[], []]
    deck = []
    outside_deck = []
    segments = lines.reshape(-1, 2, 2)
    near = np.any(
        (segments[:, :, 0] >= x0)
        & (segments[:, :, 0] < x1)
        & (segments[:, :, 1] >= y0)
        & (segments[:, :, 1] < y1),
        axis=1,
    )
    for segment in segments[near]:
        a, b = segment[np.argsort(segment[:, 1])]
        dx, dy = b - a
        if (
            dy > 0.18 * span
            and -1.8 * dy < dx < -0.25 * dy
            and foot - 0.12 * span < a[1] < foot + 0.65 * span
            and a[0] < cols[0] + 0.4 * span
        ):
            outside_deck.append((a, b))
        if abs(dx) > 0.34 * span and dy < 0.13 * abs(dx):
            left, right = segment[np.argsort(segment[:, 0])]
            if (
                deck_end[0] + 0.65 * span < right[0]
                and left[0] < deck_end[0] + 0.8 * span
                and abs(np.mean(segment[:, 1]) - deck_end[1]) < 0.14 * span
            ):
                deck.append(segment)
        if dy < 0.22 * span or abs(dx) > 1.35 * dy or abs(b[1] - foot) > 0.24 * span:
            continue
        if (
            dx > -0.2 * dy
            and b[0] < cols[0] + 0.45 * span
            and b[0] >= cols[0] - 0.18 * span
        ):
            walls[0].append((a, b))
        if dx < -0.20 * dy and abs(b[0] - deck_end[0]) < 0.40 * span:
            walls[1].append((a, b))
    if not deck or not outside_deck or not all(walls):
        return None
    # The adjoining deck edge supplies the depth of the inside turn. Do not
    # extrapolate the across-cap seam from an edge elsewhere on the apron.
    rail = max(deck, key=lambda seg: abs(np.diff(seg[:, 0])[0]))
    rail_slope = np.diff(rail[:, 1])[0] / np.diff(rail[:, 0])[0]
    deck_y = rail[0, 1] + rail_slope * (deck_end[0] - rail[0, 0])
    outer, inner = [
        max(candidates, key=lambda ends: ends[1][1] - ends[0][1])
        for candidates in walls
    ]
    oa, ob = outer
    ia, ib = inner
    ir = (ib[0] - ia[0]) / (ib[1] - ia[1])
    inner_x = ib[0] + ir * (deck_y - ib[1])
    if not 0.48 * span < inner_x - ob[0] < 1.4 * span:
        return None
    xs = np.arange(np.floor(ob[0]), np.ceil(inner_x) + 1)
    if len(xs) < 12:
        return None
    seed = np.interp(xs, [ob[0], inner_x], [ob[1], deck_y])
    radius = max(3, round(0.13 * span))
    offsets = np.arange(-radius, radius + 1)
    ys = (seed + offsets[:, None]).astype("f")
    if ys.min() < 4 or ys.max() >= h - 4:
        return None
    xm = np.broadcast_to(xs, ys.shape).astype("f")
    smooth = cv2.GaussianBlur(gray.astype("f"), (0, 0), 0.65)
    above, center, below = (
        cv2.remap(smooth, xm, ys + dy, cv2.INTER_LINEAR) for dy in (-2, 0, 2)
    )
    # Weight the shadow between the arm and deck above a generic tonal edge.
    shadow = np.minimum(above - center, below - center)
    strength = shadow + 0.20 * np.abs(below - above)
    rows = trace_ridge(strength - 0.5 * np.abs(offsets[:, None]))
    index = np.arange(len(xs))
    sections = np.array_split(strength[rows, index], 5)
    if any(np.median(section) < 3 for section in sections):
        return None
    route_y = ys[rows, index].astype(float)
    # Use the observed wall to finalize the outer tape endpoint on the crease.
    outer_y = np.interp(ob[0], xs, route_y)
    outer_x = ob[0] + (ob[0] - oa[0]) / (ob[1] - oa[1]) * (outer_y - ob[1])
    # Where the loose piece stands beside the frame, the outside seam of the
    # projecting deck must arrive at the same junction from underneath.
    supported = False
    for a, b in outside_deck:
        dx, dy = b - a
        reach = a[1] - outer_y
        if reach > 0.4 * span:
            continue
        gap = abs(dy * (outer_x - a[0]) - dx * (outer_y - a[1])) / np.hypot(dx, dy)
        # Propagate one pixel of segment localization along its two ends.
        extension = max(0.0, reach / dy)
        tolerance = min(2.0, 0.05 * span) + np.hypot(1 + extension, extension)
        if gap <= tolerance:
            supported = True
            break
    if not supported:
        return None
    points_x = np.r_[outer_x, xs[(xs > outer_x) & (xs < inner_x)], inner_x]
    path = np.column_stack((points_x, np.interp(points_x, xs, route_y)))
    if side == 1:
        path[:, 0] = w - 1 - path[:, 0]
        path = path[::-1]
    return path, float(min(np.median(section) for section in sections))


def face_trace(rgb, polygon, proposed):
    """Read the lower crease and its two incident walls from a separate front-face mask."""
    h, w = rgb.shape[:2]
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.rint(polygon).astype(np.int32)], 1)
    columns = np.flatnonzero(mask.any(axis=0))
    if not len(columns):
        return None
    bottom = h - 1 - mask[::-1, columns].argmax(axis=0)
    close = np.flatnonzero(
        bottom >= bottom.max() - max(2.3, 0.035 * np.ptp(polygon[:, 1]))
    )
    seeds = columns[close[[0, -1]]]
    span = np.ptp(seeds)
    if span < 12 or np.max(np.abs(seeds - proposed[[0, -1], 0])) > max(5, 0.22 * span):
        return None
    xs = np.arange(
        max(columns[0], seeds[0] - 0.32 * span),
        min(columns[-1], seeds[1] + 0.32 * span) + 0.49,
        0.5,
    )
    baseline = np.clip(
        np.interp(xs, columns, bottom),
        bottom.max() - 0.2 * span,
        bottom.max() + 0.17 * span,
    )
    off = np.arange(-max(4, round(0.12 * span)), max(4, round(0.12 * span)) + 0.49, 0.5)
    ys = (baseline + off[:, None]).astype("f")
    gray = cv2.GaussianBlur(
        cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype("f"), (0, 0), 0.5
    )

    def pixels(x, y):
        x, y = np.broadcast_arrays(x, y)
        return cv2.remap(
            gray,
            x.astype("f"),
            y.astype("f"),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

    d = np.clip(0.04 * span, 1.15, 2.1)
    center, above, below = (pixels(xs, ys + delta) for delta in (0, -d, d))
    signal = np.maximum(
        np.minimum(above - center, below - center), 0.23 * abs(above - below)
    )
    steps = trace_ridge(signal - 0.75 * abs(off[:, None]))
    trace = ys[steps, np.arange(len(xs))]
    strength = signal[steps, np.arange(len(xs))]
    tips = []
    for seed, inward in zip(seeds, (1, -1)):
        ix = np.flatnonzero(abs(xs - seed) < max(5, 0.29 * span))
        heights = np.linspace(max(2, 0.04 * span), max(10, 0.52 * span), 13)
        wall = np.zeros(len(ix))
        for slope in np.linspace(-0.55, 0.55, 21):
            x = xs[ix, None] - heights * slope
            y = trace[ix, None] - heights
            plus, mid, minus = (pixels(x + delta, y) for delta in (d, 0, -d))
            contrast = abs(np.median(plus - minus, axis=1)) - 0.25 * np.std(
                plus - minus, axis=1
            )
            groove = np.quantile(np.minimum(plus - mid, minus - mid), 0.3, axis=1)
            wall = np.maximum(wall, np.maximum(0.62 * contrast, 1.4 * groove))
        near = np.clip(
            ix[:, None] + inward * np.arange(2, max(6, round(0.35 * span)), 2),
            0,
            len(xs) - 1,
        )
        hem = np.maximum(0, np.percentile(strength[near], 30, axis=1))
        rank = 1.9 * np.log1p(wall) + 1.05 * np.log1p(hem) - 0.11 * abs(xs[ix] - seed)
        j = rank.argmax()
        if wall[j] < 3 or hem[j] < 2:
            return None
        tips.append(ix[j])
    a, b = tips
    if b - a < 15 or np.percentile(strength[a : b + 1], 15) < 2:
        return None
    return np.column_stack((xs[a : b + 1], trace[a : b + 1]))


def confirmed_contact(rgb, mask, primary):
    face = face_trace(rgb, mask, primary)
    if face is None:
        return None

    def stations(path):
        arcs = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
        loc = np.linspace(0, arcs[-1], 51)
        return np.column_stack([np.interp(loc, arcs, axis) for axis in path.T])

    p, q = stations(primary), stations(face)
    distance = np.linalg.norm(p - q, axis=1)
    span = np.linalg.norm(p[-1] - p[0])
    if max(distance[[0, -1]]) > max(3, 0.14 * span) or distance.mean() > max(
        2, 0.10 * span
    ):
        return None
    # The outside endpoint has two directly observed wall segments. At the
    # inside return the segment fit extrapolates to the deck edge, whereas the
    # face trace measures the turn in the pixels. Join their observed ends.
    weight = np.linspace(0, 1, len(p))[:, None]
    return p * (1 - weight) + q * weight


def _front_faces(sam, rgb):
    # The worker holds its existing GPU model lock here. Release the image
    # embedding after use so the next cushion request can supply its own photo.
    sam.reset_image()
    try:
        sam.set_image(np.ascontiguousarray(rgb[:, :, ::-1]))
        result = sam(text=["front face of sofa arm"])[0]
        if result.masks is None:
            return []
        return [
            (float(q), poly)
            for q, poly in zip(result.boxes.conf, result.masks.xy)
            if q >= 0.65
        ]
    finally:
        sam.reset_image()


def attached_width(rgb, pair, deck_ends, sam):
    if sam is None:
        return None
    deck_ends = sorted(deck_ends, key=lambda p: p[0])
    proposals = []
    for side, owner in enumerate(pair):
        candidate = deck_contact(rgb, owner, deck_ends[side], side)
        if candidate is not None:
            proposals.append((side, owner, *candidate))
    for side, owner, primary, strength in sorted(proposals, key=lambda row: -row[3]):
        image = rgb
        if side == 1:
            # Normalize the same visible side for the semantic and pixel fits.
            # Restore its original photo coordinates before returning the tape.
            image = rgb[:, ::-1]
            owner = owner.copy()
            owner[:, 0] = rgb.shape[1] - 1 - owner[:, 0]
            primary = primary[::-1].copy()
            primary[:, 0] = rgb.shape[1] - 1 - primary[:, 0]
        candidates = []
        for confidence, face in _front_faces(sam, image):
            center = np.median(face, axis=0)
            if cv2.pointPolygonTest(owner, tuple(center.astype(float)), True) < 0:
                continue
            route = confirmed_contact(image, face, primary)
            if route is not None:
                candidates.append((confidence, route))
        if len(candidates) != 1:
            continue
        confidence, route = candidates[0]
        if side == 1:
            route[:, 0] = rgb.shape[1] - 1 - route[:, 0]
            route = route[::-1]
        points = route / np.array(rgb.shape[1::-1])
        a, b = points[[0, -1]].tolist()
        which = ("left", "right")[side]
        walls = ("outside", "inside") if side == 0 else ("inside", "outside")
        return {
            "label": "C2",
            "x1": a[0],
            "y1": a[1],
            "x2": b[0],
            "y2": b[1],
            "isCurve": True,
            "curvePoints": points.tolist(),
            "faceOwner": f"{which} attached front arm cap",
            "geometrySource": f"Follow the crease across the bottom of the {which} arm cap where it rests on the upholstered deck.",
            "physicalLandmarks": [
                {"feature": f"{wall} cap edge meets deck", "point": point}
                for wall, point in zip(walls, (a, b))
            ],
            "geometryEvidence": {
                "method": "attached-arm-deck",
                "faceConfidence": confidence,
                "minimumSeamContrast": strength,
                "workingSize": list(rgb.shape[1::-1]),
            },
        }
    return None
