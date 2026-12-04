"""Photo evidence for an obstruction crossing a front-arm measurement."""

import cv2
import numpy as np


def _enclosed_material(patch, center, point, normal):
    """Find a small region of distinct material touching both sides of an edge."""
    x, y = np.rint(center).astype(int)
    height, width = patch.shape[:2]
    if not (0 <= x < width and 0 <= y < height):
        return False
    delta = np.linalg.norm(patch - patch[y, x], axis=2)
    for tolerance in (4, 12):
        _, regions, stats, _ = cv2.connectedComponentsWithStats(np.uint8(delta <= tolerance))
        label = regions[y, x]
        left, top, w, h, area = stats[label]
        # Regions extending out of this neighborhood can be the fabric or its
        # background. Isolated pattern flecks do not establish an occlusion.
        if (left < 2 or top < 2 or left+w >= width-1 or top+h >= height-1
                or min(w, h) < 7 or max(w, h) > 4*min(w, h) or area < .63*w*h):
            continue
        mask = np.uint8(regions == label)
        rows, cols = np.nonzero(mask)
        across = (np.column_stack((cols, rows))-point) @ normal
        if across.min() > 1 or across.max() < -1:
            continue
        core = cv2.erode(mask, np.ones((3, 3), np.uint8)) > 0
        border = (cv2.dilate(mask, np.ones((5, 5), np.uint8)) > 0) & (mask == 0)
        if core.any() and border.any():
            # Both an internally coherent material and a contrast step around
            # it are needed. Ordinary variation within the cloth is insufficient.
            if np.quantile(delta[border], .30) - np.quantile(delta[core], .80) >= 15:
                return True
    return False


def _boundary_contrast(lab, perimeter, minor_axis):
    ring = np.vstack([perimeter[:, 0], perimeter[0, 0]])
    cumulative = np.r_[0, np.cumsum(np.linalg.norm(np.diff(ring, axis=0), axis=1))]
    stations = np.linspace(0, cumulative[-1], 60, endpoint=False)
    samples = np.column_stack([np.interp(stations, cumulative, c) for c in ring.T])
    tangent = np.roll(samples, -2, axis=0) - np.roll(samples, 2, axis=0)
    normal = tangent[:, [1, 0]] * [-1, 1]
    normal /= np.maximum(.001, np.linalg.norm(normal, axis=1, keepdims=True))
    distance = float(np.clip(.15 * minor_axis, 2, 4))

    def colors(offset):
        positions = np.float32(samples + offset * normal)[:, None]
        return cv2.remap(lab, positions, None, cv2.INTER_LINEAR)[:, 0]

    change = colors(distance) - colors(-distance)
    chroma = np.linalg.norm(change[:, 1:], axis=1)
    strength = np.linalg.norm(change, axis=1)
    return np.quantile(chroma, .25) >= 6 and np.quantile(strength, .25) >= 12


def _crosses_textured_material(lab, route_px, span):
    """Look for a compact enclosure around the tape. Texture inside it may vary."""
    lab = cv2.GaussianBlur(lab, (3, 3), .85)
    lab_float = lab.astype(np.float32)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    for channel, thresholds in zip(cv2.split(lab), ((22, 52), (8, 20), (8, 20))):
        edges = cv2.morphologyEx(cv2.Canny(channel, *thresholds), cv2.MORPH_CLOSE, kernel)
        contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            minor = min(w, h)
            if minor < 9 or max(w, h) > min(3 * minor, .38 * span + 12, 70):
                continue
            if x <= 2 or y <= 2 or x + w + 2 >= lab.shape[1] or y + h + 2 >= lab.shape[0]:
                continue
            area = cv2.contourArea(contour)
            if area < .56 * w * h or area < .85 * cv2.contourArea(cv2.convexHull(contour)):
                continue
            inside = route_px[(route_px[:, 0] >= x) & (route_px[:, 0] < x + w) &
                              (route_px[:, 1] >= y) & (route_px[:, 1] < y + h)]
            depth = min(1.5, .09 * minor)
            crosses = any(cv2.pointPolygonTest(contour, tuple(p), True) >= depth for p in inside)
            if crosses and _boundary_contrast(lab_float, contour, minor):
                return True
    return False


def covered_cap_edge(rgb, path):
    """A short foreign edge can replace missing arm piping in the edge tracker."""
    length = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    span = length[-1]
    if span < 16:
        return False
    radius = max(24, min(60, round(.18*span)))
    stations = np.arange(0, span+1)
    sampled = np.column_stack([np.interp(stations, length, col) for col in path.T])
    # Estimate the continuation across a short interruption. The fitted edge
    # can bend onto the side of the foreground object for several pixels.
    smooth = cv2.GaussianBlur(sampled[:, None], (1, 0), 0, sigmaY=max(2, .05*span),
                              borderType=cv2.BORDER_REFLECT_101)[:, 0]
    image_size = np.array(rgb.shape[1::-1])
    margin = max(radius, min(60, round(.23 * span)))
    low = np.maximum(0, np.floor(path.min(axis=0)).astype(int)-margin)
    high = np.minimum(image_size, np.ceil(path.max(axis=0)).astype(int)+margin+1)
    lab = cv2.cvtColor(rgb[low[1]:high[1], low[0]:high[0]], cv2.COLOR_RGB2LAB)
    if _crosses_textured_material(lab, sampled-low, span):
        return True
    lab = lab.astype(np.float32)
    for t in np.linspace(0, span, max(3, round(span/5)+1)):
        j = min(len(stations)-1, round(t))
        point = sampled[j]
        tangent = sampled[min(len(sampled)-1, j+3)] - sampled[max(0, j-3)]
        tangent /= max(.01, np.linalg.norm(tangent))
        normal = tangent[[1, 0]] * [-1, 1]
        axis = point - ((point-smooth[j]) @ normal) * normal
        lo = np.maximum(low, point.astype(int)-radius)
        hi = np.minimum(high, point.astype(int)+radius+1)
        patch = lab[lo[1]-low[1]:hi[1]-low[1], lo[0]-low[0]:hi[0]-low[0]]
        for offset in (0, -3, 3):
            if _enclosed_material(patch, axis+offset*normal-lo, axis-lo, normal):
                return True
    return False
