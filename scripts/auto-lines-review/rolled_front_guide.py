"""Guide-only evidence on images whose standard-front review returned no guide or paths."""

import itertools
import cv2
import numpy as np

GUIDE_LABELS = "A1 A2 A3 B1 B2 C1 C2 C3 C4 C5 D E1".split()


def instances(stock, prompt, threshold):
    width, height = stock["size"]
    for obj in stock["masks"].get(prompt, []):
        if obj["confidence"] < threshold:
            continue
        mask = np.zeros((height, width), np.uint8)
        cv2.fillPoly(mask, [np.int32(obj["points"])], 1)
        x, y, w, h = cv2.boundingRect(mask)
        if not w or not h:
            continue
        yield dict(
            mask=mask,
            bounds=(x, y, x + w, y + h),
            center=(x + w / 2, y + h / 2),
            score=obj["confidence"],
        )


def iou(a, b):
    return np.count_nonzero(a & b) / max(1, np.count_nonzero(a | b))


def nose_evidence(part, side):
    x0, y0, x1, y1 = part["bounds"]
    height = y1 - y0
    mask = part["mask"][y0:y1, x0:x1]
    if side == "left":
        mask = mask[:, ::-1]
    # Increasing x means further out of the arm in this per-arm coordinate system.
    edge = mask.shape[1] - 1 - np.argmax(mask[:, ::-1], axis=1)
    q = np.arange(height) / height
    smooth = cv2.GaussianBlur(
        edge.astype(np.float32).reshape(-1, 1), (1, 0), max(1.0, height * 0.015)
    ).ravel()
    if height < 32:
        return None

    # A rounded lobe turns inward and then settles into the descending wall.
    # This local bend also survives when the loose cover has a second bulge below.
    def at(station):
        return np.interp(station, q, smooth) / height

    measured = []
    for nose in np.arange(0.15, 0.76, 0.025):
        for reach in (0.10, 0.15, 0.20):
            if nose + 2 * reach > 0.97:
                continue
            a, b, c = [at(t) for t in (nose, nose + reach, nose + 2 * reach)]
            if a < at(nose - 0.06) or a < at(nose + 0.04):
                continue
            drop = a - b
            gain = a - 2 * b + c
            measured.append((min(drop, gain), nose, reach))
    local = max(measured, default=(0, 0, 0))
    return dict(
        localShoulder=round(float(local[0]), 4),
        localNose=round(float(local[1]), 4),
        reach=float(local[2]),
    )


def pair_evidence(stock):
    w, h = stock["size"]
    rolls = list(instances(stock, "rolled sofa arm", 0.70))
    faces = list(instances(stock, "front face of sofa arm", 0.50))
    bases = list(instances(stock, "front base panel of sofa", 0.45))
    options = []
    for aa, bb in itertools.combinations(rolls, 2):
        l, r = sorted((aa, bb), key=lambda a: a["center"][0])
        if not (
            r["center"][0] - l["center"][0] > 0.33 * w
            and l["bounds"][2] < r["bounds"][0]
        ):
            continue
        hs = [p["bounds"][3] - p["bounds"][1] for p in (l, r)]
        if min(hs) < 0.12 * h or min(hs) < 0.38 * max(hs):
            continue
        if abs(l["center"][1] - r["center"][1]) > 0.60 * max(hs):
            continue
        match = [
            max((iou(p["mask"], f["mask"]) for f in faces), default=0.0) for p in (l, r)
        ]
        if min(match) < 0.65:
            continue
        for base in bases:
            x0, y0, x1, y1 = base["bounds"]
            gap = r["bounds"][0] - l["bounds"][2]
            if x0 > l["bounds"][2] + 0.12 * gap or x1 < r["bounds"][0] - 0.12 * gap:
                continue
            gap_center = (l["bounds"][2] + r["bounds"][0]) / 2
            if not x0 < gap_center < x1:
                continue
            # Some arms terminate at the skirt junction, others at the lower end
            # of the body panel. Require fabric support in the actual mask.
            max_dist = []
            dist = cv2.distanceTransform(1 - base["mask"], cv2.DIST_L2, 3)
            for p, ph in zip((l, r), hs):
                yy, xx = np.nonzero(p["mask"])
                bottom = yy >= p["bounds"][1] + 0.58 * ph
                max_dist.append(
                    float(np.percentile(dist[yy[bottom], xx[bottom]], 5) / ph)
                )
            if max(max_dist) > 0.25:
                continue
            profile = [
                nose_evidence(p, side) for p, side in zip((l, r), ("left", "right"))
            ]
            if None in profile:
                continue
            merit = (
                min(l["score"], r["score"]) + min(match) + base["score"] - max(max_dist)
            )
            options.append(
                (
                    merit,
                    dict(
                        arms=[l["bounds"], r["bounds"]],
                        maskAgreement=match,
                        baseBounds=base["bounds"],
                        baseDistances=max_dist,
                        profiles=profile,
                    ),
                )
            )
    return max(options, key=lambda v: v[0])[1] if options else None


def propose_rolled_front(
    view, current_guide, current_lines, stock, labels=GUIDE_LABELS
):
    """A supplemental fit only ever exposes unresolved guide labels."""
    if view != "front_standard" or current_guide or current_lines or not stock:
        return None
    pair = pair_evidence(stock)
    if pair is None or any(p["localShoulder"] < 0.04 for p in pair["profiles"]):
        return None
    return dict(
        guide="rolled-front", lines=[], missing=list(labels), familyEvidence=pair
    )
