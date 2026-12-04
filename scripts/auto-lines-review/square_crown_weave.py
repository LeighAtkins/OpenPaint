"""Trace a transverse material-orientation change onto a photo-derived exterior."""

import cv2
import numpy as np
from PIL import Image

from square_cap_owner import route_support, texture_owner


def descriptors(crop, scale, pooling):
    lum = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY).astype("f") / 255
    # Local oriented frequency energy is normalized within each wavelength.
    # Pure luminance edges and the repeat pattern of one houndstooth cell are
    # poor evidence of a transition between fabric planes.
    arr = []
    for wavelength in (3.5, 5.5, 8):
        energies = []
        for theta in np.arange(0, np.pi, 0.125 * np.pi):
            wave = wavelength * scale
            sigma = 0.46 * wave
            radius = int(np.ceil(2.6 * sigma))
            responses = []
            for phase in (0, np.pi / 2):
                kernel = cv2.getGaborKernel(
                    (2 * radius + 1, 2 * radius + 1),
                    sigma,
                    theta,
                    wave,
                    0.76,
                    phase,
                    ktype=cv2.CV_32F,
                )
                kernel -= kernel.mean()
                kernel /= max(1e-6, float(np.abs(kernel).sum()))
                responses.append(
                    cv2.filter2D(lum, cv2.CV_32F, kernel, borderType=cv2.BORDER_REFLECT)
                )
            energies.append(
                cv2.GaussianBlur(np.hypot(*responses), (0, 0), pooling * scale)
            )
        block = np.stack(energies, axis=-1)
        arr.append(
            block / np.maximum(0.025, np.linalg.norm(block, axis=-1, keepdims=True))
        )
    return np.dstack(arr)


def physical_field(image, mask, top, span, pooling):
    work = np.array(mask.shape[::-1])
    scale = np.array(image.size) / work
    a, b = top
    lo = np.maximum(0, np.floor([a - 0.33 * span, b - 0.16 * span])).astype(int)
    hi = np.minimum(work, np.ceil([a + 0.10 * span, b + 0.17 * span])).astype(int)
    roi = np.asarray(
        image.crop(tuple(np.rint(np.r_[lo * scale, hi * scale]).astype(int)))
    )
    field = descriptors(roi, scale[0], pooling)
    # Output is a working-coordinate grid of descriptors obtained from native
    # pixels, without manufacturing detail at a higher resolution.
    return np.stack(
        [
            cv2.resize(field[..., j], tuple(hi - lo), interpolation=cv2.INTER_AREA)
            for j in range(field.shape[-1])
        ],
        axis=-1,
    ), lo


