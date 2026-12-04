"""Trace the near piping from the under-roll neck to the visible inner junction."""

import cv2
import numpy as np


def _photographed_crests(edges, crown, width):
    """Find continuous dark cords rising and falling across the cap."""
    cx, cy = crown
    xs = np.arange(round(cx - 0.32 * width), round(cx + 0.32 * width) + 1)
    ys = np.arange(round(cy - 0.14 * width), round(cy + 0.28 * width) + 1)
    flank = max(2, round(0.04 * width))
    if (
        xs[0] < 0
        or xs[-1] >= edges.size[0]
        or ys[0] < flank
        or ys[-1] + flank >= edges.size[1]
    ):
        return []
    center = edges.luma[np.ix_(ys, xs)]
    ridge = (
        np.minimum(
            edges.luma[np.ix_(ys - flank, xs)], edges.luma[np.ix_(ys + flank, xs)]
        )
        - center
    )
    _, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(ridge > 8))
    crests = []
    for component, (left, _, span, _, _) in enumerate(stats[1:], start=1):
        if span < 0.87 * len(xs):
            continue
        columns = np.arange(left, left + span)
        values = np.where(labels[:, columns] == component, ridge[:, columns], -np.inf)
        rows = values.argmax(axis=0)
        strength = values[rows, np.arange(span)]
        if min(np.median(band) for band in np.array_split(strength, 5)) < 12:
            continue
        profile = cv2.medianBlur(ys[rows].astype(np.float32)[None, :], 5)[0]
        top = profile <= profile.min() + 0.8
        if (
            top[0]
            or top[-1]
            or min(np.median(profile[:4]), np.median(profile[-4:]))
            < profile.min() + 1.5
        ):
            continue
        # A broad crest can cover several columns. Keep the original
        # height tape's station as close as the observed crest allows.
        stations = xs[columns[top]]
        station = np.argmin(abs(stations - cx))
        point = np.array([stations[station], profile[top][station]])
        if np.all(abs(point - crown) <= np.array([0.18, 0.095]) * width):
            crests.append(point)
    return crests


