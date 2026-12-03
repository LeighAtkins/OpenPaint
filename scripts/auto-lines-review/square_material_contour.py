"""Refine the complete arm perimeter from interior and exterior material samples."""

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter


def material_mask(rgb, prior):
    contours, _ = cv2.findContours(prior, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return None
    points = max(contours, key=cv2.contourArea)[:, 0].astype(float)
    if len(points) < 32:
        return None
    # Uniform arc stations keep the direction and crossing tests independent
    # of whether a rasterized edge is axial or diagonal.
    closed = np.vstack((points, points[:1]))
    arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(closed, axis=0), axis=1))]
    stations = np.arange(0, arc[-1], 1.0)
    points = np.column_stack([np.interp(stations, arc, a) for a in closed.T])
    smooth = gaussian_filter1d(points, 2, axis=0, mode="wrap")
    tangent = np.roll(smooth, -1, axis=0) - np.roll(smooth, 1, axis=0)
    normal = np.column_stack([-tangent[:, 1], tangent[:, 0]])
    normal /= np.maximum(np.linalg.norm(normal, axis=1)[:, None], 0.001)
    # OpenCV's external contours run counterclockwise in image coordinates
    # (negative signed area). The left normal points outwards on these rings.
    if cv2.contourArea(closed.astype(np.float32), oriented=True) > 0:
        normal *= -1
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    channels = list(cv2.split(cv2.GaussianBlur(lab, (0, 0), 1.2)))
    lum = lab[..., 0]
    for radius in (1.0, 3.0):
        residual = np.abs(lum - cv2.GaussianBlur(lum, (0, 0), radius))
        channels.append(cv2.GaussianBlur(residual, (0, 0), 1.5))
    offsets = np.arange(-13, 14)
    probe = points[:, None] + normal[:, None] * offsets[None, :, None]
    x, y = np.moveaxis(probe.astype(np.float32), -1, 0)
    values = np.stack(
        [
            cv2.remap(ch, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            for ch in channels
        ],
        axis=-1,
    )
    inside, outside = values[:, :5], values[:, -5:]
    inner = median_filter(np.median(inside, axis=1), size=(7, 1), mode="wrap")
    outer = median_filter(np.median(outside, axis=1), size=(7, 1), mode="wrap")
    spread = np.maximum(3, np.maximum(inside.std(axis=1), outside.std(axis=1)))
    direction = (outer - inner) / spread
    strength = np.linalg.norm(direction, axis=1)
    direction /= np.maximum(1, strength[:, None])
    candidates = np.arange(-8, 9)
    idx = candidates + 13
    score = np.zeros((len(points), len(candidates)))
    for step, weight in ((1, 0.6), (2, 1), (4, 0.6)):
        delta = (values[:, idx + step] - values[:, idx - step]) / spread[:, None]
        score += weight * np.sum(delta * direction[:, None], axis=-1)
    progress = np.sum(
        ((values - inner[:, None]) / spread[:, None]) * direction[:, None], axis=-1
    ) / np.maximum(strength[:, None], 1)
    # Interpolate the material midpoint. A contrast peak alone can sit a few
    # pixels inside a patterned fabric and move when the mask seed moves.
    n1, n2 = progress[:, idx], progress[:, idx + 1]
    fraction = np.clip((0.5 - n1) / np.where(n2 > n1, n2 - n1, 1), 0, 1)
    crossing = (n1 <= 0.5) & (n2 >= 0.5)
    score = np.clip(score, -24, 24) - 0.1 * np.abs(candidates)
    score += np.minimum(12, strength)[:, None] * np.where(
        crossing, 1, -np.minimum(2, np.abs(n1 - 0.5))
    )
    costs = 0.8 * np.abs(candidates[:, None] - candidates)
    # Run once around the closed curve to initialize it, then recover a
    # complete consistent turn (no privileged endpoint on the circumference).
    state = np.zeros(len(candidates))
    for row in score:
        state = row + np.max(state[:, None] - costs, axis=0)
    parents = []
    for row in score:
        proposals = state[:, None] - costs
        best = np.argmax(proposals, axis=0)
        parents.append(best)
        state = row + proposals[best, np.arange(len(candidates))]
    choices = [int(np.argmax(state))]
    for prev in parents[:0:-1]:
        choices.append(prev[choices[-1]])
    choice = np.array(choices[::-1])
    rows = np.arange(len(choice))
    travel = candidates[choice] + np.where(
        crossing[rows, choice], fraction[rows, choice], 0
    )
    wall = points + normal * travel[:, None]
    return cv2.fillPoly(np.zeros_like(prior), [np.rint(wall).astype(np.int32)], 1)
