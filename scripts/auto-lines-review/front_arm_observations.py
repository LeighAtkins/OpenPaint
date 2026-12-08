"""Photo-only semantic masks for rolled-front guide and contact review."""

import numpy as np
import cv2
from PIL import Image


def observe_front_arms(rgb, predictor):
    image = Image.fromarray(rgb)
    image.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    working = np.asarray(image)
    masks = {}
    scores = {}
    # The shared cushion detector uses a higher default. Restore it after the
    # front-only prompt pass so subsequent cushion requests keep their settings.
    previous_confidence = predictor.args.conf
    predictor.reset_image()
    try:
        predictor.args.conf = 0.15
        predictor.set_image(np.ascontiguousarray(working[:, :, ::-1]))
        for name in (
            "armrest",
            "front face of sofa arm",
            "rolled sofa arm",
            "square sofa arm",
            "front base panel of sofa",
        ):
            found = predictor(text=[name])[0]
            masks[name] = (
                []
                if found.masks is None
                else [
                    dict(confidence=float(conf), points=poly.tolist())
                    for conf, poly in zip(found.boxes.conf.tolist(), found.masks.xy)
                    if len(poly) >= 4
                ]
            )
    finally:
        predictor.args.conf = previous_confidence
        predictor.reset_image()
    for family in ("rolled", "square"):
        peaks = [0.0, 0.0]
        for shape in masks[family + " sofa arm"]:
            left = np.median(np.asarray(shape["points"])[:, 0]) < image.width / 2
            side = 0 if left else 1
            peaks[side] = max(peaks[side], shape["confidence"])
        scores[family] = min(peaks)
    return working, dict(masks=masks, style=scores, size=list(image.size))

def review_rolled_front(working, observation, fit, labels, original=None):
    """Name the printed-right crossing only when the photo supports its contacts."""
    from rolled_front_guide import propose_rolled_front
    from rolled_cap_bilateral import bilateral_proposal, solve
    from rolled_cap_printed_contacts import corroborate_printed
    from rolled_cord_inspection import inspect_rolled_cord

    evidence = {}
    if not fit:
        proposed = propose_rolled_front("front_standard", None, [], observation, labels)
        if proposed is None:
            return fit, evidence
        fit = (proposed["guide"], [], proposed["missing"])
        evidence["frontArmFamilyDecision"] = "paired-roll-silhouettes"
        evidence["frontArmFamilyEvidence"] = dict(
            workingSize=observation["size"], **proposed["familyEvidence"]
        )
    if fit[0] == "rolled-front" and not any(line["label"] == "C2" for line in fit[1]):
        owners = {}
        polygons = {}
        arms = {row["side"]: row for row in solve(working, observation, owners=owners, owner_polygons=polygons)}
        route = bilateral_proposal(working, observation, sections_by_side=arms)
        if route is not None:
            right = arms["right"]
            # Opposite-arm geometry confirms the family, but its foot is a
            # different physical junction and does not set the printed tape height.
            check = corroborate_printed(working, arms["left"], right, check_opposite_foot=False)
            if not check["accepted"]:
                evidence["rolledC2Proposal"] = {
                    **route, "reason": "The arm edges or their junctions with the foot piping could not be confirmed.",
                    "contactReason": check["reason"],
                }
            else:
                path = np.asarray(check["routePx"])
                # Score the returned route, including the tips. Allow a single raster pixel
                # at the border where an image-traced welt meets the segmentation polygon.
                x, y = np.minimum(np.rint(np.linspace(*path, 101)).astype(int).T,
                                  (np.asarray(observation["size"]) - 1)[:, None])
                distances = cv2.distanceTransform(1 - owners["right"], cv2.DIST_L2, 5)
                spills = distances[y, x]
                if np.mean(spills > 1) <= 0.02:
                    outside, inside = (path / observation["size"]).tolist()
                    line = dict(
                        label="C2", x1=outside[0], y1=outside[1], x2=inside[0], y2=inside[1],
                        isCurve=False, faceOwner="right rolled-arm front cap",
                        geometrySource="Place the tape across the lower upright, from the outside edge to the inside welt. The rolled-arm guide sets the crossing height between the under-roll turn and the foot piping.",
                        physicalLandmarks=[
                            dict(feature="outside wall at the guide crossing", point=outside),
                            dict(feature="inner wall at the same face station", point=inside),
                        ],
                        geometryEvidence=dict(
                            method="rolled-cap-flank-check", workingSize=observation["size"],
                            stationFraction=right["station"], outsideFaceFraction=float(np.mean(spills > 0)),
                            outsideByMoreThanOnePx=float(np.mean(spills > 1)), maximumSpillPx=float(spills.max()),
                            foot=route["foot"], innerFoot=route["innerFoot"], outerTurn=route["outerTurn"],
                            oppositeRoute=route["oppositeRoute"], contactCheck=check,
                        ),
                    )
                    fit = (fit[0], [*fit[1], line], [label for label in fit[2] if label != "C2"])
                else:
                    evidence["rolledC2Proposal"] = {**route, "reason": "The proposed tape leaves the detected front cap."}
            proposal = evidence.get("rolledC2Proposal")
            if proposal is not None and original is not None:
                inspection = inspect_rolled_cord(original, observation["size"], polygons.get("right"), proposal)
                if inspection is not None:
                    proposal.update(inspection)
    return fit, evidence


