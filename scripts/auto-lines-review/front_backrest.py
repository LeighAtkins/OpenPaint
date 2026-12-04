"""Place front backrest slices from photographed boundaries of their owning face."""
import cv2
import numpy as np


def _nearby_crown(edges, crown, cx, panel_height):
    """Find a displaced mask edge only when the photo confirms both shoulders."""
    route = edges.follow(np.asarray(crown) / edges.size, max(3, round(0.055 * panel_height)))
    if route is None:
        return None
    x, y = np.rint(route * edges.size).astype(int).T
    delta = max(2, round(0.019 * panel_height))
    if min(x) < 0 or max(x) >= edges.size[0] or min(y) < delta or max(y) + delta >= edges.size[1]:
        return None
    step = edges.luma[y + delta, x] - edges.luma[y - delta, x]
    # Repeated high-contrast print can lie near the outline. Require a
    # consistent foreground/background transition across the whole band.
    polarity = np.sign(np.median(step))
    if any(np.median(polarity * band) < 12 for band in np.array_split(step, 5)):
        return None
    if not np.all(np.diff(x) > 0) or not x[0] < cx < x[-1]:
        return None
    # The shoulders can agree across a narrow occluder. Check the actual
    # tape endpoint and both neighboring columns on the recovered edge.
    columns = np.arange(cx - 1, cx + 2)
    heights = np.rint(np.interp(columns, x, y)).astype(int)
    crossing = edges.luma[heights + delta, columns] - edges.luma[heights - delta, columns]
    if np.min(polarity * crossing) < 12:
        return None
    return float(np.interp(cx, x, y))


