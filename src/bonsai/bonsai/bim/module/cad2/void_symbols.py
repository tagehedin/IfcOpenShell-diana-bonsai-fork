# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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

# This file was generated with the assistance of an AI coding tool.

"""Void crosses in CAD2 plans (fork, 2026-12-23): where a floor is open to the storey below, the plan gets a cross
from corner to corner; where the floor above is open, a dash-dotted cross. The edges of the floor above, round its
openings and outside the walls, are dash-dotted too.

A void is what the walls of a storey enclose and its floor does not cover, so nothing has to be drawn or kept up to
date by hand. Stairs are taken out: a stairwell shows its stair. Outdoors is not enclosed and gets nothing, and a
storey without any floor slab (an unfinished model) gets nothing either.

Off for a drawing until it is switched on (AS_Ritning VisaTomrum): existing drawings must not change by themselves.
Limit: the project's own elements only, not linked models."""

from __future__ import annotations

import ifcopenshell.api.pset
import ifcopenshell.util.element
import numpy as np
from lxml import etree

SVG_NS = "http://www.w3.org/2000/svg"
PSET, PROP = "AS_Ritning", "VisaTomrum"
STROKE = 0.13  # mm
DASHES = "6, 1, 1, 1"  # mm: dash-dotted, as everything above the cut (CENTER in drawing/operator.py)
EYE = 1.2  # m above a floor: where its walls are looked for
SLAB_BELOW, SLAB_ABOVE = 0.45, 0.15  # m: a slab whose top is this near the storey level is its floor
MIN_AREA, MIN_WIDTH = 1.0, 0.5  # smaller openings are shafts and gaps, not rooms open to each other
WALLS = ("IfcWall", "IfcCurtainWall", "IfcWindow", "IfcDoor")
FLOORS = ("IfcSlab", "IfcRoof")
STAIRS = ("IfcStairFlight", "IfcStair", "IfcRamp", "IfcRampFlight")


def is_shown(drawing) -> bool:
    return ifcopenshell.util.element.get_pset(drawing, PSET, PROP) is True


def set_shown(drawing, shown: bool) -> None:
    file = drawing.file
    pset = ifcopenshell.util.element.get_pset(drawing, PSET)
    pset = file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(file, product=drawing, name=PSET)
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties={PROP: bool(shown)})


def footprint(shape: dict, z_lo: float | None = None, z_hi: float | None = None):
    """Plan area of a mesh; with heights: only of its faces that look up and lie between them."""
    import shapely

    t = shape["verts"][shape["faces"]]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    keep = np.abs(n[:, 2]) > 1e-8
    if z_lo is not None:
        z = t[:, :, 2].mean(axis=1)
        keep &= (n[:, 2] > 0.9 * np.linalg.norm(n, axis=1)) & (z > z_lo) & (z < z_hi)
    if not keep.any():
        return shapely.Polygon()
    parts = shapely.polygons(t[keep][:, :, :2])
    for grid in (1e-5, 1e-4, 1e-3):  # slivers at round openings can be too fine for the finest
        try:
            return shapely.union_all(parts, grid_size=grid)
        except shapely.errors.GEOSException:
            continue
    return shapely.union_all(shapely.make_valid(shapely.set_precision(parts, 1e-3)))


def find_voids(walls, floors, stairs) -> list:
    """Polygons enclosed by the walls and covered by neither floor nor stairs."""
    import shapely

    if floors.is_empty or walls.is_empty:
        return []
    closed = walls.buffer(0.02, join_style="mitre")
    rooms = [shapely.Polygon(ring) for p in getattr(closed, "geoms", [closed]) for ring in p.interiors]
    rooms = [r.buffer(0.02, join_style="mitre") for r in rooms]  # back to the wall faces
    if not rooms:
        return []
    left = shapely.union_all(rooms).difference(walls).difference(floors).difference(stairs.buffer(0.05))
    left = left.buffer(-MIN_WIDTH / 2, join_style="mitre").buffer(MIN_WIDTH / 2, join_style="mitre")
    return [
        p.simplify(0.005) for p in getattr(left, "geoms", [left]) if p.geom_type == "Polygon" and p.area >= MIN_AREA
    ]


def cross(void) -> list[np.ndarray]:
    """The diagonals of the largest rectangle that fits in the void: an L-shaped one gets a whole cross in its big
    part, not two cut-off lines. A round or very ragged void gets the diagonals of the rectangle round it, cut off."""
    import shapely

    c = np.array(void.minimum_rotated_rectangle.exterior.coords)[:4]
    x_axis = (c[1] - c[0]) / np.linalg.norm(c[1] - c[0])
    axes = np.array([x_axis, (-x_axis[1], x_axis[0])])
    local = np.array(void.exterior.coords) @ axes.T
    xs, ys = np.unique(local[:, 0].round(3)), np.unique(local[:, 1].round(3))
    if len(xs) <= 12 and len(ys) <= 12:
        room = shapely.transform(void, lambda p: p @ axes.T).buffer(0.01, join_style="mitre")
        pairs = [
            (x0, y0, x1, y1)
            for a, x0 in enumerate(xs)
            for x1 in xs[a + 1 :]
            for b, y0 in enumerate(ys)
            for y1 in ys[b + 1 :]
        ]
        pairs.sort(key=lambda r: (r[0] - r[2]) * (r[3] - r[1]))
        for x0, y0, x1, y1 in pairs:
            if (x1 - x0) * (y1 - y0) < void.area / 3:
                break
            if room.covers(shapely.box(x0, y0, x1, y1)):
                return [np.array([(x0, y0), (x1, y1)]) @ axes, np.array([(x0, y1), (x1, y0)]) @ axes]
    return _coords(shapely.intersection(shapely.linestrings(np.array([(c[0], c[2]), (c[1], c[3])])), void))


