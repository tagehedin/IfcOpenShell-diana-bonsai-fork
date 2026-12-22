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
"""Underlays in CAD2 plans: every shown underlay of the plan's storey (or whose height lies within the plan camera's
depth) is drawn under the linework as thin grey lines, on the DXF layer UNDERLAG (grey, ACI 8)."""

from __future__ import annotations

import numpy as np
from lxml import etree

SVG_NS = "http://www.w3.org/2000/svg"


def write(drawing_operator, group, to_paper, width_mm: float, height_mm: float) -> int:
    from bonsai.bim.module.underlag.operator import underlays

    camera = drawing_operator.camera
    m = np.array(camera.matrix_world)
    if m[2, 2] < 0.99:  # plans only
        return 0
    top, bottom = float(m[2, 3]), float(m[2, 3]) - float(camera.data.clip_end)
    import ifcopenshell.util.element

    level = ifcopenshell.util.element.get_pset(drawing_operator.camera_element, "EPset_Drawing", "AssociatedLevel")
    n = 0
    for obj in underlays():
        # hide_viewport is the user's eye in the panel; hide_get() is not used: activating a drawing hides everything
        # outside the drawing, the underlay too
        if obj.hide_viewport or obj.data is None or not len(obj.data.edges):
            continue
        z = float(obj.get("underlay_z", obj.matrix_world.translation.z))
        same_storey = level and obj.get("underlay_storey") == level
        if not same_storey and not (bottom - 0.01 <= z <= top + 0.01):
            continue
        k = len(obj.data.vertices)
        co = np.empty(k * 3)
        obj.data.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        mw = np.array(obj.matrix_world)
        co = co @ mw[:3, :3].T + mw[:3, 3]
        e = np.empty(len(obj.data.edges) * 2, dtype=np.int32)
        obj.data.edges.foreach_get("vertices", e)
        e = e.reshape(-1, 2)
        p = to_paper(co)
        a, b = p[e[:, 0]], p[e[:, 1]]
        lo, hi = np.minimum(a, b), np.maximum(a, b)
        keep = (hi[:, 0] >= 0) & (lo[:, 0] <= width_mm) & (hi[:, 1] >= 0) & (lo[:, 1] <= height_mm)
        if not keep.any():
            continue
        a, b = a[keep], b[keep]
        g = etree.Element(f"{{{SVG_NS}}}g")
        g.set("class", "underlay")
        g.set("data-layer", "UNDERLAG")
        g.set("data-layer-aci", "8")
        path = etree.SubElement(g, f"{{{SVG_NS}}}path")
        path.set("d", " ".join(f"M{x0:.2f},{y0:.2f} L{x1:.2f},{y1:.2f}" for (x0, y0), (x1, y1) in zip(a, b)))
        path.set("style", "fill: none; stroke: #808080; stroke-width: 0.13")
        group.insert(0, g)
        n += int(keep.sum())
    return n
