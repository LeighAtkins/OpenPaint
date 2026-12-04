"""Locate the lower section of a rolled front cap for photo review.

All geometry is in working-photo pixels. The guide puts the tape 81.7 percent
of the distance from the under-roll turn to the foot. The section is inferred
between photographed walls; the foot seam itself is a separate landmark.
"""

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d

STATION = (161.3 - 118.9) / (170.8 - 118.9)


def polygon_mask(shape, points):
    m = np.zeros(shape, np.uint8)
    cv2.fillPoly(m, [np.rint(points).astype(np.int32)], 1)
    return m


def wall(lab, rows, prior, radius):
    xs = np.clip(prior[:, None] + np.arange(-radius, radius + 1), 2, lab.shape[1] - 3)
    strength = np.linalg.norm(
        lab[rows[:, None], xs + 2] - lab[rows[:, None], xs - 2], axis=2
    )
    score = np.minimum(strength, 70) - 0.8 * np.abs(xs - prior[:, None])
    energy = score[0]
    parents = []
    for i in range(1, len(rows)):
        val = energy[:, None] - 3 * np.abs(xs[i - 1, :, None] - xs[i, None, :])
        ix = val.argmax(0)
        parents.append(ix)
        energy = score[i] + val[ix, np.arange(len(ix))]
    idx = [energy.argmax()]
    for parent in parents[::-1]:
        idx.append(parent[idx[-1]])
    ix = idx[::-1]
    return xs[np.arange(len(rows)), ix], strength[np.arange(len(rows)), ix]


