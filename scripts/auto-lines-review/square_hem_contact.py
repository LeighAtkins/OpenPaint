"""Check whether a square-arm C2 stopped at an object before its lower hem."""

import cv2
import numpy as np

from stable_cap_material import crosses_stable_material


def _separate_hem(gray, endpoint, x_per_y, inward, width):
    """Find a fabric-to-shadow transition spanning the middle of this cap."""
    h, w = gray.shape
    along = np.linspace(.23 * width, .72 * width, 47, dtype=np.float32)
    slopes = np.arange(-.45, .46, .025, dtype=np.float32)
    delta = max(1.4, .024 * width)
    shifts = np.arange(-max(10, .30 * width), max(20, .48 * width) + .1, .75)
    signals = np.full(len(shifts), -np.inf)

    # Evaluate bounded strips. OpenCV remap has a limit on output rows, and
    # the number of offsets scales with the apparent arm width.
    for start in range(0, len(shifts), 32):
        offsets = shifts[start:start + 32, None, None]
        x = endpoint[0] + inward * along + x_per_y * offsets
        y = endpoint[1] + offsets + slopes[:, None] * along
        valid = ((x >= 0) & (x <= w - 1) & (y >= delta) & (y <= h - 1 - delta)).all(axis=-1)
        x_map = np.broadcast_to(x, y.shape).reshape(-1, len(along)).astype(np.float32)
        y_map = y.reshape(x_map.shape).astype(np.float32)
        upper = cv2.remap(gray, x_map, y_map - delta, cv2.INTER_LINEAR)
        lower = cv2.remap(gray, x_map, y_map + delta, cv2.INTER_LINEAR)
        contrast = (upper - lower).reshape(y.shape)
        # A strong foot or rug edge in one interval cannot establish the hem.
        scores = np.minimum.reduce([
            np.quantile(band, .30, axis=-1) for band in np.array_split(contrast, 4, axis=-1)
        ])
        signals[start:start + len(offsets)] = np.where(valid, scores, -np.inf).max(axis=1)

    winner = int(np.argmax(signals))
    gap = shifts[winner]
    near = signals[np.abs(shifts) < 3].max()
    if signals[winner] < 12 or gap < max(6, .065 * width) or near > .7 * signals[winner]:
        return None
    return float(gap)


def _fabric_changes_in_gap(rgb, endpoint, x_per_y, inward, width, gap):
    """Compare material along the missing corner with fabric above and beside it."""
    h, w = rgb.shape[:2]
    inner = np.linspace(max(2, .035 * width), max(4, .085 * width), 9)
    rows = np.linspace(0, .70 * gap, 16)
    above = np.linspace(-max(12, .28 * width), -max(5, .105 * width), 18)
    beside = np.linspace(.16 * width, .32 * width, 22)
    sigma = max(.65, .008 * width)

    def positions(columns, offsets):
        u, v = np.meshgrid(columns, offsets)
        return (endpoint[0] + inward * u + x_per_y * v, endpoint[1] + v)

    grids = [positions(inner, rows), positions(inner, above), positions(beside, rows)]
    xs = np.concatenate([x.ravel() for x, _ in grids])
    ys = np.concatenate([y.ravel() for _, y in grids])
    if xs.min() < 0 or xs.max() > w - 1 or ys.min() < 0 or ys.max() > h - 1:
        return False
    pad = int(np.ceil(4 * sigma)) + 2
    x0, y0 = max(0, int(xs.min()) - pad), max(0, int(ys.min()) - pad)
    patch = rgb[y0:min(h, int(ys.max()) + pad + 1), x0:min(w, int(xs.max()) + pad + 1)]
    lab = cv2.cvtColor(patch, cv2.COLOR_RGB2LAB).astype(np.float32)
    lab = cv2.GaussianBlur(lab, (0, 0), sigma)
    gap_strip, upper_fabric, inner_fabric = [
        cv2.remap(lab, np.float32(x - x0), np.float32(y - y0), cv2.INTER_LINEAR,
                  borderMode=cv2.BORDER_REPLICATE) for x, y in grids
    ]

    def difference_from(reference):
        center = np.median(reference.reshape(-1, 3), axis=0)
        spread = np.quantile(np.linalg.norm(reference - center, axis=-1), .80)
        return np.linalg.norm(gap_strip - center, axis=-1) / (4 + spread)

    change = np.minimum(difference_from(upper_fabric), difference_from(inner_fabric))
    different_rows = np.quantile(change, .35, axis=1) > 2.5
    return bool(different_rows.mean() >= .5)


def blocked_square_hem(rgb, c2_points, crown_width_px):
    """Veto a shortened square-front C2 when visible material obstructs its lower contact.

    rgb is the native RGB photograph. c2_points contains its proposed outer arm
    height in (x, y) pixels. crown_width_px is the endpoint chord of C1 on the
    same cap in those pixels. A False result leaves the existing decision alone.
    """
    if crown_width_px is None:
        return False
    width = float(crown_width_px)
    route = np.asarray(c2_points, dtype=float)
    if (route.ndim != 2 or route.shape[1] != 2 or len(route) < 2
            or not np.isfinite(route).all() or not 4 <= width <= rgb.shape[1]):
        return False
    top, endpoint = sorted(route[[0, -1]], key=lambda point: point[1])
    height = endpoint[1] - top[1]
    if height < 4:
        return False
    x_per_y = (endpoint[0] - top[0]) / height
    inward = 1 if endpoint[0] < rgb.shape[1] / 2 else -1
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gray = cv2.GaussianBlur(gray, (0, 0), max(.7, .012 * width))
    gap = _separate_hem(gray, endpoint, x_per_y, inward, width)
    if gap is None:
        return False

    # The extrapolation only probes for an obstacle. It is never output as tape.
    direction = np.array([x_per_y, 1.0])
    probe = np.stack([endpoint - max(12, .25 * width) * direction,
                      endpoint + gap * direction])
    if (probe < 0).any() or (probe > np.asarray(rgb.shape[1::-1]) - 1).any():
        return False
    return (crosses_stable_material(rgb, probe)
            or _fabric_changes_in_gap(rgb, endpoint, x_per_y, inward, width, gap))
