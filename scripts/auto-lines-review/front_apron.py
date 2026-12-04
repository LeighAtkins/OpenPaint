"""Locate the front frame panel between its upper junction and its fabric hem."""

import cv2
import numpy as np


def _ends(line, size):
    return np.array([[line["x1"], line["y1"]], [line["x2"], line["y2"]]]) * size


def _line(label, a, b, size, source):
    a, b = np.array([a, b]) / size
    return dict(
        label=label,
        x1=float(a[0]),
        y1=float(a[1]),
        x2=float(b[0]),
        y2=float(b[1]),
        isCurve=False,
        geometrySource=source,
    )


def _profile(xs, ys):
    slope, intercept = np.polyfit(xs, ys, 1)
    for _ in range(2):
        error = abs(ys - (slope * xs + intercept))
        keep = error <= max(2, np.quantile(error, 0.80))
        slope, intercept = np.polyfit(xs[keep], ys[keep], 1)
    return np.array([slope, intercept])


def _edge_fit(edges, color, xs, expected, low, high, step, *, deepest=False):
    """Find a transverse boundary supported on both sides of the center station."""
    center = np.mean(xs)
    width = np.ptp(xs)
    shape = edges.luma.shape
    x = np.clip(np.rint(xs).astype(int), 0, shape[1] - 1)
    best = []
    offsets = np.arange(int(np.floor(low)), int(np.ceil(high)) + 1)
    if not len(offsets):
        return None
    for tilt in np.linspace(-0.038, 0.038, 9):
        base = np.polyval(expected, xs) + tilt * (xs - center)
        y = np.rint(base + offsets[:, None]).astype(int)
        if y.min() < step or y.max() >= shape[0] - step:
            continue
        above, mid, below = color[y - step, x], color[y, x], color[y + step, x]
        change = above - below
        ridge = (above[..., 0] + below[..., 0]) * 0.5 - mid[..., 0]
        # Average signed colour differences before taking magnitudes. A
        # horizontal strip of textured weave should not resemble piping.
        group_signals = []
        for indices in np.array_split(np.arange(len(xs)), 5):
            jump = np.linalg.norm(np.median(change[:, indices], axis=1), axis=1)
            groove = np.median(ridge[:, indices], axis=1)
            group_signals.append(np.maximum(jump, groove))
        strength = np.quantile(group_signals, 0.25, axis=0)
        support = np.mean(edges.distance[y, x] < max(2.5, 0.005 * width), axis=1)
        score = np.minimum(strength, 65) + 6 * support
        eligible = (strength >= 5) & (support >= 0.54)
        for i in np.flatnonzero(eligible):
            if score[i] >= max(score[max(0, i - 1) : i + 2]):
                best.append((score[i], offsets[i], tilt))
    if not best:
        return None
    maximum = max(s for s, _, _ in best)
    viable = sorted((v for v in best if v[0] >= 0.78 * maximum), key=lambda v: v[1])
    # Two distinct rims (deck lip and apron piping) may both be strong.
    # Select the lower rim, then its peak contrast within the same band.
    start = 0
    if deepest:
        for i in range(1, len(viable)):
            if viable[i][1] - viable[i - 1][1] > max(2, 2 * step):
                start = i
    _, offset, tilt = max(viable[start:], key=lambda v: v[0] - 15 * abs(v[2]))
    return expected + [tilt, offset - tilt * center]


