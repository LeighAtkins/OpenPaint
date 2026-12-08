"""Named tapes on a square short-back arm with a projecting upholstered deck."""

import cv2
import numpy as np


def _deck_end(detections, bounds):
    x, y, width, height = bounds
    sides = set()
    for cls, confidence, poly in detections:
        if cls != 3 or confidence < 0.45 or len(poly) < 4:
            continue
        left, top = poly.min(axis=0)
        right, bottom = poly.max(axis=0)
        projection = np.array([x - left, right - (x + width)]) / width
        overlap = min(x + width, right) - max(x, left)
        if (
            0.04 <= projection.max() <= 0.4
            and projection.min() < 0
            and 0.72 * height <= bottom - y <= 1.1 * height
            and overlap > 0.32 * width
            and top < y + 0.35 * height
        ):
            sides.add(int(projection.argmax()))
    return sides.pop() if len(sides) == 1 else None


def _side_rail(edges, columns, top, width, height):
    """The outer-face seam lies just below the opposite edge of the arm top."""
    candidates = []
    for segment in edges.lines:
        a, b = sorted(segment * edges.size, key=lambda p: p[0])
        span = b[0] - a[0]
        overlap = min(b[0], columns[-1]) - max(a[0], columns[0])
        if overlap < 0.35 * width or abs(b[1] - a[1]) > 0.30 * span:
            continue
        slope = (b[1] - a[1]) / span
        offset = a[1] - slope * a[0]
        rows = slope * columns + offset
        inset = (rows - top) / height
        if not np.all((0.022 < inset) & (inset < 0.20)):
            continue
        path = np.column_stack([columns, rows]) / edges.size
        if min(edges.support(band) for band in np.array_split(path, 6)) >= 0.75:
            candidates.append((overlap, slope, offset))
    if not candidates:
        return None
    _, slope, offset = max(candidates)
    mid = columns.mean()
    if any(
        abs((m - slope) * mid + b - offset) > 0.04 * height for _, m, b in candidates
    ):
        return None
    return slope, offset


def _wall_or_hem(edges, seed, axis, height):
    path = edges.follow(seed / edges.size, max(3, round(0.025 * height)))
    if (
        path is None
        or min(edges.support(band) for band in np.array_split(path, 6)) < 0.82
    ):
        return None
    points = path * edges.size
    t, v = points[:, axis], points[:, 1 - axis]
    slope, offset = np.polyfit(t, v, 1)
    if np.quantile(abs(slope * t + offset - v), 0.85) > 0.025 * height:
        return None
    return slope, offset


def _crossing(wall, rail):
    # Walls use x(y); rails use y(x).
    a, c = wall
    m, b = rail
    if abs(1 - a * m) < 0.3:
        return None
    x = (c + a * b) / (1 - a * m)
    return np.array([x, x * m + b])


def _supported(edges, owner, a, b, height):
    size = edges.size
    if a is None or b is None or np.linalg.norm(b - a) < 0.15 * height:
        return False
    samples = np.linspace(a, b, max(75, round(np.linalg.norm(b - a) / 2)))
    if (samples < 2).any() or (samples > size - 3).any():
        return False
    signed = np.array([cv2.pointPolygonTest(owner, tuple(p), True) for p in samples])
    if signed.min() < -0.035 * height or np.mean(signed < -0.020 * height) > 0.05:
        return False
    unit = (b - a) / np.linalg.norm(b - a)
    normal = unit[[1, 0]] * [-1, 1]
    local = np.linspace(-0.006, 0.006, 5) * height
    flank = max(2, round(0.015 * height))

    def sample(shift):
        pts = samples[:, None] + (local + shift)[None, :, None] * normal
        return cv2.remap(
            edges.luma,
            np.float32(pts[:, :, 0]),
            np.float32(pts[:, :, 1]),
            cv2.INTER_LINEAR,
        )

    upper, middle, lower = sample(-flank), sample(0), sample(flank)
    strength = np.maximum(abs(upper - lower), abs(upper + lower - 2 * middle)).max(
        axis=1
    )
    weak = strength < 5
    # Occlusion can break a short middle section while both junctions and
    # the rest of a rail remain convincing.
    gap = max(3, round(0.012 * len(samples)))
    return (
        not weak[0]
        and not weak[-1]
        and min(np.median(band) for band in np.array_split(strength, 7)) >= 5
        and np.mean(weak) < 0.10
        and np.max(np.convolve(weak, np.ones(gap), mode="valid")) < gap
    )


