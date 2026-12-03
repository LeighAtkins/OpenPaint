"""Partial CC-BE tapes from the selected cushion's perimeter, piping and gusset."""
import cv2
import numpy as np

from cushion_outline import owned_outline, texture_outline, trace_ridge_offsets


def _sample_arc(poly, start, end, count=75):
    n = len(poly)
    forward, back = (end-start) % n, (start-end) % n
    offsets = np.arange(forward + 1) if forward < back else -np.arange(back + 1)
    arc = poly[(start + offsets) % n]
    lengths = np.r_[0, np.cumsum(np.linalg.norm(np.diff(arc, axis=0), axis=1))]
    along = np.linspace(0, lengths[-1], count)
    return np.column_stack([np.interp(along, lengths, arc[:, k]) for k in (0, 1)])


def _soft_corners(poly, vertices):
    result = []
    for i, point in enumerate(vertices):
        first, second = point - vertices[i-1], point - vertices[(i+1) % len(vertices)]
        a, b = np.linalg.norm(first), np.linalg.norm(second)
        near = np.flatnonzero(np.linalg.norm(poly-point, axis=1) < .16 * min(a, b))
        if not len(near):
            return []
        outward = first/a + second/b
        result.append(near[np.argmax(poly[near] @ outward)])
    return result


def _front_piping(rim, rear, depth, edges):
    # The detected outline can follow the underside or floor. Look inside it
    # for the upper piping and require consistent contrast along the width.
    radius = round(min(.17*depth, .13*np.linalg.norm(rim[-1]-rim[0])))
    steps = np.arange(max(3, round(.007*depth)), radius+1)
    if len(steps) < 3:
        return None
    direction = rear-rim
    direction /= np.maximum(1, np.linalg.norm(direction, axis=1, keepdims=True))
    probes = rim[:, None] + steps[None, :, None] * direction[:, None]
    delta = np.clip(.005*depth, 1.5, 4.)

    def sample_luma(offset):
        xy = np.clip(np.rint(probes + offset*direction[:, None]), 0, edges.size-1).astype(int)
        return edges.luma[xy[:, :, 1], xy[:, :, 0]]

    upper, lower, center = sample_luma(delta), sample_luma(-delta), sample_luma(0)
    ridge = 2*center-upper-lower
    best = None
    rows = np.arange(len(rim))
    for contrast in (upper-lower, lower-upper, ridge, -ridge):
        response = np.clip(cv2.GaussianBlur(contrast, (1, 3), 0), 0, 40)
        indices = trace_ridge_offsets(response - .9*steps/radius, steps)
        values = response[rows, indices]
        strength = min(np.median(g) for g in np.array_split(values[5:-5], 6))
        if best is None or strength > best[0]:
            best = strength, response, indices, values
    strength, response, indices, values = best
    if strength < 9 or np.median(values) < 13:
        return None

    # A corner wrinkle can be stronger than the pipe. Restrict the second
    # trace to the gusset band established on the interior of this same edge.
    typical = np.median(steps[indices[11:-11]])
    allowed = steps <= typical + max(3, depth*.018)
    offsets = steps[allowed]
    response = response[:, allowed]
    indices = trace_ridge_offsets(response - .65*abs(offsets-typical), offsets)
    values = response[rows, indices]
    if min(np.median(g) for g in np.array_split(values[3:-3], 6)) < 5:
        return None
    return probes[:, allowed][rows, indices]


