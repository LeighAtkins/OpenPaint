"""Visible exterior routes on a cushion with two rounded T returns (CC-RT)."""
import cv2
import numpy as np

from cushion_outline import contact_material, owned_outline, trace_ridge_offsets


def _wide_face_junctions(poly, stem, rim, edges):
    """Locate the stitched edge of the broad face inside the outer rim.

    C crosses the face from the stem to this stitch. E ends where the
    same stitch meets the short outer side of the T.
    """
    far = stem * edges.size
    origin = far[0]
    width_axis = far[-1] - origin
    stem_width = np.linalg.norm(width_axis)
    if stem_width < 12:
        return None, None
    width_axis /= stem_width
    normal = width_axis[[1, 0]] * [-1, 1]
    depth = (np.mean(rim * edges.size, axis=0) - origin) @ normal
    if depth < 0:
        normal *= -1
        depth = -depth
    if depth < 25:
        return None, None

    projected = (poly-origin) @ width_axis
    levels = (poly-origin) @ normal
    width = np.ptp(projected)
    stations = np.linspace(projected.min(), projected.max(), 181)
    exterior = np.array([
        levels[abs(projected-x) <= .008*width].max(initial=-np.inf) for x in stations
    ])
    valid = np.isfinite(exterior)
    exterior = np.interp(stations, stations[valid], exterior[valid])
    exterior = cv2.GaussianBlur(exterior[None], (7, 1), 1)[0]
    minimum, limit = max(4, round(.017*depth)), max(5, round(.18*depth))
    offsets = np.linspace(minimum, limit-1, min(96, limit-minimum))
    probes = (origin + stations[:, None, None] * width_axis
              + (exterior[:, None]-offsets)[..., None] * normal)

    def sample(delta):
        coords = np.float32(probes + delta * normal)
        values = cv2.remap(edges.luma, coords[:, :, 0], coords[:, :, 1], cv2.INTER_LINEAR)
        return cv2.GaussianBlur(values, (1, 7), 1.6)

    # A stitch is darker than the fabric on both sides. Require several
    # separated spans so a single crease cannot supply a whole front rail.
    gap = np.clip(.007*depth, 2, 5)
    center = sample(0)
    ridge = np.minimum(sample(-gap)-center, sample(gap)-center)
    indices = trace_ridge_offsets(np.clip(ridge, -6, 16), offsets)
    rows = np.arange(len(stations))
    response = ridge[rows, indices]
    def continuous(signal):
        bands = [np.median(group) for group in np.array_split(signal[16:-16], 6)]
        return np.quantile(bands, .25) >= 3 and np.median(bands) >= 4

    if not continuous(response):
        return None, None
    # A decorative stripe can be much stronger than the actual stitch.
    # If a second spatially separate track also qualifies, neither identifies
    # the face junction uniquely. Twin stitches within one piping band agree.
    separate = abs(offsets - offsets[indices][:, None]) >= max(5, .02*depth)
    alternative = np.where(separate, np.clip(ridge, -6, 16), -120)
    other = trace_ridge_offsets(alternative, offsets)
    if continuous(alternative[rows, other]):
        return None, None
    stitch = probes[rows, indices]

    # On CC-RT the C arrow is about one quarter of the stem width from
    # the F-side wall. Land it on the photographed B edge at that station.
    station = .76 * stem_width
    along_far = (far-origin) @ width_axis
    order = np.argsort(along_far)
    start = np.array([np.interp(station, along_far[order], col[order]) for col in far.T])
    end = np.array([np.interp(station, stations, col) for col in stitch.T])
    local = abs(stations-station) <= .035*width
    contour = np.int32(poly)
    depth_tape = None
    # Score the physical stitch under the endpoint on the source image.
    # The wider smoothed neighborhood can span right across a small occlusion.
    offsets_tangent = np.linspace(-2, 2, 5) * max(1, 0.5 * gap)
    contact = (
        end
        + offsets_tangent[:, None, None] * width_axis
        + np.arange(-1, 2)[None, :, None] * gap * normal
    )
    cx, cy = contact.astype(np.float32).transpose(2, 0, 1)
    pixels = cv2.remap(edges.luma, cx, cy, cv2.INTER_LINEAR)
    contact_ridge = np.minimum(pixels[:, 0], pixels[:, 2]) - pixels[:, 1]
    if (
        np.median(contact_ridge) > 2
        and np.median(response[local]) > max(2.5, 0.4 * np.median(response[16:-16]))
        and all(
            cv2.pointPolygonTest(contour, tuple(point), True) >= -2
            for point in np.linspace(start, end, 31)
        )
    ):
        depth_tape = np.array([start, end]) / edges.size

    # Folds close to the rounded end can run into a different stitch.
    # Require one continuous ridge all the way into that outer side.
    side_tip = None
    if np.min([np.median(group) for group in np.array_split(response[:16], 4)]) >= 3:
        near = np.argmin(np.linalg.norm(poly-stitch[0], axis=1))
        if np.linalg.norm(poly[near]-stitch[0]) < .015*width:
            side_tip = near
    return depth_tape, side_tip