def review_prompted_square_front(working, observation, fit, labels, original=None):
    """Recover a missing guide or missing C2 from the photographed arm caps."""
    from square_prompt_family import select_square_front
    from square_prompt_tape import square_prompt_tape
    from square_cap_texture import texture_wall
    from square_cap_owner import arm_mask, verify_owner
    from square_crown_weave import estimate as estimate_crown

    if fit and (
        fit[0] not in ("square-front", "square-front-flush")
        or any(line["label"] == "C2" for line in fit[1])
    ):
        return fit, {}
    family = select_square_front(working, observation)
    if family is None:
        return fit, {}
    guide, lines, missing = fit or ("square-front-flush", [], labels)
    evidence = {"squarePromptFamily": family.get("evidence", {})}
    check = square_prompt_tape(working, observation, family)
    evidence["squarePromptContact"] = {"candidateLocated": check["accepted"], "reason": check["reason"]}
    if not check["accepted"]:
        return (guide, lines, missing), evidence

    size = np.asarray(observation["size"])
    path = np.asarray(check["pathPx"], float)
    reason = "The crown and hem suggest a C2 path. Its alignment through the rounded cap edge is unverified."
    hull = np.asarray(family["right"], np.float32).reshape(-1, 2)
    refined = texture_wall(working, path, family["right"])
    if refined is not None:
        path, support = refined
        evidence["squarePromptContact"]["texture"] = support
        owner, owner_check = verify_owner(working, observation, family["right"], path)
        evidence["squarePromptContact"]["owner"] = owner_check
        reason = owner_check["reason"]
        if owner is not None:
            contours, _ = cv2.findContours(owner, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            hull = max(contours, key=cv2.contourArea).reshape(-1, 2).astype(np.float32)
            reason = ("The upright and hem follow the fabric. The top endpoint is estimated "
                      "from the arm outline; the crown seam junction remains unverified.")
            if original is not None:
                crown = estimate_crown(
                    Image.fromarray(original), arm_mask(working.shape, family["right"]),
                    owner.astype(bool), path, {"square": owner},
                )
                evidence["squarePromptContact"]["transverseCrown"] = {
                    "accepted": crown["accepted"], "reason": crown["reason"],
                }
                reason = crown["reason"]
                if crown["accepted"]:
                    traced = np.asarray(crown["proposal"], float)
                    verified, checks = verify_owner(working, observation, family["right"], traced)
                    evidence["squarePromptContact"]["transverseCrown"].update(
                        accepted=verified is not None, finalOwner=checks,
                    )
                    reason = checks["reason"]
                    if verified is not None:
                        points = (traced / size).tolist()
                        outline = cv2.approxPolyDP(hull, .8, True).reshape(-1, 2)
                        traces = [(np.asarray(trace["onset"]) / size).tolist() for trace in crown["traces"]]
                        line = dict(
                            label="C2", x1=points[0][0], y1=points[0][1],
                            x2=points[-1][0], y2=points[-1][1],
                            isCurve=True, curvePoints=points, faceOwner="right square-arm front cap",
                            physicalLandmarks=[
                                dict(point=points[0], feature="the crown-to-cap change in weave direction reaches the outside lip"),
                                dict(point=points[-1], feature="the outer cap edge meets the lower fabric hem"),
                            ],
                            geometrySource="Follow the outside edge of the front cap from the crown turn to the hem.",
                            geometryEvidence=dict(
                                method="native-transverse-crown", workingSize=size.tolist(),
                                sourceSize=list(original.shape[1::-1]), armOutline=(outline / size).tolist(),
                                nativeWeaveBoundary=traces[0], workingWeaveBoundary=traces[1],
                                nativeDetail=crown["nativeDetail"], maximumContactSpreadPx=crown["spread"],
                                stock=support, owner=checks,
                            ),
                        )
                        return (guide, [*lines, line], [label for label in missing if label != "C2"]), evidence
    points = (path / size).tolist()
    outline = cv2.approxPolyDP(hull, .8, True).reshape(-1, 2)
    # The exterior-wall tracer can cut inside a rounded lip between two good
    # contacts. Expose its hypothesis separately from the editable measurements.
    evidence["squareC2Proposal"] = dict(
        route=points, armOutline=(outline / size).tolist(),
        reason=reason,
    )
    return (guide, lines, missing), evidence
