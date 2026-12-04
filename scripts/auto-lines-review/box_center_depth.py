"""Find the boxed cushion depth when only the middle of its front piping is visible."""

import cv2
import numpy as np
from box_depth_station import rail_station
from box_cushion import box_face_paths
from cushion_outline import contact_material
from cap_visibility import covered_cap_edge


def _sample_points(image, xy):
    return cv2.remap(
        image,
        np.float32(xy[:, None, :]),
        None,
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )[:, 0]


def _continuous_contact(rgb, rail, station, width):
    # Sample each material along the edge on either side of the midpoint.
    # The far seam can have a narrow shadow behind it: a circular ring mixes
    # that shadow with an unrelated back pillow.
    cumulative = np.r_[0, np.cumsum(np.linalg.norm(np.diff(rail, axis=0), axis=1))]
    radii = np.linspace(-0.09, 0.09, 31) * width
    steps = np.clip(station + radii, cumulative[0], cumulative[-1])
    xy = np.column_stack([np.interp(steps, cumulative, col) for col in rail.T])
    tangent = np.gradient(xy, axis=0)
    tangent /= np.maximum(0.01, np.linalg.norm(tangent, axis=1, keepdims=True))
    normal = tangent[:, [1, 0]] * [-1, 1]
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    lab = cv2.GaussianBlur(lab, (3, 3), 0.7)
    for distance in [-0.016, -0.006, 0.006, 0.016]:
        features = _sample_points(lab, xy + width * distance * normal)
        contact = np.median(features[14:17], axis=0)
        neighbors = [
            np.median(features[data], axis=0) for data in (slice(1, 11), slice(20, 30))
        ]
        error = min(
            np.linalg.norm((contact - side) * [0.60, 1.0, 1.0]) for side in neighbors
        )
        if error > 16:
            return False
    return True


def _piping_direction(edges, origin, across, normal, width, depth):
    if not len(edges.lines):
        return None
    seg = np.asarray(edges.lines) * edges.size
    local = (seg - origin) @ np.column_stack([across, normal])
    delta = np.diff(local, axis=1)[:, 0]
    mid = local.mean(1)
    length = abs(delta[:, 0])
    keep = (
        (length > 0.018 * width)
        & (abs(delta[:, 1]) < 0.22 * length)
        & (abs(mid[:, 0]) < 0.3 * width)
        & (abs(mid[:, 1]) < 0.17 * depth)
    )
    local, delta, mid, length = local[keep], delta[keep], mid[keep], length[keep]
    if len(local) < 4:
        return None
    candidates = []
    for j in np.flatnonzero(length > 0.065 * width):
        m = delta[j, 1] / delta[j, 0]
        b = mid[j, 1] - mid[j, 0] * m
        near = abs(mid[:, 1] - mid[:, 0] * m - b) < max(4, 0.015 * depth)
        if not all(
            length[near & (sign * delta[:, 0] > 0)].sum() > 0.12 * width
            for sign in (-1, 1)
        ):
            continue
        if not all(
            np.any(near & (mid[:, 0] * sign > 0.06 * width)) for sign in (-1, 1)
        ):
            continue
        if not any(
            near
            & (local[:, :, 0].min(1) < 0.02 * width)
            & (local[:, :, 0].max(1) > -0.02 * width)
        ):
            continue
        m, b = np.polyfit(mid[near, 0], mid[near, 1], 1, w=np.sqrt(length[near]))
        candidates.append((float(length[near].sum()), m, b))
    if not candidates:
        return None
    best, m, b = max(candidates)
    if any(
        abs(y - b) > 0.025 * depth and score > 0.60 * best for score, _, y in candidates
    ):
        return None
    return m, b


def _cropped_station(mask, size, base, axis, normal, width, depth):
    # Locate both side walls inboard of the crop before estimating the middle.
    line_x = np.linspace(-0.84 * width, 0.84 * width, 241)
    side_stations = np.linspace(0.12, 0.42, 23) * depth
    borders = []
    for dist in side_stations:
        rail = base + line_x[:, None] * axis + dist * normal
        occupied = np.flatnonzero(_sample_points(mask, rail) > 0.5)
        if len(occupied) < 6:
            return None
        lo, hi = line_x[occupied[[0, -1]]]
        if not 0.66 * width < hi - lo < 1.35 * width:
            return None
        borders.append([lo, hi])
    borders = np.asarray(borders)
    bounds = []
    for side in borders.T:
        fitted = np.polyfit(side_stations, side, 1)
        if np.quantile(abs(side - np.polyval(fitted, side_stations)), 0.85) > 0.018 * width:
            return None
        bounds.append(fitted[-1])
    corners = base + np.array(bounds)[:, None] * axis
    dist_to_image_border = np.minimum(corners, size - 1 - corners).min(1)
    if dist_to_image_border.min() > 0.05 * depth or dist_to_image_border.max() < 2:
        return None
    contact = rail_station(corners, -normal)
    return contact[0] if contact is not None else None


