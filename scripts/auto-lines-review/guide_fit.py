"""Image-supported tape routes for the reference guides in the review gallery.

Coordinates inside the fitter are normalized to the image. The caller supplies
the view. Guide selection uses model landmarks, arm style and image edges.
"""

import cv2
import numpy as np

from knife_edge import knife_edge_tapes
from cushion_span_contact import cushion_span_contacts
from l_chaise import l_chaise_tapes
from rounded_l_cushion import rounded_l_tapes
from short_back_side import short_back_side_tapes
from square_crown import square_crown
from square_hem_contact import blocked_square_hem
from square_hem_refine import refined_square_hem_path
from square_end_support import assess_square_c2
from square_apron_contact import blocked_square_apron
from square_shoulder import ambiguous_square_b2
from roll_tapes import roll_tapes
from rolled_welt import verify_transverse_welt
from rolled_waist import rolled_waist_width
from seat_back_corners import seat_back_corners
from cap_family_back import cap_family_back_crown
from cap_turns import rolled_base_turns
from paired_piping import upper_apron_contacts
from folded_hem import route_folded_hem
from generic_hem import background_conflicts, hem_conflict
from attached_arm import attached_pair, attached_width
from roll_outline import roll_outline
from rear_height_lip import validate_dependent_height
from rear_slice import rear_slice
from rear_rail import track_rear_rail
from rear_hem_junction import snap_straight_hem
from rear_width_contact import outside_rear_width
from rear_return_conflict import observe_return_conflict
from front_apron import apron_paths
from paired_roll import paired_roll_noses
from inner_arm import inner_arm_paths, refine_named_square_b2
from back_center_seam import center_seam_contradiction, register_center_seam
from front_backrest import backrest_slices
from front_frame_rail import withhold_frame_joint
from front_width_contact import stops_inside_raised_back
from vector_cap import registered_roll_base
from sloped_side import sloped_side_paths
from sloped_front_contact import sloped_front_contact
from under_roll import under_roll
from box_depth_station import describe_box_depth, guide_depth, SOURCE as BOX_DEPTH_SOURCE
from box_cushion import box_face_paths
from box_front_edge import box_front_edge_tapes
from cap_visibility import covered_cap_edge
from stable_cap_material import crosses_stable_material
from cap_contact import apron_piping, shared_lower_edge
from rounded_t_cushion import rounded_t_paths

