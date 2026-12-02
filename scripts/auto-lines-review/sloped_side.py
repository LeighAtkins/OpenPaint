"""Measure a continuous swooped outer side using the short-back sloped-arm guide."""

import cv2
import numpy as np


def _side_owner(detections, hem, size):
    candidates = []
    for cls, confidence, poly in detections:
        # A continuous upholstered rear and arm may be segmented as one back.
        if cls == 3 and confidence >= 0.35:
            # On one-piece upholstery the frame and back predictions can
            # independently outline the same side. Require agreement on the
            # whole face before accepting a frame-class proposal.
            contour = cv2.convexHull(np.float32(poly))
            area = cv2.contourArea(contour)

            def overlap(other):
                hull = cv2.convexHull(np.float32(other))
                shared, _ = cv2.intersectConvexConvex(contour, hull)
                return shared / max(1, area + cv2.contourArea(hull) - shared)

            if not any(
                c == 4 and q >= 0.16 and overlap(p) > 0.87 for c, q, p in detections
            ):
                continue
        elif cls not in (0, 1, 4) or confidence < 0.45:
            continue
        poly = np.asarray(poly, np.float32)
        x, y, w, h = cv2.boundingRect(poly)
        if w < 0.32 * size[0] or h < 0.17 * size[1] or x < 2 or x + w >= size[0] - 1:
            continue
        gaps = [
            abs(cv2.pointPolygonTest(poly, tuple(p), True))
            for p in np.linspace(*hem, 11)
        ]
        if max(gaps) < 0.10 * h and np.mean(gaps) < 0.045 * h:
            candidates.append((np.mean(gaps), poly))
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def _crown(rgb, mask, crown, width, height):
    # The parser sometimes cuts off the small rear crown. Only refine that
    # end. On a near arm the opposite arm can have indistinguishable fabric.
    tip_y, tip_x = np.where(mask)
    left = max(0, tip_x.min() - round(0.16 * width))
    right = min(mask.shape[1], tip_x.min() + round(0.38 * width))
    top = max(0, min(tip_y.min(), round(crown[1])) - round(0.25 * height))
    bottom = min(mask.shape[0], tip_y.min() + round(0.65 * height))
    tile = mask[top:bottom, left:right]
    if min(tile.shape, default=0) < 12:
        return None
    grow = max(3, round(0.12 * height))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1))
    band = cv2.dilate(tile, kernel)
    core = cv2.erode(tile, kernel)
    gc = np.where(core, 1, np.where(tile, 3, np.where(band, 2, 0))).astype(np.uint8)
    if not core.any() or not (gc == 0).any():
        return None
    cv2.setRNGSeed(0)
    cv2.grabCut(
        rgb[top:bottom, left:right], gc, None, None, None, 4, cv2.GC_INIT_WITH_MASK
    )
    cs = cv2.findContours(gc % 2, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    if not cs:
        return None
    pts = max(cs, key=cv2.contourArea).reshape(-1, 2) + [left, top]
    # A real crown turns smoothly from the outer wall over its highest point.
    rear = pts[np.argmin(pts[:, 0] + 0.16 * pts[:, 1])]
    high = pts[np.argmin(pts[:, 1])]
    if (
        rear[0] > tip_x.min() + 0.009 * width
        or not 0.008 * width < high[0] - rear[0] < 0.14 * width
        or high[1] > rear[1]
        or rear[1] - high[1] > 0.17 * height
        or high[1] > crown[1] + 0.055 * height
    ):
        return None
    return pts, rear, high


def _wall_crown(rgb, mask, width, height):
    """Recover a truncated rear crown from an edge connected to the outside wall."""
    rows, cols = np.where(mask)
    x, y = cols.min(), rows.min()
    # Extrapolate the unobstructed middle of the rear side wall into the
    # missing tip. Texture and the opposite arm can also form curved edges.
    ys = np.arange(y + round(0.20 * height), y + round(0.52 * height))
    wall = mask[ys].argmax(axis=1)
    slope, intercept = np.polyfit(ys, wall, 1)
    tolerance = max(3, 0.018 * width)
    if np.max(abs(wall - (slope * ys + intercept))) > tolerance:
        return None
    top = max(0, y - round(0.24 * height))
    left = max(0, x - round(0.15 * width))
    gray = cv2.cvtColor(
        rgb[top : y + round(0.2 * height), left : x + round(0.32 * width)],
        cv2.COLOR_RGB2GRAY,
    )
    smooth = cv2.GaussianBlur(gray, (0, 0), max(1, 0.0045 * height))
    edges = cv2.Canny(smooth, 10, 26)
    contours = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)[0]
    candidates = []
    for contour in contours:
        pts = contour.reshape(-1, 2) + [left, top]
        if len(pts) < 0.15 * height:
            continue
        rear = pts[np.argmin(pts[:, 0] + 0.16 * pts[:, 1])]
        high = pts[np.argmin(pts[:, 1])]
        if (
            not top + 2 < high[1] < y
            or not 0.008 * width < high[0] - rear[0] < 0.14 * width
            or not 0 < rear[1] - high[1] < 0.17 * height
            or abs(rear[0] - (slope * rear[1] + intercept)) > tolerance
        ):
            continue
        # Require connected edge support on both sides of the turn, including
        # several stations aligned to the extrapolated outside wall.
        far_y = rear[1] + np.linspace(0.025, 0.085, 5) * height
        expected = np.column_stack([slope * far_y + intercept, far_y])
        wall_errors = np.linalg.norm(pts[:, None] - expected, axis=2).min(axis=0)
        if wall_errors.max() > tolerance or pts[:, 0].max() - high[0] < 0.027 * width:
            continue
        candidates.append((wall_errors.mean(), pts, rear, high))
    if not candidates:
        return None
    _, pts, rear, high = min(candidates, key=lambda candidate: candidate[0])
    if any(
        np.linalg.norm(other_rear - rear) > tolerance
        for _, _, other_rear, _ in candidates
    ):
        return None
    return pts, rear, high


