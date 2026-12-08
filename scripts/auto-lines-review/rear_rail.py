"""Refine a rear width only when its fabric banks identify a continuous rail."""
import cv2
import numpy as np


def _sample(lab, x, y):
    return cv2.remap(lab, x.astype('float32'), y.astype('float32'),
                     cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _corner(lab, tip, inward, vertical, radius):
    # Fit the upright independently, above/below the turn where the welt is visible.
    offsets = np.arange(-radius, radius + 1)
    heights = np.arange(3, radius + 5)
    x, y = np.meshgrid(tip[0] + offsets, tip[1] + vertical * heights)
    delta = _sample(lab, x + inward * 2, y) - _sample(lab, x - inward * 2, y)
    best = None
    for slope in np.arange(-.6, .61, .15):
        ix = np.rint(offsets[None, :] + heights[:, None] * slope).astype(int) + radius
        inside = (ix >= 0) & (ix < len(offsets))
        tracks = delta[np.arange(len(heights))[:, None], ix.clip(0, len(offsets)-1)]
        axis = np.median(tracks, axis=0)
        axis /= np.maximum(1, np.linalg.norm(axis, axis=1, keepdims=True))
        contrast = np.sum(tracks * axis, axis=2)
        quality = np.quantile(np.where(inside, contrast, 0), .2, axis=0) - .25 * abs(offsets)
        idx = np.argmax(quality)
        if best is None or quality[idx] > best[0]:
            best = quality[idx], offsets[idx], axis[idx]
    quality, shift, axis = best
    if quality < 10 or abs(shift) >= radius-1:
        return tip[0]
    xx = np.full((1, 3), tip[0]+shift)
    yy = tip[1] + vertical*np.arange(2.,5.)[None,:]
    contact = _sample(lab, xx+2*inward, yy) - _sample(lab, xx-2*inward, yy)
    return tip[0]+shift if np.min(contact @ axis) > 6 else tip[0]


def track_rear_rail(rgb, line):
    if line["label"] != "L2" or line.get("physicalLandmarks"):
        return line
    wh = np.array(rgb.shape[1::-1])
    ends = np.array([[line['x1'],line['y1']], [line['x2'],line['y2']]])
    seed = np.array(line.get("curvePoints") or ends) * wh
    if np.any(np.diff(seed[:,0]) <= 0) or seed[-1,0]-seed[0,0] < 100:
        return line
    lab = cv2.cvtColor(np.float32(rgb)/255, cv2.COLOR_RGB2LAB)
    side = -1
    radius = int(np.clip(round((seed[-1,0]-seed[0,0])*.025),9,20))
    left = _corner(lab,seed[0],1,side,radius)
    right = _corner(lab,seed[-1],-1,side,radius)
    x = np.linspace(left,right,round((right-left)/3)+1)
    prior = np.interp(x,seed[:,0],seed[:,1])
    offsets = np.arange(-6,7)
    xx, dy = np.meshgrid(x,offsets,indexing='ij')
    yy = prior[:,None]+dy
    diff = _sample(lab,xx,yy+2*side)-_sample(lab,xx,yy-2*side)
    mag = np.linalg.norm(diff,axis=2)
    cost = mag - 1.7 * abs(dy)
    # Adjacent stations must follow the same local edge across bends.
    step = 2.5*abs(offsets[:,None]-offsets[None,:])
    scores=cost[0]; parents=[]
    for row in cost[1:]:
        options=scores[:,None]-step
        parents.append(options.argmax(0))
        scores=options.max(0)+row
    route=[scores.argmax()]
    for parent in reversed(parents):route.append(parent[route[-1]])
    ids=np.array(route[::-1]); observed=mag[np.arange(len(x)),ids]
    if np.quantile(observed,.15)<9 or min(observed[:3].mean(),observed[-3:].mean())<7:
        return line
    y=prior+offsets[ids]
    points=np.column_stack((x,y)).astype('float32')
    points=cv2.approxPolyDP(points,.65,False).reshape(-1,2)/wh
    return dict(line,x1=points[0,0],y1=points[0,1],x2=points[-1,0],y2=points[-1,1],
                isCurve=len(points)>2,curvePoints=points.tolist(),geometrySource="observed rear rail")
