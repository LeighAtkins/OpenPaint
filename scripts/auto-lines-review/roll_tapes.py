"""Use the verified stem contact and the near roll's photographed upper piping."""

import cv2
import numpy as np


def roll_tapes(rgb, detections, crown, base):
    size = np.array(rgb.shape[1::-1])

    def ends(line):
        return np.array([[line["x1"], line["y1"]], [line["x2"], line["y2"]]]) * size

    foot = np.array(base.get("curvePoints") or (ends(base) / size)) * size
    seed = ends(crown)
    own = [np.float32(p) for c, q, p in detections if c in (0, 1) and q >= 0.45]
    if not own:
        return {}
    poly = max(
        own, key=lambda p: cv2.pointPolygonTest(p, tuple(foot.mean(axis=0)), True)
    )
    if cv2.pointPolygonTest(poly, tuple(foot.mean(axis=0)), True) < -0.025 * size.min():
        return {}
    flip = foot[:, 0].mean() > size[0] / 2

    def mirror(points):
        p = np.array(points, dtype=float)
        if flip:
            p[:, 0] = size[0] - 1 - p[:, 0]
        return p

    foot, seed, poly = map(mirror, (foot, seed, poly))
    foot = foot[np.argsort(foot[:, 0])]
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(poly)], 1)
    foot_y = foot[:, 1].mean()
    center_y = seed[:, 1].mean()
    height = foot_y - center_y
    if height < 16 or np.ptp(foot[:, 0]) < 5:
        return {}
    outer = mask.argmax(axis=1).astype(float)
    ys = np.arange(
        max(0, int(center_y - 0.20 * height)),
        min(len(outer), int(center_y + 0.20 * height) + 1),
    )
    ys = ys[mask[ys].any(axis=1)]
    if len(ys) < 5:
        return {}
    x0 = outer[ys].min()
    tip_y = np.mean(ys[outer[ys] <= x0 + max(1, 0.012 * height)])
    if x0 < 2 or abs(tip_y - center_y) > 0.22 * height:
        return {}
    side_y = np.linspace(tip_y + 0.59 * height, foot_y - 0.12 * height, 33).astype(int)
    side_x = outer[side_y]
    slope, intercept = np.polyfit(side_y, side_x, 1)
    if (
        abs(slope) > 0.9
        or np.percentile(abs(side_x - (slope * side_y + intercept)), 85) > 0.07 * height
    ):
        return {}
    x1 = foot[-1, 0] - slope * (foot[-1, 1] - tip_y)
    width = x1 - x0
    if not 0.32 * height < width < 1.9 * height:
        return {}
    # Search the lit-to-shaded turn between the top and the front cap.
    # Compare the full arch; an isolated stripe cannot establish an arm face.
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    if flip:
        gray = np.ascontiguousarray(gray[:, ::-1])
    # Search the interior wall from the inner C2 endpoint to the bulb.
    # A sloping stem outer edge can be a cover fold and supplies a prior only.
    tilt = np.clip((foot[-1, 1] - foot[0, 1]) / np.ptp(foot[:, 0]), -0.15, 0.15)
    widths = np.linspace(
        max(0.36 * height, 0.72 * width), min(2 * height, 1.55 * width), 31
    )
    # Candidate walls fan out from the same photographed stem contact.
    yspan = np.linspace(0.07, 0.90, 53)
    wall_top_y = tip_y + widths * tilt
    wall_x = (x0 + widths[:, None]) * (1 - yspan) + foot[-1, 0] * yspan
    wall_y = wall_top_y[:, None] * (1 - yspan) + foot[-1, 1] * yspan

    def wall_luma(off):
        px = np.clip(np.rint(wall_x + off), 0, size[0] - 1).astype(int)
        py = np.clip(np.rint(wall_y), 0, size[1] - 1).astype(int)
        return gray[py, px]

    wall_delta = max(2, min(6, 0.045 * width))
    outside, inside, mid = wall_luma(wall_delta), wall_luma(-wall_delta), wall_luma(0)
    signals = [
        outside - inside,
        inside - outside,
        2 * mid - outside - inside,
        outside + inside - 2 * mid,
    ]
    quality = []
    for signal in signals:
        sw = np.stack(
            [
                np.median(v, axis=1)
                for v in np.array_split(np.clip(signal, 0, 32), 5, axis=1)
            ],
            axis=1,
        )
        quality.append(
            0.55 * np.median(sw, axis=1) + 0.45 * np.quantile(sw, 0.2, axis=1)
        )
    wall_score = np.max(quality, axis=0)
    theta = np.linspace(np.pi, 0, 65)
    cs, sn = np.cos(theta), np.sin(theta)
    width_ids, heights, dy = np.meshgrid(
        np.arange(len(widths)),
        np.linspace(0.20, 0.52, 17),
        np.linspace(-0.045, 0.045, 5),
        indexing="ij",
    )
    ids = width_ids.ravel()
    ws = widths[ids]
    a = ws[:, None] / 2
    b = ws[:, None] * heights.ravel()[:, None]
    base_y = tip_y + dy.ravel()[:, None] * ws[:, None]
    y = base_y - b * sn + ws[:, None] * tilt * (cs + 1) / 2
    x = (
        x0
        + a * (1 + cs)
        + 0.35 * slope * (y - (base_y + ws[:, None] * tilt * (cs + 1) / 2))
    )
    tang = np.stack([np.gradient(x, axis=1), np.gradient(y, axis=1)], axis=-1)
    normal = tang[:, :, [1, 0]] * [-1.0, 1.0]
    normal /= np.maximum(np.linalg.norm(normal, axis=-1, keepdims=True), 1.0e-6)
    pts = np.stack([x, y], axis=-1)

    def lum(delta):
        probe = pts + delta * normal
        xx, yy = np.clip(np.rint(probe), 0, size - 1).astype(int).transpose(2, 0, 1)
        return gray[yy, xx]

    delta = np.clip(0.038 * width, 2, 7)
    center = lum(0)
    inside = lum(delta)
    outside = lum(-delta)
    ridge = np.maximum.reduce(
        [
            np.minimum(inside - center, outside - center),
            np.minimum(center - inside, center - outside),
            np.zeros_like(center),
        ]
    )
    # A raised piping ridge, a narrow groove, or a persistent change in
    # shading may support the boundary. The fitted part still owns the arc.
    response = np.minimum(32, np.maximum(ridge * 1.6, outside - inside))
    interior = response[:, 8:-8]
    sectors = np.stack(
        [np.median(g, axis=1) for g in np.array_split(interior, 5, axis=1)], axis=1
    )
    quality = 0.65 * np.median(sectors, axis=1) + 0.35 * np.min(sectors, axis=1)
    value = (
        quality
        + 0.95 * wall_score[ids]
        - 4 * abs(ws / width - 1)
        - 3 * abs(heights.ravel() - 0.36)
    )
    value[wall_score[ids] < 3.0] = -np.inf
    best = np.argmax(value)
    arc = pts[best]
    if (
        not np.isfinite(value[best])
        or quality[best] < 3.5
        or np.count_nonzero(sectors[best] > 3) < 4
    ):
        return {}
    # Measure the horizontal roll width and the height up the same front
    # cap from its photographed base. End C3 at the actual C2 curve.
    low_x = foot[0, 0] + 0.27 * np.ptp(foot[:, 0])
    low = np.array([low_x, np.interp(low_x, foot[:, 0], foot[:, 1])])
    level = arc[:, 1] - 0.5 * tilt * (arc[:, 0] - x0)
    high = arc[level <= level.min() + max(0.5, 0.008 * width)].mean(axis=0)
    routes = {"C3": np.array([high, low])}
    # On a double-piped roll the stem wall can lead to the rear piping.
    # Approach from inside the front face and stop where a sustained change
    # in shade begins, before the outer ridge on the long side of the arm.
    inner = arc[-1]
    width = inner[0] - arc[0, 0]
    xs = np.arange(inner[0] - 0.25 * width, inner[0] + 0.08 * width + 1)
    offsets = np.linspace(-0.075, 0.075, 13) * width
    if len(xs) >= 5:
        delta = max(1.5, 0.043 * width)

        def bands(dx):
            xx = np.clip(np.rint(xs + dx), 0, size[0] - 1).astype(int)
            yy = np.clip(
                np.rint(inner[1] + offsets[:, None] + tilt * (xs + dx - inner[0])),
                0,
                size[1] - 1,
            ).astype(int)
            return gray[yy, xx]

        dif = bands(delta) - bands(-delta)
        coherent = np.maximum(
            np.quantile(dif, 0.25, axis=0), np.quantile(-dif, 0.25, axis=0)
        )
        peaks = (
            np.flatnonzero(
                (coherent[1:-1] >= coherent[:-2])
                & (coherent[1:-1] > coherent[2:])
                & (coherent[1:-1] >= max(5, 0.55 * coherent.max()))
            )
            + 1
        )
        if len(peaks):
            end = xs[peaks[0]]
            routes["C1"] = np.array([arc[0], [end, inner[1] + tilt * (end - inner[0])]])
    accepted = {}
    owner = np.float32(poly)
    tolerance = max(1.5, 0.018 * width)
    for label, path in routes.items():
        distances = [
            cv2.pointPolygonTest(owner, tuple(p), True) for p in np.linspace(*path, 101)
        ]
        if (
            min(distances[0], distances[-1]) >= -tolerance
            and np.mean(np.asarray(distances) < -tolerance) <= 0.02
        ):
            accepted[label] = mirror(path) / size
    return accepted
