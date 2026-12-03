"""Find the exterior C2 of a front previously established to have square caps.

All input masks and outputs use EXIF-oriented working photograph pixels. The
two side polygons are supplied by the square-guide family decision.
"""

import cv2
import numpy as np
from scipy.ndimage import median_filter

from square_cap_wall import _wall_proposal


def _features(rgb):
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    lum = lab[..., 0]
    # Average several pattern repeats before locating the material transition.
    local = cv2.GaussianBlur(lum, (0, 0), 1.4)
    detail = np.abs(lum - local)
    return cv2.GaussianBlur(np.dstack((lab, 2 * detail)), (0, 0), 1.8)


def _sample(features, x, y):
    xs, ys = np.broadcast_arrays(x, y)
    result = cv2.remap(
        features,
        xs.astype(np.float32),
        ys.astype(np.float32),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return result.reshape(xs.shape + (features.shape[-1],))


def _wall(features, arm, seeds):
    top, foot = seeds
    span = foot[1] - top[1]
    height, width = features.shape[:2]
    mask = np.zeros((height, width), np.uint8)
    cv2.fillPoly(mask, [np.rint(arm).astype(np.int32)], 1)
    rows = np.arange(
        max(int(arm[:, 1].min()), round(top[1] - 0.15 * span)),
        min(int(arm[:, 1].max()), round(foot[1] + 0.07 * span)) + 1,
    )
    if len(rows) < 36 or not mask[rows].any(axis=1).all():
        return
    boundary = width - 1 - mask[rows, ::-1].argmax(axis=1)
    radius = max(5, min(12, round(0.045 * span)))
    shift = np.arange(-radius, radius + 1)
    x = boundary[:, None] + shift
    y = rows[:, None]
    if x.min() - 2 * radius < 0 or x.max() + 2 * radius >= width:
        return
    models = []
    bank = np.arange(radius + 1, 2 * radius + 1)
    for sign in (-1, 1):
        values = _sample(features, boundary[:, None] + sign * bank, y)
        mu = np.median(values, axis=1)
        models.append(median_filter(mu, size=(9, 1)))
    inner, exterior = models
    axis = exterior - inner
    strength = np.linalg.norm(axis, axis=1)
    axis /= np.maximum(1, strength[:, None])

    def contrast(delta):
        return np.sum(
            (_sample(features, x + delta, y) - _sample(features, x - delta, y))
            * axis[:, None],
            axis=2,
        )

    score = (
        np.minimum(45, contrast(2))
        + 0.4 * np.minimum(55, contrast(4))
        - 0.23 * abs(shift)
    )
    state = score[0]
    parents = []
    for i in range(1, len(rows)):
        costs = state[:, None] - 1.75 * abs(x[i - 1, :, None] - x[i, None, :])
        j = np.argmax(costs, axis=0)
        state = score[i] + costs[j, np.arange(len(shift))]
        parents.append(j)
    cols = [int(np.argmax(state))]
    for p in reversed(parents):
        cols.append(p[cols[-1]])
    j = np.array(cols[::-1])
    ix = np.arange(len(j))
    return rows, x[ix, j], contrast(2)[ix, j], strength


def _transverse(features, seed, span, width):
    # Estimate crown or foot piping from columns inside the front cap, excluding
    # the endpoint. A single consistently signed material change must span them.
    length = min(round(0.6 * width), round(0.22 * span))
    if length < 12:
        return
    d = np.arange(2, length + 1)
    inner = d >= max(6, round(0.055 * span))
    if inner.sum() < 6:
        return
    offsets = np.arange(-max(5, round(0.075 * span)), max(5, round(0.075 * span)) + 1)
    slope_values = np.arange(-0.5, 0.501, 0.05)
    best = None
    for slope in slope_values:
        y = seed[1] + offsets[:, None] + slope * d
        x = seed[0] - d
        vector = _sample(features, x, y + 2.5) - _sample(features, x, y - 2.5)
        axis = np.median(vector[:, inner], axis=1)
        axis /= np.maximum(1, np.linalg.norm(axis, axis=1, keepdims=True))
        signed = np.sum(vector * axis[:, None], axis=-1)
        distant = np.quantile(signed[:, inner], 0.25, axis=1)
        objective = distant - 0.26 * abs(offsets)
        i = int(np.argmax(objective))
        candidate = (
            float(objective[i]),
            float(seed[1] + offsets[i]),
            float(slope),
            float(distant[i]),
            float(np.median(signed[i, ~inner])),
            axis[i].tolist(),
        )
        if best is None or candidate[0] > best[0]:
            best = candidate
    return best


def _fabric_margin(features, path):
    # An upholstered silhouette has finite optical width. Anchor the tape on
    # its photographed cloth-side transition, using independently sampled
    # interior/exterior appearance rather than a fixed offset or clipped mask.
    x, y = path.T
    span = float(np.ptp(y))
    radius = max(5, min(12, round(0.045 * span)))
    bank = np.arange(radius, radius + 4)
    inside = np.median(_sample(features, x[:, None] - bank, y[:, None]), axis=1)
    outside = np.median(_sample(features, x[:, None] + bank, y[:, None]), axis=1)
    axis = outside - inside
    denom = np.maximum(1, np.sum(axis * axis, axis=1))
    step = np.arange(-5, 5.1, 0.25)
    rgb = _sample(features, x[:, None] + step, y[:, None])
    ratio = np.sum((rgb - inside[:, None]) * axis[:, None], axis=2) / denom[:, None]
    shifts = []
    for profile in ratio:
        # Locate the first-quarter transition nearest the independently
        # observed wall. Exclude flat/reversed crossings produced by weave.
        ids = np.flatnonzero((profile[:-1] <= 0.25) & (profile[1:] > 0.25))
        if len(ids):
            i = ids[np.argmin(abs(step[ids]))]
            fraction = (0.25 - profile[i]) / (profile[i + 1] - profile[i])
            shifts.append(float(step[i] + 0.25 * fraction))
        else:
            shifts.append(np.nan)
    shifts = np.array(shifts)
    valid = np.isfinite(shifts)
    if valid.mean() < 0.90:
        return None
    shifts = np.interp(y, y[valid], shifts[valid])
    shifts = median_filter(shifts, size=7, mode="nearest")
    # The two junctions were measured from separate photo branches.
    blend = np.minimum(1, np.minimum(y - y[0], y[-1] - y) / max(3, 0.035 * span))
    return np.column_stack((x + blend * shifts, y))


def square_prompt_tape(rgb, observation, family):
    """Return accepted, reason, pathPx and evidence for the printed-right route."""
    evidence = {}

    def reject(reason):
        return dict(accepted=False, reason=reason, pathPx=None, evidence=evidence)

    if family is None or not {"left", "right"} <= family.keys():
        return reject("square family has no pair of cap owners")
    if list(rgb.shape[1::-1]) != list(observation["size"]):
        return reject("incompatible working frame")
    arm = np.array(family["right"], dtype=float)
    if arm.ndim != 2 or arm.shape[1] != 2 or len(arm) < 4 or not np.isfinite(arm).all():
        return reject("invalid cap polygon")
    parts = [
        (3, m["confidence"], np.asarray(m["points"]))
        for m in observation["masks"].get("front base panel of sofa", [])
    ]
    old, why = _wall_proposal(rgb, parts, arm, "right")
    if old is None:
        return reject(why.get("reason", "crown or hem unresolved"))
    seeds = np.asarray([why["top"], why["foot"]])
    span = seeds[1, 1] - seeds[0, 1]
    f = _features(rgb)
    fit = _wall(f, arm, seeds)
    if fit is None:
        return reject("exterior material boundary unavailable")
    rows, cols, direct, _ = fit
    cap_width = np.ptp(arm[:, 0])

    # Estimate the two crown arms outside its rounded and occasionally frayed
    # corner. They must meet the observed material boundary at the same turn.
    def line(rows_selected):
        if rows_selected.sum() < 5:
            return None
        v = np.column_stack((rows[rows_selected], cols[rows_selected])).astype("f")
        vy, vx, y, x = cv2.fitLine(v, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        if abs(vy) < 0.45:
            return None
        lean = float(vx / vy)
        return lean, float(x - lean * y)

    def branch(seed_y, lo, hi):
        return line((rows >= seed_y + lo * span) & (rows <= seed_y + hi * span))

    top_y = seeds[0, 1]
    crown_arm = branch(top_y, -0.15, -0.04)
    upright = branch(top_y, 0.12, 0.28)
    lower = branch(seeds[1, 1], -0.25, -0.06)
    if any(v is None for v in (crown_arm, upright, lower)):
        return reject("exterior branches incompletely observed")
    a, b = crown_arm
    m, k = upright
    if a - m < 0.30 or abs(m) > 0.45:
        return reject("no independent change from crown edge to upright")
    corner_y = (k - b) / (a - m)
    corner_x = m * corner_y + k
    # A short tangent better follows a slightly curved top. A longer tangent
    # must independently predict the same turn before averaging their contacts.
    close_crown = branch(top_y, -0.11, -0.02)
    close_wall = branch(top_y, 0.11, 0.24)
    if (
        close_crown is None
        or close_wall is None
        or close_crown[0] - close_wall[0] < 0.3
    ):
        return reject("upper corner unavailable at independent scale")
    close_y = (close_wall[1] - close_crown[1]) / (close_crown[0] - close_wall[0])
    close_x = np.polyval(close_wall, close_y)
    turn_gap = float(np.hypot(close_x - corner_x, close_y - corner_y))
    if turn_gap > max(3, 0.022 * span):
        return reject("upper corner is not stable across two wall fits")
    corner_x, corner_y = 0.5 * (close_x + corner_x), 0.5 * (close_y + corner_y)
    if abs(corner_y - top_y) > max(5, 0.08 * span):
        return reject("crown turn contradicts initial junction")
    # The foot is the intersection of its inward-running hem and the exterior
    # wall. The closed mask often folds under the last row and follows the hem.
    hem = _transverse(f, seeds[1], span, cap_width)
    if hem is None:
        return reject("hem seam unavailable")
    _, line_y, hem_lean, strength, near, _ = hem
    m, b = lower
    end_y = (line_y + hem_lean * (seeds[1, 0] - b)) / (1 + hem_lean * m)
    end_x = m * end_y + b
    endpoints = np.array([[corner_x, corner_y], [end_x, end_y]])
    if (
        not np.isfinite(endpoints).all()
        or np.any(endpoints < 2)
        or np.any(endpoints >= np.asarray(rgb.shape[1::-1]) - 2)
    ):
        return reject("estimated junctions clipped by photograph")
    mids = np.arange(np.ceil(corner_y) + 1, np.floor(end_y))
    if len(mids) < 0.75 * span:
        return reject("corner elevations conflict")
    # Remove isolated pattern tufts in the width of one piping cord. Do not
    # bridge a longer interruption in the material boundary.
    seen = np.interp(mids, rows, cols)
    filt = median_filter(seen, size=max(3, 2 * round(0.017 * span) + 1), mode="nearest")
    # Close to the crown, a frayed welt or single woven motif can temporarily
    # project beyond the structural wall. Estimate the local wall at the
    # textile scale, preserving the independent corner and its wall tangent.
    sector = max(4, round(0.065 * span))
    extended_y = np.r_[
        mids[0] - np.arange(sector, 0, -1), mids, mids[-1] + np.arange(1, sector + 1)
    ]
    extended_x = np.r_[
        corner_x + upright[0] * (extended_y[:sector] - corner_y),
        filt,
        end_x + lower[0] * (extended_y[-sector:] - end_y),
    ]
    stable = np.array(
        [
            np.median(
                extended_x[i : i + 2 * sector + 1]
                - (extended_y[i : i + 2 * sector + 1] - y) * upright[0]
            )
            for i, y in enumerate(mids)
        ]
    )
    path = np.vstack((endpoints[0], np.column_stack((stable, mids)), endpoints[1]))
    evidence["proposalPx"] = path.tolist()
    first, last = np.argmin(abs(rows - corner_y)), np.argmin(abs(rows - end_y))
    evidence["hem"] = dict(
        point=endpoints[1].tolist(), distalStrength=strength, nearStrength=near
    )
    evidence["crown"] = dict(
        point=endpoints[0].tolist(),
        armSlope=a,
        uprightSlope=upright[0],
        crossScaleGapPx=turn_gap,
    )
    direct = direct[first : last + 1]
    # Every segment of the exterior must have an observed fabric/room change.
    # A near-wall patch can create a new, still sharp boundary. Compare the
    # estimated wall with both exterior flanks of the neighboring stem.
    if len(direct) < 35:
        return reject("exterior span too short to test every segment")
    medians = [float(np.median(a)) for a in np.array_split(direct, 17)]
    height = float(np.ptp(path[:, 1]))
    band = max(5, round(0.055 * height))
    offsets = []
    for k in range(2 * band, len(path) - 2 * band):
        idx = np.r_[k - 2 * band : k - band, k + band : k + 2 * band]
        line = np.polyfit(path[idx, 1] - path[k, 1], path[idx, 0], 1)
        offsets.append(float(abs(filt[k - 1] - line[1])))
    # A cover can contribute its own sharp vertical edge. Check that the
    # material immediately inside still agrees with the owning textile above
    # or below, using windows separated from the target station.
    inward_offsets = np.arange(3, max(6, round(0.05 * height)))
    cloth = np.median(
        _sample(f, path[:, 0, None] - inward_offsets, path[:, 1, None]), axis=1
    )
    radius = max(6, round(0.09 * height))
    deviations = []
    for j in range(radius, len(path) - radius):
        center = np.median(cloth[j - 2 : j + 3], axis=0)
        windows = (
            cloth[max(0, j - 2 * radius) : j - radius // 2],
            cloth[j + radius // 2 : min(len(path), j + 2 * radius)],
        )
        gaps = []
        for flank in windows:
            mu = np.median(flank, axis=0)
            spread = np.maximum(
                [5, 3, 3, 3], 1.4826 * np.median(abs(flank - mu), axis=0)
            )
            gaps.append(float(np.linalg.norm((center - mu) / spread)))
        deviations.append(min(gaps))
    cloth_gap = max(deviations, default=float("inf"))
    evidence["maxOwnerMaterialDisagreement"] = cloth_gap
    evidence.update(
        minimumWallStrength=min(medians),
        maxLocalWallDisplacement=max(offsets, default=float("inf")),
    )
    if strength < 6 or near < 4:
        return reject("hem lacks a connected interior transverse seam")
    for name, point in zip(("crown", "hem"), endpoints):
        target_x, target_y = point
        ry = round(target_y)
        # Compare the photograph on opposite sides of the candidate point.
        # Offsets track the inward/outward direction of the cap, not its print.
        bands = np.arange(-2, 3)
        across = np.linalg.norm(
            _sample(f, target_x + 2.5, ry + bands)
            - _sample(f, target_x - 2.5, ry + bands),
            axis=1,
        )
        observed = abs(np.interp(target_y, rows, cols) - target_x)
        evidence[name].update(
            localMaterial=float(np.median(across)), wallGapPx=float(observed)
        )
        if name == "hem":
            # Last row may already wrap around the bottom of a closed mask.
            observed = min(
                observed,
                abs(np.interp(target_y - 1, rows, cols) - (target_x - lower[0])),
            )
        if np.median(across) < 6 or observed > max(3, 0.022 * span):
            return reject(name + " junction is missing from the local photograph")
    if cloth_gap > 4:
        return reject("owning textile interrupted along the exterior wall")
    cloth_path = _fabric_margin(f, path)
    if cloth_path is None:
        return reject("cloth-side edge cannot be located along the wall")
    evidence["clothSideOffsetMedianPx"] = float(
        np.median(cloth_path[:, 0] - path[:, 0])
    )
    path = cloth_path
    evidence["proposalPx"] = path.tolist()
    owner = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(owner, [np.rint(arm).astype(np.int32)], 1)
    to_face = cv2.distanceTransform(1 - owner, cv2.DIST_L2, 5)
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    q = np.column_stack([np.interp(np.linspace(0, s[-1], 101), s, p) for p in path.T])
    px = np.rint(q).astype(int)
    distance = to_face[px[:, 1], px[:, 0]]
    evidence["outsideByMoreThanOnePx"] = float(np.mean(distance > 1))
    evidence["maxSpillPx"] = float(distance.max())
    # Retain the stock spill as a diagnostic. The caller verifies the finished
    # route against independent estimates of the photographed fabric boundary.
    if min(medians) < 5:
        return reject("exterior fabric identity disappears within route")
    if max(offsets, default=float("inf")) > max(3, 0.02 * height):
        return reject("wall conflicts with adjacent unoccluded sections")
    return dict(
        accepted=True,
        reason="both tape ends and full exterior supported",
        pathPx=path.tolist(),
        evidence=evidence,
    )
