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
"""The outside of a wall goes before the lines between its layers (fork). Plaster is a pixel or two thick on the screen,
so a wall snapped to a corner began 10 mm inside the wall one aimed at. Zoomed in, the layers can still be reached."""

import bpy
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

import bonsai.tool as tool

TOO_CLOSE = 8.0  # px between two points that one can't choose between by hand
ON_IT = 0.0005  # m
MOST = 5000  # vertices; larger things are furniture and pipes, not layers


def sides(obj: bpy.types.Object, points: np.ndarray, matrix=None) -> np.ndarray:
    """(N, 3) in the building: on how many of the box's sides each point lies, 0 to 3."""
    inverse = np.array((matrix or obj.matrix_world).inverted())
    local = points @ inverse[:3, :3].T + inverse[:3, 3]
    box = np.array(obj.bound_box)
    return ((np.abs(local - box.min(0)) < ON_IT) | (np.abs(local - box.max(0)) < ON_IT)).sum(axis=1)


def _corners_of(obj: bpy.types.Object) -> np.ndarray:
    mesh = obj.data
    if len(mesh.vertices) > MOST:
        return np.zeros((0, 3))
    co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    matrix = np.array(obj.matrix_world)
    return co.reshape(-1, 3).astype(float) @ matrix[:3, :3].T + matrix[:3, 3]


def prefer(context, snaps: list[dict]) -> list[dict]:
    """The same list, with the outside corner or edge first when the first one is an inner one almost at its place."""
    if not snaps or snaps[0]["type"] not in {"Vertex", "Edge", "Edge Center"}:
        return snaps
    first = snaps[0]
    obj = first.get("object")
    element = tool.Ifc.get_entity(obj) if obj is not None and getattr(obj, "type", "") == "MESH" else None
    if element is None or not (element.is_a("IfcWall") or element.is_a("IfcSlab")):
        return snaps
    region, view = context.region, context.region_data
    here = location_3d_to_region_2d(region, view, first["point"])
    rank = int(sides(obj, np.array([first["point"]], dtype=float))[0])
    if here is None or rank == 3:
        return snaps

    def gap(point) -> float:
        there = location_3d_to_region_2d(region, view, Vector(point))
        return (there - here).length if there else 1e9

    others = [s for s in snaps[1:] if s.get("object") == obj and s["type"] == first["type"]]
    points = np.array([s["point"] for s in others], dtype=float).reshape(-1, 3)
    if first["type"] == "Vertex" and (corners := _corners_of(obj)).size:
        points = np.concatenate((points, corners))
    if first["type"] != "Vertex" and element.is_a("IfcWall"):  # straight out to both sides of the wall
        local, ys = obj.matrix_world.inverted() @ Vector(first["point"]), [c[1] for c in obj.bound_box]
        out = [obj.matrix_world @ Vector((local.x, y, local.z)) for y in (min(ys), max(ys))]
        points = np.concatenate((points, np.array(out, dtype=float)))
    if not len(points):
        return snaps
    outside = sides(obj, points)
    # the way one looks does not count: a corner further away is not further out
    better = [(-int(outside[i]), gap(points[i]), i) for i in np.flatnonzero(outside > rank)]
    better = [b for b in better if 0.3 < b[1] < TOO_CLOSE]
    better = [b for b in better if _shows(context, first["point"], points[b[2]])]
    if not better:
        return snaps
    i = min(better)[2]
    return [{**first, "point": Vector(points[i])}, *snaps] if i >= len(others) else [others[i], *snaps]


def _shows(context, first, point) -> bool:
    """As near as the point that was found: not the far end of the wall behind it."""
    matrix = context.region_data.view_matrix
    return abs((matrix @ Vector(point)).z - (matrix @ Vector(first)).z) < 0.05
