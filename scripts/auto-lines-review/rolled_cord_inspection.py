"""Photographed piping for inspection of an unresolved printed-right rolled cap."""

import cv2
import numpy as np
from PIL import Image
from scipy.interpolate import PchipInterpolator


LEVELS = np.linspace(-0.52, 0.095, 32)


def _crossings(contour):
    """Walk a continuous contour on each side of its crossing of the tape."""
    for cut in np.flatnonzero(np.diff(contour[:, 1] >= 0)):
        if contour[cut + 1, 1] > contour[cut, 1]:
            points, middle = contour, cut
        else:
            points, middle = contour[::-1], len(contour) - 2 - cut
        halves = []
        for direction in (-1, 1):
            index = middle if direction < 0 else middle + 1
            half = []
            furthest = -np.inf
            while 0 <= index < len(points):
                point = points[index]
                height = direction * point[1]
                if (
                    height < furthest - 0.045
                    or abs(point[0] - points[middle, 0]) > 0.95
                ):
                    break
                half.append(point)
                furthest = max(furthest, height)
                if height > 0.8:
                    break
                index += direction
            halves.append(half)
        walk = np.array(halves[0][::-1] + halves[1])
        heights, indices = np.unique(walk[:, 1], return_index=True)
        if heights[0] > LEVELS[0] or heights[-1] < LEVELS[-1]:
            continue
        track = np.interp(LEVELS, heights, walk[indices, 0])
        if (
            np.abs(np.diff(track)).max() <= 0.085
            and -0.25 < np.interp(0, LEVELS, track) < 0.82
        ):
            yield track


def _ridge(profile, offsets, track):
    """Choose crest or trough against both fabric banks through three sections."""
    best = None
    for sign in (1, -1):
        for half in (5, 9, 14):
            core = profile[:, half:-half]
            response = np.minimum(
                sign * (core - profile[:, : -2 * half]),
                sign * (core - profile[:, 2 * half :]),
            )
            # Choose the cross-edge offset above the station, then score the
            # same offset throughout all three disjoint parts of the cord.
            centers = offsets[half:-half]
            nearby = np.flatnonzero(abs(centers) <= 0.033)
            column = nearby[
                np.median(response[LEVELS < -0.14][:, nearby], axis=0).argmax()
            ]
            score = min(
                float(np.percentile(part, 35))
                for part in np.array_split(response[:, column], 3)
            )
            if best is None or score > best[0]:
                best = score, sign, track + centers[column]
    return best


def _observe(gray, scale, inner, width, axes, magnification):
    pitch = 1 / magnification
    u0, v0 = -0.45 * width, -1.55 * width
    u, v = np.meshgrid(
        np.arange(u0, 1.35 * width + pitch, pitch),
        np.arange(v0, 0.6 * width + pitch, pitch),
    )
    pixels = inner + u[:, :, None] * axes[0] + v[:, :, None] * axes[1]
    native = ((pixels + 0.5) * scale - 0.5).astype(np.float32)
    patch = cv2.remap(gray, native[:, :, 0], native[:, :, 1], cv2.INTER_LINEAR)
    smooth = cv2.GaussianBlur(patch, (5, 5), 1.0)
    edges = cv2.Canny(smooth, 16, 32, L2gradient=True)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)

    raw = patch.astype(np.float32)
    offsets = np.linspace(-0.075, 0.075, 61)
    yy = np.broadcast_to(
        ((LEVELS * width - v0) / pitch)[:, None], (len(LEVELS), len(offsets))
    ).astype(np.float32)
    held = (LEVELS <= -0.20) | (LEVELS >= 0.065)
    candidates = []
    for contour in contours:
        local = (np.array([u0, v0]) + contour.reshape(-1, 2) * pitch) / width
        for track in _crossings(local):
            xx = (((track[:, None] + offsets) * width - u0) / pitch).astype(np.float32)
            profile = cv2.remap(raw, xx, yy, cv2.INTER_LINEAR)
            score, sign, crest = _ridge(profile, offsets, track)
            if score < 3:
                continue
            fraction = float(np.interp(0, LEVELS, crest))
            predicted = float(PchipInterpolator(LEVELS[held], crest[held])(0))
            if abs(predicted - fraction) * width < max(2.0, 0.04 * width):
                candidates.append((score, sign, fraction, crest))
    return sorted(candidates, key=lambda item: -item[0])