GUIDES = {
    "square-front": ("front_standard", "A1 A2 A3 B1 B2 C1 C2 C3 C4 D"),
    "square-front-flush": ("front_standard", "A1 A2 A3 B1 B2 C1 C2 C4 D"),
    "sloped-front-sb": ("front_standard", "A1 A2 A3 A4 B1 B2 C1 C2 C3 C4 D E1 F1"),
    "sloped-front-hb": ("front_standard", "A1 A2 A3 B1 B2 C1 C2 C3 C4 D E1 E2"),
    "rolled-front": ("front_standard", "A1 A2 A3 B1 B2 C1 C2 C3 C4 C5 D E1"),
    "rolled-side": ("side", "F1 F2 F3 F4 G1 G2 G3 H1 H2 H3"),
    "sloped-side": ("side", "F2 G1 G2 G3 G4 H1 H2 H3 H4"),
    "square-side": ("side", "F1 F2 F3 F4 G1 G2 H1 H2 H3"),
    "square-back": ("back", "L1 L2 J1"),
    "boxed": ("cushion", "A B C D"),
    "bolster": ("cushion", "A B C D"),
    "rounded-t": ("cushion", "A B C D E F"),
}
SQUARE_FRONT_GUIDES = ("square-front", "square-front-flush")
SLOPED_FRONT_GUIDES = ("sloped-front-sb", "sloped-front-hb")
ALL_FRONT_GUIDES = (*SQUARE_FRONT_GUIDES, *SLOPED_FRONT_GUIDES, "rolled-front")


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
        self.luma = gray.astype(np.float32)
        corners = cv2.goodFeaturesToTrack(gray, 1200, 0.008, 3, blockSize=7)
        self.corners = corners[:, 0] if corners is not None else np.empty((0, 2))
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

    def junction(self, point, radius):
        for corner in self.corners:
            if np.linalg.norm(corner - point * self.size) <= radius:
                return corner / self.size
        return point

    def crease_ends(self, segment, radius):
        """Place each tape end where its axis crosses a coherent crease."""
        segment = np.asarray(segment) * self.size
        axis = segment[1] - segment[0]
        axis /= np.linalg.norm(axis)
        normal = np.array([-axis[1], axis[0]])
        shifts = np.arange(-radius, radius + 1)
        result = []
        for p in segment:
            grid = (
                p
                + shifts[None, :, None] * axis
                + np.arange(-3, 4)[:, None, None] * normal
            )

            def values(offset):
                return cv2.remap(
                    self.luma,
                    (grid + offset * axis).astype(np.float32),
                    None,
                    cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_REPLICATE,
                )

            strength = abs(values(2) - values(-2)).mean(axis=0)
            idx = np.argmax(strength - 0.35 * np.abs(shifts))
            if strength[idx] < 4:
                return None
            result.append((p + shifts[idx] * axis) / self.size)
        return np.array(result)

    def piping(self, seed, radius, inward=None):
        """Trace a narrow crease or piping. A one-sided silhouette step has
        little ridge response, even when it has the strongest gradient."""
        seed = np.asarray(seed) * self.size
        tangent = np.gradient(seed, axis=0)
        normal = tangent[:, [1, 0]] * [-1, 1]
        normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 0.001)
        if (
            inward is not None
            and np.mean(np.sum((inward * self.size - seed) * normal, axis=1)) < 0
        ):
            normal *= -1
        shifts = np.arange(-radius, radius + 1)
        probes = seed[:, None, :] + shifts[None, :, None] * normal[:, None, :]
        sample = lambda offset: cv2.remap(
            self.luma,
            (probes + offset * normal[:, None, :]).astype(np.float32),
            None,
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        middle = sample(0)
        # Blurred highlights and shadows on piping persist at multiple scales.
        ridge = np.zeros_like(middle)
        for step in (2, 4):
            left, right = sample(-step) - middle, sample(step) - middle
            ridge += np.maximum(
                np.minimum(left, right), np.minimum(-left, -right)
            ).clip(0, 18)
        # Following texture is expensive when the offset jumps between rows.
        bias = 0 if inward is None else min(4, radius / 3)
        costs = -np.minimum(12, ridge) + 0.13 * np.abs(shifts - bias)
        penalty = 0.95 * np.abs(shifts[:, None] - shifts)
        spacing = np.mean(np.linalg.norm(np.diff(seed, axis=0), axis=1))
        penalty[
            np.abs(shifts[:, None] - shifts) > max(1, int(np.ceil(0.45 * spacing)))
        ] = 1e5
        best = costs[0]
        history = []
        for row in costs[1:]:
            total = best[:, None] + penalty
            history.append(total.argmin(axis=0))
            best = row + total.min(axis=0)
        indices = [int(best.argmin())]
        for parent in reversed(history):
            indices.append(parent[indices[-1]])
        indices = indices[::-1]
        row = np.arange(len(indices))
        if np.mean(ridge[row, indices] > 2) < 0.56:
            return None
        offset = cv2.GaussianBlur(
            shifts[indices].astype(float).reshape(-1, 1), (1, 7), 1.5
        ).ravel()
        return (seed + offset[:, None] * normal) / self.size


def seam_panel(edges, corners, radii):
    """Trace the four seams, then meet neighboring traces at shared junctions."""
    center = np.mean(corners, axis=0)
    paths = []
    for i, r in enumerate(radii):
        seed = np.linspace(corners[i], corners[(i + 1) % 4], 80)
        path = edges.piping(seed, max(4, round(r * min(edges.size))), inward=center)
        if path is None:
            return None
        paths.append(path)
    joints = []
    for i, path in enumerate(paths):
        prev = paths[i - 1]
        # Use points just inside the rounded junction to estimate its crossing.
        joint = intersection([prev[-17], prev[-6]], [path[5], path[16]])
        if np.linalg.norm((joint - corners[i]) * edges.size) > 0.075 * min(edges.size):
            return None
        joints.append(edges.junction(joint, min(edges.size) * 0.009))
    for i, path in enumerate(paths):
        a, b = joints[i], joints[(i + 1) % 4]
        t = ((path - a) @ (b - a)) / np.dot(b - a, b - a)
        paths[i] = np.vstack((a, path[(t > 0.025) & (t < 0.975)], b))
    return paths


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
        # The detector's quadrilateral is usually on the outer silhouette.
        # Follow the inset piping and share each fitted junction between paths.
        panel = seam_panel(edges, np.array([*top, bottom[1], bottom[0]]), [0.024] * 4)
        if panel is None:
            return {}
        out["G1"], out["H1"], out["G2"], out["H2"] = (
            panel[0],
            panel[1],
            panel[2][::-1],
            panel[3][::-1],
        )
        if "F1" in out and "F3" in out:
            a, b = out["F3"]
            c, d = out["F4"][-1], out["F1"][0]
            cap_panel = seam_panel(
                edges,
                np.array([a + 0.12 * (d - a), b + 0.12 * (c - b), c, d]),
                [0.033, 0.032, 0.029, 0.032],
            )
        else:
            cap_panel = None
        for key in ("F3", "F4", "F1", "F2"):
            out.pop(key, None)
        if cap_panel is not None:
            out["F3"], out["F4"], out["F1"], out["F2"] = (
                cap_panel[0],
                cap_panel[1],
                cap_panel[2][::-1],
                cap_panel[3][::-1],
            )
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
            # Refine against the narrow piping on the cap itself. A simple
            # Canny distance also rewards the outer arm/background boundary.
            seam = edges.piping(seed, max(4, round(rx * edges.size[0] * 0.36)))
        if seam is not None:
            seam[0] = edges.junction(seam[0], 0.018 * min(edges.size))
            seam[-1] = edges.junction(seam[-1], 0.016 * min(edges.size))
            out["E1"] = seam
            crossings = [
                a + (b - a) * (cy - a[1]) / (b[1] - a[1])
                for a, b in zip(seam, seam[1:])
                if (a[1] < cy) != (b[1] < cy)
            ]
            if len(crossings) >= 2:
                out["C1"] = [crossings[0], crossings[-1]]
            if panel_edge is not None:
                x = span[:, 0].mean()
                hits = [
                    a + (b - a) * (x - a[0]) / (b[0] - a[0])
                    for a, b in zip(seam, seam[1:])
                    if (a[0] < x) != (b[0] < x)
                ]
                if hits:
                    crown = min(hits, key=lambda pt: pt[1])
                    out["C3"] = [
                        crown,
                        intersection([crown, crown + [0, 0.2]], panel_edge),
                    ]
        for label in ("A1", "A2", "C2", "D"):
            if label in out:
                ends = edges.crease_ends(
                    out[label], max(5, round(0.029 * min(edges.size)))
                )
                if ends is None:
                    del out[label]
                else:
                    out[label] = ends
        if "A2" in out:
            a = min(out["A2"], key=lambda pt: np.linalg.norm(pt - front_joint))
            observed = edges.closest(p["B1"], radius=0.032, angle=0.35)
            b = intersection(observed, seat_front) if observed is not None else None
            path = (
                edges.follow(np.linspace(a, b, 42), 6)
                if b is not None and np.linalg.norm(b - front_joint) < 0.055
                else None
            )
            if path is not None:
                path[0], path[-1] = a, b
                out["B1"] = path
            else:
                out.pop("B1", None)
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
    far_support, far, other = caps[1]
    if (
        support < 0.52
        or far_support < 0.40
        or np.max(np.abs(np.log(np.linalg.norm(basis,axis=1)/np.linalg.norm(other,axis=1)))) > np.log(1.6)
        or np.linalg.norm(far - near) < 1.5 * np.linalg.norm(basis, axis=1).max()
    ):
        return {}
    if np.dot(basis[0], far - near) < 0:
        basis[0] *= -1
    if np.dot(other[0], far - near) < 0:
        other[0] *= -1
    if np.dot(basis[1], other[1]) < 0:
        other[1] *= -1
    mid_basis = (basis + other) / 2
    direction = np.linalg.solve(mid_basis.T, far - near)
    phase = np.arctan2(direction[1], direction[0]) - np.pi / 2
    theta = phase + np.linspace(0, 2 * np.pi, 33)
    wrap = (near + far) / 2 + np.stack(
        (np.cos(theta), np.sin(theta)), axis=1
    ) @ mid_basis
    wrap[-1] = wrap[0]
    return {
        k: np.array(v) / edges.size
        for k, v in {
            "A": [near - basis[0], near + basis[0]],
            "B": [near - basis[1], near + basis[1]],
            "C": [near + basis[0], far + other[0]],
            "D": wrap,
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


def rear_panel_paths(lines, edges, detections):
    """Place L1 and L2 at the corners of one photographed rear face."""
    faces = sorted(
        (np.float32(poly).reshape(-1, 2) for cls, conf, poly in detections
         if cls == 4 and conf >= .35 and len(poly) >= 3),
        key=cv2.contourArea, reverse=True,
    )
    if not faces or (len(faces) > 1 and cv2.contourArea(faces[1]) > .12 * cv2.contourArea(faces[0])):
        return {}

    size = edges.size
    mask = np.zeros(edges.luma.shape, np.uint8)
    cv2.fillPoly(mask, [np.rint(faces[0]).astype(np.int32)], 1)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    face = max(contours, key=cv2.contourArea).reshape(-1, 2).astype(np.float32)
    height = np.ptp(face[:, 1])
    if height < .08 * size[1]:
        return {}

    # A clear upper rail can survive an obscured lower corner. Verify the older
    # fit against the top of this particular panel and its two descending walls.
    try:
        previous = frame_fit("square-back", lines, edges)
    except (KeyError, ValueError, np.linalg.LinAlgError):
        previous = {}
    paths = {}
    if "L1" in previous:
        rail = np.asarray(sorted(previous["L1"], key=lambda point: point[0]))
        if np.isfinite(rail).all() and rail.min() > 0 and rail.max() < 1:
            pts = np.linspace(*rail, 81)
            x, y = np.clip(np.rint(pts * size), 0, size - 1).astype(int).T
            near_top = np.abs(mask[:, x].argmax(axis=0) - y)
            walls = [np.flatnonzero(mask[min(size[1]-1, int(v+.09*height))]) for v in y[[0,-1]]]
            if (all(len(wall) for wall in walls)
                    and max(abs(walls[0][0]-x[0]), abs(walls[1][-1]-x[-1])) < .06*height
                    and np.quantile(near_top, .95) < .06*height
                    and min(edges.support(part) for part in np.array_split(pts, 12)) >= .85):
                paths["L1"] = rail

    hull = cv2.convexHull(face)
    corners = cv2.approxPolyDP(hull, .032 * cv2.arcLength(hull, True), True).reshape(-1, 2)
    if len(corners) != 4:
        return paths
    top, bottom = np.split(corners[np.argsort(corners[:, 1])], 2)
    corners = np.concatenate([top[np.argsort(top[:, 0])], bottom[np.argsort(-bottom[:, 0])]])
    height = bottom[:, 1].mean() - top[:, 1].mean()
    if height <= .08 * size[1]:
        return paths

    ring = []
    for a, b in zip(corners, np.roll(corners, -1, axis=0)):
        delta = b - a
        length = np.linalg.norm(delta)
        if length < 3:
            return paths
        unit = delta / length
        along = (face - a) @ unit / length
        offset = (face - a) @ np.array([-unit[1], unit[0]])
        near = face[(along > .03) & (along < .97) & (np.abs(offset) < .09 * height)]
        if len(near) < 6:
            return paths
        vx, vy, x, y = cv2.fitLine(near, cv2.DIST_HUBER, 0, .01, .01).ravel()
        axis, origin = np.array([vx, vy]), np.array([x, y])
        seed = np.array([origin + axis * ((point-origin) @ axis) for point in (a, b)])
        # Score whole edges. A strong short fragment alone cannot set a corner.
        limit = .075 * height
        shifts = np.linspace(-limit, limit, 19)
        offsets = np.array(np.meshgrid(shifts, shifts)).reshape(2, -1).T
        candidates = seed + offsets[:, :, None] * np.array([-vy, vx])
        probes = np.linspace(candidates[:, 0], candidates[:, 1], 73, axis=1)
        x, y = np.clip(np.rint(probes), 0, size-1).astype(int).transpose(2, 0, 1)
        cost = np.minimum(edges.distance[y, x] / max(1.5, .005*height), 5).mean(axis=1)
        cost += .4 * np.abs(offsets).mean(axis=1) / limit
        ring.append(candidates[cost.argmin()] / size)
    try:
        quad = np.array([intersection(ring[i-1], ring[i]) for i in range(4)])
    except (ValueError, np.linalg.LinAlgError):
        return paths
    if (quad.min() < .007 or quad.max() > .993
            or np.max(np.linalg.norm(quad * size - corners, axis=1)) > .25 * height):
        return paths

    # A notch between two separate back sections can disappear in the part
    # mask. Require the upper tape to have continuous local photo evidence.
    x, y = np.rint(np.linspace(quad[0], quad[1], 101)[8:-8] * size).astype(int).T
    if edges.distance[y, x].max() > max(3., .018*height):
        return paths

    deviations = []
    for a, b in zip(quad, np.roll(quad, -1, axis=0)):
        samples = np.linspace(a, b, 81)
        distance = [abs(cv2.pointPolygonTest(face, tuple(p), True)) for p in samples*size]
        deviations.append(np.quantile(distance, .95))
        if min(edges.support(group) for group in np.array_split(samples, 6)) < .52:
            return paths
    if max(deviations) > max(4, .09*height) or sum(d > max(4, .055*height) for d in deviations) > 1:
        return paths

    for label, route in (("L1", quad[[0, 1]]), ("L2", quad[[3, 2]])):
        if label in previous:
            old = np.array(sorted(previous[label], key=lambda point: point[0]))
            if np.max(np.linalg.norm((route-old)*size, axis=1)) <= .04*height:
                route = old
        paths[label] = route
    paths["J1"] = [paths[label].mean(axis=0) for label in ("L1", "L2")]
    return paths



def fit_guide(rgb, result, guide, part_mask=None, detections=()):
    if guide not in GUIDES or result["view"] != GUIDES[guide][0]:
        return None
    labels = GUIDES[guide][1].split()
    lines = {l["label"]: l for l in result["lines"]}
    edges = Edges(rgb)
    paths = {}
    partial_rear = {}
    try:
        if guide == "rounded-t":
            instances = result.get("cushionInstances", [])
            if len(instances) == 1:
                paths = rounded_t_paths(rgb, instances[0], lines, edges, detections)
        elif guide in ("boxed", "bolster"):
            instances = result.get("cushionInstances", [])
            if len(instances) == 1:
                paths = (
                    cylinder(rgb, instances[0]["bbox"], edges, part_mask)
                    if guide == "bolster"
                    else boxed(rgb, instances[0]["bbox"], lines, edges)
                )
        elif guide == "rolled-side":
            seam = under_roll(rgb, detections)
            if seam is not None:
                paths["G2"] = seam
        elif guide == "sloped-side":
            paths = sloped_side_paths(rgb, lines, detections, edges)
        elif guide == "square-back":
            paths = rear_panel_paths(lines, edges, detections)
            if "J1" not in paths:
                partial_rear = rear_slice(lines, edges, detections, paths, rgb)
                paths.update(partial_rear)
        else:
            paths = frame_fit(guide, lines, edges)
    except (KeyError, ValueError, cv2.error, np.linalg.LinAlgError):
        # A missing landmark cannot establish a named route.
        pass
    partial_box = guide == "boxed" and not paths and {"A", "B"} <= lines.keys()
    if partial_box:
        instances = result.get("cushionInstances", [])
        paired_box = len(instances) > 1 and all(i.get("svgCode") == "CC-BE" for i in instances)
        paths = box_face_paths(rgb, instances, endpoints(lines["A"]),
                               endpoints(lines["B"]), edges, detections, paired_box)
    out = []
    for label in labels:
        if label not in paths:
            continue
        pts = np.asarray(paths[label])
        wrap = guide == "bolster" and label == "D"
        if (
            not np.isfinite(pts).all()
            or pts.min() < 0
            or pts.max() > 1
            or (not wrap and np.linalg.norm(pts[-1] - pts[0]) < 0.008)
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
        if wrap:
            line.update(
                curvePoints=pts.tolist(),
                hiddenFrom=16,
                geometrySource="inferred cylinder wrap",
            )
        elif len(pts) > 2:
            pieces = [pts]
            if partial_box and label in ("A", "B") and "C" in paths:
                # Retain the established center sample when simplifying the two width rails.
                mid = len(pts)//2
                pieces = [pts[:mid+1], pts[mid:]]
            if label in partial_rear and label in ("L1", "L2") and "J1" in paths:
                # Retain the shared height endpoint when simplifying the piping.
                joint = paths["J1"][0 if label == "L1" else -1]
                i = np.searchsorted(pts[:, 0], joint[0])
                if 0 < i < len(pts):
                    pieces = [np.vstack((pts[:i], joint)), np.vstack((joint, pts[i:]))]
            fitted = [cv2.approxPolyDP(np.float32(piece * edges.size),
                      max(1, min(edges.size) * .003), False).reshape(-1, 2) / edges.size
                      for piece in pieces]
            pts = fitted[0] if len(fitted) == 1 else np.concatenate([fitted[0], fitted[1][1:]])
            line["curvePoints"] = pts.tolist()
        if guide == "sloped-side":
            line["geometrySource"] = (
                "side-face slice between photographed boundaries" if label in ("H2", "G2", "G3")
                else "photographed sloped side panel boundary"
            )
        if guide == "sloped-side" and label == "G2":
            line["geometrySource"] = "Guide spacing between the photographed side walls. The rear tape height is inferred."
        if guide == "rolled-side" and label == "G2":
            line["geometrySource"] = "Photographed seam beneath the arm roll, between the cap junction and rear wall."
        if label in partial_rear:
            line["geometrySource"] = (
                "rear face height between photographed lip and hem" if label=="J1"
                else "photographed rear panel edge between side-wall junctions"
            )
        if guide == "boxed" and label == "C":
            line["geometrySource"] = BOX_DEPTH_SOURCE
        if partial_box:
            line["geometrySource"] = {
                "A": "photographed rear edge of selected cushion",
                "B": "photographed front piping",
                "C": BOX_DEPTH_SOURCE,
                "D": "visible piping-to-bottom gusset corner",
            }[label]
        out.append(line)
    if guide == "boxed":
        named = {line["label"]: line for line in out}
        if {"A", "B", "C"} <= named.keys():
            rails = [np.asarray(named[key].get("curvePoints") or endpoints(named[key]).tolist()) * edges.size
                     for key in ("A", "B")]
            depth = guide_depth(*rails, rgb=rgb)
            if depth is None or covered_cap_edge(rgb, depth):
                out.remove(named["C"])
            else:
                rear, front = depth / edges.size
                named["C"].update(x1=rear[0], y1=rear[1], x2=front[0], y2=front[1])
                describe_box_depth(named["C"])
    if guide == "sloped-side":
        out = sloped_front_contact(rgb, out)
    return out, [label for label in labels if label not in {l["label"] for l in out}]


def fabric_edge(poly, edges, cushion):
    """Trace one complete visible edge between two turns of the part contour."""
    contour = poly.reshape(-1, 2)
    perimeter = cv2.arcLength(contour, True)
    corners = cv2.approxPolyDP(contour, perimeter * 0.022, True).reshape(-1, 2)
    if not 3 <= len(corners) <= 12:
        return None
    indices = sorted(np.argmin(np.linalg.norm(contour - point, axis=1)) for point in corners)
    center = (contour.min(axis=0) + contour.max(axis=0)) / 2
    height = max(1, np.ptp(contour[:, 1]))
    best, best_score = None, 0
    for i, start in enumerate(indices):
        stop = indices[(i + 1) % len(indices)]
        arc = contour[start:stop + 1] if stop > start else np.vstack((contour[start:], contour[:stop + 1]))
        distances = np.r_[0, np.cumsum(np.linalg.norm(np.diff(arc, axis=0), axis=1))]
        chord = np.linalg.norm(arc[0] - arc[-1])
        if chord < max(0.13 * edges.size.min(), 0.12 * perimeter) or distances[-1] > 1.27 * chord:
            continue
        if not cushion and (abs(arc[-1,0]-arc[0,0]) < 0.65*chord or np.mean(arc[:,1]) > center[1]-0.13*height):
            continue
        t = np.linspace(0, distances[-1], 48)
        seed = np.column_stack([np.interp(t, distances, arc[:,k]) for k in (0,1)])
        if np.any(seed < 4) or np.any(seed > edges.size-5):
            continue
        seed /= edges.size
        fitted = edges.follow(seed, max(3, round(edges.size.min()*0.009)))
        if fitted is None or any(edges.support(part)<0.72 for part in np.array_split(fitted,4)):
            continue
        score = chord * edges.support(seed)
        if score <= best_score:
            continue
        pts = cv2.approxPolyDP(np.float32(fitted * edges.size), max(1, edges.size.min()*0.002),False).reshape(-1,2)/edges.size
        if np.any(pts<0) or np.any(pts>1):
            continue
        best_score = score
        a,b=pts[[0,-1]]
        best=dict(label="Edge",x1=float(a[0]),y1=float(a[1]),x2=float(b[0]),y2=float(b[1]),isCurve=len(pts)>2,curvePoints=pts.tolist(),geometrySource="photograph edge along selected component")
    return best


def surface_spans(rgb, detections, classes, instances=None):
    """Measure two image-supported spans on one visible segmented component."""
    size = np.array([rgb.shape[1], rgb.shape[0]])
    choices = []
    clipped_choices = []
    for cls, confidence, poly in detections:
        if cls not in classes or confidence < 0.35 or len(poly) < 4:
            continue
        area = cv2.contourArea(poly)
        if area < 0.035 * size.prod():
            continue
        # YOLO represents disconnected islands as one polygon with a thin
        # bridge. Remove bridges before computing bounds or measuring spans.
        component = np.zeros(rgb.shape[:2], np.uint8)
        cv2.fillPoly(component, [np.int32(poly)], 1)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(5,5))
        component = cv2.morphologyEx(component,cv2.MORPH_OPEN,kernel)
        contours = cv2.findContours(component,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]
        if not contours:
            continue
        poly = max(contours,key=cv2.contourArea).reshape(-1,2)
        area = cv2.contourArea(poly)
        if area < 0.035 * size.prod():
            continue
        x, y, w, h = cv2.boundingRect(poly)
        if classes == (3,4):
            # Recover only a low hem on an unlabelled side panel. The top of
            # a back cushion above the foreground arm is also classed as body.
            foreground = [p for _,conf,p in detections if conf >= 0.35 and len(p)>=3]
            lowest = max(np.quantile(p[:,1],0.96) for p in foreground)
            if w < max(0.28*size[0],1.05*h) or y+h < lowest - 0.055*size[1]:
                continue
        if classes == (0,1) and w < 0.8*h:
            continue  # A narrow arm cap cannot establish the outer side span.
        if classes == (2,3) and cls == 3 and not instances:
            continue
        if instances:
            box = np.array([x,y,x+w,y+h]) / np.tile(size,2)
            if not any(np.max(np.abs(box - inst["bbox"])) < 0.09 for inst in instances):
                # Adjacent cushions can share a detector polygon. Restrict the
                # search to one classified instance and re-segment its fabric.
                for inst in instances:
                    lo,hi = np.rint(np.asarray(inst["bbox"]).reshape(2,2)*size).astype(int)
                    lo=np.maximum(lo,0)
                    hi=np.minimum(hi,size)
                    iw,ih=hi-lo
                    if min(iw,ih)<32 or iw*ih < 0.035*size.prod():
                        continue
                    region=component[lo[1]:hi[1],lo[0]:hi[0]]
                    if not (0.52 <= region.mean() and 0.12*area <= region.sum() < 0.88*area):
                        continue
                    clipped_choices.append((float(region.sum()*confidence),lo,hi,component))
                continue
        choices.append((area * confidence, poly))
    if not choices and clipped_choices:
        _,lo,hi,component=max(clipped_choices,key=lambda item:item[0])
        pad=np.maximum(5,np.rint((hi-lo)*0.07).astype(int))
        origin=np.maximum(0,lo-pad)
        end=np.minimum(size,hi+pad)
        crop=rgb[origin[1]:end[1],origin[0]:end[0]]
        local=np.full(crop.shape[:2],cv2.GC_BGD,np.uint8)
        a,b=lo-origin,hi-origin
        local[a[1]:b[1],a[0]:b[0]]=cv2.GC_PR_FGD
        local[component[origin[1]:end[1],origin[0]:end[0]]==0]=cv2.GC_BGD
        if np.any(local==cv2.GC_BGD) and np.any(local==cv2.GC_PR_FGD):
            cv2.grabCut(crop,local,None,None,None,3,cv2.GC_INIT_WITH_MASK)
            contours=cv2.findContours(local%2,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]
            if contours:
                part=max(contours,key=cv2.contourArea).reshape(-1,2)+origin
                if cv2.contourArea(part.astype(np.int32))>0.45*np.prod(hi-lo):
                    choices.append((1,part.astype(np.int32)))
    if not choices:
        return []
    poly = max(choices, key=lambda pair: pair[0])[1]
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(poly)], 1)
    hull = cv2.convexHull(poly)
    boundary = []
    edges = Edges(rgb)
    if classes in ((0,1),(2,3)):
        edge = fabric_edge(poly, edges, classes == (2,3))
        if edge:
            boundary.append(edge)
    if classes in ((0,1),(4,),(3,4)):
        # Follow the bottom of the owning panel where a long coherent hem
        # is visible. This also works for curved and non-rectangular sides.
        x,y,w,h = cv2.boundingRect(poly)
        xs = np.arange(x, x+w)
        ys = mask.shape[0]-1-np.argmax(mask[::-1,xs],axis=0)
        floor = np.quantile(ys,0.7)
        good = (ys > floor - 0.21*h) & (ys < size[1]-4) & (xs>3) & (xs<size[0]-4)
        sections = np.split(np.flatnonzero(good),np.flatnonzero(np.diff(np.flatnonzero(good))>1)+1)
        section = max(sections,key=len)
        if len(section)>0.68*w and w>0.2*size[0]:
            ii=section[np.linspace(1,len(section)-2,50).astype(int)]
            seed=np.column_stack([xs[ii],ys[ii]]) / size
            if np.max(np.abs(np.diff(ys[ii]))) < 0.12*h:
                path=edges.follow(seed,max(3,round(min(size)*0.008)))
                if path is not None and path.min()>=0 and path.max()<=1:
                    a,b=path[[0,-1]]
                    boundary.append(dict(label="Hem",x1=float(a[0]),y1=float(a[1]),x2=float(b[0]),y2=float(b[1]),isCurve=True,curvePoints=path[::3].tolist()+[b.tolist()],geometrySource="visible lower panel edge"))
    if classes == (3,4) or cv2.contourArea(poly) < 0.83 * cv2.contourArea(hull):
        return boundary
    quad = None
    for epsilon in (0.018, 0.025, 0.035, 0.045, 0.055):
        corners = cv2.approxPolyDP(hull, epsilon * cv2.arcLength(hull, True), True)
        if len(corners) == 4 and cv2.contourArea(corners) > 0.76 * cv2.contourArea(hull):
            quad = corners[:,0]
            break
    if quad is None:
        rect = cv2.minAreaRect(poly)
        if cv2.contourArea(poly) < 0.77 * np.prod(rect[1]):
            return boundary
        quad = cv2.boxPoints(rect)
    mid = (quad + np.roll(quad, -1, axis=0)) / 2
    axes = [mid[i+2] - mid[i] for i in range(2)]
    if classes == (2,3):
        axes.sort(key=np.linalg.norm,reverse=True)
    else:
        axes.sort(key=lambda v: abs(v[0])/np.linalg.norm(v), reverse=True)
    center = quad.mean(axis=0)
    out = boundary
    for label, axis in zip(("Span","Across"), axes):
        axis = axis / np.linalg.norm(axis)
        r = int(np.linalg.norm(size))
        points = np.rint(center + np.arange(-r,r+1)[:,None]*axis).astype(int)
        x,y = np.clip(points,0,size-1).T
        inside = mask[y,x].astype(bool) & (points == np.clip(points,0,size-1)).all(axis=1)
        if not inside[r]:
            continue
        i = r - np.argmax(~inside[r::-1]) + 1
        j = r + np.argmax(~inside[r:]) - 1
        if j-i < 0.12*size.min():
            continue
        ends = points[[i,j]]
        # An image boundary cannot locate a cut-off endpoint. Require a local
        # photograph edge at both observed mask crossings.
        if (ends < 3).any() or (ends > size-4).any():
            continue
        radius = max(3,round(size.min()*0.012))
        for k,(px,py) in enumerate(ends):
            offsets=np.arange(-radius,radius+1)
            probes=np.clip(np.rint(ends[k]+offsets[:,None]*axis).astype(int),0,size-1)
            dist=edges.distance[probes[:,1],probes[:,0]]
            best=np.argmin(dist+0.13*np.abs(offsets))
            if dist[best]>max(2,size.min()*0.004):
                break
            ends[k]=probes[best]
        else:
            corrected = False
            if classes == (2,3) and label == "Across":
                contacts = cushion_span_contacts(rgb, ends, instances)
                if contacts is None:
                    continue
                corrected = not np.array_equal(ends, contacts)
                ends = contacts
            a,b=ends/size
            line = dict(label=label,x1=float(a[0]),y1=float(a[1]),x2=float(b[0]),y2=float(b[1]),isCurve=False,geometrySource="visible component span")
            if corrected:
                line.update(faceOwner="cushion face", geometrySource="Measure across the cushion between its two cloth boundaries.",
                            physicalLandmarks=[dict(feature="cushion cloth boundary", point=tip.tolist()) for tip in (a,b)])
            out.append(line)
    return out


def square_cap_height(rgb, detections, crown, seat_junction=None):
    """Trace the outside of the same arm from its C1 crown to its lower corner."""
    size = np.array([rgb.shape[1], rgb.shape[0]])
    crown = endpoints(crown) * size
    left = crown[:, 0].mean() < size[0] / 2
    anchor = crown[np.argmin(crown[:, 0]) if left else np.argmax(crown[:, 0])]
    width = np.linalg.norm(crown[1] - crown[0])
    arms = [(cv2.pointPolygonTest(poly, tuple(anchor), True), poly)
            for cls, confidence, poly in detections if cls in (0, 1) and confidence >= 0.45]
    if not arms or width < 4:
        return None
    distance, poly = max(arms, key=lambda item: item[0])
    if distance < -max(4, width * 0.15):
        return None
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(poly)], 1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    y0 = int(round(anchor[1]))
    boundary = []
    for y in range(y0, size[1]):
        row = np.flatnonzero(mask[y])
        if len(row) < max(3, width * 0.28):
            break
        x = row[0] if left else row[-1]
        if x <= 1 or x >= size[0] - 2:
            return None
        boundary.append((x, y))
    if len(boundary) < max(width * 0.7, size[1] * 0.07):
        return None
    contour = np.asarray(boundary)
    if np.linalg.norm(contour[0]-anchor) > max(4, width * 0.22):
        return None
    # Stop at the turn onto the bottom hem. Rounded mask corners otherwise
    # cause the path to double back along the foot of the cap.
    keep = np.arange(len(contour)) < int(len(contour)*0.88)
    slope, intercept = np.polyfit(contour[keep,1],contour[keep,0],1)
    residual = np.abs(contour[:,0] - (slope * contour[:,1]+intercept))
    tolerance = max(3, 0.10 * width)
    if abs(slope) > 0.8 or np.quantile(residual[keep], 0.9) > tolerance:
        return None
    end = np.flatnonzero((~keep) & (residual > tolerance))
    if len(end):
        contour = contour[:end[0]]
    edges = Edges(rgb)
    # Integrated upholstery can be split into arm and base detections along
    # a continuous outside edge. Require a connected, collinear continuation
    # in a base polygon and photo support along its whole length.
    last_y = int(contour[-1, 1])
    possible_extension = False
    extensions = []
    for cls, confidence, base in detections:
        if cls != 3 or confidence < 0.6:
            continue
        base_mask = np.zeros_like(mask)
        cv2.fillPoly(base_mask, [np.int32(base)], 1)
        continuation = []
        for y in range(last_y + 1, size[1]-2):
            row = np.flatnonzero(base_mask[y])
            if len(row) < width or abs((row[0] if left else row[-1])-(slope*y+intercept)) > max(tolerance,0.28*width):
                break
            continuation.append((row[0] if left else row[-1], y))
        if len(continuation) < max(width*0.55, 0.04*size[1]):
            continue
        possible_extension = True
        extension = np.asarray(continuation)
        probe = np.linspace(contour[-1],extension[-1],32)/size
        followed = edges.follow(probe, max(3,round(size.min()*0.007)))
        if followed is not None and all(edges.support(part)>0.8 for part in np.array_split(followed,4)):
            extensions.append(followed[1:]*size)
    if extensions:
        contour = np.vstack((contour, max(extensions,key=len)))
    seam_y = None
    if seat_junction is not None:
        # The seat junction supplies a search band only. Look for a continuous
        # dark groove *across the cap* before stopping at the apron or skirt.
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(float)
        delta = max(2, round(size.min()*0.006))
        gray = cv2.GaussianBlur(gray,(0,0),max(0.6,delta/4))
        along = np.linspace(0.12*width,0.82*width,28) * (1 if left else -1)
        slopes = np.linspace(-0.32,0.32,19)[:,None]
        junction_y = max(seat_junction["y1"],seat_junction["y2"])*size[1]
        best_score, seam_y = 7.0, None
        for y in np.arange(max(y0+0.5*width,junction_y-0.22*width),
                           min(contour[-1,1]-0.2*width,junction_y+0.22*width),
                           max(1,delta/3)):
            xs=np.clip(np.rint(slope*y+intercept+along).astype(int),0,size[0]-1)
            ys=np.clip(np.rint(y+slopes*along).astype(int),delta,size[1]-delta-1)
            groove=(gray[ys-delta,xs]+gray[ys+delta,xs])*0.5-gray[ys,xs]
            score=np.max(np.quantile(groove,0.25,axis=1))
            if score>best_score:
                best_score,seam_y=score,y
        if seam_y is not None:
            contour=contour[contour[:,1]<=seam_y]
    # A split between two detector masks is not a tape endpoint. If the
    # longer edge loses its photo support, only a visible cross-seam can
    # establish a shorter route to a skirt or apron.
    if possible_extension and not extensions and seam_y is None:
        return None
    seed = contour[np.linspace(0,len(contour)-1,40).astype(int)] / size
    fitted = edges.follow(seed, max(3,round(0.007 * size.min())))
    if fitted is None or any(edges.support(part)<0.72 for part in np.array_split(fitted,4)):
        return None
    points = cv2.approxPolyDP(np.float32(fitted*size),max(1,0.002*size.min()),False).reshape(-1,2)/size
    a,b = points[[0,-1]]
    return dict(label="C2", x1=float(a[0]), y1=float(a[1]), x2=float(b[0]), y2=float(b[1]),
                isCurve=len(points)>2, curvePoints=points.tolist(), geometrySource="outside front cap edge")


