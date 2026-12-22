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
"""Area plan fills for the CAD2 linework SVG (called from cad2/drawing_export.write_linework_svg, like the colour
scheme): the storey's stored area polygons (operator.ComputeAreas), filled per type under the lines, each labelled
with its type and area, and a legend with the sums."""

from __future__ import annotations

import ifcopenshell.util.element
import numpy as np
from lxml import etree

import bonsai.tool as tool
from bonsai.bim.module.areor import logic, operator

SVG_NS = "http://www.w3.org/2000/svg"
LAYER = "A-AREA"
TEXT_MM = 2.5


def _font():
    from bonsai.bim.module.cad2 import dxf_annotations

    return dxf_annotations.TEXT_FONT[:-4]


def _text(parent, x, y, s, size=TEXT_MM):
    t = etree.SubElement(parent, f"{{{SVG_NS}}}text")
    t.set("x", f"{x:.2f}")
    t.set("y", f"{y:.2f}")
    t.set("style", f"font-size: {size:.2f}px; font-family: '{_font()}'; text-anchor: middle")
    t.text = s
    return t


def write(drawing_operator, root, group, to_paper, svg_scale: float, width_mm: float, height_mm: float) -> int:
    drawing = drawing_operator.camera_element
    kind = ifcopenshell.util.element.get_pset(drawing, operator.PLAN_PSET, "Typ")
    if not kind:
        return 0
    ifc_file = tool.Ifc.get()
    if kind == "BYA":
        building = (ifc_file.by_type("IfcBuilding") or [None])[0]
        data = operator.stored(building) if building is not None else {}
        kinds = ["BYA"]
    else:
        level = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "AssociatedLevel")
        storey = next((s for s in ifc_file.by_type("IfcBuildingStorey") if s.GlobalId == level), None)
        data = operator.stored(storey) if storey is not None else {}
        kinds = ["BOA", "BIA"] if kind == "BOA_BIA" else [kind]
    off = operator._offsets()
    z = float(np.array(drawing_operator.camera.matrix_world)[2, 3])
    fill_group = etree.Element(f"{{{SVG_NS}}}g")
    fill_group.set("class", "areor fill")
    fill_group.set("data-layer", LAYER)
    label_group = etree.SubElement(root, f"{{{SVG_NS}}}g")
    label_group.set("class", "annotation areor-labels")
    sums = {}
    n = 0
    for k in kinds:
        colour = logic.COLOURS.get(k, "#dddddd")
        for poly in operator.to_blender(logic.from_json(data.get(k)), off):
            rings = [poly.exterior] + list(poly.interiors)
            d = []
            for ring in rings:
                pts = np.array([(x, y, z) for x, y in list(ring.coords)[:-1]])
                paper = to_paper(pts)
                d.append("M" + " L".join(f"{x:.3f},{y:.3f}" for x, y in paper) + " Z")
            path = etree.SubElement(fill_group, f"{{{SVG_NS}}}path")
            path.set("d", " ".join(d))
            path.set("style", f"fill: {colour}; fill-opacity: 1; stroke: #000; stroke-width: 0.35; fill-rule: evenodd")
            path.set("data-fill", colour)
            sums[k] = sums.get(k, 0.0) + poly.area
            if poly.area >= 2.0:
                p = poly.representative_point()
                px, py = to_paper(np.array([(p.x, p.y, z)]))[0]
                _text(label_group, px, py - 0.5, k, TEXT_MM * 1.4)
                _text(label_group, px, py + TEXT_MM * 1.2, logic.fmt(poly.area))
            n += 1
    if n:
        group.insert(0, fill_group)
        y = height_mm - 5.0 - 6.0 * len(sums)
        for i, (k, m2) in enumerate(sums.items()):
            yy = y + 6.0 * i
            rect = etree.SubElement(label_group, f"{{{SVG_NS}}}path")
            rect.set("d", f"M5,{yy:.2f} L13,{yy:.2f} L13,{yy + 4:.2f} L5,{yy + 4:.2f} Z")
            rect.set("style", f"fill: {logic.COLOURS.get(k, '#ddd')}; stroke: #000; stroke-width: 0.18")
            rect.set("data-fill", logic.COLOURS.get(k, "#ddd"))
            t = _text(label_group, 15, yy + 3.2, f"{k}   {logic.fmt(m2)}")
            t.set("style", t.get("style").replace("text-anchor: middle", "text-anchor: start"))
    return n