def roll_outline(edges, detections, checked, base, deck):
    """Return E1. On recovery, update checked C3 to their shared piping point."""
    if not {"C1", "C3"} <= checked.keys():
        return None
    size = edges.size
    foot = (
        np.array(
            base.get("curvePoints")
            or [[base["x1"], base["y1"]], [base["x2"], base["y2"]]]
        )
        * size
    )
    start, inner = checked["C1"] * size
    crown = checked["C3"][0] * size
    direction = np.sign(inner[0] - start[0])
    width = abs(inner[0] - start[0])
    if width < 12:
        return None
    foot = foot[np.argsort(foot[:, 0] * direction)]
    owners = [np.float32(p) for c, q, p in detections if c in (0, 1) and q >= 0.45]
    if not owners:
        return None
    owner = max(
        owners, key=lambda p: cv2.pointPolygonTest(p, tuple(foot.mean(axis=0)), True)
    )
    mask = np.zeros(edges.luma.shape, np.uint8)
    cv2.fillPoly(mask, [np.int32(owner)], 1)
    if direction < 0:
        mask = mask[:, ::-1]

    def oriented(x):
        return x if direction > 0 else size[0] - 1 - x

    y0, bottom = int(round(start[1])), int(round(foot[:, 1].mean()))
    if bottom < y0 + 0.65 * width or not 1 <= y0 < bottom < size[1] - 1:
        return None
    region = mask[y0 : bottom + 1]
    if not np.all(region[: max(1, round(0.90 * len(region)))].any(axis=1)):
        return None
    left = region.argmax(axis=1)
    rows = np.arange(y0, bottom + 1)
    tail = (rows > y0 + 0.59 * (bottom - y0)) & (rows < y0 + 0.88 * (bottom - y0))
    if tail.sum() < 5:
        return None
    slope, k = np.polyfit(rows[tail], left[tail], 1)
    if abs(slope) > 0.85:
        return None
    gap = (slope * rows + k) - left
    necks = np.flatnonzero(
        (rows > y0 + 0.19 * width)
        & (rows < bottom - 0.22 * width)
        & (gap <= max(2, 0.085 * width))
    )
    if not len(necks) or np.median(gap[: max(2, round(0.07 * width))]) < 0.15 * width:
        return None
    neck = int(necks[0])
    # The under-roll return must end on the upright stem. Start with
    # its observed contour, then move the trace onto the piping inside it.
    under = np.column_stack(
        (oriented(left[: neck + 1][::-1] + 0.044 * width), rows[: neck + 1][::-1])
    )
    u0 = under[-1]
    # A cap can be raked. The two quarter arcs meet at the observed crown.
    theta = np.linspace(0, np.pi / 2, 41)
    leftarc = np.column_stack(
        (
            crown[0] + (u0[0] - crown[0]) * np.cos(theta),
            u0[1] + (crown[1] - u0[1]) * np.sin(theta),
        )
    )
    rightarc = np.column_stack(
        (
            crown[0] + (inner[0] - crown[0]) * np.sin(theta),
            inner[1] + (crown[1] - inner[1]) * np.cos(theta),
        )
    )

    def sample(points, n):
        dist = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
        return np.column_stack(
            [np.interp(np.linspace(0, dist[-1], n), dist, v) for v in points.T]
        )

    bulb = np.vstack((sample(under, 28), leftarc[1:], rightarc[1:]))
    wall = np.linspace(inner, foot[-1], 95)
    seed = np.vstack((bulb, wall[1:]))
    traced = edges.piping(seed / size, max(4, round(0.12 * width)))
    if traced is None:
        return None
    pts = traced * size
    # The fitted crown of C3 independently identifies the front face.
    # A parallel ridge on the long arm can fit both ends and miss this junction.
    crest_band = pts[28 : len(bulb)]
    junction_tolerance = max(1.5, 0.045 * width)
    registered = None
    crests = _photographed_crests(edges, crown, width)
    if len(crests) > 1:
        return None
    if np.linalg.norm(crest_band - crown, axis=1).min() > junction_tolerance:
        if not crests:
            return None
        registered = crests[0]
        if np.linalg.norm(crest_band - registered, axis=1).min() > junction_tolerance:
            return None
    tangent = np.gradient(pts, axis=0)
    normal = tangent[:, [1, 0]] * [-1, 1]
    normal /= np.maximum(0.01, np.linalg.norm(normal, axis=1, keepdims=True))

    def lum(offset):
        v = np.float32(pts + normal * offset)
        return cv2.remap(
            edges.luma,
            v[:, None, :],
            None,
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )[:, 0]

    lam = lum(0)
    ridges = []
    for delta in (max(2, 0.035 * width), max(3, 0.06 * width)):
        a, b = lum(delta) - lam, lum(-delta) - lam
        ridges.append(np.maximum(np.minimum(a, b), np.minimum(-a, -b)))
    piping = np.maximum.reduce(ridges)
    # Require an actual piping section in each quadrant. A smooth bulge or
    # a high-contrast fabric/background boundary alone has no second flank.
    spans = [
        piping[2:26],
        piping[28:62],
        piping[63:96],
        piping[len(bulb) + 2 : len(bulb) + 29],
    ]
    supports = np.array([np.mean(g > 3.5) for g in spans])
    if min(supports) < 0.50:
        return None
    pts = _stem(edges, pts, len(bulb), foot[-1], deck, width, direction)
    if pts is None:
        return None
    tol = max(1.5, 0.022 * width)
    distances = np.array([cv2.pointPolygonTest(owner, tuple(p), True) for p in pts])
    if min(distances[0], distances[-1]) < -tol or np.mean(distances < -tol) > 0.02:
        return None
    route = cv2.approxPolyDP(np.float32(pts), max(0.6, 0.008 * width), False).reshape(
        -1, 2
    )
    if registered is not None:
        # All original face, quadrant and stem checks passed. Join C3 to
        # the actual delivered polyline, including its simplification.
        delta = np.diff(route, axis=0)
        t = np.sum((registered - route[:-1]) * delta, axis=1) / np.maximum(
            0.001, np.sum(delta**2, axis=1)
        )
        projections = route[:-1] + np.clip(t, 0, 1)[:, None] * delta
        distances = np.linalg.norm(projections - registered, axis=1)
        joint = projections[distances.argmin()]
        if (
            distances.min() > junction_tolerance
            or cv2.pointPolygonTest(owner, tuple(joint), True) < 0
        ):
            return None
        checked["C3"] = np.stack([joint / size, checked["C3"][1]])
    return route / size


