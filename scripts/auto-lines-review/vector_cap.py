"""Register the two walls and the foot of a rolled front cap on the source photo."""

import cv2
import numpy as np


def registered_roll_base(record, crown, edges, detections):
    if not record or not crown:
        return None
    size = edges.size
    center = size * np.array(
        [(crown["x1"] + crown["x2"]) / 2, (crown["y1"] + crown["y2"]) / 2]
    )
    owners = [np.float32(p) for c, q, p in detections if c in (0, 1) and q >= 0.45]
    if not owners:
        return None
    owner = max(owners, key=lambda p: cv2.pointPolygonTest(p, tuple(center), True))
    if cv2.pointPolygonTest(owner, tuple(center), True) < 0:
        return None
    for face in record["faces"]:
        poly = np.float32(np.array(face["points"]) * size)
        if cv2.pointPolygonTest(poly, tuple(center), True) < 0:
            continue
        x, y, w, h = cv2.boundingRect(poly)
        if (
            not 0.2 < h / size[1] < 0.9
            or not 0.2 < w / h < 1.1
            or abs(center[1] - (y + w * 0.5)) > 0.48 * w
        ):
            continue
        mask = np.zeros(tuple(size[::-1]), np.uint8)
        cv2.fillPoly(mask, [np.int32(poly)], 1)
        bands = []
        for t in (0.19, 0.56, 0.74, 0.92, 0.982):
            yy = int(y + t * (h - 1))
            xs = np.flatnonzero(mask[yy])
            if len(xs) < 4:
                break
            bands.append(np.array([[xs[0], yy], [xs[-1], yy]], dtype=float))
        if len(bands) != 5:
            continue
        spans = np.array([b[1, 0] - b[0, 0] for b in bands])
        if (
            min(spans[1:]) < 0.28 * w
            or max(spans[1:]) > 0.80 * spans[0]
            or np.ptp(spans[1:]) > 0.15 * w
        ):
            continue
        if any(
            cv2.pointPolygonTest(owner, tuple(p), True) < -0.06 * w
            for p in np.concatenate(bands)
        ):
            continue
        # The narrow stem and broad roll identify the cap. Register both walls
        # and their common foot separately before accepting that identity.
        radius = max(3, round(0.09 * w))
        foot = bands[-1].copy()
        foot[:, 1] = y + h - 1

        def trace(a, b):
            p = edges.follow(np.linspace(a, b, 51) / size, radius)
            if p is None or min(edges.support(v) for v in np.array_split(p, 5)) < 0.7:
                return None
            return p * size

        base = trace(*foot)
        walls = [trace(a, b) for a, b in zip(bands[1], foot)]
        if base is None or any(v is None for v in walls):
            continue
        if any(
            np.linalg.norm(base[k] - wall[-1]) > 0.14 * w
            for k, wall in zip((0, -1), walls)
        ):
            continue
        for k, wall in zip((0, -1), walls):
            base[k, 0] = wall[-1, 0]
        ps = (
            cv2.approxPolyDP(np.float32(base), max(1, 0.014 * w), False).reshape(-1, 2)
            / size
        )
        if len(ps) < 2:
            continue
        return dict(
            label="C2",
            x1=ps[0, 0],
            y1=ps[0, 1],
            x2=ps[-1, 0],
            y2=ps[-1, 1],
            isCurve=len(ps) > 2,
            curvePoints=ps.tolist(),
            geometrySource="Baidu cap registered to the two stem walls and their lower edge",
        )
    return None