def _refine_groove_contact(edges, mask, front, axis, normal, width, depth):
    stations = np.linspace(-0.19, 0.19, 43) * width
    rail = front + stations[:, None] * axis
    # Both sides of the piping must still belong to cloth; the cushion-floor
    # silhouette can create a longer and higher contrast candidate.
    if np.min(_sample_points(mask, rail - normal * 0.033 * depth)) < 0.8:
        return None
    # There must be a photographed thin bright or dark ridge throughout the
    # central region. Inspect every part of the span, including the C contact.
    gray = edges.luma
    radii = np.array([-2, 0, 2])
    spacing = max(2, 0.005 * width)
    profiles = []
    for offset in range(
        -max(2, round(0.009 * depth)), max(2, round(0.009 * depth)) + 1
    ):
        values = np.column_stack(
            [
                _sample_points(gray, rail + (offset + r * spacing) * normal)
                for r in radii
            ]
        )
        ridge = values[:, 1] - (values[:, 0] + values[:, 2]) / 2
        profiles.append(ridge)
    profiles = np.stack(profiles)
    contrast = max(
        (
            min(np.median(g) for g in np.array_split((profiles * sign).max(0), 5))
            for sign in (-1, 1)
        )
    )
    if contrast < 3.5:
        return None
    # The two sides of a stitched groove can be detected as two parallel
    # segments. Refine the contact onto the center of the ridge on the photo.
    offsets = np.arange(-max(2, round(0.009 * depth)), max(2, round(0.009 * depth)) + 1)
    central = abs(stations) < 0.052 * width
    local = np.median(profiles[:, central], axis=1)
    strongest = np.argmax(abs(local))
    front = front + offsets[strongest] * normal
    return front


def box_center_depth(rgb, owner, rear, hint, edges):
    """All positions in source pixels; hint locates a band but never supplies an endpoint."""
    rear, hint = np.array(rear), np.array(hint)
    origin = hint.mean(0)
    width = np.linalg.norm(hint[1] - hint[0])
    if width < 65:
        return None
    across = (hint[1] - hint[0]) / width
    normal = across[[1, 0]] * [-1, 1]
    if (rear.mean(0) - origin) @ normal < 0:
        normal = -normal
    depth = (rear.mean(0) - origin) @ normal
    if not 0.28 * width < depth < 2.7 * width:
        return None
    if abs((rear[-1] - rear[0]) @ across) < 0.72 * np.linalg.norm(rear[-1] - rear[0]):
        return None
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.rint(owner).astype(np.int32)], 1)
    fit = _piping_direction(edges, origin, across, normal, width, depth)
    if fit is None:
        return None
    slope, intercept = fit
    axis = across + slope * normal
    base = origin + intercept * normal
    front = _cropped_station(mask, edges.size, base, axis, normal, width, depth)
    if front is None:
        return None
    front = _refine_groove_contact(edges, mask, front, axis, normal, width, depth)
    if front is None:
        return None
    contact = rail_station(rear, -normal)
    if contact is None:
        return None
    back, rear_station = contact
    path = np.linspace(back, front, 101)
    if np.any(path < 0) or np.any(path > edges.size - 1):
        return None
    if np.min(_sample_points(mask, path[5:])) < 0.8:
        return None
    if covered_cap_edge(rgb, path):
        return None
    if not _continuous_contact(rgb, rear, rear_station, width):
        return None
    # At the front piping a ring mixes two fabric faces. Compare each side
    # along the groove there, and use the material-ring test in the interior.
    groove = np.stack([front - .12 * width * axis, front + .12 * width * axis])
    if not _continuous_contact(rgb, groove, .5 * np.linalg.norm(groove[1] - groove[0]), width):
        return None
    if not all(contact_material(rgb, q, width) for q in path[2:-1:2]):
        return None
    return np.array([back, front])


def cropped_front_depth(rgb, instance, lines, detections, edges):
    """Return normalized C when a cropped B has a visible central piping contact."""
    if (
        instance.get("svgCode") != "CC-BE"
        or instance.get("geom", {}).get("role") != "seat"
    ):
        return None
    size = edges.size
    bbox = np.array(instance["bbox"]).reshape(2, 2)
    if min(bbox[0].min(), (1 - bbox[1]).min()) > 0.04:
        return None
    seeds = {
        line["label"]: np.array([[line["x1"], line["y1"]], [line["x2"], line["y2"]]])
        for line in lines
    }
    if not {"A", "B"} <= seeds.keys():
        return None
    candidates = []
    for cls, confidence, poly in detections:
        if cls in (2, 3) and confidence > 0.35 and len(poly) >= 3:
            extents = np.stack([poly.min(0), poly.max(0)]) / size
            if np.max(abs(extents - bbox)) < 0.07:
                candidates.append(poly)
    if len(candidates) != 1:
        return None
    rear = box_face_paths(
        rgb, [instance], seeds["A"], seeds["B"], edges, detections
    ).get("A")
    if rear is None:
        return None
    path = box_center_depth(
        rgb, candidates[0], np.asarray(rear) * size, seeds["B"] * size, edges
    )
    return path / size if path is not None else None
