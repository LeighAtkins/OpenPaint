"""Check the terminal material on a generic cushion short-axis section."""
import cv2
import numpy as np


def cushion_span_contacts(rgb, ends, instances):
    """Return revised pixel contacts, or None for an unsupported excursion."""
    original = np.asarray(ends, dtype=float)
    if not instances:
        return original
    size = np.array(rgb.shape[1::-1])
    boxes = [np.asarray(i["bbox"]).reshape(2, 2) * size for i in instances]
    mid = original.mean(axis=0)
    owners = [box for box in boxes if np.all(mid > box[0]) and np.all(mid < box[1])]
    if len(owners) != 1:
        return original
    owner = owners[0]
    length = np.linalg.norm(original[1] - original[0])
    if length < 55:
        return original
    lab = cv2.cvtColor(rgb.astype(np.float32) / 255, cv2.COLOR_RGB2Lab)
    result = original.copy()
    for i in range(2):
        tip = original[i]
        axis = (original[1-i] - tip) / length
        tangent = np.array([-axis[1], axis[0]])
        reach = round(.28 * length)
        radii = np.arange(-8, reach + 10)
        widths = np.linspace(-.12 * length, .12 * length, 17)
        pts = tip + radii[None, :, None]*axis + widths[:, None, None]*tangent
        if np.any(pts < 1) or np.any(pts > size-2):
            continue
        strips = cv2.remap(lab, np.float32(pts[..., 0]), np.float32(pts[..., 1]), cv2.INTER_LINEAR)
        profile = np.median(strips,axis=0)
        zero = 8
        beyond = max(np.max(owner[0] - tip), np.max(tip - owner[1])) > .035 * length
        # Warm exposed floor can occupy a strip between two adjacent cushions.
        # Compare chroma on this end with the owner's interior and with pixels
        # beyond the end. Require a second instance in the outward direction.
        neighbors = [box for box in boxes if not np.array_equal(box,owner)]
        exterior = tip - .20*length*axis
        adjacent = any(np.all(exterior >= box[0]) and np.all(exterior <= box[1]) for box in neighbors)
        interior = np.median(profile[-14:,1:],axis=0)
        chroma = np.linalg.norm(profile[:,1:] - interior,axis=1)
        warm_gap = adjacent and np.min(chroma[:zero+4]) > 18 and np.median(profile[:zero+4,2]) > interior[1]+15
        if not (beyond or warm_gap):
            continue
        # Seek a step shared by neighboring transverse probes. For an oversized
        # owner mask, the independent instance box restricts the possible contact.
        offsets = np.arange(5,reach)
        candidates = tip + offsets[:,None]*axis
        if beyond:
            box_distance = np.max(np.maximum(owner[0]-candidates,candidates-owner[1]),axis=1)
            allowed = abs(box_distance) <= max(7,.04*length)
        else:
            allowed = (chroma[zero+offsets-4] > 15) & (chroma[zero+offsets+4] < 10)
        if not allowed.any():
            return None
        scores = np.linalg.norm(strips[:,zero+offsets+2] - strips[:,zero+offsets-2],axis=2)
        scores[:,~allowed] = 0
        best = np.argmax(scores,axis=1)
        positions = offsets[best]
        strengths = scores[np.arange(len(widths)),best]
        strong = strengths > 8
        center = len(widths)//2
        if np.sum(strong)<13 or not strong[center]:
            return None
        flanks = strong & (abs(widths) > .065*length)
        if np.sum(flanks & (widths<0))<3 or np.sum(flanks & (widths>0))<3:
            return None
        left = np.flatnonzero(flanks & (widths < 0))
        right = np.flatnonzero(flanks & (widths > 0))
        slopes = (positions[right,None] - positions[left]) / (widths[right,None] - widths[left])
        slope = np.median(slopes)
        intercept = np.median(positions[flanks] - slope*widths[flanks])
        residual = abs(positions - (slope*widths+intercept))
        if np.quantile(residual[strong],.8)>3 or residual[center]>3:
            return None
        result[i]=tip+positions[center]*axis
    if np.array_equal(original, result):
        return original
    # Compare the proposed tape to parallel samples on this same face. A local
    # occluder can hide the whole center section while leaving both tips intact.
    fractions = np.linspace(.12,.88,41)
    route = result[0] + fractions[:,None]*(result[1]-result[0])
    offset = np.array([-.14,-.10,-.06,0,.06,.10,.14])*length
    grid = route[:,None]+offset[None,:,None]*tangent
    if np.any(grid < 1) or np.any(grid > size-2):
        return None
    colors = cv2.remap(lab,np.float32(grid[...,0]),np.float32(grid[...,1]),cv2.INTER_LINEAR)
    neighbors = colors[:,[0,1,2,4,5,6]]
    typical = np.median(neighbors,axis=1)
    scatter = np.median(np.linalg.norm(neighbors-typical[:,None],axis=2),axis=1)
    mismatch = np.linalg.norm(colors[:,3]-typical,axis=1) > np.maximum(7,3.5*scatter)
    luminance = lab[...,0]
    blur = cv2.blur(luminance,(7,7))
    variance = np.maximum(0,cv2.blur(luminance*luminance,(7,7)) - blur*blur)
    contrast = cv2.remap(np.sqrt(variance),np.float32(grid[...,0]),np.float32(grid[...,1]),cv2.INTER_LINEAR)
    flank_texture = np.median(contrast[:,[0,1,2,4,5,6]],axis=1)
    mismatch |= (flank_texture>1.2) & (contrast[:,3]<.20*flank_texture)
    if np.any(mismatch[2:] & mismatch[1:-1] & mismatch[:-2]):
        return None
    return result
