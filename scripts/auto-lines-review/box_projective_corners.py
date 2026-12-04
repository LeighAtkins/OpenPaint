"""Locate the photographed turn of each rail into its adjacent side."""
import cv2
import numpy as np


def _turn(lab, corner, along, across, radius):
    along = along / np.linalg.norm(along)
    across = across / np.linalg.norm(across)
    if abs(along @ across) > .65:
        return None
    # Work in local face coordinates so the turn follows perspective.
    axis = np.arange(-radius, radius + 1, dtype=float)
    u, v = np.meshgrid(axis, axis)
    xy = corner + u[..., None] * along + v[..., None] * across
    if (xy.min(axis=(0, 1)) < 0).any() or (xy.max(axis=(0, 1)) >= np.array(lab.shape[1::-1])-1).any():
        return None
    patch = cv2.remap(lab, xy[...,0].astype('float32'), xy[...,1].astype('float32'),
                      cv2.INTER_LINEAR)
    inner = (u > radius*.45) & (v > radius*.45)
    cloth = np.median(patch[inner], axis=0)
    residual = np.linalg.norm(patch-cloth,axis=2)
    noise = np.quantile(residual[inner],.9)
    exterior = (u < -radius*.55) & (v < -radius*.55)
    separation = np.median(residual[exterior])
    if separation < max(12, 3*noise):
        return None
    # Require the turn to survive two independent cloth tolerances, then
    # check for sustained side and width branches leading away from it.
    contacts=[]
    for fraction in (.30,.48):
        mask=(residual < max(2*noise, fraction*separation)).astype('uint8')
        mask=cv2.medianBlur(mask,3)
        _,components=cv2.connectedComponents(mask)
        owner=components[inner]
        owner=owner[owner>0]
        if not len(owner):return None
        face=components==np.bincount(owner).argmax()
        rows,cols=np.nonzero(face)
        if not len(rows):return None
        # The support direction bisects the two outgoing face directions.
        costs=axis[rows]+axis[cols]
        outer=costs<=costs.min()+2
        i,j=int(np.median(rows[outer])),int(np.median(cols[outer]))
        if min(i,j,len(axis)-1-i,len(axis)-1-j)<3:return None
        branch = j + radius//2
        if branch >= len(axis) or not face[i:,branch].any():return None
        # Both outside banks must be distinguishable from the owner near the turn.
        bank=radius//3
        if i-bank<0 or j-bank<0 or i+bank>=len(axis) or j+bank>=len(axis):return None
        if face[i-bank,j+bank] or face[i+bank,j-bank]:return None
        contacts.append(xy[i,j])
    if np.linalg.norm(contacts[0]-contacts[1])>max(2,.12*radius):return None
    return np.mean(contacts,axis=0)


def projective_corners(rgb, a, b):
    lab = cv2.cvtColor(np.float32(rgb)/255, cv2.COLOR_RGB2LAB)
    corners=[]
    observations=0
    for rail,other in ((a,b[0]),(a[::-1],b[-1]),(b[::-1],a[-1]),(b,a[0])):
        width=np.linalg.norm(rail[-1]-rail[0])
        turn=_turn(lab,rail[0],rail[-1]-rail[0],other-rail[0],int(np.clip(width*.075,14,52)))
        observations+=turn is not None
        corners.append(rail[0] if turn is None else turn)
    return np.float32(corners) if observations>=2 else None