def _bright_bank(original, scale, inner, width, axes):
    """Locate a raised crest independently of the Canny edge and its polarity."""
    stations = np.linspace(-0.49, 0.09, 30)
    offsets = np.arange(-0.25 * width, 1.25 * width + 0.51, 0.5)
    pixels = (
        inner
        + offsets[None, :, None] * axes[0]
        + stations[:, None, None] * width * axes[1]
    )
    native = ((pixels + 0.5) * scale - 0.5).astype(np.float32)
    # Crop the grayscale exposure before converting to floating point.
    origin = np.maximum(0, np.floor(native.min(axis=(0, 1)) - 1)).astype(int)
    end = np.minimum(
        original.shape[1::-1], np.ceil(native.max(axis=(0, 1)) + 2)
    ).astype(int)
    if np.any(end <= origin):
        return 0.0, 0.0
    crop = original[origin[1] : end[1], origin[0] : end[0]]
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY).astype(np.float32)
    local = (native - origin).astype(np.float32)
    samples = cv2.remap(
        gray,
        local[:, :, 0],
        local[:, :, 1],
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    fractions = np.linspace(0.14, 0.86, 73)
    slopes = np.arange(-1, 1.001, 0.05)
    x = (
        fractions[None, None, :] + slopes[:, None, None] * stations[None, :, None]
    ) * width
    columns = np.clip(np.rint((x - offsets[0]) / 0.5).astype(int), 0, len(offsets) - 1)
    best_score, best_fraction = -np.inf, 0.0
    for bank in (0.015, 0.03, 0.05):
        step = max(2, round(bank * width / 0.5))
        response = np.minimum(
            samples - np.roll(samples, step, axis=1),
            samples - np.roll(samples, -step, axis=1),
        )
        response[:, :step] = response[:, -step:] = -255
        values = response[np.arange(len(stations))[None, :, None], columns]
        scores = np.minimum.reduce(
            [np.median(part, axis=1) for part in np.array_split(values, 3, axis=1)]
        )
        slope_idx, frac_idx = np.unravel_index(scores.argmax(), scores.shape)
        if scores[slope_idx, frac_idx] > best_score:
            best_score = float(scores[slope_idx, frac_idx])
            best_fraction = float(fractions[frac_idx])
    return best_score, best_fraction


def _spill_samples(polygon, working_route, scale, size):
    # Rasterize the selected polygon at the original exposure's resolution.
    # Round after moving working pixel centers into the native crop.
    points = (polygon + 0.5) * scale - 0.5
    pad = max(22 * scale[0], 0.22 * np.max(np.ptp(points, axis=0)))
    origin = np.maximum(0, np.floor(points.min(0) - pad)).astype(int)
    end = np.minimum(size, np.ceil(points.max(0) + pad)).astype(int)
    if np.any(end <= origin):
        return 101
    owner = np.zeros(tuple((end - origin)[::-1]), np.uint8)
    cv2.fillPoly(owner, [np.rint(points - origin).astype(np.int32)], 1)
    distance = cv2.distanceTransform(1 - owner, cv2.DIST_L2, 5)
    pixels = np.rint(
        (np.linspace(*working_route, 101) + 0.5) * scale - 0.5 - origin
    ).astype(int)
    inside = np.all((pixels >= 0) & (pixels < end - origin), axis=1)
    x, y = pixels[inside].T
    return int((~inside).sum() + (distance[y, x] > scale[0]).sum())


def inspect_rolled_cord(original, size, polygon, proposal):
    """Return optional read-only inspection geometry in normalized full-photo units."""
    if (
        original is None
        or polygon is None
        or proposal.get("status") != "unresolved"
        or proposal.get("side") != "right"
    ):
        return None
    size = np.asarray(size)
    outer, inner = np.asarray(proposal["route"], dtype=float) * size
    width = np.linalg.norm(outer - inner)
    if outer[0] <= inner[0] or width <= 8:
        return None
    axis = (outer - inner) / width
    axes = np.array([axis, [-axis[1], axis[0]]])
    native_size = np.asarray(original.shape[1::-1])
    if np.any(native_size >= 32767):  # OpenCV remap requires dimensions below SHRT_MAX.
        return None
    scale = native_size / size
    gray = np.asarray(Image.fromarray(original).convert("L"))
    observations = [
        _observe(gray, scale, inner, width, axes, mag) for mag in (0.88, 1.45)
    ]
    if not all(observations):
        return None
    best = [group[0] for group in observations]
    if best[0][1] != best[1][1]:
        return None
    fraction = np.mean([peak[2] for peak in best])
    # Competing optical edges must agree even when they have opposite polarity.
    if any(
        abs(peak[2] - fraction) * width > max(2, 0.04 * width)
        for group in observations
        for peak in group
    ):
        return None
    shift = fraction * width
    if shift <= max(8, 0.15 * width):
        return None
    bright_score, bright_fraction = _bright_bank(original, scale, inner, width, axes)
    crest_gap = abs(bright_fraction - fraction) * width
    if bright_score < 5 or crest_gap > max(2, 0.04 * width):
        return None
    revised = np.array([outer, inner + shift * axis])
    spill = _spill_samples(np.asarray(polygon), revised, scale, native_size)
    if spill / 101 > 0.02:
        return None
    cord = inner + width * (best[1][3][:, None] * axes[0] + LEVELS[:, None] * axes[1])
    cord = cord / size
    if np.any((cord < 0) | (cord > 1)):
        return None
    return dict(
        originalRoute=proposal["route"],
        route=(revised / size).tolist(),
        observedCord=cord.tolist(),
        originalReason=proposal["reason"],
        reason="The inner endpoint meets a photographed raised cord. The guide crossing height remains uncertain.",
        cordEvidence=dict(
            workingSize=size.tolist(),
            inwardShiftPx=float(shift),
            spillSamples=spill,
            sampleCount=101,
            contourPolarity="bright" if best[0][1] > 0 else "dark",
            scaleContrasts=[float(peak[0]) for peak in best],
            raisedCrest=((inner + bright_fraction * width * axis) / size).tolist(),
            raisedCrestContrast=bright_score,
            crestToTracePx=float(crest_gap),
        ),
    )