def _stem(edges, pts, bulb_count, foot, deck, width, direction):
    """Test whether the same groove continues past the front rail to the hem."""
    size = edges.size
    wall = pts[bulb_count:]
    top, bottom = wall[0, 1], foot[1]
    seat_y = max(deck["y1"], deck["y2"]) * size[1] if deck else bottom
    if not top + 0.45 * width < seat_y < bottom - 0.14 * width:
        seat_y = bottom
    stable = (wall[:, 1] > top + 0.24 * width) & (wall[:, 1] < seat_y - 0.15 * width)
    if stable.sum() < 5:
        return None
    slope, intercept = np.polyfit(wall[stable, 1], wall[stable, 0], 1)
    if abs(slope) > 0.9:
        return None
    begin = wall[stable][0, 1]
    ys = np.arange(round(begin), round(bottom) + 1)
    center = slope * ys + intercept
    offsets = np.linspace(-0.12, 0.12, 41)[:, None] * width
    drift = offsets * (ys - begin) / max(width, bottom - begin)
    xs = center + drift
    delta = max(1.2, 0.030 * width)

    def luminance(x, y):
        grid = np.float32(np.stack(np.broadcast_arrays(x, y), axis=-1))
        return cv2.remap(
            edges.luma, grid, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
        )

    mid = luminance(xs, ys)
    left = luminance(xs - delta, ys) - mid
    right = luminance(xs + delta, ys) - mid
    early = (ys > begin + 0.05 * width) & (ys < seat_y - 0.1 * width)
    if np.count_nonzero(early) < 5:
        return None
    # A dark crease and a bright cord have opposite signs. Keep one
    # sign along the entire wall, including below the deck intersection.
    dark = np.minimum(left, right)
    light = np.minimum(-left, -right)
    response = max((dark, light), key=lambda r: np.median(r[:, early].mean(axis=1)))

    def score(sections):
        bands = np.stack(
            [np.median(response[:, chunk], axis=1) for chunk in sections], axis=1
        )
        return np.quantile(bands, 0.25, axis=1)

    before = score(np.array_split(np.flatnonzero(early), 4))
    before_best = before.max()
    if before_best < 4:
        return None
    target_y = bottom
    scores = before
    if seat_y < bottom:
        after = (ys > seat_y + 0.08 * width) & (ys < bottom - 0.04 * width)
        if after.sum() < 5:
            return None
        # The wall can change rake at the seat. Extend from the SAME
        # groove without a lateral jump and test the remainder in thirds.
        upper = np.argmax(before - 1.5 * np.abs(offsets[:, 0]) / width)
        anchor = xs[upper, np.searchsorted(ys, seat_y)]
        fraction = np.maximum(0, ys - seat_y) / (bottom - seat_y)
        lower = anchor + slope * (ys - seat_y) + offsets * fraction
        mid = luminance(lower, ys)
        a = luminance(lower - delta, ys) - mid
        b = luminance(lower + delta, ys) - mid
        lower_response = np.minimum(a, b) if response is dark else np.minimum(-a, -b)
        chunks = np.array_split(np.flatnonzero(after), 3)
        past = np.quantile(
            np.stack([np.median(lower_response[:, v], axis=1) for v in chunks]),
            0.25,
            axis=0,
        )
        best = np.argmax(past - 2 * np.abs(offsets[:, 0]) / width)
        if past[best] >= max(4.2, 0.34 * before_best):
            extended = xs[upper].copy()
            extended[ys >= seat_y] = lower[best, ys >= seat_y]
            xs = extended[None, :]
            scores = np.array([before[upper]])
            offsets = np.zeros((1, 1))
        else:
            # Confirm a transverse rail edge right at the end of the
            # disappearing groove. Texture farther down cannot extend E1.
            target_y = seat_y
    i = np.argmax(scores - 1.5 * np.abs(offsets[:, 0]) / width)
    line_x = xs[i]
    near = ys[np.abs(ys - target_y) < 0.13 * width]
    if not len(near):
        return None
    index = np.searchsorted(ys, near)
    # At an intervening deck the rail runs inwards. At the hem its edge
    # runs across the cap towards the outer stem.
    side = direction if target_y != bottom else -direction
    across = np.linspace(0.03, 0.27, 14) * width * side
    x = line_x[index, None] + across
    offset = max(2, 0.035 * width)
    y = near[:, None]
    center = luminance(x, y)
    a = luminance(x, y - offset)
    b = luminance(x, y + offset)
    edge = np.maximum.reduce(
        [
            np.abs(a - b),
            np.minimum(a - center, b - center) * 1.6,
            np.minimum(center - a, center - b) * 1.6,
        ]
    )
    strength = np.quantile(edge, 0.3, axis=1)
    best = np.argmax(strength - 20 * abs(near - target_y) / width)
    if strength[best] < 5:
        return None
    end = index[best]
    return np.vstack(
        [
            pts[:bulb_count],
            wall[wall[:, 1] < begin],
            np.column_stack((line_x[: end + 1], ys[: end + 1])),
        ]
    )