def _arc(poly, start, end, n=80):
    a, b = [np.argmin(np.linalg.norm(poly - point, axis=1)) for point in (start, end)]
    forward, reverse = (b - a) % len(poly), (a - b) % len(poly)
    steps = np.arange(forward + 1) if forward < reverse else -np.arange(reverse + 1)
    points = poly[(a + steps) % len(poly)]
    dist = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    along = np.linspace(0, dist[-1], n)
    return np.stack([np.interp(along, dist, c) for c in points.T], axis=1)


def _photo_rail(rgb, xs, ys, height, width):
    # Search the near upholstery transition in each column. Color just below a
    # candidate should agree with the fabric deeper inside the same face.
    # A cap corner can otherwise snap to a bright object behind the chair.
    h, w = rgb.shape[:2]
    ys = cv2.GaussianBlur(ys.astype(float)[None], (0, 0), max(1, 0.015 * width))[0]
    radius = max(4, round(0.05 * height))
    offsets = np.arange(-radius, radius + 1)
    y = np.clip(np.rint(ys[:, None] + offsets).astype(int), 3, h - 4)
    xx = xs[:, None]
    delta = max(2, round(0.006 * height))
    below = rgb[np.minimum(y + delta, h - 1), xx].astype(float)
    above = rgb[np.maximum(y - delta, 0), xx].astype(float)
    inside = rgb[np.minimum(y + 3 * delta, h - 1), xx].astype(float)
    deep = rgb[np.clip(np.rint(ys + 0.09 * height).astype(int), 0, h - 1), xs].astype(
        float
    )
    diff = np.linalg.norm(below - above, axis=2)
    cost = (
        -np.minimum(24, diff)
        + 0.32 * np.minimum(100, np.linalg.norm(inside - deep[:, None], axis=2))
        + 0.48 * abs(offsets)
    )
    # Bounded offsets and a transition penalty avoid jumps between two seams.
    prev = cost[0]
    parents = []
    for row in cost[1:]:
        options = np.stack(
            [np.r_[np.inf, prev[:-1]] + 3, prev, np.r_[prev[1:], np.inf] + 3]
        )
        parents.append(1 - options.argmin(axis=0))
        prev = row + options.min(axis=0)
    idx = [int(prev.argmin())]
    for step in reversed(parents):
        idx.append(idx[-1] - step[idx[-1]])
    ridge = y[np.arange(len(xs)), idx[::-1]]
    return np.stack(
        [
            xs,
            cv2.GaussianBlur(ridge.astype(float)[None], (0, 0), max(1, 0.004 * width))[
                0
            ],
        ],
        axis=1,
    )


