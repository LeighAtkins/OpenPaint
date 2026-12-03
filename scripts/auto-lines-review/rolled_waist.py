"""Resolve a rolled front cap where its lower crease meets the upholstered rail."""
import cv2
import numpy as np


def _continuous_edge(signal, penalty):
    """Follow a contrast maximum with at most one pixel of drift per station."""
    height, width = signal.shape
    indices = np.arange(height)
    total = signal[:, 0].copy()
    parents = np.zeros((width, height), dtype=np.int32)
    for column in range(1, width):
        padded = np.pad(total, 1, constant_values=-np.inf)
        choices = np.stack((padded[:-2] - penalty, padded[1:-1], padded[2:] - penalty))
        offsets = choices.argmax(axis=0)
        parents[column] = indices + offsets - 1
        total = signal[:, column] + choices[offsets, indices]
    path = np.empty(width, dtype=np.int32)
    path[-1] = total.argmax()
    for column in range(width-1, 0, -1):
        path[column-1] = parents[column, path[column]]
    return path


def _wall(gray, xs, ys, penalty):
    contrast = (gray[ys[:, None], xs+2] - gray[ys[:, None], xs-2]).T
    candidates = []
    for signed in (contrast, -contrast):
        response = np.sign(signed) * 8 * np.log1p(abs(signed) / 8)
        path = _continuous_edge(response, penalty)
        support = np.quantile(signed[path, np.arange(len(ys))], .25)
        candidates.append((support, xs[path]))
    return max(candidates, key=lambda item: item[0])


def _cap_seeds(polygon, size):
    height = np.ptp(polygon[:, 1])
    mask = np.zeros(size, np.uint8)
    cv2.fillPoly(mask, [np.rint(polygon).astype(np.int32)], 1)
    xs = np.flatnonzero(mask.any(axis=0))
    if height < 45 or len(xs) < 16:
        return None
    lower = size[0] - 1 - mask[::-1, xs].argmax(axis=0)
    foot = np.flatnonzero(lower >= lower.max() - max(2.3, .035*height))
    a, b = foot[[0, -1]]
    if not .10*height < xs[b]-xs[a] < .82*height:
        return None
    return np.array([[xs[a], lower[a]], [xs[b], lower[b]]])


