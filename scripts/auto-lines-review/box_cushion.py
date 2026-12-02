"""Partial CC-BE tapes from the selected cushion's perimeter, piping and gusset."""
import cv2
import numpy as np

from cushion_outline import owned_outline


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


def _trace_offsets(reward, steps):
    """Trace the connected ridge with the least lateral movement between samples."""
    penalty = .95 * abs(steps[:, None] - steps)
    best = reward[0]
    parents = []
    for row in reward[1:]:
        scores = best[:, None] - penalty
        parents.append(scores.argmax(axis=0))
        best = row + scores.max(axis=0)
    indices = [best.argmax()]
    for parent in reversed(parents):
        indices.append(parent[indices[-1]])
    return indices[::-1]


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
        indices = _trace_offsets(response - .9*steps/radius, steps)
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
    indices = _trace_offsets(response - .65*abs(offsets-typical), offsets)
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


def _outline_rails(poly, rail, edges):
    pi = np.int32(poly)
    hull = cv2.convexHull(pi)
    area = cv2.contourArea(pi)
    if area < .94 * cv2.contourArea(hull):
        return {}
    perimeter = cv2.arcLength(hull, True)
    for fraction in np.linspace(.009, .065, 30):
        quad = cv2.approxPolyDP(hull, fraction*perimeter, True).reshape(-1, 2)
        if len(quad) <= 4:
            break
    if len(quad) != 4 or cv2.contourArea(quad) < .80 * area:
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
    piping = _front_piping(rim, rear, depth, edges)
    if piping is not None:
        paths["B"] = piping / edges.size
        if "A" in paths:
            mid = len(piping)//2
            paths["C"] = [paths["A"][mid], paths["B"][mid]]
    return paths


def box_face_paths(rgb, instances, rear_seed, front_seed, edges, detections):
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
    radius = max(5, round(.046*min(bbox[1]-bbox[0])))
    cv2.setRNGSeed(0)
    poly = owned_outline(rgb, size, bbox, owner, radius)
    paths = _outline_rails(poly, rear_seed*size, edges) if poly is not None else {}
    thickness = _corner_thickness(edges, owner, front_seed*size)
    if thickness is not None:
        paths["D"] = thickness
    return paths
