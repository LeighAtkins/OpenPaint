"""Image-supported tape routes for the six reference guides in the review gallery.

Coordinates inside the fitter are normalized to the image. The caller supplies
the view. Guide selection uses model landmarks, arm style and image edges.
"""

import cv2
import numpy as np

GUIDES = {
    "square-front": ("front_standard", "A1 A2 A3 B1 B2 C1 C2 C3 C4 D"),
    "rolled-front": ("front_standard", "A1 A2 A3 B1 B2 C1 C2 C3 C4 C5 D E1"),
    "square-side": ("side", "F1 F2 F3 F4 G1 G2 H1 H2 H3"),
    "square-back": ("back", "L1 L2 J1"),
    "boxed": ("cushion", "A B C D"),
    "bolster": ("cushion", "A B C D"),
}


def endpoints(line):
    return np.array([[line["x1"], line["y1"]], [line["x2"], line["y2"]]])


def intersection(s, t):
    a, b = s
    c, d = t
    matrix = np.stack((b - a, c - d), axis=1)
    if abs(np.linalg.det(matrix)) < 1e-6:
        raise ValueError("parallel edges")
    return a + np.linalg.solve(matrix, c - a)[0] * (b - a)


class Edges:
    def __init__(self, rgb):
        self.size = np.array([rgb.shape[1], rgb.shape[0]])
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        gray = cv2.GaussianBlur(gray, (3, 3), 0)
        detected = cv2.createLineSegmentDetector().detect(gray)[0]
        self.lines = [] if detected is None else detected.reshape(-1, 2, 2) / self.size
        edges = cv2.Canny(gray, 18, 55)
        self.distance = cv2.distanceTransform(255 - edges, cv2.DIST_L2, 3)

    def support(self, points):
        x, y = np.clip(np.rint(points * self.size), 0, self.size - 1).astype(int).T
        return np.mean(self.distance[y, x] < max(2.5, self.size.min() * 0.006))

    def follow(self, seed, radius):
        """Find a continuous image edge in a narrow band around a route."""
        seed = np.asarray(seed) * self.size
        tangent = np.gradient(seed, axis=0)
        normal = tangent[:, [1, 0]] * [-1, 1]
        normal /= np.maximum(1e-6, np.linalg.norm(normal, axis=1, keepdims=True))
        shifts = np.arange(-radius, radius + 1)
        probes = seed[:, None, :] + normal[:, None, :] * shifts[None, :, None]
        x, y = np.clip(np.rint(probes), 0, self.size - 1).astype(int).T
        costs = self.distance[y, x].T + 0.12 * np.abs(shifts)
        penalty = 0.6 * np.abs(shifts[:, None] - shifts)
        best = costs[0]
        parents = []
        for row in costs[1:]:
            total = best[:, None] + penalty
            parents.append(np.argmin(total, axis=0))
            best = row + np.min(total, axis=0)
        indices = [int(np.argmin(best))]
        for parent in reversed(parents):
            indices.append(parent[indices[-1]])
        fitted = probes[np.arange(len(seed)), indices[::-1]] / self.size
        return fitted if self.support(fitted) > 0.76 else None

    def closest(self, seed, *, radius=0.035, angle=0.15):
        """Snap to a parallel observed edge, weighting by overlap with the seed."""
        a, b = np.asarray(seed)
        length = np.linalg.norm(b - a)
        if length < 0.005:
            return None
        unit = (b - a) / length
        normal = np.array([-unit[1], unit[0]])
        best, score = None, 0
        for s in self.lines:
            vec = s[1] - s[0]
            if abs(vec @ normal) > angle * np.linalg.norm(vec):
                continue
            along = np.sort((s - a) @ unit)
            overlap = min(length, along[1]) - max(0, along[0])
            if overlap <= 0.06 * length:
                continue
            delta = abs((s.mean(axis=0) - a) @ normal)
            weight = overlap * (1 - delta / radius)
            if weight > score:
                best, score = s, weight
        return best


