"""Check the final lower junction of a square arm's C2 tape in image pixels."""

import cv2
import numpy as np

from square_hem_refine import _colors


def _signed_contrast(vectors, reference):
    direction = np.median(vectors[:, reference], axis=1)
    direction /= np.maximum(1, np.linalg.norm(direction, axis=1, keepdims=True))
    return np.sum(vectors * direction[:, None], axis=-1)


def _hem_response(lab, end, inward, offsets, slopes, stations, half_width, quantile):
    """Score competing hem lines by the weakest of four separate fabric sections."""
    x = end[0] + inward * stations
    y = end[1] + offsets[:, None] + slopes[:, None] * stations
    grid = np.stack(np.broadcast_arrays(x, y), axis=-1)
    above, below, center = [
        _colors(lab, grid + [0, dy]) for dy in (-half_width, half_width, 0)
    ]
    responses = []
    for change in (above - below, 0.5 * (above + below) - center):
        signed = _signed_contrast(change, slice(None))
        weakest = np.min(
            [
                np.quantile(section, quantile, axis=1)
                for section in np.array_split(signed, 4, axis=1)
            ],
            axis=0,
        )
        responses.append(weakest)
    return np.maximum(*responses)


def _check_remote_hems(rgb, end, width, inward):
    # The broad search can find a strong rail at the wrong height. The narrow
    # search independently checks for a sustained rail near the proposed tip.
    lab = cv2.GaussianBlur(
        cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32), (0, 0), 1
    )
    slopes, shifts = np.meshgrid(
        np.linspace(-0.24, 0.24, 25),
        np.arange(-round(0.40 * width), round(0.40 * width) + 0.1, 1.0),
    )
    slopes, shifts = slopes.ravel(), shifts.ravel()
    broad = np.maximum(
        0,
        _hem_response(
            lab,
            end,
            inward,
            shifts,
            slopes,
            np.linspace(0.48, 1.50, 39) * width,
            max(1.6, 0.026 * width),
            0.25,
        ),
    )
    winner = np.argmax(broad - 0.18 * abs(shifts) - 3 * abs(slopes))
    broad_strength = float(broad[winner])
    broad_shift = float(shifts[winner])

    step = np.clip(width / 70, 0.65, 1.45)
    slopes, shifts = np.meshgrid(
        np.linspace(-0.22, 0.22, 23), np.arange(-0.13 * width, 0.13 * width + 0.1, step)
    )
    slopes, shifts = slopes.ravel(), shifts.ravel()
    narrow = _hem_response(
        lab,
        end,
        inward,
        shifts,
        slopes,
        np.linspace(0.38, 1.42, 49) * width,
        max(1.6, 0.025 * width),
        0.23,
    )
    penalty = 0.30 * abs(shifts) + 3 * abs(slopes)
    winner = np.argmax(narrow - penalty)
    return (
        broad_strength,
        broad_shift,
        dict(
            strength=float(narrow[winner]),
            offset=float(shifts[winner]),
            slope=float(slopes[winner]),
        ),
    )


def _local_response(lab, starts, directions, scale, hem):
    stations = (
        np.array([1.6, 2.7, 4, 5.5, 7, 9, 11, 13, 16, 19, 22, 25, 29, 33]) * scale
    )
    half_widths = scale * np.clip(0.22 * stations / scale, 1.35, 2.5)
    bands = (slice(0, 3), slice(3, 6), slice(6, 10), slice(10, None))
    responses = []
    for angle in directions:
        tangent = np.array([np.cos(angle), np.sin(angle)])
        normal = tangent[::-1] * [-1, 1]
        grid = starts[:, None] + stations[:, None] * tangent
        above = _colors(lab, grid - half_widths[:, None] * normal)
        below = _colors(lab, grid + half_widths[:, None] * normal)
        changes = [above - below]
        if hem:
            changes.append(0.5 * (above + below) - _colors(lab, grid))
        for change in changes:
            signed = _signed_contrast(change, slice(6, None))
            evidence = np.stack(
                [np.quantile(signed[:, band], 0.25, axis=1) for band in bands], axis=-1
            )
            # A real turn may leave the straight sampling ray in its last band.
            responses.append(
                np.maximum(
                    0.8 * np.min(evidence[:, :3], axis=1), np.min(evidence, axis=1)
                )
            )
    return np.maximum.reduce(responses)


