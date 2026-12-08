"""Check a candidate rolled-cap section in the working photograph, using CPU arrays.

checked_sections(rgb, pred, details=None) accepts uint8 working-size RGB and a
whole-arm prediction. Returns {side: [[outerX,outerY],[innerX,innerY]]} in
working pixels. Optional details records the two tracks and gate measurements.
"""

import numpy as np
from PIL import Image, ImageDraw


def turning_point(edge, y, proportion):
    span = y[-1] - y[0]
    radius = max(5, round(proportion * span))
    first = np.argmin(edge)
    best = None
    for k in range(first + radius // 2, len(y) - radius - 1):
        upper = slice(k - radius, k - 1)
        lower = slice(k + 2, k + 1 + radius)
        if k - radius < 0:
            continue
        m1, b1 = np.polyfit(y[upper], edge[upper], 1)
        m2, b2 = np.polyfit(y[lower], edge[lower], 1)
        if m1 < 0.55 or abs(m2) > 0.38 or m1 - m2 < 0.5:
            continue
        junction = (b2 - b1) / (m1 - m2)
        if abs(junction - y[k]) > 0.35 * radius:
            continue
        residual = max(
            np.mean(abs(edge[upper] - m1 * y[upper] - b1)),
            np.mean(abs(edge[lower] - m2 * y[lower] - b2)),
        )
        if residual > max(1, 0.014 * span):
            continue
        score = (m1 - m2) / (1 + residual + abs(junction - y[k]) / radius)
        if best is None or score > best[0]:
            best = (score, [float(np.interp(junction, y, edge)), float(junction)])
    return best and np.array(best[1])


def outside_turn(polygon, size, side):
    im = Image.new("L", tuple(size))
    ImageDraw.Draw(im).polygon([tuple(p) for p in polygon], fill=1)
    mask = np.array(im)
    if side == "right":
        mask = mask[:, ::-1]
    y = np.flatnonzero(mask.any(axis=1))
    if len(y) < 40:
        return None
    edge = mask[y].argmax(axis=1)
    pivots = [turning_point(edge, y, width) for width in (0.085, 0.12)]
    if any(p is None for p in pivots) or np.linalg.norm(pivots[0] - pivots[1]) > max(
        2, 0.025 * np.ptp(y)
    ):
        return None
    point = np.mean(pivots, axis=0)
    if side == "right":
        point[0] = size[0] - 1 - point[0]
    return point


def exterior_visible(gray, tip, width):
    x, y = np.rint(tip).astype(int)
    radius = max(2, round(0.09 * width))
    if (
        x - 2 * radius < 0
        or x + 2 * radius >= gray.shape[1]
        or y - radius < 0
        or y + radius >= gray.shape[0]
    ):
        return False
    patch = gray[y - radius : y + radius + 1, x - 2 * radius : x + 2 * radius + 1]
    across = patch[:, -radius:].mean(axis=1) - patch[:, :radius].mean(axis=1)
    return bool(max(np.quantile(across, 0.2), np.quantile(-across, 0.2)) >= 12)


def trace_upright(rgb, tip, polygon, slope, evidence):
    height, width = rgb.shape[:2]
    mask = Image.new("1", (width, height))
    ImageDraw.Draw(mask).polygon([tuple(p) for p in polygon], fill=1)
    y = round(tip[1])
    row = np.flatnonzero(np.asarray(mask)[y])
    if not len(row):
        return
    span = row[-1] - tip[0]
    depth = round(0.40 * span)
    gap = max(4, round(0.19 * span))
    xs = np.arange(round(tip[0] + 0.12 * span), round(tip[0] + 0.82 * span))
    if (
        depth - gap < 4
        or len(xs) < 6
        or y - depth < 0
        or y + depth >= height
        or xs[0] < 4
        or xs[-1] + 4 >= width
    ):
        return
    grey = rgb @ np.array([0.299, 0.587, 0.114])
    offsets = np.arange(-depth, depth + 1)
    rows = y + offsets
    contrast = grey[rows[:, None], xs + 2] - grey[rows[:, None], xs - 2]
    tracks = []
    for selection in (offsets <= -gap, offsets >= gap):
        # Establish sign and position in a distant band before approaching the crossing.
        band = contrast[selection]
        signed_strength = np.percentile(np.stack([band, -band]), 30, axis=1)
        if selection[-1]:
            signed_strength[:, xs < tip[0] + 0.23 * span] = -np.inf
        polarity, peak = np.unravel_index(
            signed_strength.argmax(), signed_strength.shape
        )
        sign = (1, -1)[polarity]
        if signed_strength[polarity, peak] < 6:
            return
        centers = []
        for edge in sign * band:
            keep = abs(xs - xs[peak]) <= max(6, round(0.22 * span))
            if selection[-1]:
                keep &= xs >= tip[0] + 0.23 * span
            weights = np.maximum(0, edge - 0.35 * edge[keep].max()) * keep
            if weights.sum() < 6:
                return
            centers.append(float(np.average(xs, weights=weights)))
        lean, intercept = np.polyfit(offsets[selection], centers, 1)
        tracks.append((sign, float(lean), float(intercept)))
    evidence["tracks"] = tracks
    if tracks[0][0] != tracks[1][0] or any(abs(t[1]) > 0.85 for t in tracks):
        return
    tolerance = max(2.5, 0.13 * span)
    if abs(tracks[0][2] - tracks[1][2]) > tolerance:
        return
    sign = tracks[0][0]
    # Bridge the independently located bands. Test RGB profiles without searching
    # for a replacement crossing after a photometric failure.
    bridge = np.arange(-gap, gap + 1)
    weight = (bridge + gap) / (2 * gap)
    positions = (1 - weight) * (tracks[0][2] + bridge * tracks[0][1]) + weight * (
        tracks[1][2] + bridge * tracks[1][1]
    )
    profiles = []
    for dy, x in zip(bridge, positions):
        sampled = x + np.arange(-3, 4)
        pix = np.stack(
            [np.interp(sampled, np.arange(width), c) for c in rgb[y + dy].T], axis=1
        )
        profiles.append(pix)
    profiles = np.array(profiles)
    steps = sign * (profiles[:, 5] - profiles[:, 1]).mean(axis=1)
    jump = abs(np.diff(profiles, axis=0)).mean(axis=2).max()
    evidence.update(minCrossingStep=float(min(steps)), maxAlongBranchJump=float(jump))
    if min(steps) < max(5, 0.30 * np.median(steps)) or jump > max(
        9, 0.45 * np.median(steps)
    ):
        return
    x = positions[gap]
    p = [float(x), float(tip[1] + (x - tip[0]) * slope)]
    if not exterior_visible(grey, tip, x - tip[0]):
        return
    tape = np.arange(round(tip[0]) + 3, round(x) - 2)
    ys = np.rint(tip[1] + (tape - tip[0]) * slope).astype(int)
    if (
        len(tape) < 8
        or np.quantile(abs(grey[ys + 2, tape] - grey[ys - 2, tape]), 0.85) > 15
    ):
        return
    return p


def checked_sections(rgb, pred, details=None):
    details = {} if details is None else details
    rgb = np.asarray(rgb, dtype=float)
    w, h = pred["size"]
    if rgb.shape != (h, w, 3):
        raise ValueError("RGB must have prediction working dimensions")
    style = pred["style"]
    if style["rolled"] <= max(0.55, style["square"]):
        return {}
    arms = {}
    turns = {}
    for side in ("left", "right"):
        choices = [
            m
            for m in pred["masks"]["armrest"]
            if m["confidence"] >= 0.55
            and (np.median(np.asarray(m["points"])[:, 0]) < w / 2) == (side == "left")
        ]
        if not choices:
            return {}
        arms[side] = np.array(
            max(choices, key=lambda m: m["confidence"])["points"], dtype=float
        )
        turns[side] = outside_turn(arms[side], (w, h), side)
        if turns[side] is None:
            return {}
    delta = turns["right"] - turns["left"]
    if delta[0] <= 0 or abs(delta[1] / delta[0]) > 0.20:
        return {}
    result = {}
    for side, polygon in arms.items():
        tip = turns[side].copy()
        pixels = rgb
        slope = delta[1] / delta[0]
        if side == "right":
            tip[0] = w - 1 - tip[0]
            polygon[:, 0] = w - 1 - polygon[:, 0]
            pixels = rgb[:, ::-1]
            slope = -slope
        details[side] = {}
        inner = trace_upright(pixels, tip, polygon, slope, details[side])
        if inner is not None:
            if side == "right":
                inner[0] = w - 1 - inner[0]
            result[side] = [turns[side].tolist(), inner]
    return result


def fabric_outer_contact(rgb, outer, inner, evidence):
    """Find the photographed outside boundary at the proposed section height."""
    h, w = rgb.shape[:2]
    flip = inner[0] < outer[0]
    image = rgb[:, ::-1] if flip else rgb
    x = w - 1 - outer[0] if flip else outer[0]
    y = outer[1]
    span = abs(inner[0] - outer[0])
    radius = max(4, round(0.22 * span))
    half = max(2, round(0.10 * span))
    row = round(y)
    center = round(x)
    cols = np.arange(center - radius, center + radius + 1)
    ys = np.arange(row - half, row + half + 1)
    if cols.min() < 2 or cols.max() + 2 >= w or ys.min() < 0 or ys.max() >= h:
        return None
    strips = image[ys[:, None], cols].astype(float)
    vector = np.median(strips[:, -2:, :], axis=(0, 1)) - np.median(
        strips[:, :2, :], axis=(0, 1)
    )
    norm = np.linalg.norm(vector)
    if norm / np.sqrt(3) < 15:
        return None
    # Every row must show the same transition from outside material into fabric.
    # The positive derivative locates the interface between adjacent pixel centers.
    contrast = (np.diff(strips, axis=1) @ (vector / norm)) / np.sqrt(3)
    peaks = contrast.argmax(axis=1)
    strengths = contrast[np.arange(len(ys)), peaks]
    if min(strengths) < 8 or any((peaks == 0) | (peaks == len(cols) - 2)):
        return None
    edges = []
    for k, profile in zip(peaks, contrast):
        kernel = profile[k - 1 : k + 2]
        weights = np.maximum(0, kernel)
        # Use the first cloth-side half pixel at the interface.
        edges.append(float(cols[k] + 1 + np.average([-1.0, 0.0, 1.0], weights=weights)))
    edges = np.array(edges)
    # Evaluate exactly at the proposed height. Adjacent rows must independently
    # trace a connected branch, limiting the pull of nearby patches or texture.
    if max(abs(np.diff(edges))) > max(1.75, 0.06 * span):
        return None
    corrected = float(np.interp(y, ys, edges))
    if abs(corrected - x) > radius - 1:
        return None

    boundary_x = w - 1 - edges if flip else edges
    outer_x = w - 1 - corrected if flip else corrected
    evidence["outsideContact"] = dict(
        source="signed RGB transition from room into cap fabric",
        pointPx=[outer_x, y],
        adjacentBoundaryPx=np.column_stack((boundary_x, ys)).tolist(),
        minSignedStep=float(min(strengths)),
        shiftInwardPx=corrected - x,
    )
    return [outer_x, y]


def plain_rolled_cap_section(rgb, detections, style):
    """Return one C2, with normalized coordinates relative to the input RGB.

    Polygons are in input pixels. For images larger than 1024 px on the long
    edge, resize isotropically and apply the rounded per-axis scale to polygons.
    Divide the resulting working x/y by working width/height for output.
    For the evidence tracks only, x increases inward on both sides. Convert
    right-side x back to working pixels with working_width - 1 - x.
    """
    if not style or style.get("rolled", 0) <= max(0.55, style.get("square", 0)):
        return None
    rgb = np.asarray(rgb)
    h, w = rgb.shape[:2]
    if not h or not w:
        return None
    factor = min(1.0, 1024 / max(h, w))
    width, height = max(1, round(w * factor)), max(1, round(h * factor))
    scale = np.array([width / w, height / h])
    arms = []
    for cls, confidence, polygon in detections:
        if cls not in (0, 1) or confidence < 0.55:
            continue
        points = np.asarray(polygon, dtype=float)
        if (
            points.ndim == 2
            and points.shape[1] == 2
            and len(points) >= 3
            and np.isfinite(points).all()
        ):
            arms.append(dict(confidence=confidence, points=points * scale))
    if len(arms) < 2:
        return None
    if factor < 1.0:
        rgb = np.asarray(
            Image.fromarray(rgb).resize((width, height), Image.Resampling.LANCZOS)
        )
    details = {}
    pred = dict(
        size=(width, height),
        masks={"armrest": arms},
        style={"rolled": style["rolled"], "square": style.get("square", 0)},
    )
    sections = checked_sections(rgb, pred, details)
    if not sections:
        return None
    side = max(sections, key=lambda s: details[s]["minCrossingStep"])
    outer, inner = sections[side]
    outer = fabric_outer_contact(rgb, outer, inner, details[side])
    if outer is None:
        return None
    a, b = (np.asarray([outer, inner]) / [width, height]).tolist()
    return dict(
        label="C2",
        x1=a[0],
        y1=a[1],
        x2=b[0],
        y2=b[1],
        isCurve=False,
        faceOwner=f"{side} front arm cap",
        geometrySource=f"Interpolate across the plain {side} cap at its outside waist turn to the visible seat-facing upright.",
        physicalLandmarks=[
            dict(feature="outer cap waist turn", point=a),
            dict(feature="seat-facing upright crossing", point=b),
        ],
        geometryEvidence=dict(
            method="plain-rolled-cap-section",
            workingSize=[width, height],
            sourceSize=[w, h],
            interior="interpolated",
            **details[side],
        ),
    )