def frame_fit(guide, lines, edges):
    out = {}
    p = {label: endpoints(l) for label, l in lines.items()}
    if guide == "square-back":
        top, bottom = p["L1"], p["L2"]
        # Both tape widths terminate on the same rear panel, inside the arms.
        lower = edges.closest(bottom)
        upper = edges.closest(top)
        if upper is None or lower is None:
            return out
        walls = []
        for x in sorted(top[:, 0]):
            wall = edges.closest(
                [[x, top[:, 1].mean()], [x, bottom[:, 1].mean()]], radius=0.024
            )
            if wall is None:
                return out
            walls.append(wall)
        out["L1"] = [intersection(upper, s) for s in walls]
        out["L2"] = [intersection(lower, s) for s in walls]
        out["J1"] = [np.mean(out[key], axis=0) for key in ("L1", "L2")]
        return out

    if guide == "square-side":
        # Recover front and rear walls from the tall side panel. Search the
        # upper end of the front wall for the level near-arm piping.
        wall_seeds = sorted(
            [p[k] for k in ("H1", "H2", "H3") if k in p],
            key=lambda s: s.mean(axis=0)[0],
        )
        if len(wall_seeds) < 2:
            return out
        left, right = wall_seeds[0], wall_seeds[-1]
        rear, front = sorted((left, right), key=lambda s: s[:, 1].min())
        base = edges.closest(p.get("G4", p["G2"]), radius=0.022)
        height = front[:, 1].max() - front[:, 1].min()
        x0, x1 = rear[:, 0].mean(), front[:, 0].mean()
        upper_seed = np.array([[x0, front[:, 1].min()], [x1, front[:, 1].min()]])
        upper = edges.closest(upper_seed, radius=max(0.02, height * 0.075))
        if upper is None or base is None:
            return out
        sides = [
            edges.closest(
                np.array([[s[:, 0].mean(), upper[:, 1].mean()], s[np.argmax(s[:, 1])]]),
                radius=0.044,
                angle=0.25,
            )
            for s in (rear, front)
        ]
        if any(s is None for s in sides):
            return out
        top, bottom = [[intersection(edge, s) for s in sides] for edge in (upper, base)]
        if (
            edges.support(np.linspace(*top, 80)) < 0.45
            or bottom[0][1] < top[0][1] + 0.1
        ):
            return out
        out.update(G1=top, G2=bottom, H1=[top[1], bottom[1]], H2=[top[0], bottom[0]])
        # A leg requires two visible edges descending from the base and
        # terminating at the same height. A floor shadow alone cannot supply it.
        legs = []
        for segment in edges.lines:
            s = segment[np.argsort(segment[:, 1])]
            dx, dy = s[1] - s[0]
            fraction = (s[0, 0] - bottom[0][0]) / (x1 - x0)
            if (
                0 < fraction < 0.24
                and abs(s[0, 1] - bottom[0][1]) < 0.02
                and 0.025 < dy < 0.18
                and abs(dx) < 0.4 * dy
            ):
                legs.append(s)
        for i, a in enumerate(legs):
            for b in legs[i + 1 :]:
                if (
                    0.018 < abs(a[1, 0] - b[1, 0]) < 0.13
                    and abs(a[1, 1] - b[1, 1]) < 0.012
                ):
                    out["H3"] = (a + b) / 2
                    break
            if "H3" in out:
                break
        cap = p.get("F2")
        if (
            cap is not None
            and abs(cap[1, 0] - cap[0, 0]) > abs(cap[1, 1] - cap[0, 1])
            and cap[:, 1].max() < top[0][1] - 0.08
        ):
            cap = sorted(cap, key=lambda a: abs(a[0] - top[0][0]))
            # The outer backrest seam and inner return are separate from G1.
            for label, point, wall in [
                ("F2", cap[0], top[0]),
                ("F4", cap[1], top[0] + [0.18 * (x1 - x0), 0]),
            ]:
                observed = edges.closest([point, wall], radius=0.035, angle=0.5)
                if observed is not None:
                    bottom_pt = intersection(observed, upper)
                    if (
                        np.linalg.norm(bottom_pt - wall) < 0.09
                        and edges.support(np.linspace(point, bottom_pt, 40)) > 0.42
                    ):
                        out[label] = [point, bottom_pt]
            if edges.support(np.linspace(*cap, 40)) > 0.4:
                out["F3"] = cap
            if "F4" in out:
                out["F1"] = [top[0], out["F4"][1]]
        return out

    square = guide == "square-front"
    seat = p["A2"]
    seat_front = p["A4"]
    out.update(A2=seat, B1=p["B1"], D=p["D"])
    if square:
        out.update(B2=p["B2"], C1=p["C1"])
    # A1 is across the exposed back at arm height. A3 starts at the
    # top of the back, so their top landmarks generally differ.
    back_height = p["A3"].copy()
    crown = edges.closest(p["A1"], radius=0.04)
    if crown is not None:
        back_height[0] = intersection(crown, back_height)
    out["A3"] = back_height
    upper_arm = p["B2"][np.argmin(p["B2"][:, 1])]
    walls = []
    for x in sorted(seat[:, 0]):
        wall = edges.closest([[x, upper_arm[1]], [x, seat[:, 1].mean()]], radius=0.027)
        if wall is not None:
            walls.append(wall)
    if len(walls) == 2:
        band = np.array([[0, upper_arm[1]], [1, upper_arm[1]]])
        out["A1"] = [intersection(s, band) for s in walls]
    front_joint = p["B1"][np.argmax(p["B1"][:, 1])]
    base_y = p["C2"][:, 1].max()
    panel_edge = edges.closest(
        [[seat_front[0, 0], base_y], [seat_front[1, 0], base_y]], radius=0.025
    )
    if panel_edge is not None:
        center = np.mean(seat_front, axis=0)
        post = [center, center + [0, 0.2]]
        out["C4" if square else "C5"] = [center, intersection(post, panel_edge)]
    if square:
        cap_top = p["C1"].mean(axis=0)
        out["C2"] = [cap_top, [cap_top[0], front_joint[1]]]
    else:
        # The base width and the height of the cap refer to different axes.
        span = p["C3"].copy()
        span[:, 1] = front_joint[1] - 0.008
        out["C2"] = span
        outer = p["C1"][np.argmax(abs(p["C1"][:, 0] - front_joint[0]))]
        inward = np.sign(front_joint[0] - outer[0])
        rx = abs(front_joint[0] - outer[0]) / 2
        ry = 0.8 * rx * edges.size[0] / edges.size[1]
        under = p["C2"][np.argmin(p["C2"][:, 1])]
        cx = front_joint[0] - inward * rx
        cy = under[1] - ry
        angles = np.linspace(np.radians(112), 2 * np.pi, 65)
        arc = np.stack(
            [cx + inward * rx * np.cos(angles), cy + ry * np.sin(angles)], axis=1
        )
        seed = np.vstack([arc, np.linspace(arc[-1], front_joint, 35)[1:]])
        seam = edges.follow(seed, max(3, round(rx * edges.size[0] * 0.25)))
        if seam is not None:
            out["E1"] = seam
            crown = seam[np.argmin(seam[:, 1])]
            cross = np.array([[outer[0], cy], [front_joint[0], cy]])
            out["C1"] = cross
            out["C3"] = [crown, [crown[0], front_joint[1]]]
    return out


