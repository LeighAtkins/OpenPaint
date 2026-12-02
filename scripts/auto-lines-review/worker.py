"""Preview-only streaming adapter around the deployed SofaLines predictor."""
import base64
import hmac
import io
import json
import os
import queue
import sys
import threading
from pathlib import Path

import modal

sys.path.insert(0, "/mnt/c/dataset_pipeline_seg/line_pipeline/v2_pipeline/modal_deploy")
from modal_sofa_lines import image, vol

app = modal.App("sofapaint-review-trace")
image = image.add_local_file(Path(__file__).with_name("guide_fit.py"), remote_path="/app/guide_fit.py")

image = image.add_local_file(Path(__file__).with_name("cap_contact.py"), remote_path="/app/cap_contact.py")

image = image.add_local_file(Path(__file__).with_name("rounded_t_cushion.py"), remote_path="/app/rounded_t_cushion.py")

for module in ("cushion_outline.py", "box_cushion.py"):
    image = image.add_local_file(Path(__file__).with_name(module), remote_path=f"/app/{module}")

@app.cls(image=image, gpu="T4", volumes={"/models": vol}, secrets=[modal.Secret.from_name("sofa-lines-secret")], scaledown_window=120, timeout=150, enable_memory_snapshot=True)
class Review:
    @modal.enter(snap=True)
    def start(self):
        os.environ.update(SOFA_LINES_V2_DIR="/models/v2_pipeline", SOFA_LINES_V3_DIR="/models/v3_pipeline", SOFA_LINES_SEG_MODEL="/models/seg_best.pt")
        sys.path.insert(0, "/app")
        from serve_sofa_lines_v3 import SofaLinePipelineV3
        self.model = SofaLinePipelineV3(device_override="cpu")

    @modal.enter(snap=False)
    def activate(self):
        self.model.to_cuda()

    @modal.asgi_app()
    def api(self):
        import numpy as np
        from fastapi import FastAPI, Header, HTTPException
        from fastapi.responses import StreamingResponse
        from PIL import Image, ImageDraw
        from serve_sofa_lines_v3 import scls
        from guide_fit import review_fit, routes_svg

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
            rgb = np.array(Image.open(io.BytesIO(base64.b64decode(payload["imageDataUrl"].split(",")[-1]))).convert("RGB"))
            events = queue.Queue()

            def compute():
                with lock:
                    model = self.model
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
                            fit = review_fit(rgb, result, detections)
                            result["originalTemplate"] = result["activeTemplate"]
                            result["reviewGuide"] = fit[0] if fit else None
                            result["reviewFitVersion"] = 12
                            result["lines"] = fit[1] if fit else []
                            result["unresolvedLabels"] = fit[2] if fit else []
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