def _corner_thickness(edges, owner, front_seed):
    """Match the upper piping turn to the lower fabric turn on a visible corner."""
    w, h = edges.size
    pi = np.int32(owner)
    if cv2.contourArea(pi) < .94 * cv2.contourArea(cv2.convexHull(pi)):
        return None
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [pi], 1)
    x, _, width, height = cv2.boundingRect(pi)
    if min(width, height) < 36:
        return None
    xs = np.arange(x, x+width)
    lower = h-1-mask[::-1, xs].argmax(axis=0)
    profile = cv2.GaussianBlur(lower.astype(np.float32)[None], (0, 0), max(2, .012*width))[0]
    peak = profile.argmax()
    tip = np.array([xs[peak], profile[peak]])
    extent = round(.18*width)
    if min(peak, len(xs)-1-peak) <= extent+2:
        return None
    slopes = (profile[peak]-profile[[peak-extent, peak+extent]]) / extent
    if slopes.min() <= .21 or slopes.max() > 1.6:
        return None
    anchor = front_seed[np.argmin(abs(front_seed[:, 0]-tip[0]))]
    if abs(anchor[0]-tip[0]) > .09*width or not .11*height < tip[1]-anchor[1] < .66*height:
        return None
    positions = np.linspace(peak-extent, peak+extent, 63).astype(int)
    seed = np.column_stack([xs[positions], profile[positions]]) / edges.size
    bottom = edges.follow(seed, max(2, round(.018*height)))
    if bottom is None:
        return None
    bottom *= edges.size

    # Both wings of the upper corner must have the same photographic edge.
    # The B landmark localizes this search above the zipper.
    dx, dy, factor = np.meshgrid(np.linspace(-.055*width, .055*width, 21),
                                 np.linspace(-.10*height, .10*height, 41),
                                 np.linspace(.60, 1.25, 9), indexing="ij")
    shifts = np.column_stack([dx.ravel(), dy.ravel()]) + anchor-tip
    upper = bottom[None] + shifts[:, None]
    upper[:, :, 1] += (factor.ravel()[:, None]-1) * (bottom[:, 1]-tip[1])
    ix, iy = np.rint(upper).astype(int).transpose(2, 0, 1)
    step = max(2, round(.012*height))
    ix, iy = np.clip(ix, 0, w-1), np.clip(iy, step, h-step-1)
    before, after = edges.luma[iy-step, ix], edges.luma[iy+step, ix]
    ridge = 2*edges.luma[iy, ix]-before-after
    contrast = np.stack([before-after, after-before, ridge, -ridge], axis=-1)
    bands = [np.quantile(g, .27, axis=1) for g in np.array_split(contrast, 5, axis=1)]
    signal = np.min(bands, axis=0).max(axis=1)
    cost = np.linalg.norm((shifts-anchor+tip)/[.055*width, .10*height], axis=1)
    best = np.argmax(signal - 1.2*cost)
    if signal[best] < 3:
        return None
    cap = edges.follow(upper[best]/edges.size, max(2, round(.025*height)))
    if cap is None or min(edges.support(g) for g in np.array_split(cap, 5)) < .75:
        return None

    def turn_center(points):
        return points[points[:, 1] >= points[:, 1].max()-max(1, .009*height)].mean(axis=0)

    a, b = turn_center(cap*edges.size), turn_center(bottom)
    xy = np.clip(np.rint(np.linspace(a, b, 25)), 0, edges.size-1).astype(int)
    if abs(a[0]-b[0]) > .12*width or not mask[xy[1:-2, 1], xy[1:-2, 0]].all():
        return None
    return np.stack([a, b]) / edges.size


def _groove_profile(response, allowed, offsets, width, smooth):
    # Compare straight, image-supported fragments of a continuous stitch.
    # Tangential averaging suppresses the repeated fine texture of woven cloth.
    n = len(response)
    joints = np.unique(np.r_[np.arange(0, n - 1, 12), n - 1])
    delta = offsets[1] - offsets[0]
    radius = max(1, min(16, round(0.32 * width * 12 / ((n - 1) * delta))))
    steps = np.arange(-radius, radius + 1)
    levels = np.arange(len(offsets))[:, None]
    start = levels - steps
    valid = (start >= 0) & (start < len(offsets))
    start = np.clip(start, 0, len(offsets) - 1)
    prior = np.broadcast_to(
        np.where(allowed[0, :, None], 0.0, -1e5), (len(offsets), len(steps))
    )
    parents = []
    for a, b in zip(joints, joints[1:]):
        length = b - a
        reward = np.zeros(start.shape)
        for j in range(1, length + 1):
            at = np.rint(start + (levels - start) * j / length).astype(int)
            reward += np.where(
                allowed[a + j, at], np.clip(response[a + j, at], -9, 16), -40
            )
        turns = prior[start] - 6.0 * delta * abs(steps[:, None] - steps)
        parents.append(turns.argmax(axis=2))
        prior = (
            turns.max(axis=2)
            + reward
            - 0.65 * delta * abs(steps)
            - 0.018 * length * abs(offsets[:, None] - smooth[b])
        )
        prior[~valid] = -1e5
    level, previous = np.unravel_index(prior.argmax(), prior.shape)
    idx = [level]
    for choices in reversed(parents):
        level, previous = start[level, previous], choices[level, previous]
        idx.append(level)
    return np.interp(np.arange(n), joints, offsets[idx[::-1]])


