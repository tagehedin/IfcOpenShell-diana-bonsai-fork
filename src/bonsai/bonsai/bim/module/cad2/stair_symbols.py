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

from bonsai.bim.module.cad2 import void_symbols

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
        if len(c) >= 4 and np.abs((c - mean) @ vt[1]).max() > 0.2:  # the treads do not lie in one line: it turns
            return _turning_symbol(c[order], hs, t[up], h, cut_z)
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


def _turning_symbol(centres, heights, faces, face_heights, cut_z: float) -> dict | None:
    """A flight that turns: the walking line follows the treads up to the cut, the break line lies across the tread
    that is cut."""
    import shapely

    below = int(np.searchsorted(heights, cut_z))
    if below < 2 or below >= len(heights):
        return None
    f = (cut_z - heights[below - 1]) / (heights[below] - heights[below - 1])
    at = centres[below - 1] + f * (centres[below] - centres[below - 1])
    ahead = centres[below] - centres[below - 1]
    ahead = ahead / np.linalg.norm(ahead)
    across = np.array([-ahead[1], ahead[0]])
    near = np.isin(face_heights, heights[below - 1 : below + 1])
    treads = shapely.union_all(shapely.polygons(faces[near][:, :, :2]), grid_size=1e-4).buffer(0.01)
    hit = shapely.LineString([at - across * 10, at + across * 10]).intersection(treads)
    parts = [np.array(p.coords) for p in getattr(hit, "geoms", [hit]) if p.geom_type == "LineString" and p.length > 0]
    if not parts:
        return None
    ends = min(parts, key=lambda p: np.linalg.norm(p.mean(0) - at))
    a0, a1 = sorted(float((e - at) @ across) for e in ends[[0, -1]])
    mid, z = (a0 + a1) / 2, min(0.15, (a1 - a0) / 6)
    brk = [(0, a0 - 0.05), (0, mid - z), (z, mid - z / 3), (-z, mid + z / 3), (0, mid + z), (0, a1 + 0.05)]
    walk = np.vstack((centres[:below], at - ahead * 0.02))
    return {"break": np.array([at + ahead * s + across * a for s, a in brk]), "walk": walk, "axis": ahead}


def _only_polygons(shape):
    """The parts of a shape that have an area, slivers and loose lines left out."""
    import shapely

    parts = shapely.get_parts(shapely.get_parts(shape))
    return shapely.union_all([g for g in parts if g.geom_type == "Polygon" and g.area > 1e-6])


def upper_steps(verts: np.ndarray, tris: np.ndarray, cut_z: float, seen_below=None) -> list[np.ndarray]:
    """Plan lines of the treads above the cut, each line once. Left out where another stair is seen below them: two
    runs on top of each other cannot be read."""
    import shapely

    t = verts[tris]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    z = t[:, :, 2].mean(axis=1)
    up = (n[:, 2] > 0.9 * np.maximum(np.linalg.norm(n, axis=1), 1e-12)) & (z > cut_z)
    treads = [
        shapely.union_all(shapely.polygons(t[up][np.abs(z[up] - h) < 5e-4][:, :, :2]), grid_size=1e-5).simplify(0.002)
        for h in np.unique(np.round(z[up], 3))
    ]
    # fork: a tread with a sliver triangle comes back as a mix of a polygon and a line, which has no outline; one of slivers only is no tread
    treads = [t for t in map(_only_polygons, treads) if not t.is_empty]
    if not treads:
        return []
    # Seen from above a tread hides the edge of the one below it, under its nosing: one line per step, not two.
    edges, higher = [], shapely.Polygon()
    for tread in reversed(treads):
        edges.append(tread.boundary.difference(higher.buffer(-0.002)))
        higher = _only_polygons(higher.union(tread, grid_size=1e-5))
    lines = shapely.union_all(edges, grid_size=1e-3)
    if seen_below is not None and not seen_below.is_empty:
        lines = lines.difference(seen_below)
    if lines.geom_type == "MultiLineString":
        lines = shapely.line_merge(lines)
    return [
        np.array(p.coords) for p in getattr(lines, "geoms", [lines]) if p.geom_type == "LineString" and p.length > 0.02
    ]


