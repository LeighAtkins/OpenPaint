"""Recognize two squared arm exteriors seated on one photographed front apron."""

import itertools

import cv2
import numpy as np


def _instances(observation, prompt, minimum_score):
    width, height = observation["size"]
    for obj in observation["masks"].get(prompt, ()):
        if obj["confidence"] < minimum_score:
            continue
        poly = np.rint(obj["points"]).astype(np.int32)
        mask = np.zeros((height, width), np.uint8)
        cv2.fillPoly(mask, [poly], 1)
        x, y, w, h = cv2.boundingRect(mask)
        if w and h:
            yield dict(mask=mask, polygon=obj["points"], box=(x, y, w, h),
                       confidence=float(obj["confidence"]))


def _same_owner(part, others):
    a = part["mask"]
    return max((float(np.count_nonzero(a & b["mask"]) /
                      max(1, np.count_nonzero(a | b["mask"]))) for b in others), default=0.0)


def _wall(part, side, lab):
    """A track arm has a long straight outside wall meeting a receding crown.

    A projecting rolled nose is outside the extrapolated wall before the turn.
    Measure both the overshoot and the length of the straight portion.
    """
    x, y, width, height = part["box"]
    rows = np.arange(height)
    face = part["mask"][y:y + height, x:x + width]
    outer = x + (np.argmax(face, axis=1) if side == "left"
                 else width - 1 - np.argmax(face[:, ::-1], axis=1))
    outward = -1 if side == "left" else 1
    outside = outer * outward
    trunk = (rows >= .63 * height) & (rows <= .91 * height)
    slope, intercept = np.polyfit(rows[trunk], outside[trunk], 1)
    off = outside - (intercept + slope * rows)
    eps = max(2, .015 * height)
    # Find the first sustained encounter with the outside wall. Searching
    # upwards from the foot alone can mistake a wide roll for a square crown.
    smooth = cv2.GaussianBlur(off.astype(np.float32)[:, None], (1, 0), max(1, .012 * height)).ravel()
    reaches = np.flatnonzero(smooth[:round(.57 * height)] >= -eps)
    if not len(reaches):
        return None
    turn = int(reaches[0])
    # A squared arm and a rising shoulder can have identical lower cap walls.
    # Perspective preserves a straight crown edge; compare perpendicular bow
    # between its ends, excluding the rounded end turns of upholstered rails.
    if turn < max(8, .07 * height):
        return None
    crown = (rows >= .06 * turn) & (rows <= .94 * turn)
    y0, y1 = np.quantile(rows[crown], [.07, .93])
    x0, x1 = np.interp([y0, y1], rows, outside)
    crown_slope = (x1 - x0) / (y1 - y0)
    crown_chord = x0 + crown_slope * (rows[crown] - y0)
    bow = np.abs(outside[crown] - crown_chord) / np.hypot(1., crown_slope)
    span = (rows >= turn + .035 * height) & (rows <= .91 * height)
    overshoot = float(np.percentile(off[(rows >= .06 * height) & (rows <= .85 * height)], 98) / height)
    error = float(np.percentile(np.abs(off[span]), 95) / height)
    # Lateral colour separation at the exterior of the fitted wall. This is
    # checked on the source pixels independently of the segmentation score.
    idx = rows[span]
    reach = max(3, round(.018 * height))
    xin = np.clip(outer[idx] - outward * reach, 0, lab.shape[1] - 1)
    xout = np.clip(outer[idx] + outward * reach, 0, lab.shape[1] - 1)
    colour = np.linalg.norm(lab[y + idx, xin] - lab[y + idx, xout], axis=1)
    return dict(turn=[int(outer[turn]), int(y + turn)], turnFraction=turn / height,
                exteriorSlope=float(slope), wallResidual95=error, crownOvershoot98=overshoot,
                crownBow90=float(np.percentile(bow, 90) / height),
                materialContrastFraction=float(np.mean(colour >= 8)),
                lowerWidthFraction=float(np.median(face[trunk].sum(axis=1)) / height))


