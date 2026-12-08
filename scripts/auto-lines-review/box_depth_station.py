"""Locate the boxed cushion depth along the two photographed width rails."""
from box_projective_corners import projective_corners
import cv2
import numpy as np

# CC-BE/cushion.svg, mD1cm on the broad face
GUIDE_FRACTION = (281.6 - 152) / (578.5 - 152)
SOURCE = "From the rear piping, cross the cushion face to the front piping at the offset shown by CC-BE C. The photograph supplies the contacts and the guide sets the path between them."


def rail_station(rail, toward_front):
    """Return a contact and its arc distance from the first pixel on the rail."""
    rail = np.asarray(rail, dtype=float)
    width = rail[-1] - rail[0]
    handedness = width[0] * toward_front[1] - width[1] * toward_front[0]
    if abs(handedness) <= .10 * np.linalg.norm(width) * np.linalg.norm(toward_front):
        return None
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(rail, axis=0), axis=1))]
    station = distance[-1] * (GUIDE_FRACTION if handedness > 0 else 1 - GUIDE_FRACTION)
    return np.array([np.interp(station, distance, col) for col in rail.T]), station


def guide_depth(rear, front, rgb=None):
    """Project the guide station on a rectangular face and land on each observed rail."""
    direction = np.mean(front, axis=0) - np.mean(rear, axis=0)
    rails = []
    for rail in (rear, front):
        rail = np.asarray(rail, dtype=float)
        axis = rail[-1] - rail[0]
        determinant = axis[0] * direction[1] - axis[1] * direction[0]
        if abs(determinant) <= .10 * np.linalg.norm(axis) * np.linalg.norm(direction):
            return None
        rails.append(rail if determinant > 0 else rail[::-1])
    a, b = rails
    corners = np.float32([a[0], a[-1], b[-1], b[0]])
    if not cv2.isContourConvex(corners):
        return None
    if rgb is not None:
        observed = projective_corners(rgb, a, b)
        if observed is not None and cv2.isContourConvex(observed):
            corners = observed
    square = np.float32([[0, 0], [1, 0], [1, 1], [0, 1]])
    transform = cv2.getPerspectiveTransform(square, corners)
    stations = np.float32([[[GUIDE_FRACTION, 0], [GUIDE_FRACTION, 1]]])
    targets = cv2.perspectiveTransform(stations, transform)[0]
    contacts = []
    for rail, target in zip(rails, targets):
        axis = rail[-1] - rail[0]
        offsets = (rail - target) @ axis
        crossed = np.flatnonzero((offsets[:-1] <= 0) & (offsets[1:] > 0))
        if len(crossed) != 1:
            return None
        j = crossed[0]
        ratio = -offsets[j] / (offsets[j + 1] - offsets[j])
        contact = rail[j] + ratio * (rail[j + 1] - rail[j])
        if rgb is not None and not visible_box_contact(rgb, rail, j, ratio):
            return None
        contacts.append(contact)
    return np.asarray(contacts)


def visible_box_contact(rgb, rail, segment, fraction):
    """Require image contrast at the contact itself and along the adjoining piping."""
    distances = np.r_[0, np.cumsum(np.linalg.norm(np.diff(rail, axis=0), axis=1))]
    width = distances[-1]
    station = distances[segment] + fraction * (distances[segment + 1] - distances[segment])
    # Continue the photographed rail from both flanks through the contact.
    # A fitted rail can peel off a seam and round the boundary of an obstruction.
    flank = np.r_[np.linspace(-.18, -.065, 14), np.linspace(.065, .18, 14)]
    neighbors = np.column_stack([np.interp(station + flank * width, distances, axis) for axis in rail.T])
    center = (1 - fraction) * rail[segment] + fraction * rail[segment + 1]
    continuation = np.polyfit(flank, neighbors, 2)[-1]
    if np.linalg.norm(center - continuation) > max(3, .018 * width):
        return False
    offsets = np.linspace(-.075, .075, 25) * width
    centers = np.column_stack([np.interp(station + offsets, distances, axis) for axis in rail.T])
    tangents = np.gradient(centers, axis=0)
    normals = tangents[:, [1, 0]] * [-1, 1]
    normals /= np.maximum(.01, np.linalg.norm(normals, axis=1, keepdims=True))
    span = np.clip(.012 * width, 3, 9)
    samples = centers[:, None, :] + normals[:, None, :] * np.linspace(-span, span, 11)[None, :, None]
    patch = cv2.remap(rgb, np.float32(samples), None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    values = cv2.cvtColor(patch, cv2.COLOR_RGB2LAB).astype(float)
    spread = np.linalg.norm(np.percentile(values, 90, axis=1) - np.percentile(values, 10, axis=1), axis=1)
    mid = len(spread) // 2
    narrow = values[mid, 3:8]
    if np.linalg.norm(narrow.max(0) - narrow.min(0)) < 2:
        return False
    # At a bold welt its core and shadow can alternate through a subpixel
    # change of alignment. A weak contact needs the neighboring material check.
    if spread[mid] < 18:
        for column in (1, 3, 5, 7, 9):
            center_color = values[mid-1:mid+2, column].mean(0)
            flanks = [np.median(part[:, column], axis=0) for part in (values[:7], values[-7:])]
            if min(np.linalg.norm((center_color - flank) * [.6, 1., 1.]) for flank in flanks) > 16:
                return False
    return spread[mid] >= 3 and min(np.median(group) for group in np.array_split(spread, 3)) >= 3

def describe_box_depth(line):
    """Keep contact evidence fixed when the user moves the editable tape."""
    line["faceOwner"] = "boxed cushion broad face"
    line["geometrySource"] = SOURCE
    line["physicalLandmarks"] = [
        dict(feature="rear piping at the guide station", point=[line["x1"], line["y1"]]),
        dict(feature="front piping at the guide station", point=[line["x2"], line["y2"]]),
    ]
