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
"""Teckenförklaring: automatic type legends as SVG references for sheets (fork, batch 7c, 2026-12-22). No bpy.

Two legends, each one SVG in millimetres on paper:
- väggtyper: one row per wall type in use: its layers as a strip at 1:20 (thickness to scale, one shade per
  material), littera/name, total thickness, the layers in mm, and how many walls use it;
- dörrar och fönster: one row per door/window type in use: its plan symbol at 1:50 (the type's Plan
  representation; without one, the outline of its body seen from above), name, width x height in mm and count.
Elements with status Rivs are not counted and types used only by them are left out.
"""

from __future__ import annotations

import textwrap
import xml.etree.ElementTree as ET
from collections import Counter

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.unit
import numpy as np

KINDS = {
    "WALLS": ("Väggtyper", "teckenforklaring_vaggtyper.svg"),
    "OPENINGS": ("Dörrar och fönster", "teckenforklaring_dorrar_fonster.svg"),
}
STRIP_SCALE = 20.0
SYMBOL_SCALE = 50.0
TEXT = 2.5
COLUMN_W = 150.0
COLUMN_H = 260.0  # a column longer than this wraps into the next one
SHADES = ("#d9d9d9", "#ffffff", "#a6a6a6", "#f2f2f2", "#808080", "#bfbfbf")


def _in_use(ifc_file, classes) -> dict:
    """type -> live occurrences (Rivs left out)."""
    from bonsai.bim.module.status import status

    cache: dict = {}
    out = {}
    for cls in classes:
        try:
            types = ifc_file.by_type(cls)
        except RuntimeError:  # no such class in this file's schema: styles before IFC4, types after
            continue
        for t in types:
            occ = [o for o in ifcopenshell.util.element.get_types(t) if status.effective_status(o, cache) != "DEMOLISH"]
            if occ:
                out[t] = occ
    return out


def _sort_key(t):
    return (t.Name or "").lower()


def wall_rows(ifc_file) -> list[dict]:
    scale_mm = ifcopenshell.util.unit.calculate_unit_scale(ifc_file) * 1000.0
    rows = []
    for t, occ in sorted(_in_use(ifc_file, ("IfcWallType",)).items(), key=lambda kv: _sort_key(kv[0])):
        layers = []
        material = ifcopenshell.util.element.get_material(t, should_skip_usage=True)
        if material is not None and material.is_a("IfcMaterialLayerSet"):
            for layer in material.MaterialLayers:
                name = layer.Material.Name if layer.Material else (layer.Name or "-")
                layers.append((name, float(layer.LayerThickness) * scale_mm))
        rows.append({"name": t.Name or "-", "layers": layers, "count": len(occ)})
    return rows


def _settings():
    s = ifcopenshell.geom.settings()
    s.set("dimensionality", ifcopenshell.ifcopenshell_wrapper.CURVES_SURFACES_AND_SOLIDS)
    return s


def symbol_lines(ifc_file, element_type) -> list:
    """Plan symbol of a type as 2D segments in metres, origin at the type's origin."""
    reps = [m.MappedRepresentation for m in (element_type.RepresentationMaps or [])]
    plan = [r for r in reps if r.ContextOfItems.ContextType == "Plan"]
    try:
        if plan:
            geom = ifcopenshell.geom.create_shape(_settings(), plan[0])
            v = np.array(geom.verts).reshape(-1, 3)
            e = np.array(geom.edges).reshape(-1, 2)
            if len(e):
                return [(tuple(v[a, :2]), tuple(v[b, :2])) for a, b in e]
        body = [r for r in reps if r.RepresentationIdentifier == "Body" and r.ContextOfItems.ContextType == "Model"]
        if body:
            import shapely

            geom = ifcopenshell.geom.create_shape(_settings(), body[0])
            v = np.array(geom.verts).reshape(-1, 3)
            f = np.array(geom.faces).reshape(-1, 3)
            polys = [shapely.Polygon(v[tri, :2]) for tri in f]
            polys = [p for p in polys if p.is_valid and p.area > 1e-8]
            if polys:
                outline = shapely.union_all(polys).simplify(0.001)
                lines = []
                for poly in getattr(outline, "geoms", [outline]):
                    for ring in [poly.exterior, *poly.interiors]:
                        c = list(ring.coords)
                        lines += [(c[i][:2], c[i + 1][:2]) for i in range(len(c) - 1)]
                return lines
    except Exception:
        pass
    return []


def opening_rows(ifc_file) -> list[dict]:
    scale_mm = ifcopenshell.util.unit.calculate_unit_scale(ifc_file) * 1000.0
    rows = []
    classes = ("IfcDoorType", "IfcWindowType", "IfcDoorStyle", "IfcWindowStyle")
    for t, occ in sorted(_in_use(ifc_file, classes).items(), key=lambda kv: _sort_key(kv[0])):
        sizes = Counter(
            (round(float(o.OverallWidth) * scale_mm), round(float(o.OverallHeight) * scale_mm))
            for o in occ
            if getattr(o, "OverallWidth", None) and getattr(o, "OverallHeight", None)
        )
        size = " / ".join(f"{w}×{h}" for (w, h), _n in sizes.most_common(3))
        rows.append({"name": t.Name or "-", "size": size, "count": len(occ), "lines": symbol_lines(ifc_file, t)})
    return rows


