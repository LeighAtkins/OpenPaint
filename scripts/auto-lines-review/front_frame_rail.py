"""Identify a front back/deck joint interrupted by an exposed rail and hinge sleeves."""
import cv2
import numpy as np
from scipy.signal import find_peaks


def _cross_section(rgb, joint):
    size = np.array(rgb.shape[1::-1])
    ends = np.array([[joint["x1"], joint["y1"]], [joint["x2"], joint["y2"]]]) * size
    left, right = sorted(ends, key=lambda p: p[0])
    width = np.linalg.norm(right - left)
    if width < 160 or abs(right[1] - left[1]) > 0.20 * width:
        return None
    tangent = (right - left) / width
    normal = np.array([-tangent[1], tangent[0]])
    offsets = np.arange(-26, 27)[:, None, None] / 320
    stations = np.linspace(0, 1, 321)[None, :, None]
    grid = left + width * (stations * tangent + offsets * normal)
    if np.any(grid < 0) or np.any(grid > size - 1):
        return None
    sampled = cv2.remap(rgb, grid[:, :, 0].astype("f"), grid[:, :, 1].astype("f"), cv2.INTER_LINEAR)
    return cv2.cvtColor(sampled.astype("f") / 255, cv2.COLOR_RGB2LAB)


def _sleeves(section, level):
    strip = np.median(section[level-1:level+2], axis=0)
    shaft = np.median(strip[120:200], axis=0)
    above = np.median(section[level-10:level-6, 110:211], axis=(0, 1))
    below = np.median(section[level+8:level+12, 110:211], axis=(0, 1))
    chroma = min(np.linalg.norm((shaft-bank)[1:]) for bank in (above, below))
    if chroma < 12 or np.percentile(np.linalg.norm(strip[120:200]-shaft, axis=1), 80) > 9:
        return []
    # A sleeve interrupts the central shaft and has a shaded rim after its highlight.
    different = np.linalg.norm(strip[:, 1:]-shaft[1:], axis=1) > max(11, chroma*.7)
    mask = (different & (strip[:, 0] < shaft[0]-9)).astype("uint8")[None, :]
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((1, 4), np.uint8))[0]
    bounds = np.flatnonzero(np.diff(np.r_[0, closed, 0]))
    parts = []
    for start, end in bounds.reshape(-1, 2):
        if not 18 <= end-start <= 85 or start <= 2 or end >= 319 or not (end < 125 or start > 195):
            continue
        inside = section[:, start+2:end-2, 0]
        dark = np.median(inside[level-1:level+2], axis=0)
        highlight = inside[level+2:level+6].max(axis=0)
        rim = inside[level+6:level+10].min(axis=0)
        if np.percentile(highlight-dark, 30) >= 8 and np.median(highlight-rim) >= 4:
            parts.append((start, end, np.median(strip[start+2:end-2], axis=0)))
    return [[int(a[0]), int(a[1]), int(b[0]), int(b[1])] for a in parts for b in parts
            if a[1] < 125 and b[0] > 195 and np.linalg.norm(a[2]-b[2]) <= 16]


def _fixture_rows(section, level, tilt):
    luma = section[:, :, 0]
    dark = cv2.GaussianBlur(luma, (0, 1), 3) - cv2.GaussianBlur(luma, (0, 1), .65)
    matches = []
    for row in range(max(1, level-23), level-3):
        peaks, _ = find_peaks(dark[row], prominence=1.8, height=1.05, distance=7)
        peaks = peaks[(peaks >= 12) & (peaks <= 309)]
        if len(peaks) < 10 or np.ptp(peaks) < 200:
            continue
        spacing = np.diff(peaks)
        pitch = np.median(spacing)
        if 8 <= pitch <= 28 and np.mean(abs(spacing/pitch-1) < .35) >= .60 and np.median(dark[row, peaks]) >= 2:
            matches.append((row, pitch))
    # The proposed tape must actually pass through the exposed assembly.
    for first, pitch in matches:
        for second, other in matches:
            if (4 <= second-first <= 14 and abs(other-pitch) < .25 * max(pitch, other)
                    and first-1+abs(tilt)*.35 <= 26 <= level+1-abs(tilt)*.35):
                return [first-26, second-26]
    return []


def rail_observation(rgb, joint):
    patch = _cross_section(rgb, joint)
    if patch is None:
        return None
    x = np.arange(patch.shape[1])
    for tilt in (0, -2, 2, -4, 4, -6, 6):
        shift = np.rint(tilt * (x/320-.5)).astype(int)
        section = patch[np.clip(np.arange(53)[:, None]+shift, 0, 52), x]
        for level in range(17, 39):
            sleeves = _sleeves(section, level)
            if sleeves:
                rows = _fixture_rows(section, level, tilt)
                if rows:
                    return dict(railOffset=level-26, tilt=tilt, sleeves=sleeves[0], slotRows=rows)
    return None


def withhold_frame_joint(rgb, kept):
    joint = kept.get("A2")
    if not joint:
        return None
    evidence = rail_observation(rgb, joint)
    if evidence is None:
        return None
    del kept["A2"]
    height = kept.get("A3")
    if height:
        size = np.array(rgb.shape[1::-1])
        ends = np.array([[joint["x1"], joint["y1"]], [joint["x2"], joint["y2"]]]) * size
        tip = max([[height["x1"], height["y1"]], [height["x2"], height["y2"]]], key=lambda p: p[1]) * size
        axis = ends[1] - ends[0]
        fraction = (tip-ends[0]) @ axis / (axis @ axis)
        distance = np.linalg.norm(tip - (ends[0]+fraction*axis))
        if 0 <= fraction <= 1 and distance <= max(2, .006*np.linalg.norm(axis)):
            del kept["A3"]
    return evidence

