"""Register the front piping of a boxed seat in a mixed group of loose cushions."""

import cv2
import numpy as np
from box_depth_station import SOURCE as BOX_DEPTH_SOURCE, describe_box_depth


from box_opposite_edge import box_opposite_edges
from box_center_depth import cropped_front_depth
from box_gusset import box_partial_thickness
from box_seed_thickness import boxed_seed_thickness
from l_chaise import _convex_contact


def registered_box_owner(rgb, box, detections):
    """Return the photographed outline in pixels and the original box IoU."""
    area = np.prod(box[1] - box[0])
    matches = []
    for cls, confidence, poly in detections:
        if cls != 2 or confidence < .5 or len(poly) < 3:
            continue
        extent = np.stack([poly.min(0), poly.max(0)])
        overlap = np.prod(np.maximum(0, np.minimum(box[1], extent[1]) - np.maximum(box[0], extent[0])))
        iou = overlap / max(1, area + np.prod(extent[1]-extent[0]) - overlap)
        if iou > .72 or (iou > .36 and overlap > .90*area):
            matches.append((iou+.05*confidence, iou, poly))
    if not matches:
        return None
    _, iou, poly = max(matches, key=lambda item: item[0])
    radius = max(8, round(.05*min(box[1]-box[0])))
    low = np.maximum(0, np.floor(box[0]-radius-5).astype(int))
    high = np.minimum(rgb.shape[1::-1], np.ceil(box[1]+radius+5).astype(int))
    crop = rgb[low[1]:high[1], low[0]:high[0]]
    if min(crop.shape[:2]) < 25:
        return None
    mask = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(poly-low)], 1)
    if iou < .72:
        # Adjacent seats are often detected as one object. Each independently
        # predicted seat box supplies a seed, subsequently adjusted to the photo.
        instance = np.zeros_like(mask)
        cv2.rectangle(instance, tuple(np.int32(box[0]-low)), tuple(np.int32(box[1]-low)), 1, -1)
        mask &= instance
    inside = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    outside = cv2.distanceTransform(1-mask, cv2.DIST_L2, 5)
    labels = np.where(inside>radius, cv2.GC_FGD, np.where(mask, cv2.GC_PR_FGD,
                      np.where(outside<radius, cv2.GC_PR_BGD, cv2.GC_BGD))).astype(np.uint8)
    if not np.any(labels == cv2.GC_FGD) or not np.any(labels == cv2.GC_BGD):
        return None
    cv2.setRNGSeed(0)
    cv2.grabCut(crop, labels, None, None, None, 3, cv2.GC_INIT_WITH_MASK)
    contours = cv2.findContours(labels%2, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    if not contours:
        return None
    return max(contours, key=cv2.contourArea)[:, 0] + low, iou


def _sample(image, points, interpolation=cv2.INTER_LINEAR):
    points = np.float32(points)
    return cv2.remap(image, points[:, :, 0], points[:, :, 1], interpolation,
                     borderMode=cv2.BORDER_REPLICATE)


def _trace(score):
    # A piping ridge changes its image offset gradually across consecutive
    # stations. The limited slope also prevents jumps to parallel stitching.
    best = score[0]
    parents = []
    columns = np.arange(score.shape[1])
    for row in score[1:]:
        padded = np.pad(best, 3, constant_values=-1000)
        trials = np.stack([padded[i:i+len(row)]-.57*abs(i-3) for i in range(7)])
        indices = np.argmax(trials, axis=0)
        best = row + trials[indices, columns]
        parents.append(indices-3)
    path = [best.argmax()]
    for parent in reversed(parents):
        path.append(np.clip(path[-1]+parent[path[-1]], 0, len(columns)-1))
    return np.array(path[::-1])


def _seed_profile(gray, mask, front, rear):
    start, end = front
    width = np.linalg.norm(end-start)
    if width < 65:
        return None
    direction = (end-start)/width
    normal = direction[[1, 0]]*[-1, 1]
    if (front.mean(0)-rear.mean(0)) @ normal < 0:
        normal = -normal
    if normal[1] < .70:
        return None
    step = max(1.5, width/250)
    stations = np.arange(-.32*width, 1.40*width, step)
    offsets = np.arange(-.19*width, .19*width, .7*step)
    centers = start + stations[:, None]*direction
    grid = centers[:, None, :] + offsets[None, :, None]*normal
    luma = cv2.GaussianBlur(gray, (0, 0), max(.75, .002*width))
    gap = np.clip(.005*width, 1.5, 4.5)
    valid = ((_sample(mask, grid-2.4*gap*normal, cv2.INTER_NEAREST)>0)
             & (_sample(mask, grid+2.4*gap*normal, cv2.INTER_NEAREST)>0))
    center = _sample(luma, grid)
    rows = np.arange(len(grid))
    middle = (stations > .17*width) & (stations < .8*width)
    best = None
    for polarity in (1, -1):
        for spacing in (gap, 2*gap):
            above = _sample(luma, grid-spacing*normal)
            below = _sample(luma, grid+spacing*normal)
            ridge = np.minimum(polarity*(above-center), polarity*(below-center))
            step_edge = _sample(luma, grid-1.8*spacing*normal) - _sample(luma, grid+1.8*spacing*normal)
            signal = cv2.GaussianBlur(ridge+.17*abs(step_edge), (1, 5), 1.1)
            indices = _trace(np.where(valid, np.clip(signal, -6, 15), -15) - .9*abs(offsets)/(.19*width))
            values = signal[rows, indices]
            strength = np.quantile(values[middle], .3) + .25*np.median(values[middle])
            if best is None or strength > best[0]:
                best = strength, polarity, offsets[indices], values, valid[rows, indices]
    _, polarity, recovered, values, visible = best
    # A wide band finds the approximate profile. Its coherent central part
    # determines a narrow band for resolving the physical front stitch.
    fraction = stations / width
    core = (fraction>.14) & (fraction<.83) & visible
    keep = core & (values>1.5)
    if core.sum() < 25 or keep.sum() < .6*core.sum():
        return None
    for _ in range(4):
        if keep.sum() < 10:
            return None
        predicted = np.polyval(np.polyfit(fraction[keep], recovered[keep], 2), fraction)
        keep = core & (abs(recovered-predicted)<.012*width) & (values>1)
    if keep.sum() < .72*core.sum():
        return None
    return centers+predicted[:, None]*normal, stations, normal, width, polarity, gap, luma


def _front_profile(gray, poly, front, rear):
    mask = np.zeros(gray.shape, np.uint8)
    cv2.fillPoly(mask, [poly], 1)
    profile = _seed_profile(gray, mask, front, rear)
    if profile is None:
        return None
    base, stations, normal, width, polarity, gap, luma = profile
    middle = np.argmin(abs(stations/width-.5))
    inside = np.array([cv2.pointPolygonTest(poly, tuple(p), True) for p in base])
    left = np.flatnonzero(inside[:middle]<0)
    right = np.flatnonzero(inside[middle:]<0)
    if inside[middle]<0 or not len(left) or not len(right):
        return None
    first, last = left[-1]+1, middle+right[0]-1
    span = stations[last]-stations[first]
    if not .77*width < span < 1.4*width or first<2 or last>len(stations)-3:
        return None
    radius = np.ceil(.055*width)
    offsets = np.arange(-radius, radius+1, max(.8, .55*np.median(np.diff(stations))))
    grid = base[:, None, :]+offsets[None, :, None]*normal
    valid = ((_sample(mask, grid-1.65*gap*normal, cv2.INTER_NEAREST)>0)
             & (_sample(mask, grid+1.65*gap*normal, cv2.INTER_NEAREST)>0))
    center = _sample(luma, grid)
    up, down = [_sample(luma, grid+s*gap*normal) for s in (-1, 1)]
    far_up, far_down = [_sample(luma, grid+s*gap*normal) for s in (-2, 2)]
    ridge = np.minimum(polarity*(up-center), polarity*(down-center))
    wide = np.minimum(polarity*(far_up-center), polarity*(far_down-center))
    signal = cv2.GaussianBlur(np.maximum(ridge, .72*wide)+.15*abs(far_up-far_down), (1, 5), 1.1)
    fraction = (stations-stations[first])/span
    near = np.maximum(0, .12-np.minimum(fraction, 1-fraction))
    band = (.012+np.minimum(.04, .33*near))*width
    allowed = valid & (abs(offsets)<band[:, None])
    ids = _trace(np.where(allowed, np.clip(signal, -6, 17), -25)-.13*abs(offsets))
    rows = np.arange(len(stations))
    path = grid[rows, ids]
    values = signal[rows, ids]
    return dict(path=path, strength=values, valid=valid[rows, ids], stations=stations,
                first=first, last=last, width=width, normal=normal, polarity=polarity)


def _front_rail(gray, profile):
    path, values, visible = profile["path"], profile["strength"], profile["valid"]
    stations, normal = profile["stations"], profile["normal"]
    first, last, width = profile["first"], profile["last"], profile["width"]
    center_votes = values[first+int(.14*(last-first)):last-int(.14*(last-first))]
    if min(np.median(section) for section in np.array_split(center_votes, 10)) < 1.7:
        return None
    votes = visible & (values > max(.9, .10*np.median(center_votes)))
    ends = []
    for sign, wall in ((-1, first), (1, last)):
        gap_count = 0
        end = (first+last)//2
        for i in range(end, 0 if sign < 0 else len(stations)-1, sign):
            if votes[i]:
                end, gap_count = i, 0
            else:
                gap_count += 1
            if gap_count >= max(4, round(.024*(last-first))):
                break
        reach = abs(stations[end]-stations[wall])/width
        if reach > .13:
            return None
        if reach > .045:
            near = end-sign*max(4, round(.045*(last-first)))
            inner = end-sign*max(8, round(.10*(last-first)))
            turn = -(path[end]-path[near]) @ normal / max(1, np.linalg.norm(path[end]-path[near]))
            slope = -(path[near]-path[inner]) @ normal / max(1, np.linalg.norm(path[near]-path[inner]))
            if turn < .12 or turn-slope < .16:
                return None
        if np.min(np.minimum(path[end], np.array(gray.shape[::-1])-1-path[end])) < max(3, .009*width):
            return None
        ends.append(end)
    start, stop = ends
    if stop-start < .78*(last-first) or any(
        votes[i:i+9].mean()<.25 for i in range(start, max(start+1, stop-8), 2)
    ):
        return None
    return path[start:stop+1]
def _rounded_corner(gray, arc, rear, poly, polarity):
    """Join the observed pipe to a separately supported side edge at the turn."""
    width = np.linalg.norm(arc[-1]-arc[0])
    distances = np.linalg.norm(arc-arc[0], axis=1)
    first = np.argmin(abs(distances-.11*width))
    near = np.argmin(abs(distances-.045*width))
    front = arc[first]-arc[near]
    if np.linalg.norm(front)<1:
        return None
    front /= np.linalg.norm(front)
    back = rear[np.argmin(np.linalg.norm(rear-arc[0], axis=1))]-arc[0]
    angle = np.arctan2(back[1], back[0])
    normal = np.array([-front[1], front[0]])
    along = np.arange(-.068*width, .028*width+1, 2.25)
    across = np.arange(-.052*width, .052*width+1, 2.25)
    origins = (arc[0]+along[:, None, None]*front+across[None, :, None]*normal).reshape(-1, 2)
    smooth = cv2.GaussianBlur(gray, (0, 0), max(.65, .0019*width))
    gap = np.clip(.004*width, 1.5, 3.5)
    phase = np.linspace(0, 1, 10)[:, None]
    best = None
    for rotation in (-.36, -.18, 0, .18, .36):
        side = np.array([np.cos(angle+rotation), np.sin(angle+rotation)])
        if abs(side@front)>.86:
            continue
        for radius in width*np.array([.012, .028, .05, .082]):
            approach = np.linspace(.112*width, radius, 13)[:, None]*front
            turn = radius*((1-phase)**2*front + phase**2*side)
            leave = np.linspace(radius, .105*width, 13)[:, None]*side
            curve = np.concatenate([approach[:-1], turn, leave[1:]])
            tangent = np.gradient(curve, axis=0)
            tangent /= np.maximum(1e-6, np.linalg.norm(tangent, axis=1, keepdims=True))
            transverse = np.column_stack([-tangent[:, 1], tangent[:, 0]])
            probes = origins[:, None, :]+curve
            center = _sample(smooth, probes)
            up, down = [_sample(smooth, probes+s*gap*transverse) for s in (1, -1)]
            up2, down2 = [_sample(smooth, probes+s*gap*transverse) for s in (2, -2)]
            narrow = np.maximum(np.minimum(up-center, down-center), np.minimum(center-up, center-down))
            wide = np.maximum(np.minimum(up2-center, down2-center), np.minimum(center-up2, center-down2))
            signal = np.clip(np.maximum(narrow, .8*wide)+.32*abs(up-down), -8, 30)
            bands = np.stack([np.median(part, axis=1) for part in np.array_split(signal, 7, axis=1)], axis=1)
            # A brighter parallel stitch on the underside cannot replace the
            # already registered central front piping as it approaches the turn.
            diffs = probes[:, :7, None, :] - arc[None, None, distances<.28*width, :]
            deviations = np.sqrt(np.min(np.sum(diffs*diffs, axis=-1), axis=-1))
            scores = (np.minimum(np.median(bands, axis=1), 20)+.9*np.minimum(bands.min(1), 15)
                      +.55*np.minimum(np.median(bands[:, 2:5], axis=1), 20)
                      -1.4*deviations.mean(1)-.20*np.linalg.norm(origins-arc[0], axis=1))
            index = scores.argmax()
            if best is None or scores[index] > best[0]:
                best = scores[index], probes[index], bands[index], np.median(deviations[index])
    if best is None:
        return None
    _, route, support, deviation = best
    if support.min()<4.5 or deviation>.012*width:
        return None
    # Register the bead itself. On an oblique seat the projected width keeps
    # advancing around the roll after its apex. End where the stitch retreats
    # by a bead width up the visible side or the photographic ridge runs out.
    tangent = np.gradient(route, axis=0)
    tangent /= np.maximum(1e-6, np.linalg.norm(tangent, axis=1, keepdims=True))
    transverse = np.column_stack([-tangent[:, 1], tangent[:, 0]])[:, None, :]
    shifts = np.arange(-max(3, round(.012*width)), max(3, round(.012*width))+1)
    grid = route[:, None, :]+shifts[None, :, None]*transverse
    gap = np.clip(.005*width, 1.5, 4)
    luma = cv2.GaussianBlur(gray, (0, 0), max(.7, .0018*width))
    center = _sample(luma, grid)
    up, down = [_sample(luma, grid+s*gap*transverse) for s in (1, -1)]
    up2, down2 = [_sample(luma, grid+s*gap*transverse*2) for s in (1, -1)]
    ridge = np.maximum(np.minimum(polarity*(up-center), polarity*(down-center)),
                       .80*np.minimum(polarity*(up2-center), polarity*(down2-center)))
    vote = np.clip(ridge+.17*abs(up2-down2), -8, 22)
    indices = _trace(vote-.39*abs(shifts))
    traced = grid[np.arange(len(grid)), indices]
    strength = vote[np.arange(len(grid)), indices]
    end = 16
    if strength[end] >= 4.5:
        route = traced
        for i in range(end+1, 22):
            if strength[i]<4.5 or abs(route[i, 1]-route[16, 1])>2.3*gap:
                break
            end = i
    tip = route[end]
    if (np.linalg.norm(tip-arc[0]) > .05*width
            or np.min(np.minimum(tip, np.array(gray.shape[::-1])-1-tip)) < max(3, .009*width)):
        return None
    distance_to_wall = abs(cv2.pointPolygonTest(poly, tuple(tip), True))
    if distance_to_wall > .18*width or not _convex_contact(poly, tip, width):
        return None
    return route[:end+1], int(np.argmin(np.linalg.norm(arc-route[0], axis=1)))


def _front_piping(gray, poly, profile, raw_rear):
    path = _front_rail(gray, profile)
    if path is None:
        return None
    left = _rounded_corner(gray, path, raw_rear, poly, profile["polarity"])
    right = _rounded_corner(gray, path[::-1], raw_rear, poly, profile["polarity"])
    if left is None or right is None:
        return None
    return np.concatenate([left[0][::-1], path[left[1]+1:len(path)-right[1]-1], right[0]])


def _unique_piping(gray, rail, polarity):
    """A second coherent parallel bead leaves the front-edge identity ambiguous."""
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(rail, axis=0), axis=1))]
    width = distance[-1]
    steps = np.linspace(.12, .88, 141) * width
    axis = np.column_stack([np.interp(steps, distance, col) for col in rail.T])
    tangent = np.gradient(cv2.GaussianBlur(axis[:, None], (1, 0), 0, sigmaY=3)[:, 0], axis=0)
    tangent /= np.maximum(.01, np.linalg.norm(tangent, axis=1))[:, None]
    normal = (tangent[:, [1, 0]] * [-1, 1])[:, None]
    offsets = np.arange(-.06 * width, .06 * width + 1)
    grid = axis[:, None] + offsets[None, :, None] * normal
    gap = np.clip(.005 * width, 1.5, 4.)
    blur = cv2.GaussianBlur(gray, (0, 0), max(.75, .002 * width))
    middle = _sample(blur, grid)
    ridge = np.minimum(polarity * (_sample(blur, grid + gap * normal) - middle),
                       polarity * (_sample(blur, grid - gap * normal) - middle))
    score = np.median(cv2.dilate(ridge, np.ones((1, 3), np.uint8)), axis=0)
    observed = np.max(score[abs(offsets) <= gap])
    alternative = np.max(score[abs(offsets) >= 3 * gap], initial=0.)
    return observed >= 2.2 and alternative < max(2.2, .50 * observed)


