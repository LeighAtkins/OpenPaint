"""Detect a photographed side return between an existing L2 tip and the actual rear-facing cloth."""

import cv2
import numpy as np
from PIL import Image


def _line(line, size):
    if not line or any(k not in line for k in ("x1", "y1", "x2", "y2")):
        return None
    xy = (
        np.array([[line["x1"], line["y1"]], [line["x2"], line["y2"]]], dtype=float)
        * size
    )
    if not np.isfinite(xy).all() or np.any(xy < 0) or np.any(xy >= size):
        return None
    return xy if xy[0, 0] < xy[1, 0] else xy[::-1]


def _sample(field, x, y):
    x, y = np.broadcast_arrays(x, y)
    return field[
        np.clip(np.rint(y).astype(int), 0, field.shape[0] - 1),
        np.clip(np.rint(x).astype(int), 0, field.shape[1] - 1),
    ]


def _grow(field, ys, prior, offsets, inward, bank, down):
    # Compete candidate side seams across the whole panel. At a valid seam the
    # inward bank resembles other rear-face stations along the same scanline.
    x = prior[:, None] + inward * offsets[None, :]
    y = ys[:, None]
    a = _sample(field, x + inward * bank, y)
    b = _sample(field, x - inward * bank, y)
    plane = np.median(
        np.stack(
            [
                _sample(field, prior[:, None] + inward * (offsets[-1] + t), y)
                for t in (5, 12, 21)
            ]
        ),
        axis=0,
    )
    fringe = _sample(field, x - inward * (bank + 3), y)
    difference = a - b
    unit = difference / np.maximum(1, np.linalg.norm(difference, axis=2, keepdims=True))
    signed = ((plane - fringe) * unit).sum(2)
    close = np.linalg.norm(a - plane, axis=2)
    far = np.linalg.norm(fringe - plane, axis=2)
    strong = np.linalg.norm(difference, axis=2)
    quality = (
        np.minimum(52, strong)
        + 0.45 * np.clip(signed, -25, 45)
        + 0.35 * np.clip(far - close, -25, 45)
        - 0.45 * np.minimum(65, close)
        - 0.13 * np.abs(offsets)[None, :]
    )
    order = np.arange(len(ys)) if down else np.arange(len(ys))[::-1]
    ids = np.arange(len(offsets))
    near = np.arange(-2, 3)[:, None]
    hist = []
    state = quality[order[0]].copy()
    if down:
        state -= 2 * np.abs(offsets)
    for i, j in zip(order, order[1:]):
        neighbors = np.clip(ids[None] + near, 0, len(ids) - 1)
        opts = state[neighbors] - 2.4 * np.abs(x[i, neighbors] - x[j][None, :])
        best = opts.argmax(0)
        hist.append(neighbors[best, ids])
        state = quality[j] + opts[best, ids]
    path = [state.argmax()]
    for parent in reversed(hist):
        path.append(parent[path[-1]])
    ix = np.array(path[::-1]) if down else np.array(path)
    rows = np.arange(len(ys))
    return x[rows, ix], strong[rows, ix], signed[rows, ix]