def _coords(geometries) -> list[np.ndarray]:
    import shapely

    parts = shapely.get_parts(np.atleast_1d(geometries))
    return [np.array(p.coords) for p in parts if p.geom_type == "LineString" and p.length > 0.05]


def collect(cut_z: float) -> tuple[list, list, list]:
    """(voids in this plan's floor, voids in the floor above, edges of the floor above that are not along a wall)."""
    import shapely

    import bonsai.tool as tool
    from bonsai.bim.module.room_finish.operator import _world_mesh

    ifc_file = tool.Ifc.get()
    levels = sorted(
        {
            round(obj.matrix_world.translation.z, 4)
            for s in ifc_file.by_type("IfcBuildingStorey")
            if (obj := tool.Ifc.get_object(s))
        }
    )
    below = [z for z in levels if z < cut_z]
    if not below:
        return [], [], []
    wanted = {"here": below[-1] if len(below) > 1 else None}  # nothing lies under the lowest floor
    wanted["above"] = next((z for z in levels if z >= cut_z), None)

    solids = []
    for classes, kind in ((WALLS, "wall"), (FLOORS, "floor"), (STAIRS, "stair")):
        for element in {e for c in classes for e in ifc_file.by_type(c)}:
            obj = tool.Ifc.get_object(element)
            if obj is None or obj.type != "MESH" or not len(obj.data.polygons):
                continue
            m = np.array(obj.matrix_world)
            z = (np.array([tuple(c) for c in obj.bound_box]) @ m[:3, :3].T + m[:3, 3])[:, 2]
            solids.append((kind, obj, float(z.min()), float(z.max())))

    def union(kind, near, lo=None, hi=None):
        shapes = [_world_mesh(o) for k, o, a, b in solids if k == kind and near(a, b)]
        return shapely.union_all([footprint(s, lo, hi) for s in shapes if s is not None])

    found, edges = {}, []
    # the walls that this plan itself shows: an edge along them would only double their line
    shown = union("wall", lambda a, b: a < cut_z < b).buffer(0.05)
    for name, level in wanted.items():
        if level is None:
            found[name] = []
            continue
        lo, hi = level - SLAB_BELOW, level + SLAB_ABOVE
        walls = union("wall", lambda a, b: a < level + EYE < b)
        floors = union("floor", lambda a, b: b > lo and a < hi, lo, hi)
        stairs = union("stair", lambda a, b: a < level + EYE and b > level - EYE)
        found[name] = find_voids(walls, floors, stairs)
        if name == "above" and not floors.is_empty:
            whole = floors.buffer(0.02, join_style="mitre").buffer(-0.02, join_style="mitre").simplify(0.005)
            edges = _coords(shapely.line_merge(whole.boundary.difference(shown)))
    if wanted["above"] is None:  # the uppermost storey: the roof over it, without crosses
        roofs = union("floor", lambda a, b: a > cut_z)
        if not roofs.is_empty:
            whole = roofs.buffer(0.02, join_style="mitre").buffer(-0.02, join_style="mitre").simplify(0.005)
            edges = _coords(shapely.line_merge(whole.boundary.difference(shown)))
    return found["here"], found["above"], edges


def write(drawing_operator, root, group, to_paper, svg_scale: float) -> int:
    """Add the crosses to the plan's SVG. Returns the number of voids and edges."""
    import bonsai.tool as tool

    camera = drawing_operator.camera
    drawing = tool.Ifc.get_entity(camera)
    m = np.array(camera.matrix_world)
    if drawing is None or m[2, 2] < 0.99 or not is_shown(drawing):
        return 0
    cut_z = float(m[2, 3])
    here, above, edges = collect(cut_z)
    raw_w, raw_h = drawing_operator.get_camera_dimensions()
    corners = np.array([(-1, -1), (1, -1), (1, 1), (-1, 1)]) * (raw_w / 2, raw_h / 2)
    import shapely

    frame = shapely.Polygon(corners @ m[:2, :2].T + m[:2, 3])
    g = etree.Element(f"{{{SVG_NS}}}g")
    g.set("class", "annotation PredefinedType-VOID")
    n = 0
    for lines, dashes in (*((cross(v), "none") for v in here), *((cross(v), DASHES) for v in above), (edges, DASHES)):
        lines = _coords([shapely.LineString(line).intersection(frame) for line in lines])
        for line in lines:
            pts = to_paper(np.column_stack((line, np.full(len(line), cut_z))))
            el = etree.SubElement(g, f"{{{SVG_NS}}}polyline")
            el.set("points", " ".join(f"{x:.3f},{y:.3f}" for x, y in pts))
            el.set("style", f"fill: none; stroke: #000; stroke-width: {STROKE}; stroke-dasharray: {dashes}")
        n += bool(lines)
    if n:
        root.append(g)  # with the annotations, so the DXF writes it on IfcAnnotation-VOID
    return n