def _local_front_depth(rgb, gray, owner, profile, rear_hint, detections):
    """Measure C when its contacts are supported but a distant B corner is ambiguous."""
    rail = _front_rail(gray, profile)
    if rail is None or not _unique_piping(gray, rail, profile["polarity"]):
        return None
    # The normal opposite-edge fitter checks the back piping and both turns,
    # projects the guide station, and verifies visibility along the route.
    pair = box_opposite_edges(rgb, owner, rear_hint, rail, detections).get("C")
    if pair is None:
        return None
    width = np.linalg.norm(rail[-1] - rail[0])
    distance = np.linalg.norm(profile["path"] - pair[1], axis=1)
    local = distance <= .06 * width
    core = distance <= max(3, .016 * width)
    if not core.any() or np.median(profile["strength"][core]) < 2.2:
        return None
    if local.sum() < 6 or np.mean(profile["valid"][local] & (profile["strength"][local] >= 1.7)) < .65:
        return None
    return pair


def _selected_index(result):
    index = result.get("activeCushionIndex")
    return int(index) if isinstance(index, int) or (isinstance(index, str) and index.isdigit()) else None


def _members(result, cushion_members):
    instances = result.get("cushionInstances") or []
    if (result.get("view") != "cushion" or len(instances)<2
            or not any(i.get("svgCode")!="CC-BE" for i in instances)):
        return []
    selected = _selected_index(result)
    by_index = {m["index"]: m.get("lines") or [] for m in cushion_members or ()}
    members = []
    for inst in sorted(instances, key=lambda x: x["index"]):
        index = inst["index"]
        if (inst.get("svgCode")!="CC-BE" or inst.get("geom", {}).get("role")!="seat"
                or (selected is not None and selected!=index)):
            continue
        raw_lines = by_index.get(index) or inst.get("lines") or []
        if selected == index:
            raw_lines = result.get("lines") or raw_lines
        elif not raw_lines and result.get("activeCushionIndex")=="all":
            raw_lines = [dict(line, label=base) for base in "ABCD" for line in result.get("lines", [])
                         if line.get("label")==f"{base}{index+1}"]
        members.append((inst, raw_lines))
    return members


