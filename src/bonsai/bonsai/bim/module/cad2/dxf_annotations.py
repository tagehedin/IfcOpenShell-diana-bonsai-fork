# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 diana-bonsai-fork
#
# This file is part of Bonsai.
#
# Bonsai is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Bonsai is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Bonsai.  If not, see <http://www.gnu.org/licenses/>.

"""Text, dimensions and other annotations of a drawing SVG into the DXF (Martin 2026-12-10).

Bonsai's DXF export (tool.Drawing.convert_svg_to_dxf) only converted the model linework; everything the
annotation writer (drawing/svgwriter.py) puts after it - texts, dimensions with their end ticks, levels,
grids, section marks, symbols - was dropped. This walks those SVG elements, applies their transforms and
writes DXF lines, polylines, circles and texts in paper millimetres, like the linework.

Layers: IfcAnnotation-<TYPE>, e.g. IfcAnnotation-DIMENSION, IfcAnnotation-TEXT.

Known limits (judgment calls, 2026-12-10): fills are not hatched (an arrowhead is its outline), curves in paths
(arcs of angle dimensions) become straight lines between their end points, and marker-mid (break lines) is
left out."""

from __future__ import annotations

import math
import re
from collections.abc import Callable

import numpy as np

from bonsai.bim.module.drawing import drawing_font

SVG = "{http://www.w3.org/2000/svg}"
XLINK = "{http://www.w3.org/1999/xlink}"
IFC = "{http://www.ifcopenshell.org/ns}"

DEFAULT_TEXT_HEIGHT = 2.5  # mm on paper (Bonsai's default text, CSS "text, tspan { /* 2.5mm */ }")
STROKE_WIDTH = 0.25  # mm: .IfcAnnotation stroke-width, the scale of Bonsai's markers (markerUnits=strokeWidth)

_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"


# --- geometry helpers ------------------------------------------------------------------------------------


def parse_transform(text: str | None) -> np.ndarray:
    """SVG transform attribute -> 3x3 matrix (translate, rotate, scale, matrix, in order)."""
    m = np.eye(3)
    if not text:
        return m
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", text):
        v = [float(a) for a in re.findall(_NUMBER, args)]
        t = np.eye(3)
        if name == "translate" and v:
            t[0, 2], t[1, 2] = v[0], v[1] if len(v) > 1 else 0.0
        elif name == "scale" and v:
            t[0, 0], t[1, 1] = v[0], v[1] if len(v) > 1 else v[0]
        elif name == "rotate" and v:
            a = math.radians(v[0])
            r = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
            if len(v) >= 3:
                c = np.eye(3)
                c[0, 2], c[1, 2] = v[1], v[2]
                back = np.eye(3)
                back[0, 2], back[1, 2] = -v[1], -v[2]
                r = c @ r @ back
            t = r
        elif name == "matrix" and len(v) == 6:
            t = np.array([[v[0], v[2], v[4]], [v[1], v[3], v[5]], [0, 0, 1]])
        m = m @ t
    return m


def _apply(m: np.ndarray, pts) -> list[tuple[float, float]]:
    """Points through the matrix, then to DXF (y up, like the linework: SVG y is negated)."""
    out = []
    for x, y in pts:
        p = m @ (x, y, 1.0)
        out.append((float(p[0]), float(-p[1])))
    return out


def parse_path(d: str) -> list[tuple[list[tuple[float, float]], bool]]:
    """SVG path data -> polylines [(points, closed)]. Lines exactly; curves (C, S, Q, T, A) as a straight
    line to their end point."""
    tokens = re.findall(rf"[MmLlHhVvZzCcSsQqTtAa]|{_NUMBER}", d)
    polys: list[tuple[list[tuple[float, float]], bool]] = []
    cur: list[tuple[float, float]] = []
    x = y = 0.0
    start = (0.0, 0.0)
    cmd = ""
    i = 0
    sizes = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}

    def flush(closed: bool = False) -> None:
        nonlocal cur
        if len(cur) >= 2:
            polys.append((cur, closed))
        cur = []

    while i < len(tokens):
        tok = tokens[i]
        if re.match(r"[A-Za-z]", tok):
            cmd = tok
            i += 1
            if cmd in "Zz":
                if cur:
                    flush(closed=True)
                x, y = start
                continue
        upper = cmd.upper()
        n = sizes.get(upper, 0)
        if not n or i + n > len(tokens):
            break
        try:
            v = [float(t) for t in tokens[i : i + n]]
        except ValueError:
            break
        i += n
        rel = cmd.islower()
        if upper == "H":
            x = x + v[0] if rel else v[0]
        elif upper == "V":
            y = y + v[0] if rel else v[0]
        else:
            nx, ny = v[-2], v[-1]
            x, y = (x + nx, y + ny) if rel else (nx, ny)
        if upper == "M":
            flush()
            start = (x, y)
            cur = [(x, y)]
            cmd = "l" if rel else "L"  # further pairs after a moveto are linetos
        else:
            if not cur:
                cur = [start]
            cur.append((x, y))
    flush()
    return polys