def _sewn_edge(rim, rear, depth, edges, outer_band, paired, poly):
    """Find a narrow, continuous piping ridge, distinct from the silhouette."""
    vector = rim[-1] - rim[0]
    width = np.linalg.norm(vector)
    if min(width, depth) < 25:
        return None
    along = vector / width
    normal = along[[1, 0]] * [-1, 1]
    if (rear.mean(axis=0) - rim.mean(axis=0)) @ normal < 0:
        normal = -normal
    t = np.linspace(0, 1, 181)
    chord = rim[0] + t[:, None] * vector
    arc_x = (rim - rim[0]) @ along / width
    order = np.argsort(arc_x)
    exterior = np.interp(t, arc_x[order], ((rim - rim[0]) @ normal)[order])
    exterior = cv2.GaussianBlur(exterior[None], (17, 1), 3)[0]
    offsets = np.linspace(
        exterior.min() - 0.04 * depth, exterior.max() + 0.20 * depth, 100
    )
    xy = chord[:, None] + offsets[None, :, None] * normal

    def luma(shift):
        coords = np.float32(xy + shift * normal)
        signal = cv2.remap(
            edges.luma, coords[:, :, 0], coords[:, :, 1], cv2.INTER_LINEAR
        )
        return cv2.GaussianBlur(signal, (1, 7), 1.1)

    center = luma(0)
    gap = max(1.5, min(3.0, depth * 0.006))
    best = None
    for delta in (gap, 2 * gap):
        upper, lower = luma(delta), luma(-delta)
        for polarity in (1, -1) if paired else (-1,):
            # A dark stitch has brighter fabric on either side. Raised piping has
            # a lighter crest. A single step into the floor satisfies neither.
            response = np.minimum(
                polarity * (upper - center), polarity * (lower - center)
            )
            inset = offsets - exterior[:, None]
            minimum = 0.034 if polarity == 1 else (-0.032 if outer_band else 0.008)
            allowed = (inset >= minimum * depth) & (inset <= 0.18 * depth)
            reward = np.where(allowed, np.clip(response, -5, 16), -100.0)
            indices = np.asarray(trace_ridge_offsets(reward, offsets * 2.5))
            rows = np.arange(len(t))
            values = response[rows, indices]
            bands = np.array([np.median(part) for part in np.array_split(values, 8)])
            score = np.quantile(bands, 0.2) + 0.5 * np.median(bands)
            if (
                bands.min() < 2
                or np.median(bands) < 7
                or score < (9 if polarity == 1 else 12)
                or not allowed[rows, indices].all()
            ):
                continue
            if best is None or score > best[0]:
                best = score, response, offsets[indices], polarity
    if best is None:
        return None
    _, response, observed, polarity = best
    if paired and polarity == -1:
        # A broad highlight by itself does not identify stitching on a woven pad.
        return None
    # A contour step in the mask can create a shortcut onto a second rail.
    # Fit the dominant direction on the interior, then follow the local image
    # evidence near that curve, including where the piping turns at either end.
    keep = (t > 0.12) & (t < 0.88)
    for _ in range(3):
        if keep.sum() < len(t) / 3:
            return None
        smooth = np.polyval(np.polyfit(t[keep], observed[keep], 2), t)
        keep = (
            (t > 0.07) & (t < 0.93) & (abs(observed - smooth) < max(3.0, 0.024 * depth))
        )
    if polarity == 1:
        # A thin stitch can disappear into woven fabric near the ends. Use
        # the direction of observed segments on the groove to guide the search.
        segments = []
        for segment in edges.lines * edges.size:
            station = (segment - rim[0]) @ along / width
            level = (segment - rim[0]) @ normal
            dt = station[1] - station[0]
            if (
                abs(dt) < 0.055
                or not 0.12 < station.mean() < 0.88
                or abs(level[1] - level[0]) > 0.25 * abs(dt) * width
            ):
                continue
            residual = level - np.interp(station, t, observed)
            if np.max(abs(residual)) < max(2.5, 0.013 * depth):
                m = (level[1] - level[0]) / dt
                segments.append((abs(dt), level.mean() + m * (t - station.mean())))
        if not segments:
            return None
        smooth = np.median([line for _, line in segments], axis=0)
        # The side walls at stitch height can project farther sideways than
        # the turn at the underside. Follow the entire physical junction.
        station = (poly - rim[0]) @ along / width
        level = (poly - rim[0]) @ normal
        band = (0.035 * depth < level) & (level < 0.16 * depth)
        if not np.any(band):
            return None
        t = np.linspace(station[band].min() + 0.014, station[band].max() - 0.014, 181)
        chord = rim[0] + t[:, None] * vector
        ext = np.interp(t, arc_x[order], ((rim - rim[0]) @ normal)[order])
        # Extrapolation past the rounded front tip follows the observed side
        # contour. Take the outermost occupied station in each narrow slice.
        for i in np.flatnonzero((t < 0.12) | (t > 0.88)):
            local = level[abs(station - t[i]) < 0.006]
            if len(local):
                ext[i] = local.min()
        exterior = cv2.GaussianBlur(ext[None], (11, 1), 2)[0]
        amount = np.median(
            (observed - np.interp(np.linspace(0, 1, 181), t, exterior))[65:108]
        )
        if amount < 0.025 * depth:
            return None
        # The center stitch and the opposing outer edge jointly locate the
        # gusset. Re-sample the photo at its actual perspective and end turns.
        straight = np.interp(t, np.linspace(0, 1, 181), smooth)
        smooth = np.clip(straight, exterior + 0.20 * amount, exterior + 1.40 * amount)
        xy = chord[:, None] + offsets[None, :, None] * normal
        center = luma(0)
        response = np.maximum.reduce(
            [np.minimum(luma(g) - center, luma(-g) - center) for g in (gap, 2 * gap)]
        )
    if polarity == 1:
        allowed = (offsets - exterior[:, None] > 0.016 * depth) & (
            offsets - exterior[:, None] < 1.65 * amount
        )
        smooth = _groove_profile(response, allowed, offsets, width, smooth)
    near = abs(offsets - smooth[:, None]) < max(
        2.0, (0.010 if polarity == 1 else 0.030) * depth
    )
    near &= offsets - exterior[:, None] >= (-0.035 if outer_band else 0.004) * depth
    score = np.where(
        near, np.clip(response, -5, 18) - 0.16 * abs(offsets - smooth[:, None]), -100.0
    )
    indices = np.asarray(trace_ridge_offsets(score, offsets * 2))
    profile = cv2.GaussianBlur(offsets[indices][None], (9, 1), 1.8)[0]
    route = chord + profile[:, None] * normal
    # Track only through the two turns supported by the photograph. Interior
    # texture alone cannot identify where to stop the tape.
    ends = []
    for ids in (np.arange(19), np.arange(len(t) - 1, len(t) - 20, -1)):
        support = (
            (response[ids, indices[ids]] > 1)
            & near[ids, indices[ids]]
            & (profile[ids] - exterior[ids] > (-0.035 if outer_band else 0.002) * depth)
        )
        runs = np.convolve(support.astype(int), np.ones(5), "valid")
        gaps = np.flatnonzero(runs == 0)
        begin = gaps[-1] + 1 if len(gaps) else 0
        contacts = np.flatnonzero(runs[begin:] >= 3)
        if not len(contacts):
            return None
        ends.append(ids[begin + contacts[0] + 1])
    route = route[ends[0] : ends[1] + 1]
    arc = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(route, axis=0), axis=1))]
    return np.column_stack(
        [np.interp(np.linspace(0, arc[-1], len(rear)), arc, c) for c in route.T]
    )