def cushion_contour(rgb, bbox, part_mask):
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = bbox
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(float)
    background = np.median(
        np.concatenate((lab[0], lab[-1], lab[:, 0], lab[:, -1])), axis=0
    )
    chroma = np.linalg.norm(lab[:, :, 1:] - background[1:], axis=2)
    _, mask = cv2.threshold(
        np.uint8(np.minimum(255, 3 * chroma)),
        0,
        255,
        cv2.THRESH_BINARY + cv2.THRESH_OTSU,
    )
    masks = [mask]
    if part_mask is not None:
        masks.append(np.uint8(part_mask > 0.5) * 255)
    for candidate in masks:
        candidate = cv2.morphologyEx(
            candidate, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)
        )
        contours = cv2.findContours(
            candidate, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
        )[0]
        if not contours:
            continue
        ct = max(contours, key=cv2.contourArea)
        x, y, bw, bh = cv2.boundingRect(ct)
        if (
            np.max(np.abs(np.array([x / w, y / h, (x + bw) / w, (y + bh) / h]) - bbox))
            < 0.065
            and cv2.contourArea(ct) > 0.45 * (x1 - x0) * (y1 - y0) * w * h
        ):
            return ct[:, 0].astype(np.float32)
    return None


def cylinder(rgb, bbox, edges, mask):
    ct = cushion_contour(rgb, bbox, mask)
    if ct is None or len(ct) < 40:
        return {}
    axis = np.linalg.eigh(np.cov(ct.T))[1][:, -1]
    proj = ct @ axis
    caps = []
    for sign in (-1, 1):
        u = proj * sign
        half = ct[u < u.min() + np.ptp(u) * 0.105]
        if len(half) < 10:
            return {}
        center, diam, angle = cv2.fitEllipse(half)
        if min(diam) < 0.06 * min(edges.size) or max(diam) > 0.57 * np.ptp(proj):
            return {}
        a = np.radians(angle)
        basis = (
            np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]])
            * np.array(diam)[:, None]
            / 2
        )
        theta = np.linspace(0, 2 * np.pi, 100, endpoint=False)
        offsets = np.stack((np.cos(theta), np.sin(theta)), axis=1) @ basis
        # Only the inward-facing half distinguishes a piped end from a rounded silhouette.
        inside = offsets @ (axis * sign) > 0
        support = edges.support((center + offsets[inside]) / edges.size)
        caps.append((support, np.array(center), basis))
    caps.sort(key=lambda cap: -cap[0])
    support, near, basis = caps[0]
    _, far, other = caps[1]
    if (
        support < 0.52
        or np.linalg.norm(far - near) < 1.5 * np.linalg.norm(basis, axis=1).max()
    ):
        return {}
    if np.dot(basis[0], far - near) < 0:
        basis[0] *= -1
    if np.dot(other[0], far - near) < 0:
        other[0] *= -1
    return {
        k: np.array(v) / edges.size
        for k, v in {
            "A": [near - basis[0], near + basis[0]],
            "B": [near - basis[1], near + basis[1]],
            "C": [near + basis[0], far + other[0]],
        }.items()
    }


