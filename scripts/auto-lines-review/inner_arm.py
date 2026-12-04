"""Front-guide depth tapes between the arm/back junction and the front cap."""
import cv2
import numpy as np


def _ends(line, size):
    return np.array([[line["x1"], line["y1"]], [line["x2"], line["y2"]]]) * size


def _arc_between(poly, a, b):
    start, end = [np.argmin(np.linalg.norm(poly - q, axis=1)) for q in (a, b)]
    if start == end:
        return None
    arcs = [poly[(start + step * np.arange(((end - start) * step) % len(poly) + 1)) % len(poly)]
            for step in (1, -1)]
    return min(arcs, key=lambda p: np.linalg.norm(np.diff(p, axis=0), axis=1).sum())


def _stations(path):
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    return np.stack([np.interp(np.linspace(0, distance[-1], 55), distance, axis) for axis in path.T], axis=1)


def _smooth(path, sigma=2):
    padded = np.pad(path, ((6, 6), (0, 0)), mode="edge")
    return cv2.GaussianBlur(padded, (1, 13), 0, sigmaY=sigma)[6:-6]


def _photo_seam(edges, seed, radius, arm_clearance=None):
    # Low-pass the weave first. Score contrast across the seam, with an
    # offset penalty and continuity between neighboring cross-sections.
    seed = _smooth(seed)
    size = edges.size
    normal = np.gradient(seed, axis=0)[:, ::-1] * [-1, 1]
    normal /= np.maximum(1e-6, np.linalg.norm(normal, axis=1)[:, None])
    offsets = np.arange(-radius, radius + 1)
    probes = seed[:, None] + normal[:, None] * offsets[None, :, None]
    blur = max(1.0, radius * 0.25)
    gray = cv2.GaussianBlur(edges.luma, (0, 0), blur)
    def intensities(offset):
        x, y = np.clip(np.rint(probes + offset * normal[:, None]), 0, size-1).astype(int).T
        return gray[y, x].T
    a, center, b = [intensities(j * blur * 2) for j in (-1,0,1)]
    signal = np.maximum(abs(b-a), (a+b)/2-center)
    cost = 0.15 * abs(offsets) - np.minimum(signal, 42) * 0.32
    if arm_clearance is not None:
        distance, margin = arm_clearance
        px, py = np.clip(np.rint(probes), 0, size-1).astype(int).T
        # The inner top edge separates two upholstered faces. A strong
        # contrast against the room can otherwise win for the entire rail.
        interior = distance[py, px].T
        clearance = margin * np.sin(np.linspace(0, np.pi, len(seed)))[:, None]
        cost += 15 * np.maximum(0, clearance - interior)
    penalty = (offsets[:, None] - offsets[None, :]) ** 2 * 0.7
    anchor = abs(offsets) * 2.0
    prev = cost[0] + anchor
    parents = []
    for row in cost[1:]:
        total = prev[:, None] + penalty
        parents.append(total.argmin(axis=0))
        prev = total.min(axis=0) + row
    idx=[(prev + anchor).argmin()]
    for parent in reversed(parents):
        idx.append(parent[idx[-1]])
    idx=idx[::-1]
    path = _smooth(probes[np.arange(len(seed)), idx], 1.35)
    strengths = signal[np.arange(len(seed)), idx]
    if min(np.mean(s > 4) for s in np.array_split(strengths, 4)) < 0.40:
        return None
    return path


