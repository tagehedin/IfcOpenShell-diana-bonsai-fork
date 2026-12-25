# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2024 Bruno Perdigão <contact@brunopo.com>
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

"""Hold Shift while drawing to lock the direction pointed in (diana-bonsai-fork, Martin 2026-12-25).

The line from the last point through the marker stays put while Shift is down, whatever tool uses PolylineOperator.
The pointer then only decides how far along the line. With Ctrl as well, geometry pointed at gives the length:
a point its perpendicular foot on the line, an edge or an upright face the place where the line crosses it.
"""

from __future__ import annotations

from typing import NamedTuple

import bpy
from mathutils import Vector
from mathutils.geometry import intersect_line_line, intersect_line_plane

import bonsai.tool as tool

ALONG = 0.05  # sine: an edge or face closer than this (3 degrees) to the line's direction never crosses it usefully
SHORTEST = 1e-4  # m


class Line(NamedTuple):
    start: Vector
    direction: Vector  # unit
    flat: bool  # drawn on a storey or in plan: heights of what is pointed at don't count


def last_point() -> Vector | None:
    data = tool.Model.get_polyline_props().insertion_polyline
    if not data or not data[0].polyline_points:
        return None
    point = data[0].polyline_points[-1]
    return Vector((point.x, point.y, point.z))


def from_marker(tool_state) -> Line | None:
    """The line from the last point through the marker as it is shown now (rounded or snapped)."""
    start = last_point()
    marker = tool.Model.get_polyline_props().snap_mouse_point
    if start is None or not marker:
        return None
    flat = bool(tool_state.use_default_container or tool_state.plane_method == "XY")
    direction = Vector((marker[0].x, marker[0].y, marker[0].z)) - start
    if flat:
        direction.z = 0.0
    if direction.length < SHORTEST:
        return None
    return Line(start, direction.normalized(), flat)


def foot(line: Line, point: Vector) -> Vector:
    return line.start + line.direction * (point - line.start).dot(line.direction)


def crossing(line: Line, snap: dict) -> Vector | None:
    """Where the line crosses the edge or upright face pointed at; None when it runs along it."""
    if snap["type"] == "Edge" and (ends := snap.get("edge_verts")):
        a, b = (Vector(end) for end in ends)
        if line.flat:
            a.z = b.z = line.start.z
        edge = b - a
        if edge.length < SHORTEST or edge.normalized().cross(line.direction).length < ALONG:
            return None
        found = intersect_line_line(line.start, line.start + line.direction, a, b)
        return found[0] if found else None
    if snap["type"] == "Face" and (normal := snap.get("normal")) is not None:
        if line.flat and abs(normal.z) > ALONG or abs(normal.dot(line.direction)) < ALONG:
            return None
        return intersect_line_plane(line.start, line.start + line.direction, snap["point"], normal)
    return None


def under_pointer(context: bpy.types.Context, event: bpy.types.Event, line: Line) -> Vector | None:
    """The point of the line nearest the pointer, from any view; None when it is behind the viewer."""
    origin, _, ray = tool.Raycast.get_viewport_ray_data(context, (event.mouse_region_x, event.mouse_region_y))
    origin, ray = Vector(origin), Vector(ray).normalized()
    if ray.cross(line.direction).length < 1e-3:  # looking along the line
        return None
    found = intersect_line_line(line.start, line.start + line.direction, origin, origin + ray)
    if not found or (context.region_data.is_perspective and (found[1] - origin).dot(ray) <= 0):
        return None
    return found[0]


def on_line(context: bpy.types.Context, event: bpy.types.Event, line: Line, snap: dict) -> tuple[Vector, bool] | None:
    """(point on the line, whether geometry decided it) for what the pointer has snapped to."""
    free = snap["type"] in {"Plane", "Axis"} or (
        snap["type"] == "Face" and line.flat and abs(snap.get("normal", line.direction).z) > ALONG
    )
    if free:
        point = under_pointer(context, event, line)
        return (point, False) if point else None
    return crossing(line, snap) or foot(line, Vector(snap["point"])), True