def _side(field, upper, lower, inward, size, hem_slope):
    dy = lower[1] - upper[1]
    if dy < 55:
        return None, {
            "reason": "upper and lower sides do not define a resolvable rear upright"
        }
    y = np.arange(np.ceil(upper[1] + 3), np.floor(lower[1] - 2) + 1)
    if len(y) < 40:
        return None, {"reason": "short upright"}
    base = np.interp(y, [upper[1], lower[1]], [upper[0], lower[0]])
    reach = int(np.clip(np.ceil(dy * 0.14), 12, 45))
    offsets = np.arange(-5, reach + 1)
    p, a, sa = _grow(field, y, base, offsets, inward, 1.5, True)
    q, b, sb = _grow(field, y, base, offsets, inward, 3.0, False)
    axis = 0.5 * (p + q)
    Y = y[:, None]

    def at(x):
        return _sample(field, x, y if np.ndim(x) == 1 else Y)

    lower_witness = (y >= lower[1] - min(55, 0.22 * dy)) & (y <= lower[1] - 4)
    if np.count_nonzero(lower_witness) < 10:
        return None, {"reason": "no lower material witness"}
    # A true return has its own cloth strip, with contact against the named
    # position, a distinct inboard panel seam, and a further *outside* edge.
    # A rim shadow or a distant background edge alone cannot establish that.
    inside = at(axis + inward * 6)
    rear = np.median(np.stack([at(axis + inward * t) for t in (11, 17, 25)]), axis=0)
    gap = (axis - base) * inward
    strip_positions = np.stack(
        [axis - inward * gap * t for t in (0.32, 0.5, 0.68)], axis=1
    )
    strip = np.median(at(strip_positions), axis=1)
    material = np.linalg.norm(strip - rear, axis=1)
    variation = np.linalg.norm(inside - rear, axis=1)
    ds = strip - rear
    ds /= np.maximum(1, np.linalg.norm(ds, axis=1, keepdims=True))
    strip_persistence = np.min(
        ((at(strip_positions) - rear[:, None]) * ds[:, None]).sum(2), axis=1
    )
    # Check an additional outer boundary without counting the strong inboard
    # seam twice. Search only in the narrow corridor adjoining the named end.
    trial = np.arange(-7, 4)
    wallx = base[:, None] + inward * trial[None, :]
    out = at(wallx - inward * 2)
    inn = at(wallx + inward * 2)
    ext = np.linalg.norm(inn - out, axis=2)
    fi = np.linalg.norm(inn - strip[:, None, :], axis=2)
    fo = np.linalg.norm(out - strip[:, None, :], axis=2)
    evidence = (
        ext - 0.43 * fi + 0.28 * np.clip(fo - fi, -30, 30) - 0.4 * abs(trial)[None]
    )
    winner = evidence.argmax(1)
    idx = np.arange(len(y))
    ox = wallx[idx, winner]
    outside_verified = (
        (ext[idx, winner] >= 8)
        & (fo[idx, winner] >= fi[idx, winner] + 4)
        & ((axis - ox) * inward >= 5)
    )
    corroborated = (
        (np.abs(p - q) <= 3) & (np.minimum(a, b) >= 6) & (np.minimum(sa, sb) >= 2)
    )
    foreign = (
        (gap >= 5)
        & (material >= 16)
        & (material >= variation + 8)
        & (strip_persistence >= 12)
        & outside_verified
        & corroborated
    )
    # The positive foreign-cloth observation must persist to the proposed
    # terminal location, rather than merely appearing farther up the arm.
    tip = (y >= lower[1] - 10) & (y <= lower[1] - 3)

    def frac(mask, part):
        return float(np.mean(mask[part])) if np.any(part) else 0.0

    groups = np.array_split(np.arange(len(y)), 4)
    deep = [float(np.mean(corroborated[g])) for g in groups]
    diagnostics = dict(
        wholeUprightEvidence=deep,
        agreementLower=frac(corroborated, lower_witness),
        foreignClothLower=frac(foreign, lower_witness),
        foreignClothAtTip=frac(foreign, tip),
        outsideLower=frac(outside_verified, lower_witness),
        inwardDistancePx=float(np.median(gap[tip])),
        medianMaterialSeparation=float(np.median(material[lower_witness])),
        medianRearVariation=float(np.median(variation[lower_witness])),
    )
    # The L2 line is only a broad height seed. Near a rounded or sloped hem,
    # fixed rows above the tip can fall onto the floor. Seek the termination of
    # the actual displaced material at multiple positions across the strip.
    near_rows = foreign & (y >= lower[1] - 24) & (y <= lower[1] - 8)
    hem_points = []
    end_gap = float(np.median(gap[tip]))
    if np.sum(near_rows) >= 5 and end_gap >= 5:
        target = np.median(strip[near_rows], axis=0)
        deck = np.median(rear[near_rows], axis=0)
        fractions = np.linspace(0.25, 0.75, 7)
        cx = lower[0] + inward * end_gap * fractions[:, None]
        cy = lower[1] + np.arange(-10, 7)[None, :]
        above = _sample(field, cx, cy - 2)
        before = _sample(field, cx, cy - 5)
        below = _sample(field, cx, cy + 2)
        fits = np.maximum(
            np.linalg.norm(above - target, axis=2),
            np.linalg.norm(before - target, axis=2),
        )
        other = np.linalg.norm(below - target, axis=2)
        rear_distance = np.linalg.norm(above - deck, axis=2)
        terminal = np.minimum(other - fits, rear_distance - fits) - 0.22 * fits
        best = terminal.argmax(1)
        rr = np.arange(len(fractions))
        for j in rr:
            i = best[j]
            if terminal[j, i] >= 8 and fits[j, i] <= 0.64 * float(
                np.linalg.norm(target - deck)
            ):
                hem_points.append([float(cx[j, 0]), float(cy[0, i])])
    # At the panel end of the strip its photographed hem must actually arrive
    # at the named L2 span. A fabric patch cutting off the stripe earlier can
    # create another real material edge while removing this required contact.
    tip_join = False
    if len(hem_points) >= 2:
        last = np.array(hem_points[-2:])
        line_y = lower[1] + hem_slope * (last[:, 0] - lower[0])
        tip_join = bool(np.all(np.abs(last[:, 1] - line_y) <= 3))
    diagnostics["actualHemWitnesses"] = len(hem_points)
    diagnostics["returnHemMeetsL2"] = tip_join
    # The rear/facing seam must be observable in every quarter; lower material
    # alone can equally describe carpet at a leg or a patch on the rear face.
    if min(deep) < 0.40 or diagnostics["agreementLower"] < 0.70:
        return None, dict(
            reason="inboard upright not continuously corroborated", **diagnostics
        )
    if diagnostics["foreignClothLower"] < 0.62 or len(hem_points) < 5 or not tip_join:
        return None, dict(
            reason="no sustained different cloth bracketed by two edges at L2",
            **diagnostics,
        )
    rows = np.flatnonzero(foreign & lower_witness)[
        :: max(1, int(np.sum(foreign & lower_witness) // 7))
    ]

    def norm(x, yy):
        return (np.column_stack((x, yy)) / size).tolist()

    evidence = dict(
        side="left" if inward == 1 else "right",
        namedTip=(lower / size).tolist(),
        observedInboardSeam=norm(
            axis[:: max(1, len(y) // 30)], y[:: max(1, len(y) // 30)]
        ),
        rearClothWitnesses=norm(axis[rows] + inward * 6, y[rows]),
        returnClothWitnesses=norm(strip_positions[rows, 1], y[rows]),
        returnHemWitnesses=(np.array(hem_points) / size).tolist(),
        outerReturnBoundary=norm(ox[rows], y[rows]),
        **diagnostics,
    )
    return evidence, dict(
        reason="an adjoining material strip lies between the tip and the rear face",
        **diagnostics,
    )


def inspect_return_conflict(rgb, line, upper_line=None):
    """Return overall result plus both sides' diagnostics. Input annotations are normalized."""
    if (
        upper_line is None
        or not line
        or line.get("label") != "L2"
        or upper_line.get("label") != "L1"
    ):
        return None, {"reason": "named upper and lower rear-panel spans required"}
    image = Image.fromarray(rgb)
    image.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    size = np.array(image.size)
    upper = _line(upper_line, size)
    lower = _line(line, size)
    if upper is None or lower is None:
        return None, {"reason": "invalid named geometry"}
    f = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2LAB).astype("f")
    f = cv2.GaussianBlur(f, (3, 3), 0.8)
    sides = {}
    out = []
    if lower[1, 0] - lower[0, 0] < 24:
        return None, {"reason": "rear span too narrow"}
    slope = (lower[1, 1] - lower[0, 1]) / (lower[1, 0] - lower[0, 0])
    for i, sg in enumerate((1, -1)):
        match, diag = _side(f, upper[i], lower[i], sg, size, slope)
        sides["left" if sg == 1 else "right"] = diag
        if match:
            out.append(match)
    return (
        dict(
            reason="The L2 endpoint is on an adjoining side return.",
            method="rear-return-material",
            workingSize=size.tolist(),
            sides=out,
        )
        if out
        else None
    ), sides


def observe_return_conflict(rgb, line, upper_line=None):
    """Return affirmative conflict evidence or None. Does not select a replacement tape."""
    return inspect_return_conflict(rgb, line, upper_line)[0]
