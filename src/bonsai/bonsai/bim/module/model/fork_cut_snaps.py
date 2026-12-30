# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 diana-bonsai-fork contributors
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

"""Snapping to the outlines of what is cut in a drawing, by the same rules as to the model: a corner, then a midpoint,
then the perpendicular from the last point, then along the edge. Upstream gives their distances in metres and those of
the model come in pixels, so an outline's edge always won and nothing was ever perpendicular in a plan."""

import bpy
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.model import fork_outer_first

REACH = {"Vertex": 30, "Edge Center": 20, "Perpendicular": 35, "Edge": 15}  # px, as in fork_polyline_snap.py
ORDER = [*REACH, "Face"]
CLEARLY = 4  # px


def _last_point() -> Vector | None:
    lines = tool.Model.get_polyline_props().insertion_polyline
    if not lines or not lines[0].polyline_points:
        return None
    point = lines[0].polyline_points[-1]
    return Vector((point.x, point.y, point.z))


def foot(context: bpy.types.Context, edge, start: Vector) -> Vector | None:
    """Where a line from start meets the edge at a right angle, as it looks in the drawing."""
    a, b = (Vector(end) for end in edge)
    look = context.region_data.view_matrix.inverted().col[2].to_3d().normalized()
    start = start + look * (a - start).dot(look)  # as deep as the edge: heights don't count in a plan
    along = b - a
    if along.length_squared < 1e-10:
        return None
    t = (start - a).dot(along) / along.length_squared
    point = a + along * t
    return point if 0.0 <= t <= 1.0 and (point - start).length > 1e-3 else None


def _feet(context: bpy.types.Context, event: bpy.types.Event, start: Vector) -> list[dict]:
    """The perpendicular feet on the outlines round the pointer. In the free view one points anywhere on a wall's side;
    in a plan the wall is a few pixels wide, so beside it must do as well."""
    from bonsai.bim.module.drawing import fork_cut_near
    from bonsai.bim.module.drawing.data import DecoratorData

    if not tool.Model.get_model_props().show_cut_decorator:
        return []
    out = []
    for element_id in fork_cut_near.near(context, event, DecoratorData.cut_cache, {}):
        element = tool.Ifc.get_entity_by_id(element_id)
        obj = tool.Ifc.get_object(element) if element else None
        if obj is None or obj.type != "MESH" or not obj.visible_get():
            continue
        verts, edges = DecoratorData.cut_cache[element_id][:2]
        for a, b in edges:
            edge = (Vector(verts[a]), Vector(verts[b]))
            if (point := foot(context, edge, start)) is not None:
                snap = {"type": "Perpendicular", "point": point, "object": obj, "group": "Object", "edge_verts": edge}
                out.append(snap)
    return out


def best(
    context: bpy.types.Context, event: bpy.types.Event, detected: list[dict], from_model: dict | None
) -> list[dict]:
    """All that was detected, with only the best kind of point left among those on objects."""
    own = [from_model] if from_model else []
    if context.region_data.view_perspective != "CAMERA":
        return [*detected, *own]
    outlines = [s for s in detected if s["group"] == "Object"]
    others = [s for s in detected if s["group"] != "Object"]
    cursor = Vector((event.mouse_region_x, event.mouse_region_y))
    targets = tool.Snap.get_snap_props()
    allowed = {
        "Vertex": targets.vertex,
        "Edge Center": targets.edge_center,
        "Perpendicular": targets.perpendicular,
        "Edge": targets.edge,
    }

    def pixels(point) -> float:
        place = location_3d_to_region_2d(context.region, context.region_data, Vector(point))
        return (place - cursor).length if place else 1e9

    if targets.perpendicular and (start := _last_point()) is not None:
        outlines += _feet(context, event, start)
    found = [{**s, "distance": pixels(s["point"])} for s in outlines if allowed.get(s["type"])]
    found = [s for s in found if s["distance"] <= REACH[s["type"]]]
    if from_model and from_model["type"] in ORDER:
        found.append(from_model)  # after the outlines: with both in the same place the outline is what one sees
    if not found:
        return [*others, *own]
    nearest = {k: min((s["distance"] for s in found if s["type"] == k), default=1e9) for k in ORDER}
    kind = min((s["type"] for s in found), key=ORDER.index)
    if kind in {"Vertex", "Edge Center"} and nearest["Perpendicular"] < nearest[kind] - CLEARLY:
        kind = "Perpendicular"  # pointed at more closely than the corner or midpoint beside it
    found = sorted((s for s in found if s["type"] == kind), key=lambda s: s["distance"])
    if kind == "Perpendicular":
        found = [_outermost(found)]
    return [*others, *found]


def _outermost(found: list[dict]) -> dict:
    """The outside of a wall before the lines between its layers."""
    near = [s for s in found if s["distance"] - found[0]["distance"] < fork_outer_first.TOO_CLOSE]

    def outside(snap: dict) -> int:
        obj = snap.get("object")
        if obj is None or getattr(obj, "type", "") != "MESH":
            return 0
        return int(fork_outer_first.sides(obj, np.array([snap["point"]], dtype=float))[0])

    return max(near, key=outside)