def _candidate(rgb, observation):
    w, h = observation["size"]
    if rgb.shape[:2] != (h, w):
        return None, {"reason": "observation frame mismatch"}
    lab = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2LAB).astype(np.float32)
    arms = list(_instances(observation, "armrest", .50))
    faces = list(_instances(observation, "front face of sofa arm", .40))
    bases = list(_instances(observation, "front base panel of sofa", .50))
    caps = []
    for cap in _instances(observation, "square sofa arm", .55):
        x, y, cw, ch = cap["box"]
        if (min(x, y, w - x - cw, h - y - ch) < 2 or ch < max(32, .13 * h)
                or cw > .85 * ch or cw < 8):
            continue
        agreements = [_same_owner(cap, group) for group in (arms, faces)]
        if min(agreements) >= .70:
            cap["agreement"] = agreements
            caps.append(cap)

    best = None
    for a, b in itertools.combinations(caps, 2):
        left, right = sorted((a, b), key=lambda item: item["box"][0])
        lx, ly, lw, lh = left["box"]
        rx, ry, rw, rh = right["box"]
        gap = rx - (lx + lw)
        if (gap < .12 * w or min(lh,rh) < .60 * max(lh,rh)
                or abs((ly + lh) - (ry + rh)) > .33 * max(lh,rh)):
            continue
        # The two feet must meet the same central panel, near its ends. This
        # rejects unrelated chairs in a room and most single-arm sectionals.
        for base in bases:
            bx, by, bw, bh = base["box"]
            if not (lx - .3 * lw <= bx <= lx + lw + .10 * gap and
                    rx - .10 * gap <= bx + bw <= rx + 1.30 * rw and
                    bw > 1.6 * bh):
                continue
            dist = cv2.distanceTransform(1 - base["mask"], cv2.DIST_L2, 5)
            feet = []
            for cap in (left, right):
                cx, cy, ww, hh = cap["box"]
                ys, xs = np.nonzero(cap["mask"])
                bottom = ys >= cy + .88 * hh
                feet.append(float(np.percentile(dist[ys[bottom], xs[bottom]], 8) / hh))
            if max(feet) > .11:
                continue
            walls = [_wall(left, "left", lab), _wall(right, "right", lab)]
            if any(wall is None for wall in walls):
                continue
            evidence = dict(method="bilateral-track-arm-and-front-apron", workingSize=[w,h],
                            wall=dict(zip(("left","right"), walls)), baseBox=list(base["box"]),
                            footDistanceOverArmHeight=feet,
                            squarePromptConfidence=[left["confidence"],right["confidence"]],
                            armAndFaceIoU=[left["agreement"],right["agreement"]])
            weak = []
            for wall in walls:
                if wall["crownBow90"] > .025:
                    weak.append("crown recedes along a curved shoulder")
                elif (wall["wallResidual95"] > .026 or wall["crownOvershoot98"] > .028
                        or abs(wall["exteriorSlope"]) > .42 or
                        not .065 <= wall["lowerWidthFraction"] <= .53 or
                        wall["materialContrastFraction"] < .55):
                    weak.append("outer profile or photographic boundary")
            rank = (not weak, min(left["confidence"],right["confidence"]) + base["confidence"] - max(feet))
            if best is None or rank > best[0]:
                evidence["reason"] = weak[0] if weak else "paired straight exterior walls on common base"
                best = (rank, left, right, evidence)
    if best is None:
        return None, {"reason":"no complete corroborated arm pair sharing one front apron"}
    _, left, right, evidence = best
    if not best[0][0]:
        return None, evidence
    return dict(left=left["polygon"], right=right["polygon"], evidence=evidence), evidence


def select_square_front(rgb, observation):
    """Only call as a fallback for an unresolved standard front."""
    return _candidate(rgb, observation)[0]