def rolled_cap_width(rgb, detections, lines):
    """Find an observed transverse seam between the two walls of the arm stem."""
    if not all(k in lines for k in ("C1", "C3", "B1")):
        return None
    edges = Edges(rgb)
    size = edges.size
    rail = endpoints(lines["C3"]) * size
    rail = rail[np.argsort(rail[:, 0])]
    width = rail[1, 0] - rail[0, 0]
    if width < .018 * size[0] or abs(rail[1, 1]-rail[0, 1]) > .7 * width:
        return None
    crown = tuple(endpoints(lines["C1"]).mean(axis=0) * size)
    arms = [poly for cls, conf, poly in detections if cls in (0, 1) and conf >= .45]
    if not arms or not len(edges.lines):
        return None
    owner = max(arms, key=lambda poly: cv2.pointPolygonTest(poly, crown, True))
    tolerance = max(3, .06*width)
    if cv2.pointPolygonTest(owner, crown, True) < -tolerance:
        return None

    segments = np.asarray(edges.lines)*size
    delta = segments[:, 1]-segments[:, 0]
    mid = segments.mean(axis=1)
    walls = segments[(abs(delta[:, 0]) < .6*abs(delta[:, 1])) & (abs(delta[:, 1]) > .16*width)
                    & (abs(mid[:, 0]-rail[:, 0].mean()) < 1.2*width)]
    seams = segments[(abs(delta[:, 1]) < .24*abs(delta[:, 0])) & (abs(delta[:, 0]) > .30*width)
                    & (abs(mid[:, 1]-rail[:, 1].mean()) < .52*width)]
    best, best_score = None, np.inf
    for seam in seams:
        limits = np.sort(seam[:, 0])
        if min(limits[1], rail[1, 0])-max(limits[0], rail[0, 0]) <= 0:
            continue
        choices = [[], []]
        for wall in walls:
            junction = intersection(seam, wall)
            hi, lo = wall[np.argsort(wall[:, 1])]
            gap = max(0, junction[1]-lo[1])/width
            if gap > .55 or lo[1] > junction[1]+1.45*width or hi[1] > junction[1]-.12*width:
                continue
            for i, point in enumerate(rail):
                dx = abs(point[0]-junction[0])/width
                if dx <= .31:
                    choices[i].append((dx+.45*gap, junction))
        for s1, a in choices[0]:
            for s2, b in choices[1]:
                length = b[0]-a[0]
                if not .52*width < length < 1.45*width:
                    continue
                overlap = max(0, min(limits[1], b[0])-max(limits[0], a[0])) / length
                if overlap < .52:
                    continue
                points = np.linspace(a, b, 41)
                if points.min() < 0 or (points/size).max() >= 1:
                    continue
                x, y = np.clip(np.rint(points), 0, size-1).astype(int).T
                distance = edges.distance[y, x]
                if distance.mean() > max(1.7, .021*width) or distance.max() > max(4, .075*width):
                    continue
                if any(cv2.pointPolygonTest(owner, tuple(p), True) < -tolerance for p in points):
                    continue
                score = (s1+s2+.30*(1-overlap)+.30*abs(points[:, 1].mean()-rail[:, 1].mean())/width
                         +.25*distance.mean()/max(1., .02*width))
                if score < best_score:
                    best, best_score = np.array([a, b])/size, score
    if best is None:
        return None
    (x1, y1), (x2, y2) = best.tolist()
    return dict(label="C2", x1=x1, y1=y1, x2=x2, y2=y2, isCurve=False,
                geometrySource="transverse seam between rolled arm stem edges")