# --- CSS: text sizes and markers --------------------------------------------------------------------------


def capital_of(root) -> float:
    """Height of a capital to the size of the letters, in the font the drawing is written with."""
    carried = any("@font-face" in (s.text or "") for s in root.iter(f"{SVG}style"))
    return drawing_font.OLD_CAPITAL if carried else drawing_font.CAPITAL


def parse_css(root) -> tuple[dict[str, float], dict[str, dict[str, str]]]:
    """Text height (mm) per class, and the markers (start/end -> marker id) per PredefinedType."""
    css = "\n".join(s.text or "" for s in root.iter(f"{SVG}style"))
    capital = capital_of(root)
    heights: dict[str, float] = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        size = re.search(r"font-size\s*:\s*(" + _NUMBER + ")", body)
        if not size:
            continue
        note = re.search(r"/\*\s*(" + _NUMBER + r")\s*mm\s*\*/", body)
        height = float(note.group(1)) if note else float(size.group(1)) * capital
        for sel in selectors.split(","):
            sel = sel.strip()
            m = re.fullmatch(r"(?:text|tspan)\.([\w-]+)", sel)
            if m:
                heights[m.group(1)] = height
            elif sel in ("text", "tspan"):
                heights[""] = height
    markers: dict[str, dict[str, str]] = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        found = dict(re.findall(r"marker-(start|end)\s*:\s*url\(#([\w-]+)\)", body))
        if not found:
            continue
        for sel in selectors.split(","):
            m = re.search(r"\.PredefinedType-([A-Z]+)", sel)
            if m:
                markers.setdefault(m.group(1), {}).update(found)
    return heights, markers


# --- the walk ---------------------------------------------------------------------------------------------


def parse_dashes(root) -> list[tuple[frozenset[str], str]]:
    """The stylesheet's dashed lines: (classes the element must have, dashes), in the order of the stylesheet."""
    css = "\n".join(style.text or "" for style in root.iter(f"{SVG}style"))
    out = []
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
        found = re.search(r"stroke-dasharray:\s*([^;]+)", body)
        for selector in selectors.split(",") if found else ():
            if re.fullmatch(r"(\.[\w-]+)+", selector.strip()):
                out.append((frozenset(selector.strip()[1:].split(".")), found.group(1)))
    return out


