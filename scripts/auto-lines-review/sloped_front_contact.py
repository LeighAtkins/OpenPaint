"""Verify and register the common G1/H1 front junction of a sloped arm."""

import cv2
import numpy as np


def _registered_corner(rgb, rail, wall, hem):
    """Trace the photographed upper and front borders in a diagonal coordinate frame."""
    width = np.linalg.norm(hem[-1] - hem[0])
    if width < 110 or np.linalg.norm(rail[-1] - wall[0]) > 3:
        return None
    sign = np.sign(rail[-1, 0] - rail[0, 0])
    center = rail[-1]
    forward = np.array([sign, 1]) / np.sqrt(2)
    inside = np.array([-sign, 1]) / np.sqrt(2)
    path = np.concatenate([rail, wall[1:]]) - center
    arc = np.r_[0, np.linalg.norm(np.diff(path, axis=0), axis=1).cumsum()]
    steps = np.linspace(0, arc[-1], int(arc[-1]) + 1)
    joined = np.column_stack([np.interp(steps, arc, v) for v in path.T])
    stations = joined @ forward
    normals = joined @ inside
    span = max(31, round(0.095 * width))
    stations_local = np.arange(-span, span + 1)
    first = np.argmin(abs(stations - stations_local[0]))
    last = np.argmin(abs(stations - stations_local[-1]))
    if last <= first or not np.all(np.diff(stations[first : last + 1]) > -0.6):
        return None
    order = np.argsort(stations[first : last + 1])
    expected = np.interp(
        stations_local,
        stations[first : last + 1][order],
        normals[first : last + 1][order],
    )
    band = max(10, round(0.043 * width))
    offsets = np.arange(-band, band + 1)
    positions = (
        center
        + stations_local[:, None, None] * forward
        + (expected[:, None] + offsets[None, :])[:, :, None] * inside
    )
    lab = cv2.cvtColor(
        cv2.GaussianBlur(rgb.astype(np.float32) / 255, (3, 3), 0), cv2.COLOR_RGB2Lab
    )

    def sample(offset):
        pos = positions + offset * inside
        return cv2.remap(
            lab,
            pos[..., 0].astype("float32"),
            pos[..., 1].astype("float32"),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

    gap = max(2, 0.004 * width)
    inside_colour = sample(gap)
    outside_colour = sample(-gap)
    contrast = np.linalg.norm(inside_colour - outside_colour, axis=2)
    owner = sample(max(8, 0.024 * width))[:, band]
    neighbor = sample(-max(9, 0.033 * width))[:, band]

    def distance(a, b):
        return np.linalg.norm(a - b, axis=-1)

    affinity = (
        distance(inside_colour, neighbor[:, None])
        - distance(inside_colour, owner[:, None])
        + distance(outside_colour, owner[:, None])
        - distance(outside_colour, neighbor[:, None])
    )
    score = (
        np.minimum(contrast, 35)
        + 0.25 * np.clip(affinity, -28, 28)
        - 0.24 * abs(offsets)
    )
    delta = offsets[:, None] - offsets
    cost = 1.7 * abs(delta) + np.where(abs(delta) > 2, 1e6, 0)
    best = score[0]
    parents = []
    for row in score[1:]:
        v = best[:, None] - cost
        parents.append(v.argmax(0))
        best = row + v.max(0)
    chosen = [int(best.argmax())]
    for par in parents[::-1]:
        chosen.append(par[chosen[-1]])
    chosen = np.array(chosen[::-1])
    rows = np.arange(len(stations_local))
    curve = positions[rows, chosen]
    phase = (curve - center) @ inside
    smooth = cv2.GaussianBlur(phase[None], (0, 0), max(1.2, 0.005 * width))[0]
    # The equal-angle station is the outer support point between horizontal and vertical.
    center_window = abs(stations_local) < span * 0.55
    junction = np.argmin(np.where(center_window, smooth, np.inf))
    photo = contrast[rows, chosen]
    surface = affinity[rows, chosen]
    support_radius = max(4, round(0.012 * width))
    # Reject an absent material boundary at the measured station or a jump onto
    # a nearly orthogonal edge. Compare tangents on either side of the turn.
    if (
        min(
            np.median(z)
            for z in np.array_split(
                photo[junction - support_radius : junction + support_radius + 1], 3
            )
        )
        < 3
    ):
        return None
    if (
        min(
            np.median(z)
            for z in np.array_split(
                surface[junction - support_radius : junction + support_radius + 1], 3
            )
        )
        < 2
    ):
        return None
    if np.quantile(abs(np.gradient(smooth)), 0.97) > 1.65:
        return None
    if (
        min(
            np.mean((np.gradient(smooth) < -0.17)[:junction]),
            np.mean((np.gradient(smooth) > 0.17)[junction:]),
        )
        < 0.50
    ):
        return None
    # Extrapolate over the contact from independently traced flanks, and compare
    # the actual position of the transition to the predicted continuation.
    window = max(16, round(0.038 * width))
    offset = (stations_local - stations_local[junction]) / window
    flank = (abs(offset) > 0.72) & (abs(offset) < 1.75)
    if sum(flank & (offset > 0)) < 5 or sum(flank & (offset < 0)) < 5:
        return None
    fit = np.polyfit(offset[flank], phase[flank], 2)
    disagreement = abs(np.polyval(fit, offset) - phase)
    if np.quantile(disagreement[abs(offset) < 0.55], 0.9) > max(2.8, 0.007 * width):
        return None
    # A copied top seam may land exactly on the inferred front corner, yet its
    # fibers and edge still run horizontally. Measure the actual local normal
    # independently of the connected path's step direction.
    pixel_x, pixel_y = np.rint(curve[junction]).astype(int)
    radius = max(4, round(0.012 * width))
    tile = lab[
        pixel_y - radius - 2 : pixel_y + radius + 3,
        pixel_x - radius - 2 : pixel_x + radius + 3,
        0,
    ]
    if tile.shape != (2 * radius + 5, 2 * radius + 5):
        return None
    gradient_x = cv2.Sobel(tile, cv2.CV_32F, 1, 0)[2:-2, 2:-2]
    gradient_y = cv2.Sobel(tile, cv2.CV_32F, 0, 1)[2:-2, 2:-2]
    xx, yy = np.meshgrid(np.arange(-radius, radius + 1), np.arange(-radius, radius + 1))
    weight = np.exp(-(xx**2 + yy**2) / (2.0 * (0.57 * radius) ** 2))
    axes = np.stack([gradient_x, gradient_y]).reshape(2, -1)
    values, vectors = np.linalg.eigh((axes * weight.ravel()) @ axes.T)
    expected_normal = inside - (fit[1] / window) * forward
    cosine = abs(vectors[:, -1] @ expected_normal) / np.linalg.norm(expected_normal)
    if cosine < np.cos(np.radians(22)) or values[-1] < 0.74 * sum(values):
        return None
    # Sample the cushion-facing cloth on both flanks and at the bend. An
    # unrelated complete corner can have the right tangent but different fabric.
    material_samples = []
    for along in (
        np.arange(-1.85, -1.05, 0.08),
        np.linspace(-0.19, 0.19, 9),
        np.arange(1.05, 1.85, 0.08),
    ):
        ti = np.clip(
            np.rint(junction + along * window).astype(int), 0, len(stations_local) - 1
        )
        tangent = np.gradient(smooth, stations_local)
        inward = inside - tangent[ti, None] * forward
        inward /= np.linalg.norm(inward, axis=1)[:, None]
        offsets = np.arange(max(3, 0.009 * width), max(6, 0.021 * width), 1)
        sample_pos = curve[ti, None] + inward[:, None] * offsets[None, :, None]
        tile = cv2.remap(
            lab,
            np.float32(sample_pos[..., 0]),
            np.float32(sample_pos[..., 1]),
            cv2.INTER_LINEAR,
        )
        material_samples.append(np.median(tile.reshape(-1, 3), axis=0))
    left, local, right = material_samples
    # Permit the illumination change between rails without admitting a
    # center whose colour lies beyond both observed cloth distributions.
    line = right - left
    station = np.clip((local - left) @ line / max(1, line @ line), 0, 1)
    residual = np.linalg.norm(local - (left + station * line))
    if residual > max(7, 0.45 * np.linalg.norm(line)):
        return None
    smoothed = cv2.GaussianBlur(phase[None], (0, 0), max(1.4, 0.004 * width))[0]
    taper = np.clip((span - abs(stations_local)) / (0.03 * width), 0, 1)
    surface_normal = expected + taper * (smoothed - expected + 1.4)
    curve = (
        center + stations_local[:, None] * forward + surface_normal[:, None] * inside
    )

    # Preserve the original vertices away from the local correction. Simplify
    # each half of the new arc independently so the shared junction is retained.
    def compact(piece):
        return cv2.approxPolyDP(np.float32(piece), 0.48, False).reshape(-1, 2)

    original = path + center
    upper = np.vstack([original[arc < steps[first]], compact(curve[: junction + 1])])
    front = np.vstack([compact(curve[junction:]), original[arc > steps[last]]])
    return upper, front


def _near_crest(rgb, rail, hem):
    """Bring a rail that follows background texture onto a continuous lit fabric rim."""
    width = np.linalg.norm(hem[-1] - hem[0])
    sign = np.sign(rail[-1, 0] - rail[0, 0])
    along = sign * rail[:, 0]
    columns = np.arange(np.ceil(along[0]), np.floor(along[-1]) + 1, dtype=int)
    if len(columns) < 30:
        return rail
    x = columns * int(sign)
    if x.min() < 0 or x.max() >= rgb.shape[1]:
        return rail
    order = np.argsort(along)
    baseline = np.interp(columns, along[order], rail[order, 1])

    def smooth(profile, sigma):
        return cv2.GaussianBlur(profile.astype(float)[None], (0, 0), sigma)[0]

    # Follow offsets relative to the curved seed in its own orientation. Bound the
    # search to the local outer arm. A stripe must rise above *both* flanks.
    seed = smooth(baseline, max(1.5, 0.012 * width))
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    lab = cv2.GaussianBlur(lab, (0, 0), max(0.7, 0.002 * width))
    radius = max(3, round(0.026 * width))
    flank = max(3, round(0.019 * width))
    offsets = np.arange(-radius, radius + 1)
    ys = seed[:, None] + offsets

    def rows(y):
        return np.clip(np.rint(y).astype(int), 0, len(lab) - 1)

    light = lab[:, :, 0]
    mid = light[rows(ys), x[:, None]]
    contrast = mid - np.maximum(light[rows(ys - flank), x[:, None]],
                                light[rows(ys + flank), x[:, None]])
    contrast = cv2.GaussianBlur(contrast, (1, 0), max(1, 0.004 * width))
    costs = 0.35 * abs(offsets) - np.clip(contrast, -12, 28)
    state = costs[0]
    parents = []
    for cost in costs[1:]:
        moves = np.stack([np.r_[np.inf, state[:-1]] + 2, state,
                          np.r_[state[1:], np.inf] + 2])
        parents.append(moves.argmin(axis=0) - 1)
        state = cost + moves.min(axis=0)
    trace = [int(state.argmin())]
    for move in reversed(parents):
        trace.append(trace[-1] + move[trace[-1]])
    indices = np.asarray(trace[::-1])
    stations = np.arange(len(x))
    rim = smooth(ys[stations, indices], max(1, 0.005 * width))
    strength = contrast[stations, indices]

    # An isolated bright object behind the sofa can also form a ridge. Require
    # a run where the original rail disagrees with the *inward* cloth and the
    # proposed rim belongs to it. Apply only within its connected lit segment.
    old = lab[rows(baseline), x]
    cloth = lab[rows(rim + max(3, 0.012 * width)), x]
    crest = lab[rows(rim), x]
    near_gain = np.linalg.norm(old - cloth, axis=1) - np.linalg.norm(crest - cloth, axis=1)
    witness = ((rim - baseline > 0.006 * width) & (strength > 5) &
               (near_gain > 14) & (np.linalg.norm(old - crest, axis=1) > 22))
    length = max(3, round(0.012 * width))
    connected = np.flatnonzero(strength > 1.5)
    weight = np.zeros(len(x))
    for segment in np.split(connected, np.where(np.diff(connected) > 1)[0] + 1):
        if len(segment) >= length and np.any(
            np.convolve(witness[segment].astype(int), np.ones(length), 'valid') == length
        ):
            weight[segment] = np.clip((strength[segment] - 1.5) / 3.5, 0, 1)
    if not weight.any():
        return rail

    # Keep both shared contacts. Move only inward to the outer portion of the
    # rim, so a more distant crest can never pull the tape onto the far arm.
    t = stations / (len(x) - 1)
    weight *= np.clip((t - 0.012) / 0.025, 0, 1) * np.clip((0.94 - t) / 0.025, 0, 1)
    correction = np.maximum(0, rim - baseline - 0.003 * width) * weight
    if correction.max() <= 0.5:
        return rail
    arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(rail, axis=0), axis=1))]
    samples = np.unique(np.r_[arc, np.arange(0, arc[-1])])
    dense = np.column_stack([np.interp(samples, arc, v) for v in rail.T])
    dense[:, 1] += np.interp(dense[:, 0] * sign, columns, correction, left=0, right=0)
    result = cv2.approxPolyDP(np.float32(dense), 0.45, False).reshape(-1, 2).astype(float)
    result[0], result[-1] = rail[0], rail[-1]
    return result


def sloped_front_contact(rgb, routes):
    """Replace both halves together, withholding both if the front contact is hidden."""
    by_label = {line["label"]: line for line in routes}
    others = [line for line in routes if line["label"] not in ("G1", "H1")]
    if not {"G1", "H1", "G4"} <= by_label.keys():
        return others
    size = np.array(rgb.shape[1::-1])

    def pixels(label):
        line = by_label[label]
        points = line.get("curvePoints") or [
            [line["x1"], line["y1"]],
            [line["x2"], line["y2"]],
        ]
        return np.asarray(points) * size

    pair = _registered_corner(rgb, pixels("G1"), pixels("H1"), pixels("G4"))
    if pair is None:
        return others
    rail, front = pair
    updated = {}
    for key, points in (("G1", _near_crest(rgb, rail, pixels("G4"))), ("H1", front)):
        points = points / size
        first, last = points[[0, -1]]
        updated[key] = dict(
            by_label[key],
            x1=float(first[0]),
            y1=float(first[1]),
            x2=float(last[0]),
            y2=float(last[1]),
            isCurve=True,
            curvePoints=points.tolist(),
            geometrySource="Sloped outer arm boundary through the photographed shared front turn.",
        )
    return [updated.get(line["label"], line) for line in routes]