def _paired_rail_model(segments, floor, stations, width, depth):
    """Identify two separately observed edges across the width of one pad."""
    if not len(segments):
        return None
    delta = segments[:, 1] - segments[:, 0]
    x, y = segments.mean(axis=1).T
    u = x / width
    relevant = (
        (abs(delta[:, 0]) > 0.025 * width)
        & (abs(delta[:, 1]) < 0.30 * abs(delta[:, 0]))
        & (u > -0.07)
        & (u < 1.07)
    )
    inset = y - np.interp(x, stations, floor)

    def spans_width(mask):
        bins = np.histogram(u[mask], bins=np.linspace(0, 1, 6))[0]
        return np.all(bins > 0)

    if not spans_width(relevant & (abs(inset) < max(2, 0.009 * depth))):
        return None
    interior = relevant & (inset > 0.013 * depth) & (inset < 0.14 * depth)

    def fit(mask):
        return np.polyfit(u[mask], y[mask], 2, w=np.sqrt(abs(delta[mask, 0])))

    candidates = []
    for i in np.flatnonzero(interior):
        matched = (
            interior
            & (np.sign(delta[:, 0]) == np.sign(delta[i, 0]))
            & (abs(inset - inset[i]) < max(2, 0.011 * depth))
        )
        if not spans_width(matched) or abs(delta[matched, 0]).sum() < 0.32 * width:
            continue
        residual = abs(y - np.polyval(fit(matched), u))
        matched &= residual < max(2.2, 0.009 * depth)
        if matched.sum() >= 6 and spans_width(matched):
            candidates.append((abs(delta[matched, 0]).sum(), fit(matched)))
    if not candidates:
        return None
    strength, model = max(candidates, key=lambda pair: pair[0])
    for other_strength, other in candidates:
        if (
            other_strength >= 0.8 * strength
            and max(abs(np.polyval(other - model, [0.15, 0.5, 0.85]))) > 0.015 * depth
        ):
            return None
    return model


