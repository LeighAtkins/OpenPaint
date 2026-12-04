"""Recover individual tapes on a photographed rear panel with missing corners."""

import cv2
import numpy as np


def _axis(points):
    """A supported line through a boundary, robust to folds and mask notches."""
    vx, vy, x, y = cv2.fitLine(
        np.float32(points), cv2.DIST_HUBER, 0, 0.01, 0.01
    ).ravel()
    if abs(vx) < 0.25:
        return None
    slope = vy / vx
    return float(slope), float(y - slope * x)


def _rail(edges, mask, envelope, xmid, span, height, top, hint, interrupted):
    x = np.linspace(xmid - 0.22 * span, xmid + 0.22 * span, 99)
    columns = np.clip(np.rint(x).astype(int), 0, mask.shape[1] - 1)
    visible = mask[:, columns].any(axis=0)
    if not visible[43:56].all() or visible.mean() < 0.76:
        return None
    boundary = envelope[columns]
    line = _axis(np.column_stack((x[visible], boundary[visible])))
    if line is None:
        return None
    m, b = line
    if abs(m) > 0.65:
        return None
    level = m * xmid + b
    # The visible front lip may sit below the mask silhouette when the
    # upholstered top is seen from above. The two edges are different tapes.
    offset, tilt = np.meshgrid(
        np.arange(
            -0.065 * height,
            (0.24 if top else 0.075) * height + 1,
            max(0.9, 0.0035 * height),
        ),
        np.linspace(-0.11, 0.11, 21),
    )
    dy = offset.ravel()
    slope = m + tilt.ravel()
    y = level + dy[:, None] + slope[:, None] * (x - xmid)

    def lum(delta):
        return cv2.remap(
            edges.luma,
            np.broadcast_to(x, y.shape).astype(np.float32),
            (y + delta).astype(np.float32),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

    delta = max(2, 0.018 * height)
    middle = lum(0)
    above = lum(-delta)
    below = lum(delta)
    # Near-constant contrast of the same sign across separated stations
    # distinguishes a seam from unrelated short edges in patterned fabric.
    response = np.stack(
        (
            above - below,
            below - above,
            (above + below) / 2 - middle,
            middle - (above + below) / 2,
        )
    )
    bins = [part[visible[part]] for part in np.array_split(np.arange(len(x)), 6)]
    if min(map(len, bins)) < 4:
        return None
    bands = np.stack(
        [np.median(np.clip(response[:, :, q], 0, 55), axis=2) for q in bins], axis=2
    )
    strength = np.max(
        0.55 * np.quantile(bands, 0.2, axis=2) + 0.45 * np.median(bands, axis=2), axis=0
    )
    limit = 0.06 * height
    expected = level
    hint = hint[1] + m * (xmid - hint[0])
    if abs(hint - level) < (0.25 if top else 0.12) * height:
        expected = hint
    loss = 12 * abs(level + dy - expected) / max(limit, 1) + 8 * np.abs(slope - m)
    best = np.argmax(np.minimum(strength, 20) - loss)
    if strength[best] < 4.2:
        return None
    rail = (slope[best], level + dy[best] - slope[best] * xmid)
    # A broad contrast step brackets an edge. Register to the measured
    # direction and position of a continuous photographic segment nearby.
    direction, intercept = rail
    segments = []
    for p, q in edges.lines * edges.size:
        if q[0] < p[0]:
            p, q = q, p
        length = q[0] - p[0]
        if (
            length < (0.055 if interrupted else 0.095) * span
            or p[0] > xmid + (0.22 if interrupted else 0.13) * span
            or q[0] < xmid - (0.22 if interrupted else 0.13) * span
        ):
            continue
        m = (q[1] - p[1]) / length
        gap = abs((p[1] + m * (xmid - p[0])) - (direction * xmid + intercept))
        if abs(m - direction) > 0.08 or gap > max(3, 0.041 * height):
            continue
        score = min(length / span, 0.62) - 3 * gap / height - abs(m - direction)
        segments.append((score, m, p[1] - m * p[0]))
    if not segments:
        return None
    _, m, b = max(segments)
    return m, b


def rear_slice(lines, edges, detections, existing, rgb):
    size = edges.size
    owners = [p for c, q, p in detections if c == 4 and q >= 0.45]
    explicit_back = bool(owners)
    if not owners:
        # In a confirmed back view the detector sometimes calls the entire
        # frame a base. Require a single wide owner and both rear observations.
        if not {"J1", "L2"} <= lines.keys():
            return {}
        owners = [p for c, q, p in detections if c == 3 and q >= 0.5]
        if len(owners) != 1:
            return {}
    if any(np.any(p < -1) or np.any(p > size + 1) for p in owners):
        return {}
    owners = sorted(owners, key=lambda p: cv2.contourArea(np.float32(p)), reverse=True)
    owners = [
        p
        for p in owners
        if cv2.contourArea(np.float32(p))
        > 0.18 * cv2.contourArea(np.float32(owners[0]))
    ]
    if len(owners) > 2:
        return {}
    if len(owners) == 2:
        a, b = sorted(owners, key=lambda p: np.mean(p[:, 0]))
        gap = b[:, 0].min() - a[:, 0].max()
        if not 0 < gap < 0.18 * size[0]:
            return {}
    mask = np.zeros(edges.luma.shape, np.uint8)
    cv2.fillPoly(mask, [np.int32(p) for p in owners], 1)
    columns = np.flatnonzero(mask.any(axis=0))
    rows = np.flatnonzero(mask.any(axis=1))
    if not len(columns) or not len(rows):
        return {}
    span = np.ptp(columns)
    height = np.ptp(rows)
    if span < 0.48 * size[0] or height < 0.09 * size[1]:
        return {}
    top = mask.argmax(axis=0)
    bottom = size[1] - 1 - mask[::-1].argmax(axis=0)
    center = (columns[0] + columns[-1]) / 2
    raw = lines.get("J1")
    if raw is None:
        return {}
    upper, lower = sorted(
        [
            [raw["x1"] * size[0], raw["y1"] * size[1]],
            [raw["x2"] * size[0], raw["y2"] * size[1]],
        ],
        key=lambda p: p[1],
    )

    def rail(name, envelope, at_top, hint):
        if name in existing:
            a, b = np.array(existing[name]) * size
            m = (a[1] - b[1]) / (a[0] - b[0])
            return m, a[1] - m * a[0]
        return _rail(
            edges, mask, envelope, center, span, height, at_top, hint, len(owners) == 2
        )

    a = rail("L1", top, True, upper)
    b = rail("L2", bottom, False, lower)
    if b is None:
        return {}
    upper_confirmed = a is not None
    if a is None:
        x = np.linspace(center - 0.22 * span, center + 0.22 * span, 51).astype(int)
        a = _axis(np.column_stack((x, top[x])))
        if a is None:
            return {}
    ya = a[0] * center + a[1]
    yb = b[0] * center + b[1]
    # If both width observations lie on other levels of one uninterrupted
    # detection, its outer silhouette alone cannot identify a single panel.
    # Occluded widths cannot provide this check for two fragments.
    if len(owners) == 1 and all(name in lines for name in ("L1", "L2")):

        def offset(name, rail):
            l = lines[name]
            midx = (l["x1"] + l["x2"]) * 0.5 * size[0]
            midy = (l["y1"] + l["y2"]) * 0.5 * size[1]
            return abs(midy - (rail[0] * midx + rail[1]))

        if min(offset("L1", a), offset("L2", b)) > 0.16 * (yb - ya):
            return {}
    if (
        yb - ya < 0.075 * size[1]
        or abs(upper[1] - ya) > 0.18 * height
        or abs(lower[1] - yb) > 0.16 * height
    ):
        return {}

    if len(owners) == 1 and all(name in lines for name in ("L1", "L2")):
        at = lambda name: (lines[name]["y1"] + lines[name]["y2"]) * 0.5 * size[1]
        # A loose top pad and a high separate skirt supply nested width
        # observations inside the supposed height of the whole frame.
        if at("L1") > upper[1] + 0.08 * (yb - ya) and at("L2") < lower[1] - 0.20 * (
            yb - ya
        ):
            return {}
    if _split_skirt(edges, b, center, span, yb - ya):
        return {}

    # Estimate the center independently at each rail to account for perspective.
    # Use the two outer wall directions even when a post splits the mask inside.
    def ends(rail, t0, t1):
        fractions = np.linspace(t0, t1, 35)
        allx = np.arange(size[0])
        ytop = a[0] * allx + a[1]
        ybottom = b[0] * allx + b[1]
        positions = []
        for f in fractions:
            yy = np.rint(ytop + (ybottom - ytop) * f).astype(int)
            inside = (yy >= 0) & (yy < size[1])
            cols = allx[inside][mask[yy[inside], allx[inside]] > 0]
            if len(cols) < 0.28 * span:
                continue
            positions.append([cols[0], cols[-1], f])
        if len(positions) < 25:
            return None
        sides = np.asarray(positions)
        ps = []
        for idx in range(2):
            x = sides[:, idx]
            f = sides[:, 2]
            yy = a[0] * x + a[1] + f * ((b[0] - a[0]) * x + b[1] - a[1])
            axis = _axis(np.column_stack((yy, x)))
            if axis is None:
                return None
            k, c = axis
            if abs(k) > 1.4 or abs(1 - k * rail[0]) < 0.25:
                return None
            x = (c + k * rail[1]) / (1 - k * rail[0])
            ps.append([x, rail[0] * x + rail[1]])
        return np.array(ps)

    high = ends(a, 0.1, 0.46)
    low = ends(b, 0.54, 0.9)
    if high is None or low is None:
        return {}
    pa, pb = high.mean(axis=0), low.mean(axis=0)
    if "L1" in existing:
        pa = np.mean(existing["L1"], axis=0) * size
    if "L2" in existing:
        pb = np.mean(existing["L2"], axis=0) * size
    axis = np.linspace(pa, pb, 101)
    xy = np.rint(axis).astype(int)
    if (
        (xy < 0).any()
        or (xy >= size).any()
        or mask[xy[4:-4, 1], xy[4:-4, 0]].mean() < 0.98
    ):
        return {}
    result = {"J1": np.array([pa, pb]) / size} if upper_confirmed else {}
    if len(owners) == 1:
        for name, ends_xy, envelope, is_top in (
            ("L1", high, top, True),
            ("L2", low, bottom, False),
        ):
            if name in existing or (is_top and not (upper_confirmed and explicit_back)):
                continue
            path = _width(
                edges, mask, envelope, ends_xy, height, is_top, lines.get(name), rgb
            )
            if path is not None:
                result[name] = path
    if "J1" in result:
        # A measured width and its height share the same physical junction.
        # Choose the halfway station across the edge in photograph space.
        for i, label in enumerate(("L1", "L2")):
            path = result.get(label)
            if path is None:
                continue
            x = (path[0, 0] + path[-1, 0]) / 2
            result["J1"][i] = [x, np.interp(x, path[:, 0], path[:, 1])]
    if "J1" in result:
        ends = result["J1"] * size
        tolerance = (0.17 if len(owners) == 2 else 0.095) * span
        if abs(ends[:, 0].mean() - (upper[0] + lower[0]) / 2) > tolerance or not all(
            _crossing(edges, q, height) for q in ends
        ):
            del result["J1"]
    if not explicit_back and "J1" in result and "L1" not in existing:
        # A wide base detection can include the whole back. Identify the actual
        # fabric groove under its rounded top before assigning a width to it.
        # A short obstruction can leave two convincing shoulders on either
        # side of the height endpoint. Check the junction pixels directly.
        ends = result["J1"] * size
        if any(_foreign_patch(rgb, point, height) for point in ends):
            del result["J1"]
            return result
        lip, ambiguous = _inset_lip(edges, mask, high, height, lines.get("L1"), rgb)
        if ambiguous:
            del result["J1"]
        elif lip is not None:
            center_x = (lip[0, 0] + lip[-1, 0]) / 2
            joint = np.array([center_x, np.interp(center_x, lip[:, 0], lip[:, 1])])
            if _foreign_patch(rgb, joint * size, height):
                del result["J1"]
            elif _crossing(edges, joint * size, height) and not any(
                _foreign_patch(rgb, tip * size, height) for tip in (lip[0], lip[-1])
            ):
                result["L1"] = lip
                result["J1"][0] = joint
    return result


def _foreign_patch(rgb, point, height):
    """Detect a small third material interrupting a lip or side-wall junction."""
    dx, dy = np.meshgrid(np.linspace(-0.16, 0.16, 81), np.linspace(-0.16, 0.16, 81))
    radius = np.hypot(dx, dy)
    # The surrounding ring contains the ordinary fabric and background on
    # both sides of the contact. A new contiguous color patch at the contact
    # can be a foreground object even when its edge is high contrast.
    patch = cv2.remap(
        rgb,
        np.float32(point[0] + dx * height),
        np.float32(point[1] + dy * height),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    lab = cv2.cvtColor(patch, cv2.COLOR_RGB2LAB).astype(np.float32)
    lab[:, :, 0] *= 0.45
    center = radius < 0.054
    surround = (radius >= 0.095) & (radius < 0.16)
    distance = cv2.batchDistance(
        lab[center], lab[surround][::2], cv2.CV_32F, normType=cv2.NORM_L2, K=1
    )[0][:, 0]
    different = np.zeros(center.shape, np.uint8)
    different[center] = distance > 6
    _, _, components, _ = cv2.connectedComponentsWithStats(different)
    return components[1:, cv2.CC_STAT_AREA].max(initial=0) > 0.025 * center.sum()


def _inset_lip(edges, mask, corners, height, hint, rgb):
    if hint is None:
        return None, False
    span, rise = corners[1] - corners[0]
    if span < 32:
        return None, False
    guide_x = sorted([hint["x1"] * edges.size[0], hint["x2"] * edges.size[0]])
    if max(abs(guide_x - corners[:, 0])) > 0.06 * span:
        return None, False

    anchors = []
    for i, sign in enumerate((1, -1)):
        wall = _corner(
            edges, mask, corners[i], guide_x[i], span, height, rise / span, sign, True
        )
        if wall is None:
            return None, False
        contact = _contact(rgb, wall, sign, True, height)
        if contact is None or abs(wall[0] - contact[0]) > 0.085 * height:
            return None, False
        anchors.append([contact[0], wall[1]])

    # Measure the local dark crease at native resolution between the two
    # wall contacts. A rounded top can show a stronger edge against the room.
    stations = np.linspace(*anchors, np.clip(round(span / 3), 80, 400))
    offsets = np.arange(round(-0.035 * height), round(0.15 * height) + 1)
    y = np.float32(stations[:, 1, None] + offsets)
    x = np.float32(np.broadcast_to(stations[:, 0, None], y.shape))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)

    def sample(dy):
        return cv2.remap(
            gray,
            x,
            np.float32(y + dy),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

    center = sample(0)
    step = np.clip(0.01 * height, 1.4, 3)
    above, below = sample(-step) - center, sample(step) - center
    crease = np.maximum(
        np.minimum(above, below),
        np.minimum(sample(-1.6 * step), sample(1.6 * step)) - center,
    )
    crease = cv2.GaussianBlur(np.clip(crease, -10, 15), (1, 7), 1.2)
    columns = np.rint(stations[:, 0]).astype(int).clip(0, mask.shape[1] - 1)
    inside = y > mask.argmax(axis=0)[columns, None] + 0.018 * height
    # At rounded corners the owner mask can stop short of the measured wall.
    inside |= (
        np.minimum(stations[:, 0] - anchors[0][0], anchors[1][0] - stations[:, 0])
        < 0.025 * span
    )[:, None]
    relief = cv2.GaussianBlur(np.clip((above + below) / 2, -14, 18), (1, 7), 1.5)
    groove = _groove_profile(y, crease, relief, inside, height)
    if groove is None:
        return None, False
    # A second independently traceable lip makes the physical seam identity
    # ambiguous. A printed stripe can have greater contrast than the piping.
    separate = inside & (abs(y - groove[:, None]) > max(4, 0.02 * height))
    if _groove_profile(y, crease, relief, separate, height) is not None:
        return None, True
    return np.column_stack((stations[:, 0], groove)) / edges.size, False


def _groove_profile(y, crease, relief, inside, height):
    crease = np.where(inside, crease, -32)
    rows = np.arange(len(y))
    peaks = crease.argmax(axis=1)
    strength = crease[rows, peaks]
    observed = y[rows, peaks]
    t = np.linspace(-1, 1, len(rows))
    good = (strength > 3) & (abs(t) < 0.9)
    # A physical lip varies smoothly across the panel. Independent local
    # maxima from a printed motif seldom agree on one curve.
    for _ in range(4):
        if good.mean() < 0.5:
            return None
        coeff = np.polyfit(t[good], observed[good], 2, w=np.minimum(9, strength[good]))
        fitted = np.polyval(coeff, t)
        good = (
            (strength > 3)
            & (abs(observed - fitted) < max(2, 0.014 * height))
            & (abs(t) < 0.94)
        )
    if good.mean() < 0.65:
        return None

    # The faint end of a backlit groove can have different brightness on
    # either side. Its local relief must continue all the way to both walls.
    signal = np.maximum(crease, np.minimum(relief, crease + 3))
    distance = abs(y - fitted[:, None])
    allowed = inside & (distance <= max(2, 0.012 * height))
    if not allowed.any(axis=1).all():
        return None
    nearest = np.where(allowed, signal - 0.65 * distance, -np.inf).argmax(axis=1)
    values = signal[rows, nearest]
    window = max(4, round(0.04 * len(rows)))
    continuity = np.convolve(
        (values > 1).astype(float), np.ones(window) / window, "valid"
    )
    if continuity.min() < 0.4 or np.median(values) < 5:
        return None
    return cv2.GaussianBlur(y[rows, nearest, None], (1, 7), 1.3)[:, 0]


def _corner(edges, mask, corner, guide_x, width, height, rail_slope, side, is_top):
    # A genuine corner is where the same photographed side wall meets the
    # tape. A mask boundary through fabric has no two-sided image contrast.
    up = 1 if is_top else -1
    expected = corner[0]
    spread = 0.105 * width
    x0 = max(2, min(expected - spread, guide_x - 0.035 * width))
    x1 = min(edges.size[0] - 3, max(expected + spread, guide_x + 0.035 * width))
    delta = max(2, 0.021 * height)
    if x0 >= x1:
        return None
    guesses, slopes = np.meshgrid(np.linspace(x0, x1, 91), np.linspace(-1.05, 1.05, 33))
    gx, tilt = guesses.ravel(), slopes.ravel()
    depth = np.linspace(0.025, 0.26, 19) * height
    x = gx[:, None] + tilt[:, None] * depth
    y = corner[1] + rail_slope * (gx[:, None] - expected) + up * depth
    xx = np.broadcast_to(x, y.shape)
    yy = np.broadcast_to(y, x.shape)

    def lum(off):
        return cv2.remap(
            edges.luma,
            np.float32(xx + side * off),
            np.float32(yy),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

    mid = lum(0)
    inside = lum(delta)
    outside = lum(-delta)
    signals = np.stack(
        (
            inside - outside,
            outside - inside,
            (inside + outside) / 2 - mid,
            mid - (inside + outside) / 2,
        )
    )
    bands = np.stack(
        [
            np.median(np.clip(g, 0, 60), axis=2)
            for g in np.array_split(signals, 4, axis=2)
        ],
        axis=2,
    )
    support = np.max(np.quantile(bands, 0.18, axis=2), axis=0)
    # Both short and long portions of the wall must contain the transition.
    support = np.minimum(support, np.max(bands[:, :, 0], axis=0))
    prior = np.minimum(np.abs(gx - expected), np.abs(gx - guide_x))
    score = (
        np.minimum(32, support)
        - 72 * prior / width
        - 6 * np.abs(gx - expected) / width
        - 2 * abs(tilt)
    )
    # The incoming wall must separate this component from its surroundings.
    # A parallel floorboard or fabric pleat is ineligible.
    margin = max(3, 0.062 * height)
    ix = np.rint(xx + side * margin).astype(int).clip(0, edges.size[0] - 1)
    ox = np.rint(xx - side * margin).astype(int).clip(0, edges.size[0] - 1)
    iy = np.rint(yy).astype(int).clip(0, edges.size[1] - 1)
    supported = (mask[iy, ix] > 0) & (mask[iy, ox] == 0)
    mask_agrees = (supported.mean(axis=1) >= 0.60) | (
        (np.abs(gx - expected) < 0.070 * height) & (np.abs(gx - guide_x) < 0.09 * width)
    )
    # An undersegmented back can stop on unbroken fabric. An outward
    # extension needs both a separate width observation and the color step
    # from the wall to the same material sampled farther inside the panel.
    feature = np.median(
        np.stack([lum(f * width) for f in (0.035, 0.055, 0.075)]), axis=0
    )
    interior = np.median(np.stack([lum(f * width) for f in (0.10, 0.12, 0.14)]), axis=0)
    beyond = np.median(np.stack([lum(-f * width) for f in (0.025, 0.04, 0.06)]), axis=0)
    match = np.median(abs(feature - interior), axis=1)
    gap = np.median(abs(beyond - interior), axis=1)
    exterior = (gx - expected) * side < 0
    extended = (
        exterior
        & ((guide_x - expected) * side < -0.055 * width)
        & (abs(gx - guide_x) < 0.055 * width)
        & (gap > 2 * match + 12)
    )
    score += np.clip(gap - 2 * match, -15, 24) * 0.40
    score[(~mask_agrees | (abs(gx - expected) > 0.13 * height)) & ~extended] = -np.inf
    i = np.argmax(score)
    if not np.isfinite(score[i]):
        return None
    if support[i] < 6:
        return None
    pos = np.array([gx[i], corner[1] + rail_slope * (gx[i] - expected)])
    if np.min(np.minimum(pos, edges.size - pos) / edges.size) < 0.009:
        return None
    return pos


def _width(edges, mask, envelope, corners, height, is_top, hint, rgb):
    size = edges.size
    a, b = corners
    span = b[0] - a[0]
    if span <= 0 or hint is None:
        return None
    m = (b[1] - a[1]) / span
    hint_x = sorted([hint["x1"] * size[0], hint["x2"] * size[0]])
    if (
        abs((hint["y1"] + hint["y2"]) * 0.5 * size[1] - corners[:, 1].mean())
        > 0.20 * height
    ):
        hint_x = corners[:, 0]
    fixed = []
    for i, sign in enumerate((1, -1)):
        p = _corner(edges, mask, corners[i], hint_x[i], span, height, m, sign, is_top)
        if p is None:
            return None
        fixed.append(p)
    seed = np.linspace(*fixed, 121)
    x = np.clip(seed[:, 0].round().astype(int), 0, size[0] - 1)
    dist = (seed[:, 1] - envelope[x]) * (1 if is_top else -1)
    if not is_top:
        # The hem can bow gently across the panel. Carry the gradual
        # change in the owning boundary to the measured central station.
        t = np.linspace(-1, 1, len(seed))
        use = abs(t) < 0.76
        for _ in range(2):
            coeff = np.polyfit(t[use], envelope[x[use]], 2)
            fitted = np.polyval(coeff, t)
            use = (abs(t) < 0.76) & (abs(fitted - envelope[x]) < 0.06 * height)
            if use.sum() < 55:
                break
        if use.sum() >= 55:
            correction = fitted - seed[:, 1]
            center_offset = correction[len(seed) // 2]
            if abs(correction - center_offset).max() < 0.15 * height:
                seed[:, 1] += correction - center_offset
                dist = envelope[x] - seed[:, 1]
    # The mask is evaluated between its own side walls when the photo
    # independently extends the fabric beyond them.
    available = (x >= corners[0, 0] + 0.025 * span) & (
        x <= corners[1, 0] - 0.025 * span
    )
    if available.mean() < 0.65:
        return None
    dist = dist[available]
    if (
        np.quantile(dist, 0.07) < -0.065 * height
        or np.quantile(dist, 0.93) > (0.23 if is_top else 0.08) * height
    ):
        return None
    radius = max(2, round(0.033 * height))
    path = edges.follow(seed / size, radius)
    if path is None or min(edges.support(q) for q in np.array_split(path, 12)) < 0.69:
        return None
    # Check a narrow band just inside the seam for a foreground object.
    # A table edge can be parallel to the hem for its final few inches.
    xy = path * size

    def band(depth):
        coords = np.float32(xy + [0, (1 if is_top else -1) * depth * height])
        return cv2.remap(edges.luma, coords[:, None], None, cv2.INTER_LINEAR)[:, 0]

    diff = np.abs(band(0.018) - band(0.11))
    middle = np.median(diff[len(diff) // 4 : 3 * len(diff) // 4])
    if max(np.median(v) for v in np.array_split(diff[2:-2], 13)) > max(
        46, 4 * middle + 10
    ):
        return None
    # At the hem, segment the corner at photo resolution to distinguish
    # upholstery from feet, floorboards, and folds near the provisional end.
    terminals = []
    for index, sign in ((0, 1), (-1, -1)):
        tip = xy[index]
        other = xy[9 if index == 0 else -10]
        m = (other[1] - tip[1]) / (other[0] - tip[0])
        fitted = _contact(rgb, tip, sign, is_top, height)
        if fitted is None:
            return None
        x, y = fitted
        # At the top, the turn onto the side is visible in the wall trace.
        # The segmentation can round it out onto the top-facing silhouette.
        if is_top:
            x = tip[0]
        interior = xy[6:18] if index == 0 else xy[-18:-6]
        line = _axis(interior)
        if line is None:
            return None
        slope = line[0]
        if abs(slope - m) > 0.35:
            slope = m
        predicted = interior.mean(axis=0)[1] + slope * (x - interior.mean(axis=0)[0])
        # Sample the photographed hem approaching the actual side, which can
        # sit above a dark leg or a shadow incorporated into the foreground.
        offsets = np.linspace(-0.060, 0.060, 33)[:, None] * height
        along = np.linspace(0.017, 0.18, 31)[None, :] * height * sign
        xx = np.broadcast_to(x + along, (len(offsets), along.size)).astype(np.float32)
        yy = (predicted + offsets + slope * along).astype(np.float32)
        step = max(1.3, 0.012 * height)

        def sample(dy):
            return cv2.remap(
                edges.luma,
                xx,
                np.float32(yy + dy),
                cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )

        midl = sample(0)
        above = sample(-step)
        below = sample(step)
        contrasts = np.stack(
            (
                above - below,
                below - above,
                above + below - 2 * midl,
                2 * midl - above - below,
            )
        )
        response = np.max(np.quantile(contrasts, 0.26, axis=2), axis=0)
        idx = np.argmax(
            np.minimum(55, response) - 10 * abs(offsets[:, 0]) / (0.06 * height)
        )
        if response[idx] < 3:
            return None
        y = predicted + offsets[idx, 0]
        terminals.append([x, y])
    mid = xy[
        (xy[:, 0] > terminals[0][0] + 0.018 * height)
        & (xy[:, 0] < terminals[1][0] - 0.018 * height)
    ]
    if len(mid) < 5:
        return None
    return np.vstack([terminals[0], mid, terminals[1]]) / size


def _contact(rgb, corner, sign, top, height):
    # The patch always has the panel interior to the right. Use the two
    # photographed boundaries of the connected foreground to find the turn.
    u = np.linspace(-0.18, 0.22, 101) * height
    v = np.linspace(-0.12, 0.22, 81) * height
    inward = 1 if top else -1
    xx, yy = np.meshgrid(corner[0] + sign * u, corner[1] + inward * v)
    im = cv2.remap(
        rgb,
        xx.astype(np.float32),
        yy.astype(np.float32),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    ux, vy = np.meshgrid(u / height, v / height)
    mask = np.where((ux > 0) & (vy > 0), cv2.GC_PR_FGD, cv2.GC_PR_BGD).astype(np.uint8)
    mask[(ux < -0.13) | (vy < -0.075)] = cv2.GC_BGD
    mask[(ux > 0.12) & (vy > 0.07)] = cv2.GC_FGD
    cv2.grabCut(
        im, mask, None, np.zeros((1, 65)), np.zeros((1, 65)), 3, cv2.GC_INIT_WITH_MASK
    )
    region = (mask % 2).astype(np.uint8)
    contours = cv2.findContours(region, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    region.fill(0)
    cv2.drawContours(region, [max(contours, key=cv2.contourArea)], -1, 1, -1)
    xs = region.argmax(axis=1)
    ys = region.argmax(axis=0)
    across = (u > 0.02 * height) & (u < 0.15 * height)
    down = (v > 0.012 * height) & (v < 0.15 * height)
    m1, c1 = np.polyfit(v[down], u[xs[down]], 1)
    m2, c2 = np.polyfit(u[across], v[ys[across]], 1)
    if abs(m1) > 1.5 or abs(m2) > 0.6 or abs(1 - m1 * m2) < 0.4:
        return None
    dx = (c1 + m1 * c2) / (1 - m1 * m2)
    dy = m2 * dx + c2
    if max(abs(dx), abs(dy)) > 0.12 * height:
        return None
    point = corner + [sign * dx, inward * dy]
    if np.any(point < 1) or np.any(point >= np.array(rgb.shape[1::-1]) - 1):
        return None
    return point


def _crossing(edges, point, height):
    x = point[0] + np.linspace(-0.032, 0.032, 11) * height
    y = point[1] + np.linspace(-0.033, 0.033, 17)[:, None] * height + np.zeros_like(x)
    luma = cv2.remap(
        edges.luma,
        np.broadcast_to(x, y.shape).astype(np.float32),
        np.float32(y),
        cv2.INTER_LINEAR,
    )
    return np.median(np.ptp(luma, axis=0)) >= 5


def _split_skirt(edges, bottom, center, width, height):
    # An open slot between skirt panels widens towards the hem. Two
    # separate lower corners do not identify a full-width rear panel.
    xs = center + np.linspace(-0.09, 0.09, 111)[:, None] * width
    t = np.linspace(0.018, 0.17, 33)
    yy = bottom[0] * xs + bottom[1] - t * height
    xx = np.broadcast_to(xs, yy.shape)

    def lum(dx):
        return cv2.remap(
            edges.luma,
            np.float32(xx + dx),
            np.float32(yy),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

    outside = np.minimum(lum(0.018 * width), lum(-0.018 * width))
    slit = np.quantile(outside - lum(0), 0.22, axis=1)
    wide = outside - np.maximum(lum(0.0035 * width), lum(-0.0035 * width))
    return np.any((slit > 30) & (np.median(wide[:, :10], axis=1) > 23))
