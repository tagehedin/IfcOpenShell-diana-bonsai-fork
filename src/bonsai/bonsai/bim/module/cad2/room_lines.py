# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""Where one room goes over into the next without a wall: a grey dashed line in plans (fork, 2027-01-02).

An open kitchen, a hall and a living room are three rooms with one floor. Their borders are in the rooms themselves, so
nobody draws or updates these lines: divide a room in another place and they follow. Chosen for the whole project in
Lines and Dimensions; not drawn until somebody asks for them. They lie on the floor: a cupboard that stands on one
hides it."""

from __future__ import annotations

import ifcopenshell.util.element
import numpy as np
from mathutils import Vector

import bonsai.tool as tool

KIND = "border"
KEY = f"ROOM-{KIND}"
LAYER, ACI, WEIGHT, COLOUR = "ROOM BORDERS", 8, 0.50, "#808080"
LINETYPE, DASHES, PATTERN = "Room border", "3,0.75", [3.0, -0.75]  # mm on paper
PSET, PROP = "EPset_DrawingLayerStyles", "RoomBorders"  # on the project
NEAR = 0.01  # m between two rooms that touch
SHORT = 0.10  # m
ABOVE_FLOOR = 0.03  # m: clear of the floor finish


def shown() -> bool:
    projects = tool.Ifc.get().by_type("IfcProject") if tool.Ifc.get() else ()
    return bool(projects and ifcopenshell.util.element.get_pset(projects[0], PSET, PROP))


def set_shown(wanted: bool) -> None:
    """Call from a tool.Ifc.Operator."""
    from . import fire_lines

    fire_lines.edit_project({PROP: bool(wanted)})


def bottom_of(obj) -> float:
    return min((obj.matrix_world @ Vector(c)).z for c in obj.bound_box)


def outline_at(obj, point, normal):
    """What a horizontal cut sees of a room, as shapely polygons in the plane (world x, y); [] when it is not cut."""
    import shapely

    from .drawing_view import _mesh_arrays

    if obj is None or obj.type != "MESH":
        return []
    co, tris, _poly = _mesh_arrays(obj.data)
    if not len(tris):
        return []
    matrix = np.array(obj.matrix_world)
    world = co @ matrix[:3, :3].T + matrix[:3, 3]
    ahead = (world - point) @ normal
    if ahead.min() > 0 or ahead.max() < 0:
        return []
    flat = world[tris][:, :, :2]
    a, b = flat[:, 1] - flat[:, 0], flat[:, 2] - flat[:, 0]
    # both what faces up and what faces down: in some meshes a part of the lid is turned the wrong way
    flat = flat[np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 1e-6]
    if not len(flat):
        return []
    whole = shapely.union_all(shapely.polygons(flat), grid_size=1e-4)
    whole = whole.buffer(0.001, join_style="mitre").buffer(-0.001, join_style="mitre")  # cracks from the rounding
    return [p for p in shapely.get_parts(whole) if p.geom_type == "Polygon" and p.area > 0.1]


def between(rooms: list, heights: list) -> list[np.ndarray]:
    """The stretches (2, 3) where two of these outlines touch, at the height of the higher floor."""
    import shapely

    tree, found = shapely.STRtree(rooms), []
    for i, room in enumerate(rooms):
        for j in tree.query(room, predicate="dwithin", distance=NEAR):
            if j <= i:
                continue
            shared = room.boundary.intersection(rooms[j].buffer(NEAR, join_style="mitre"))
            shared = shapely.line_merge(shared) if shared.geom_type == "MultiLineString" else shared
            for part in shapely.get_parts(shared):
                if part.geom_type != "LineString" or part.length < SHORT:
                    continue
                points = np.asarray(part.simplify(0.002).coords)[:, :2]
                for a, b in zip(points, points[1:]):
                    if np.linalg.norm(b - a) > SHORT:
                        z = max(heights[i], heights[j]) + ABOVE_FLOOR
                        found.append(np.array(((*a, z), (*b, z))))
    return found


def add(result: dict, point, normal) -> None:
    """Adds the borders to a plan's lines: {layer key: points (N, 3)}."""
    if normal[2] > -0.99 or not shown():
        return
    rooms, heights = [], []
    for space in tool.Ifc.get().by_type("IfcSpace"):
        obj = tool.Ifc.get_object(space)
        for outline in outline_at(obj, point, normal):
            rooms.append(outline)
            heights.append(bottom_of(obj))
    if len(rooms) > 1 and (lines := between(rooms, heights)):
        result[KEY] = np.concatenate(lines).astype(np.float32)
