"""G2 on the side of a high-backed rolled arm, from side wall to cap junction."""

from itertools import product

import cv2
import numpy as np


def _wall_x(mask, rows, right):
    if right:
        return mask.shape[1] - 1 - mask[rows, ::-1].argmax(axis=1)
    return mask[rows].argmax(axis=1)


def _pipe_corridor(gray, mask, bounds):
    """Vote for one narrow transition present across seven sections of the arm."""
    left, _, width, height = bounds
    rows = np.arange(gray.shape[0])
    delta = max(2, round(0.006 * height))

    def contrast(distance):
        return (
            gray[(rows + distance).clip(0, rows[-1])]
            - gray[(rows - distance).clip(0, rows[-1])]
        )

    fine = contrast(delta)
    sharp = fine - 0.55 * (contrast(3 * delta) - fine)
    xs = np.rint(np.linspace(left + 0.09 * width, left + 0.91 * width, 81)).astype(int)
    roof = mask[:, xs].argmax(axis=0)
    floor = len(rows) - 1 - mask[::-1, xs].argmax(axis=0)
    u = np.linspace(-1, 1, len(xs))
    basis = np.array([u**2, u, np.ones_like(u)])
    stations = [8, 40, 72]
    interpolate = np.linalg.solve(basis[:, stations], basis)
    best_score = 12.0
    best = None
    for sign in (-1, 1):
        response = sign * sharp[:, xs]
        peaks = []
        for j in stations:
            profile = response[:, j - 2 : j + 3].mean(axis=1)
            candidates = np.arange(
                max(1, int(roof[j] + 0.09 * (floor[j] - roof[j]))),
                min(len(rows) - 1, int(roof[j] + 0.52 * (floor[j] - roof[j]))),
            )
            local = candidates[
                (profile[candidates] >= profile[candidates - 1])
                & (profile[candidates] > profile[candidates + 1])
            ]
            peaks.append(local[np.argsort(-profile[local])[:12]])
        if any(len(values) == 0 for values in peaks):
            continue
        curves = np.array(list(product(*peaks))) @ interpolate
        valid = np.all(
            (curves >= roof + 0.065 * (floor - roof))
            & (curves < roof + 0.54 * (floor - roof)),
            axis=1,
        )
        curves = curves[valid]
        if not len(curves):
            continue
        # Allow small local departures from a quadratic when voting. The
        # actual tape will be traced at the original image edges below.
        radius = max(3, round(0.017 * height)) | 1
        near = cv2.dilate(response, np.ones((radius, 1), np.uint8))
        values = near[np.rint(curves).astype(int), np.arange(len(xs))].clip(0, 45)
        sections = np.array(
            [np.median(v, axis=1) for v in np.array_split(values, 7, axis=1)]
        )
        scores = (sections.min(axis=0) + sections.mean(axis=0)) / 2
        winner = int(scores.argmax())
        if scores[winner] <= best_score:
            continue
        ys = curves[winner].round().astype(int)
        thickness = ys - roof
        # The rail above the lip should have depth and an illuminated crown
        # that shades toward the underside. A track-arm piping line is thin.
        light = gray[(ys - 0.7 * thickness).round().astype(int), xs]
        shade = gray[(ys - 0.15 * thickness).round().astype(int), xs]
        if (
            np.median(thickness) < 0.085 * width
            or np.percentile(light - shade, 20) < 22
        ):
            continue
        best_score = scores[winner]
        best = np.polyfit((xs - left) / width, curves[winner], 2), sign * sharp
    return best


