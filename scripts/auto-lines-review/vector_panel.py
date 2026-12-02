"""Register cached vector faces against part masks and edges in the source photo."""

import cv2
import numpy as np


def imported_record(value):
    """Validate geometry submitted by the preview before allocating image masks."""
    if not isinstance(value, dict):
        return None
    name, faces = value.get("redraw"), value.get("faces")
    if (
        not isinstance(name, str)
        or not isinstance(faces, list)
        or not 1 <= len(faces) <= 64
    ):
        return None
    for face in faces:
        if (
            not isinstance(face, dict)
            or not isinstance(face.get("group"), str)
            or len(face["group"]) > 120
        ):
            return None
        points = face.get("points")
        if not isinstance(points, list) or not 3 <= len(points) <= 256:
            return None
        try:
            pts = np.asarray(points, dtype=float)
        except (ValueError, TypeError, OverflowError):
            return None
        if (
            pts.shape != (len(points), 2)
            or not np.isfinite(pts).all()
            or pts.min() < -0.06
            or pts.max() > 1.06
        ):
            return None
        face["points"] = pts.tolist()
    return {"redraw": name[:120], "faces": faces}


def _contour(face, size):
    points = np.asarray(face["points"], np.float32) * size
    poly = np.rint(points).astype(np.int32)
    hull = cv2.convexHull(poly)
    peri = cv2.arcLength(hull, True)
    quad = cv2.approxPolyDP(hull, 0.043 * peri, True).reshape(-1, 2)
    if len(quad) != 4 or cv2.contourArea(quad) < 0.86 * cv2.contourArea(hull):
        return None
    top, bottom = np.split(quad[np.argsort(quad[:, 1])], 2)
    corners = np.concatenate(
        [top[np.argsort(top[:, 0])], bottom[np.argsort(-bottom[:, 0])]]
    )
    return points, corners


def _arcs(poly, corners):
    indices = [np.argmin(np.linalg.norm(poly - q, axis=1)) for q in corners]
    if len(set(indices)) != 4:
        return []
    arcs = []
    for a, b in zip(indices, np.roll(indices, -1)):
        n = len(poly)
        forward = (b - a) % n
        backward = (a - b) % n
        step = (
            np.arange(forward + 1) if forward < backward else -np.arange(backward + 1)
        )
        p = poly[(a + step) % n]
        arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
        arcs.append(
            np.stack(
                [np.interp(np.linspace(0, arc[-1], 61), arc, q) for q in p.T], axis=1
            )
        )
    return arcs


def register_panel(record, guide, edges, detections):
    if guide not in ("square-side", "square-back", "boxed"):
        return None
    classes = {"square-side": (0, 1), "square-back": (4,), "boxed": (2, 3)}[guide]
    owners = [
        np.asarray(p, np.float32)
        for c, q, p in detections
        if c in classes and q >= 0.45
    ]
    if not owners:
        return None
    size = edges.size
    best = None
    for face in record["faces"]:
        geometry = _contour(face, size)
        if geometry is None:
            continue
        poly, corners = geometry
        x, y, w, h = cv2.boundingRect(np.int32(poly))
        if w < 0.24 * size[0] or h < 0.10 * size[1]:
            continue
        arcs = _arcs(poly, corners)
        if len(arcs) != 4:
            continue
        mask = np.zeros(tuple(size[::-1]), np.uint8)
        cv2.fillPoly(mask, [np.int32(poly)], 1)
        agreements = []
        for owner in owners:
            region = np.zeros_like(mask)
            cv2.fillPoly(region, [owner.astype(np.int32)], 1)
            both = np.count_nonzero(mask & region)
            agreements.append(
                (both / max(1, mask.sum()), both / max(1, (mask | region).sum()))
            )
        inside, iou = max(agreements, key=lambda v: v[1])
        if inside < 0.91 or iou < (0.28 if guide == "boxed" else 0.80):
            continue
        if guide == "boxed":
            # A top face shares its low/front rim with a separately drawn
            # boxing panel. Overlapping or hidden paint layers cannot supply it.
            if not _shares_rim(face, arcs[2], record, size, h):
                continue
        ring = []
        for arc in arcs:
            fitted = edges.follow(arc / size, max(3, round(0.036 * h)))
            if fitted is None:
                break
            ring.append(fitted)
        if len(ring) != 4:
            continue
        errors = []
        for i, route in enumerate(ring):
            prev = ring[i - 1]
            gap = np.linalg.norm((prev[-1] - route[0]) * size)
            if gap > 0.065 * h:
                break
            prev[-1] = route[0] = (prev[-1] + route[0]) / 2
            part = min(edges.support(chunk) for chunk in np.array_split(route, 5))
            if part < 0.58:
                break
            xs, ys = np.clip(np.rint(route * size), 0, size - 1).astype(int).T
            errors.append(edges.distance[ys, xs].mean())
        if len(errors) != 4:
            continue
        score = np.mean(errors) + 1.5 * (1 - iou)
        if best is None or score < best[0]:
            best = score, ring, face["group"]
    return None if best is None else best[1:]


