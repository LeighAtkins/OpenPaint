"""Shared streaming Auto Lines API for GPU preview and local replay."""
import base64
import hashlib
import hmac
import io
import json
import os
import queue
import threading
from pathlib import Path


def create_app(model):
    import numpy as np
    from fastapi import FastAPI, Header, HTTPException
    from fastapi.responses import StreamingResponse
    from PIL import Image, ImageDraw, ImageOps
    from serve_sofa_lines_v3 import scls
    from front_crown_visibility import abstain_occluded_front_a3
    from front_crown_contact import attach_front_a3_crown
    from front_arm_observations import observe_front_arms, review_rolled_front, review_prompted_square_front
    from square_cap_wall import missing_square_cap_height
    from guide_fit import GUIDES, Edges, finalize_rear_width, fit_guide, review_fit, routes_svg
    from vector_panel import apply_panel, corroborate_curved_side, register_panel
    from compile_vector_faces import faces as compile_faces
    vector_cache = json.loads(Path(__file__).with_name("vector_faces.json").read_text())

    web = FastAPI()
    lock = threading.Lock()

    def thumbnail(array):
        img = Image.fromarray(array)
        img.thumbnail((640, 400))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()

    @web.post("/trace")
    def trace(payload: dict, x_api_key: str = Header(default="")):
        if not x_api_key or not hmac.compare_digest(x_api_key, os.environ["SOFA_LINES_API_KEY"]):
            raise HTTPException(401)
        source_bytes = base64.b64decode(payload["imageDataUrl"].split(",")[-1])
        with Image.open(io.BytesIO(source_bytes)) as uploaded:
            rgb = np.array(ImageOps.exif_transpose(uploaded).convert("RGB"))
        vectors = vector_cache.get(hashlib.sha256(source_bytes).hexdigest()) if payload.get("useVectorFaces",True) else None
        if payload.get("vectorProposal") is not None:
            proposal=payload["vectorProposal"]
            if not isinstance(proposal,dict) or not isinstance(proposal.get("svg"),str) or len(proposal["svg"])>750000:
                raise HTTPException(400,"Invalid SVG redraw")
            try:
                candidates=compile_faces(io.BytesIO(proposal["svg"].encode()),rgb.shape[1::-1])
            except (ValueError,TypeError,KeyError,IndexError,ArithmeticError,SyntaxError) as err:
                raise HTTPException(400,"Cannot read the supplied SVG redraw") from err
            vectors=dict(redraw=str(proposal.get("redraw","Imported SVG"))[:120],faces=candidates)
        events = queue.Queue()

        def compute():
            with lock:
                seg, crop = model._run_seg_and_style, model._build_crop_9ch

                def show_parts(image, *args):
                    result = seg(image, *args)
                    _, masks, view, _, _, _ = result
                    colored = image.copy()
                    colors = [(42,193,181),(255,161,69),(138,129,255),(255,112,152),(103,178,255)]
                    for mask, color in zip(masks, colors):
                        pixels = mask > .5
                        colored[pixels] = .5 * image[pixels] + .5 * np.array(color)
                    events.put(dict(stage="Fabric parts", image=thumbnail(colored), detail=view))
                    return result

                def show_depth(*args):
                    result = crop(*args)
                    x,y,cw,ch,w,h=result[1]
                    events.put(dict(stage="Relative depth · cropped frame", image=thumbnail(result[2]), region=[x/w,y/h,cw/w,ch/h]))
                    return result

                def overlay(lines):
                    img = Image.fromarray(rgb)
                    img.thumbnail((640, 400))
                    pen = ImageDraw.Draw(img)
                    for line in lines:
                        a = np.array([line["x1"], line["y1"]])
                        b = np.array([line["x2"], line["y2"]])
                        points = line.get("curvePoints") or [a, b]
                        if not line.get("curvePoints") and line.get("isCurve") and "mx" in line:
                            mid = np.array([line["mx"], line["my"]])
                            control = 2 * mid - (a + b) / 2
                            points = [(1-t)**2*a + 2*t*(1-t)*control + t*t*b for t in np.linspace(0, 1, 24)]
                        pixels = [(float(x)*img.width, float(y)*img.height) for x,y in points]
                        split=line.get("hiddenFrom")
                        if split is None:
                            pen.line(pixels, fill="#006cda", width=3)
                        else:
                            pen.line(pixels[:split+1],fill="#08754f",width=3)
                            for k in range(split,len(pixels)-1,2):
                                pen.line(pixels[k:k+2],fill="#08754f",width=2)
                        pen.text(pixels[0], line["label"], stroke_width=1, stroke_fill="white", fill="black")
                    return thumbnail(np.asarray(img))

                match = scls.match_svg_templates
                reported_candidates = False
                def show_candidates(style_probs, view, *args, **kwargs):
                    nonlocal reported_candidates
                    if not reported_candidates:
                        reported_candidates = True
                        entry = next(reversed(model._img_cache.values()), {})
                        route_key = (view, bool(payload.get("flipArm")))
                        candidates = entry.get("raw_by_key", {}).get(route_key, []) if view != "cushion" else []
                        if candidates:
                            events.put(dict(stage="Before guide refinement", image=overlay(candidates)))
                    return match(style_probs, view, *args, **kwargs)

                try:
                    model._img_cache.clear()
                    scls.match_svg_templates = show_candidates
                    model._run_seg_and_style, model._build_crop_9ch = show_parts, show_depth
                    events.put(dict(stage="Detecting upholstery"))
                    result = model.predict(rgb, view_override=payload.get("viewOverride","auto"), template_id=payload.get("templateId",""), flip_arm=bool(payload.get("flipArm")), cushion_index=payload.get("cushionIndex"), arm_shape=payload.get("armShape",""))
                    if payload.get("fitReviewGuide") is True:
                        events.put(dict(stage="Original prediction", image=overlay(result["lines"])))
                        entry = next(reversed(model._img_cache.values()), {})
                        prediction = entry.get("seg_res")
                        detections = []
                        if prediction is not None and prediction.masks is not None:
                            detections = list(zip(prediction.boxes.cls.cpu().tolist(), prediction.boxes.conf.cpu().tolist(), prediction.masks.xy))
                        members = None
                        if (result.get("view") == "cushion" and len(result.get("cushionInstances", [])) > 1
                                and (payload.get("cushionIndex") in (None, "all", "grouped")
                                     or len({i.get("svgCode") for i in result["cushionInstances"]}) > 1)):
                            # The predictor keeps the individual landmark seeds before it
                            # collapses cushions of one shape into a representative.
                            members = entry.get("raw_by_key", {}).get(("cush", ""))
                            if not members and result.get("activeCushionIndex") == "all":
                                members = [
                                    dict(index=inst["index"], lines=[
                                        dict(line, label=label) for label in "ABCD" for line in result["lines"]
                                        if line["label"] == f'{label}{inst["index"]+1}'
                                    ]) for inst in result["cushionInstances"]
                                ]
                        backrest_face = []
                        fit_evidence = {}
                        def show_arm_owners(parts, selected, outside):
                            image = Image.fromarray(rgb)
                            draw = ImageDraw.Draw(image, "RGBA")
                            for indexes, color in ((outside, (242, 163, 60)), (selected, (32, 188, 177))):
                                for index in indexes:
                                    points = [tuple(p) for p in parts[index][2].tolist()]
                                    draw.polygon(points, fill=(*color, 45), outline=(*color, 255), width=2)
                            events.put(dict(stage="Attached front arms", detail="Teal arms meet the deck. Amber pieces stand outside.",
                                            image=thumbnail(np.asarray(image))))
                        fit = review_fit(rgb, result, detections, vector_faces=vectors, cushion_members=members,
                                         backrest_face=backrest_face, defer_rear_width=bool(vectors),
                                         fit_evidence=fit_evidence,
                                         face_predictor=getattr(getattr(model, "cushion_v5", None), "sam", None),
                                         show_arm_owners=show_arm_owners)
                        if vectors:
                            def face_overlay(faces):
                                im = Image.fromarray(rgb)
                                im.thumbnail((640,400))
                                pen = ImageDraw.Draw(im)
                                for face in faces:
                                    p = [(float(x)*im.width,float(y)*im.height) for x,y in face]
                                    pen.line(p + p[:1], fill="#15c7a6", width=2)
                                return thumbnail(np.asarray(im))
                            events.put(dict(stage="Baidu face proposals",
                                detail=f'{len(vectors["faces"])} candidate faces',
                                image=face_overlay(f["points"] for f in vectors["faces"])))
                            guide = {"side":"square-side","back":"square-back","cushion":"boxed"}.get(result["view"])
                            if guide=="boxed" and (not fit or fit[0]!="boxed" or any("cushionIndex" in line for line in fit[1])):
                                guide=None
                            if fit and fit[0] in ("sloped-side","rolled-side","short-back-side"):
                                guide=None
                            registered=register_panel(vectors,guide,Edges(rgb),detections) if guide else None
                            baseline=fit
                            if registered and guide=="square-side" and (not fit or fit[0]!=guide):
                                routes,missing=fit_guide(rgb,result,guide,detections=detections)
                                if {"F3","G1","G2"} <= {l["label"] for l in routes}:
                                    baseline=(guide,routes,missing)
                            applied=[line["label"] for line in fit[1] if line.get("geometrySource","").startswith("Baidu")] if fit else []
                            if applied and fit[0] in ("square-front", "square-front-flush", "sloped-front-sb", "sloped-front-hb", "rolled-front"):
                                events.put(dict(stage="Photo-registered front measurements",detail=", ".join(applied),
                                    image=overlay([line for line in fit[1] if line["label"] in applied])))
                            curved=corroborate_curved_side(vectors,fit,np.array(rgb.shape[1::-1]),detections)
                            panel = None
                            if curved:
                                panel = curved["points"]
                                applied=[line["label"] for line in fit[1]]
                                events.put(dict(stage="Photo-confirmed sloped side",image=face_overlay([curved["points"]])))
                            if registered and baseline and baseline[0]==guide:
                                merged,applied=apply_panel(baseline,registered)
                                if applied:
                                    fit=merged
                                    panel = np.concatenate(registered[0]).round(6).tolist()
                                    events.put(dict(stage="Photo-registered Baidu face",
                                        detail=guide,image=face_overlay([np.concatenate(registered[0])])))
                            if fit and fit[0] == "square-back":
                                # Check the final registered width, after its contacts were used for J1.
                                fit = finalize_rear_width(rgb, fit, fit_evidence)
                                retained = {route["label"] for route in fit[1]}
                                applied = [label for label in applied if label in retained]
                            back_labels = [key for key in applied if key in ("A1", "A3")] if backrest_face else []
                            if back_labels:
                                events.put(dict(stage="Registered backrest face", detail=", ".join(back_labels),
                                                image=face_overlay(backrest_face)))
                                panel = backrest_face[0]
                            result["vectorFaceEvidence"]=dict(redraw=vectors["redraw"],
                                candidates=len(vectors["faces"]),applied=applied,
                                panel=panel, panelLabels=back_labels or applied, extraPanels=backrest_face[1:] if back_labels else [])
                        # The final matched guide and all earlier tape fits take precedence.
                        if (fit and fit[0] in ("square-front", "square-front-flush") and result.get("view") == "front_standard"
                                and not any(line["label"] == "C2" for line in fit[1])):
                            owners = fit_evidence.get("frontArmOwnership")
                            cap_parts = detections
                            if owners and owners["detached"]:
                                cap_parts = [part for i, part in enumerate(detections)
                                             if part[0] not in (0, 1) or i in owners["attached"]]
                            cap = missing_square_cap_height(rgb, cap_parts)
                            if cap is None:
                                cap = missing_square_cap_height(rgb, cap_parts, material_recovery=True)
                            if cap is not None:
                                fit = (fit[0], [*fit[1], cap], [label for label in fit[2] if label != "C2"])
                                fit_evidence["squareC2EndSupport"] = "supported"
                        if (result.get("view") == "front_standard"
                                and (not fit or (fit[0] in ("rolled-front", "square-front", "square-front-flush")
                                     and not any(line["label"] == "C2" for line in fit[1])))):
                            predictor = getattr(getattr(model, "cushion_v5", None), "sam", None)
                            if predictor is not None:
                                events.put(dict(stage="Checking arm cap shapes and seams"))
                                try:
                                    working, stock = observe_front_arms(rgb, predictor)
                                    fit, arm_evidence = review_rolled_front(
                                        working, stock, fit, GUIDES["rolled-front"][1].split(), original=rgb)
                                    fit_evidence.update(arm_evidence)
                                    square_labels = GUIDES[fit[0]][1].split() if (fit and fit[0] in ("square-front", "square-front-flush")) else GUIDES["square-front-flush"][1].split()
                                    fit, square_evidence = review_prompted_square_front(
                                        working, stock, fit, square_labels, original=rgb)
                                    fit_evidence.update(square_evidence)
                                except Exception:
                                    import logging
                                    logging.getLogger(__name__).exception("Front-arm review failed")
                                    fit_evidence["frontArmReviewStatus"] = "unavailable"
                        result["originalTemplate"] = result["activeTemplate"]
                        result["reviewGuide"] = fit[0] if fit else None
                        result["reviewFitVersion"] = 98
                        result.update(fit_evidence)
                        result["lines"] = fit[1] if fit else []
                        attach_front_a3_crown(rgb, result)
                        result["unresolvedLabels"] = fit[2] if fit else []
                        if not fit and "squareC2EndSupport" in fit_evidence:
                            result["unresolvedLabels"] = GUIDES["square-front-flush"][1].split()
                        elif not fit and fit_evidence.get("frontArmFamilyDecision") == "paired-roll-noses":
                            result["unresolvedLabels"] = GUIDES["rolled-front"][1].split()
                        if abstain_occluded_front_a3(rgb, result):
                            result["frontCrownVisibility"] = "occluded"
                        result["activeTemplate"] = f"review:{fit[0]}" if fit else None
                        result["svg"] = routes_svg(result["lines"])
                    events.put(dict(stage="Mapped paths", image=overlay(result["lines"]), result=result))
                except Exception:
                    import traceback
                    traceback.print_exc()
                    events.put(dict(error="The GPU could not map this image."))
                finally:
                    scls.match_svg_templates = match
                    model._run_seg_and_style, model._build_crop_9ch = seg, crop
                    events.put(None)

        def stream():
            threading.Thread(target=compute, daemon=True).start()
            while (event := events.get()) is not None:
                yield json.dumps(event) + "\n"
        return StreamingResponse(stream(), media_type="application/x-ndjson")
    return web


if __name__ == "__main__":
    # Run the identical review endpoint on a local GPU or a Colab runtime.
    import argparse
    import sys
    import uvicorn

    parser = argparse.ArgumentParser(description="Serve SofaPaint Auto Lines on a local CUDA GPU.")
    parser.add_argument("--port", type=int, default=8091)
    args = parser.parse_args()
    if not os.environ.get("SOFA_LINES_API_KEY"):
        parser.error("Set SOFA_LINES_API_KEY for authenticated /trace requests.")
    pipeline_dir = os.environ.get("SOFA_LINES_V3_DIR", "/mnt/c/dataset_pipeline_seg/line_pipeline/v3_pipeline")
    sys.path.insert(0, pipeline_dir)
    from serve_sofa_lines_v3 import SofaLinePipelineV3

    uvicorn.run(create_app(SofaLinePipelineV3(device_override="cuda")), host="127.0.0.1", port=args.port)