def _paired_piping(rim, rear, depth, edges, poly):
    """Follow a directional fabric step to two turned corners inside the silhouette."""
    vector = rim[-1] - rim[0]
    width = np.linalg.norm(vector)
    if min(width, depth) < 25 or not len(edges.lines):
        return None
    along = vector / width
    inward = along[[1, 0]] * [-1, 1]
    if (rear.mean(axis=0) - rim.mean(axis=0)) @ inward < 0:
        inward = -inward
    axes = np.column_stack((along, inward))
    outline = (poly - rim[0]) @ axes
    stations = np.arange(round(outline[:, 0].min()), round(outline[:, 0].max()) + 1)
    indices = np.clip(
        np.rint(outline[:, 0]).astype(int) - stations[0], 0, len(stations) - 1
    )
    floor = np.full(len(stations), np.inf)
    np.minimum.at(floor, indices, outline[:, 1])
    observed = np.isfinite(floor)
    floor = np.interp(stations, stations[observed], floor[observed])
    floor = cv2.medianBlur(floor[None].astype(np.float32), 5)[0]
    segments = (edges.lines * edges.size - rim[0]) @ axes
    model = _paired_rail_model(segments, floor, stations, width, depth)
    if model is None:
        return None

    center = np.polyval(model, stations / width)
    mid = (stations > 0.2 * width) & (stations < 0.8 * width)
    inset = np.median((center - floor)[mid])
    if inset < 4:
        return None
    levels = np.arange(
        int(floor.min() - 8), int(np.quantile(floor, 0.92) + 0.17 * depth)
    )
    if len(levels) < 12:
        return None
    grid = rim[0] + stations[None, :, None] * along + levels[:, None, None] * inward
    x, y = np.float32(grid).transpose(2, 0, 1)
    strip = cv2.remap(edges.luma, x, y, cv2.INTER_LINEAR)
    smooth = cv2.GaussianBlur(strip, (0, 0), 2, sigmaY=0.7)
    gap = max(1, round(0.005 * depth))
    gradient = np.roll(smooth, -gap, axis=0) - np.roll(smooth, gap, axis=0)
    columns = np.arange(len(stations))
    rows = np.clip(np.rint(center - levels[0]).astype(int), 0, len(levels) - 1)
    polarity = np.sign(np.median(gradient[rows[mid], columns[mid]]))
    gradient *= polarity
    middle = (stations > 0.13 * width) & (stations < 0.87 * width)
    expected = np.where(middle, center, np.maximum(center, floor + inset))
    distance = abs(levels[:, None] - expected)
    inside = levels[:, None] - floor
    near = (
        (distance < max(3, 0.65 * inset))
        & (0.30 * inset < inside)
        & (inside < 2.4 * inset)
    )
    reward = np.where(near, np.clip(gradient, -6, 14) - 0.24 * distance, -18)

    # Adjacent columns share a pixel neighbor. This keeps an isolated second
    # highlight from pulling the trace across the intervening fabric.
    moves = np.arange(-1, 2)
    predecessors = np.clip(np.arange(len(levels))[:, None] + moves, 0, len(levels) - 1)
    best = reward[:, 0]
    parents = []
    for column in reward.T[1:]:
        cost = best[predecessors] - 2.1 * abs(moves)
        choice = cost.argmax(axis=1)
        parents.append(predecessors[np.arange(len(levels)), choice])
        best = column + cost[np.arange(len(levels)), choice]
    path = [best.argmax()]
    for parent in reversed(parents):
        path.append(parent[path[-1]])
    rows = np.array(path[::-1])
    profile = cv2.GaussianBlur(levels[rows][None].astype(np.float32), (0, 0), 2)[0]
    meets_turn = (
        (profile - center > 0.5 * inset)
        & (gradient[rows, columns] > 4)
        & near[rows, columns]
    )
    ends = []
    for order, direction in (
        (columns[stations < 0.16 * width][::-1], 1),
        (columns[stations > 0.84 * width], -1),
    ):
        if len(order) < 4:
            return None
        runs = np.flatnonzero(np.convolve(meets_turn[order], np.ones(4), "valid") == 4)
        if not len(runs):
            return None
        end = order[runs[0] + 1]
        # A slowly varying shadow also changes sign at a bend. A sewn turn
        # has contrast at the narrower scale, on the camera pixels at that end.
        xs = np.clip(
            end + direction * np.arange(-2 * gap, 7 * gap), 0, len(columns) - 1
        )
        ys = rows[xs]

        def contrast(shift):
            hi = np.minimum(ys + shift, len(levels) - 1)
            lo = np.maximum(ys - shift, 0)
            return polarity * (smooth[hi, xs] - smooth[lo, xs])

        broad_gap = max(gap + 1, round(2.5 * gap))
        narrow = contrast(gap)
        sharp = narrow - (gap / broad_gap) * contrast(broad_gap)
        if np.median(sharp) < max(1.2, 0.10 * np.median(narrow)):
            return None
        ends.append(end)
    # The two elbows alone cannot validate the middle. Compare each short
    # stretch of the actual tape to its flanks, so a missing edge or a different
    # strong occluding edge cannot bridge a gap in the piping.
    edge_signal = gradient[rows, columns][ends[0] : ends[1] + 1]
    window = max(4, round(0.06 * width))
    if len(edge_signal) < 3 * window:
        return None
    windows = np.lib.stride_tricks.sliding_window_view(edge_signal, window)
    strength = np.median(windows, axis=1)
    if np.min(strength) < 4:
        return None
    flanks = (strength[: -2 * window] + strength[2 * window :]) / 2
    middle_signal = strength[window:-window]
    if np.any(middle_signal < 0.45 * flanks) or np.any(middle_signal > 2.0 * flanks):
        return None
    points = (
        rim[0] + np.column_stack((stations, profile))[ends[0] : ends[1] + 1] @ axes.T
    )
    length = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    return np.column_stack(
        [np.interp(np.linspace(0, length[-1], len(rear)), length, c) for c in points.T]
    )


