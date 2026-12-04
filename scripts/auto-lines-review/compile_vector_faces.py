"""Compile photo-paired Unlimited-SVG redraws into compact face proposals.

python compile_vector_faces.py --photos DIR --redraws DIR --output FILE
Inputs are NAME.webp and NAME-baidu.svg. Build dependencies: fonttools, defusedxml, numpy and Pillow.
"""

import argparse
import hashlib
import json
import re
from defusedxml import ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image
from fontTools.pens.basePen import BasePen
from fontTools.svgLib.path import parse_path


class OutlinePen(BasePen):
    def __init__(self):
        super().__init__(None)
        self.closed = []
        self.points = []

    def _moveTo(self, p):
        self.points = [p]

    def _lineTo(self, p):
        self.points.append(p)

    def _curveToOne(self, a, b, c):
        p, a, b, c = np.asarray([self.points[-1], a, b, c])
        for t in np.linspace(0, 1, 13)[1:]:
            self.points.append(
                (1 - t) ** 3 * p
                + 3 * (1 - t) ** 2 * t * a
                + 3 * (1 - t) * t * t * b
                + t**3 * c
            )

    def _qCurveToOne(self, a, b):
        p, a, b = np.asarray([self.points[-1], a, b])
        for t in np.linspace(0, 1, 11)[1:]:
            self.points.append((1 - t) ** 2 * p + 2 * (1 - t) * t * a + t * t * b)

    def _closePath(self):
        if len(self.points) >= 3:
            self.closed.append(np.asarray(self.points))
        self.points = []

    def _endPath(self):
        self.points = []


def faces(svg, photo_size):
    root = ET.parse(svg).getroot()
    left, top, width, height = map(
        float, re.split(r"[ ,]+", root.attrib["viewBox"].strip())
    )
    if width <= 0 or height <= 0 or not np.isfinite([left, top, width, height]).all():
        raise ValueError("Invalid viewBox")
    if len(list(root.iter())) > 5000:
        raise ValueError("SVG element limit exceeded")
    scale = min(width / photo_size[0], height / photo_size[1])
    display = np.array(photo_size) * scale
    offset = np.array([left, top]) + ([width, height] - display) / 2
    result = []
    ids = {e.get("id"): e for e in root.iter() if e.get("id")}
    seen = set()

    def visit(node, groups, fill):
        if len(result) >= 64 or len(groups) > 40:
            return
        tag = node.tag.split("}")[-1]
        if tag not in ("svg", "g", "path", "ellipse", "use") or any(
            k in node.attrib
            for k in ("transform", "clip-path", "mask", "filter", "style")
        ):
            return
        fill = node.get("fill", fill)
        if tag == "g":
            groups = [*groups, node.get("id", "")]
        if re.search(
            r"shadow|background|texture|fabric-contours|details|feet|legs",
            " ".join(groups),
            re.I,
        ):
            return
        if tag == "use":
            target = node.get(
                "href", node.get("{http://www.w3.org/1999/xlink}href", "")
            )
            element = ids.get(target[1:]) if target.startswith("#") else None
            if (
                element is not None
                and element.tag.split("}")[-1] in ("path", "ellipse")
                and not any(node.get(k) for k in ("x", "y"))
            ):
                visit(element, groups, fill)
            return
        polygons = []
        if tag == "path" and fill != "none":
            if len(node.get("d", "")) > 32000:
                return
            pen = OutlinePen()
            parse_path(node.get("d", ""), pen)
            # Holes/compound shapes do not describe one simple panel.
            if len(pen.closed) == 1:
                polygons = pen.closed
        elif tag == "ellipse" and fill != "none":
            a = np.linspace(0, 2 * np.pi, 72, endpoint=False)
            polygons = [
                np.column_stack(
                    [
                        float(node.get("cx", 0)) + float(node.get("rx", 0)) * np.cos(a),
                        float(node.get("cy", 0)) + float(node.get("ry", 0)) * np.sin(a),
                    ]
                )
            ]
        for poly in polygons:
            p = (poly - offset) / display
            area = (
                abs(p[:, 0] @ np.roll(p[:, 1], 1) - p[:, 1] @ np.roll(p[:, 0], 1)) / 2
            )
            if 0.012 < area < 0.76 and np.all(p > -0.06) and np.all(p < 1.06):
                key = (tuple(groups), p.round(5).tobytes())
                if key in seen:
                    continue
                seen.add(key)
                result.append(
                    {
                        "group": "/".join(filter(None, groups)),
                        "points": p.round(5).tolist(),
                    }
                )
        for child in node:
            visit(child, groups, fill)

    visit(root, [], "black")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("photos", "redraws", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    records = {}
    for svg in sorted(args.redraws.glob("*-baidu.svg")):
        photo = args.photos / (svg.name.removesuffix("-baidu.svg") + ".webp")
        digest = hashlib.sha256(photo.read_bytes()).hexdigest()
        with Image.open(photo) as im:
            records[digest] = {"redraw": svg.name, "faces": faces(svg, im.size)}
    if not records:
        parser.error("No paired Baidu redraws found")
    args.output.write_text(json.dumps(records, separators=(",", ":")), encoding="utf-8")
