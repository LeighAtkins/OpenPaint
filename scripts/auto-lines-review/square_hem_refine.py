"""Refine an existing square-arm C2 endpoint from its wall and transverse fabric hem."""
import cv2
import numpy as np


def _colors(image, points):
    locations = np.asarray(points, np.float32).reshape(-1, 1, 2)
    # OpenCV remap limits each output dimension to a signed 16-bit integer.
    samples = [cv2.remap(image, block, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
               for block in np.array_split(locations, (len(locations) + 24000 - 1) // 24000)]
    return np.concatenate(samples).reshape(*points.shape[:-1], 3)


def _consistent_contrast(vectors, bands, reference):
    direction = np.median(vectors[:, reference], axis=1)
    direction /= np.maximum(1, np.linalg.norm(direction, axis=1, keepdims=True))
    response = np.sum(vectors * direction[:, None], axis=-1)
    return np.min([np.quantile(response[:, band], .24, axis=1) for band in bands], axis=0)


def _ray_contrast(lab, starts, stations, directions, half_width):
    best = np.full(len(starts), -np.inf)
    for tangent in directions:
        tangent = tangent / np.linalg.norm(tangent)
        offset = tangent[::-1] * [-1, 1] * half_width
        locations = starts[:, None] + stations[:, None] * tangent
        upper = _colors(lab, locations - offset)
        lower = _colors(lab, locations + offset)
        center = _colors(lab, locations)
        for signal in (upper - lower, (upper + lower) / 2 - center):
            evidence = _consistent_contrast(signal, (slice(0, 3), slice(3, 6), slice(6, None)), slice(4, None))
            best = np.maximum(best, evidence)
    return best


def _local_corner(lab, route, width, inward):
    end = route[-1]
    wall = route[np.argsort(route[:, 1])]
    levels = end[1] - np.array([.25, .8]) * width
    x_near, x_far = np.interp(levels, wall[:, 1], wall[:, 0])
    slope = np.clip((x_near - x_far) / (.55 * width), -.55, .55)
    expected_x = x_near + .25 * width * slope
    ys = np.arange(-min(.14 * width, 12), min(.34 * width, 24) + .5)
    xs = np.arange(-min(.17 * width, 16), min(.17 * width, 16) + .5)
    dy, dx = (v.ravel() for v in np.meshgrid(ys, xs))
    candidates = np.column_stack([expected_x + slope * dy + dx, end[1] + dy])
    stations = np.array([2, 3.3, 4.6, 6.4, 8.6, 10.8, 13.2, 16, 20, 24, 29]) * np.clip(width / 65, .72, 1.6)
    half_width = np.clip(.029 * width, 1.65, 3.5)
    walls = [np.array([value, -1]) for value in np.linspace(-slope - .19, -slope + .19, 9)]
    hems = [np.array([inward, value]) for value in np.linspace(-.32, .40, 13)]
    vertical = _ray_contrast(lab, candidates, stations, walls, half_width)
    transverse = _ray_contrast(lab, candidates, stations, hems, half_width)

    # An interior cord can mimic the perimeter. Require the material change
    # across the corner to agree with the visible outer wall above it.
    levels = end[1] - np.linspace(.24, .72, 15) * width
    upstream = np.column_stack([np.interp(levels, wall[:, 1], wall[:, 0]), levels])
    offset = np.array([inward, 0]) * max(2.2, .057 * width)
    reference = np.median(_colors(lab, upstream + offset) - _colors(lab, upstream - offset), axis=0)
    if np.linalg.norm(reference) < 8:
        return None
    locations = candidates[:, None] + np.array([-slope, -1]) * stations[:, None]
    changes = _colors(lab, locations + offset) - _colors(lab, locations - offset)
    direction = reference / max(1, np.linalg.norm(reference))
    alignment = np.quantile(changes @ direction, .22, axis=1)
    magnitude = np.quantile(np.linalg.norm(changes, axis=-1), .55, axis=1)
    vertical *= np.clip(alignment / np.maximum(4, magnitude), 0, 1)
    left = vertical / max(10, np.quantile(vertical, .94))
    right = transverse / max(10, np.quantile(transverse, .94))
    score = (np.minimum(left, right) + .2 * np.minimum(left + right, 2)
             - .15 * abs(dx) / max(3, .10 * width))
    index = score.argmax()
    if score[index] < .90 or min(vertical[index], transverse[index]) < 6:
        return None
    return candidates[index]


def _long_hem_agrees(lab, point, width, inward):
    # Fit outside the corner. A foot, rug, or copied patch can provide a local
    # right angle while disagreeing with the hem farther across the fabric.
    distances = np.linspace(.48, 1.50, 39) * width
    slopes, shifts = np.meshgrid(np.linspace(-.24, .24, 25),
                                 np.arange(-round(.40 * width), round(.40 * width) + .1))
    slopes, shifts = slopes.ravel(), shifts.ravel()
    x = point[0] + inward * distances
    y = point[1] + shifts[:, None] + slopes[:, None] * distances
    grid = np.stack(np.broadcast_arrays(x, y), axis=-1)
    delta = max(1.6, .026 * width)
    above, below, center = (_colors(lab, grid + [0, offset]) for offset in (-delta, delta, 0))
    strength = np.zeros(len(grid))
    for changes in (above - below, (above + below) / 2 - center):
        axis = np.median(changes, axis=1)
        axis /= np.maximum(1, np.linalg.norm(axis, axis=1, keepdims=True))
        signed = np.sum(changes * axis[:, None], axis=-1)
        response = np.min([np.quantile(block, .25, axis=1)
                           for block in np.array_split(signed, 4, axis=1)], axis=0)
        strength = np.maximum(strength, response)
    index = np.argmax(strength - .18 * abs(shifts) - 3 * abs(slopes))
    return strength[index] >= 8 and abs(shifts[index]) <= max(3, .085 * width)


def refined_square_hem(rgb, route_px, cap_width_px):
    """Return a replacement terminal pixel, or None to keep the current route."""
    route = np.asarray(route_px, dtype=float)
    if len(route) < 2 or not (12 <= cap_width_px <= .45 * rgb.shape[1]):
        return None
    if not np.isfinite(route).all() or np.ptp(route[:, 1]) <= 0:
        return None
    inward = 1 if route[-1, 0] < rgb.shape[1] / 2 else -1
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    local = _local_corner(cv2.GaussianBlur(lab, (0, 0), .7), route, cap_width_px, inward)
    if local is None or np.any(local < 0) or np.any(local >= rgb.shape[1::-1]):
        return None
    if not _long_hem_agrees(cv2.GaussianBlur(lab, (0, 0), 1), local, cap_width_px, inward):
        return None
    return local




def _supported_hem_path(rgb, route_px, cap_width_px):
    """Keep every existing interior vertex and localize the hem adjustment."""
    route = np.asarray(route_px, dtype=float)
    tip = refined_square_hem(rgb, route, cap_width_px)
    if tip is None:
        return None
    delta = np.linalg.norm(tip - route[-1])
    length = np.linalg.norm(route[-1] - route[-2])
    if delta < .5 or length < 1:
        return None
    reach = min(length, max(.16 * cap_width_px, 3 * delta))
    anchor = route[-1] + (route[-2] - route[-1]) * reach / length
    if np.dot(tip - anchor, route[-1] - route[-2]) <= 0:
        return None
    if reach >= length - .75:
        return np.vstack([route[:-1], tip])
    # Preserve the previous wall right up to the local taper. A new kink must
    # contribute less than half a pixel or one percent of this terminal span.
    direct = np.linalg.norm(tip - route[-2])
    extra = length - reach + np.linalg.norm(tip - anchor) - direct
    if extra > max(.5, .01 * reach):
        return None
    return np.vstack([route[:-1], anchor, tip])


def _outside_scanlines(rgb, route_px):
    route = np.asarray(route_px, dtype=float)
    if len(route) < 2 or not np.isfinite(route).all():
        return None
    height = np.linalg.norm(route[-1] - route[0])
    unit = np.clip(height / 250, .55, 1.7)
    inward = 1 if route[-1, 0] < rgb.shape[1] / 2 else -1
    # At these heights the arm still has an exterior side as well as its hem.
    ys = route[-1, 1] - np.array([2, 3, 4, 5, 6, 8]) * unit
    order = np.argsort(route[:, 1])
    xs = np.interp(ys, route[order, 1], route[order, 0])
    offsets = np.arange(-20., 18.1, .5)
    grid_x = xs[:, None] + inward * unit * offsets
    grid_y = np.broadcast_to(ys[:, None], grid_x.shape)
    inside_image = ((grid_x >= 0).all(axis=1) & (grid_x <= rgb.shape[1] - 1).all(axis=1)
                    & (ys >= 0) & (ys <= rgb.shape[0] - 1))
    if inside_image.sum() < 5:
        return None
    # A 4-pixel halo avoids blurring in unrelated walls or image borders.
    x0 = max(0, int(np.floor(grid_x.min())) - 4)
    y0 = max(0, int(np.floor(ys.min())) - 4)
    x1 = min(rgb.shape[1], int(np.ceil(grid_x.max())) + 5)
    y1 = min(rgb.shape[0], int(np.ceil(ys.max())) + 5)
    lab = cv2.cvtColor(rgb[y0:y1, x0:x1], cv2.COLOR_RGB2LAB).astype(np.float32)
    lab = cv2.GaussianBlur(lab, (0, 0), .85)
    colors = cv2.remap(lab, np.float32(grid_x - x0), np.float32(grid_y - y0), cv2.INTER_LINEAR,
                       borderMode=cv2.BORDER_REPLICATE)
    return colors, offsets, inside_image


def _tracks_inner_edge(rgb, route_px):
    """True only if several independent rows enter the arm well outside the proposed tape."""
    scan = _outside_scanlines(rgb, route_px)
    if scan is None:
        return False
    colors, offsets, visible = scan
    outside = np.median(colors[:, offsets < -12], axis=1)
    inside = np.median(colors[:, (offsets > 5) & (offsets < 14)], axis=1)
    direction = inside - outside
    contrast = np.linalg.norm(direction, axis=1)
    direction /= np.maximum(1, contrast[:, None])
    progress = np.einsum('rc,rtc->rt', direction, colors - outside[:, None])
    fabric = progress >= np.maximum(8, .45 * contrast[:, None])
    # Positive evidence requires a continuous strip beyond the expected wall.
    runs = np.lib.stride_tricks.sliding_window_view(fabric, 4, axis=1)
    entered = np.any(runs[:, offsets[:-3] <= -5].all(axis=2), axis=1)
    return np.sum(visible & (contrast >= 18) & entered) >= 5


def refined_square_hem_path(rgb, route_px, cap_width_px):
    """Keep the existing route if the proposed terminal segment follows an interior edge."""
    proposed = _supported_hem_path(rgb, route_px, cap_width_px)
    if proposed is None or _tracks_inner_edge(rgb, proposed):
        return None
    return proposed