def rounded_t_paths(rgb, instance, lines, edges, detections):
    if instance.get("svgCode") != "CC-RT" or not {"A", "B"} <= lines.keys():
        return {}
    size = edges.size
    bbox = np.array(instance["bbox"]).reshape(2, 2) * size
    owners = []
    for cls, confidence, poly in detections:
        if cls not in (2, 3) or confidence < .35 or len(poly) < 3:
            continue
        extent = np.stack([poly.min(axis=0), poly.max(axis=0)])
        if np.max(np.abs((extent-bbox)/size)) < .07:
            owners.append((confidence, poly))
    if not owners:
        return {}

    _, owner = max(owners, key=lambda item: item[0])
    poly = owned_outline(rgb, size, bbox, owner)
    if poly is None:
        return {}

    def midpoint(line):
        return np.array([(line["x1"]+line["x2"])/2, (line["y1"]+line["y2"])/2]) * size

    # Raw widths establish orientation only. All six corners come from the
    # photograph. Positive lateral points to guide-left when facing its diagram.
    axis = midpoint(lines["A"]) - midpoint(lines["B"])
    if np.linalg.norm(axis) < .09 * min(size):
        return {}
    axis /= np.linalg.norm(axis)
    depth = poly @ axis
    lateral = poly @ [axis[1], -axis[0]]
    if min(np.ptp(depth), np.ptp(lateral)) < 12:
        return {}
    corner_weight = np.ptp(depth) / np.ptp(lateral)
    depth = (depth-depth.min())/np.ptp(depth)
    lateral = (lateral-lateral.min())/np.ptp(lateral)

    def vertex(eligible, merit):
        indices = np.flatnonzero(eligible)
        return indices[np.argmax(merit[indices])] if len(indices) else None

    corners = {}
    for side in (-1, 1):
        outward = side*lateral
        stem = vertex(depth < .18, outward - .70*depth)
        rim = vertex(depth > .75, outward + corner_weight*depth)
        shoulder = vertex((depth > .35) & (outward > outward.max()-.065), outward - .72*depth)
        if stem is None or rim is None or shoulder is None:
            return {}
        extension = outward[shoulder] - outward[stem]
        if not (.12 < extension < .43 and .35 < depth[shoulder] < .89 and depth[rim]-depth[shoulder] > .07):
            return {}
        corners[side] = stem, rim, shoulder

    paths = {}
    left_stem, left_rim, _ = corners[-1]
    right_stem, right_rim, right_shoulder = corners[1]
    def fit_arc(start, end):
        count = len(poly)
        forward, backward = (end-start) % count, (start-end) % count
        offsets = np.arange(forward+1) if forward < backward else -np.arange(backward+1)
        arc = poly[(start+offsets) % count]
        if len(arc) < 8:
            return None
        distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(arc, axis=0), axis=1))]
        samples = np.linspace(0, distance[-1], 75)
        seed = np.column_stack([np.interp(samples, distance, arc[:, k]) for k in (0, 1)]) / size
        fitted = edges.follow(seed, max(2, round(.008 * min(size))))
        if fitted is None or min(edges.support(s) for s in np.array_split(fitted, 6)) < .55:
            return None
        return cv2.approxPolyDP(
            np.float32(fitted*size), max(1, .002*min(size)), False
        ).reshape(-1, 2)/size
    for label, start, end in (("A", left_rim, right_rim), ("B", left_stem, right_stem),
                              ("F", right_shoulder, right_stem)):
        fitted = fit_arc(start, end)
        if fitted is not None:
            paths[label] = fitted
    if "A" in paths and "B" in paths:
        depth_tape, tip = _wide_face_junctions(poly, paths["B"], paths["A"], edges)
        face_width = np.linalg.norm((paths["A"][-1] - paths["A"][0]) * size)
        if depth_tape is not None and contact_material(
            rgb, depth_tape[0] * size, face_width
        ):
            paths["C"] = depth_tape
        if tip is not None:
            short_side = fit_arc(corners[-1][2], tip)
            if short_side is not None and all(
                contact_material(rgb, pt * size, face_width)
                for pt in short_side[[0, -1]]
            ):
                paths["E"] = short_side
    return paths