def _panel_slices(rail, front, rear, hem, wall_direction):
    # H2 belongs where the falling crown joins the low front run. Derive
    # that transition from the near rail in the photo, in its own orientation.
    x = rail[:, 0]
    order = np.argsort(x)
    x = x[order]
    y = rail[order, 1]
    t = np.linspace(0, 1, 101)
    xx = x[0] + t * (x[-1] - x[0])
    yy = cv2.GaussianBlur(np.interp(xx, x, y)[None], (0, 0), 2.2)[0]
    slope, offset = np.polyfit(xx[48:75], yy[48:75], 1)
    height = front[-1, 1] - front[0, 1]
    if height < 12 or abs(wall_direction[1]) < 1:
        return {}
    delta = yy - (slope * xx + offset)
    # Locate a sustained approach to the near rail. A flat rectangular
    # arm with a detached pillow cannot establish this junction.
    close = abs(delta) < max(3, 0.025 * height)
    candidates = [i for i in range(20, 66) if close[i : i + 8].all()]
    if not candidates or delta[8] > -0.06 * height:
        return {}
    ix = candidates[0]
    # Center the turn between first contact and a matching tangent.
    tang = np.gradient(yy, xx)
    steady = [i for i in range(ix, 68) if np.max(abs(tang[i : i + 4] - slope)) < 0.13]
    if not steady:
        return {}
    ix = steady[0]
    start = np.array([xx[ix], np.interp(xx[ix], x, y)])
    wall_dx = wall_direction[0] / wall_direction[1]
    if abs(wall_dx) > 0.45:
        return {}
    signed = hem[:, 0] - start[0] - (hem[:, 1] - start[1]) * wall_dx
    if signed.min() > 0 or signed.max() < 0:
        return {}
    end = np.array([np.interp(0, signed, hem[:, axis]) for axis in (0, 1)])
    paths = {"H2": np.stack([start, end])}
    # Both spans end at the visible front wall. G3 starts on H2; G2
    # continues across the whole panel to the photographed rear wall.
    across = hem[-1] - hem[0]
    if across[0] <= 0:
        return paths
    face = np.float32(np.concatenate([rail, front, hem[::-1], rear[::-1]]))

    def crossing(wall, center, direction):
        values = wall[:, 1] - center[1] - direction * (wall[:, 0] - center[0])
        hits = np.flatnonzero((values[:-1] <= 0) & (values[1:] > 0))
        if len(hits) != 1:
            return None
        j = hits[0]
        return wall[j] + (wall[j + 1] - wall[j]) * (-values[j]) / (
            values[j + 1] - values[j]
        )

    for label, fraction in (("G2", 10.2 / 92.4), ("G3", 43.8 / 92.4)):
        center = start + fraction * (end - start)
        direction = across[1] / across[0]
        if label == "G2":
            # Match the guide inset at H1 as well as H2. Taking only the
            # hem direction moves G2 away from the low rail under perspective.
            level = front[0] + fraction * (front[-1] - front[0])
            tip = crossing(front, level, 0)
            if tip is None or tip[0] - center[0] < 0.15 * across[0]:
                continue
            direction = (tip[1] - center[1]) / (tip[0] - center[0])
        a = crossing(rear, center, direction) if label == "G2" else center
        b = crossing(front, center, direction)
        if a is None or b is None:
            continue
        if label == "G2":
            # Test the independently sampled interior of the low run. Its
            # slope must also support the extrapolation to the rear wall.
            probes = start[0] + np.linspace(0.1, 0.8, 15) * (front[0, 0] - start[0])
            hem_order = np.argsort(hem[:, 0])
            upper = np.interp(probes, x, y)
            lower = np.interp(probes, hem[hem_order, 0], hem[hem_order, 1])
            clearance = fraction * (lower - upper)
            if clearance.min() <= 0:
                continue
            target = upper + clearance
            proposed = center[1] + direction * (probes - center[0])
            if np.max(abs(target - proposed) / clearance) > 0.5:
                continue
            check_direction, offset = np.polyfit(probes - center[0], target, 1)
            check_rear = crossing(rear, [center[0], offset], check_direction)
            if check_rear is None or np.linalg.norm(check_rear - a) > clearance.min():
                continue
        if all(
            cv2.pointPolygonTest(face, tuple(pt), True) >= -1
            for pt in np.linspace(a, b, 41)
        ):
            paths[label] = np.stack([a, b])
    return paths


