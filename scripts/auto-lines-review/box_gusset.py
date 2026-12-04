"""Local CC-BE thickness between a visible piping and the boundary of its own gusset."""

import cv2
import numpy as np


def _sample(rgb, x, y):
    return cv2.remap(
        rgb,
        np.float32(x).reshape(-1, 1),
        np.float32(y).reshape(-1, 1),
        cv2.INTER_LINEAR,
    )[:, 0]


def box_partial_thickness(rgb, poly, upper, width):
    """Verify one near-frontal front-boxing thickness. Inputs are image pixels; output is normalized.

    The owning polygon and registered piping section must refer to the same cushion.
    """
    if upper is None or len(upper) < 16 or width < 70:
        return
    h, w = rgb.shape[:2]
    upper = np.asarray(upper)
    if upper[0, 0] > upper[-1, 0]:
        upper = upper[::-1]
    xs, idx = np.unique(upper[:, 0], return_index=True)
    if xs[-1] - xs[0] < 0.60 * width:
        return
    # A station tied to the visible panel, not the most favorable surviving
    # pixel. An interruption at that station must not silently move the tape.
    mid = xs[0] + 0.50 * (xs[-1] - xs[0])
    half = 0.075 * width
    x = np.arange(round(mid - half), round(mid + half) + 1)
    top = np.interp(x, xs, upper[idx, 1])
    if abs(top[-1] - top[0]) > 0.19 * (x[-1] - x[0]):
        return
    # Restrict this experiment to nearly front-facing gussets, where a
    # straight image vertical approximates thickness. Strong yaw needs wall contacts.
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.int32(poly)], 1)
    if x.min() < 4 or x.max() >= w - 4:
        return
    bottom = h - 1 - np.argmax(mask[::-1, x], axis=0)
    span = bottom - top
    if (
        np.min(span) < max(6, 0.018 * width)
        or np.max(span) > 0.32 * width
        or bottom.max() >= h - max(8, round(0.035 * width))
    ):
        return
    if np.ptp(span) > 0.10 * width or np.max(np.abs(np.diff(bottom))) > 0.025 * width:
        return
    smooth = cv2.GaussianBlur(rgb.astype(np.float32), (3, 3), 0)
    lab = cv2.cvtColor(smooth / 255, cv2.COLOR_RGB2Lab)
    lum = cv2.cvtColor(smooth, cv2.COLOR_RGB2GRAY)

    def cv(xy, yy):
        return _sample(lab, xy, yy)

    # Local pipe is a concave/convex luminance ridge, not just any step in shading.
    delta = max(2, min(4, round(0.006 * width)))
    off = np.arange(-delta, delta + 1)
    xx = np.broadcast_to(x[:, None], (len(x), len(off)))
    yy = top[:, None] + off

    def image_at(y):
        return _sample(lum, xx, y).reshape(yy.shape)

    a, b, c = image_at(yy - delta), image_at(yy), image_at(yy + delta)
    dark = np.minimum(a - b, c - b)
    bright = np.minimum(b - a, b - c)
    sig = dark if np.median(dark.max(1)) >= np.median(bright.max(1)) else bright
    best = sig.argmax(1)
    strength = sig[np.arange(len(x)), best]
    strong = np.median(strength)
    j = len(x) // 2
    if (
        min(np.median(g) for g in np.array_split(strength, 5)) < 2
        or strong < 3
        or np.median(strength[j - 1 : j + 2]) < 2
    ):
        return
    contact = top + off[best]
    # Exit is identified from RGB transition and continuity of the front fabric.
    # Only search near the owning segmentation's visibly traced perimeter.
    reach = max(3, min(12, round(0.023 * width)))
    dy = np.arange(-reach, reach + 1)
    xx = np.broadcast_to(x[:, None], (len(x), len(dy)))
    yy = bottom[:, None] + dy

    def labs(yy):
        return cv(xx, yy).reshape(*yy.shape, 3)

    inner = cv(x, contact + 0.58 * (bottom - contact))
    outer = cv(x, bottom + max(5, round(0.018 * width)))
    step = max(2, round(0.008 * width))
    inside, outside = labs(yy - step), labs(yy + step)

    def dist(z):
        return np.linalg.norm(z, axis=-1)

    change = dist(inside - outside)
    own_side = dist(outside - inner[:, None]) - dist(inside - inner[:, None])
    out_side = dist(inside - outer[:, None]) - dist(outside - outer[:, None])
    snr = np.minimum(change, np.minimum(own_side, out_side))
    score = snr - 0.35 * abs(dy)
    ix = score.argmax(1)
    hem = bottom + dy[ix]
    v = snr[np.arange(len(x)), ix]
    if min(np.median(z) for z in np.array_split(v, 5)) < 5 or np.median(v) < 9:
        return
    # The local same-station contact must itself be evidenced, not supplied by
    # a line averaged through the neighboring hem where a foot hides the seam.
    if min(v[j - 1 : j + 2]) < 5 or np.max(np.abs(np.diff(hem))) > max(
        4, 0.018 * width
    ):
        return
    if (
        np.ptp(hem - contact) > 0.08 * width
        or np.quantile(abs(dy[ix]), 0.8) > 0.75 * reach
    ):
        return
    # The gusset must have the same material along the tape. Compare a central
    # low-pass strip with two strips nearby on this specific photographed band.
    fractions = np.linspace(0.12, 0.84, 19)
    ids = np.array([j - round(0.032 * width), j, j + round(0.032 * width)])
    if ids.min() < 0 or ids.max() >= len(x):
        return
    strip = contact[ids, None] + (hem - contact)[ids, None] * fractions
    xx = np.broadcast_to(x[ids, None], strip.shape)
    mat = cv(xx, strip).reshape(3, -1, 3)
    diff = dist(mat[1] - 0.5 * (mat[0] + mat[2]))
    if np.quantile(diff, 0.9) > 12:
        return
    thick = hem[j] - contact[j]
    if not 0.015 * width < thick < 0.30 * width:
        return
    evidence = _verify_contacts(rgb, x, contact, hem, width)
    if evidence is None:
        return
    upper_y, lower_y, checks = evidence
    rival = _competing_pipe(lum, x, top, width)
    if rival > 7:
        return
    (
        (top_corr, top_scale, top_res),
        (hem_corr, hem_scale, hem_res),
        (med, high, peak),
    ) = checks
    if not (
        top_corr >= 0.84
        and 0.5 < top_scale < 2
        and hem_corr >= 0.68
        and 0.5 < hem_scale < 2
    ):
        return
    if top_res > 7 or hem_res > 8 or high > 10 or peak > 14:
        return
    return np.array([[x[j], upper_y], [x[j], lower_y]]) / [w, h]