def section(lab, mask, side, log):
    # Work in one orientation, from exterior to the seat.
    if side == "right":
        lab = lab[:, ::-1]
        mask = mask[:, ::-1]
    h, w = mask.shape
    ys = np.flatnonzero(mask.any(1))
    if len(ys) < 40:
        return
    lower = mask[ys].argmax(1)
    upper = w - 1 - mask[ys, ::-1].argmax(1)
    scale = np.percentile(upper - lower, 60)
    if scale < 20:
        return
    outer, og = wall(lab, ys, lower, max(3, round(0.055 * scale)))
    inner, ig = wall(lab, ys, upper, max(4, round(0.10 * scale)))
    angle = np.arctan(
        gaussian_filter1d(outer.astype(float), max(1.5, 0.04 * scale), order=1)
    )
    n = len(ys)
    nose = np.argmin(
        gaussian_filter1d(outer.astype(float), max(1.5, 0.04 * scale))[: int(n * 0.62)]
    )
    lo = max(nose + 2, int(0.18 * n))
    if lo >= int(0.78 * n):
        return
    peak = lo + np.argmax(angle[lo : int(0.78 * n)])
    heading = np.median(angle[int(0.72 * n) : int(0.89 * n)])
    if angle[peak] < 0.34 or angle[peak] - heading < 0.12:
        return
    down = np.flatnonzero(
        angle[peak + 1 : int(0.84 * n)] < 0.5 * (angle[peak] + heading)
    )
    if not len(down):
        return
    turn = peak + 1 + down[0]
    log["turn"] = int(ys[turn])
    # Extrapolate each physical wall a short distance beyond confident stem
    # rows. This avoids following a closed mask around the bottom of the cap.
    approx = ys[-1]
    stem = approx - ys[turn]
    active = np.flatnonzero(
        (ys >= ys[turn] + 0.22 * stem) & (ys <= approx - 0.13 * stem)
    )
    if len(active) < 9:
        return
    fits = []
    for track, energy in ((outer, og), (inner, ig)):
        d = np.column_stack([ys[active], track[active]]).astype("float32")
        vy, vx, cy, cx = cv2.fitLine(d, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        if abs(vy) < 0.65:
            return
        slope = float(vx / vy)
        offset = float(cx - slope * cy)
        residual = abs(track[active] - slope * ys[active] - offset)
        if np.percentile(residual, 75) > max(2, 0.05 * scale):
            return
        fits.append((slope, offset))
    x0, x1 = (round(m * approx + b) for m, b in fits)
    width = x1 - x0
    if width < 12 or x0 < 3 or x1 > w - 4:
        return
    cols = np.arange(x0, x1 + 1)
    pad = max(6, round(0.18 * scale))
    rows = np.arange(max(4, approx - pad), min(h - 4, approx + pad + 1))
    if len(rows) < 7:
        return
    l = lab[..., 0]
    # A seam creates a signed transition or a narrow shadow/light pair. A
    # horizontal side edge in a patterned background alone should not win.
    Y, X = rows[:, None], cols[None, :]
    narrow = l[Y - 1, X] - l[Y + 1, X]
    broad = l[Y - 3, X] - l[Y + 3, X]
    ridge = l[Y, X] - 0.5 * (l[Y - 2, X] + l[Y + 2, X])
    rewards = np.stack(
        [narrow + 0.4 * broad, -narrow - 0.4 * broad, 1.8 * ridge, -1.8 * ridge]
    )
    rewards = np.minimum(rewards, 32)

    def beam(reward, reverse):
        # Begin at the observed edge on each side independently. Track the
        # strongest smooth continuation inwards and across the other wall.
        r = reward[:, ::-1] if reverse else reward
        # Different half-seam support gives two independent end anchors.
        count = max(4, round(0.36 * width))
        candidates = []
        for slope in np.arange(-0.55, 0.551, 0.055):
            start = rows[:, None] + np.rint(slope * np.arange(1, count + 1)).astype(int)
            ids = np.clip(start - rows[0], 0, len(rows) - 1)
            sample = r[ids, np.arange(1, count + 1)]
            scores = np.mean(np.clip(sample, -20, 30), axis=1) - 0.12 * abs(
                rows - approx
            )
            j = int(np.argmax(scores))
            candidates.append((scores[j], rows[j], slope))
        strength, seed, slope = max(candidates)
        vals = r[:, 0] - 0.8 * abs(rows - seed)
        vals[abs(rows - seed) > 2] = -1e6
        parents = []
        offsets = np.array([-1, 0, 1])
        indices = np.clip(
            np.arange(len(rows))[None, :] + offsets[:, None], 0, len(rows) - 1
        )
        for x in range(1, len(cols)):
            moves = vals[indices] - 1.8 * abs(offsets[:, None] + slope)
            choice = moves.argmax(0)
            vals = moves.max(0) + r[:, x] - 0.03 * abs(rows - approx)
            parents.append(indices[choice, np.arange(len(rows))])
        best = [vals.argmax()]
        for parent in parents[::-1]:
            best.append(parent[best[-1]])
        path = rows[best[::-1]]
        return strength, path[::-1] if reverse else path

    options = []
    for reward in rewards:
        s, left = beam(reward, False)
        t, right = beam(reward, True)
        gap = abs(left - right)
        center = (left + right) / 2
        idx = np.rint(center - rows[0]).astype(int)
        edge = reward[idx, np.arange(len(cols))]
        quality = (
            min(s, t)
            + 0.55 * np.percentile(edge, 30)
            - 0.95 * np.mean(gap)
            - 0.09 * np.mean(abs(center - approx))
        )
        options.append((quality, center, gap, edge, min(s, t)))
    quality, foot, gap, edge, halves = max(options, key=lambda r: r[0])
    log.update(
        quality=round(float(quality), 2),
        halfStrength=round(float(halves), 2),
        gap=float(np.max(gap)),
        floor=float(np.percentile(edge, 20)),
    )
    if halves < 3 or quality < 4 or np.percentile(gap, 90) > max(2, 0.045 * width):
        return
    # At each wall require continuing local seam evidence immediately adjacent
    # to the junction, separately from the two fit halves.
    for strip in (
        edge[1 : max(4, round(0.14 * width))],
        edge[-max(4, round(0.14 * width)) : -1],
    ):
        if np.percentile(strip, 45) < 2:
            return
    fit = np.polyfit(cols, foot, 1)
    if np.percentile(abs(foot - np.polyval(fit, cols)), 85) > max(2, 0.045 * width):
        return
    feet = []
    for slope, offset in fits:
        y = (fit[0] * offset + fit[1]) / (1 - fit[0] * slope)
        feet.append([slope * y + offset, y])
    top = [float(outer[turn]), float(ys[turn])]
    top_inner_y = top[1] + fit[0] * (inner[turn] - top[0])
    cap_height = min(feet[0][1] - top[1], feet[1][1] - top_inner_y)
    if cap_height < 0.20 * width:
        return
    tape = []
    for ft, ty, track, grad, model in zip(
        feet, (top[1], top_inner_y), (outer, inner), (og, ig), fits
    ):
        y = ty + STATION * (ft[1] - ty)
        center = int(np.argmin(abs(ys - y)))
        reach = min(max(5, round(0.21 * width)), center, len(track) - center - 1)
        if reach < 5:
            return
        rr = ys[center - reach : center + reach + 1]
        m, offset = model
        predicted = np.rint(m * rr + offset).astype(int).clip(4, w - 5)
        # Along a thick cord, the raw mask-centered strongest edge can flip
        # between the two cord margins. Retrace the local edge with a single
        # signed color direction established by BOTH continuation bands.
        pad = max(3, round(0.07 * width))
        xs = np.clip(predicted[:, None] + np.arange(-pad, pad + 1), 2, w - 3)
        deltas = lab[rr[:, None], xs + 2] - lab[rr[:, None], xs - 2]
        energy = np.linalg.norm(deltas, axis=2)
        outerflank = np.r_[0:3, len(rr) - 3 : len(rr)]
        sel = (
            energy[outerflank] - 0.8 * abs(xs[outerflank] - predicted[outerflank, None])
        ).argmax(1)
        color = np.median(deltas[outerflank, sel], axis=0)
        norm = np.linalg.norm(color)
        if norm < 6:
            return
        signed = deltas @ (color / norm)
        anchors = (
            signed[outerflank] - 0.8 * abs(xs[outerflank] - predicted[outerflank, None])
        ).argmax(1)
        shifts = np.median(xs[outerflank, anchors] - predicted[outerflank])
        path = predicted + round(shifts)
        ix = np.clip(path[:, None] + np.arange(-1, 2), 2, w - 3)
        direct = (lab[rr[:, None], ix + 2] - lab[rr[:, None], ix - 2]) @ (color / norm)
        envelope = direct.max(1)
        if (
            envelope[reach] < 4
            or min(np.median(chunk) for chunk in np.array_split(envelope, 3)) < 3
        ):
            return
        x = float(
            ix[reach, np.argmax(direct[reach] - 0.6 * abs(ix[reach] - path[reach]))]
        )
        tape.append([x, y])
    if side == "right":
        for group in (tape, feet, [top]):
            for p in group:
                p[0] = w - 1 - p[0]
    return dict(
        side=side,
        pathPx=tape,
        footPx=feet,
        outerTurnPx=top,
        station=STATION,
        bidirectionalMaxGapPx=float(np.max(gap)),
        hypothesis="Affine relative height on tapered walls, using measured lower seam slope.",
    )


def solve(rgb, observation, diagnostics=None, *, owners=None, owner_polygons=None):
    faces = observation["masks"].get("front face of sofa arm", [])
    styles = observation.get("style", {})
    if styles.get("rolled", 0) < max(0.55, 0.8 * styles.get("square", 0)):
        return []
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype("float32")
    h, w = lab.shape[:2]
    rows = []
    for side in ("right", "left"):
        choices = [
            f
            for f in faces
            if f["confidence"] >= 0.5
            and (np.median(np.asarray(f["points"])[:, 0]) > w / 2) == (side == "right")
        ]
        for face in sorted(choices, key=lambda f: -f["confidence"]):
            points = np.asarray(face["points"])
            lo, hi = points.min(0), points.max(0)
            bw, bh = hi - lo
            nested = []
            for sub in faces:
                q = np.asarray(sub["points"])
                c, d = q.min(0), q.max(0)
                if (
                    (c >= lo - 6).all()
                    and (d <= hi + 6).all()
                    and abs(hi[1] - d[1]) < 0.08 * bh
                    and 0.30 * bw < d[0] - c[0] < 0.88 * bw
                    and d[1] - c[1] > 0.5 * bh
                ):
                    nested.append(sub)
            if nested:
                points = max(nested, key=lambda v: v["confidence"])["points"]
            mask = polygon_mask((h, w), points)
            x, y, bw, bh = cv2.boundingRect(mask)
            if bw > w * 0.46 or bh < 28 or x < 2 or x + bw > w - 2 or y + bh > h - 2:
                continue
            detail = {}
            result = section(lab, mask, side, detail)
            if diagnostics is not None:
                diagnostics.append(dict(side=side, box=[x, y, bw, bh], details=detail))
            if result:
                if owners is not None:
                    owners[side] = mask
                if owner_polygons is not None:
                    owner_polygons[side] = points
                rows.append(result)
                break
    return rows

def bilateral_proposal(rgb, observation, *, sections_by_side=None):
    """Expose a photo-review hypothesis only when independent opposite sections agree."""
    proposals = sections_by_side
    if proposals is None:
        proposals = {row["side"]: row for row in solve(rgb, observation)}
    if "right" not in proposals or "left" not in proposals:
        return None
    sections = [proposals["left"], proposals["right"]]
    paths = np.asarray([row["pathPx"] for row in sections], dtype=float)
    feet = np.asarray([row["footPx"] for row in sections], dtype=float)
    turns = np.asarray([row["outerTurnPx"] for row in sections], dtype=float)
    widths = np.linalg.norm(paths[:, 0] - paths[:, 1], axis=1)
    heights = np.linalg.norm(turns - feet[:, 0], axis=1)
    tape_axis = np.diff(paths.mean(axis=1), axis=0)[0]
    foot_axis = np.diff(feet.mean(axis=1), axis=0)[0]
    axis_norm = np.linalg.norm(tape_axis) * np.linalg.norm(foot_axis)
    if min(*widths, *heights, axis_norm) <= 1e-6:
        return None
    aspect = (widths[0] / heights[0]) / (widths[1] / heights[1])
    angle = np.degrees(np.arccos(np.clip(tape_axis @ foot_axis / axis_norm, -1, 1)))
    if not (2 / 3 <= aspect <= 1.5 and angle <= 8):
        return None
    size = np.asarray(rgb.shape[1::-1], dtype=float)
    return dict(
        label="C2", side="right", status="unresolved",
        route=(paths[1] / size).tolist(), oppositeRoute=(paths[0] / size).tolist(),
        foot=(feet[1, 0] / size).tolist(), innerFoot=(feet[1, 1] / size).tolist(),
        outerTurn=(turns[1] / size).tolist(),
        geometry=dict(aspectRatio=float(aspect), crossFrameAngleDegrees=float(angle)),
        reason="Bilateral cap geometry agrees. Physical tape contacts remain unverified.",
    )