def rolled_panel_contact(rgb, detections, raw):
    """Recover a rolled stem where it meets or shares piping with the seat base."""
    if not all(k in raw for k in ("C1", "C3", "B1", "A4")):
        return None
    size = np.array(rgb.shape[:2][::-1])
    crown = endpoints(raw["C1"]).mean(axis=0) * size
    arms = [poly for cls, conf, poly in detections if cls in (0, 1) and conf >= .45]
    if not arms:
        return None
    owner = max(arms, key=lambda poly: cv2.pointPolygonTest(poly, tuple(crown), True))
    if cv2.pointPolygonTest(owner, tuple(crown), True) < -.014 * size.min():
        return None

    arm = np.zeros(rgb.shape[:2], np.uint8)
    apron = np.zeros_like(arm)
    seat = np.zeros_like(arm)
    cv2.fillPoly(arm, [np.int32(owner)], 1)
    for cls, conf, poly in detections:
        if cls in (2, 3) and conf >= .30:
            cv2.fillPoly(seat, [np.int32(poly)], 1)
            if cls == 3 and conf >= .32:
                cv2.fillPoly(apron, [np.int32(poly)], 1)
    if not seat.any():
        return None
    rail = endpoints(raw["C3"]) * size
    mirror = crown[0] > size[0]/2
    if mirror:
        rgb, arm, apron, seat = (np.ascontiguousarray(a[:, ::-1]) for a in (rgb, arm, apron, seat))
        rail[:, 0] = size[0]-1-rail[:, 0]
    x, _, width, _ = cv2.boundingRect(arm)
    if x < .008*size[0] or x+width > .65*size[0] or not .024*size[0] < np.ptp(rail[:, 0]) < .20*size[0]:
        return None
    edges = Edges(rgb)
    if not len(edges.lines):
        return None
    path = shared_lower_edge(edges, arm, seat, rail, rgb)
    source = "cap edge in contact with adjoining seat panel"
    if path is None and apron.any():
        path = apron_piping(edges, arm, apron, rail)
        source = "apron piping between photographed stem walls"
    if path is None:
        return None
    path = np.asarray(path, dtype=float)
    if mirror:
        path[:, 0] = size[0]-1-path[:, 0]
    path /= size
    if not np.isfinite(path).all() or path.min() < 0 or path.max() > 1 or len(path) < 2:
        return None
    (x1, y1), (x2, y2) = path[[0, -1]].tolist()
    line = dict(label="C2", x1=x1, y1=y1, x2=x2, y2=y2, isCurve=len(path)>2, geometrySource=source)
    if line["isCurve"]:
        line["curvePoints"] = path.tolist()
    return line



