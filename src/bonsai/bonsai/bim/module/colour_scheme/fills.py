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
"""Room fills and legend for the CAD2 linework SVG (called from cad2/drawing_export.write_linework_svg).

Fills: each room the drawing sees is cut at the drawing's cut plane (Bonsai's bisect_mesh, as Bonsai's own space
fills in the OpenCascade mode do), polygonised, and written as a closed path with its colour, in a layer group
placed first so all lines draw over it. The DXF export turns such paths into solid HATCH (data-fill).
Legend: a group beside the linework (so the DXF writes it with the annotations): swatch, value, drawn area.
"""

from __future__ import annotations

import numpy as np
from lxml import etree

import bonsai.tool as tool
from bonsai.bim.module.colour_scheme import core

SVG_NS = "http://www.w3.org/2000/svg"
FILL_LAYER = "A-FÄRG"
LEGEND_TEXT_MM = 2.5
ROW_MM = 6.0


def _polygons(obj, camera, to_paper):
    verts, edges = tool.Drawing.bisect_mesh(obj, camera)
    if not len(edges):
        return []
    pts = to_paper(np.array([tuple(v) for v in verts], dtype=float))
    return areas_from_segments([(pts[a], pts[b]) for a, b in edges if a != b])


def areas_from_segments(segments) -> list:
    """fork review 12-22: the closed areas the segments enclose, holes kept as holes. polygonize alone returns an
    inner loop (a shaft, a courtyard) as one more polygon, which was then filled and counted in the area too;
    build_area pairs each inner loop with its outer one."""
    import shapely

    if not segments:
        return []
    # build_area on the linework itself: fed polygonize's polygons, it took a hole's ring twice (100 - 4 - 4)
    area = shapely.build_area(shapely.MultiLineString([[tuple(a), tuple(b)] for a, b in segments]))
    parts = getattr(area, "geoms", [area])
    return [p for p in parts if p.geom_type == "Polygon" and p.area > 1e-6]


def _d(polygon) -> str:
    def ring(coords):
        return "M" + " L".join(f"{x:.3f},{y:.3f}" for x, y in list(coords)[:-1]) + " Z"

    return " ".join([ring(polygon.exterior.coords)] + [ring(i.coords) for i in polygon.interiors])


def write(operator, root, group, to_paper, svg_scale: float, width_mm: float, height_mm: float) -> int:
    drawing = operator.camera_element
    scheme = core.scheme_of(drawing)
    if not scheme:
        return 0
    key, colours = scheme["property"], scheme["colours"]
    camera = operator.camera
    fill_group = etree.Element(f"{{{SVG_NS}}}g")
    fill_group.set("class", "IfcSpace fill colour-scheme")
    fill_group.set("data-layer", FILL_LAYER)
    areas: dict[str, float] = {}
    n = 0
    for space in tool.Drawing.get_drawing_spaces(drawing):
        if not space.is_a("IfcSpace"):
            continue
        value = core.value_of(space, key)
        colour = colours.get(value)
        if not colour:
            continue
        obj = tool.Ifc.get_object(space)
        if not obj or not tool.Drawing.is_intersecting_camera(obj, camera):
            continue
        for polygon in _polygons(obj, camera, to_paper):
            path = etree.SubElement(fill_group, f"{{{SVG_NS}}}path")
            path.set("d", _d(polygon))
            # fork review 12-22: evenodd, so a hole stays empty whichever way its ring runs
            path.set("style", f"fill: {colour}; fill-opacity: 1; fill-rule: evenodd; stroke: none")
            path.set("data-fill", colour)
            areas[value] = areas.get(value, 0.0) + polygon.area / (svg_scale * svg_scale)
            n += 1
    if n:
        group.insert(0, fill_group)
    if scheme.get("legend", True) and areas:
        _legend(root, key, colours, areas, height_mm)
    return n


def _fmt_area(m2: float) -> str:
    return f"{m2:.1f}".replace(".", ",") + " m²"


def _legend(root, key: str, colours: dict, areas: dict, height_mm: float) -> None:
    from bonsai.bim.module.cad2 import dxf_annotations

    values = [v for v in colours if v in areas]
    g = etree.SubElement(root, f"{{{SVG_NS}}}g")
    g.set("class", "annotation colour-legend")
    x0 = 5.0
    y0 = height_mm - 5.0 - ROW_MM * (len(values) + 1)
    title = etree.SubElement(g, f"{{{SVG_NS}}}text")
    title.set("x", f"{x0:.2f}")
    title.set("y", f"{y0 + LEGEND_TEXT_MM:.2f}")
    title.set("style", f"font-size: {LEGEND_TEXT_MM * 1.2:.2f}px; font-family: '{dxf_annotations.TEXT_FONT[:-4]}'")
    title.text = key.split(".")[-1]
    for i, value in enumerate(values):
        y = y0 + ROW_MM * (i + 1)
        rect = etree.SubElement(g, f"{{{SVG_NS}}}path")
        rect.set("d", f"M{x0:.2f},{y:.2f} L{x0 + 8:.2f},{y:.2f} L{x0 + 8:.2f},{y + 4:.2f} L{x0:.2f},{y + 4:.2f} Z")
        rect.set("style", f"fill: {colours[value]}; stroke: #000; stroke-width: 0.18")
        rect.set("data-fill", colours[value])
        text = etree.SubElement(g, f"{{{SVG_NS}}}text")
        text.set("x", f"{x0 + 10:.2f}")
        text.set("y", f"{y + 3.2:.2f}")
        text.set("style", f"font-size: {LEGEND_TEXT_MM:.2f}px; font-family: '{dxf_annotations.TEXT_FONT[:-4]}'")
        text.text = f"{value}   {_fmt_area(areas[value])}"