def _crossing(gray, seeds):
    a, b = seeds
    span = b[0]-a[0]
    if span < 20:
        return None
    h, w = gray.shape
    xs = np.arange(round(a[0]-.40*span), round(a[0]+.37*span))
    ys = np.arange(round(a[1]-.55*span), round(a[1]+.42*span))
    if xs[0] < 3 or ys[0] < 3 or xs[-1] >= w-3 or ys[-1] >= h-3:
        return None
    strength, wall = _wall(gray, xs, ys, .8)
    if strength < 5:
        return None
    near = (ys > a[1]-.15*span) & (ys < a[1]+.24*span)
    turns = np.flatnonzero(near & (wall >= wall[near].max()-1))
    turn = turns[len(turns)//2]
    radius = max(3, round(.16*span))
    if turn-radius < 0 or turn+radius >= len(wall):
        return None
    x0, y0 = wall[turn], ys[turn]
    if x0-wall[turn-radius:turn].min() < 1 or x0-wall[turn+1:turn+radius+1].min() < 1:
        return None

    # Read the horizontal crease on the face independently of the exterior
    # silhouette. Use the photographed waist only for its outermost section.
    xs = np.arange(x0+round(.12*span), round(b[0]-.10*span))
    radius = max(4, round(.16*span))
    rows = y0 + np.arange(-radius, radius+1)
    if len(xs) < 10 or xs[-1] >= w or rows[0] < 3 or rows[-1] >= h-3:
        return None
    ys = rows[:, None]
    ridge = (gray[ys-3, xs] + gray[ys+3, xs])*.5 - gray[ys, xs]
    track = _continuous_edge(np.clip(ridge, -12, 25), 1)
    if np.quantile(ridge[track, np.arange(len(xs))], .2) < 1.5:
        return None
    mid = (xs[0]+xs[-1])/2
    observed_y = rows[track]
    coefficients = np.polyfit((xs-mid)/span, observed_y, 2)
    # The first few pixels at the silhouette also contain the background.
    # Read the seam just inside the fabric and intersect its height with
    # the observed upright. Extrapolating the interior quadratic to that
    # point can put an artificial hump across a shallow, nearly level hem.
    lead_x = np.arange(x0+1, xs[0]+1)
    lead_rows = np.arange(y0-4, y0+5)[:, None]
    if not len(lead_x):
        return None
    lead_signal = (gray[lead_rows-2, lead_x]+gray[lead_rows+2, lead_x])*.5-gray[lead_rows, lead_x]
    lead = _continuous_edge(lead_signal.astype(np.float32), 1)
    if np.median(lead_signal[lead, np.arange(len(lead))]) < 3:
        return None
    landing_y = float(np.median(lead_rows[lead, 0]))
    wall_row = int(np.clip(turn + round(landing_y-y0), 0, len(wall)-1))
    x0 = int(wall[wall_row])
    # Extend the directly observed shallow section to the first quarter
    # of the cap. The transition lies inside the sampled photo trough.
    lead_end = int(np.searchsorted(xs, x0+.30*span))
    if lead_end >= len(xs):
        return None
    lead_end_x = xs[lead_end]
    lead_end_y = np.median(observed_y[:lead_end+1])

    def seam_y(x):
        return np.polyval(coefficients, (x-mid)/span)

    if abs(seam_y(x0)-y0) > max(4, .14*span):
        return None
    xs = np.arange(round(b[0]-.30*span), round(b[0]+.26*span))
    ys = np.arange(round(y0-.46*span), round(y0+.27*span))
    if xs[0] < 2 or xs[-1] >= w-2 or ys[0] < 2 or ys[-1] >= h-2:
        return None
    strength, inside = _wall(gray, xs, ys, 1)
    if strength < 4:
        return None
    gap = abs(ys-seam_y(inside))
    join = gap.argmin()
    x1 = inside[join]
    if join in (0, len(ys)-1) or gap[join] > 1.5 or x1-x0 < .50*span:
        return None
    x = np.linspace(x0, x1, max(15, int(x1-x0)+1))
    y = seam_y(x)
    start = x <= lead_end_x
    y[start] = np.interp(x[start], [x0, lead_end_x], [landing_y, lead_end_y])
    after = ~start
    blend = np.maximum(0, 1-(x[after]-lead_end_x)/max(3, .12*span))
    y[after] += blend*(lead_end_y-seam_y(lead_end_x))
    return np.column_stack((x, y))


def _crease_support(gray, path, offset=3):
    x, y = path.T.astype(np.float32)
    above, on, below = [cv2.remap(gray, x[None], y[None]+dy, cv2.INTER_LINEAR)[0]
                        for dy in (-offset, 0, offset)]
    return [float(np.median(part)) for part in np.array_split((above+below)/2-on, 7)]


def _scaled_crossing(rgb, seeds, factor):
    """Resample only the neighbourhood of the face, retaining pixel-centre coordinates."""
    h, w = rgb.shape[:2]
    span = np.ptp(seeds[:, 0])
    lo = np.maximum(0, seeds.min(axis=0)-span)
    hi = np.minimum([w, h], seeds.max(axis=0)+span+1)
    roi = rgb[lo[1]:hi[1], lo[0]:hi[0]]
    size = np.maximum(1, np.rint((hi-lo)*factor).astype(int))
    if max(size) > 512:
        return None
    scale = size/(hi-lo)
    pixels = cv2.resize(roi, tuple(size), interpolation=cv2.INTER_CUBIC if factor >= 1 else cv2.INTER_AREA)
    gray = cv2.GaussianBlur(cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY).astype(np.float32), (0, 0), .7)
    local_seeds = np.rint((seeds-lo+.5)*scale-.5).astype(int)
    path = _crossing(gray, local_seeds)
    if path is None or min(_crease_support(gray, path)) < 3:
        return None
    return (path+.5)/scale-.5+lo