def refine_panel_width(rgb, proposal):
    size = np.array(rgb.shape[1::-1])
    path = np.array(proposal.get("curvePoints") or endpoints(proposal)) * size
    mirror = path[:, 0].mean() > size[0] / 2
    if mirror:
        path[:, 0] = size[0] - 1 - path[:, 0]
        rgb = np.ascontiguousarray(rgb[:, ::-1])
    gap = None
    if proposal["geometrySource"] == "apron piping between photographed stem walls":
        points = upper_apron_contacts(rgb, path)
        method = "paired-apron-piping"
        instruction = "Follow the upper piping from the outside cap wall to the upright where the apron begins."
        ends = ("outer cap wall meets upper cord", "inner upright meets upper cord")
    else:
        turned, points, gap = route_folded_hem(rgb, path)
        if not turned:
            return proposal
        method = "folded-cap-hem"
        instruction = "Follow the lower cap crease from the outer wall to the pinched corner where the hem turns up."
        ends = ("outer wall meets transverse hem", "transverse hem turns up at inner fold")
    if points is None:
        return None
    if mirror:
        points[:, 0] = size[0] - 1 - points[:, 0]
    points /= size
    a, b = points[[0, -1]].tolist()
    route = dict(label="C2", x1=a[0], y1=a[1], x2=b[0], y2=b[1], isCurve=len(points) > 2,
                 faceOwner=("right" if mirror else "left") + " front arm cap",
                 geometryEvidence=dict(method=method, workingSize=size.tolist()), geometrySource=instruction,
                 physicalLandmarks=[dict(feature=feature, point=point) for feature, point in zip(ends, (a, b))])
    if route["isCurve"]:
        route["curvePoints"] = points.tolist()
    if gap is not None:
        route["unresolvedEvidence"] = gap
    return route


