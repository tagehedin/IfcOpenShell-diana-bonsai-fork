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

# This file was generated with the assistance of an AI coding tool.
"""W while drawing, with snapping on: go to the next point near the pointer (corners, midpoints, edges, grid crossings).

The chosen point stays while the hand trembles: it is let go when the pointer has moved HOLD pixels, the view has
changed, or a point has been placed."""

import math

import bpy
import bpy_extras.view3d_utils
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.model import fork_grid_snap

KEYS = {"W", "M"}  # M was the key before; it still works
HOLD = 25  # px
REACH = {"Vertex": 30, "Edge Center": 30, "Edge": 15}  # px
SAME_PLACE = 3  # px: two points this close look like one
MOST = 8  # points to go through; each is checked with a ray


class Choice:
    def __init__(self, points: list[dict], aim: tuple, placed: int):
        self.points, self.aim, self.placed, self.index = points, aim, placed, 0
        self.clicked = False


def placed() -> int:
    lines = tool.Model.get_polyline_props().insertion_polyline
    return len(lines[0].polyline_points) if len(lines) else 0


def holds(choice: Choice | None, aim: tuple) -> bool:
    if choice is None or choice.placed != placed() or choice.aim[2] != aim[2]:
        return False
    return math.hypot(aim[0] - choice.aim[0], aim[1] - choice.aim[1]) <= HOLD * bpy.context.preferences.system.ui_scale


def near(op, context: bpy.types.Context, event: bpy.types.Event) -> list[dict]:
    """Every visible point near the pointer: corners first, then midpoints, crossings and edges, nearest first."""
    cursor = Vector((event.mouse_region_x, event.mouse_region_y))
    depsgraph = context.evaluated_depsgraph_get()
    targets = tool.Snap.get_snap_props()
    origin, _, direction = tool.Raycast.get_viewport_ray_data(context, tuple(cursor))
    hit = tool.Raycast.visible_ray_cast(context, depsgraph, Vector(origin), Vector(direction))
    hits = ([(0, hit)] if hit[0] else []) + op._ring_hits(context, depsgraph, cursor)

    def screen(point: Vector) -> Vector | None:
        return bpy_extras.view3d_utils.location_3d_to_region_2d(context.region, context.region_data, point)

    found = []

    def add(kind: str, point: Vector, hit, ends=None) -> None:
        place = screen(point)
        if place and (d := (place - cursor).length) <= REACH[kind]:
            found.append((("Vertex", "Edge Center", "Edge").index(kind), d, place, kind, point, hit, ends))

    for _, hit in hits:
        _, _, _, face_index, obj, matrix = hit
        mesh = obj.evaluated_get(depsgraph).data
        if not isinstance(mesh, bpy.types.Mesh) or not (0 <= face_index < len(mesh.polygons)):
            continue
        corners = [matrix @ mesh.vertices[i].co for i in mesh.polygons[face_index].vertices]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            if targets.vertex:
                add("Vertex", a, hit)
            if targets.edge_center:
                add("Edge Center", a.lerp(b, 0.5), hit, (a, b))
            if targets.edge:
                pa, pb = screen(a), screen(b)
                if pa and pb and (along := pb - pa).length_squared > 1e-6:
                    t = max(0.0, min(1.0, (cursor - pa).dot(along) / along.length_squared))
                    if 0 < t < 1:
                        add("Edge", a.lerp(b, t), hit, (a, b))

    out, taken = [], []
    if grid := fork_grid_snap.nearest(context, cursor):
        distance, point, kind, ends = grid
        out.append(_snap(kind, point, None, None, Vector((0, 0, 1)), distance, ends))
        taken.append(screen(point))
    for _, d, place, kind, point, hit, ends in sorted(found, key=lambda f: f[:2]):
        if len(out) == MOST:
            break
        if any(t and (t - place).length < SAME_PLACE for t in taken):
            continue
        if not op._is_in_view(context, depsgraph, point, place):
            continue
        taken.append(place)
        normal = (hit[5].to_3x3() @ hit[2]).normalized() if hit[2] else Vector((0, 0, 1))
        out.append(_snap(kind, point, hit[4], hit[3], normal, d, ends))
    return out


def _snap(kind, point, obj, face_index, normal, distance, ends) -> dict:
    snap = {
        "type": kind,
        "point": point.copy(),
        "object": obj,
        "group": "Object",
        "face_index": face_index,
        "distance": distance,
        "is_closest_to_camera": True,
        "normal": normal,
    }
    if ends is not None:
        snap["edge_verts"] = ends
    return snap


def following(op, context: bpy.types.Context, event: bpy.types.Event) -> dict | None:
    """The next point, or None when nothing is near."""
    aim = op._aim(context, event)
    choice = getattr(op, "_choice", None)
    if holds(choice, aim):
        choice.index = (choice.index + 1) % len(choice.points)
        choice.aim = aim
        return choice.points[choice.index]
    points = near(op, context, event)
    if not points:
        op._choice = None
        return None
    marked = op.snapping_points[0]
    if marked["type"] == "Perpendicular" and all((p["point"] - marked["point"]).length > 1e-3 for p in points):
        points.insert(0, marked)  # so that one can come round to it again
    op._choice = choice = Choice(points, aim, placed())
    now = tool.Model.get_polyline_props().snap_mouse_point
    if len(now):  # begin after the one that is marked already
        at = Vector((now[0].x, now[0].y, now[0].z))
        for i, snap in enumerate(points):
            if (snap["point"] - at).length < 1e-3:
                choice.index = (i + 1) % len(points)
                break
    return points[choice.index]