def _square_inner_welt(luma, rail, deck):
    """Return a sewn welt, an empty unresolved path, or None for an unverified welt style."""
    back, front = np.asarray(rail)[[0, -1]]
    span = np.linalg.norm(back - front)
    if span < 48 or abs(back[0] - front[0]) < 0.53 * span:
        return None
    sign = np.sign(back[0] - front[0])
    slope = (back[1] - front[1]) / (back[0] - front[0])
    foot = min(deck, key=lambda pt: np.linalg.norm(pt - back))
    height = foot[1] - back[1]
    if height < 0.23 * span:
        return None

    def sample(x, y):
        x, y = np.broadcast_arrays(x, y)
        return cv2.remap(luma, np.ascontiguousarray(x, np.float32),
                         np.ascontiguousarray(y, np.float32), cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REPLICATE)

    # The junction at the back is supported by the dark groove below it. Fit
    # upper/lower pairs to survive an interruption between the two visible ends.
    ys = np.arange(round(back[1] + 0.17 * height), round(foot[1] - 0.15 * height))
    if len(ys) < 12:
        return None
    center_x = back[0] + (ys - back[1]) * (foot[0] - back[0]) / height
    radius = max(5, round(0.12 * span))
    xx = center_x[:, None] + np.arange(-radius, radius + 1)
    gap = max(2, 0.024 * span)
    dark = np.minimum(sample(xx - gap, ys[:, None]), sample(xx + gap, ys[:, None])) - sample(xx, ys[:, None])
    selected = np.argmax(dark - 0.12 * abs(xx - center_x[:, None]), axis=1)
    wall = xx[np.arange(len(ys)), selected]
    flank = len(ys) // 3
    ends = np.arange(0, flank, max(1, flank // 10))
    left, right = np.meshgrid(ends, len(ys) - 1 - ends)
    slopes = (wall[right] - wall[left]) / (ys[right] - ys[left])
    origins = wall[left] - slopes * ys[left]
    errors = abs(wall[:, None] - (ys[:, None] * slopes.ravel() + origins.ravel()))
    inliers = errors < max(2, 0.021 * span)
    good = inliers[:, np.argmax(inliers.sum(axis=0))]
    if good.mean() <= 0.5 or min(good[:flank].mean(), good[-flank:].mean()) < 0.45:
        return None
    if np.median(dark[np.arange(len(ys)), selected][good]) < 10:
        return None
    wall_fit = np.polyfit(ys[good], wall[good], 1)

    # Track a narrow strand with a darker flank on either side. A silhouette
    # or a broad fabric-to-fabric step alone cannot identify the inner welt.
    steps = np.arange(int((back[0] - front[0]) * sign + 0.16 * span) + 1)
    x = front[0] + sign * steps
    seed_y = front[1] + (x - front[0]) * slope
    radius = max(7, round(0.24 * span))
    offsets = np.arange(-radius, radius + 1)
    yy = seed_y[:, None] + offsets
    nx, ny = np.array([-slope, 1]) / np.hypot(slope, 1)
    center = sample(x[:, None], yy)

    def prominence(distance):
        left = sample(x[:, None] + nx * distance, yy + ny * distance)
        right = sample(x[:, None] - nx * distance, yy - ny * distance)
        return center - np.maximum(left, right)

    bright = np.maximum(prominence(max(1.4, 0.012 * span)), prominence(max(2.25, 0.019 * span)))
    bright = cv2.GaussianBlur(bright, (1, 0), max(0.9, 0.007 * span))
    crossing = np.flatnonzero((x - np.polyval(wall_fit, seed_y)) * sign > 0)
    if not len(crossing) or crossing[0] < 0.55 * len(steps):
        return None
    cost = -np.clip(bright, -4, 30) + 0.09 * abs(offsets)
    state = np.where(abs(offsets) <= 1, cost[0] + 4 * abs(offsets), np.inf)
    parents = []
    for row in cost[1:crossing[0] + 1]:
        moves = np.stack([np.r_[np.inf, state[:-1]] + 1.6, state, np.r_[state[1:], np.inf] + 1.6])
        parents.append(moves.argmin(axis=0) - 1)
        state = row + moves.min(axis=0)
    trace = [state.argmin()]
    for move in reversed(parents):
        trace.append(trace[-1] + move[trace[-1]])
    indices = np.array(trace[::-1])
    rows = np.arange(len(indices))
    ridge = np.c_[x[rows], yy[rows, indices]]
    strength = bright[rows, indices]
    sectors = [np.median(group) for group in np.array_split(strength, 8)]
    if np.median(strength) < 9 or sum(value > 6 for value in sectors) < 5:
        return None

    # A detected welt with a missing stretch or contact cannot support B2.
    unresolved = np.empty((0, 2))
    window = max(5, round(0.045 * span))
    support = np.convolve((strength > 3).astype(float), np.ones(window) / window, 'valid')
    if min(sectors) < 5 or support.min() < 0.24:
        return unresolved
    if abs(ridge[-1, 0] - np.polyval(wall_fit, ridge[-1, 1])) > max(2, 0.023 * span):
        return unresolved

    # Verify the same bright piping going down the front cap. Template and
    # mask agreement at the shared contact alone can survive an occlusion.
    down = np.arange(1, max(7, round(0.072 * span)))
    gradients, starts = np.meshgrid(np.linspace(-0.42, 0.42, 7), np.linspace(-0.016 * span, 0.016 * span, 9))
    xx = front[0] + starts.ravel() + down[:, None] * gradients.ravel()
    yy = front[1] + down[:, None]
    gap = max(1.8, 0.017 * span)
    cord = sample(xx, yy) - np.maximum(sample(xx - gap, yy), sample(xx + gap, yy))
    near, far = np.array_split(cord, 2)
    if np.max(np.minimum(np.median(near, axis=0), np.median(far, axis=0))) < 5:
        return unresolved
    solid = np.flatnonzero(strength >= 5)
    if not len(solid) or len(strength) - 1 - solid[-1] > max(3, 0.027 * span):
        return unresolved
    ridge = ridge[:solid[-1] + 1].copy()
    ridge[0] = front
    return cv2.approxPolyDP(np.float32(ridge[::-1]), 0.65, False).reshape(-1, 2)


def inner_arm_paths(edges, detections, raw, kept, guide):
    seat, front, cap = kept.get("A2"), raw.get("A4"), kept.get("C2")
    if not seat or not front or not cap:
        return {}
    size = edges.size
    cap_center = _ends(cap, size).mean(axis=0)
    def near(line):
        ends = _ends(line, size)
        return min(ends, key=lambda q: abs(q[0] - cap_center[0]))
    rear, toe = near(seat), near(front)
    side = int(cap_center[0] > _ends(seat, size)[:, 0].mean())
    owners = [np.float32(poly) for cls, conf, poly in detections if cls == side and conf >= 0.45 and len(poly) >= 3]
    if not owners:
        return {}
    owner = max(owners, key=lambda poly: cv2.pointPolygonTest(poly, tuple(cap_center), True))
    mask = np.zeros(tuple(size[::-1]), np.uint8)
    cv2.fillPoly(mask, [np.rint(owner).astype(np.int32)], 1)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return {}
    contour = max(contours,
                  key=cv2.contourArea)[:, 0].astype(float)
    scale = np.linalg.norm(toe - rear)
    if scale < 0.035 * min(size):
        return {}
    radius = max(3, round(0.045 * scale))
    out = {}

    def add(label, path, source):
        points = cv2.approxPolyDP(np.float32(path), max(0.8, 0.006 * scale), False)[:, 0] / size
        a, b = points[[0, -1]]
        out[label] = dict(label=label, x1=float(a[0]), y1=float(a[1]), x2=float(b[0]), y2=float(b[1]),
                          isCurve=len(points)>2, geometrySource=source)
        if len(points)>2:
            out[label]["curvePoints"] = points.tolist()

    # The lower edge belongs to both the deck and the inner wall. Require a
    # continuous part boundary near both landmarks and corroborate it in RGB.
    # A seat cushion touching both ends can mimic this junction. Its top
    # piping is a different tape path, even when it overlaps the arm mask.
    inward = (1 if side == 0 else -1) * max(3, 0.15 * scale)
    def deck_votes(poly):
        stations = np.linspace(rear, toe, 11)[1:-1] + [inward, 0]
        return np.mean([cv2.pointPolygonTest(np.float32(poly), tuple(q), False) >= 0 for q in stations])
    cushion_at_crease = any(cls == 2 and conf >= 0.55 and deck_votes(p) >= 0.70
                            for cls, conf, p in detections)
    frame_at_crease = any(cls == 3 and conf >= 0.45 and deck_votes(p) >= 0.70
                          for cls, conf, p in detections)
    arc = _arc_between(contour, rear, toe)
    if not (cushion_at_crease and not frame_at_crease) and arc is not None and max(np.linalg.norm(arc[[0,-1]] - [rear, toe], axis=1)) < 0.18 * scale:
        path = _stations(arc)
        route = edges.follow(path / size, radius)
        if route is not None and min(edges.support(p) for p in np.array_split(route, 5)) >= 0.60:
            path = route * size
            if np.linalg.norm(path[0] - rear) <= 0.13 * scale:
                # A straight crease can be more accurate than the pixel steps
                # of the part mask. Keep genuine curvature when the two differ.
                chord = np.linspace(rear, path[-1], len(path))
                if np.max(np.linalg.norm(chord-path, axis=1)) < 0.10 * scale:
                    seam = _photo_seam(edges, chord, radius)
                    if seam is not None:
                        seam[-1] = path[-1]
                        path = seam
                path[0] = rear
                add("B1", path, "shared deck and inner-arm crease to the front cap")

    rolled = guide == "rolled-front"
    crown = kept.get("C3") if rolled else (kept.get("C1") or raw.get("C1"))
    if not crown:
        return out
    top_y = contour[:, 1].min()
    top_band = contour[contour[:, 1] <= top_y + max(1, 0.023 * scale)]
    # The rear of the crown is its highest contact with the back.
    crest = np.median(top_band, axis=0)
    ends = _ends(crown, size)
    if rolled:
        tip = min(ends, key=lambda q: q[1])
        start = crest
        # The longitudinal tape on a cylinder lies above the side wall.
        # Confirm the upper profile and the cap crest before tracing it.
        band = contour[abs(contour[:, 1] - tip[1]) <= max(2, 0.025 * scale)]
        if not len(band):
            return out
        nose = band[np.argmax(band[:, 0]) if side else np.argmin(band[:, 0])]
    else:
        if kept.get("A1"):
            start = near(kept["A1"])
        else:
            if not raw.get("B2"):
                return out
            back_tip = min(_ends(raw["B2"], size), key=lambda q: np.linalg.norm(q-crest))
            if np.linalg.norm(back_tip - crest) > 0.14 * scale:
                return out
            start = back_tip
        tip = ends[np.argmin(ends[:, 0]) if side else np.argmax(ends[:, 0])]
        nose = ends[1 if np.array_equal(tip, ends[0]) else 0]
        if not kept.get("C1"):
            # An almost edge-on top cannot establish a separate inside rail
            # from the room outline unless the transverse piping is verified.
            if abs(start[1] - tip[1]) < 0.20 * np.linalg.norm(start - tip):
                return out
            cap_top = min(_ends(cap, size), key=lambda q:q[1])
            if (np.linalg.norm(cap_top - nose) > 0.15 * scale
                    or edges.support(np.linspace(nose, tip, 24) / size) < 0.66):
                return out
    outer = _arc_between(contour, crest, nose)
    if outer is None:
        return out
    profile = _stations(outer)
    profile_support = [edges.support(p / size) for p in np.array_split(profile, 4)]
    if rolled and min(profile_support) < 0.55:
        return out
    t = np.linspace(0, 1, len(profile))[:, None]
    seed = profile + (1-t) * (start-profile[0]) + t * (tip-profile[-1])
    if any(cv2.pointPolygonTest(owner, tuple(q), True) < -radius for q in seed[2:-2]):
        return out
    if rolled:
        add("B2", seed, "roll crown between the photographed upper profile and cap crest")
    else:
        distance = cv2.distanceTransform(mask, cv2.DIST_L2, 3)
        margin = max(2.5, 0.032 * scale)
        path = None
        if raw.get("B2"):
            # On a straight rail the original endpoints can describe the
            # right seam even when its external silhouette is partially lost.
            old = _ends(raw["B2"], size)
            if np.linalg.norm(old[0]-start) > np.linalg.norm(old[1]-start):
                old = old[::-1]
            chord = np.linspace(start, tip, 55)
            if max(np.linalg.norm(old - [start, tip], axis=1)) < 0.13 * scale:
                path = _photo_seam(edges, chord, radius, (distance, margin))
        if path is None:
            path = _photo_seam(edges, seed, max(3, round(0.09 * scale)), (distance, margin))
        if path is not None:
            path[0], path[-1] = start, tip
            x, y = np.clip(np.rint(path), 0, size-1).astype(int).T
            interior = distance[y, x]
            if (np.min(interior[len(path)//4:-len(path)//4]) >= 0.65 * margin
                    and all(cv2.pointPolygonTest(owner, tuple(q), True) >= -radius for q in path)):
                add("B2", path, "upper inner-arm edge between the back and front cap piping")
    return out


def refine_named_square_b2(rgb, line, seat, detections):
    """Refine only the final named tape, after the intermediate shoulder checks."""
    size = np.array(rgb.shape[1::-1])
    tips = _ends(line, size)
    deck = _ends(seat, size)
    luma = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (3, 3), 0).astype(np.float32)
    welt = _square_inner_welt(luma, tips, deck)
    if welt is None:
        return line
    if not len(welt):
        return None

    # The terminal strand must remain on the owning arm. A continuation along
    # the backrest is a different seam even when its brightness also matches.
    cap_tip = tips[-1]
    side = int(cap_tip[0] > deck[:, 0].mean())
    owners = [np.float32(poly) for cls, confidence, poly in detections
              if cls == side and confidence >= 0.45 and len(poly) >= 3]
    if not owners:
        return None
    owner = max(owners, key=lambda poly: cv2.pointPolygonTest(poly, tuple(cap_tip), True))
    allowance = max(2, 0.035 * np.linalg.norm(tips[-1] - tips[0]))
    if any(cv2.pointPolygonTest(owner, tuple(pt), True) < -allowance for pt in _stations(welt)):
        return None
    coord = welt / size
    first, last = coord[[0, -1]]
    return dict(line, isCurve=True, x1=first[0], y1=first[1], x2=last[0], y2=last[1],
                curvePoints=coord.tolist(),
                geometrySource="Bright welt on the inside arm, between the cap and the photographed arm/backrest junction.")