def _core_trace(mask, response, bounds, coefficients):
    left, _, width, height = bounds

    def seed(xs):
        return np.polyval(coefficients, (xs - left) / width)

    ends = []
    for right, outer in enumerate((left, left + width - 1)):
        level = seed(outer)
        ys = np.rint(level + np.linspace(0.08, 0.25, 20) * height).astype(int)
        if ys.min() < 0 or ys.max() >= mask.shape[0] or not mask[ys].any(axis=1).all():
            return None
        wall = _wall_x(mask, ys, right)
        slope, offset = np.polyfit(ys, wall, 1)
        if abs(slope) > 0.9 or np.median(abs(wall - slope * ys - offset)) > max(
            3, 0.012 * width
        ):
            return None
        ends.append(slope * level + offset)
    if ends[1] - ends[0] < 0.50 * width:
        return None
    xs = np.unique(np.rint(np.linspace(*ends, 230)).astype(int))
    if len(xs) < 45 or xs[0] < 2 or xs[-1] >= mask.shape[1] - 2:
        return None
    margin = np.arange(-round(0.14 * height), round(0.14 * height) + 1)
    ys = (seed(xs)[:, None] + margin).round().astype(int).clip(0, mask.shape[0] - 1)
    u = np.linspace(0, 1, len(xs))
    end_distance = np.minimum(u, 1 - u)
    band = (0.022 + 0.13 * np.exp(-end_distance / 0.045)) * height
    scores = response[ys, xs[:, None]].clip(-20, 35) - 3 * (margin / band[:, None]) ** 2
    scores[abs(margin) > band[:, None]] = -1e4
    previous = scores[0]
    parents = []
    for j in range(1, len(xs)):
        reach = max(
            1, round((xs[j] - xs[j - 1]) * (1.8 if end_distance[j] < 0.08 else 0.7))
        )
        offsets = np.arange(-reach, reach + 1)
        pad = np.pad(previous, (reach, reach), constant_values=-1e4)
        moves = np.array(
            [pad[reach + i : reach + i + len(margin)] - 1.4 * abs(i) for i in offsets]
        )
        best = moves.argmax(axis=0)
        parents.append(offsets[best])
        previous = scores[j] + moves[best, np.arange(len(margin))]
    path = [int(previous.argmax())]
    for choices in reversed(parents):
        path.append(path[-1] + choices[path[-1]])
    return np.column_stack([xs, ys[np.arange(len(xs)), path[::-1]]])


def _photo_wall(gray, mask, right, level, width, height):
    rows = np.arange(
        max(1, int(level - 0.15 * height)),
        min(mask.shape[0] - 1, int(level + 0.20 * height)),
    )
    rows = rows[mask[rows].any(axis=1)]
    if (
        len(rows) < 20
        or np.any(np.diff(rows) != 1)
        or rows[0] >= level
        or rows[-1] < level + 0.07 * height
    ):
        return None
    seed = _wall_x(mask, rows, right)
    delta = max(2, round(0.004 * width))
    margin = np.arange(-round(0.022 * width), round(0.022 * width) + 1)
    xs = (seed[:, None] + margin).clip(delta, mask.shape[1] - 1 - delta)
    contrast = abs(gray[rows[:, None], xs + delta] - gray[rows[:, None], xs - delta])
    cost = -contrast.clip(0, 65) + abs(margin) * 0.52
    previous = cost[0]
    parents = []
    for j in range(1, len(rows)):
        shift = abs(xs[j, None, :] - xs[j - 1, :, None])
        moves = previous[:, None] + 2 * shift + 100 * (shift > 3)
        best = moves.argmin(axis=0)
        parents.append(best)
        previous = cost[j] + moves[best, np.arange(len(margin))]
    choices = [int(previous.argmin())]
    for best in reversed(parents):
        choices.append(best[choices[-1]])
    indices = np.array(choices[::-1])
    if np.median(contrast[np.arange(len(rows)), indices]) < 5:
        return None
    return rows, xs[np.arange(len(rows)), indices]