def backrest_slices(edges, detections, seat, vectors=None, face_out=None):
    """Return supported slices, or None when the seat/back junction is unverified."""
    if not seat:
        return {}
    size = edges.size
    width, height = size
    joint = np.array([[seat["x1"], seat["y1"]], [seat["x2"], seat["y2"]]]) * size
    center = joint.mean(axis=0)
    span = abs(joint[0, 0] - joint[1, 0])
    if span < 0.16 * width:
        return {}
    masks = []
    for cls, confidence, points in detections:
        if confidence < 0.45:
            continue
        mask = np.zeros((height, width), np.uint8)
        cv2.fillPoly(mask, [np.rint(points).astype(np.int32)], 1)
        masks.append((cls, mask))
    cx = int(np.clip(round(center[0]), 0, width - 1))
    # The exposed back ends at the seat crease. The base below the seat
    # often has the same segmentation class, so class alone is insufficient.
    backs = []
    for cls, mask in masks:
        ys = np.flatnonzero(mask[:, cx])
        if cls == 3 and len(ys) and abs(ys[-1] - center[1]) < 0.045 * span and np.ptp(ys) > 0.10 * height:
            backs.append(mask)
    if len(backs) != 1:
        return None
    back = backs[0]
    source = "photographed backrest"
    # Redraws can contain hidden paint layers. Use a closed face only when
    # it covers the same visible panel and its perimeter follows photo edges.
    best = 0.80
    if vectors:
        groups = {}
        for face in vectors["faces"]:
            poly = np.asarray(face["points"]) * size
            proposal = np.zeros_like(back)
            cv2.fillPoly(proposal, [np.rint(poly).astype(np.int32)], 1)
            overlap = np.count_nonzero(proposal & back)
            if overlap < 0.13 * back.sum() or overlap < 0.89 * proposal.sum():
                continue
            contours, _ = cv2.findContours(proposal, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            if not contours:
                continue
            contour = max(contours, key=cv2.contourArea)[:, 0]
            if len(contour) < 24 or min(edges.support(chunk / size) for chunk in np.array_split(contour, 8)) < 0.64:
                continue
            name = face["group"]
            if name in groups:
                groups[name] |= proposal
            else:
                groups[name] = proposal
        for name, proposal in groups.items():
            iou = np.count_nonzero(proposal & backs[0]) / max(1, np.count_nonzero(proposal | backs[0]))
            if iou > best:
                best, back = iou, proposal
                source = "Baidu face registered to photograph: " + name
    # A separately detected seat cushion can hide the frame junction. Require
    # the candidate to actually cross the proposed crease and separate the two
    # frame pieces at the center (a nearby cushion is insufficient).
    for cls, mask in masks:
        ys = np.flatnonzero(mask[:, cx])
        if cls != 2 or not len(ys) or abs(ys[0] - center[1]) > 0.055 * span:
            continue
        below = [np.flatnonzero(part[:, cx]) for part_cls, part in masks if part_cls == 3]
        if any(len(col) and abs(col[0] - ys[-1]) < 0.065 * span for col in below):
            return None
    if face_out is not None and source.startswith("Baidu"):
        contours, _ = cv2.findContours(back, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in sorted(contours, key=cv2.contourArea, reverse=True):
            polygon = cv2.approxPolyDP(contour, max(0.7, 0.001 * span), True)[:, 0]
            if len(polygon) >= 3:
                face_out.append((polygon / size).round(6).tolist())
    center_column = np.flatnonzero(back[:, cx])
    if not len(center_column):
        return {}
    top, foot = center_column[[0, -1]]
    if abs(foot - center[1]) > 0.045 * span:
        return {}
    # Look for a visible open band below a loose or covered back. A thin
    # contact shadow on an otherwise continuous crease is common upholstery.
    gap_votes = []
    for x in np.rint(np.linspace(cx - span * 0.32, cx + span * 0.32, 25)).astype(int):
        x = int(np.clip(x, 0, width - 1))
        ys = np.flatnonzero(back[:, x])
        if not len(ys):
            continue
        y = ys[-1]
        radius = max(4, round(0.18 * (foot - top)))
        if y < radius or y + radius >= height:
            continue
        strip = edges.luma[y-radius:y+radius+1, x]
        shoulder = min(np.median(strip[:radius//3]), np.median(strip[-(radius//3):]))
        dark = strip < min(55, 0.35 * shoulder)
        runs = np.split(np.flatnonzero(dark), np.flatnonzero(np.diff(np.flatnonzero(dark)) > 1) + 1)
        gap_votes.append(any(len(run) > max(3, 0.045 * (foot - top))
                             and min(abs(run - radius)) < radius * 0.6 for run in runs if len(run)))
    if gap_votes and np.mean(gap_votes) > 0.60:
        return None
    # A row of points on the real top boundary corroborates the height
    # endpoint. Fabric texture inside the backrest cannot supply the crown.
    crown = []
    for x in np.rint(np.linspace(cx - span * 0.12, cx + span * 0.12, 21)).astype(int):
        ys = np.flatnonzero(back[:, np.clip(x, 0, width - 1)])
        if len(ys):
            crown.append((x, ys[0]))
    result = {}
    # A line detector can miss a low-contrast crown. Check for a consistent
    # brightness change across the mask boundary at several nearby columns.
    steps = []
    delta = max(2, round(0.034 * (foot - top)))
    for x, y in crown:
        if delta <= y < height - delta:
            col = edges.luma[y - delta:y + delta + 1, x]
            steps.append(np.median(col[-delta:]) - np.median(col[:delta]))
    coherent = steps and max(np.mean(np.array(steps) > 7), np.mean(np.array(steps) < -7)) >= 0.76
    if len(crown) >= 17:
        crest = top
        if edges.support(np.array(crown) / size) < 0.76 and not coherent:
            crest = _nearby_crown(edges, crown, cx, foot - top)
        if crest is not None:
            result["A3"] = (np.array([[cx, crest], center]) / size, source)
    # Find the highest continuous contact on each wall independently. The
    # near end of a sloping arm can be much lower than its rear junction.
    contacts = []
    for side, cls in enumerate((0, 1)):
        arms = [mask for arm_class, mask in masks if arm_class == cls]
        if not arms:
            return result
        arm = np.maximum.reduce(arms)
        run = []
        for y in range(max(0, int(top - 0.15 * (foot - top))), foot):
            row = np.flatnonzero(back[y])
            arm_row = np.flatnonzero(arm[y, :cx] if side == 0 else arm[y, cx:])
            if len(row) and len(arm_row):
                wall = row[0 if side == 0 else -1]
                end = arm_row[-1] if side == 0 else arm_row[0] + cx
                if abs(end - wall) <= max(3, 0.022 * span):
                    run.append(((wall + end) * 0.5, y))
                    if len(run) >= max(6, round(0.14 * (foot - top))):
                        if edges.support(np.array(run) / size) >= 0.70:
                            break
                        run.pop(0)
                    continue
            run.clear()
        else:
            return result
        # A rounded arm first touches the back at its outer shoulder.
        # Follow that same shared boundary to its turn into the inner wall.
        head = np.array(run[0])
        upper = []
        for y in range(int(head[1]), int(head[1] + 0.40 * (foot - head[1]))):
            row = np.flatnonzero(back[y])
            if len(row):
                upper.append([row[0 if side == 0 else -1], y])
        if len(upper) < 5:
            return result
        upper = np.array(upper)
        inner_x = np.median(upper[len(upper) * 2 // 3:, 0])
        corner = np.array([inner_x, head[1]])
        contacts.append(upper[np.argmin(np.linalg.norm(upper - corner, axis=1))])
    a, b = np.array(contacts)
    if abs(a[1] - b[1]) > 0.18 * (foot - top):
        return result
    samples = np.rint(np.linspace(a, b, 81)[3:-3]).astype(int)
    if back[samples[:, 1], samples[:, 0]].mean() >= 0.95:
        result["A1"] = (np.array(contacts) / size, source)
    return result