def _write_whole(g, run, paper) -> None:
    """The walking line of a flight that is drawn whole: a ring at the first riser, an open arrow at the last one."""
    from bonsai.bim.module.cad2 import whole_stairs

    walk = paper(run.path)
    ahead, last = walk[1] - walk[0], walk[-1] - walk[-2]
    if min(np.linalg.norm(ahead), np.linalg.norm(last)) < whole_stairs.RING * 2:
        return
    ahead, last = ahead / np.linalg.norm(ahead), last / np.linalg.norm(last)
    style = "fill: none; stroke: #000; stroke-width: 0.13; marker-start: none; marker-end: none"
    ring = etree.SubElement(g, f"{{{SVG_NS}}}circle")
    ring.set("cx", f"{walk[0, 0]:.3f}")
    ring.set("cy", f"{walk[0, 1]:.3f}")
    ring.set("r", f"{whole_stairs.RING:.2f}")
    ring.set("style", style)
    side, back = np.array((-last[1], last[0])), walk[-1] - last * whole_stairs.ARROW
    head = [back + side * whole_stairs.ARROW, walk[-1], back - side * whole_stairs.ARROW]
    for line in ([walk[0] + ahead * whole_stairs.RING, *walk[1:]], head):
        el = etree.SubElement(g, f"{{{SVG_NS}}}polyline")
        el.set("points", " ".join(f"{x:.3f},{y:.3f}" for x, y in line))
        el.set("style", style)


def write(drawing_operator, root, group, to_paper, svg_scale: float, image=None) -> int:
    """Add the symbols of every cut flight to the plan SVG, or of every flight that is seen where the drawing shows
    stairs whole (image: what is seen, cad2/whole_stairs.py). Plans only (the camera looks down)."""
    import bonsai.tool as tool
    from bonsai.bim.module.cad2 import stair_runs, whole_stairs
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
    show_above = void_symbols.is_shown(tool.Ifc.get_entity(camera))
    meshes = {}
    if show_above:
        for flight in flights:
            obj = tool.Ifc.get_object(flight)
            if obj is not None and obj.type == "MESH" and (shape := _world_mesh(obj)) is not None:
                meshes[flight] = shape
    depth = drawing_operator.camera.data.clip_end
    drawing = tool.Ifc.get_entity(camera)
    pressed = whole_stairs.Pressed(camera, drawing) if image is not None and whole_stairs.is_on(drawing) else None
    levels = whole_stairs.arrivals() if pressed else ()
    for flight in flights:
        obj = tool.Ifc.get_object(flight)
        if obj is None or obj.type != "MESH" or obj.hide_get():
            continue
        bb = (
            np.array([tuple(c) for c in obj.bound_box]) @ np.array(obj.matrix_world)[:3, :3].T
            + np.array(obj.matrix_world)[:3, 3]
        )
        crossed = bb[:, 2].min() < cut_z < bb[:, 2].max()
        seen = pressed and cut_z - depth < bb[:, 2].max() and (flight.id() in pressed.flights or bb[:, 2].max() < cut_z)
        if not crossed and not seen:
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
        if pressed and (flight.id() in pressed.flights or not crossed):
            run = stair_runs.read(shape["verts"], shape["faces"], levels)
            if run is None or not whole_stairs.is_seen(run, image, pressed.matrices.get(obj.name)):
                continue
            _write_whole(g, run, lambda pts: to_paper(np.column_stack((pts, np.full(len(pts), cut_z)))))
            n += 1
            continue
        sym = flight_symbol(shape["verts"], shape["faces"], cut_z)
        if sym is None:
            continue

        def paper(pts):
            return to_paper(np.column_stack((pts[:, 0], pts[:, 1], np.full(len(pts), cut_z))))

        if show_above:
            import shapely

            others = [
                void_symbols.footprint(o)
                for f, o in meshes.items()
                if f != flight and o["verts"][:, 2].min() < cut_z - 0.3 and o["verts"][:, 2].max() > cut_z - depth
            ]
            for line in upper_steps(shape["verts"], shape["faces"], cut_z, shapely.union_all(others)):
                el = etree.SubElement(g, f"{{{SVG_NS}}}polyline")
                el.set("points", " ".join(f"{x:.3f},{y:.3f}" for x, y in paper(line)))
                el.set(
                    "style",
                    f"fill: none; stroke: #000; stroke-width: {void_symbols.STROKE}; "
                    f"stroke-dasharray: {void_symbols.DASHES}; marker-start: none; marker-end: none",
                )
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
        d = walk[-1] - walk[-2]
        length = np.linalg.norm(d)
        if length > 1e-6:
            d /= length
            q = np.array([-d[1], d[0]])
            tip = walk[-1]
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