def transverse(image, mask, path, pooling):
    top = path[0]
    height = float(np.ptp(path[:, 1]))
    f, origin = physical_field(image, mask, top, height, pooling)
    radius = round(0.09 * height)
    offsets = np.arange(-radius, radius + 1)
    first = round(top[0] - 0.24 * height)
    last = round(top[0])
    xs = np.arange(first, last + 1)
    ys = np.rint(top[1]).astype(int) + offsets
    xx = xs[:, None] - origin[0]
    yy = ys[None, :] - origin[1]
    distance = max(3, round(0.029 * height))
    a = f[yy - distance, xx]
    b = f[yy + distance, xx]
    delta = b - a
    # One transverse branch is supported if its bank difference persists across
    # several pattern repeats. Fit a signed change of the same texture descriptor
    # across the whole front, withholding a neighborhood of the exterior tip.
    interior = (xs <= last - round(0.075 * height)) & (xs >= first + 2)
    slopes = np.arange(-0.55, 0.551, 0.05)
    proposals = []
    for slope in slopes:
        for offset in offsets:
            line = top[1] + offset + slope * (xs - last)
            iy = np.rint(line).astype(int) - ys[0]
            if np.any(iy[interior] < 0) or np.any(iy[interior] >= len(ys)):
                continue
            idx = np.flatnonzero(interior)
            v = delta[idx, iy[idx]]
            center = np.median(v, axis=0)
            norm = np.linalg.norm(center)
            signed = v @ center / max(0.001, norm)
            support = np.percentile(signed, 25)
            score = support - 0.012 * abs(offset)
            proposals.append(
                (float(score), float(offset), float(slope), center / max(0.001, norm))
            )
    if not proposals:
        return
    _, off, slope, unit = max(proposals, key=lambda p: p[0])
    score = delta @ unit
    valid = (
        mask[ys[None, :] - distance, xs[:, None]]
        & mask[ys[None, :] + distance, xs[:, None]]
    )
    # DP rewards the same signed orientation change, following the actual
    # crest through a small bend even where overall illumination slopes.
    ys_line = top[1] + off + slope * (xs - last)
    shape = score - 0.014 * abs(ys[None, :] - ys_line[:, None])
    shape[~valid] = -1e3
    keep = valid.any(axis=1) & (xs <= last - 2)
    if not keep.any():
        return
    last_i = np.flatnonzero(keep)[-1]
    ids = np.arange(len(ys))
    prev = np.clip(ids[None, :] + np.arange(-1, 2)[:, None], 0, len(ids) - 1)
    energy = shape[0]
    parents = []
    for q in shape[1 : last_i + 1]:
        value = energy[prev] - 0.09 * abs(np.arange(-1, 2))[:, None]
        j = value.argmax(0)
        parents.append(prev[j, ids])
        energy = q + value[j, ids]
    chosen = [energy.argmax()]
    for h in reversed(parents):
        chosen.append(h[chosen[-1]])
    ii = np.array(chosen[::-1])
    n = np.arange(len(ii))
    seen = score[n, ii]
    xx = xs[: len(ii)]
    tt = ys[ii]
    # Exclude stations where the upper bank is already outside cloth.
    # Fit near and farther parts independently to test extrapolation to the lip.
    data = []
    for cut in [(0, 0.48), (0.45, 0.92)]:
        sel = (n >= cut[0] * len(n)) & (n < cut[1] * len(n)) & valid[n, ii]
        if sel.sum() < 4:
            return
        mx, my, u, v = cv2.fitLine(
            np.column_stack((xx[sel], tt[sel])).astype("f"),
            cv2.DIST_HUBER,
            0,
            0.01,
            0.01,
        ).ravel()
        if abs(mx) < 0.78:
            return
        m = float(my / mx)
        c = float(v - m * u)
        data.append((m, c, float(np.percentile(seen[sel], 25))))
    return dict(
        branch=np.column_stack((xx, tt)).tolist(),
        fits=data,
        nominalEndX=float(last),
        reliability=float(np.percentile(seen, 25)),
        endClearancePx=float(last - xx[-1]),
    )


def projected_edges(image, mask, path, pooling):
    t = transverse(image, mask, path, pooling)
    if not t:
        return None
    span = float(np.ptp(path[:, 1]))
    f, origin = physical_field(image, mask, path[0], span, pooling)
    branch = np.asarray(t["branch"]).astype(int)
    x, y = branch.T
    delta = max(4, round(0.03 * span))
    off = np.arange(-delta, delta + 1)
    features = f[y[:, None] + off - origin[1], x[:, None] - origin[0]]
    # Same quarter-transition convention previously used for an optical
    # fabric edge. Top and front descriptors come from disjoint cloth bands.
    upper = np.median(features[:, :3], axis=1)
    front = np.median(features[:, -3:], axis=1)
    direction = front - upper
    gap = np.sum(direction**2, axis=1)
    ratio = np.sum(
        (features - upper[:, None]) * direction[:, None], axis=2
    ) / np.maximum(0.01, gap[:, None])
    ys = np.full(len(x), np.nan)
    for i, r in enumerate(ratio):
        ids = np.flatnonzero((r[:-1] < 0.25) & (r[1:] >= 0.25))
        if len(ids) == 1:
            left = ids[0]
            ys[i] = y[i] + off[left] + (0.25 - r[left]) / (r[left + 1] - r[left])
    ok = np.isfinite(ys) & (gap > 0.04)
    # Upper-source bank must be entirely cloth near the lip.
    ok &= mask[y - delta, x] & mask[y + delta, x]
    if ok.mean() < 0.75:
        return None
    fits = []
    for lo, hi in [(0, 0.60), (0.40, 1.0)]:
        i = np.arange(len(x))
        seg = ok & (i >= lo * len(i)) & (i < hi * len(i))
        if seg.sum() < 5:
            return None
        m, b = np.polyfit(x[seg], ys[seg], 1)
        fits.append([float(m), float(b)])
    return dict(
        center=t["branch"],
        onset=np.stack((x[ok], ys[ok]), axis=1).tolist(),
        fits=fits,
        lastObservedX=int(max(x[ok])),
        centerFits=t["fits"],
        meanSeparation=float(np.median(np.sqrt(gap[ok]))),
    )