def assess_square_c2(rgb, route_px, cap_width_px):
    """Return supported, contradicted, or insufficient and the image evidence."""
    path = np.asarray(route_px, dtype=float)
    if (
        path.ndim != 2
        or path.shape[1] != 2
        or len(path) < 2
        or not np.isfinite(path).all()
    ):
        return "insufficient", {}
    width = float(cap_width_px)
    end = path[-1]
    height = np.linalg.norm(end - path[0])
    if not np.isfinite(width) or width < 2 or height < 8:
        return "insufficient", {}
    scale = np.clip(height / 240, 0.65, 1.65)
    inward = 1 if end[0] < rgb.shape[1] / 2 else -1
    lab = cv2.GaussianBlur(
        cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32), (0, 0), 0.85
    )
    levels = end[1] - np.array([0.08, 0.20]) * height
    order = np.argsort(path[:, 1])
    x = np.interp(levels, path[order, 1], path[order, 0])
    wall_angle = np.arctan2(-1.0, -(x[0] - x[1]) / (0.12 * height))
    hem_angle = 0 if inward == 1 else np.pi

    dy, dx = np.meshgrid(np.arange(-3, 3.1, 1) * scale, np.arange(-3, 3.1, 1) * scale)
    starts = end + np.stack((dx.ravel(), dy.ravel()), axis=1)
    wall = _local_response(
        lab, starts, wall_angle + np.deg2rad(np.linspace(-20, 20, 9)), scale, False
    )
    hem = _local_response(
        lab, starts, hem_angle + np.deg2rad(np.linspace(-23, 23, 13)), scale, True
    )
    opposite = np.deg2rad(np.linspace(-12, 12, 5))
    below = _local_response(lab, starts, wall_angle + np.pi + opposite, scale, False)
    outside = _local_response(lab, starts, hem_angle + np.pi + opposite, scale, True)
    joint = (
        np.minimum(wall, hem)
        + 0.18 * np.minimum(wall + hem, 50)
        - 0.28 * np.hypot(dx, dy).ravel() / scale
    )
    best = np.argmax(joint)
    strength, shift, remote = _check_remote_hems(rgb, end, width, inward)
    local = bool(min(wall[best], hem[best]) >= 6)
    strong_local = bool(
        min(wall[best], hem[best]) >= 24
        and below[best] < 4
        and outside[best] < 4
    )
    min_remote = 5.5 if strong_local else 7.0
    lateral = bool(
        remote["strength"] >= max(min_remote, 0.20 * strength)
        and abs(remote["offset"]) <= max(3.0, 0.09 * width)
    )
    continued_wall = bool(wall[best] >= 8 and below[best] >= 8 and hem[best] < 5)
    displaced_rail = bool(
        strength >= 16
        and abs(shift / width) > 0.15
        and remote["strength"] < 0.20 * strength
    )
    rays = dict(
        wall=float(wall[best]),
        hem=float(hem[best]),
        continuesBelow=float(below[best]),
        continuesOutside=float(outside[best]),
        nearScore=float(joint[best]),
        railStrength=strength,
        railShift=shift,
        railRelShift=shift / width,
        scale=float(scale),
        capHeight=float(height),
        capWidth=width,
        probe=starts[best].tolist(),
    )
    evidence = dict(
        local=local,
        lateral=lateral,
        continuedWall=continued_wall,
        displacedRail=displaced_rail,
        rays=rays,
        independentHem=remote,
    )
    if local and lateral:
        return "supported", evidence
    if continued_wall or displaced_rail:
        return "contradicted", evidence
    return "insufficient", evidence
