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
"""Stair symbols in CAD2 plans (fork, 2026-12-22; audit gap 31): a stair flight that the plan's cut plane crosses gets
a break line across it at the cut and a walking line from its foot up to the break line, with a dot where it starts
and an arrow at the break (the walking direction, upwards). The flight's run comes from its treads: the faces that look
up, grouped by height; their centres in plan, ordered by height, give the axis and the direction. A flight with fewer
than two treads (a ramp-like solid) uses its longest plan extent and the slope of its top."""

from __future__ import annotations

import numpy as np
from lxml import etree

SVG_NS = "http://www.w3.org/2000/svg"
LAYER = "A-TRAPPA-SYMBOL"  # SVG layer name; the DXF puts it on IfcAnnotation-STAIRARROW, like Bonsai's arrows
STROKE = 0.25  # mm
ARROW = 2.5  # mm, on paper
DOT = 0.6  # mm, radius


def flight_symbol(verts: np.ndarray, tris: np.ndarray, cut_z: float) -> dict | None:
    """World geometry of the symbol for one flight (plan xy, metres), or None when the cut misses it."""
    if not len(verts) or not len(tris):
        return None
    z_lo, z_hi = float(verts[:, 2].min()), float(verts[:, 2].max())
    if not (z_lo < cut_z < z_hi):
        return None
    t = verts[tris]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    length = np.linalg.norm(n, axis=1)
    ok = length > 1e-12
    up = np.zeros(len(t), bool)
    up[ok] = n[ok, 2] / length[ok] > 0.9
    centres, heights = [], []
    if up.any():
        h = np.round(t[up].mean(axis=1)[:, 2], 3)
        area = length[up] / 2
        for value in np.unique(h):
            sel = h == value
            w = area[sel]
            c = (t[up][sel].mean(axis=1)[:, :2] * w[:, None]).sum(0) / w.sum()
            centres.append(c)
            heights.append(value)
    xy = verts[:, :2]
    if len(centres) >= 2:
        c = np.array(centres)
        mean = c.mean(0)
        _u, _s, vt = np.linalg.svd(c - mean)
        axis = vt[0]
        s = (c - mean) @ axis
        if np.polyfit(s, np.array(heights), 1)[0] < 0:
            axis = -axis
            s = -s
        order = np.argsort(heights)
        hs, ss = np.array(heights)[order], s[order]
        s_cut = float(np.interp(cut_z, hs, ss))
    else:
        mean = xy.mean(0)
        _u, _s, vt = np.linalg.svd(xy - mean)
        axis = vt[0]
        s_all = (xy - mean) @ axis
        if np.polyfit(s_all, verts[:, 2], 1)[0] < 0:
            axis = -axis
        s_all = (xy - mean) @ axis
        f = (cut_z - z_lo) / (z_hi - z_lo)
        s_cut = float(s_all.min() + f * (s_all.max() - s_all.min()))
    across = np.array([-axis[1], axis[0]])
    s_v = (xy - mean) @ axis
    a_v = (xy - mean) @ across
    a0, a1 = float(a_v.min()), float(a_v.max())
    s0 = float(s_v.min())
    if s_cut <= s0 + 0.05:
        return None
    width = a1 - a0
    mid = (a0 + a1) / 2

    def P(s, a):
        return mean + axis * s + across * a

    # a break line across the flight at the cut, with a small Z in its middle (like a hand-drawn break mark)
    z = min(0.15, width / 6)
    brk = [
        P(s_cut, a0 - 0.05),
        P(s_cut, mid - z),
        P(s_cut + z, mid - z / 3),
        P(s_cut - z, mid + z / 3),
        P(s_cut, mid + z),
        P(s_cut, a1 + 0.05),
    ]
    start = P(s0 + 0.15, mid)
    end = P(s_cut - 0.02, mid)
    return {"break": np.array(brk), "walk": np.array([start, end]), "axis": axis}