def _text(parent, x, y, text, size=TEXT, weight=None):
    from bonsai.bim.module.drawing import drawing_font

    el = ET.SubElement(
        parent, "text", x=f"{x:.2f}", y=f"{y:.2f}", style=f"font-size:{size}px;font-family:{drawing_font.CSS}"
    )
    if weight:
        el.set("font-weight", weight)
    el.text = text
    return el


def _lines(text: str, size: float) -> list[str]:
    """Wrap to the text column (sans-serif is about 0.55 x size wide per character)."""
    chars = max(20, int((COLUMN_W - 38.0) / (0.55 * size)))
    return textwrap.wrap(text, chars) or [""]


def svg(kind: str, rows: list[dict]) -> str:
    title, _file = KINDS[kind]
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg")
    legend = ET.SubElement(root, "g", {"class": "annotation type-legend"})
    _text(legend, 0, 6.0, f"Teckenförklaring – {title}", 3.5, "bold")
    columns = [ET.SubElement(legend, "g")]
    g = columns[0]
    y = 10.0
    tallest = y

    def next_column_if_full(y, needed):
        nonlocal g, tallest
        if y + needed > COLUMN_H and y > 10.0:
            tallest = max(tallest, y)
            g = ET.SubElement(legend, "g", transform=f"translate({COLUMN_W * len(columns):.1f},0)")
            columns.append(g)
            return 10.0
        return y

    if kind == "WALLS":
        for row in rows:
            total = sum(t for _n, t in row["layers"])
            h = max(total / STRIP_SCALE, 2.0)
            names = _lines(row["name"], TEXT)
            layers = _lines(", ".join(f"{t:.0f} {n}" for n, t in row["layers"]), 2.0) if row["layers"] else []
            text_h = 3.0 * len(names) + 3.0 + 2.5 * len(layers) + 1.0
            y = next_column_if_full(y, max(h, text_h) + 5.0)
            top = y + 2.0
            ly = top
            for i, (name, t) in enumerate(row["layers"]):
                th = t / STRIP_SCALE
                ET.SubElement(
                    g,
                    "rect",
                    x="0",
                    y=f"{ly:.3f}",
                    width="30",
                    height=f"{th:.3f}",
                    style=f"fill:{SHADES[i % len(SHADES)]};stroke:#000;stroke-width:0.13",
                )
                ly += th
            if not row["layers"]:
                ET.SubElement(
                    g,
                    "rect",
                    x="0",
                    y=f"{top:.3f}",
                    width="30",
                    height="2",
                    style="fill:none;stroke:#000;stroke-width:0.13;stroke-dasharray:1,1",
                )
            ty = top + 2.5
            for line in names:
                _text(g, 34, ty, line, TEXT, "bold")
                ty += 3.0
            _text(g, 34, ty, (f"t = {total:.0f} mm   " if total else "") + f"{row['count']} st")
            ty += 3.0
            for line in layers:
                _text(g, 34, ty, line, 2.0)
                ty += 2.5
            y = max(top + h, ty) + 3.0
    else:
        for row in rows:
            lines = row["lines"]
            y = next_column_if_full(y, 30.0)
            top = y + 2.0
            box_h = 8.0
            if lines:
                pts = np.array([p for seg in lines for p in seg], dtype=float) * 1000.0 / SYMBOL_SCALE
                lo, hi = pts.min(axis=0), pts.max(axis=0)
                box_h = max(hi[1] - lo[1], 6.0)
                k = min(1.0, 30.0 / max(hi[0] - lo[0], 1e-6), 25.0 / max(hi[1] - lo[1], 1e-6))
                d = []
                for a, b in lines:
                    ax, ay = (np.array(a) * 1000.0 / SYMBOL_SCALE - lo) * k
                    bx, by = (np.array(b) * 1000.0 / SYMBOL_SCALE - lo) * k
                    # SVG y down, plan y up
                    d.append(f"M{ax:.2f},{top + box_h * k - ay:.2f}L{bx:.2f},{top + box_h * k - by:.2f}")
                ET.SubElement(g, "path", d="".join(d), style="fill:none;stroke:#000;stroke-width:0.18")
                box_h *= k
            ty = top + 2.5
            for line in _lines(row["name"], TEXT):
                _text(g, 34, ty, line, TEXT, "bold")
                ty += 3.0
            _text(g, 34, ty, (f"B×H {row['size']} mm   " if row["size"] else "") + f"{row['count']} st")
            y = max(top + box_h, ty + 1.0) + 3.0
    tallest = max(tallest, y)
    width = COLUMN_W * len(columns)
    root.set("width", f"{width:.1f}mm")
    root.set("height", f"{tallest:.1f}mm")
    root.set("viewBox", f"0 0 {width:.1f} {tallest:.1f}")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")


def build(ifc_file, kind: str) -> tuple[str, int]:
    rows = wall_rows(ifc_file) if kind == "WALLS" else opening_rows(ifc_file)
    return svg(kind, rows), len(rows)
