"""Recover a missing square-arm front-cap height from two photographed fabric junctions."""

import cv2

import numpy as np


def _silhouette_turns(rgb, polygon, side):
    """Locate the two silhouette turns bounding the outside of the arm mask."""
    x, y, width, height = cv2.boundingRect(np.int32(polygon))
    if width < 2 or height < 8:
        return None
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(polygon)], 255)
    direction = -1 if side == "left" else 1
    step = max(2, round(height * 0.035))
    scan_rows = []
    outer_columns = []
    for row in range(y, y + height):
        xs = np.where(mask[row])[0]
        if xs.size:
            scan_rows.append(row)
            outer_columns.append(xs[0] if direction == -1 else xs[-1])
    scan_rows = np.array(scan_rows)
    outer_columns = np.array(outer_columns)
    edge = outer_columns * direction

    def slope(index, other_index):
        return (edge[other_index] - edge[index]) / (
            scan_rows[other_index] - scan_rows[index]
        )

    corners = []
    for bottom in (False, True):
        candidates = []
        for index in range(step * 2, len(scan_rows) - 2):
            if (
                bottom
                and scan_rows[index] < y + 0.67 * height
                or not bottom
                and scan_rows[index] > y + 0.67 * height
            ):
                continue
            # Wide samples find the exterior wall. Short samples register its turn into each meeting surface.
            window = step
            incoming_slope = slope(index - window, index)
            outgoing_slope = slope(index, min(index + window, len(scan_rows) - 1))
            outer_offset = (edge[index] - np.max(edge)) / width
            rank = (
                (np.arctan(incoming_slope) - np.arctan(outgoing_slope))
                + 0.85 * outer_offset
                - (0.7 * abs(incoming_slope) if bottom else 0.7 * abs(outgoing_slope))
            )
            if (
                bottom
                and outgoing_slope >= -0.25
                or not bottom
                and incoming_slope <= 0.25
            ):
                continue
            candidates.append((rank, index))
        if not candidates:
            return None
        _, index = max(candidates)
        corners.append([float(outer_columns[index]), float(scan_rows[index])])
    if corners[1][1] - corners[0][1] < 0.3 * height:
        return None
    return np.array(corners)


def _register_contour(rgb, polygon, corners):
    """Register both branches of each mask corner to local photograph gradients."""
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(polygon)], 255)
    contour = max(
        cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0],
        key=cv2.contourArea,
    ).reshape(-1, 2)
    height = np.ptp(polygon[:, 1])
    radius = max(5, round(0.045 * height))
    luminance = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype("f")
    luminance = cv2.GaussianBlur(luminance, (0, 0), 1.1)
    gx = cv2.Sobel(luminance, cv2.CV_32F, 1, 0) / 8
    gy = cv2.Sobel(luminance, cv2.CV_32F, 0, 1) / 8
    offsets = np.mgrid[-radius : radius + 1, -radius : radius + 1].reshape(2, -1).T
    adjusted = []
    for tip in corners:
        anchor = np.argmin(np.linalg.norm(contour - tip, axis=1))
        length = len(contour)
        step = max(7, round(0.09 * height))
        indices = (
            anchor + np.r_[np.arange(-step, -2), np.arange(3, step + 1)]
        ) % length
        tangents = contour[(indices + 3) % length] - contour[(indices - 3) % length]
        normals = (
            np.column_stack([-tangents[:, 1], tangents[:, 0]])
            / np.maximum(1, np.linalg.norm(tangents, axis=1))[:, None]
        )
        positions = contour[indices] + offsets[:, None, :]
        x = np.clip(positions[:, :, 0], 0, mask.shape[1] - 1)
        y = np.clip(positions[:, :, 1], 0, mask.shape[0] - 1)
        edge_strength = abs(gx[y, x] * normals[:, 0] + gy[y, x] * normals[:, 1])
        before, after = np.split(np.minimum(edge_strength, 40), 2, axis=1)
        score = (
            np.minimum(before.mean(axis=1), after.mean(axis=1))
            + 0.23 * (before.mean(axis=1) + after.mean(axis=1))
            - 0.18 * np.linalg.norm(offsets, axis=1)
        )
        adjusted.append(tip + offsets[score.argmax()])
    return np.array(adjusted)