def _competing_pipe(luma, x, top, width):
    """An interior zipper must not become the top of a gusset when its piping is visible above."""
    off = np.arange(-round(0.14 * width), -max(5, round(0.025 * width)) + 1)
    if len(off) < 3 or np.min(top) + off.min() < 2:
        return float("inf")
    gap = max(2, min(4, round(0.006 * width)))
    xx = np.float32(np.broadcast_to(x[None], (len(off), len(x))))
    yy = np.float32(top[None, :] + off[:, None])

    def at(d):
        return cv2.remap(luma, xx, yy + d, cv2.INTER_LINEAR)

    hi, center, lo = at(-gap), at(0), at(gap)
    ridge = np.maximum(
        np.minimum(hi - center, lo - center), np.minimum(center - hi, center - lo)
    )
    # Repeated front-facing piping can curve away from a straight seed. A
    # narrow search tolerates that bend; each of five intervals must support it.
    score = cv2.dilate(ridge, np.ones((5, 1), np.uint8))
    bands = np.stack([np.median(q, axis=1) for q in np.array_split(score, 5, axis=1)])
    return float(bands.min(0).max())


def _verify_contacts(rgb, x, contact, hem, width):
    j = len(x) // 2
    # Interpolate the local seam tracks from neighboring columns, ignoring
    # junction pixels themselves. An erasure may create a second false edge.
    span = max(5, round(0.022 * width))
    far = abs(x - x[j]) >= span
    if sum(far) < 8:
        return
    dx = x - x[j]

    def profile(track):
        good = far.copy()
        for _ in range(3):
            a = np.polyfit(dx[good], track[good], 1)
            q = np.polyval(a, dx)
            tol = max(2, min(5, round(0.008 * width)))
            good = far & (abs(q - track) < tol)
            if np.count_nonzero(good) < 3:
                return
        return q

    t = profile(contact)
    b = profile(hem)
    if t is None or b is None:
        return
    # Reidentify the cloth-to-background chromatic transition in a small
    # neighborhood of the coarse hem if the two sides differ in hue.
    cl = cv2.cvtColor(
        cv2.GaussianBlur(rgb.astype(np.float32) / 255, (3, 3), 0), cv2.COLOR_RGB2Lab
    )
    interior = _sample(cl, x, t + 0.65 * (b - t))[:, 1:]
    exterior = _sample(cl, x, b + max(6, 0.02 * width))[:, 1:]
    c0 = np.median(interior[far], axis=0)
    c1 = np.median(exterior[far], axis=0)
    axis = c1 - c0
    amp = np.linalg.norm(axis)
    if amp >= 4:
        poss = np.arange(-6, 7)
        cube = np.array([_sample(cl, x, b + i)[:, 1:] for i in poss])
        v = np.einsum("ijk,k->ij", (cube - c0), axis) / (amp**2)
        rates = np.median(v[:, far], axis=1)
        good = np.where((rates[:-1] < 0.5) & (rates[1:] >= 0.5))[0]
        if len(good) == 1:
            i = good[0]
            b += poss[i] + (0.5 - rates[i]) / (rates[i + 1] - rates[i])
    f = np.linspace(0.07, 0.93, 19)

    def mat(y):
        return _sample(cl, np.broadcast_to(x[:, None], y.shape), y).reshape(
            y.shape + (3,)
        )

    # Signed brightness profile verifies stitched evidence at both ends.
    nrm = np.arange(-5, 6)[None, :]
    hints = []
    for xy in [t, b]:
        prof = mat(xy[:, None] + nrm)[:, :, 0]
        expected = np.median(prof[far], axis=0)
        actual = np.median(prof[j - 1 : j + 2], axis=0)
        if np.ptp(expected) < 0.1 or np.ptp(actual) < 0.1:
            return
        r = np.corrcoef(expected, actual)[0, 1]
        scale = np.ptp(actual) / np.ptp(expected)
        hints.append(
            [r, scale, float(np.linalg.norm(actual - expected) / len(actual) ** 0.5)]
        )
    traces = mat(t[:, None] + (b - t)[:, None] * f)
    expected = np.median(traces[far], axis=0)
    actual = np.median(traces[j - 1 : j + 2], axis=0)
    df = np.linalg.norm(actual - expected, axis=1)
    hints.append(np.quantile(df, [0.5, 0.9, 1]).tolist())
    # A short native-scale probe prevents the outer ends of a wide profile
    # from supplying contrast through an erased hem contact.
    edge = mat(b[:, None] + np.array([[-2, 2]]))
    native_contrast = np.linalg.norm(
        np.median(edge[j - 1 : j + 2, 1] - edge[j - 1 : j + 2, 0], axis=0)
    )
    if native_contrast < 2.5:
        return
    # Infer local color variation, including zipper tracks and highlights,
    # from the two unobstructed flanks at the same fractional tape heights.
    neighbor_error = np.linalg.norm(traces[far] - expected[None], axis=2)
    typical = np.median(neighbor_error, axis=0)
    limit = np.maximum(
        3.0, typical + 4.5 * np.median(abs(neighbor_error - typical), axis=0)
    )
    odd = (df > limit) & (f >= 0.2) & (f <= 0.8)
    if np.any(odd[1:] & odd[:-1]):
        return
    return float(t[j]), float(b[j]), np.round(hints, 2).tolist()