def sloped_side_paths(rgb, lines, detections, edges):
    if not all(k in lines for k in ("G4", "H3", "G1")):
        return {}
    size = edges.size

    def points(label):
        l = lines[label]
        return np.array([[l["x1"], l["y1"]], [l["x2"], l["y2"]]]) * size

    hem, crown = points("G4"), points("H3")[0]
    if (
        np.min(
            np.minimum(
                np.vstack([hem, crown]) / size, 1 - np.vstack([hem, crown]) / size
            )
        )
        < 0.015
    ):
        return {}
    owner = _side_owner(detections, hem, size)
    if owner is None:
        return {}
    flip = crown[0] > hem[:, 0].mean()

    def mirror(p):
        p = np.asarray(p, dtype=float).copy()
        if flip:
            p[..., 0] = size[0] - 1 - p[..., 0]
        return p

    owner, crown = mirror(owner), mirror(crown)
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [owner.astype(int)], 1)
    owner = max(
        cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0],
        key=cv2.contourArea,
    ).reshape(-1, 2)
    x, y, w, h = cv2.boundingRect(owner)
    xs = np.arange(x, x + w)
    u = (xs - x) / w
    upper = mask[:, xs].argmax(axis=0)

    def slope(lo, hi):
        section = (u > lo) & (u < hi)
        return np.polyfit(xs[section], upper[section], 1)[0]

    rise = (slope(0.13, 0.29) - slope(0.53, 0.88)) * w / h
    if (
        not 0.38 < rise < 3.8
        or np.median(upper[u > 0.5]) - upper[u < 0.18].min() < 0.12 * h
    ):
        return {}

    def outer_corner(sx, sy):
        return owner[np.argmax(sx * (owner[:, 0] - x) / w + sy * (owner[:, 1] - y) / h)]

    rear_low, front_low = outer_corner(-1, 1.5), outer_corner(1, 1.5)
    subset = owner[owner[:, 0] > x + 0.70 * w]
    front_top = subset[np.argmax((subset[:, 0] - x) / w - (subset[:, 1] - y) / h)]

    def follow(seed, tol=0.017):
        route = edges.follow(mirror(seed) / size, max(2, round(tol * h)))
        if (
            route is None
            or min(edges.support(group) for group in np.array_split(route, 5)) < 0.65
        ):
            return None
        return mirror(route * size)

    bottom = follow(_arc(owner, rear_low, front_low))
    front = follow(_arc(owner, front_top, front_low))
    if bottom is None or front is None:
        return {}
    if np.linalg.norm(bottom[-1] - front[-1]) > 0.055 * h:
        return {}
    front[-1] = bottom[-1]
    paths = {"H1": front, "G4": bottom}
    oriented_rgb = np.ascontiguousarray(rgb[:, ::-1]) if flip else rgb

    def add_crown_routes():
        cap = _crown(oriented_rgb, mask, crown, w, h)
        recovered_wall = cap is None
        if recovered_wall:
            cap = _wall_crown(oriented_rgb, mask, w, h)
        if cap is None:
            return
        poly, rear, high = cap
        # End F2 at the transition from the shallow crown to the falling rail.
        px = np.arange(high[0], min(x + round(0.22 * w), poly[:, 0].max() + 1))
        top = np.full(len(px), np.nan)
        for i, col in enumerate(px):
            yy = poly[poly[:, 0] == col, 1]
            if len(yy):
                top[i] = yy.min()
        valid = np.isfinite(top)
        if valid.sum() <= 5:
            return
        top = np.interp(px, px[valid], top[valid])
        # A continuous photo edge can end just after the crown turns down.
        # The mask-based trace needs a larger drop to clear segmentation noise.
        drop = 0.004 if recovered_wall else 0.014
        end = np.flatnonzero(top > high[1] + max(1, drop * h))
        if not len(end):
            return
        join = np.array([px[end[0]], top[end[0]]])
        cap_seed = _arc(poly, rear, join, 35)
        cap_seed = cv2.GaussianBlur(cap_seed, (1, 7), 1.5)
        cap_route = follow(cap_seed, 0.055)
        # Start on the refined crown then follow the near owning mask.
        rx = np.arange(join[0], front_top[0] + 1).astype(int)
        if len(rx) <= 12:
            return
        r_y = np.interp(rx, xs, upper)
        # The part mask sometimes truncates the rear arm horizontally.
        # Join the photographed crown directly to the rising limb;
        # copying the truncated mask here can send G1 onto the far arm.
        connect = min(len(rx) - 1, max(2, int(x + 0.22 * w - rx[0])))
        r_y[:connect] = np.linspace(join[1], r_y[connect], connect + 1)[:-1]
        rail = _photo_rail(oriented_rgb, rx, r_y, h, w)
        if (
            min(edges.support(seg) for seg in np.array_split(mirror(rail) / size, 6))
            < 0.65
        ):
            # Low-contrast pale upholstery can have two gentle
            # gradients along its piping. Accept a gradient trace
            # only if it remains smooth across each short section.
            rail = follow(np.column_stack([rx, r_y]), 0.026)
            if rail is not None:
                trend = cv2.GaussianBlur(rail, (1, 0), 0.011 * w)
                if np.max(np.linalg.norm(rail - trend, axis=1)) > max(3, 0.023 * h):
                    rail = None
        # A mask contour can cut straight across a raised crown. Both
        # the rear wall and the top rail must reach the same cap.
        grid_y = np.linspace(rear[1], rear_low[1], 80)
        wall_x = (
            mask[np.clip(grid_y.astype(int), 0, size[1] - 1)]
            .argmax(axis=1)
            .astype(float)
        )
        shoulder = grid_y < y + 0.48 * h
        wall_x[shoulder] = np.interp(
            grid_y[shoulder],
            [rear[1], y + 0.48 * h],
            [rear[0], wall_x[np.argmin(abs(grid_y - (y + 0.48 * h)))]],
        )
        wall = follow(np.column_stack([wall_x, grid_y]), 0.026)
        if cap_route is None or wall is None:
            return
        wall[0], wall[-1] = cap_route[0], bottom[0]
        paths.update(F2=cap_route, H3=wall)
        if rail is None:
            return
        rail[0] = cap_route[-1]
        # The top trace supplies the shared front junction.
        near = np.argmin(np.linalg.norm(front - rail[-1], axis=1))
        joined_front = np.vstack([rail[-1], front[near + 1 :]])
        paths["H1"] = joined_front
        paths["G1"] = rail
        if "H2" in lines:
            axis = np.diff(mirror(points("H2")), axis=0)[0]
            paths.update(_panel_slices(rail, joined_front, wall, bottom, axis))

    add_crown_routes()
    return {label: mirror(route) / size for label, route in paths.items()}