def box_front_paths(rgb, result, detections, cushion_members=(), edges=None):
    """Photo-verified normalized paths keyed by the actual cushion index."""
    members = _members(result, cushion_members)
    if not members:
        return {}
    original_rgb, original_detections = rgb, detections
    size = np.array(rgb.shape[1::-1])
    if max(size) > 1024:
        # The 4070 review inputs have a 1024-pixel working long edge. Keep the
        # stitch kernels, contour sampling and curved-contact search at that scale.
        working = np.rint(size*1024/max(size)).astype(int)
        rgb = cv2.resize(rgb, tuple(working), interpolation=cv2.INTER_AREA)
        detections = [(c, score, np.float32(poly*(working/size))) for c, score, poly in detections]
        size = working
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    paths = {}
    boxes = []
    for inst, raw_lines in members:
        box = np.array(inst["bbox"]).reshape(2, 2)*size
        area = np.prod(box[1]-box[0])
        overlap = [np.prod(np.maximum(0, np.minimum(other[1], box[1])-np.maximum(other[0], box[0])))
                   for other in boxes]
        if any(a > .75*(area+np.prod(other[1]-other[0])-a) for a, other in zip(overlap, boxes)):
            continue
        boxes.append(box)
        seeds = {l["label"]: np.array([[l["x1"], l["y1"]], [l["x2"], l["y2"]]])*size
                 for l in raw_lines if l.get("label") in ("A", "B")}
        if set(seeds)!={"A", "B"}:
            continue
        index = inst["index"]
        paths[index] = {}
        owner = registered_box_owner(rgb, box, detections)
        if owner is None:
            continue
        poly, _ = owner
        profile = _front_profile(gray, poly, seeds["B"], seeds["A"])
        front = _front_piping(gray, poly, profile, seeds["A"]) if profile is not None else None
        if front is not None:
            paths[index] = {"B": front/size}
            paths[index].update({k: np.asarray(v)/size for k,v in
                                 box_opposite_edges(rgb, poly, seeds["A"], front, detections).items()})
        elif edges is not None and min((box[0]/size).min(), ((size-box[1])/size).min()) <= .04:
            if callable(edges):
                edges = edges()
            center = cropped_front_depth(original_rgb, inst, raw_lines, original_detections, edges)
            if center is not None:
                paths[index]["C"] = center
        if profile is not None:
            span = profile["path"][profile["first"]:profile["last"]+1]
            thickness = box_partial_thickness(rgb, poly, span, profile["width"])
            if thickness is not None:
                paths[index]["D"] = thickness
        if paths[index].keys() & {"A", "B", "C"} and "D" not in paths[index]:
            seed = next((line for line in raw_lines if line.get("label") == "D"), None)
            if seed is not None:
                station = np.array([[seed["x1"], seed["y1"]], [seed["x2"], seed["y2"]]]) * size
                thickness = boxed_seed_thickness(rgb, poly, seeds["B"], station, profile)
                if thickness is not None:
                    paths[index]["D"] = thickness
        if front is None and profile is not None and "C" not in paths[index]:
            depth = _local_front_depth(rgb, gray, poly, profile, seeds["A"], detections)
            if depth is not None:
                paths[index]["C"] = depth / size
    return paths