def _shares_rim(face, rim, record, size, height):
    for other in record["faces"]:
        if other["group"] == face["group"]:
            continue
        poly = np.float32(np.array(other["points"]) * size)
        if poly[:, 1].max() < rim[:, 1].max() + 0.12 * height:
            continue
        dist = [abs(cv2.pointPolygonTest(poly, tuple(q), True)) for q in rim[5:-5:4]]
        if max(dist) < max(3, 0.060 * height):
            return True
    return False


def apply_panel(fit, registered):
    guide, existing, missing = fit
    ring, group = registered
    top, right, bottom, left = [path.copy() for path in ring]
    bottom = bottom[::-1]
    previous = {line["label"]: line for line in existing}

    def middle(path):
        # Measure through the center of the width between its physical ends.
        # Equal arc indices can drift sideways around a rounded corner.
        axis = path[-1] - path[0]
        t = (path - path[0]) @ axis / max(float(axis @ axis), 1.0e-9)
        return np.array([np.interp(0.5, t, values) for values in path.T])

    def observed(label, path):
        # Retain closely matching independently fitted seams. Their shared
        # contacts may also support a measurement on an adjoining face.
        if label not in previous:
            return path
        line = previous[label]
        old = np.array(
            line.get("curvePoints")
            or [[line["x1"], line["y1"]], [line["x2"], line["y2"]]]
        )
        if np.linalg.norm(old[0] - path[-1]) < np.linalg.norm(old[0] - path[0]):
            old = old[::-1]
        samples = np.vstack([np.linspace(a, b, 31) for a, b in zip(old, old[1:])])
        separation = np.linalg.norm(samples[:, None] - path[None], axis=2).min(axis=1)
        width = np.linalg.norm(top[-1] - top[0])
        if (
            np.quantile(separation, 0.9)
            < (0.030 if label in ("H1", "H2") else 0.020) * width
            and np.linalg.norm(old[[0, -1]] - path[[0, -1]], axis=1).max()
            < 0.034 * width
        ):
            return old
        return path

    proposed = {}
    if guide == "square-back":
        top = observed("L1", top)
        bottom = observed("L2", bottom)
        proposed = dict(L1=top, L2=bottom, J1=np.stack([middle(top), middle(bottom)]))
    elif guide == "boxed":
        proposed = dict(A=top, B=bottom, C=np.stack([middle(top), middle(bottom)]))
    elif guide == "square-side":
        # H1 is the front wall. Determine orientation from the fitted guide.
        if "H1" not in previous:
            return fit, []
        front_right = previous["H1"]["x1"] > middle(top)[0]
        top = observed("G1", top)
        bottom = observed("G2", bottom)
        right = observed("H1" if front_right else "H2", right).copy()
        left = observed("H2" if front_right else "H1", left).copy()
        right[0], right[-1] = top[-1], bottom[-1]
        left[0], left[-1] = bottom[0], top[0]
        proposed = dict(
            G1=top,
            G2=bottom,
            H1=right if front_right else left[::-1],
            H2=left[::-1] if front_right else right,
        )
    else:
        return fit, []
    out = dict(previous)
    applied = []
    for label, path in proposed.items():
        # A vector proposal must agree on both tape ends with any existing
        # fitted path. Preserve contacts with measured adjoining pieces.
        if label in previous:
            l = previous[label]
            ends = np.array([[l["x1"], l["y1"]], [l["x2"], l["y2"]]])
            err = lambda q: np.linalg.norm(q[[0, -1]] - ends, axis=1).max()
            if err(path[::-1]) < err(path):
                path = path[::-1]
            if err(path) > 0.035:
                return fit, []
        a, b = path[[0, -1]]
        line = dict(
            label=label,
            x1=float(a[0]),
            y1=float(a[1]),
            x2=float(b[0]),
            y2=float(b[1]),
            isCurve=len(path) > 2,
            geometrySource="Baidu face registered to photograph: " + group,
        )
        if len(path) > 2:
            line["curvePoints"] = path.tolist()
        if label in previous:
            old = previous[label]
            old_points = np.array(
                old.get("curvePoints")
                or [[old["x1"], old["y1"]], [old["x2"], old["y2"]]]
            )
            if path.shape == old_points.shape and np.allclose(
                path, old_points, atol=1.0e-5
            ):
                line = dict(
                    old,
                    geometrySource="Photographed route confirmed by Baidu face: "
                    + group,
                )
        out[label] = line
        applied.append(label)
    # Keep the depth/thickness junction shared when the photograph previously
    # established D at the center of B. Other thickness definitions stay put.
    if guide == "boxed" and "D" in previous and "C" in previous:
        depth, gusset = previous["C"], previous["D"]
        gap = np.hypot(depth["x2"] - gusset["x1"], depth["y2"] - gusset["y1"])
        if gap < 0.012 and not gusset.get("curvePoints"):
            out["D"] = dict(gusset, x1=out["C"]["x2"], y1=out["C"]["y2"])
    return (guide, list(out.values()), [l for l in missing if l not in out]), applied