def multiscale_owners(image, stock, refined):
    owners = {1.0: refined.astype("uint8")}
    h, w = stock.shape
    # Whole arm, independently segmented; tape coordinates never enter.
    for factor in (0.75, 1.35):
        size = (round(w * factor), round(h * factor))
        rgb = np.array(image.resize(size, Image.Resampling.LANCZOS))
        seed = cv2.resize(stock.astype("uint8"), size, interpolation=cv2.INTER_NEAREST)
        owner = texture_owner(rgb, seed)
        if owner is not None:
            owners[factor] = owner
    return owners


def perimeter(owner, y, factor):
    native_y = (y + 0.5) * factor - 0.5
    floor = int(np.floor(native_y))
    coverage = []
    for row in (floor, floor + 1):
        if not 0 <= row < owner.shape[0]:
            return np.nan
        xs = np.flatnonzero(owner[row])
        if not len(xs):
            return np.nan
        coverage.append(xs[-1])
    return float(
        (np.interp(native_y, [floor, floor + 1], coverage) + 0.5) / factor - 0.5
    )


def optical_detail(image, mask, trace, span):
    """Check original cloth patches for luminance structure above the working sampling limit."""
    work = np.array(mask.shape[::-1])
    scale = np.array(image.size) / work
    pts = np.asarray(trace["onset"])
    x = round(float(np.median(pts[:, 0])))
    y = float(np.median(pts[:, 1]))
    half = max(4, round(0.035 * span))
    detail = []
    for side in (-1, 1):
        yy = round(y + side * 2 * half)
        if not mask[yy - half : yy + half, x - half : x + half].all():
            return dict(
                supported=False,
                reason="native texture patch straddles fabric and room",
                patches=detail,
            )
        bounds = np.rint(
            np.array([x - half, yy - half, x + half, yy + half]) * np.tile(scale, 2)
        ).astype(int)
        v = np.array(image.crop(tuple(bounds)).convert("L"), dtype=float)
        window = np.outer(np.hanning(v.shape[0]), np.hanning(v.shape[1]))
        # Preserve the physical frequency in cycles per working pixel. The high
        # band exceeds its Nyquist limit, with a guard band for JPEG/resampling.
        fx = np.fft.fftfreq(v.shape[1])[None, :] * scale[0]
        fy = np.fft.fftfreq(v.shape[0])[:, None] * scale[1]
        power = abs(np.fft.fft2(window * (v - np.average(v, weights=window)))) ** 2
        freq = np.maximum(abs(fx), abs(fy))
        total = np.sum(power[(freq > 0.15) & (freq < 0.48)])
        fine = np.sum(power[(freq >= 0.65) & (freq < 0.96)])
        rms = float(np.sqrt(fine / (v.size * np.sum(window**2))))
        share = float(fine / max(1e-8, total))
        # Nearest-neighbor magnification can introduce spurious upper harmonics
        # at regular jumps despite constant values between repeated pixels.
        repeated = float(min(np.mean(np.diff(v, axis=i) == 0) for i in (0, 1)))
        detail.append(
            dict(
                bandRms=rms,
                powerRatio=share,
                repeatedFraction=repeated,
                center=[x, yy],
                halfWidth=half,
            )
        )
    good = all(
        d["bandRms"] >= 2 and d["powerRatio"] >= 0.02 and d["repeatedFraction"] < 0.50
        for d in detail
    )
    return dict(supported=good, patches=detail)


