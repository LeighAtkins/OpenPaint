"""Fit a square arm's transverse piping where it meets the upright cap wall."""

import cv2
import numpy as np


def square_crown(rgb, detections, crown, height):
    size = np.array(rgb.shape[1::-1])
    hint = np.array([[crown["x1"], crown["y1"]], [crown["x2"], crown["y2"]]]) * size
    outer = np.array(height["curvePoints"]) * size
    toward = 1 if outer[0, 0] < size[0] / 2 else -1
    tip = hint[np.argmax(toward * hint[:, 0])]
    start = outer[0]
    width = toward * (tip[0] - start[0])
    if width < 7 or np.ptp(outer[:, 1]) < 0.8 * width:
        return None
    gray = cv2.GaussianBlur(
        cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32),
        (0, 0),
        max(0.7, 0.012 * width),
    )

    def sample(x, y):
        return gray[
            np.clip(np.rint(y).astype(int), 0, size[1] - 1),
            np.clip(np.rint(x).astype(int), 0, size[0] - 1),
        ]

    # Find a downward edge below the turning corner. A short mark on the
    # crown alone could be a fold on the long rail behind the cap.
    slope = (outer[-1, 0] - start[0]) / max(1, outer[-1, 1] - start[1])
    offset, rake = np.meshgrid(
        np.linspace(-0.14, 0.12, 19), np.linspace(-0.23, 0.23, 9)
    )
    offset, rake = offset.reshape(-1, 1), rake.reshape(-1, 1)
    dy = np.linspace(0.12, min(1.10, 0.7 * np.ptp(outer[:, 1]) / width), 42) * width
    x = tip[0] + width * offset + (slope + rake) * dy
    y = tip[1] + dy
    delta = max(1.5, 0.042 * width)
    a, b, c = sample(x - delta, y), sample(x, y), sample(x + delta, y)
    signals = np.stack((c - a, a - c, 2 * b - a - c, a + c - 2 * b))
    wall = np.max(np.quantile(np.clip(signals, 0, 42), 0.32, axis=2), axis=0)
    # Match the transverse route, permitting mild bow and a sloping image
    # projection. Prefer routes supported across the full face width.
    shifts, tilts, bows = np.meshgrid(
        np.linspace(-0.12, 0.07, 11),
        np.linspace(-0.07, 0.07, 7),
        np.linspace(-0.16, 0.08, 13),
    )
    t = np.linspace(0, 1, 35)
    wallrow = np.argmax(wall - 16 * abs(offset[:, 0]) - 2 * abs(rake[:, 0]))
    inner_x = tip[0] + width * offset[wallrow, 0]
    x = start[0] * (1 - t) + inner_x * t
    y = (
        start[1] * (1 - t)
        + tip[1] * t
        + width
        * (
            shifts.reshape(-1, 1)
            + tilts.reshape(-1, 1) * t
            + bows.reshape(-1, 1) * 4 * t * (1 - t)
        )
    )
    above, mid, below = sample(x, y - delta), sample(x, y), sample(x, y + delta)
    strengths = np.stack(
        (above - below, below - above, 2 * mid - above - below, above + below - 2 * mid)
    )
    sectors = np.stack(
        [
            np.median(np.clip(part, 0, 95), axis=2)
            for part in np.array_split(strengths[:, :, 2:-2], 4, axis=2)
        ],
        axis=2,
    )
    seam = np.max(np.quantile(sectors, 0.25, axis=2), axis=0)
    best = np.argmax(
        seam
        - 12 * abs(shifts.ravel())
        - 10 * abs(tilts.ravel())
        - 9 * abs(bows.ravel())
    )
    min_wall = 8.0 if seam[best] >= 28 else 10
    if wall[wallrow] < min_wall or seam[best] < 6:
        return None
    # A transverse seam divides the front from fabric on the arm top.
    # The silhouette against the wall behind the sofa cannot serve as C1.
    owners = [
        np.float32(p) for cls, conf, p in detections if cls in (0, 1) and conf >= 0.45
    ]
    if not owners:
        return None
    owner = max(owners, key=lambda p: cv2.pointPolygonTest(p, tuple(start), True))
    strip = np.column_stack((x, y[best] - 0.18 * width))[len(t) // 2 :]
    if (
        np.mean([cv2.pointPolygonTest(owner, tuple(p), True) >= 0 for p in strip])
        < 0.70
    ):
        return None
    return (
        np.column_stack((x, y[best]))[np.linspace(0, len(t) - 1, 7).astype(int)] / size
    )