def corroborate_curved_side(record, fit, size, detections):
    """Require the near face to account for each measured edge and interior slice."""
    if not fit or fit[0] != "sloped-side":
        return None
    lines = {line["label"]: line for line in fit[1]}
    if not {"G1", "H1", "G4", "H3"} <= lines.keys():
        return None

    def sample(line):
        points = (
            np.array(
                line.get("curvePoints")
                or [[line["x1"], line["y1"]], [line["x2"], line["y2"]]]
            )
            * size
        )
        return np.vstack([np.linspace(a, b, 9) for a, b in zip(points, points[1:])])

    owners = [np.float32(p) for c, q, p in detections if c in (0, 1, 4) and q >= 0.45]
    for face in record["faces"]:
        poly = np.float32(np.array(face["points"]) * size)
        _, _, width, height = cv2.boundingRect(poly)
        if width < 0.25 * size[0] or height < 0.16 * size[1]:
            continue
        # The hem and the center of the candidate must identify the same part.
        mid = sample(lines["G4"]).mean(axis=0)
        if not any(
            cv2.pointPolygonTest(owner, tuple(poly.mean(axis=0)), False) >= 0
            and abs(cv2.pointPolygonTest(owner, tuple(mid), True)) < 0.08 * height
            for owner in owners
        ):
            continue
        ok = True
        for label, line in lines.items():
            dist = np.array(
                [cv2.pointPolygonTest(poly, tuple(q), True) for q in sample(line)]
            )
            if label in ("G1", "G4", "H1", "H3", "F2"):
                if (
                    np.max(abs(dist)) > 0.055 * height
                    or np.median(abs(dist)) > 0.027 * height
                ):
                    ok = False
                    break
            elif label in ("H2", "G2", "G3") and dist.min() < -0.025 * height:
                ok = False
                break
        if ok:
            return face
    return None
