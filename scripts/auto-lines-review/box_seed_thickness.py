"""Recover a boxed cushion thickness from two independently photographed rails."""

import cv2
import numpy as np
from box_gusset import _verify_contacts


def _fit_continuous_rail(observed, x):
    ok = np.ones(len(x), bool)
    for _ in range(3):
        if ok.sum() < 5:
            return None
        cf = np.polyfit(x[ok], observed[ok], 1)
        ok = abs(observed - np.polyval(cf, x)) < max(2, np.ptp(x) * 0.06)
    return np.polyval(cf, x)


def boxed_seed_thickness(rgb, polygon, front, seed, profile):
    """Return normalized D contacts for a boxed seat with corroborating same-owner tapes.

    The member's D seed fixes its station and projected direction. Both rails
    must be photographed on either side of that station and at the endpoints.
    """
    size = np.array(rgb.shape[1::-1])
    if front.shape != (2, 2) or seed.shape != (2, 2):
        return None
    if not np.isfinite(front).all() or not np.isfinite(seed).all():
        return None
    front_rail = front
    if seed[0, 1] > seed[1, 1]:
        seed = seed[::-1]
    if front_rail[0, 0] > front_rail[1, 0]:
        front_rail = front_rail[::-1]
    width = np.linalg.norm(front_rail[1] - front_rail[0])
    seed_length = np.linalg.norm(seed[1] - seed[0])
    if width < 90 or not 0.012 * width < seed_length < 0.40 * width:
        return None
    rail_axis = (front_rail[1] - front_rail[0]) / width
    depth_axis = (seed[1] - seed[0]) / seed_length
    if depth_axis[1] < 0.85 or abs(depth_axis @ rail_axis) > 0.55:
        return None
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(polygon)], 1)
    half = max(14, round(0.065 * width))
    above = round(0.14 * width)
    below = round(min(0.42 * width, max(0.22 * width, seed_length + 0.11 * width)))
    off = np.arange(-half, half + 1, dtype=float)
    depth = np.arange(-above, below + 1, dtype=float)
    grid = seed[0] + off[None, :, None] * rail_axis + depth[:, None, None] * depth_axis
    if (grid[above, half] < 3).any() or (size - grid[above, half] < 3).any():
        return None
    xx = np.float32(grid[..., 0])
    yy = np.float32(grid[..., 1])
    rectified = cv2.remap(
        rgb, xx, yy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    )
    owner_mask = cv2.remap(mask, xx, yy, cv2.INTER_NEAREST).astype(bool)
    if np.min(owner_mask.sum(axis=0)) < 7:
        return None
    hem = len(depth) - 1 - np.argmax(owner_mask[::-1], axis=0)
    if np.min(hem) < 0.045 * width + 6 or np.max(hem) > len(depth) - 5:
        return None
    if (grid[hem, np.arange(len(off))] < 3).any() or (
        size - grid[hem, np.arange(len(off))] < 3
    ).any():
        return None
    x = np.arange(len(off))
    if np.max(abs(np.diff(hem))) > max(4, 0.027 * width):
        return None
    seed_hem = _fit_continuous_rail(hem.astype(float), off)
    if seed_hem is None:
        return None
    lab = cv2.cvtColor(
        cv2.GaussianBlur(rectified.astype("float32") / 255, (3, 3), 0),
        cv2.COLOR_RGB2Lab,
    )
    g = lab[..., 0] * 2.55
    gap = max(2, round(0.006 * width))

    def at(cube, track, delta=0):
        ys = np.clip(np.rint(track + delta).astype(int), 0, len(depth) - 1)
        return cube[ys, np.broadcast_to(x, ys.shape)]

    # The winning lower edge must separate the same local cloth from its exterior.
    shift = np.arange(-round(0.033 * width), round(0.033 * width) + 1)[:, None]
    lower = seed_hem + shift
    inside = at(lab, lower, -gap)
    outside = at(lab, lower, gap)
    gusset_color = at(lab, seed_hem, -max(5, 2 * gap))
    background = at(lab, seed_hem, max(6, 3 * gap))
    change = np.linalg.norm(inside - outside, axis=-1)
    own = np.linalg.norm(outside - gusset_color, axis=-1) - np.linalg.norm(
        inside - gusset_color, axis=-1
    )
    ext = np.linalg.norm(inside - background, axis=-1) - np.linalg.norm(
        outside - background, axis=-1
    )
    diff = np.minimum(change, np.minimum(own, ext)) - 0.26 * abs(shift)
    selected = diff.argmax(axis=0)
    hem_strength = diff[selected, x]
    observed_hem = lower[selected, x]
    hem = _fit_continuous_rail(observed_hem, off)
    if (
        hem is None
        or min(np.median(h) for h in np.array_split(hem_strength, 5)) < 4
        or abs(hem[half] - observed_hem[half]) > 3
    ):
        return None
    if abs((hem[-1] - hem[0]) / len(off)) > 0.65:
        return None
    low = max(5, int(above - 0.14 * width))
    high = min(round(hem[half] - 0.013 * width), round(above + 0.18 * width))
    if high <= low:
        return None
    # Independently find a narrow welt sustained on both flanks of the D station.
    heights, slopes = np.meshgrid(
        np.arange(low, high + 1), np.linspace(-0.48, 0.48, 25)
    )
    lines = heights.reshape(-1, 1) + slopes.reshape(-1, 1) * off
    mid = at(g, lines)
    f1 = at(g, lines, -gap)
    f2 = at(g, lines, gap)
    wide1 = at(g, lines, -2 * gap)
    wide2 = at(g, lines, 2 * gap)
    signed = np.stack(
        [
            np.maximum(
                np.minimum(mid - f1, mid - f2),
                0.65 * np.minimum(mid - wide1, mid - wide2),
            ),
            np.maximum(
                np.minimum(f1 - mid, f2 - mid),
                0.65 * np.minimum(wide1 - mid, wide2 - mid),
            ),
        ]
    )
    best = None
    valid = (lines.min(axis=1) > 2) & (
        (hem - lines).min(axis=1) > max(6, 0.015 * width)
    )
    valid &= np.abs((hem - lines).mean(axis=1) - seed_length) < max(
        0.14 * width, 0.68 * seed_length
    )
    valid &= np.ptp(hem - lines, axis=1) < 0.065 * width
    for polarity in range(2):
        sig = signed[polarity]
        bands = np.stack(
            [np.quantile(s, 0.42, axis=1) for s in np.array_split(sig, 7, axis=1)],
            axis=1,
        )
        good = valid & (bands.min(axis=1) > 1.3) & (np.median(bands, axis=1) > 3.6)
        if not good.any():
            continue
        metric = (
            np.quantile(bands, 0.23, axis=1)
            + 0.33 * np.median(bands, axis=1)
            - 0.032 * abs(heights.ravel() - above)
        )
        metric[~good] = -1e4
        j = np.argmax(metric)
        if best is None or metric[j] > best[0]:
            best = (metric[j], j, metric)
    if best is None:
        return None
    merit, j, merits = best
    upper = lines[j]
    depth_px = hem[half] - upper[half]
    # Several parallel rails can correspond to a zipper, fold or adjoining seat.
    if (
        max(merits[heights.ravel() < upper[half] - max(6, 0.023 * width)], default=-1e4)
        > 0.70 * merit
    ):
        return None
    if abs(upper[half] - above) > 0.13 * width or depth_px > max(
        0.30 * width, 1.65 * seed_length
    ):
        return None
    verify = _verify_contacts(rectified, x, upper, hem, width)
    if verify is None:
        return None
    top, bottom, signals = verify
    (
        (top_correlation, top_scale, top_residual),
        (hem_correlation, hem_scale, hem_residual),
        (_, high, _),
    ) = signals
    if (
        bottom <= top
        or min(top_correlation, hem_correlation) < 0.73
        or min(top_scale, hem_scale) < 0.44
        or max(top_scale, hem_scale) > 2.2
        or top_residual > 8.5
        or hem_residual > 10
        or high > 12
    ):
        return None
    point = np.array([seed[0] + depth_axis * (k - above) for k in (top, bottom)])
    if not _remote_contacts_match(
        rgb,
        profile,
        point,
        rail_axis,
        depth_axis,
        width,
        (slopes.ravel()[j], (hem[-1] - hem[0]) / (2 * half)),
    ):
        return None
    return point / size


