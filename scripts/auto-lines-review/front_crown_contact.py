"""Conservative final A3 tip correction from native room/fabric transitions."""

import cv2
import numpy as np


def _sample_lab(im, x, y):
    x, y = np.broadcast_arrays(x, y)
    return cv2.remap(
        im,
        x.astype("f"),
        y.astype("f"),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )


def incumbent_crossing(lab, tip, candidate, foot_y):
    # Look for a real earlier exterior on both sides of the *existing* tape.
    # Independent left/right slopes can follow a cushion notch or crown cusp.
    x, old = tip
    gap = candidate - old
    panel_height = foot_y - old
    if gap < 3.25:
        return False, {}
    length = np.clip(0.075 * panel_height, 8.0, 21.0)
    # Follow both shoulders through the gap if the segmentation seed is in the room.
    # Keep four pixels clear of the candidate for independent upper/lower color samples.
    last_earlier_edge = max(min(gap - 0.9, 3.0), gap - 4.0)
    end_station = np.arange(-min(0.038 * panel_height, 6.0), last_earlier_edge + 0.1, 0.5)
    best = []
    for direction in (-1, 1):
        t = np.linspace(1.0, length, 16)
        xx = np.broadcast_to(x + direction * t, (len(end_station), len(t)))
        scores = np.full(len(end_station), -1e3)
        for slope in np.linspace(-0.64, 0.64, 15):
            yy = old + end_station[:, None] + slope * t
            # Bound the lower sample to the gap. An exterior observable only at the new candidate
            # is not evidence against moving; the old exterior must remain separately resolved.
            upper = _sample_lab(lab, xx, yy - 1.8)
            lower = _sample_lab(lab, xx, yy + 1.5)
            later = _sample_lab(lab, xx, yy + 2.6)
            before = _sample_lab(lab, xx, yy - 3.3)
            contrast = np.linalg.norm(lower - upper, axis=-1)
            consistent = (
                contrast
                - 0.38 * np.linalg.norm(later - lower, axis=-1)
                - 0.28 * np.linalg.norm(before - upper, axis=-1)
            )
            # Keep a wide enough vertical gap to distinguish the two transitions.
            consistent[yy + 2.7 >= candidate] = -1e3
            val = np.quantile(consistent, 0.38, axis=1)
            scores = np.maximum(scores, val)
        best.append(scores)
    both = np.minimum(best[0], best[1])
    j = int(both.argmax())
    return bool(both[j] > 12), {
        "priorBankScore": round(float(both[j]), 3),
        "priorBankAt": round(float(old + end_station[j]), 3),
    }