def _wall_turn(rows, xs, level, height, right):
    smooth = cv2.GaussianBlur(
        xs.astype(float)[:, None], (1, 0), max(2, height * 0.012)
    )[:, 0]
    angle = np.arctan(np.gradient(smooth, rows))
    lower = np.median(angle[-max(5, round(0.065 * height)) : -3])
    change = abs(angle - lower)
    strong = np.flatnonzero((change > 0.32) & (abs(rows - level) < 0.115 * height))
    if len(strong) < max(5, 0.022 * height):
        return None
    last = strong[-1]
    start = max(0, last - round(0.065 * height))
    peak = start + np.argmax(change[start : last + 1])
    settled = np.flatnonzero(change[peak:] < 0.5 * change[peak])
    if change[peak] < 0.46 or not len(settled):
        return None
    junction = peak + settled[0]
    if (angle[peak] - lower) * (1 if right else -1) < 0:
        # The overhanging lip ends on the upper shoulder of a protruding roll.
        junction = round((peak + junction) / 2)
    return rows[junction] if abs(rows[junction] - level) <= 0.10 * height else None


def _seam_end(route, wall, response, height, right):
    # Orient both end searches from the middle toward their wall.
    core = route if right else route[::-1]
    cut = round(0.8 * len(core))
    x, y = core[cut]
    section = core[cut - round(0.055 * len(core)) : cut + 1]
    slope = np.polyfit(section[:, 0] - x, section[:, 1] - y, 1)[0]
    rows, wall_x = wall
    turn = _wall_turn(rows, wall_x, core[-1, 1], height, right)
    target = core[-1, 1] if turn is None else turn
    radius = round((0.085 if turn is None else 0.007) * height)
    levels = np.arange(
        max(rows[0], round(target) - radius), min(rows[-1], round(target) + radius) + 1
    )
    if not len(levels):
        return None
    powers = np.array([1.4, 2.0, 3.0, 5.0, 8.0])
    end_y = np.repeat(levels, len(powers))
    end_x = np.interp(end_y, rows, wall_x)
    u = np.linspace(0, 1, 85)
    xs = x + (end_x[:, None] - x) * u
    straight = y + slope * (xs - x)
    ys = (
        straight
        + (end_y - straight[:, -1])[:, None]
        * u ** np.tile(powers, len(levels))[:, None]
    )
    iy = ys.round().astype(int).clip(0, response.shape[0] - 1)
    ix = xs.round().astype(int).clip(0, response.shape[1] - 1)
    values = response[iy, ix].clip(-8, 20)
    sections = np.stack(
        [g.mean(axis=1) for g in np.array_split(values[:, 9:-2], 5, axis=1)]
    )
    score = 0.65 * sections.mean(axis=0) + 0.35 * sections.min(axis=0)
    score -= (0.12 if turn is None else 0.55) * abs(end_y - target)
    j = score.argmax()
    path = np.column_stack([xs[j], ys[j]])
    return path if right else path[::-1]


def _finish(route, response, height):
    xs = np.linspace(route[0, 0], route[-1, 0], 100)
    ys = np.interp(xs, route[:, 0], route[:, 1])
    radius = max(2, round(0.008 * height))
    offsets = np.arange(-radius, radius + 1)
    probes = (ys[:, None] + offsets).round().astype(int).clip(0, response.shape[0] - 1)
    scores = response[probes, xs.round().astype(int)[:, None]].clip(-15, 20) - abs(
        offsets
    )
    previous = scores[0].copy()
    previous[offsets != 0] = -1e5
    penalty = 3 * abs(offsets[:, None] - offsets)
    parents = []
    for row in scores[1:]:
        moves = previous[:, None] - penalty
        best = moves.argmax(axis=0)
        parents.append(best)
        previous = row + moves[best, np.arange(len(offsets))]
    path = [radius]
    for best in reversed(parents):
        path.append(best[path[-1]])
    refined = cv2.GaussianBlur((ys + offsets[path[::-1]])[None], (5, 1), 0.9)[0]
    refined[[0, -1]] = ys[[0, -1]]
    return np.column_stack([xs, refined])