def boxed(rgb, bbox, lines, edges):
    a = endpoints(lines["A"])
    b = endpoints(lines["B"])
    # Find actual parallel piping across the top/front and competing oblique
    # edges at each side. Intersections give all four corners of the top face.
    rear = edges.closest(a, radius=0.028)
    if rear is None:
        return {}
    width = abs(np.diff(a[:, 0])[0])
    y_back = a[:, 1].mean()
    y_bottom = b[:, 1].mean()
    horizontal = []
    for s in edges.lines:
        dx, dy = s[1] - s[0]
        if (
            abs(dx) > 0.55 * width
            and abs(dy / dx - (rear[1, 1] - rear[0, 1]) / (rear[1, 0] - rear[0, 0]))
            < 0.19
        ):
            horizontal.append(s)
    fronts = [
        s
        for s in horizontal
        if y_back + 0.22 * (y_bottom - y_back)
        < s[:, 1].mean()
        < y_bottom - 0.12 * (y_bottom - y_back)
    ]
    if not fronts:
        return {}
    front = max(fronts, key=lambda s: abs(s[1, 0] - s[0, 0]))
    sides = []
    for end in sorted(a, key=lambda p: p[0]):
        candidates = []
        for s in edges.lines:
            if np.linalg.norm(s[1] - s[0]) < 0.05 or abs(s[1, 1] - s[0, 1]) < 0.04:
                continue
            try:
                p, q = intersection(s, rear), intersection(s, front)
            except ValueError:
                continue
            if (
                np.linalg.norm(p - end) > 0.17
                or abs(p[0] - q[0]) > 0.45
                or abs(p[0] - q[0]) < 0.035
            ):
                continue
            if min(s[:, 1]) < p[1] - 0.04 or max(s[:, 1]) > q[1] + 0.045:
                continue
            support = edges.support(np.linspace(p, q, 60))
            if support > 0.52:
                # Extend only to supported rounded corners. Intersecting the
                # infinite sides produces sharp corners outside a piped cushion.
                span = np.linalg.norm(q - p)
                axis = (q - p) / span
                lo, hi = np.sort((s - p) @ axis)
                candidates.append(
                    (
                        support
                        * np.linalg.norm(s[1] - s[0])
                        / (0.16 + np.linalg.norm(p - end)),
                        p + axis * np.clip(lo, 0, 0.045),
                        q - axis * np.clip(span - hi, 0, 0.025),
                    )
                )
        if not candidates:
            return {}
        _, p, q = max(candidates, key=lambda t: t[0])
        sides.append((p, q))
    left, right = sides
    top = [left[0], right[0]]
    near = [left[1], right[1]]
    if (
        not 0.55
        < np.linalg.norm(np.diff(near, axis=0)) / np.linalg.norm(np.diff(top, axis=0))
        < 1.7
    ):
        return {}
    # The light rear boundary can have too little luminance contrast for Canny.
    # Segment inside the detector's padded box and follow its top silhouette.
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = np.clip(np.array(bbox) + [-0.035, -0.045, 0.035, 0.045], 0, 1)
    rect = (int(x0 * w), int(y0 * h), int((x1 - x0) * w), int((y1 - y0) * h))
    if rect[2] >= w and rect[3] >= h:
        return {}
    mask = np.zeros((h, w), np.uint8)
    cv2.grabCut(rgb, mask, rect, None, None, 3, cv2.GC_INIT_WITH_RECT)
    rear_path = []
    for x, y in np.linspace(*top, 55):
        ys = np.flatnonzero(mask[:, min(w - 1, round(x * w))] % 2)
        if len(ys) and abs(ys[0] / h - y) < 0.045:
            rear_path.append([x, ys[0] / h])
    front_path = edges.follow(
        np.linspace(*near, 55), max(3, round(0.021 * min(edges.size)))
    )
    if len(rear_path) < 44 or front_path is None:
        return {}
    widths = [np.array(rear_path), front_path]
    out = dict(A=widths[0], B=widths[1], C=[v[len(v) // 2] for v in widths])
    # Project the visible vertical gusset at mid-span to the closest lower piping.
    m = out["C"][1]
    lower = []
    for s in horizontal:
        if min(s[:, 0]) < m[0] < max(s[:, 0]):
            p = intersection(s, [m, m + [0, 0.1]])
            if 0.035 < p[1] - m[1] < 0.45:
                lower.append(p)
    if lower:
        out["D"] = [m, min(lower, key=lambda p: p[1])]
    return out


def fit_guide(rgb, result, guide, part_mask=None):
    if guide not in GUIDES or result["view"] != GUIDES[guide][0]:
        return None
    labels = GUIDES[guide][1].split()
    lines = {l["label"]: l for l in result["lines"]}
    edges = Edges(rgb)
    paths = {}
    try:
        if guide in ("boxed", "bolster"):
            instances = result.get("cushionInstances", [])
            if len(instances) == 1:
                paths = (
                    cylinder(rgb, instances[0]["bbox"], edges, part_mask)
                    if guide == "bolster"
                    else boxed(rgb, instances[0]["bbox"], lines, edges)
                )
        else:
            paths = frame_fit(guide, lines, edges)
    except (KeyError, ValueError, cv2.error, np.linalg.LinAlgError):
        # A missing landmark cannot establish a named route.
        pass
    out = []
    for label in labels:
        if label not in paths:
            continue
        pts = np.asarray(paths[label])
        if (
            not np.isfinite(pts).all()
            or pts.min() < 0
            or pts.max() > 1
            or np.linalg.norm(pts[-1] - pts[0]) < 0.008
        ):
            continue
        a, b = pts[0], pts[-1]
        line = dict(
            label=label,
            x1=float(a[0]),
            y1=float(a[1]),
            x2=float(b[0]),
            y2=float(b[1]),
            isCurve=len(pts) > 2,
        )
        if len(pts) > 2:
            pts = (
                cv2.approxPolyDP(
                    np.float32(pts * edges.size), max(1, min(edges.size) * 0.003), False
                ).reshape(-1, 2)
                / edges.size
            )
            line["curvePoints"] = pts.tolist()
        out.append(line)
    return out, [label for label in labels if label not in {l["label"] for l in out}]


def review_fit(rgb, result):
    """Choose among supported guide families using only inference evidence."""
    view = result["view"]
    if view == "cushion":
        guide = "bolster"
        routes, missing = fit_guide(rgb, result, guide)
        if not routes and result.get("activeTemplate") == "cw:CC-BE/cushion":
            guide = "boxed"
            routes, missing = fit_guide(rgb, result, guide)
    else:
        guide = {
            "front_standard": {"square": "square-front", "rolled": "rolled-front"}.get(
                result.get("armShape")
            ),
            "side": "square-side",
            "back": "square-back",
        }.get(view)
        if not guide:
            return None
        routes, missing = fit_guide(rgb, result, guide)
        if guide == "square-side" and not {"F3", "G1", "G2"}.issubset(
            l["label"] for l in routes
        ):
            return None
    if not routes:
        return None
    return guide, routes, missing


def routes_svg(routes):
    elements = []
    for line in routes:
        pts = line.get("curvePoints") or endpoints(line)
        d = "M " + " L ".join(f"{1000*x:.2f} {1000*y:.2f}" for x, y in pts)
        elements.append(
            f'<path id="m{line["label"]}cm" class="mos-line" d="{d}" fill="none" stroke="#006cda" stroke-width="2"/>'
        )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000">'
        + "".join(elements)
        + "</svg>"
    )
