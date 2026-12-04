"""Register an existing central fixed-back height to a continuous sewn join."""

import cv2
import numpy as np


def _edge(light, x, y, radius):
    # Find the same approximately transverse border independently to each
    # side of the stitch. A local highlight confined to the stitch is insufficient.
    x, y = round(x), round(y)
    ys = np.arange(y - radius, y + radius + 1)
    contacts = []
    for xs in (np.arange(x - 11, x - 3), np.arange(x + 4, x + 12)):
        contrast = np.abs(light[np.ix_(ys + 1, xs)] - light[np.ix_(ys - 1, xs)]).mean(
            axis=1
        )
        peak = contrast.argmax()
        if contrast[peak] < 12 or peak in (0, len(ys) - 1):
            return None
        contacts.append(ys[peak])
    if abs(contacts[0] - contacts[1]) > 4:
        return None
    return float(np.mean(contacts))


def _find_join(rgb, line, *, interior_only=False):
    h, w = rgb.shape[:2]
    start, end = [np.array([line["x" + s] * w, line["y" + s] * h]) for s in ("1", "2")]
    if start[1] > end[1]:
        start, end = end, start
    height = end[1] - start[1]
    if height < 65 or abs(start[0] - end[0]) > 0.18 * height:
        return None
    # The coarse backrest mask can end in the bloom above a light-colored
    # crown. Search for the photographed border on both sides of the join.
    radius = max(5, round(0.06 * height))
    search = int(np.clip(0.13 * height, 12, 34))
    if (
        min(start[1], h - end[1] - 1) < radius + 2
        or min(start[0], end[0], w - start[0], w - end[0]) < search + 18
    ):
        return None
    # Only the central backrest corridor can supply this measurement. Cropping
    # the color image first also bounds the cost on full-size phone photographs.
    x0 = max(0, int(min(start[0], end[0])) - search - 18)
    x1 = min(w, int(max(start[0], end[0])) + search + 19)
    y0 = max(0, int(start[1]) - radius - 8)
    y1 = min(h, int(end[1]) + radius + 9)
    origin = np.array([x0, y0])
    start -= origin
    end -= origin
    light = cv2.cvtColor(rgb[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY).astype(np.float32)
    # A sewn groove on quiet cloth has a dark thread/channel and a narrow bright
    # lip. Require both relative to the neighbouring cloth at every height.
    light = cv2.GaussianBlur(light, (1, 5), 0)
    left = np.roll(light, 5, axis=1)
    right = np.roll(light, -5, axis=1)
    high = cv2.dilate(light, np.ones((1, 5), np.uint8))
    low = cv2.erode(light, np.ones((1, 5), np.uint8))
    strength = np.minimum(high - np.maximum(left, right), np.minimum(left, right) - low)
    strength = cv2.GaussianBlur(strength, (3, 5), 0)
    # Contrast must be localized; pervasive weave, barcode stripes or repeated
    # pleats cannot identify a central sewn join independently of the old path.
    background = np.minimum(
        np.maximum(0, np.roll(strength, 9, axis=1)),
        np.maximum(0, np.roll(strength, -9, axis=1)),
    )
    evidence = strength - background
    lo, hi = np.meshgrid(
        np.arange(-search, search + 1, 1.0), np.arange(-search, search + 1, 1.0)
    )
    a = (start[0] + lo).ravel()
    b = (end[0] + hi).ravel()
    allowed = np.abs(a - b) < 0.18 * height
    a, b = a[allowed], b[allowed]
    y = np.arange(round(start[1] + 0.055 * height), round(end[1] - 0.055 * height) + 1)
    t = (y - start[1]) / height
    x = np.rint(a[:, None] * (1 - t) + b[:, None] * t).astype(int)
    scores = evidence[y, x]
    segments = np.stack(
        [np.median(v, axis=1) for v in np.array_split(scores, 10, axis=1)], axis=1
    )
    if interior_only:
        # A cover can remove a contact or a short part of the stitch. The
        # remaining pixels can rule out a route, but cannot supply a new one.
        # Score the eight best blocks so that a gap of up to two blocks does
        # not move the winner to a different, locally brighter fold.
        ranked = np.sort(segments, axis=1)
        score = np.median(segments, axis=1) + ranked[:, 2]
        win = score.argmax()
        if ranked[win, 2] < 2.5 or np.median(segments[win]) < 4:
            return None
        # A distinct parallel stitch would make the claimed contradiction
        # ambiguous, even if the existing route itself has weak support.
        competitors = (abs(a - a[win]) > 6) & (abs(b - b[win]) > 6)
        if np.any(competitors) and score[competitors].max() >= 0.65 * score[win]:
            return None
        incumbent_x = np.rint(start[0] + (end[0] - start[0]) * t).astype(int)
        displacement = x[win] - incumbent_x
        better = scores[win] - evidence[y, incumbent_x]
        # The separated stitch must dominate the actual incumbent at the same
        # photographed heights over at least half the measured face.
        separated = (
            (np.abs(displacement) >= max(3, 0.025 * height))
            & (better >= 2)
            & (scores[win] > 2)
        )
        supported = np.array([v.mean() >= 0.65 for v in np.array_split(separated, 10)])
        consecutive = np.convolve(supported, np.ones(3), mode="valid")
        if supported.sum() < 5 or consecutive.max() < 3:
            return None
        ys = np.array_split(y, 10)
        centers = np.array([np.mean(block) for block in ys])
        xs = a[win] + (b[win] - a[win]) * (centers - start[1]) / height
        return np.column_stack([xs + x0, centers + y0]), supported
    score = np.median(segments, axis=1) + np.min(segments, axis=1)
    win = score.argmax()
    if (
        segments[win].min() < 2.5
        or np.median(segments[win]) < 4
        or np.mean(scores[win] > 2) < 0.82
    ):
        return None
    competitors = (abs(a - a[win]) > 8) & (abs(b - b[win]) > 8)
    if np.any(competitors) and score[competitors].max() > 0.72 * score[win]:
        return None
    top = _edge(light, a[win], start[1], radius)
    base = _edge(light, b[win], end[1], radius)
    if top is None or base is None:
        return None
    slope = (b[win] - a[win]) / height

    def station(yy):
        return [float(a[win] + slope * (yy - start[1])), float(yy)]

    for edge, sign in ((top, 1), (base, -1)):
        ys = np.rint(edge + sign * np.arange(4, max(9, round(0.075 * height)))).astype(
            int
        )
        xs = np.rint(a[win] + slope * (ys - start[1])).astype(int)
        if np.percentile(evidence[ys, xs], 65) < 2.5:
            return None
    return np.asarray([station(top), station(base)]) + origin, float(
        np.mean(scores[win] > 2)
    )


def center_seam_contradiction(rgb, line):
    """Identify a sustained competing join; these witnesses are not tape ends."""
    if line.get("isCurve") or len(line.get("curvePoints", [])) > 2:
        return None
    primary = _find_join(rgb, line, interior_only=True)
    if primary is None:
        return None
    size = np.array(rgb.shape[1::-1])
    # The repeat verifies the lateral displacement of a thin groove. A small
    # resampling perturbation preserves more of its narrow contrast pair than
    # the stronger downsampling used to accept an entire measurement.
    other_size = np.rint(size * 0.90).astype(int)
    smaller = cv2.resize(rgb, tuple(other_size), interpolation=cv2.INTER_AREA)
    repeat = _find_join(smaller, line, interior_only=True)
    if repeat is None:
        return None
    path, selected = primary
    other_path, other_selected = repeat
    common = selected & other_selected
    if common.sum() < 5:
        return None
    path = path[common]
    other = (other_path + 0.5) * size / other_size - 0.5
    disagreement = np.abs(path[:, 0] - np.interp(path[:, 1], other[:, 1], other[:, 0]))
    if disagreement.max() > 2:
        return None
    return dict(
        reason="A distinct center stitch lies away from the proposed height over the backrest. The complete stitch and both junctions could not be registered.",
        method="competing-fixed-back-stitch",
        interiorWitnesses=(path / size).tolist(),
        repeatMaxLateralPx=float(disagreement.max()),
        workingSize=size.tolist(),
    )


def register_center_seam(rgb, line):
    """Retain the existing A3 unless both scales identify the same sewn junctions."""
    primary = _find_join(rgb, line)
    if primary is None:
        return line
    size = np.array(rgb.shape[1::-1])
    secondary_size = np.rint(0.75 * size).astype(int)
    smaller = cv2.resize(rgb, tuple(secondary_size), interpolation=cv2.INTER_AREA)
    secondary = _find_join(smaller, line)
    if secondary is None:
        return line
    path, fraction = primary
    second_path = (secondary[0] + 0.5) * size / secondary_size - 0.5
    deviations = np.linalg.norm(path - second_path, axis=1)
    if np.max(deviations) > 1.5:
        return line
    top, bottom = (path / size).tolist()
    # A previously curved A3 can carry an old control point. All consumers of
    # curvePoints take these two registered contacts as the measured route.
    return dict(
        line,
        x1=top[0],
        y1=top[1],
        x2=bottom[0],
        y2=bottom[1],
        isCurve=False,
        curvePoints=[top, bottom],
        faceOwner="center of the fixed backrest",
        geometrySource="Follow the center stitch from the top upholstery edge down to the seat/deck junction.",
        physicalLandmarks=[
            dict(feature="center stitch meets the top upholstery edge", point=top),
            dict(feature="center stitch meets the seat/deck junction", point=bottom),
        ],
        geometryEvidence=dict(
            method="fixed-back-center-stitch",
            workingSize=size.tolist(),
            secondarySize=secondary_size.tolist(),
            repeatTipDeviationPx=deviations.tolist(),
            visibleStitchFraction=fraction,
            secondaryStitchFraction=secondary[1],
        ),
    )
