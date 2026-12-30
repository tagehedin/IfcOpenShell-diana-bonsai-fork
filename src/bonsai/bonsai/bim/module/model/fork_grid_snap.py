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

# This file was generated with the assistance of an AI coding tool.
"""With snapping on, points go to the grid (diana-bonsai-fork, 2026-12-24): first where two axes cross, then along an axis. The axes
count at every level, so the point lands on the storey being drawn on (or level with the last point)."""

from __future__ import annotations

import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector
from mathutils.geometry import intersect_line_line_2d

import bonsai.tool as tool

CROSSING = 20  # px
SURE = 10  # px: this close to a crossing no other corner is preferred
ALONG = 12  # px


def axes() -> list[tuple[bpy.types.Object, Vector, Vector]]:
    """The visible straight axes of the open file: (object, start, end) in plan."""
    ifc_file = tool.Ifc.get()
    if not ifc_file:
        return []
    out = []
    for axis in ifc_file.by_type("IfcGridAxis"):
        obj = tool.Ifc.get_object(axis)
        if obj is None or obj.type != "MESH" or len(obj.data.vertices) != 2 or not obj.visible_get():
            continue
        start, end = (obj.matrix_world @ v.co for v in obj.data.vertices)
        out.append((obj, start.to_2d(), end.to_2d()))
    return out


def level() -> float:
    polylines = tool.Model.get_polyline_props().insertion_polyline
    if polylines and polylines[0].polyline_points:
        return polylines[0].polyline_points[-1].z
    return tool.Root.get_default_container_elevation()


def nearest(
    context: bpy.types.Context, cursor: Vector
) -> tuple[float, Vector, str, tuple[Vector, Vector] | None] | None:
    """(pixels, point, "Vertex" where axes cross or "Edge" along one, the axis's ends)"""
    lines = axes()
    if not lines:
        return None
    region, rv3d, z = context.region, context.region_data, level()
    close = []  # only the axes that pass near the pointer can cross near it
    along = None
    for obj, start, end in lines:
        a, b = (location_3d_to_region_2d(region, rv3d, Vector((*p, z))) for p in (start, end))
        if not a or not b or (b - a).length_squared < 1:
            continue
        t = (cursor - a).dot(b - a) / (b - a).length_squared
        px = (a.lerp(b, min(max(t, 0.0), 1.0)) - cursor).length
        if px < CROSSING:
            close.append((obj, start, end))
        if px < ALONG and (along is None or px < along[0]):
            along = px, obj, start, end
    best = None
    for i, (_, a, b) in enumerate(close):
        for _, c, d in close[i + 1 :]:
            cross = intersect_line_line_2d(a, b, c, d)
            if cross is None:
                continue
            point = Vector((*cross, z))
            screen = location_3d_to_region_2d(region, rv3d, point)
            if screen and (px := (screen - cursor).length) < (best[0] if best else CROSSING):
                best = px, point, "Vertex", None
    if best or along is None:
        return best
    px, _, start, end = along
    # in perspective a share of the line on the screen is another share of it in the model: cast the pointer onto it
    origin, _, direction = tool.Raycast.get_viewport_ray_data(context, tuple(cursor))
    origin, direction = Vector(origin), Vector(direction)
    if abs(direction.z) < 1e-6:
        return None
    foot = (origin + direction * ((z - origin.z) / direction.z)).to_2d()
    along_axis = end - start
    t = min(max((foot - start).dot(along_axis) / along_axis.length_squared, 0.0), 1.0)
    return px, Vector((*start.lerp(end, t), z)), "Edge", (Vector((*start, z)), Vector((*end, z)))