def apron_paths(rgb, edges, detections, raw, kept, guide, *, observed_arm_caps=False):
    front = raw.get("A4")
    if not front or not (observed_arm_caps or any(k in kept for k in ("C1", "C2", "B2", "E1"))):
        return {}
    size = edges.size
    width, height = size
    seed = _ends(front, size)
    if not np.isfinite(seed).all() or (seed < 0).any() or (seed >= size).any():
        return {}
    seed = seed[np.argsort(seed[:, 0])]
    span = np.ptp(seed[:, 0])
    if span < 0.20 * width:
        return {}
    step = max(2, round(0.006 * span))
    xs = np.linspace(seed[0, 0] + 0.10 * span, seed[1, 0] - 0.10 * span, 91)
    cols = np.rint(xs).astype(int)
    sections = []
    for cls, confidence, poly in detections:
        if cls not in (0, 1, 2, 3) or confidence < 0.45 or len(poly) < 3:
            continue
        mask = np.zeros((height, width), np.uint8)
        cv2.fillPoly(mask, [np.rint(poly).astype(np.int32)], 1)
        sections.append((cls, mask))
    seed_line = np.polyfit(seed[:, 0], seed[:, 1], 1)
    candidates = []
    for cls, mask in sections:
        if cls != 3:
            continue
        rays = mask[:, cols]
        lo = height - 1 - rays[::-1].argmax(axis=0)
        if (
            rays.any(axis=0).all()
            and np.min(lo - np.polyval(seed_line, xs)) > 0.018 * span
        ):
            candidates.append((mask, rays.argmax(axis=0), lo))
    if len(candidates) != 1:
        return {}
    frame, upper, lower = candidates[0]
    hem_seed = _profile(xs, lower)
    cx = xs.mean()
    depth = np.polyval(hem_seed - seed_line, cx)
    if not 0.027 * span < depth < 0.63 * span:
        return {}
    color = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    color = cv2.GaussianBlur(color, (0, 0), max(1, 0.50 * step))
    hem = _edge_fit(edges, color, xs, hem_seed, -0.10 * depth, 0.06 * depth, step)
    if hem is None:
        return {}
    # When a detected cushion covers the deck, its lower edge may delimit
    # the frame. The seed at the seat's leading edge is then on its boxing.
    top_seed = seed_line
    cushion_join = False
    for cls, mask in sections:
        if cls != 2:
            continue
        rays = mask[:, cols]
        bottom = height - 1 - rays[::-1].argmax(axis=0)
        if np.mean(rays.any(axis=0) & (abs(bottom - upper) < 0.035 * span)) > 0.82:
            top_seed = _profile(xs, (bottom + upper) * 0.5)
            cushion_join = True
            break
    if cushion_join:
        upper_line = _edge_fit(
            edges, color, xs, top_seed, -0.07 * depth, 0.07 * depth, step
        )
    else:
        upper_line = _edge_fit(
            edges, color, xs, top_seed, -0.14 * depth, 0.45 * depth, step, deepest=True
        )
    if upper_line is None:
        return {}
    top, bottom = [np.polyval(line, cx) for line in (upper_line, hem)]
    panel_height = bottom - top
    if panel_height < max(5, 0.018 * span):
        return {}
    arms = []
    for side in (0, 1):
        anchor = seed[side]
        owners = []
        for cls, mask in sections:
            if cls != side:
                continue
            ys, xx = np.nonzero(mask)
            if not len(ys):
                continue
            # Test the arm's contact with this deck, not an arm on another sofa.
            dist = np.min((xx - anchor[0]) ** 2 + (ys - anchor[1]) ** 2)
            if dist < (0.11 * span) ** 2:
                owners.append((dist, mask))
        arms.append(min(owners, key=lambda v: v[0])[1] if owners else None)
    missing = [side for side, arm in enumerate(arms) if arm is None]
    if missing:
        # A connected arm is sometimes classified as frame. A mislabelled
        # side must meet the same panel through its height and terminate at
        # its hem. An arm on a sofa in the background cannot satisfy this.
        if len(missing) != 1 or not cushion_join:
            return {}
        side = missing[0]
        touching = []
        for cls, part in sections:
            if cls != 3 or part is frame:
                continue
            for fraction in (0.22, 0.50, 0.78):
                y = round(top + fraction * panel_height)
                base_x = np.flatnonzero(frame[y])
                other_x = np.flatnonzero(part[y])
                if not len(base_x):
                    break
                wall = base_x[-1] if side else base_x[0]
                outside = other_x[other_x > wall] if side else other_x[other_x < wall]
                if not len(outside) or np.min(abs(outside - wall)) > 0.028 * span:
                    break
                reach = np.max(abs(outside - wall))
                if not 0.035 * span < reach < 0.45 * span:
                    break
                probe = int(np.median(outside))
                column = np.flatnonzero(part[:, probe])
                if abs(column[-1] - np.polyval(hem, probe)) > 0.19 * panel_height:
                    break
            else:
                touching.append(part)
        if len(touching) != 1:
            return {}
        arms[side] = touching[0]
    # Irregular draped hems need another view of the frame termination.
    if np.quantile(abs(lower - np.polyval(hem_seed, xs)), 0.94) > 0.13 * panel_height:
        return {}
    # A skirt split produces a widening dark opening that reaches the hem.
    # Look across the fabric at several heights so a horizontal crease or
    # an isolated dark spot cannot supply this evidence.
    scan_x = np.arange(cols[0], cols[-1] + 1)
    inset = max(3, round(0.19 * panel_height))
    levels = np.linspace(0.31, 0.91, 14)
    yy = np.rint(
        np.polyval(upper_line, scan_x)[None, :] * (1 - levels[:, None])
        + np.polyval(hem, scan_x)[None, :] * levels[:, None]
    ).astype(int)
    yy = np.clip(yy, 0, height - 1)
    lum = color[..., 0]
    central = lum[yy, scan_x]
    left = lum[yy, np.clip(scan_x - inset, 0, width - 1)]
    right = lum[yy, np.clip(scan_x + inset, 0, width - 1)]
    slit = (central < 0.70 * np.minimum(left, right)) & (
        np.minimum(left, right) - central > 18
    )
    if (slit.mean(axis=0) > 0.71).any():
        return {}
    label = "C4" if guide == "square-front" else "C5"
    previous = kept.get(label)
    if previous:
        old = _ends(previous, size)
        old = old[np.argsort(old[:, 1])]
        # Keep the independently estimated seat-front junction on a rounded
        # lip when the photographed edge is a narrow band rather than a
        # single pixel. A cushion-to-base join has its own part boundary.
        delta = old[0, 1] - top
        if not cushion_join and abs(delta) <= 0.15 * panel_height:
            band_y = np.polyval(upper_line, xs) + delta
            if edges.support(np.column_stack((xs, band_y)) / size) >= 0.63:
                upper_line[1] += delta
                top += delta
    sources = (
        "cushion-to-frame junction and fabric hem"
        if cushion_join
        else "front apron upper crease and fabric hem"
    )
    out = {label: _line(label, [cx, top], [cx, bottom], size, sources)}
    # Intersect the mid-height tape with the outer fabric on each side.
    # Evaluate at its own local height so camera roll is retained.
    midline = (upper_line + hem) * 0.5
    xx = np.arange(width)
    yy = np.clip(np.rint(np.polyval(midline, xx)).astype(int), 0, height - 1)
    union = (frame | arms[0] | arms[1])[yy, xx]
    hits = xx[union > 0]
    if not len(hits) or union[hits[0] : hits[-1] + 1].mean() < 0.97:
        return out
    ends = []
    for side, x in enumerate((hits[0], hits[-1])):
        if x < step or x >= width - step:
            return out
        y = yy[x]
        # Require a physical side boundary through this height. A cap
        # mask can otherwise stop at the internal seam or fold.
        h = max(4, round(0.20 * panel_height))
        samples = []
        for sy in np.linspace(y - h, y + h, 15).astype(int):
            if not 0 <= sy < height:
                return out
            pixels = np.flatnonzero((frame[sy] | arms[side][sy]) > 0)
            if len(pixels):
                samples.append([pixels[-1 if side else 0], sy])
        if len(samples) < 12:
            return out
        if edges.support(np.array(samples) / size) < 0.70:
            # Low-contrast outer upholstery can evade Canny. Require the
            # same signed colour step in each third of this short side wall.
            sx, sy = np.array(samples).T
            radius = max(2, round(0.012 * span))
            candidates = []
            for shift in range(-radius, radius + 1):
                probe = sx + shift
                if probe.min() < step or probe.max() >= width - step:
                    continue
                contrast = color[sy, probe + step] - color[sy, probe - step]
                direction = np.median(contrast, axis=0)
                strength = contrast @ direction / max(1, np.linalg.norm(direction))
                agreement = min(
                    np.median(group) for group in np.array_split(strength, 3)
                )
                if agreement >= 5:
                    candidates.append((agreement - 0.35 * abs(shift), shift))
            if not candidates:
                return out
            x += max(candidates)[1]
            y = np.polyval(midline, x)
        ends.append([x, y])
    if kept.get("D"):
        prior = _ends(kept["D"], size)
        prior = prior[np.argsort(prior[:, 0])]
        if np.linalg.norm(prior - ends, axis=1).max() < 0.16 * panel_height:
            # Both original endpoints agree with the independently fitted
            # sides and level. Preserve the existing editable stroke.
            out["D"] = kept["D"]
            return out
    out["D"] = _line("D", *ends, size, "outer upholstered frame at the apron midpoint")
    return out
