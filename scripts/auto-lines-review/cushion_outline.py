"""Refine one selected cushion mask within its photographic uncertainty band."""
import cv2
import numpy as np


def owned_outline(rgb, size, bbox, owner, radius=5):
    # Only the narrow band on the selected instance can change membership.
    # The crop includes known background on every available side.
    lo = np.maximum(0, np.floor(owner.min(axis=0)).astype(int)-12)
    hi = np.minimum(size, np.ceil(owner.max(axis=0)).astype(int)+13)
    if np.min(hi-lo) < 32:
        return None
    x, y = lo
    crop = rgb[y:hi[1], x:hi[0]]
    mask = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(owner-lo)], 1)
    diameter = 2 * radius + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (diameter, diameter))
    core = cv2.erode(mask, kernel)
    band = cv2.dilate(mask, kernel)
    region = np.where(core, cv2.GC_FGD, np.where(mask, cv2.GC_PR_FGD,
                      np.where(band, cv2.GC_PR_BGD, cv2.GC_BGD))).astype(np.uint8)
    if not core.any() or not np.any(region == cv2.GC_BGD):
        return None
    cv2.grabCut(crop, region, None, None, None, 3, cv2.GC_INIT_WITH_MASK)
    contours, _ = cv2.findContours(region % 2, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return None
    poly = max(contours, key=cv2.contourArea).reshape(-1, 2) + lo
    low, high = poly.min(axis=0), poly.max(axis=0)
    if ((low < 2).any() or (high >= size-2).any()
            or np.max(np.abs((np.stack([low, high])-bbox)/size)) > .06):
        return None

    return poly


def texture_outline(rgb, owner):
    """Distinguish a smooth sewn cushion from a textured background at a soft corner."""
    x, y, width, height = cv2.boundingRect(np.int32(owner))
    radius = max(6, round(0.065 * min(width, height)))
    start = np.maximum([0, 0], np.array([x, y]) - radius - 2)
    end = np.minimum(rgb.shape[1::-1], np.array([x + width, y + height]) + radius + 2)
    crop = rgb[start[1] : end[1], start[0] : end[0]]
    if min(crop.shape[:2]) < 32:
        return None
    mask = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.int32(owner - start)], 1)
    kernel = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1)
    )
    band = cv2.dilate(mask, kernel)
    core = cv2.erode(mask, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0)
    lab = cv2.cvtColor(crop, cv2.COLOR_RGB2LAB).astype(np.float32)
    luma = lab[:, :, 0]
    sigma = max(2.0, 0.006 * min(width, height))
    smooth = cv2.GaussianBlur(luma, (0, 0), sigma)
    weave = cv2.GaussianBlur(abs(luma - smooth), (0, 0), sigma)
    interior = weave[core > 0]
    surround = weave[(band > 0) & (mask == 0)]
    if (
        not len(interior)
        or not len(surround)
        or np.quantile(interior, 0.8) * 1.6 >= np.median(surround)
    ):
        return None
    features = np.uint8(
        np.stack(
            [
                smooth,
                np.clip(8 * weave, 0, 255),
                np.clip((lab[:, :, 1] + lab[:, :, 2] - 240) * 3 + 70, 0, 255),
            ],
            axis=-1,
        )
    )
    region = np.where(
        core,
        cv2.GC_FGD,
        np.where(mask, cv2.GC_PR_FGD, np.where(band, cv2.GC_PR_BGD, cv2.GC_BGD)),
    ).astype(np.uint8)
    if not np.any(region == cv2.GC_BGD):
        return None
    cv2.setRNGSeed(0)
    cv2.grabCut(
        features,
        region,
        None,
        np.zeros((1, 65)),
        np.zeros((1, 65)),
        3,
        cv2.GC_INIT_WITH_MASK,
    )
    contours = cv2.findContours(region % 2, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    return max(contours, key=cv2.contourArea)[:, 0] + start if contours else None


def trace_ridge_offsets(reward, steps):
    """Trace the connected ridge with the least lateral movement between samples."""
    penalty = .95 * abs(steps[:, None] - steps)
    best = reward[0]
    parents = []
    for row in reward[1:]:
        scores = best[:, None] - penalty
        parents.append(scores.argmax(axis=0))
        best = row + scores.max(axis=0)
    indices = [best.argmax()]
    for parent in reversed(parents):
        indices.append(parent[indices[-1]])
    return indices[::-1]


def contact_material(rgb, point, width):
    """Check that the cloth and adjacent surface continue into the tape contact."""
    radius = max(3, min(9, round(0.008 * width)))
    extent = 6 * radius
    low = np.maximum(np.rint(point).astype(int) - extent - 2, 0)
    high = np.minimum(np.rint(point).astype(int) + extent + 3, rgb.shape[1::-1])
    crop = rgb[low[1] : high[1], low[0] : high[0]]
    y, x = np.indices(crop.shape[:2])
    distance = (x + low[0] - point[0]) ** 2 + (y + low[1] - point[1]) ** 2
    core = distance <= radius**2
    ring = (distance >= (4.2 * radius) ** 2) & (distance <= extent**2)
    if not core.any() or ring.sum() < 30:
        return False

    # A blocked corner can move the segmented outline onto the block edge.
    # Compare its contact pixels to both nearby materials, including their
    # fine texture so that a flat object the color of the floor is distinguishable.
    lab = cv2.cvtColor(crop, cv2.COLOR_RGB2LAB).astype(np.float32)
    luma = lab[:, :, 0]
    texture = cv2.GaussianBlur(
        abs(luma - cv2.GaussianBlur(luma, (0, 0), 1.3)), (0, 0), 1
    )
    features = np.dstack((lab, 3 * texture))
    reference = features[ring][::2]
    deviation = abs(features[core][:, None] - reference).max(axis=2)
    return np.mean(np.mean(deviation <= 16, axis=1) >= 0.018) >= 0.65
