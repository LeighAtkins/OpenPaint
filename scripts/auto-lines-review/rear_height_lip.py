"""Verify the central inset rear lip when an accepted width cannot locate it."""
import cv2
import numpy as np
from rear_slice import _foreign_patch


def rear_lip_decision(rgb, upper, lower):
    """Return (action, y offset, diagnostic) in original-photo pixel coordinates."""
    x, y = upper
    height = float(lower[1] - y)
    if height < 70:
        return "keep", 0., {}
    half = int(np.clip(.17 * height, 25, 100))
    u = np.arange(-half, half + 1)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gray = cv2.GaussianBlur(gray, (0, 0), .8)
    offsets, slopes = np.meshgrid(np.arange(-3., min(24., .07 * height) + .1, .5),
                                  np.arange(-.25, .251, .0125))
    offsets, slopes = offsets.ravel(), slopes.ravel()
    ys = np.float32(y + offsets[:, None] + slopes[:, None] * u)
    xs = np.float32(np.broadcast_to(x + u, ys.shape))
    if xs.min() < 1 or xs.max() >= gray.shape[1] - 1 or ys.min() < 4 or ys.max() >= gray.shape[0] - 4:
        return "keep", 0., {}
    up, mid, down = [cv2.remap(gray, xs, ys + d, cv2.INTER_LINEAR) for d in (-3., 0., 3.)]
    # Fit the two flanks independently of the tiny patch at the proposed contact.
    left = np.where(u < -half * .20)[0]
    right = np.where(u > half * .20)[0]
    sections = [*np.array_split(left, 3), *np.array_split(right, 3)]
    dark = np.minimum(up - mid, down - mid)
    light = np.minimum(mid - up, mid - down)

    def scores(profile):
        sectors = np.array([np.median(profile[:, subset], axis=1) for subset in sections])
        return .45 * np.quantile(sectors, .20, axis=0) + .55 * sectors.mean(axis=0)

    dark_scores = scores(dark)
    anchor = float(np.maximum(dark_scores, scores(light))[abs(offsets) <= 2.5].max())
    inset = np.where(offsets >= 3.5)[0]
    ix = inset[np.argmax(dark_scores[inset])]
    score = float(dark_scores[ix])
    details = {"originalRidge": round(anchor, 3), "insetRidge": round(score, 3),
               "offset": float(offsets[ix]), "slope": round(float(slopes[ix]), 4)}
    if score < max(6., 1.8 * anchor, anchor + 3.):
        return "keep", 0., details
    flank_values = dark[ix]
    contact = np.median(flank_values[abs(u) <= 3])
    center = np.where(abs(u) <= half * .24)[0]
    windows = [np.median(flank_values[g]) for g in np.array_split(center, 5)]
    details.update(contact=round(float(contact), 3), weakest=round(float(min(windows)), 3))
    if min(contact, min(windows)) < max(2., .19 * score):
        return "withhold", 0., details
    proposed = np.array([x, y + offsets[ix]])
    # Compare materials only in the immediate contact and its surrounding rim.
    if _foreign_patch(rgb, proposed, min(height / 3, 160.)):
        return "withhold", 0., details
    return "move", float(offsets[ix]), details

def validate_dependent_height(rgb, height_line, rejected_width):
    """A rejected width also invalidates a height whose top came from its midpoint."""
    if height_line.get("geometrySource") or any(height_line.get(k) for k in ("isCurve", "points", "curvePoints")):
        return height_line
    if rejected_width.get("isCurve") or rejected_width.get("curvePoints"):
        return height_line
    size = np.array(rgb.shape[1::-1])
    def end(line, index):
        return np.array((line[f"x{index}"], line[f"y{index}"])) * size

    upper_index = 1 if height_line["y1"] < height_line["y2"] else 2
    upper, lower = end(height_line, upper_index), end(height_line, 3 - upper_index)
    midpoint = (end(rejected_width, 1) + end(rejected_width, 2)) / 2
    if np.linalg.norm(upper - midpoint) > .01:
        return height_line

    action, offset, _ = rear_lip_decision(rgb, upper, lower)
    if action != "move":
        return None
    return {
        **height_line,
        f"y{upper_index}": height_line[f"y{upper_index}"] + offset / size[1],
        "geometrySource": "Rear height from the inset sewn lip to the photographed hem",
    }