def _lower_wall_meets(edges, top, wall_end, contact, height):
    """Extend an independently observed lower edge to the terminal hem pixel."""
    rows = np.arange(round(contact[1] - 0.29 * height), round(contact[1] - 0.065 * height), 2)
    if len(rows) < 4 or wall_end[1] <= top[1]:
        return False
    seed = np.interp(rows, [top[1], wall_end[1]], [top[0], wall_end[0]])
    radius = max(4, round(0.055 * height))
    xx = np.float32(seed[:, None] + np.arange(-radius, radius + 1))
    yy = np.broadcast_to(rows[:, None], xx.shape).astype(np.float32)
    dx = max(2, round(0.007 * height))
    delta = cv2.remap(edges.luma, xx + dx, yy, cv2.INTER_LINEAR) - cv2.remap(
        edges.luma, xx - dx, yy, cv2.INTER_LINEAR
    )
    tolerance = max(2, 0.012 * height)
    for strength in (delta, -delta):
        indices = strength.argmax(axis=1)
        valid = strength[np.arange(len(rows)), indices] >= 10
        if valid.mean() < 0.8:
            continue
        y, x = rows[valid], xx[np.where(valid)[0], indices[valid]]
        line = np.polyfit(y, x, 1)
        keep = abs(np.polyval(line, y) - x) <= tolerance
        if keep.mean() >= 0.8:
            line = np.polyfit(y[keep], x[keep], 1)
            if abs(np.polyval(line, contact[1]) - contact[0]) <= tolerance:
                return True
    return False


def _same_arm_material(rgb, luma, samples, direction, rail, hem, height):
    """Check local contrast and the adjacent inside fabric along the entire bead."""
    x, y = np.rint(samples).astype(int).T
    offsets = np.arange(-2, 3)
    patches = luma[y[:, None, None] + offsets[None, :, None],
                   x[:, None, None] + offsets[None, None, :]]
    if np.any(np.ptp(patches, axis=(1, 2)) < 2):
        return False
    # Corresponding inside pixels stay at the same fractional wall height.
    offset = -direction * max(8, round(0.09 * height))
    inner = samples - [direction * 2, 0]
    comparison = inner + np.column_stack([
        np.full(len(inner), offset), offset * np.linspace(rail[0], hem[0], len(inner))
    ])
    smooth = cv2.GaussianBlur(rgb, (3, 3), 0)

    def colors(xy):
        xx, yy = xy.astype(np.float32).T
        return cv2.remap(smooth, xx[:, None], yy[:, None], cv2.INTER_LINEAR)[:, 0].astype(float)

    differences = np.max(abs(colors(inner) - colors(comparison)), axis=1)
    local = np.median(np.lib.stride_tricks.sliding_window_view(differences, 3), axis=1)
    median = np.median(local)
    return local.max() <= max(40, median + 6 * np.median(abs(local - median)))