def box_front_edge_tapes(rgb, result, detections, cushion_members=(), edges=None):
    members = _members(result, cushion_members)
    if not members:
        return None
    paths = box_front_paths(rgb, result, detections, cushion_members, edges)
    selected = _selected_index(result)
    sources = {"B": "Photographed upper front boxing stitch with both rounded side contacts.",
               "A": "Opposite photographed rear width on the same boxed seat.",
               "C": BOX_DEPTH_SOURCE,
               "D": "Thickness between the top piping and lower boxing contact."}
    lines, unresolved = [], []
    for inst, _ in members:
        index = inst["index"]
        for base in "ABCD":
            label = base if selected is not None else f"{base}{index+1}"
            points = paths.get(index, {}).get(base)
            if points is None:
                unresolved.append(label)
                continue
            size = np.array(rgb.shape[1::-1])
            pts = cv2.approxPolyDP(np.float32(points*size), max(.55, .0007*min(size)), False)[:, 0]/size
            a, b = pts[[0, -1]]
            line = dict(label=label, x1=float(a[0]), y1=float(a[1]), x2=float(b[0]), y2=float(b[1]),
                        isCurve=len(pts)>2, curvePoints=pts.tolist(), geometrySource=sources[base],
                        cushionIndex=index, baseLabel=base)
            if base == "C":
                describe_box_depth(line)
            lines.append(line)
    return ("boxed", lines, unresolved) if lines or selected is not None else None