def _confirmed_crossing(rgb, gray, seeds, min_span):
    # Fit independently at two resolutions. A one-pixel kink in the exterior
    # wall can vanish on reduction even though the physical junction remains.
    paths = []
    for target in (40, 48):
        factor = target/min_span
        if not .5 <= factor <= 2.5:
            return None
        path = _scaled_crossing(rgb, seeds, factor)
        if path is not None:
            paths.append((factor, path))
    if not paths:
        return None
    # Native pixels provide a third observation when sampling changes the
    # detected wall turn. Avoid treating nearly identical scales as corroboration.
    native = _crossing(gray, seeds)
    if native is not None:
        paths.append((1.0, native))
    # The fitter samples uniformly in x, from the outside to the inside.
    stations = np.linspace(0, 1, 41)
    samples = []
    for _, path in paths:
        grid = np.linspace(0, 1, len(path))
        samples.append(np.column_stack([np.interp(stations, grid, axis) for axis in path.T]))
    for i, a in enumerate(samples):
        for j, b in enumerate(samples[i+1:], i+1):
            factors = [paths[i][0], paths[j][0]]
            if max(factors)/min(factors) < 1.12:
                continue
            max_gap = float(np.linalg.norm(a-b, axis=1).max())
            if max_gap <= max(1.25, .045*np.ptp(a[:, 0])):
                evidence = dict(resampleFactors=[float(f) for f in factors], maxDisagreementPx=max_gap)
                return paths[i][1], evidence
    return None


def rolled_waist_width(rgb, detections, style, *, multiscale=False):
    """Require paired cap waists, an adjoining rail and a continuous tape crease."""
    if not style or style.get("rolled", 0) <= 0:
        return None
    winner = max(style, key=style.get)
    if winner != "rolled" and not (multiscale and winner == "square" and style["rolled"] >= .8*style[winner]):
        return None
    arms = sorted((np.asarray(p) for c, conf, p in detections if c in (0, 1) and conf >= .55),
                  key=lambda p: p[:, 0].mean())
    if len(arms) != 2:
        return None
    h, w = rgb.shape[:2]
    gray = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32), (0, 0), .7)
    rail = np.zeros((h, w), np.uint8)
    for cls, confidence, polygon in detections:
        if cls == 3 and confidence >= .32:
            cv2.fillPoly(rail, [np.rint(polygon).astype(np.int32)], 1)
    feet = [_cap_seeds(polygon, gray.shape) for polygon in arms]
    if any(s is None or (s[:, 0].mean() > w/2) != bool(i) for i, s in enumerate(feet)):
        return None
    min_span = min(np.ptp(s[:, 0]) for s in feet)
    candidates = []
    for i, seeds in enumerate(feet):
        if i:
            seeds[:, 0] = w-1-seeds[:, 0]
            seeds = seeds[::-1]
        if multiscale:
            confirmed = _confirmed_crossing(rgb[:, ::-1] if i else rgb, gray[:, ::-1] if i else gray,
                                            seeds, min_span)
            if confirmed is None:
                return None
            path, agreement = confirmed
        else:
            path = _crossing(gray[:, ::-1] if i else gray, seeds)
        if path is None:
            return None
        if i:
            path[:, 0] = w-1-path[:, 0]
        x, y = path.T
        span = np.ptp(x)
        if y.min() < 3 or y.max() >= h-3:
            return None
        bands = _crease_support(gray, path)
        under = rail[np.clip(np.rint(y+.15*span).astype(int), 0, h-1), np.rint(x).astype(int)].mean()
        if min(bands) < 3 or under < .70:
            continue
        points = (path / [w, h]).tolist()
        a, b = points[0], points[-1]
        side = "right" if i else "left"
        candidates.append(dict(label="C2", x1=a[0], y1=a[1], x2=b[0], y2=b[1], isCurve=True,
                               curvePoints=points, faceOwner=f"{side} front arm cap",
                               geometrySource=f"Follow the crease across the {side} cap from its outside waist to the inside turn above the front rail.",
                               physicalLandmarks=[dict(feature="outer cap wall turns onto front rail", point=a),
                                                  dict(feature="lower cap crease meets inner wall", point=b)],
                               geometryEvidence=dict(method="rolled-cap-waist", workingSize=[w,h],
                                                     creaseContrast=bands, railFraction=float(under))))
        if multiscale:
            candidates[-1]["geometryEvidence"]["crossScaleAgreement"] = agreement
    # Both creases corroborate the guide when the usual frame fit cannot
    # establish C2. With a missing contact, switching to the far cap can
    # produce a plausible-looking tape on a different fold.
    if len(candidates) != 2:
        return None
    return max(candidates, key=lambda line: abs(line["x2"] - line["x1"]))