def _outline_rails(poly, rail, edges, layered=False, paired=False, material=False):
    pi = np.int32(poly)
    hull = cv2.convexHull(pi)
    area = cv2.contourArea(pi)
    if area < (.89 if layered else .94) * cv2.contourArea(hull):
        return {}
    perimeter = cv2.arcLength(hull, True)
    for fraction in np.linspace(.009, .065, 30):
        quad = cv2.approxPolyDP(hull, fraction*perimeter, True).reshape(-1, 2)
        if len(quad) <= 4:
            break
    if len(quad) != 4 or cv2.contourArea(quad) < (.72 if layered else .80) * area:
        return {}
    corners = _soft_corners(poly, quad)
    if not corners:
        return {}
    arcs = [_sample_arc(poly, corners[i], corners[(i+1) % 4]) for i in range(4)]
    axis = rail[1]-rail[0]
    axis /= max(1., np.linalg.norm(axis))
    candidates = []
    for i, arc in enumerate(arcs):
        vector = arc[-1]-arc[0]
        length = np.linalg.norm(vector)
        if length < 8 or abs(vector@axis) < .88*length:
            continue
        t = np.clip((rail.mean(axis=0)-arc[0])@vector/length**2, 0, 1)
        if np.linalg.norm(arc[0]+t*vector-rail.mean(axis=0)) < .12*length:
            candidates.append(i)
    if len(candidates) != 1:
        return {}
    i = candidates[0]
    rear, rim = arcs[i], arcs[(i+2) % 4][::-1]
    if (rim[0]-rear[0])@(rim[-1]-rear[-1]) <= 0:
        return {}
    depth = np.mean(np.linalg.norm(rim[[0, -1]]-rear[[0, -1]], axis=1))
    paths = {}
    fitted = edges.follow(rear/edges.size, max(2, round(.009*depth)))
    if fitted is not None and min(edges.support(g) for g in np.array_split(fitted, 5)) > .6:
        paths["A"] = fitted
    piping = None if paired or layered or material else _front_piping(rim, rear, depth, edges)
    if piping is None and ("A" in paths or layered):
        piping = _sewn_edge(rim, rear, depth, edges, layered or material, paired, poly)
    if paired and "A" in paths and piping is None:
        piping = _paired_piping(rim, rear, depth, edges, poly)
    if layered and piping is None:
        return {}
    if piping is not None:
        paths["B"] = piping / edges.size
        if "A" in paths:
            mid = len(piping)//2
            paths["C"] = [paths["A"][mid], paths["B"][mid]]
    return paths