def _remote_contacts_match(
    rgb, profile, contacts, rail_axis, depth_axis, width, slopes
):
    if profile is not None:
        trace = profile["path"][profile["first"] : profile["last"] + 1]
        # Hide the terminal D contact and its neighbors before evaluating this longer rail.
        axis = (trace - contacts[0]) @ rail_axis
        normal_offset = (trace - contacts[0]) @ np.array([-rail_axis[1], rail_axis[0]])
        flank = (abs(axis) > 0.062 * width) & (abs(axis) < 0.17 * width)
        sides = [axis[flank] < 0, axis[flank] > 0]
        if all(np.count_nonzero(rank) >= 3 for rank in sides):
            line = np.polyfit(axis[flank], normal_offset[flank], 1)
            if abs(line[1]) > max(3, 0.013 * width):
                return False
    lab = cv2.cvtColor(
        cv2.GaussianBlur(rgb.astype(np.float32) / 255, (3, 3), 0), cv2.COLOR_RGB2Lab
    )

    def sample(endpoint):
        return cv2.remap(
            lab,
            np.float32(endpoint[:, :, 0]),
            np.float32(endpoint[:, :, 1]),
            cv2.INTER_LINEAR,
        )

    for end_index, (endpoint, slope) in enumerate(zip(contacts, slopes)):
        far_stations = (
            np.r_[np.linspace(-0.115, -0.064, 20), np.linspace(0.064, 0.115, 20)]
            * width
        )
        profile_offsets = np.arange(-5, 6)
        base = endpoint + far_stations[:, None] * (rail_axis + slope * depth_axis)
        if any(
            np.any(b < 4) or np.any(b > np.array(rgb.shape[1::-1]) - 4) for b in base
        ):
            return False
        off = np.arange(-round(0.032 * width), round(0.032 * width) + 1)
        pocket = base[:, None, :] + off[None, :, None] * depth_axis
        gap = max(2, round(0.006 * width))
        above, mid, below = (
            sample(pocket + phase * gap * depth_axis) for phase in (-1, 0, 1)
        )
        if end_index == 0:
            strength = np.maximum(
                np.minimum(above[..., 0] - mid[..., 0], below[..., 0] - mid[..., 0]),
                np.minimum(mid[..., 0] - above[..., 0], mid[..., 0] - below[..., 0]),
            )
        else:
            strength = np.linalg.norm(above - below, axis=-1)
        rank = strength - 0.22 * abs(off)
        offsets = off[rank.argmax(axis=1)]
        # Both far sections must independently register the same physical boundary.
        fit = np.polyfit(far_stations, offsets, 1)
        predicted_offsets = np.polyval(fit, far_stations)
        good = abs(offsets - predicted_offsets) < max(2.5, 0.007 * width)
        if (
            good[:20].sum() < 11
            or good[20:].sum() < 11
            or abs(fit[1]) > max(3, 0.012 * width)
        ):
            return False
        station = base + predicted_offsets[:, None] * depth_axis
        reference_profiles = sample(
            station[:, None, :] + profile_offsets[None, :, None] * depth_axis
        )
        # One to two image pixels of reference registration error is common on
        # a highlighted bead; permit sub-band phase variation at the SAME contact.
        center_profiles = np.stack(
            [
                sample(
                    endpoint
                    + np.zeros((3, 1, 1))
                    + np.arange(-1, 2)[:, None, None] * rail_axis
                    + (profile_offsets[None, :, None] + phase) * depth_axis
                ).mean(axis=0)
                for phase in (-1.5, -0.75, 0, 0.75, 1.5)
            ]
        )
        # The cloth and outside must produce a similar signed edge profile. Test
        # each separated neighborhood rather than validating a neighbor of the pixel.
        agreement = []
        for region in (
            reference_profiles[:20][good[:20]],
            reference_profiles[20:][good[20:]],
        ):
            expected = np.median(region, axis=0)
            expected_gradient = expected[1:, 0] - expected[:-1, 0]
            actual_gradients = center_profiles[:, 1:, 0] - center_profiles[:, :-1, 0]
            magnitude = np.maximum(
                1e-6,
                np.linalg.norm(expected_gradient)
                * np.linalg.norm(actual_gradients, axis=1),
            )
            agreement.append(
                float(np.max(actual_gradients @ expected_gradient / magnitude))
            )
        if min(agreement) < 0.45:
            return False
    return True