class AnnotationWriter:
    def __init__(self, doc, msp, root, layer_for: Callable[[str, str | None], str]):
        self.doc, self.msp, self.root, self.layer_for = doc, msp, root, layer_for
        self.dashes, self.linetypes = parse_dashes(root), {}
        self.ids = {el.get("id"): el for el in root.iter() if el.get("id")}
        self.heights, self.markers = parse_css(root)
        self.capital, self.style = capital_of(root), text_style(doc, root)
        self.count = 0
        # diana-bonsai-fork 2026-12-11: dimension segments (paper mm, DXF y up), their layer and the figure the SVG
        # shows; written as real DIMENSION entities by add_dimensions() once the DXF is scaled to model millimetres.
        self.dims: list[tuple[tuple[float, float], tuple[float, float], str, str, bool]] = []

    def _linetype(self, el, kind: str) -> str | None:
        """The DXF linetype of a dashed annotation line (a section line is dash-dotted), None for a solid one."""
        dashes = el.get("stroke-dasharray") or ""
        classes = set((el.get("class") or "").split())
        for needed, value in self.dashes:
            if needed <= classes:
                dashes = value
        if own := re.search(r"stroke-dasharray:\s*([^;]+)", el.get("style") or ""):
            dashes = own.group(1)
        parts = [float(v) for v in re.findall(_NUMBER, dashes)]
        if not parts or sum(parts) <= 0:
            return None
        parts *= 1 + len(parts) % 2  # SVG repeats an odd list, so that dash and gap change places
        pattern = [sum(parts), *(-v if i % 2 else v for i, v in enumerate(parts))]
        if (name := self.linetypes.get(tuple(pattern))) is None:
            base = name = re.sub(r"\W", "_", kind or "ANNOTATION")
            number = 1
            while name in self.doc.linetypes:
                number += 1
                name = f"{base}_{number}"
            self.doc.linetypes.new(name, dxfattribs={"description": base.capitalize(), "pattern": pattern})
            self.linetypes[tuple(pattern)] = name
        return name

    # Each element knows its annotation type from its own class, or from the nearest group above it.
    @staticmethod
    def _kind(el, inherited: str) -> str:
        cls = el.get("class", "")
        m = re.search(r"PredefinedType-([A-Z]+)", cls)
        if m:
            return m.group(1)
        if "DIMENSION" in cls.split():
            return "DIMENSION"  # dimension texts carry only this class
        return inherited

    @staticmethod
    def _guid(el, inherited: str | None) -> str | None:
        m = re.search(r"GlobalId-([\w$]+)", el.get("class", ""))
        return m.group(1) if m else inherited

    def write(self, elements) -> int:
        self._walk_children(list(elements), np.eye(3), "", None)
        return self.count

    def _walk_children(self, children, m: np.ndarray, kind: str, guid: str | None, in_marker: bool = False) -> None:
        skip = set()
        for i, child in enumerate(children):
            if i in skip:
                continue
            # The figure is the first text after the line that is not a white halo copy (class fill-bg puts the
            # halo copies first); the halos themselves are skipped by _walk.
            j = i + 1
            while (
                j < len(children)
                and children[j].tag == f"{SVG}text"
                and children[j].get("filter") == "url(#fill-background)"
            ):
                j += 1
            nxt = children[j] if j < len(children) else None
            if (
                not in_marker
                and child.tag == f"{SVG}line"
                and self._kind(child, kind) == "DIMENSION"
                and nxt is not None
                and nxt.tag == f"{SVG}text"
                and "DIMENSION" in " ".join(t.get("class", "") for t in nxt.iter())
            ):
                # a dimension segment and its figure: one DIMENSION entity instead of line, ticks and text
                cm = m @ parse_transform(child.get("transform"))
                pts = [
                    (float(child.get(a, 0) or 0), float(child.get(b, 0) or 0)) for a, b in (("x1", "y1"), ("x2", "y2"))
                ]
                a, b = _apply(cm, pts)
                if math.dist(a, b) > 1e-6:
                    spans = nxt.findall(f"{SVG}tspan") or [nxt]
                    figure = " ".join(t for t in ("".join(sp.itertext()).strip() for sp in spans) if t)
                    arrow = "clear-space" in (child.get("class") or "").split()
                    self.dims.append((a, b, self.layer_for("DIMENSION", self._guid(child, guid)), figure, arrow))
                    skip.add(j)
                    continue
            self._walk(child, m, kind, guid, in_marker)

    def _walk(self, el, m: np.ndarray, kind: str, guid: str | None, in_marker: bool = False) -> None:
        tag = el.tag.replace(SVG, "") if isinstance(el.tag, str) else ""
        if "dimension-leader" in (el.get("class") or "").split():
            return  # fork: the DIMENSION entity places its own text
        if tag in ("defs", "style", "marker", "pattern", "clipPath", "mask", "image", "symbol", "title", "desc"):
            return
        if el.get("filter") == "url(#fill-background)":
            return  # the white halo copy behind a text
        m = m @ parse_transform(el.get("transform"))
        kind = self._kind(el, kind)
        guid = self._guid(el, guid)
        if not kind and tag in ("g", "text"):
            # A symbol copy (a door tag's circle) or a text carries its type only on its texts/lines inside.
            for inner in el.iter():
                inner_kind = self._kind(inner, "")
                if inner_kind:
                    kind, guid = inner_kind, self._guid(inner, guid)
                    break
        layer = self.layer_for(kind or "OTHER", guid)
        lt = None if in_marker or tag in ("g", "a", "use", "text") else self._linetype(el, kind)
        if tag == "g" or tag == "a":
            self._walk_children(list(el), m, kind, guid, in_marker)
        elif tag == "use":
            ref = self.ids.get((el.get(f"{XLINK}href") or el.get("href") or "").lstrip("#"))
            if ref is not None:
                t = np.eye(3)
                t[0, 2], t[1, 2] = float(el.get("x", 0) or 0), float(el.get("y", 0) or 0)
                for child in ref if ref.tag in (f"{SVG}symbol", f"{SVG}g") else [ref]:
                    self._walk(child, m @ t, kind, guid, in_marker)
        elif tag == "line":
            p = [(float(el.get(a, 0) or 0), float(el.get(b, 0) or 0)) for a, b in (("x1", "y1"), ("x2", "y2"))]
            self._polyline(_apply(m, p), False, layer, lt)
            if not in_marker:
                self._markers(kind, m, p, layer)
        elif tag == "path":
            if el.get("data-fill"):  # fork 7b-19: a legend swatch -> solid hatch under its outline
                rings = [_apply(m, pts) for pts, _closed in parse_path(el.get("d", ""))]
                if add_hatch(self.msp, rings, el.get("data-fill"), {"layer": layer}):
                    self.count += 1
            for pts, closed in parse_path(el.get("d", "")):
                self._polyline(_apply(m, pts), closed, layer, lt)
                if not in_marker and "marker-end: none" not in (el.get("style") or ""):
                    self._markers(kind, m, pts, layer)
        elif tag in ("polyline", "polygon"):
            v = [float(n) for n in re.findall(_NUMBER, el.get("points", ""))]
            pts = list(zip(v[0::2], v[1::2]))
            self._polyline(_apply(m, pts), tag == "polygon", layer, lt)
            if not in_marker and "marker-end: none" not in (el.get("style") or ""):
                self._markers(kind, m, pts, layer)
        elif tag == "rect":
            x, y = float(el.get("x", 0) or 0), float(el.get("y", 0) or 0)
            w, h = float(el.get("width", 0) or 0), float(el.get("height", 0) or 0)
            if w > 0 and h > 0:
                self._polyline(_apply(m, [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]), True, layer, lt)
        elif tag in ("circle", "ellipse"):
            cx, cy = float(el.get("cx", 0) or 0), float(el.get("cy", 0) or 0)
            r = float(el.get("r", el.get("rx", 0)) or 0)
            scale = math.sqrt(abs(np.linalg.det(m[:2, :2])))
            if r * scale > 1e-6:
                (c,) = _apply(m, [(cx, cy)])
                self.msp.add_circle(c, r * scale, dxfattribs={"layer": layer})
                self.count += 1
        elif tag == "text":
            self._text(el, m, kind, layer)

    def _polyline(self, pts: list[tuple[float, float]], closed: bool, layer: str, linetype: str | None = None) -> None:
        if len(pts) < 2:
            return
        attribs = {"layer": layer, "linetype": linetype} if linetype else {"layer": layer}
        if len(pts) == 2 and not closed:
            self.msp.add_line(pts[0], pts[1], dxfattribs=attribs)
        else:
            self.msp.add_lwpolyline(pts, close=closed, dxfattribs=attribs)
        self.count += 1

    def _markers(self, kind: str, m: np.ndarray, pts: list[tuple[float, float]], layer: str) -> None:
        """End marks (dimension ticks, arrows, grid circles) as Bonsai's CSS puts them: the marker drawn at the
        first/last point, turned along the line (orient=auto), scaled by the stroke width."""
        if len(pts) < 2:
            return
        for end, marker_id in self.markers.get(kind, {}).items():
            marker = self.ids.get(marker_id)
            if marker is None:
                continue
            if end == "start":
                at, towards = pts[0], pts[1]
                angle = math.degrees(math.atan2(towards[1] - at[1], towards[0] - at[0]))
            else:
                at, before = pts[-1], pts[-2]
                angle = math.degrees(math.atan2(at[1] - before[1], at[0] - before[0]))
            units = marker.get("markerUnits", "strokeWidth")
            scale = STROKE_WIDTH if units == "strokeWidth" else 1.0
            ref_x, ref_y = float(marker.get("refX", 0) or 0), float(marker.get("refY", 0) or 0)
            local = parse_transform(
                f"translate({at[0]} {at[1]}) rotate({angle}) scale({scale}) translate({-ref_x} {-ref_y})"
            )
            for child in marker:
                self._walk(child, m @ local, kind if kind else "OTHER", None, in_marker=True)

    def _text_lines(self, el) -> list[tuple[float, list[str], float]]:
        """The SVG text as lines: (dy in em, segments, cap height mm). A tspan with ``dy`` starts a line; tspans
        without it (rich text, links) continue the line before. Sorted top to bottom (plain text written with
        multiline_to_bottom=False comes reversed)."""
        lines: list[tuple[float, list[str], float]] = []
        default_height = self.heights.get("", DEFAULT_TEXT_HEIGHT)

        def height_of(span) -> float:
            if own := span.get("data-height-mm") or el.get("data-height-mm"):  # fork: it says so itself
                return float(own)
            classes = (span.get("class", "") + " " + el.get("class", "")).split()
            return next((self.heights[c] for c in classes if c in self.heights), None) or default_height

        def add(text: str | None) -> None:
            text = (text or "").strip()
            if text:
                if not lines:
                    lines.append((0.0, [], height_of(el)))
                lines[-1][1].append(text)

        def collect(node) -> None:
            # document order: a tspan with dy opens a line; everything else (nested tspans, links) continues it
            if node.tag == f"{SVG}tspan":
                dy = re.fullmatch(r"(" + _NUMBER + r")em", (node.get("dy") or "").strip())
                if dy:
                    lines.append((float(dy.group(1)), [], height_of(node)))
            add(node.text)
            for child in node:
                if child.tag in (f"{SVG}tspan", f"{SVG}a"):
                    collect(child)
                else:
                    add("".join(child.itertext()))
                add(child.tail)

        collect(el)
        lines.sort(key=lambda line: line[0])
        while lines and not any(lines[-1][1]):
            lines.pop()
        while lines and not any(lines[0][1]):
            lines.pop(0)
        return lines

    def _text(self, el, m: np.ndarray, kind: str, layer: str) -> None:
        """diana-bonsai-fork 2026-12-21 (batch 7a-2): one MTEXT per SVG text, all its lines in it, as Martin's
        Revit DXF has them (648 MTEXT, no TEXT): consultants edit a room tag as one text."""
        from ezdxf.enums import MTextEntityAlignment

        anchor = el.get("text-anchor", "start")
        baseline = el.get("dominant-baseline", "auto")
        style = el.get("style", "")
        m_anchor = re.search(r"text-anchor\s*:\s*(\w+)", style)
        m_base = re.search(r"dominant-baseline\s*:\s*([\w-]+)", style)
        anchor = m_anchor.group(1) if m_anchor else anchor
        baseline = m_base.group(1) if m_base else baseline
        h_part = {"start": "LEFT", "middle": "CENTER", "end": "RIGHT"}.get(anchor, "LEFT")
        v_part = {
            "middle": "MIDDLE",
            "central": "MIDDLE",
            "hanging": "TOP",
            "text-before-edge": "TOP",
            "text-after-edge": "BOTTOM",
            "ideographic": "BOTTOM",
        }.get(baseline, "BASELINE")
        lines = self._text_lines(el)
        if not lines:
            return
        base_x, base_y = float(el.get("x", 0) or 0), float(el.get("y", 0) or 0)
        # Rotation of the text on paper (SVG y down -> DXF y up: angles change sign).
        ux = m @ (1.0, 0.0, 0.0)
        rotation = -math.degrees(math.atan2(ux[1], ux[0]))
        scale = math.hypot(ux[0], ux[1]) or 1.0
        height = lines[0][2]
        font = height / self.capital
        first_y = base_y + lines[0][0] * font
        last_y = base_y + lines[-1][0] * font
        if v_part == "BASELINE":  # top of the first line's capitals; MTEXT has no baseline attachment
            v_part, anchor_y = "TOP", first_y - height
        elif v_part == "TOP":
            anchor_y = first_y
        elif v_part == "BOTTOM":
            anchor_y = last_y
        else:
            anchor_y = (first_y + last_y) / 2
        (p,) = _apply(m, [(base_x, anchor_y)])
        content = []
        for _, segments, line_height in lines:
            line = mtext_escape(" ".join(seg for seg in segments if seg))
            if line and abs(line_height - height) > 1e-6:
                line = f"{{\\H{line_height / height:.4g}x;{line}}}"
            content.append(line)
        steps = [b[0] - a[0] for a, b in zip(lines, lines[1:]) if b[0] > a[0]]
        step_em = sum(steps) / len(steps) if steps else 1.0
        text = self.msp.add_mtext("\\P".join(content), dxfattribs={"layer": layer, "style": self.style})
        text.dxf.char_height = height * scale
        text.dxf.insert = p
        text.dxf.rotation = rotation
        text.dxf.attachment_point = getattr(MTextEntityAlignment, f"{v_part}_{h_part}")
        # AutoCAD's line spacing is 5/3 x the text height at factor 1; ours is the SVG's line step.
        text.dxf.line_spacing_factor = max(0.25, min(4.0, step_em * font / height / (5.0 / 3.0)))
        self.count += 1