def fit_box_instances(rgb, result, detections, members):
    instances = result.get("cushionInstances", [])
    if len(instances) < 2 or any(i.get("svgCode") != "CC-BE" for i in instances):
        return None
    if not members or len(members) != len(instances):
        return None
    routes, missing = [], []
    boxes = [np.reshape(i["bbox"], (2, 2)) for i in instances]
    for i, (instance, box, member) in enumerate(zip(instances, boxes, members)):
        if instance["index"] != i or member["index"] != i:
            return None
        for other in boxes[:i]:
            overlap = np.maximum(
                0, np.minimum(box[1], other[1]) - np.maximum(box[0], other[0])
            )
            if np.prod(overlap) > 0.08 * min(
                np.prod(box[1] - box[0]), np.prod(other[1] - other[0])
            ):
                return None
        seed = next((line for line in member["lines"] if line["label"] == "A"), None)
        if seed is None:
            missing.extend(f"{label}{i + 1}" for label in "ABCD")
            continue
        center = endpoints(seed).mean(axis=0)
        if np.any(center < box[0] - 0.03) or np.any(center > box[1] + 0.03):
            return None
        fitted, absent = fit_guide(
            rgb, dict(result, lines=member["lines"]), "boxed", detections=detections
        )
        for line in fitted:
            label = line["label"]
            routes.append(
                dict(line, label=f"{label}{i + 1}", baseLabel=label, cushionIndex=i)
            )
        missing.extend(f"{label}{i + 1}" for label in absent)
    return ("boxed", routes, missing) if routes else None


def _check_upper_rear_width(rgb, fit):
    """Check the upper width and any height that inherits its midpoint."""
    if not fit or fit[0] != "square-back":
        return fit
    guide, routes, missing = fit
    by_label = {route["label"]: route for route in routes}
    if "L1" not in by_label:
        return fit
    size = np.array(rgb.shape[1::-1])

    def corners(route):
        points = np.asarray(route.get("curvePoints") or endpoints(route))
        return points[[0, -1]] * size

    hem = corners(by_label["L2"]) if "L2" in by_label else None
    if not outside_rear_width(rgb, corners(by_label["L1"]), hem):
        return fit
    retained = [route for route in routes if route["label"] != "L1"]
    unresolved = ["L1", *missing]
    if "J1" in by_label:
        height = validate_dependent_height(rgb, by_label["J1"], by_label["L1"])
        if height is None:
            retained = [route for route in retained if route["label"] != "J1"]
            unresolved.append("J1")
        elif height is not by_label["J1"]:
            retained = [height if route["label"] == "J1" else route for route in retained]
    return guide, retained, unresolved


def finalize_rear_width(rgb, fit, fit_evidence=None):
    fit = _check_upper_rear_width(rgb, fit)
    if not fit or fit[0] != "square-back":
        return fit
    guide, routes, missing = fit
    by_label = {line["label"]: line for line in routes}
    lower = by_label.get("L2")
    conflict = observe_return_conflict(rgb, lower, by_label.get("L1"))
    if not conflict:
        snapped = snap_straight_hem(rgb, lower)
        if snapped is lower and lower is not None:
            candidate = track_rear_rail(rgb, lower)
            if candidate is not lower and not observe_return_conflict(rgb, candidate, by_label.get("L1")):
                snapped = candidate
        if snapped is lower:
            return fit
        return guide, [snapped if line is lower else line for line in routes], missing
    if fit_evidence is not None:
        fit_evidence["unresolvedRearWidth"] = dict(conflict, rejectedLine=lower)
    return guide, [line for line in routes if line["label"] != "L2"], list(dict.fromkeys([*missing, "L2"]))