def box_face_paths(rgb, instances, rear_seed, front_seed, edges, detections, paired=False):
    """Fit individual tapes on the instance addressed by this request's raw A."""
    size = edges.size
    matches = []
    for instance in instances:
        if instance.get("svgCode") != "CC-BE":
            continue
        bbox = np.array(instance["bbox"]).reshape(2, 2) * size
        center = rear_seed.mean(axis=0)*size
        if np.all(center >= bbox[0]-.03*size) and np.all(center <= bbox[1]+.03*size):
            matches.append(bbox)
    if len(matches) != 1:
        return {}
    bbox = matches[0]
    owners = []
    for cls, confidence, poly in detections:
        if confidence < .25 or len(poly) < 3:
            continue
        extent = np.stack([poly.min(axis=0), poly.max(axis=0)])
        error = np.max(np.abs((extent-bbox)/size))
        # An arm pad can carry an arm class; require tight agreement with the
        # independently selected cushion instance in that case.
        if (cls in (2, 3) and confidence >= .35 and error < .07) or (cls in (0, 1) and error < .022):
            owners.append((confidence, poly))
    if not owners:
        return {}
    _, owner = max(owners, key=lambda item: item[0])
    width, height = bbox[1] - bbox[0]
    # A wide flanged cushion can overlap a second upholstered layer. Its
    # narrowed top and projecting flange make a less convex silhouette.
    layered = width > 2 * height and any(
        c == 3 and q > .5 and p is not owner and p[:, 1].max() > bbox[1, 1] + .09 * height
        and p[:, 1].min() > bbox[0, 1] + .40 * height
        and min(bbox[1, 0], p[:, 0].max()) - max(bbox[0, 0], p[:, 0].min()) > .70 * width
        for c, q, p in detections
    )
    radius = max(5, round(.046*min(bbox[1]-bbox[0])))
    cv2.setRNGSeed(0)
    poly = owned_outline(rgb, size, bbox, owner, radius)
    paths = _outline_rails(poly, rear_seed*size, edges, layered, paired) if poly is not None else {}
    if not paired and "A" in paths and "B" not in paths:
        # A corner in shade can disappear from a color-based segmentation.
        # The different fabric and background textures supply another outline.
        textured = texture_outline(rgb, owner)
        if textured is not None:
            recovered = _outline_rails(textured, rear_seed*size, edges, material=True)
            if "B" in recovered and "C" in recovered:
                paths["B"] = recovered["B"]
                paths["C"] = [paths["A"][len(paths["A"])//2], recovered["C"][1]]
    thickness = _corner_thickness(edges, owner, front_seed*size)
    if thickness is not None:
        paths["D"] = thickness
    return paths