def write(drawing_operator, root, group, to_paper, svg_scale: float) -> int:
    """Add the symbols of every cut flight to the plan SVG. Plans only (the camera looks down)."""
    import bonsai.tool as tool
    from bonsai.bim.module.room_finish.operator import _world_mesh

    camera = drawing_operator.camera
    m = np.array(camera.matrix_world)
    if m[2, 2] < 0.99:  # not a plan
        return 0
    cut_z = float(m[2, 3])
    raw_w, raw_h = drawing_operator.get_camera_dimensions()
    inv = np.linalg.inv(m)
    ifc_file = tool.Ifc.get()
    flights = list(ifc_file.by_type("IfcStairFlight"))
    flights += [s for s in ifc_file.by_type("IfcStair") if not any(e.is_a("IfcStairFlight") for e in _parts(s))]
    g = etree.Element(f"{{{SVG_NS}}}g")
    g.set("class", "annotation stair-symbols PredefinedType-STAIRARROW")  # Bonsai's own stair arrow layer in the DXF
    g.set("data-layer", LAYER)
    # The class is there for the layer; its CSS end marks (a large dot and arrow) would come on top of our own.
    style = f"fill: none; stroke: #000; stroke-width: {STROKE}; marker-start: none; marker-end: none"
    n = 0
    for flight in flights:
        obj = tool.Ifc.get_object(flight)
        if obj is None or obj.type != "MESH" or obj.hide_get():
            continue
        bb = (
            np.array([tuple(c) for c in obj.bound_box]) @ np.array(obj.matrix_world)[:3, :3].T
            + np.array(obj.matrix_world)[:3, 3]
        )
        if not (bb[:, 2].min() < cut_z < bb[:, 2].max()):
            continue
        local = bb @ inv[:3, :3].T + inv[:3, 3]
        if (
            local[:, 0].max() < -raw_w / 2
            or local[:, 0].min() > raw_w / 2
            or local[:, 1].max() < -raw_h / 2
            or local[:, 1].min() > raw_h / 2
        ):
            continue
        shape = _world_mesh(obj)
        if shape is None:
            continue
        sym = flight_symbol(shape["verts"], shape["faces"], cut_z)
        if sym is None:
            continue

        def paper(pts):
            return to_paper(np.column_stack((pts[:, 0], pts[:, 1], np.full(len(pts), cut_z))))

        brk = paper(sym["break"])
        el = etree.SubElement(g, f"{{{SVG_NS}}}polyline")
        el.set("points", " ".join(f"{x:.3f},{y:.3f}" for x, y in brk))
        el.set("style", style)
        walk = paper(sym["walk"])
        el = etree.SubElement(g, f"{{{SVG_NS}}}polyline")
        el.set("points", " ".join(f"{x:.3f},{y:.3f}" for x, y in walk))
        el.set("style", style)
        dot = etree.SubElement(g, f"{{{SVG_NS}}}circle")
        dot.set("cx", f"{walk[0, 0]:.3f}")
        dot.set("cy", f"{walk[0, 1]:.3f}")
        dot.set("r", f"{DOT:.2f}")
        dot.set("style", "fill: #000; stroke: none; marker-start: none; marker-end: none")
        d = walk[1] - walk[0]
        length = np.linalg.norm(d)
        if length > 1e-6:
            d /= length
            q = np.array([-d[1], d[0]])
            tip = walk[1]
            base = tip - d * ARROW
            arrow = [tip, base + q * ARROW / 3, base - q * ARROW / 3]
            el = etree.SubElement(g, f"{{{SVG_NS}}}polygon")
            el.set("points", " ".join(f"{x:.3f},{y:.3f}" for x, y in arrow))
            el.set("style", "fill: #000; stroke: none; marker-start: none; marker-end: none")
        n += 1
    if n:
        root.append(g)  # with the annotations, so the DXF writes it as one too (like the colour legend)
    return n


def _parts(stair):
    import ifcopenshell.util.element

    return ifcopenshell.util.element.get_decomposition(stair)