def review_fit(rgb, result, detections=(), vector_faces=None, cushion_members=None, backrest_face=None,
               *, defer_rear_width=False, fit_evidence=None, face_predictor=None, show_arm_owners=None):
    """Choose among supported guide families using only inference evidence."""
    view = result["view"]
    side_hem = None
    observed_roll = False
    confirmed_waist = None
    attached = None
    detached = []
    if view == "front_standard":
        deck = next((line for line in result["lines"] if line["label"] == "A4"), None)
        if deck is not None:
            deck_ends = endpoints(deck)*np.array(rgb.shape[1::-1])
            owners = attached_pair(rgb.shape, detections, deck_ends)
            if owners is not None:
                selected, detached = owners
                attached = [detections[i][2] for i in selected]
                if detached:
                    if show_arm_owners is not None:
                        show_arm_owners(detections, selected, detached)
                    detections = [d for i,d in enumerate(detections) if d[0] not in (0,1) or i in selected]
                if fit_evidence is not None:
                    fit_evidence["frontArmOwnership"] = dict(attached=selected, detached=detached)
    if view == "side" and result.get("activeTemplate") == "cw:CS1L-SA-SB/side":
        short_back = short_back_side_tapes(rgb, result, detections)
        if short_back:
            return short_back
    if view == "cushion":
        instances = result.get("cushionInstances", [])
        shapes = {instance.get("svgCode") for instance in instances}
        if "CC-BE" in shapes and len(shapes) > 1:
            boxed = box_front_edge_tapes(
                rgb, result, detections, cushion_members or (), edges=lambda: Edges(rgb)
            )
            if boxed is not None:
                return boxed
            # The generic fallback also uses GrabCut. Start it from its original
            # seed after the separate boxed-seat fit consumes OpenCV RNG state.
            cv2.setRNGSeed(0)
        if shapes.intersection(("CC-L","CC-RL")):
            rounded = rounded_l_tapes(rgb, result, detections)
            if rounded is not None:
                return rounded
            cv2.setRNGSeed(0)
        if result.get("activeTemplate") == "cw:CC-L/cushion":
            chaise = l_chaise_tapes(rgb, result, detections)
            if chaise:
                return chaise
        if result.get("activeTemplate") == "cw:CC-KE/cushion":
            pillows = knife_edge_tapes(rgb, result, detections)
            if pillows:
                return pillows
        if result.get("activeTemplate") == "cw:CC-BE/cushion" and cushion_members:
            group = fit_box_instances(rgb, result, detections, cushion_members)
            if group:
                return group
        guide = "rounded-t" if result.get("activeTemplate") == "cw:CC-RT/cushion" else "bolster"
        routes, missing = fit_guide(rgb, result, guide, detections=detections)
        if not routes and result.get("activeTemplate") == "cw:CC-BE/cushion":
            guide = "boxed"
            routes, missing = fit_guide(rgb, result, guide, detections=detections)
    else:
        guide = {
            "front_standard": {"square": "square-front", "rolled": "rolled-front"}.get(
                result.get("armShape")
            ),
            "side": {
                "cw:CS1L-RA-HB/side": "rolled-side",
                "cw:CS3B-SLA-SB/side": "sloped-side",
            }.get(result.get("activeTemplate"), "square-side"),
            "back": "square-back",
        }.get(view)
        if guide == "square-front" and paired_roll_noses(rgb, detections):
            guide = "rolled-front"
            observed_roll = True
            if fit_evidence is not None:
                fit_evidence["frontArmFamilyDecision"] = "paired-roll-noses"
        elif guide == "rolled-front":
            raw = {line["label"]: line for line in result["lines"]}
            if all(k in raw for k in ("C1","C3","B1")):
                # A straight crown, a transverse base-width observation and
                # a continuous outside cap edge together support the square
                # guide. A detached pillow arm may supply only the first two.
                size = np.array([rgb.shape[1],rgb.shape[0]])
                crown = np.diff(endpoints(raw["C1"])*size,axis=0)[0]
                base = np.diff(endpoints(raw["C3"])*size,axis=0)[0]
                if abs(crown[1]) < 0.22*abs(crown[0]) and abs(base[1]) < 0.25*abs(base[0]):
                    if square_cap_height(rgb,detections,raw["C1"],raw["B1"]) is not None:
                        guide = "square-front"
        if guide == "square-front":
            style = result.get("styleProbs", {}).get("arm_style", {})
            confirmed_waist = rolled_waist_width(rgb, detections, style, multiscale=True)
            if confirmed_waist is not None:
                guide = "rolled-front"
                if fit_evidence is not None:
                    fit_evidence["frontArmFamilyDecision"] = "paired-cap-creases"
        if not guide:
            routes = []
        else:
            routes, missing = fit_guide(rgb, result, guide, detections=detections)
        if guide == "square-side" and not {"F3", "G1", "G2"}.issubset(
            l["label"] for l in routes
        ):
            # A far arm can supply a convincing but incorrect upper rail.
            # The lower edge can still have independent photographic support.
            bottom = next((l for l in routes if l["label"] == "G2"), None)
            if bottom:
                edges = Edges(rgb)
                vertices = np.asarray(bottom.get("curvePoints") or endpoints(bottom))
                samples = np.concatenate([np.linspace(a,b,12) for a,b in zip(vertices,vertices[1:])])
                if edges.support(samples) >= 0.80:
                    side_hem = dict(bottom,label="Hem",geometrySource="visible lower panel edge")
            routes = []
        if view == "side" and not routes and guide != "rolled-side":
            rolled, unresolved = fit_guide(rgb, result, "rolled-side", detections=detections)
            if rolled:
                guide, routes, missing = "rolled-side", rolled, unresolved
    if routes and view == "front_standard" and detections:
        size = np.array([rgb.shape[1],rgb.shape[0]])
        kept = []
        for line in routes:
            arm = line["label"] in ("B1","B2","C1","C2","C3","E1")
            allowed = [p for c,conf,p in detections if conf >= 0.22 and (not arm or c in (0,1))]
            pts = np.array(line.get("curvePoints") or endpoints(line)) * size
            samples = np.concatenate([np.linspace(a,b,16) for a,b in zip(pts,pts[1:])])
            tol = 0.016 * size.min()
            inside = [any(cv2.pointPolygonTest(poly,tuple(point),True)>=-tol for poly in allowed) for point in samples]
            if np.mean(inside)>=0.96 and inside[0] and inside[-1]:
                kept.append(line)
            else:
                missing.append(line["label"])
        routes = kept
        if guide == "square-front":
            crown = next((l for l in routes if l["label"]=="C1"),None)
            junction = next((l for l in routes if l["label"]=="C2"),None)
            routes = [l for l in routes if l["label"]!="C2"]
            height = square_cap_height(rgb,detections,crown,junction) if crown else None
            missing = [label for label in missing if label!="C2"]
            if height is None:
                missing.append("C2")
            else:
                routes.append(height)
    cap_search_seed = None
    if guide == "rolled-front" and routes:
        evidence = {line["label"] for line in routes}
        routes = [line for line in routes if line["label"] != "C2"]
        missing = [label for label in missing if label != "C2"]
        raw = {line["label"]: line for line in result["lines"]}
        width = None
        if {"C1", "C3", "B1"} <= evidence:
            width = rolled_cap_width(rgb, detections, raw)
        if width is None and "B1" in evidence:
            width = rolled_panel_contact(rgb, detections, raw)
        if width is None and vector_faces:
            width = registered_roll_base(vector_faces, raw.get("C1"), Edges(rgb), detections)
        if width and width.get("geometrySource") in ("apron piping between photographed stem walls",
                                                    "cap edge in contact with adjoining seat panel"):
            proposal = width
            width = refine_panel_width(rgb, proposal)
            if width is not proposal:
                cap_search_seed = proposal
        if width and width.get("geometrySource") == "transverse seam between rolled arm stem edges":
            size = np.array(rgb.shape[1::-1])
            status, welt = verify_transverse_welt(rgb, endpoints(width) * size)
            method = "rolled-cap-welt"
            if status == "unchanged":
                cap_search_seed = width
                welt = rolled_base_turns(rgb, endpoints(width) * size)
                status = "two visible seam turns" if welt is not None else "unresolved"
                method = "rolled-cap-turns"
            if fit_evidence is not None:
                fit_evidence["rolledC2WeltCheck"] = status
            if status == "unresolved":
                width = None
            elif welt is not None:
                points = welt / size
                a, b = points[[0, -1]].tolist()
                side = "left" if points[:, 0].mean() < .5 else "right"
                walls = ("outer", "inner") if side == "left" else ("inner", "outer")
                width = dict(label="C2", x1=a[0], y1=a[1], x2=b[0], y2=b[1],
                             isCurve=True, curvePoints=points.tolist(), faceOwner=f"{side} front arm cap",
                             geometryEvidence=dict(method=method, workingSize=size.tolist()),
                             geometrySource=f"Follow the welt at the base of the {side} rolled cap between its two upright seams.",
                             physicalLandmarks=[dict(feature=f"{wall} upright meets transverse welt", point=point)
                                                for wall, point in zip(walls, (a, b))])
        if width is None:
            missing.append("C2")
        else:
            routes.append(width)
    if guide in ("rolled-front", "square-front") and routes:
        kept = {line["label"]: line for line in routes}
        base = kept.get("C2")
        if base:
            cap_route_px = np.asarray(base.get("curvePoints") or endpoints(base)) * np.array(rgb.shape[1::-1])
            if covered_cap_edge(rgb, cap_route_px) or crosses_stable_material(rgb, cap_route_px):
                kept.pop("C2")
                base = None
        crown = next((l for l in result["lines"] if l["label"] == "C1"), None)
        # The cap proposal locates the search region for neighboring tapes.
        # Moving a C2 tip must not shift the crop used to measure the roll crown.
        selected_cap = base
        if base is not None and cap_search_seed is not None:
            base = kept["C2"] = cap_search_seed
        checked = {}
        if guide == "square-front":
            labels = ("C1",)
            if base and kept.get("C1"):
                path = square_crown(rgb, detections, kept["C1"], base)
                if path is not None:
                    checked["C1"] = path
            source = "transverse cap piping at the inner upright wall"
        else:
            labels = ("C1", "C3", "E1")
            if base and crown:
                checked = roll_tapes(rgb, detections, crown, base)
                if "C1" in checked and "C3" in checked:
                    outline = roll_outline(Edges(rgb), detections, checked, base, kept.get("B1") or raw.get("B1"))
                    if outline is not None:
                        checked["E1"] = outline
            source = "photographed front roll and stem contact"
            if base and base.get("geometrySource", "").startswith("Baidu"):
                source = "Baidu cap registered to the photograph and upper piping"
        for label in labels:
            kept.pop(label, None)
            path = checked.get(label)
            if path is None:
                continue
            a, b = path[[0, -1]]
            line = dict(label=label, x1=a[0], y1=a[1], x2=b[0], y2=b[1],
                        isCurve=len(path)>2, geometrySource=source)
            if label == "E1":
                line["geometrySource"] = source + " with continuous piping to the inner junction"
            if len(path)>2:
                line["curvePoints"] = path.tolist()
            kept[label] = line
        for label in ("B1", "B2"):
            kept.pop(label, None)
        if detections:
            edges = Edges(rgb)
            if confirmed_waist is not None and "A2" in kept:
                seat = seat_back_corners(rgb, kept.pop("A2"))
                if seat is not None:
                    seat["geometrySource"] = "Follow the back-to-seat crease between its two junctions with the inner arms."
                    kept["A2"] = seat
            slices = backrest_slices(edges, detections, kept.get("A2"), vector_faces, backrest_face)
            for label in ("A1", "A3"):
                kept.pop(label, None)
            if slices is None:
                kept.pop("A2", None)
            for label, (path, source) in (slices or {}).items():
                a, b = path
                kept[label] = dict(label=label, x1=a[0], y1=a[1], x2=b[0], y2=b[1],
                                   isCurve=False, geometrySource=source)
            if confirmed_waist is not None and "A3" in kept:
                height = kept.pop("A3")
                crown_y = cap_family_back_crown(rgb, height)
                seat = kept.get("A2")
                if crown_y is not None and seat is not None:
                    a, b = sorted(endpoints(seat), key=lambda p: p[0])
                    if a[0] <= height["x2"] <= b[0]:
                        seat_y = float(np.interp(height["x2"], [a[0], b[0]], [a[1], b[1]]))
                        kept["A3"] = dict(height, y1=crown_y, y2=seat_y,
                                          geometrySource="From the photographed upper back edge to the back-to-seat crease.",
                                          geometryEvidence=dict(method="room-to-fabric-crown"))
            raw = {line["label"]: line for line in result["lines"]}
            kept.update(inner_arm_paths(edges, detections, raw, kept, guide))
            if observed_roll:
                # Refit the shared width from the apron edges without reusing a square-guide tape.
                independent = apron_paths(rgb, edges, detections, raw, {}, guide, observed_arm_caps=True)
                apron = {"D": independent["D"]} if "D" in independent else {}
            else:
                apron = apron_paths(rgb, edges, detections, raw, kept, guide,
                                    observed_arm_caps=bool(detached))
        else:
            apron = {}
        kept.pop("D", None)
        kept.pop("C4" if guide == "square-front" else "C5", None)
        kept.update(apron)
        # Reject the lower endpoint independently. The visible cap still identifies
        # the arm for the neighboring face and apron fits above.
        if guide == "square-front" and base:
            cap_top = kept.get("C1") or crown
            if cap_top:
                first, last = endpoints(cap_top) * np.array(rgb.shape[1::-1])
                crown_width_px = np.linalg.norm(last - first)
                if (blocked_square_hem(rgb, cap_route_px, crown_width_px)
                        or blocked_square_apron(rgb, cap_route_px, crown_width_px, detections)):
                    kept.pop("C2")
        sloped_guide = None
        if guide == "square-front" and "B1" in kept and "B2" in kept:
            # A rising crest and the sloped guide's lower depth section can share
            # a front endpoint. Make naming decisions after dependent tape fits.
            size = np.array(rgb.shape[1::-1])
            deck, crest = (np.asarray(kept[key].get("curvePoints") or endpoints(kept[key])) * size
                           for key in ("B1", "B2"))
            if ambiguous_square_b2(rgb, deck, crest, detections):
                # Route rising/sloped arms to the matching sloped-arm front guide
                # (short-back vs high-back) using the photographed backrest crown.
                a3_line = kept.get("A3")
                if a3_line is not None:
                    a3_top = min(a3_line["y1"], a3_line["y2"])
                    a3_bot = max(a3_line["y1"], a3_line["y2"])
                    b2_top = float(crest[:, 1].min()) / size[1]
                    back_above_arm = (b2_top - a3_top) / max(1e-4, a3_bot - a3_top)
                    if back_above_arm <= 0.18:
                        sloped_guide = "sloped-front-sb"
                    elif back_above_arm >= 0.25:
                        sloped_guide = "sloped-front-hb"
                if sloped_guide is None:
                    # Back style cannot be established cleanly; withhold ambiguous arm labels.
                    for key in ("B2", "C1", "C2"):
                        kept.pop(key, None)
        if guide == "square-front" and "C2" in kept:
            width_line = kept.get("C1") or crown
            status = "insufficient"
            if width_line:
                size = np.array(rgb.shape[1::-1])
                width_ends = endpoints(width_line) * size
                width_px = np.linalg.norm(width_ends[1] - width_ends[0])
                height_line = kept["C2"]
                path = np.asarray(height_line.get("curvePoints") or endpoints(height_line)) * size
                refined = refined_square_hem_path(rgb, path, width_px)
                if refined is not None:
                    normalized = refined / size
                    kept["C2"] = dict(height_line, x2=float(normalized[-1, 0]), y2=float(normalized[-1, 1]),
                                      isCurve=len(normalized) > 2, curvePoints=normalized.tolist())
                    path = normalized * size
                status, _ = assess_square_c2(rgb, path, width_px)
            if fit_evidence is not None:
                fit_evidence["squareC2EndSupport"] = status
            if status != "supported":
                del kept["C2"]
        if ("A1" in kept and detections
                and stops_inside_raised_back(np.array(rgb.shape[1::-1]), detections, endpoints(kept["A1"]))):
            kept.pop("A1")
        if selected_cap is not None and "C2" in kept and cap_search_seed is not None:
            kept["C2"] = selected_cap
        candidate = kept.get("C2")
        if candidate and candidate.get("unresolvedEvidence"):
            if fit_evidence is not None:
                fit_evidence["unresolvedCapCandidate"] = candidate
            del kept["C2"]
        frame_rail = withhold_frame_joint(rgb, kept)
        if frame_rail and fit_evidence is not None:
            fit_evidence["exposedFrontFrameRail"] = frame_rail
        if guide == "square-front" and sloped_guide is None and "B2" in kept and "A2" in kept:
            # Straight-rail welt refinement applies to flat square arms, not curved sloped arms.
            welt = refine_named_square_b2(rgb, kept["B2"], kept["A2"], detections)
            if welt is None:
                del kept["B2"]
            else:
                kept["B2"] = welt
        if guide in ("square-front", "rolled-front") and "A3" in kept:
            initial = kept["A3"]
            registered = register_center_seam(rgb, initial)
            contradiction = center_seam_contradiction(rgb, initial) if registered is initial else None
            if contradiction:
                del kept["A3"]
                if fit_evidence is not None:
                    fit_evidence["unresolvedA3"] = contradiction
            else:
                kept["A3"] = registered
        if guide == "square-front":
            if sloped_guide == "sloped-front-sb":
                # CS3B-SLA-SB/front.svg: C2 = front arm cap width, C3 = front arm outer height.
                remapped = {}
                for key, line in kept.items():
                    new_label = {"C1": "C2", "C2": "C3"}.get(key, key)
                    remapped[new_label] = dict(line, label=new_label)
                kept = remapped
                guide = "sloped-front-sb"
            elif sloped_guide == "sloped-front-hb":
                # CS3B-SLA-HB/front.svg: C1 = front arm cap width, C3 = front arm outer height.
                remapped = {}
                for key, line in kept.items():
                    new_label = "C3" if key == "C2" else key
                    remapped[new_label] = dict(line, label=new_label)
                kept = remapped
                guide = "sloped-front-hb"
            elif "C3" not in kept:
                # Reserve the projecting-extension square-front SVG for photos with a
                # visually supported projecting deck step (C3). Default to flush front.
                guide = "square-front-flush"
        routes = list(kept.values())
        missing = [label for label in GUIDES[guide][1].split() if label not in kept]
    if (guide == "rolled-front" and attached is not None and confirmed_waist is None
            and not any(line["label"] == "C2" for line in routes)):
        contact = attached_width(rgb, attached, deck_ends, face_predictor)
        if contact is not None:
            routes.append(contact)
            missing = [label for label in missing if label != "C2"]
    if guide == "rolled-front":
        boundary_methods = {"paired-apron-piping", "rolled-cap-turns", "rolled-cap-welt",
                            "folded-cap-hem", "attached-arm-deck"}
        boundary_sources = {"Baidu cap registered to the two stem walls and their lower edge",
                            "cap edge in contact with adjoining seat panel", "apron piping between photographed stem walls"}
        boundary = next((line for line in routes if line["label"] == "C2" and (
            line.get("geometryEvidence", {}).get("method") in boundary_methods
            or line.get("geometrySource") in boundary_sources)), None)
        if boundary is not None:
            # The existing fitters locate piping, a deck junction or a cap
            # base. Keep that seam as an observable boundary for the lower
            # section. No existing fitter verifies the interior station.
            if fit_evidence is not None:
                fit_evidence["unresolvedCapCandidate"] = dict(
                    boundary, geometryRole="lower cap boundary",
                    unresolvedEvidence="The printed C2 crosses above this cap boundary.")
            routes = [line for line in routes if line is not boundary]
    if guide == "rolled-front" and not any(line["label"] == "C2" for line in routes):
        # The roll-to-stem turn can identify the arm style. The printed C2
        # crosses the lower upright, so the turn cannot supply its endpoints.
        if "C2" not in missing:
            missing.append("C2")
        if fit_evidence is not None:
            fit_evidence["rolledC2Station"] = "Lower upright section unresolved"
        if not routes and (confirmed_waist is not None or boundary is not None):
            return guide, routes, GUIDES[guide][1].split()
    if not routes and view in ("side","back","cushion"):
        classes = {"side":(0,1),"back":(4,), "cushion":(2,3)}[view]
        routes = surface_spans(rgb,detections,classes,result.get("cushionInstances") if view=="cushion" else None)
        if side_hem and not any(l["label"]=="Hem" for l in routes):
            routes.append(side_hem)
        if view == "side" and not routes:
            routes = surface_spans(rgb,detections,(3,4))
        guide = "visible-face"
        missing = [k for k in ("Span","Across") if not any(l["label"]==k for l in routes)]
        if view in ("side", "back"):
            hem = next((line for line in routes if line["label"] == "Hem"), None)
            conflict = hem_conflict(hem, rgb.shape[1::-1], detections) if hem else None
            withheld = ["Hem"] if conflict else []
            if hem and not conflict:
                across = next((line for line in routes if line["label"] == "Across"), None)
                withheld = background_conflicts(rgb, hem, across, detections)
                if withheld:
                    conflict = "visible-background"
            if withheld:
                routes = [line for line in routes if line["label"] not in withheld]
                missing.extend(withheld)
                if fit_evidence is not None:
                    fit_evidence["genericHemConflict"] = conflict
                if not routes:
                    return guide, routes, missing
    if not routes:
        return None
    fit = guide, routes, missing
    return fit if defer_rear_width else finalize_rear_width(rgb, fit, fit_evidence)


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