def under_roll(rgb, detections):
    """Return the normalized under-roll seam only when both junctions are in view."""
    arms = [
        (cv2.contourArea(p), p) for c, q, p in detections if c in (0, 1) and q >= 0.45
    ]
    if not arms:
        return None
    _, owner = max(arms, key=lambda item: item[0])
    size = np.array(rgb.shape[1::-1])
    left, top, width, height = cv2.boundingRect(owner)
    if (
        left < 0.012 * size[0]
        or left + width > 0.988 * size[0]
        or width < 0.33 * size[0]
        or height < 0.16 * size[1]
    ):
        return None

    # This guide depicts a back above the roll. A detached foreground cushion
    # or a strong horizontal edge on its own cannot establish the guide.
    def raised_back(poly):
        x, y, w, h = cv2.boundingRect(poly)
        overlap = min(x + w, left + width) - max(x, left)
        return (
            y < top - 0.10 * height
            and y + h >= top - 0.05 * height
            and overlap > 0.12 * width
        )

    if not any(c in (3, 4) and q >= 0.35 and raised_back(p) for c, q, p in detections):
        return None
    if max(size) > 1024:
        rgb = cv2.resize(
            rgb,
            None,
            fx=1024 / max(size),
            fy=1024 / max(size),
            interpolation=cv2.INTER_AREA,
        )
        scale = np.array(rgb.shape[1::-1]) / size
        owner = (owner * scale).astype(np.float32)
        size = np.array(rgb.shape[1::-1])
    bounds = cv2.boundingRect(owner)
    width, height = bounds[2:]
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [owner.astype(int)], 1)
    luma = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gray = cv2.GaussianBlur(
        luma, (0, 0), max(1, 0.005 * width), sigmaY=max(0.8, 0.002 * height)
    )
    corridor = _pipe_corridor(gray, mask, bounds)
    if corridor is None:
        return None
    coefficients, response = corridor
    core = _core_trace(mask, response, bounds, coefficients)
    if core is None:
        return None
    wall_gray = cv2.GaussianBlur(luma, (0, 0), max(1, 0.0025 * width))
    ends = []
    for right, point in enumerate(core[[0, -1]]):
        wall = _photo_wall(wall_gray, mask, right, point[1], width, height)
        if wall is None:
            return None
        end = _seam_end(core, wall, response, height, right)
        if end is None:
            return None
        ends.append(end)
    middle = core[(core[:, 0] > ends[0][-1, 0]) & (core[:, 0] < ends[1][0, 0])]
    path = _finish(np.vstack([ends[0], middle, ends[1]]), response, height)
    if min(cv2.pointPolygonTest(owner, tuple(point), True) for point in path) < -max(
        3, 0.025 * width
    ):
        return None
    # A printed motif across the upper half of a roll can also be long
    # and sharp. At a real under-roll join, the crown's downward shading
    # ends and the side-panel fabric begins.
    cols, levels = path[6:-6].round().astype(int).T
    thickness = levels - mask[:, cols].argmax(axis=0)

    def tone(fraction):
        rows = (
            (levels + fraction * thickness)
            .round()
            .astype(int)
            .clip(0, gray.shape[0] - 1)
        )
        return gray[rows, cols]

    crown_drop = tone(-0.70) - tone(-0.15)
    continuing_drop = tone(0.15) - tone(0.65)
    groups = np.array_split(continuing_drop - 0.35 * crown_drop, 5)
    if sum(np.median(group) <= 0 for group in groups) < 4:
        return None
    for end in (path, path[::-1]):
        # Require the pipe to be visible beside its wall. The wall alone
        # survives occlusion and can otherwise draw the tape up onto the roll.
        end_x, end_y = end[1:8].round().astype(int).T
        margin = max(1, round(0.0035 * height))
        probes = (end_y[:, None] + np.arange(-margin, margin + 1)).clip(
            0, gray.shape[0] - 1
        )
        if np.median(response[probes, end_x[:, None]].max(axis=1)) < 4:
            return None
        xs, ys = end[:25].round().astype(int).T
        depth = ys - mask[:, xs].argmax(axis=0)
        near, inside = np.median(depth[2:9]), np.median(depth[14:25])
        if not 0.5 * inside < near < 2 * inside:
            return None
    return path / size
