"""Visible center tapes on a loose knife-edge cushion (printed CC-KE labels)."""

import cv2
import numpy as np

from cushion_outline import contact_material, trace_ridge_offsets


def _instance_outline(rgb, bbox, detections):
    size = np.array(rgb.shape[1::-1])
    low, high = np.asarray(bbox).reshape(2, 2) * size
    span = high - low
    center = (low + high) / 2
    if (
        not np.isfinite(span).all()
        or span.min() < 47
        or (low < 0).any()
        or (high > size).any()
    ):
        return None
    # One detector mask can include two touching pillows. Establish ownership
    # at the proposal center, then resolve the individual rim on the photograph.
    if not any(
        cls in (2, 3)
        and conf >= 0.31
        and len(poly) >= 3
        and cv2.pointPolygonTest(np.float32(poly), tuple(center), False) >= 0
        for cls, conf, poly in detections
    ):
        return None
    padding = np.maximum(8, 0.075 * span)
    lo = np.maximum(0, np.floor(low - padding).astype(int))
    hi = np.minimum(size, np.ceil(high + padding).astype(int))
    crop = rgb[lo[1] : hi[1], lo[0] : hi[0]]
    y, x = np.indices(crop.shape[:2])
    distance = np.maximum(
        abs(x + lo[0] - center[0]) / (span[0] / 2),
        abs(y + lo[1] - center[1]) / (span[1] / 2),
    )
    mask = np.full(crop.shape[:2], cv2.GC_BGD, np.uint8)
    mask[distance < 1.07] = cv2.GC_PR_BGD
    mask[distance < 1] = cv2.GC_PR_FGD
    mask[distance < 0.40] = cv2.GC_FGD
    if not np.any(mask == cv2.GC_BGD):
        return None
    # Where the surroundings differ in chroma from the center fabric, keep
    # floor-colored pixels out of the cushion even if the floor has a strong edge.
    chroma = cv2.cvtColor(crop, cv2.COLOR_RGB2LAB)[:, :, 1:].astype(np.float32)
    inner = chroma[distance < 0.4]
    cloth = np.median(inner, axis=0)
    spread = np.maximum(2.0, np.median(abs(inner - cloth), axis=0))
    outside = (chroma[distance > 1.07] - cloth) / spread
    different = np.linalg.norm(outside, axis=1) > 5
    if different.sum() >= max(32, 0.30 * len(outside)):
        backdrop = np.median(outside[different], axis=0)
        magnitude = np.linalg.norm(backdrop)
        if magnitude >= 6:
            axis = backdrop / magnitude
            chromatic = (chroma - cloth) / spread
            toward = chromatic @ axis
            normal = np.array([-axis[1], axis[0]])
            lateral = abs(chromatic @ normal)
            outside_lateral = abs(outside[different] @ normal)
            background = (toward > max(4, 0.46 * magnitude)) & (
                lateral < max(4, np.quantile(outside_lateral, 0.86) + 1)
            )
            mask[(distance > 0.45) & background] = cv2.GC_BGD
            fabric = np.uint8(
                (abs(toward) < min(3.8, 0.28 * magnitude)) & (lateral < 4)
            )
            fabric = cv2.erode(fabric, np.ones((5, 5), np.uint8))
            mask[(distance < 1.01) & (fabric == 1)] = cv2.GC_FGD
    cv2.setRNGSeed(0)
    cv2.grabCut(crop, mask, None, None, None, 3, cv2.GC_INIT_WITH_MASK)
    outlines = cv2.findContours(mask % 2, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    if not outlines:
        return None
    poly = max(outlines, key=cv2.contourArea)[:, 0] + lo
    if (poly.min(0) < 2).any() or (poly.max(0) >= size - 2).any():
        return None
    if np.min(np.ptp(poly, axis=0) / span) < 0.84:
        return None
    return poly


def _rim_arcs(poly):
    hull = cv2.convexHull(np.int32(poly))
    perimeter = cv2.arcLength(hull, True)
    for fraction in (0.012, 0.018, 0.024, 0.034, 0.045, 0.060):
        quad = cv2.approxPolyDP(hull, fraction * perimeter, True)[:, 0]
        if len(quad) <= 4:
            break
    if len(quad) != 4:
        return None
    # A T return can also have two concave sides, but its wide rail extends
    # far beyond the opposing stem. A strongly foreshortened face is ambiguous.
    widths = np.linalg.norm(quad - np.roll(quad, 1, axis=0), axis=1)
    if np.any(
        np.minimum(widths[:2], widths[2:]) < 0.65 * np.maximum(widths[:2], widths[2:])
    ):
        return None
    tips = sorted(np.argmin(np.linalg.norm(poly - corner, axis=1)) for corner in quad)
    arcs, dips = [], []
    for i, start in enumerate(tips):
        end = tips[(i + 1) % 4]
        part = poly[(start + np.arange((end - start) % len(poly) + 1)) % len(poly)]
        perimeter_length = np.linalg.norm(np.diff(part, axis=0), axis=1).sum()
        chord = part[-1] - part[0]
        length = np.linalg.norm(chord)
        if length < 32 or perimeter_length > 1.45 * length:
            return None
        station = (part - part[0]) @ chord / length**2
        order = np.argsort(station)
        arc = np.column_stack(
            [
                np.interp(np.linspace(0.0, 1.0, 101), station[order], col[order])
                for col in part.T
            ]
        )
        normal = chord[[1, 0]] * [-1, 1] / length
        normal *= np.sign((quad.mean(0) - arc[0]) @ normal)
        dips.append(np.median((arc[27:73] - arc[0]) @ normal) / length)
        arcs.append(arc)
    # The fabric pinches into projecting tips. Rounded box corners bulge out
    # from the tip chord, even when the raw template also proposes CC-KE.
    if (
        np.median(dips) < 0.012
        or min(dips) < -0.035
        or sum(d > 0.014 for d in dips) < 2
    ):
        return None
    return arcs


def _rim_evidence(gray, arc, center):
    length = np.linalg.norm(arc[-1] - arc[0])
    tangent = np.gradient(cv2.GaussianBlur(arc, (1, 9), 1.9), axis=0)
    normal = tangent[:, [1, 0]] * [-1, 1]
    normal /= np.maximum(0.01, np.linalg.norm(normal, axis=1, keepdims=True))
    normal *= np.sign((center - arc[50]) @ normal[50])
    offsets = np.arange(-max(8, round(0.035 * length)), int(0.13 * length) + 1)
    grid = np.float32(arc[:, None] + normal[:, None] * offsets[None, :, None])
    x, y = grid.transpose(2, 0, 1)
    light = cv2.remap(gray, x, y, cv2.INTER_LINEAR)
    light = cv2.GaussianBlur(light, (3, 5), 0.8, sigmaY=1)
    gap = max(1, round(0.005 * length))

    def gradient(delta):
        return np.roll(light, -delta, axis=1) - np.roll(light, delta, axis=1)

    # A flange has a second step inside the rim. Compare narrow and broad
    # contrast so that gradual shading over the pad does not supply a flange.
    # The inboard band is blurred over three pixels. One-pixel differences
    # can miss both sides of a real flange in a smaller photo.
    flange_gap = max(2, gap)
    step = gradient(flange_gap) - 0.36 * gradient(3 * flange_gap)
    interior = (offsets >= max(4, 0.015 * length)) & (offsets <= 0.09 * length)
    flange = False
    if interior.any():
        for sign in (-1, 1):
            response = sign * step[:, interior]
            index = trace_ridge_offsets(
                np.clip(response, 0, 24), offsets[interior] * 1.5
            )
            signal = response[np.arange(len(arc)), index]
            bands = [np.median(block) for block in np.array_split(signal[12:-12], 5)]
            if np.quantile(bands, 0.25) >= 13:
                flange = True
                break
    center_row = np.argmin(abs(offsets))
    contrast = np.median(abs(gradient(max(3, 2 * gap))[44:57, center_row]))
    # Reject a sudden detour onto an occluder at an otherwise smooth midpoint.
    local_chord = (arc[43:48].mean(0) + arc[53:58].mean(0)) / 2
    mismatch = abs((arc[50] - local_chord) @ normal[50])
    return flange, contrast >= 4 and mismatch < max(3, 0.012 * length)


def _visible_slice(lab, poly, ends):
    start, end = ends
    direction = end - start
    normal = direction[[1, 0]] * [-1, 1]
    sample_count = max(61, min(400, round(np.linalg.norm(direction))))
    points = start + np.linspace(0.07, 0.93, sample_count)[:, None] * direction
    if any(cv2.pointPolygonTest(np.int32(poly), tuple(p), False) < 0 for p in points):
        return False
    # Compare the tape pixels with fabric just to either side. A foreign
    # object in the middle does not become fabric simply because it is inside the rim.
    offsets = np.array([-0.12, -0.08, 0, 0.08, 0.12])
    grid = (points[:, None] + offsets[None, :, None] * normal).astype(np.float32)
    x, y = grid.transpose(2, 0, 1)
    colors = cv2.remap(lab, x, y, cv2.INTER_LINEAR)
    nearby = colors[:, [0, 1, 3, 4]]
    deviation = np.max(abs(colors[:, 2:3] - nearby), axis=2).min(axis=1)
    gap = max(3, round(0.025 * sample_count))
    return (
        np.max(np.convolve((deviation > 19).astype(int), np.ones(gap), "valid")) < gap
    )


def _instance_tapes(rgb, poly):
    arcs = _rim_arcs(poly)
    if arcs is None:
        return {}
    joints = np.array([arc[50] for arc in arcs])
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    evidence = [_rim_evidence(gray, arc, joints.mean(0)) for arc in arcs]
    if sum(flange for flange, _ in evidence) >= 2:
        return {}
    pairs = [np.array([i, i + 2]) for i in range(2)]
    axes = joints[2:] - joints[:2]
    vertical = abs(axes[:, 1]) / np.linalg.norm(axes, axis=1)
    if abs(vertical[0] - vertical[1]) < 0.20:
        return {}
    if vertical[0] < vertical[1]:
        pairs.reverse()
    size = np.array(rgb.shape[1::-1])
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    result = {}
    for code, pair, axis in zip("AB", pairs, (1, 0)):
        ends = joints[pair]
        if not all(
            evidence[i][1]
            and contact_material(
                rgb, joints[i], np.linalg.norm(arcs[i][-1] - arcs[i][0])
            )
            for i in pair
        ):
            continue
        if _visible_slice(lab, poly, ends):
            a, b = ends[np.argsort(ends[:, axis])] / size
            result[code] = dict(
                label=code,
                x1=float(a[0]),
                y1=float(a[1]),
                x2=float(b[0]),
                y2=float(b[1]),
                isCurve=False,
                geometrySource="projected center tape between photographed knife-edge seam midpoints",
            )
    return result


def knife_edge_tapes(rgb, result, detections):
    instances = result.get("cushionInstances") or []
    if result.get("view") != "cushion" or not any(
        i.get("svgCode") == "CC-KE" for i in instances
    ):
        return None
    # Keep the first indexed owner when the detector proposes the same pillow
    # twice. A duplicate cannot supply an independently measured cushion.
    unique = []
    boxes = []
    for instance in sorted(instances, key=lambda item: item["index"]):
        box = np.asarray(instance["bbox"]).reshape(2, 2)
        area = np.prod(box[1] - box[0])
        duplicate = False
        for other in boxes:
            overlap = np.prod(
                np.maximum(
                    0, np.minimum(box[1], other[1]) - np.maximum(box[0], other[0])
                )
            )
            if overlap > 0.75 * (area + np.prod(other[1] - other[0]) - overlap):
                duplicate = True
                break
        if not duplicate:
            boxes.append(box)
            unique.append(instance)
    instances = unique
    selected = result.get("activeCushionIndex")
    if isinstance(selected, int) or (isinstance(selected, str) and selected.isdigit()):
        instances = [i for i in instances if i["index"] == int(selected)]
    if not instances or any(i.get("svgCode") != "CC-KE" for i in instances):
        return None
    multiple = len(instances) > 1
    lines, missing = [], []
    for instance in instances:
        index = instance["index"]
        poly = _instance_outline(rgb, instance["bbox"], detections)
        paths = {} if poly is None else _instance_tapes(rgb, poly)
        for code in "ABC":
            label = f"{code}{index+1}" if multiple else code
            if code not in paths:
                missing.append(label)
            else:
                line = paths[code]
                if multiple:
                    line.update(label=label, baseLabel=code, cushionIndex=index)
                lines.append(line)
    return ("knife-edge", lines, missing) if lines else None
