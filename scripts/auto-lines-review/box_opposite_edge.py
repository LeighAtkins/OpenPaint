"""Opposing broad-face edge and central depth for a boxed seat with verified front piping."""
import cv2
import numpy as np
from box_depth_station import guide_depth
from cap_visibility import covered_cap_edge


def _stations(path, fraction):
    length = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    return np.column_stack([np.interp(fraction * length[-1], length, v) for v in path.T])


def _colors(image, pts):
    return cv2.remap(image, np.float32(pts[:, None]), None, cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE)[:, 0]


def _opposite_arc(contour, hint):
    perimeter = cv2.arcLength(contour, True)
    corners = cv2.approxPolyDP(contour, .02 * perimeter, True)[:, 0]
    contacts = corners[np.argmin(np.linalg.norm(hint[:, None] - corners, axis=2), axis=1)]
    indices = [np.argmin(np.linalg.norm(contour - pt, axis=1)) for pt in contacts]
    a, b = indices
    forward = np.roll(contour, -a, axis=0)[:(b - a) % len(contour) + 1]
    reverse = np.roll(contour[::-1], -(len(contour) - 1 - a), axis=0)[:(a - b) % len(contour) + 1]
    return min((forward, reverse), key=len)


def _edge_votes(lab, path, span):
    t = np.linspace(0, 1, max(15, int(span / 2.5)))
    pts = _stations(path, t)
    tangent = _stations(path, np.minimum(1, t + .03)) - _stations(path, np.maximum(0, t - .03))
    norm = tangent[:, [1, 0]] * [-1, 1]
    norm /= np.maximum(.01, np.linalg.norm(norm, axis=1, keepdims=True))
    offsets = np.arange(-max(3, round(.012 * span)), max(3, round(.012 * span)) + 1)
    centers = []
    weights = []
    for offset in offsets:
        center = pts + offset * norm
        near = np.linalg.norm(_colors(lab, center + norm * 1.5) - _colors(lab, center - norm * 1.5), axis=1)
        wide = np.linalg.norm(_colors(lab, center + norm * 4.5) - _colors(lab, center - norm * 4.5), axis=1)
        # A broad shadow, or a synthetic interpolation through a removed segment,
        # can have large contrast. Require a localized transition.
        weights.append(near - .42 * wide - .65 * abs(offset))
        centers.append(center)
    weights = np.asarray(weights)
    winner = np.argmax(weights, axis=0)
    ix = np.arange(len(pts))
    return weights[winner, ix], np.asarray(centers)[winner, ix]



def _outside_corner(detections, contacts, front, span):
    # When both ends disappear inside other upholstery, a pillow-to-seat
    # contact can look like a stronger rear border than the seat piping.
    axis = (contacts[-1] - contacts[0]) / span
    normal = axis[[1, 0]] * [-1, 1]
    normal *= np.sign((front.mean(0) - contacts.mean(0)) @ normal)
    side, across = np.meshgrid(np.linspace(.025, .13, 8), np.linspace(-.08, .08, 11))
    polygons = [np.float32(p) for cls, conf, p in detections if cls in (0, 1, 2, 3) and conf >= .4]
    if not polygons:
        return False
    for sign, point in zip((-1, 1), contacts):
        pts = (point + span * (sign * side[..., None] * axis + across[..., None] * normal)).reshape(-1, 2)
        clearance = [max(cv2.pointPolygonTest(p, tuple(q), True) for p in polygons) for q in pts]
        if np.mean(np.array(clearance) < -max(3, .012 * span)) >= .5:
            return True
    return False


