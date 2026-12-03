"""Refine a front seat/back tape against three visible upholstery junction branches."""
import cv2
import numpy as np


def _valley(profile, center, radius, flank):
    lo, hi = center - radius, center + radius
    if lo - flank < 0 or hi + flank >= len(profile):
        return None
    k = lo + int(np.argmin(profile[lo:hi + 1]))
    a, b, c = profile[k - 1:k + 2]
    curvature = a + c - 2 * b
    offset = .5 * (a - c) / curvature if curvature > 1e-6 else 0.
    return k + float(np.clip(offset, -.5, .5)), min(profile[k-flank], profile[k+flank]) - b


def seat_back_corners(rgb, line):
    """Return a normalized straight A2 with both photographed contacts, or None."""
    if not line or line.get("label") != "A2" or line.get("isCurve"):
        return None
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    h, w = gray.shape
    points = np.array([[line[f"x{i}"] * w, line[f"y{i}"] * h] for i in (1, 2)])
    if not np.isfinite(points).all():
        return None
    span = abs(points[1, 0] - points[0, 0])
    if span < 45 or abs(points[1, 1] - points[0, 1]) > .12 * span:
        return None
    unit = max(.65, span / 275)
    radius = max(4, round(6 * unit))
    flank = max(2, round(3 * unit))
    solved = []
    for (x, y), direction in zip(points, (np.sign(points[1, 0]-points[0, 0]), np.sign(points[0, 0]-points[1, 0]))):
        ix, iy = round(x), round(y)
        margin = round(20 * unit) + radius + flank
        if min(ix, iy, w-1-ix, h-1-iy) < margin:
            return None
        offsets = np.arange(round(5*unit), round(14*unit)+1)
        seat = [_valley(gray[:, ix+int(direction*d)], iy, radius, flank) for d in offsets]
        if None in seat or np.median([v[1] for v in seat]) < 12:
            return None
        jy = float(np.median([v[0] for v in seat]))
        upper = [_valley(gray[round(jy)-d], ix, radius, flank) for d in offsets]
        if None in upper or np.median([v[1] for v in upper]) < 6:
            return None
        slope, jx = np.polyfit(-offsets, [v[0] for v in upper], 1)
        if abs(slope) > .65:
            return None
        # Follow the arm/seat boundary outwards below its turn. It must
        # meet the extrapolated arm/back edge at the level of the seat seam.
        lower = [_valley(gray[round(jy)+d], round(jx-direction*.5*d), radius, flank) for d in offsets]
        if None in lower:
            return None
        lower_slope, lower_x = np.polyfit(offsets, [v[0] for v in lower], 1)
        if (np.median([v[1] for v in lower]) < 6 or lower_slope*direction > .05 or
                abs(lower_x-jx) > 2.6*unit):
            return None
        lip = _valley(gray[round(jy)-max(2,round(2*unit))], round(jx), flank, flank)
        if lip is None or lip[1] < 6 or abs(lip[0]-jx) > 2*unit:
            return None
        jx = lip[0]
        # Find the seam center right at the junction to retain its local rise.
        contact = _valley(gray[:, round(jx)], round(jy), max(2,round(2*unit)), flank)
        if contact is None or contact[1] < 9 or abs(contact[0]-jy) > 1.8*unit:
            return None
        solved.append((jx, contact[0]))
    # A straight tape is defensible only while the intervening crease supports it.
    for x, y in np.linspace(solved[0], solved[1], 33)[1:-1]:
        v = _valley(gray[:, round(x)], round(y), radius, flank)
        if v is None or abs(v[0]-y) > 2.5*unit or v[1] < 8:
            return None
    result = dict(line)
    for i, (x,y) in enumerate(solved, 1):
        result.update({f"x{i}": float(x/w), f"y{i}": float(y/h)})
    return result