def _intersect_front_hem(rgb, arm, detections, top, side):
    """Intersect the projected outer wall with the registered lower edge of the front apron."""
    size = np.array(rgb.shape[1::-1])
    proposals = []
    for part_class, confidence, polygon in detections:
        polygon = np.array(polygon)
        if (
            part_class == 3
            and confidence > 0.5
            and np.ptp(polygon[:, 0]) > 0.36 * size[0]
            and min(polygon[:, 0]) < size[0] / 2 < max(polygon[:, 0])
        ):
            proposals.append(polygon)
    if not proposals:
        return
    base = max(proposals, key=lambda polygon: np.percentile(polygon[:, 1], 90))
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [base.astype("int32")], 1)
    x0, x1 = np.quantile(base[:, 0], [0.05, 0.95])
    xs = np.arange(round(x0), round(x1))
    bottom = np.array(
        [np.where(mask[:, x])[0][-1] if mask[:, x].any() else 0 for x in xs]
    )
    present = bottom > 0
    xs = xs[present]
    bottom = bottom[present]
    if len(xs) < 20:
        return
    luminance = cv2.GaussianBlur(
        cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype("f"), (0, 0), 1
    )
    vertical_gradient = cv2.Sobel(luminance, cv2.CV_32F, 0, 1) / 8
    shifts = np.arange(-8, 9)
    ys = np.clip(bottom[:, None] + shifts, 0, len(mask) - 1)
    rows = (
        bottom
        + shifts[
            (abs(vertical_gradient[ys, xs[:, None]]) - 0.55 * abs(shifts)).argmax(
                axis=1
            )
        ]
    )
    vx, vy, x, y = cv2.fitLine(
        np.float32(np.c_[xs, rows]), cv2.DIST_HUBER, 0, 0.01, 0.01
    ).ravel()
    if abs(vy) > 0.25 * abs(vx):
        return
    slope = vy / vx
    intercept = y - slope * x
    wall = np.zeros_like(mask)
    cv2.fillPoly(wall, [arm.astype("int32")], 1)
    hem_y = slope * top[0] + intercept
    wall_rows = np.arange(
        max(0, round(0.35 * hem_y + 0.65 * top[1])),
        min(mask.shape[0], round(0.83 * hem_y + 0.17 * top[1])),
    )
    edge = []
    for y in wall_rows:
        wall_columns = np.flatnonzero(wall[y])
        if len(wall_columns):
            edge.append([wall_columns[0 if side == "left" else -1], y])
    if len(edge) < 10:
        return
    vx, vy, x, y = cv2.fitLine(np.float32(edge), cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
    if abs(vx) > 0.55 * abs(vy):
        return
    wall_intercept = x - vx / vy * y
    hem_y = (slope * wall_intercept + intercept) / (1 - slope * vx / vy)
    return np.array([hem_y * vx / vy + wall_intercept, hem_y])


def _fit_two_edges(rgb, other_end, seed, side):
    """Triangulate a corner by testing both incident edges in the photograph."""
    span = np.linalg.norm(seed - other_end)
    if span < 1:
        return seed
    to_other_end = (other_end - seed) / span
    inward = np.array([1.0, 0.0]) if side == "left" else np.array([-1.0, 0.0])
    radius = min(17, max(5, round(span * 0.07)))
    offsets = np.mgrid[-radius : radius + 1, -radius : radius + 1].reshape(2, -1).T
    tips = seed + offsets
    lab = cv2.cvtColor(
        cv2.GaussianBlur(rgb, (0, 0), 1.2).astype("f") / 255, cv2.COLOR_RGB2LAB
    )

    def scan(ray, normal):
        points = (
            tips[:, None, :]
            + np.linspace(max(1.5, 0.012 * span), max(7, 0.1 * span), 11)[None, :, None]
            * ray
        )

        def sample(delta):
            sample_points = (points + delta * normal).astype("float32")
            return cv2.remap(
                lab,
                sample_points[:, :, 0],
                sample_points[:, :, 1],
                cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )

        positive = sample(2.2)
        negative = sample(-2.2)
        difference = positive - negative
        reference = np.median(difference, axis=1)
        aligned = (difference * reference[:, None]).sum(axis=2) / np.maximum(
            0.1, np.linalg.norm(reference, axis=1)
        )[:, None]
        return np.quantile(aligned, 0.25, axis=1)

    positive = scan(to_other_end, inward)
    negative = scan(inward, to_other_end)
    strength = (
        np.minimum(positive, negative)
        + 0.25 * (np.minimum(positive, 40) + np.minimum(negative, 40))
        - 0.28 * np.linalg.norm(offsets, axis=1)
    )
    return tips[np.argmax(strength)]


def _trace_wall(rgb, endpoints):
    """Trace continuous color contrast near the projected wall with both endpoints pinned."""
    top, hem = np.asarray(endpoints, dtype=float)
    span = np.linalg.norm(hem - top)
    along = (hem - top) / span
    across = np.array([-along[1], along[0]])
    count = max(20, round(span))
    stations = np.linspace(0, 1, count + 1)
    half_width = max(3, round(span * 0.085))
    offsets = np.arange(-half_width, half_width + 1)
    centers = top + (hem - top) * stations[:, None]
    sample_grid = centers[:, None] + offsets[None, :, None] * across
    image = cv2.cvtColor(
        cv2.GaussianBlur(rgb, (3, 3), 0.7).astype("float32") / 255, cv2.COLOR_RGB2LAB
    )

    def sample(distance):
        points = (sample_grid + distance * across).astype(np.float32)
        return cv2.remap(
            image,
            points[:, :, 0],
            points[:, :, 1],
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

    delta = np.clip(0.006 * span, 1.25, 3)
    width = np.linalg.norm(sample(delta) - sample(-delta), axis=2)
    broad = np.linalg.norm(sample(2.5 * delta) - sample(-2.5 * delta), axis=2)
    quality = np.minimum(30, width) + 0.24 * np.minimum(25, broad)
    # Select a continuous near-chord edge. A small distance cost retains straight seams through weak contrast.
    cost = 0.36 * np.abs(offsets) - quality
    state = np.full(len(offsets), 1e8)
    state[half_width] = 0.0
    indices = np.arange(len(offsets))
    neighbors = np.clip(indices + np.array([-1, 0, 1])[:, None], 0, len(indices) - 1)
    history = []
    for row in cost[1:]:
        candidate_costs = state[neighbors] + np.array([2.4, 0.0, 2.4])[:, None]
        parent = neighbors[candidate_costs.argmin(axis=0), indices]
        history.append(parent)
        state = row + candidate_costs.min(axis=0)
    path = [half_width]
    for step in reversed(history):
        path.append(step[path[-1]])
    result = sample_grid[np.arange(count + 1), path[::-1]].copy()
    result[[0, -1]] = np.array([top, hem])
    return result


def _sample_lab(lab, points):
    map_points = np.asarray(points, np.float32).reshape(-1, 1, 2)
    return cv2.remap(
        lab, map_points, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    ).reshape(-1, 3)


def _bank_contrast(lab_image, route, inward, delta):
    """Require contrast in each fifth of the route while checking the inward fabric bank."""
    # Across the photographed edge the two textile/room banks must stay separated,
    # with less change along the owning bank than across it.
    inside = _sample_lab(lab_image, route + delta * inward)
    outside = _sample_lab(lab_image, route - delta * inward)
    farther_inside = _sample_lab(lab_image, route + 3 * delta * inward)
    cross = np.linalg.norm(inside - outside, axis=1) - 0.18 * np.linalg.norm(
        inside - farther_inside, axis=1
    )
    return float(np.min([np.median(part) for part in np.array_split(cross, 5)]))


def _wall_proposal(rgb, detections, polygon, side):
    """Propose an outer cap route and independently check its wall, crown and hem."""
    ends = _silhouette_turns(rgb, polygon, side)
    if ends is None:
        return None, {"reason": "no distinct contour turns"}
    registered = _register_contour(rgb, polygon, ends)
    hem_seed = _intersect_front_hem(rgb, polygon, detections, registered[0], side)
    if hem_seed is None:
        return None, {"reason": "upright does not meet front hem"}
    top = registered[0]
    hem = _fit_two_edges(rgb, top, hem_seed, side)
    span = np.linalg.norm(hem - top)
    if span < 35 or (hem - top)[1] < 0.87 * span:
        return None, {"reason": "wall too short or strongly oblique"}
    size = np.array(rgb.shape[1::-1])
    margin = np.min(np.vstack([top, hem, size - top, size - hem]))
    if margin < max(3, 0.02 * span):
        return None, {"reason": "corner clipped or at frame edge"}
    inward = np.array([1.0, 0]) if side == "left" else np.array([-1.0, 0])
    lab = cv2.cvtColor(
        cv2.GaussianBlur(rgb, (3, 3), 0.7).astype("f") / 255, cv2.COLOR_RGB2LAB
    )
    route = _trace_wall(rgb, [top, hem])
    chord = top + (hem - top) * np.linspace(0, 1, len(route))[:, None]
    delta = float(np.clip(span * 0.014, 1.4, 3.5))
    wall = _bank_contrast(lab, route[2:-2], inward, delta)
    wall_axis = (hem - top) / span

    def transverse_contrast(tip, inside):
        pts = tip + np.linspace(0.015 * span, 0.12 * span, 15)[:, None] * inward
        return _bank_contrast(lab, pts, inside, delta)

    crown_contrast = transverse_contrast(top, wall_axis)
    hem_contrast = transverse_contrast(hem, -wall_axis)
    max_deviation = float(np.max(np.linalg.norm(route - chord, axis=1))) / span
    alternate_crown = _fit_two_edges(rgb, hem, top, side)
    crown_gap = float(np.linalg.norm(alternate_crown - top))
    evidence = dict(
        wall=round(wall, 3),
        crown=round(crown_contrast, 3),
        hem=round(hem_contrast, 3),
        deviation=round(max_deviation, 4),
        capHeight=float(span),
        otherCrownDelta=round(crown_gap, 2),
        top=top.tolist(),
        foot=hem.tolist(),
        secondTop=alternate_crown.tolist(),
    )
    return route, evidence


def missing_square_cap_height(rgb, detections, *, material_recovery=False):
    """Return the best photographed C2 on a front already matched to the square guide."""
    height, width = rgb.shape[:2]
    if not detections or min(height, width) < 35:
        return None

    # The thresholds were validated on working photographs up to 1024 pixels long.
    # Larger uploads use the same working scale. Return normalized image coordinates.
    if max(width, height) > 1024:
        from PIL import Image

        working = Image.fromarray(rgb)
        working.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        rgb = np.asarray(working)
    size = np.array(rgb.shape[1::-1])
    scale = size / [width, height]
    parts = []
    for part_class, confidence, polygon in detections:
        points = np.asarray(polygon, dtype=float)
        if (
            points.ndim == 2
            and points.shape[1] == 2
            and len(points) >= 4
            and np.isfinite(points).all()
        ):
            parts.append(
                (part_class, confidence, np.clip(points * scale, [0, 0], size - 1))
            )

    best = None
    best_score = -np.inf
    for side in ("left", "right"):
        arms = [
            (confidence, polygon)
            for part_class, confidence, polygon in parts
            if part_class in (0, 1)
            and confidence >= 0.35
            and (np.median(polygon[:, 0]) < size[0] / 2) == (side == "left")
        ]
        if not arms:
            continue
        arm = max(arms, key=lambda item: item[0])[1]
        route, evidence = _wall_proposal(rgb, parts, arm, side)
        if route is None:
            continue
        recovery_evidence = {}
        if material_recovery:
            from square_cap_material import recover

            recovered = recover(rgb, arm, side, evidence)
            if recovered is None:
                continue
            route, recovery_evidence = recovered
        elif (
            evidence["wall"] < 3
            or evidence["crown"] < 2
            or evidence["hem"] < 3
            or evidence["deviation"] > 0.055
            or evidence["otherCrownDelta"] > max(2.5, 0.015 * evidence["capHeight"])
        ):
            continue
        score = (
            min(evidence["wall"], evidence["crown"], evidence["hem"])
            - 0.16 * evidence["otherCrownDelta"]
        )
        if score <= best_score:
            continue
        best_score = score
        points = route / size
        top, hem = points[[0, -1]].tolist()
        best = dict(
            label="C2",
            x1=top[0],
            y1=top[1],
            x2=hem[0],
            y2=hem[1],
            isCurve=True,
            curvePoints=points.tolist(),
            geometrySource=f"Follow the outside edge of the {side} front cap from the crown seam to the fabric hem.",
            faceOwner=f"{side} front arm cap",
            physicalLandmarks=[
                dict(feature="crown seam meets outer wall", point=top),
                dict(feature="outer wall meets fabric hem", point=hem),
            ],
            geometryEvidence=dict(
                method="square-cap-wall-52",
                workingSize=size.tolist(),
                wallContrast=evidence["wall"],
                crownContrast=evidence["crown"],
                hemContrast=evidence["hem"],
                crownDisagreementPx=evidence["otherCrownDelta"],
            ),
        )
        best["geometryEvidence"].update(recovery_evidence)
    return best