def estimate(image, stock, neutral, path, validation):
    height = float(np.ptp(path[:, 1]))
    # Complete, correctly registered local banks are required throughout.
    h, w = stock.shape
    x, y = path[0]
    if (
        height < 50
        or x - 0.35 * height < 0
        or x + 0.12 * height >= w
        or y - 0.18 * height < 0
        or y + 0.19 * height >= h
    ):
        return dict(
            accepted=False,
            reason="a complete crown texture neighborhood is unavailable",
        )
    if (
        min(image.width / w, image.height / h) < 2
        or abs(image.width / w - image.height / h) > 0.01
    ):
        return dict(
            accepted=False, reason="original photograph has insufficient native samples"
        )
    if np.any(np.diff(path[:, 1]) <= 0):
        return dict(
            accepted=False,
            reason="the exterior wall does not progress monotonically toward the hem",
        )
    owners = multiscale_owners(image, stock, neutral)
    if len(owners) != 3:
        return dict(accepted=False, reason="independent whole-arm masks missing")
    # One sensor-scale field and one normal working-frame field, pooled at
    # different longitudinal scales to suppress individual houndstooth motifs.
    view = image.resize(tuple(stock.shape[::-1]), Image.Resampling.LANCZOS)
    traces = [
        projected_edges(image, neutral, path, 1.7),
        projected_edges(view, neutral, path, 3.0),
    ]
    evidence = dict(traces=traces)
    if any(t is None for t in traces):
        return dict(
            accepted=False,
            reason="crown surface change is not stably located",
            **evidence,
        )
    span = float(np.ptp(path[:, 1]))
    yy = np.arange(path[0, 1] - 0.09 * span, path[0, 1] + 0.09 * span, 0.1)
    points = []
    cross_center = []
    for factor, mask in owners.items():
        edge = np.array([perimeter(mask, y, factor) for y in yy])
        for t in traces:
            for m, b in t["fits"]:
                v = yy - m * edge - b
                ids = np.flatnonzero(
                    np.isfinite(v[:-1]) & np.isfinite(v[1:]) & (v[:-1] * v[1:] <= 0)
                )
                if len(ids) != 1:
                    return dict(
                        accepted=False,
                        reason="transverse boundary meets perimeter ambiguously",
                        **evidence,
                    )
                idx = ids[0]
                alpha = -v[idx] / (v[idx + 1] - v[idx])
                points.append(
                    [
                        edge[idx] + alpha * (edge[idx + 1] - edge[idx]),
                        yy[idx] + alpha * 0.1,
                    ]
                )
            for m, b, _ in t["centerFits"]:
                i = np.nanargmin(abs(yy - m * edge - b))
                cross_center.append([edge[i], yy[i]])
    pts = np.array(points)
    # Higher resolution estimates the feature. The working raster tests whether
    # the same transverse change persists when fine weave detail is removed.
    native_points = pts.reshape(len(owners), len(traces), 2, 2)[:, 0].reshape(-1, 2)
    center = np.median(native_points, axis=0)
    spread = float(max(np.linalg.norm(pts - center, axis=1)))
    evidence.update(
        contacts=pts.tolist(),
        contact=center.tolist(),
        centerCrossings=cross_center,
        spread=spread,
    )
    if spread > max(2, 0.018 * span):
        return dict(
            accepted=False,
            reason="independent crown onset and perimeter fits disagree",
            **evidence,
        )
    if max(center[0] - t["lastObservedX"] for t in traces) > max(6, 0.05 * span):
        return dict(
            accepted=False,
            reason="transverse fabric observation ends too far from lip",
            **evidence,
        )
    detail = optical_detail(image, neutral, traces[0], span)
    evidence.update(nativeDetail=detail)
    if not detail["supported"]:
        return dict(
            accepted=False,
            reason="distinct native cloth detail unavailable on both banks",
            **evidence,
        )
    # Track the independently segmented fabric outline through the upper lip.
    # The previously validated lower wall and hem remain in their actual pixel locations.
    y = np.r_[
        center[1], np.arange(np.floor(center[1]) + 1, np.ceil(path[-1, 1])), path[-1, 1]
    ]
    close = np.maximum(0.0, 1.0 - (y - center[1]) / (0.12 * span))
    x = np.interp(y, path[:, 1], path[:, 0])
    for i in np.flatnonzero(close > 0):
        pos = [perimeter(mask, y[i], factor) for factor, mask in owners.items()]
        if not np.isfinite(pos).all() or np.ptp(pos) > max(3, 0.025 * span):
            return dict(
                accepted=False,
                reason="independent full-arm contours disagree along lip",
                **evidence,
            )
        x[i] = (1 - close[i]) * x[i] + close[i] * np.median(pos)
    route = np.column_stack((x, y))
    route[0] = center
    checks = {
        k: route_support(val.astype("uint8"), route) for k, val in validation.items()
    }
    evidence.update(proposal=route.tolist(), ownerChecks=checks)
    if any(
        v["outside"] > 2 or v["failedBoundaryStations"] > 2 for v in checks.values()
    ):
        return dict(
            accepted=False,
            reason="whole route disagrees with existing owner checks",
            **evidence,
        )
    return dict(
        accepted=True,
        reason="crown-side weave transition meets independently segmented perimeter",
        **evidence,
    )
