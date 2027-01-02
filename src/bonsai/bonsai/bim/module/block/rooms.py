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
"""Which rooms belong to the objects a block is made of.

Rooms are locked (and mostly hidden) in Bonsai, so nobody can pick them together with the walls of a flat. A room that
clearly belongs to the picked objects therefore comes along by itself, and the message says which ones did. It takes
walls for that: the furniture of a bathroom alone is no room, and every copy of it is put down in a room that is there.
"""

from __future__ import annotations

from typing import Optional

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import bonsai.tool as tool

NEAR = 0.06  # m: a room's edge stands against a wall when it is this close to it
STEP = 0.25  # m between the points looked at along a room's edge
MOST, SOME = 0.5, 0.1  # of a room's outline


def outline(room: bpy.types.Object) -> list[tuple[Vector, Vector]]:
    """The edges round the floor of a room, in the world."""
    mesh = room.data
    if not isinstance(mesh, bpy.types.Mesh) or not mesh.vertices:
        return []
    points = [room.matrix_world @ v.co for v in mesh.vertices]
    low = min(p.z for p in points)
    uses: dict[tuple[int, int], int] = {}
    for polygon in mesh.polygons:
        if all(points[i].z < low + 0.01 for i in polygon.vertices):
            for key in polygon.edge_keys:
                uses[key] = uses.get(key, 0) + 1
    return [(points[a], points[b]) for (a, b), n in uses.items() if n == 1]


def _inside(edges: list[tuple[Vector, Vector]], x: float, y: float) -> bool:
    inside = False
    for a, b in edges:
        if (a.y > y) != (b.y > y) and x < a.x + (y - a.y) / (b.y - a.y) * (b.x - a.x):
            inside = not inside
    return inside


def _tree(objs: list[bpy.types.Object]) -> Optional[BVHTree]:
    points: list[Vector] = []
    faces: list[tuple[int, ...]] = []
    for obj in objs:
        if isinstance(obj.data, bpy.types.Mesh):
            start = len(points)
            points += [obj.matrix_world @ v.co for v in obj.data.vertices]
            faces += [tuple(i + start for i in p.vertices) for p in obj.data.polygons]
    return BVHTree.FromPolygons(points, faces) if faces else None


def _stands_against(edges: list[tuple[Vector, Vector]], tree: Optional[BVHTree]) -> float:
    """How much of a room's outline (0 to 1) has one of the objects behind it, a metre above its floor."""
    if tree is None:
        return 0.0
    near = total = 0
    for a, b in edges:
        n = max(1, int((b - a).length / STEP))
        for i in range(n):
            point = a.lerp(b, (i + 0.5) / n) + Vector((0, 0, 1.0))
            total += 1
            near += tree.find_nearest(point, NEAR)[0] is not None
    return near / total if total else 0.0


def belonging(objs: list[bpy.types.Object]) -> list[bpy.types.Object]:
    """Rooms of this file, in no block and not possible to pick, that belong to the objects: at least half of the
    room's outline stands against their walls, or some of it does and one of their loose things (a toilet, a table)
    stands in it."""
    ifc = tool.Ifc.get()
    if ifc is None or not objs:
        return []
    bounds, loose = [], []
    for obj in objs:
        element = tool.Ifc.get_entity(obj)
        if element is None or element.is_a("IfcSlab"):
            continue
        if element.is_a("IfcBuildingElement" if ifc.schema != "IFC4X3" else "IfcBuiltElement"):
            bounds.append(obj)
        else:
            box = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            loose.append((sum(box, Vector()) / 8, min(p.z for p in box)))
    tree = _tree(bounds)
    if tree is None:
        return []
    result = []
    for space in ifc.by_type("IfcSpace"):
        room = tool.Ifc.get_object(space)
        if room is None or room.library is not None or room.get("bim_block_role") or room in objs:
            continue
        if room.visible_get() and not room.hide_select:
            continue  # it could have been picked, and was not
        edges = outline(room)
        if not edges:
            continue
        floor = edges[0][0].z
        top = max((room.matrix_world @ Vector(c)).z for c in room.bound_box)
        furnished = any(floor - 0.1 <= low < top and _inside(edges, middle.x, middle.y) for middle, low in loose)
        if _stands_against(edges, tree) >= (SOME if furnished else MOST):
            result.append(room)
    return result