def _two_corner_turns(rgb, contour, rear, span):
    # Independent continuations locate the rounded corner from either side.
    # A cropped or obstructed rail can turn early at the occluder instead.
    if len(rear) < 2:
        return False
    start = np.argmin(np.linalg.norm(contour - rear[0], axis=1))
    next_point = np.argmin(np.linalg.norm(contour - rear[1], axis=1))
    forward = 1 if (next_point - start) % len(contour) < len(contour) // 2 else -1
    arc = np.arange(round(.045 * span), round(.18 * span))
    for corner, direction in [(rear[0], forward), (rear[-1], -forward)]:
        index = np.argmin(np.linalg.norm(contour - corner, axis=1))
        edges = []
        for step in (direction, -direction):
            points = contour[(index + step * arc) % len(contour)]
            vx, vy, x, y = cv2.fitLine(points, cv2.DIST_L1, 0, .01, .01).ravel()
            edges.append((np.array([x, y]), np.array([vx, vy])))
        (a, v), (b, u) = edges
        basis = np.column_stack((v, -u))
        if abs(np.linalg.det(basis)) < .2:
            return False
        junction = a + np.linalg.solve(basis, b - a)[0] * v
        displacement = np.linalg.norm(junction - corner)
        # A soft radius can shift the polygon vertex a little farther from the
        # intersection. Keep it only when real texture continues through that turn.
        if displacement > .035 * span:
            if displacement > .055 * span:
                return False
            x, y = np.rint(junction).astype(int)
            patch = rgb[max(0, y-7):y+8, max(0, x-7):x+8]
            if min(patch.shape[:2]) < 13:
                return False
            gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY).astype(np.float32)
            detail = np.abs(gray - cv2.GaussianBlur(gray, (0, 0), 1.1))
            if np.median(detail[4:-4, 4:-4]) < 2:
                return False
        # Check the return as well as the width. The rear fit can skirt an
        # obstruction at its corner even if the adjacent side runs through it.
        end_point = np.mean(contour[(index - direction * arc[-6:]) % len(contour)], axis=0)
        turn = np.array([junction, end_point])
        if covered_cap_edge(rgb, turn):
            return False
    return True


def box_opposite_edges(rgb, owner, rear_hint, front, detections):
    """Return A and, when supported, C from the same seat in original-image pixels.

    owner is the dense CHAIN_APPROX_NONE outline from that instance's refined
    mask. The two hint points locate the rear arc. front is its verified B rail.
    """
    owner = np.asarray(owner, np.float32).reshape(-1, 2)
    hint = np.asarray(rear_hint, float)
    front = np.asarray(front, float)
    rear = _opposite_arc(owner, hint)
    if len(rear) < 6:
        return {}
    corners = rear[[0, -1]]
    span = np.linalg.norm(corners[1] - corners[0])
    if span < 40 or max(np.linalg.norm(corners - hint, axis=1)) > .18 * span:
        return {}
    if np.min(np.minimum(corners, np.asarray(rgb.shape[1::-1]) - 1 - corners)) < .025 * span:
        return {}
    if not _two_corner_turns(rgb, owner, rear, span) or not _outside_corner(detections, corners, front, span):
        return {}
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    lab = cv2.GaussianBlur(lab, (0, 0), .9)
    strength, located = _edge_votes(lab, rear, span)
    votes = strength >= 4
    if min(v.mean() for v in np.array_split(votes, 12)) < .40:
        return {}
    if min(votes[:3].mean(), votes[-3:].mean()) < .34 or covered_cap_edge(rgb, rear):
        return {}
    # A local jump off the rear edge can land on an adjacent pillow or on the
    # border of a covered stretch. Preserve gradual curvature of the piping.
    smooth = cv2.GaussianBlur(located[:, None, :], (1, 0), 0, sigmaY=.045 * len(located))[:, 0]
    inset = max(1, round(.08 * len(located)))
    if np.max(np.linalg.norm((located - smooth)[inset:-inset], axis=1)) > max(2.4, .012 * span):
        return {}
    rear = cv2.GaussianBlur(located[:,None,:], (1,0), 0, sigmaY=1.2)[:,0]
    a = _stations(rear, np.linspace(0, 1, 27))
    out = {'A': a}
    c = guide_depth(rear, front, rgb=rgb)
    if c is None:
        return out
    inside = _stations(c, np.linspace(.04, .96, 40))
    if np.min([cv2.pointPolygonTest(owner, tuple(p), True) for p in inside]) < 1:
        return out
    if not covered_cap_edge(rgb, c):
        out['C'] = c
    return out