def _front_hem_contact(rgb, edges, top, wall_end, rail, hem, front, height):
    """Require the continuing lower wall and the hem termination to meet."""
    if top is None or wall_end is None:
        return None
    direction = 1 if front else -1
    radius = max(8, round(0.085 * height))
    x = wall_end[0] + direction * np.arange(-radius, radius + 1)
    y = np.polyval(hem, x)
    flank = max(2, round(0.01 * height))
    if (x.min() < 2 or x.max() > edges.size[0] - 3
            or y.min() < flank + 1 or y.max() > edges.size[1] - flank - 2):
        return None

    def pixels(offset):
        return cv2.remap(edges.luma, np.float32(x[:, None]), np.float32(y[:, None] + offset),
                         cv2.INTER_LINEAR).ravel()

    # Preserve polarity. A horizontal floor texture can otherwise extend the hem.
    contrast = pixels(-flank) - pixels(flank)
    inside = np.median(contrast[:max(4, radius // 3)])
    if abs(inside) < 16:
        return None
    strength = contrast * np.sign(inside)
    present = strength >= max(9, 0.44 * abs(inside))
    extent = max(4, round(0.022 * height))
    stops = [
        i for i in range(extent, len(x) - extent)
        if np.all(present[i - extent:i + 1]) and not present[i + 1]
        and np.max(strength[i + 2:i + extent]) < 0.33 * abs(inside)
    ]
    if len(stops) != 1:
        return None
    i = stops[0] - 1  # Fabric side of the rounded terminal pixel.
    contact = np.array([x[i], y[i]])
    if not _lower_wall_meets(edges, top, wall_end, contact, height):
        return None
    samples = np.linspace(top, contact, max(24, round(np.linalg.norm(top - contact))))
    if _same_arm_material(rgb, edges.luma, samples, direction, rail, hem, height):
        return contact
    return None


def short_back_side_tapes(rgb, result, detections):
    """Return supported tapes on the near-side arm of CS1L-SA-SB."""
    if (
        result.get("view") != "side"
        or result.get("activeTemplate") != "cw:CS1L-SA-SB/side"
    ):
        return None
    arms = [
        np.float32(p)
        for cls, confidence, p in detections
        if cls in (0, 1) and confidence >= 0.45 and len(p) >= 4
    ]
    if not arms:
        return None
    owner = max(arms, key=cv2.contourArea)
    x, y, width, height = bounds = cv2.boundingRect(owner)
    if (
        width < 0.30 * rgb.shape[1]
        or height < 36
        or not 0.75 * height <= width <= 4 * height
        or x < 2
        or y < 2
        or x + width >= rgb.shape[1] - 1
        or y + height >= rgb.shape[0] - 1
        or cv2.contourArea(owner) < 0.72 * width * height
    ):
        return None
    front = _deck_end(detections, bounds)
    if front is None:
        return None
    from guide_fit import Edges

    edges = Edges(rgb)
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(owner)], 1)
    columns = np.arange(x + round(0.10 * width), x + round(0.90 * width) + 1)
    rail = _side_rail(edges, columns, mask[:, columns].argmax(0), width, height)
    if rail is None:
        return None
    rows = np.arange(y + round(0.25 * height), y + round(0.85 * height) + 1, 2)
    sides = [mask[rows].argmax(1), mask.shape[1] - 1 - mask[rows, ::-1].argmax(1)]
    walls = [
        _wall_or_hem(edges, np.column_stack([side, rows]), 1, height) for side in sides
    ]
    if any(wall is None for wall in walls):
        return None
    top = [_crossing(wall, rail) for wall in walls]
    if not _supported(edges, owner, *top, height):
        return None
    paths = {"G1": top}
    bottom = mask.shape[0] - 1 - mask[::-1, columns].argmax(0)
    # Remove the slanted rear wall from the hem seed.
    low = bottom >= np.quantile(bottom, 0.8) - 0.11 * height
    if low.mean() > 0.58:
        hem = _wall_or_hem(
            edges, np.column_stack([columns[low], bottom[low]]), 0, height
        )
        if hem is not None:
            for i, wall in enumerate(walls):
                end = _crossing(wall, hem)
                if i == front:
                    end = _front_hem_contact(rgb, edges, top[i], end, rail, hem, front, height)
                if _supported(edges, owner, top[i], end, height):
                    paths["H1" if i == front else "H2"] = [top[i], end]
    lines = []
    for label, points in paths.items():
        a, b = np.array(points) / edges.size
        lines.append(
            dict(
                label=label,
                x1=float(a[0]),
                y1=float(a[1]),
                x2=float(b[0]),
                y2=float(b[1]),
                isCurve=False,
                geometrySource="near arm rail and walls beside the projecting deck",
            )
        )
    return (
        "short-back-side",
        lines,
        [k for k in ("F", "G1", "G2", "H1", "H2", "H3") if k not in paths],
    )