def find_crown(rgb, tip, foot):
    """Find the room-to-backrest boundary at the selected tape column, in photo pixels."""
    x0, y0 = tip
    panel_height = float(foot[1] - y0)
    h, w = rgb.shape[:2]
    if panel_height < 32:
        return None, {"reason": "too little exposed panel"}
    span = np.clip(0.21 * panel_height, 17, 55)
    radius = np.clip(0.095 * panel_height, 7, 24)
    x = np.linspace(x0 - span, x0 + span, 45)
    row_offsets = np.arange(-radius, radius + 0.01, 0.5)
    center_y = y0 + row_offsets
    if x.min() < 1 or x.max() > w - 2 or center_y.min() < 9 or center_y.max() > h - 15:
        return None, {"reason": "cropped crown neighborhood"}
    lab = cv2.cvtColor(
        cv2.GaussianBlur(rgb, (0, 0), 0.5).astype("f") / 255.0, cv2.COLOR_RGB2LAB
    )
    norm = lambda a: np.linalg.norm(a, axis=-1)
    rows = []
    for slope in np.linspace(-0.18, 0.18, 13):
        for bend in (-0.034, 0, 0.034):
            xx = x[None, :] + np.zeros((len(row_offsets), 1))
            yy = (
                center_y[:, None]
                + slope * (xx - x0)
                + bend * ((xx - x0) / span) ** 2 * span
            )
            upper_far, upper, upper_edge, lower_edge, lower, lower_far, fabric = [
                _sample_lab(lab, xx, yy + t)
                for t in (-4, -2, -0.85, 0.85, 2, 4, min(15, 0.09 * panel_height))
            ]
            # A physical top has an edge at native scale and an uninterrupted path from its
            # lower bank into the backrest interior. A window frame has upper_far second room bank.
            jump = norm(upper_edge - lower_edge)
            wide = norm(upper - lower)
            stay = norm(upper_far - fabric) - norm(lower_far - fabric)
            foreground = norm(upper - fabric) - norm(lower - fabric)
            signed = ((lower_edge - upper_edge) * (lower - upper)).sum(axis=-1) / np.maximum(wide, 1)
            success = (
                np.minimum(jump * 1.6, wide)
                + 0.28 * stay
                + 0.2 * foreground
                - 0.35 * np.maximum(0, -signed)
            )
            sections = np.stack(
                [np.median(v, axis=1) for v in np.array_split(success, 7, axis=1)],
                axis=1,
            )
            ranks = (
                0.40 * np.quantile(sections, 0.17, axis=1)
                + 0.40 * np.median(sections, axis=1)
                + 0.20 * np.median(success[:, 19:26], axis=1)
            )
            # Prefer the first all-column transition when a textile has a contrasting piped lip.
            for t in range(len(row_offsets)):
                rows.append((float(ranks[t]), t, slope, bend, sections[t]))
    rows.sort(key=lambda k: -k[0])
    score, selected_row, slope, bend, selected_sections = rows[0]
    y = center_y[selected_row]
    delta = y - y0
    diag = {
        "proposedY": float(y),
        "displacement": float(delta),
        "ridgeScore": score,
        "sections": selected_sections.round(2).tolist(),
        "slope": slope,
    }

    def fail(why):
        return None, {**diag, "reason": why}

    if delta < 1.35 or delta > 0.085 * panel_height:
        return fail("no independently displaced lower crown")
    if min(selected_sections[1:6]) < 6 or min(selected_sections[0], selected_sections[-1]) < 3.5 or score < 9:
        return fail("not a coherent room/fabric boundary on both shoulders")
    # Check the native tape column itself. Diluting it in the shoulder score could
    # silently bridge a window bar, furniture, or an occluder near the tape tip.
    cx = np.arange(round(x0) - 2, round(x0) + 3)[None, :].astype(float)
    edge_y = y + slope * (cx - x0) + bend * (cx - x0) ** 2 / span
    above, below, cloth = [
        _sample_lab(lab, cx, edge_y + t)[0] for t in (-1.65, 1.65, 6)
    ]
    xt, yt = np.broadcast_arrays(cx, np.full(cx.shape, y0))
    old = _sample_lab(lab, xt, yt)[0]
    separation = norm(above - below)
    room_margin = norm(old - below) - norm(old - above)
    fabric_margin = norm(old - cloth) - norm(below - cloth)
    diag.update(
        localAcross=np.round(separation, 2).tolist(),
        oldRoomMargin=np.round(room_margin, 2).tolist(),
        clothApproach=np.round(fabric_margin, 2).tolist(),
    )
    if (
        np.quantile(separation, 0.20) < 5.5
        or np.quantile(room_margin, 0.20) < 0.20 * np.median(separation)
        or np.median(fabric_margin) < 0.20 * np.median(separation)
    ):
        return fail(
            "current tip not demonstrably on the room side at the actual tape column"
        )
    # A second comparable transition above the current tip can be the exterior.
    # Do not move across an independently sharp edge into a bright trim track.
    competitors = [
        a
        for a in rows
        if center_y[a[1]] < y - 3.5
        and center_y[a[1]] >= y0 - 0.05 * panel_height
        and min(a[4][1:6]) >= 6
    ]
    if competitors and competitors[0][0] > 0.88 * score:
        return fail("competing shoulder transition could be the actual exterior")
    seen, old_evidence = incumbent_crossing(lab, tip, y, foot[1])
    diag.update(old_evidence)
    if seen:
        return fail(
            "both shoulders identify an earlier exterior at the incumbent crown"
        )
    return float(y), {
        **diag,
        "reason": "room pixels end at a two-sided continuous crown",
    }


def attach_front_a3_crown(rgb, result):
    """Update the single straight named front A3 upper y after vector merging, before SVG generation."""
    if result.get("view") not in ("front", "front_standard"):
        return
    if result.get("reviewGuide") not in (
        "square-front",
        "square-front-flush",
        "sloped-front-sb",
        "sloped-front-hb",
        "rolled-front",
    ):
        return
    lines = result.get("lines") or []
    matches = [
        (index, line) for index, line in enumerate(lines) if line.get("label") == "A3"
    ]
    if len(matches) != 1:
        return
    index, line = matches[0]
    if line.get("geometryEvidence", {}).get("method") == "room-to-fabric-crown":
        return
    if (
        line.get("isCurve")
        or line.get("curvePoints")
        or line.get("points")
        or not all(key in line for key in ("x1", "x2", "y1", "y2"))
    ):
        return
    h, w = rgb.shape[:2]
    xy = np.asarray(
        [[line["x1"], line["y1"]], [line["x2"], line["y2"]]], dtype=float
    ) * [w, h]
    if not np.isfinite(xy).all() or np.any(xy < 0) or np.any(xy >= [w, h]):
        return
    if xy[1, 1] <= xy[0, 1] or abs(xy[1, 0] - xy[0, 0]) > 0.09 * (xy[1, 1] - xy[0, 1]):
        return
    y, _ = find_crown(rgb, xy[0], xy[1])
    if y is None:
        return
    updated = list(lines)
    updated[index] = dict(line, y1=y / h)
    result["lines"] = updated
