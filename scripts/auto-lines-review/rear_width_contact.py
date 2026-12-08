"""Positive test for an L1 tip visibly separated from the rear upholstered face."""

import cv2
import numpy as np


def _uniform_source(rgb, point):
    """A mixed fabric/room disk may be the genuine rounded corner."""
    height, width = rgb.shape[:2]
    x, y = point
    radius = max(4., .005 * max(width, height))
    x0 = max(0, int(np.floor(x - radius)))
    x1 = min(width, int(np.ceil(x + radius)) + 1)
    y0 = max(0, int(np.floor(y - radius)))
    y1 = min(height, int(np.ceil(y + radius)) + 1)
    yy, xx = np.ogrid[y0:y1, x0:x1]
    disk = (xx - x) ** 2 + (yy - y) ** 2 <= radius ** 2
    patch = rgb[y0:y1, x0:x1].astype(np.float32) / 255.
    lab = cv2.cvtColor(patch, cv2.COLOR_RGB2LAB)[disk]
    variation = np.linalg.norm(lab - np.median(lab, axis=0), axis=1)
    return np.quantile(variation, .85) <= 4.


def _facing_mask(image, valid, u, v, radius, span):
    """Find the same exterior gap with two independently spaced sets of seeds."""
    agreed = valid.copy()
    for cut in (.42, .57):
        fabric = valid & (u > cut * radius) & (v > cut * radius)
        room = valid & (((u < -cut * radius) & (v < .55 * radius))
                        | ((v < -cut * radius) & (u < .55 * radius)))
        if fabric.sum() < 35 or room.sum() < 55:
            return None
        mask = np.where((u > 0) & (v > 0), cv2.GC_PR_FGD, cv2.GC_PR_BGD).astype(np.uint8)
        mask[fabric] = cv2.GC_FGD
        mask[room] = cv2.GC_BGD
        cv2.setRNGSeed(712)
        cv2.grabCut(image, mask, None, None, None, 4, cv2.GC_INIT_WITH_MASK)
        _, components = cv2.connectedComponents(mask % 2, connectivity=8)
        panel = np.bincount(components[fabric]).argmax()
        if panel == 0:
            return None
        facing = (components == panel) & valid
        _, outside = cv2.connectedComponents((~facing & valid).astype(np.uint8), connectivity=8)
        region = outside[radius, radius]
        if region == 0 or not np.any((outside == region) & room):
            return None
        distance = cv2.distanceTransform((~facing).astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
        if distance[radius, radius] < max(3., .004 * span):
            return None
        agreed &= facing
    return agreed


def _visible_boundary(mask, lab, radius):
    """Check the local side-to-room transition in several cuts through this edge."""
    depths = np.arange(round(.24 * radius), round(.72 * radius), 2)
    positions = np.arange(mask.shape[1])
    search = (positions > radius * .35) & (positions < radius * 1.65)
    step = max(2, round(radius * .065))
    cross_edge = []
    within_fabric = []
    for depth in depths:
        y = radius + depth
        row = mask[y]
        hits = np.flatnonzero(row & search)
        if len(hits) < max(4, .22 * radius):
            continue
        x = hits[0]
        if (x < 3 or np.mean(row[x:x + max(4, int(.16 * radius))]) < .85
                or np.mean(~row[x - 3:x]) < .85):
            continue
        interior = lab[y, x + step]
        cross_edge.append(np.linalg.norm(interior - lab[y, x - step]))
        within_fabric.append(np.linalg.norm(interior - lab[y, x + 2 * step]))
    if len(cross_edge) < max(3, .65 * len(depths)):
        return False
    return (np.median(cross_edge) >= 6
            and np.median(np.asarray(cross_edge) - within_fabric) >= 3)


def _matches_room(lab, facing, valid, distance2, radius, span):
    """Compare the tip with nearby examples on each side of the observed boundary."""
    inward = cv2.distanceTransform(facing.astype(np.uint8), cv2.DIST_L2, 5)
    outward = cv2.distanceTransform((~facing & valid).astype(np.uint8), cv2.DIST_L2, 5)
    ring = (distance2 > (.22 * radius) ** 2) & (distance2 < (.72 * radius) ** 2)
    max_distance = max(6, .20 * radius)
    fabric = lab[ring & (inward >= 2) & (inward <= max_distance)]
    room = lab[ring & (outward >= 2) & (outward <= max_distance)]
    if min(len(fabric), len(room)) < 15:
        return False
    samples = lab[(distance2 <= max(2.5, .0035 * span) ** 2) & valid]
    votes = 0
    for start in range(0, len(samples), 64):
        batch = samples[start:start + 64, None]
        to_fabric = np.percentile(np.linalg.norm(batch - fabric, axis=2), 8, axis=1)
        to_room = np.percentile(np.linalg.norm(batch - room, axis=2), 8, axis=1)
        votes += np.count_nonzero((to_fabric > 7) & (to_fabric - to_room > 4))
    return len(samples) > 0 and votes >= .8 * len(samples)


def _outside_corner(rgb, point, along, down, span, slope):
    if not _uniform_source(rgb, point):
        return False
    height, width = rgb.shape[:2]
    radius = int(np.clip(.07 * span, 21, 70))
    axis = np.arange(-radius, radius + 1)
    u, v = np.meshgrid(axis, axis)
    xy = point + (u + v * slope)[:, :, None] * along + v[:, :, None] * down
    x, y = xy.transpose(2, 0, 1)
    valid = (x >= 0) & (x < width - 1) & (y >= 0) & (y < height - 1)
    patch = cv2.remap(rgb, x.astype(np.float32), y.astype(np.float32),
                      cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    facing = _facing_mask(patch, valid, u, v, radius, span)
    if facing is None:
        return False
    lab = cv2.cvtColor(patch.astype(np.float32) / 255., cv2.COLOR_RGB2LAB)
    return (_visible_boundary(facing, lab, radius)
            and _visible_boundary(facing.T, lab.transpose(1, 0, 2), radius)
            and _matches_room(lab, facing, valid, u*u + v*v, radius, span))


def outside_rear_width(rgb, rail, hem=None):
    """True only for a positively identified exterior tip. Input points use native pixels."""
    rail = np.asarray(rail, dtype=float)
    if rail.shape != (2, 2) or not np.isfinite(rail).all():
        return False
    height, width = rgb.shape[:2]
    if (rail.min() < 0 or (rail[:, 0] >= width).any() or (rail[:, 1] >= height).any()):
        return False
    ends = rail[np.argsort(rail[:, 0])]
    axis = ends[1] - ends[0]
    span = np.linalg.norm(axis)
    if span < 1:
        return False
    axis /= span
    down = np.array([-axis[1], axis[0]])
    if hem is not None:
        hem = np.asarray(hem, dtype=float)
        hem = hem[np.argsort(hem[:, 0])] if hem.shape == (2, 2) and np.isfinite(hem).all() else None
    for index, point in enumerate(ends):
        along = axis if index == 0 else -axis
        slope = 0.
        if hem is not None:
            wall = hem[index] - point
            slope = np.clip((wall @ along) / max(1., wall @ down), -.65, .65)
        if _outside_corner(rgb, point, along, down, span, slope):
            return True
    return False