def add_hatch(msp, rings: list[list[tuple[float, float]]], colour: str, dxfattribs: dict) -> bool:
    """A solid HATCH in the colour (#rrggbb) over closed rings (fork 7b-19: Färgschema room fills)."""
    rings = [r for r in rings if len(r) >= 3]
    if not rings:
        return False
    try:
        c = colour.lstrip("#")
        rgb = (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
    except (ValueError, IndexError):
        return False
    hatch = msp.add_hatch(dxfattribs=dxfattribs)
    hatch.set_solid_fill(rgb=rgb)
    for ring in rings:
        hatch.paths.add_polyline_path(ring, is_closed=True)
    return True


def mtext_escape(text: str) -> str:
    """Plain text for MTEXT content: backslash and braces are control characters there."""
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


TEXT_STYLE = "A-SIDAN"


def text_style(doc, root=None) -> str:
    """The office text style, made once per DXF with the drawing's font; MTEXT and the dimension style use it."""
    if TEXT_STYLE not in doc.styles:
        old = root is not None and capital_of(root) == drawing_font.OLD_CAPITAL
        doc.styles.new(TEXT_STYLE, dxfattribs={"font": drawing_font.DRAWING_FONT if old else drawing_font.CAD})
    return TEXT_STYLE


# --- layers -----------------------------------------------------------------------------------------------


def make_layer_for(doc, ensure_layer: Callable[[str, int, str], None]) -> Callable[[str, str | None], str]:
    """Layer name per (annotation type, GlobalId of the annotation): IfcAnnotation-<TYPE>."""
    cache: dict[str, str] = {}

    def layer_for(kind: str, guid: str | None) -> str:
        if kind not in cache:
            name = f"IfcAnnotation-{kind}"
            ensure_layer(name, 7, "")
            cache[kind] = name
        return cache[kind]

    return layer_for


def add_annotations_to_dxf(doc, msp, root, drawing_group, ensure_layer: Callable[[str, int, str], None]) -> int:
    """Everything of the drawing SVG except its defs and the linework group, into the DXF. Returns the number
    of DXF entities written."""
    elements = [
        el
        for el in root
        if isinstance(el.tag, str) and el is not drawing_group and el.tag not in (f"{SVG}defs", f"{SVG}style")
    ]
    if not elements:
        return 0
    writer = AnnotationWriter(doc, msp, root, make_layer_for(doc, ensure_layer))
    count = writer.write(elements)
    doc.cad2_pending_dimensions = writer.dims  # written by add_dimensions() after scaling to model mm
    doc.cad2_dimension_height = writer.heights.get("DIMENSION") or writer.heights.get("", DEFAULT_TEXT_HEIGHT)
    return count


DIMSTYLE = "A-SIDAN"


_NUMBER_RUN = re.compile(r"\d+(?:[.,]\d+)?")


def dimension_text(figure: str, measured: float) -> str:
    """The DIMENSION text for the figure the SVG shows. "<>" is the DXF's own (editable) measurement: used for a
    plain number, and inside a prefix/suffix ("ca 975 MIN" -> "ca <> MIN") when that number is the measurement.
    Anything else (a description shown instead of the measurement, "EQ") is written as it is, so the DXF says
    what the PDF says."""
    if figure.isdigit() and abs(int(figure) - measured) < 0.6 and int(figure) != math.floor(measured + 0.5):
        return figure  # half a millimetre: CAD would round it the other way
    if not figure or re.fullmatch(r"[\d.,\s]+", figure):
        return "<>"
    runs = list(_NUMBER_RUN.finditer(figure))
    if len(runs) == 1:
        value = float(runs[0].group().replace(",", "."))
        tolerance = max(1.0, 0.1 * measured)  # the SVG figure is rounded to the drawing's precision
        if any(abs(value * factor - measured) <= tolerance for factor in (1, 10, 1000)):  # mm, cm, m
            return figure[: runs[0].start()] + "<>" + figure[runs[0].end() :]
    return figure


def add_dimensions(doc, msp, scale: float, to_model=None) -> int:
    """diana-bonsai-fork 2026-12-11: the drawing's dimension segments as DIMENSION entities in model millimetres,
    as Martin's Revit DXF has them (editable in CAD), with an office dimension style: oblique 1 mm ticks, text at
    the drawing's dimension text height (its CSS) above the line, DIMSCALE = drawing scale."""
    dims = getattr(doc, "cad2_pending_dimensions", None) or []
    if not dims:
        return 0
    if DIMSTYLE not in doc.dimstyles:
        from bonsai.bim.module.drawing import dimension_style

        style = doc.dimstyles.new(DIMSTYLE)
        for key, value in {
            "dimtxt": getattr(doc, "cad2_dimension_height", DEFAULT_TEXT_HEIGHT),
            "dimasz": 1.0,
            "dimblk": "OBLIQUE",
            "dimexo": 0.0,
            "dimexe": 1.5,
            "dimdle": 1.0,
            "dimgap": 0.6,
            "dimtad": 1,
            "dimtih": 0,
            "dimtoh": 0,
            "dimdec": 0,
            "dimlunit": 2,
            "dimzin": 8,
            "dimscale": scale,
            "dimtxsty": text_style(doc),
            **dimension_style.DXF[dimension_style.now()],
        }.items():
            style.dxf.set(key, value)
    n = 0
    for a, b, layer, figure, arrow in dims:
        if to_model is not None:
            p1 = tuple(to_model.transform((a[0], a[1], 0.0)))[:2]
            p2 = tuple(to_model.transform((b[0], b[1], 0.0)))[:2]
        else:
            p1 = (a[0] * scale, a[1] * scale)
            p2 = (b[0] * scale, b[1] * scale)
        try:
            dim = msp.add_aligned_dim(
                p1=p1,
                p2=p2,
                distance=0.0,
                text=dimension_text(figure, math.dist(p1, p2)),
                dimstyle=DIMSTYLE,
                override={"dimblk": "OPEN90", "dimasz": 1.4, "dimdle": 0.0} if arrow else None,
                dxfattribs={"layer": layer},
            )
            dim.render()
            n += 1
        except Exception as error:  # one bad dimension must not stop the export
            print(f"DXF dimension skipped ({error})")
    return n


# CAD2 linework arcs (drawing_export._simplify_outlines, Martin 2026-12-10: "export to circles when
# possible"): paths of "M x0,y0 A r,r 0 large,sweep x1,y1" pieces and <circle> elements, in paper mm.
_ARC_PIECE = re.compile(
    r"M\s*(-?[\d.]+)[ ,](-?[\d.]+)\s*A\s*(-?[\d.]+)[ ,](-?[\d.]+)\s+(-?[\d.]+)\s+([01])[ ,]?([01])\s+(-?[\d.]+)[ ,](-?[\d.]+)"
)


def svg_arc_center(
    x0: float, y0: float, r: float, large: int, sweep: int, x1: float, y1: float
) -> tuple[float, float, float]:
    """Centre and radius of an SVG circular arc (no rotation) from its end points, as the SVG spec
    computes it; r grows to half the chord if it is too small to reach (SVG does the same)."""
    hx, hy = (x0 - x1) / 2, (y0 - y1) / 2
    d2 = hx * hx + hy * hy
    if d2 == 0:
        return x0, y0, r
    r = max(r, math.sqrt(d2))
    k = math.sqrt(max(r * r - d2, 0.0) / d2)
    if large == sweep:
        k = -k
    cx = k * hy + (x0 + x1) / 2
    cy = -k * hx + (y0 + y1) / 2
    return cx, cy, r


def add_svg_arcs(msp, d: str, dxfattribs: dict) -> int:
    """Add the arcs of one CAD2 arc path as DXF ARC entities (y negated, as all of the DXF). Returns
    how many were added (0: the path is not an arc path)."""
    n = 0
    for m in _ARC_PIECE.finditer(d):
        x0, y0, r, _ry, _rot, large, sweep, x1, y1 = (float(v) for v in m.groups())
        cx, cy, r = svg_arc_center(x0, y0, r, int(large), int(sweep), x1, y1)
        a0 = math.degrees(math.atan2(-(y0 - cy), x0 - cx))
        a1 = math.degrees(math.atan2(-(y1 - cy), x1 - cx))
        # SVG sweep 1 turns the positive way in SVG's y-down space, which is clockwise once y is
        # negated; a DXF ARC always runs counter-clockwise from its start to its end angle.
        start, end = (a1, a0) if int(sweep) else (a0, a1)
        msp.add_arc((cx, -cy), r, start, end, dxfattribs=dxfattribs)
        n += 1
    return n


_POLY_TOKEN = re.compile(
    rf"([MLA])\s*({_NUMBER})\s*,?\s*({_NUMBER})(?:\s*,?\s*0\s+([01])\s*,?\s*([01])\s*,?\s*({_NUMBER})\s*,?\s*({_NUMBER}))?"
    r"|(Z)"
)


def add_svg_polyline(msp, d: str, dxfattribs: dict) -> bool:
    """Add one CAD2 silhouette profile path ("M x,y L x,y A r,r 0 large,sweep x,y ... [Z]") as one DXF
    LWPOLYLINE, its arcs as bulges (y negated, as all of the DXF). Martin 2026-12-10: one line per profile."""
    points: list[list[float]] = []  # x, y, bulge of the piece that starts at this point
    closed = False
    for m in _POLY_TOKEN.finditer(d):
        if m.group(8):
            closed = True
            continue
        cmd = m.group(1)
        if cmd in "ML":
            x, y = float(m.group(2)), float(m.group(3))
            if cmd == "M" and points:
                return False  # one profile per path
            points.append([x, -y, 0.0])
        else:  # A r,r 0 large,sweep x,y
            if not points or m.group(4) is None:
                return False
            r = float(m.group(2))
            large, sweep = int(m.group(4)), int(m.group(5))
            x1, y1 = float(m.group(6)), float(m.group(7))
            x0, y0 = points[-1][0], -points[-1][1]
            chord = math.hypot(x1 - x0, y1 - y0)
            angle = 2 * math.asin(min(1.0, chord / (2 * r))) if r > 0 else 0.0
            if large:
                angle = 2 * math.pi - angle
            # SVG sweep 1 turns the positive way in y-down space = clockwise once y is negated, and a
            # DXF bulge is positive counter-clockwise.
            points[-1][2] = math.tan(angle / 4) * (-1 if sweep else 1)
            points.append([x1, -y1, 0.0])
    if (
        closed
        and len(points) > 1
        and math.isclose(points[0][0], points[-1][0], abs_tol=1e-6)
        and math.isclose(points[0][1], points[-1][1], abs_tol=1e-6)
    ):
        points.pop()  # repeats the first point; the closed flag draws the last piece (its bulge stays put)
    if len(points) < 2:
        return False
    msp.add_lwpolyline([tuple(p) for p in points], format="xyb", close=closed, dxfattribs=dxfattribs)
    return True


def add_svg_circle(msp, circle, dxfattribs: dict) -> bool:
    """Add one CAD2 <circle> as a DXF CIRCLE (y negated)."""
    try:
        cx, cy, r = (float(circle.get(k)) for k in ("cx", "cy", "r"))
    except (TypeError, ValueError):
        return False
    msp.add_circle((cx, -cy), r, dxfattribs=dxfattribs)
    return True
