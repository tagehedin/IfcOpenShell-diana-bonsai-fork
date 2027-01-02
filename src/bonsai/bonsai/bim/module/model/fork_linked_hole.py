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
"""A door or a window in a hole of a wall that belongs to a linked file, such as a structural engineer's concrete wall
(fork, 2027-01-02). The hole is there already, so nothing is cut: the door is put between its two edges and as deep in
the wall as in one of our own. Before, it could only be placed loose, with Ctrl, and had to be turned by hand."""

from __future__ import annotations

import math

import bpy
import numpy as np
from bpy_extras.view3d_utils import region_2d_to_origin_3d, region_2d_to_vector_3d
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

import bonsai.tool as tool

HEIGHTS = (1.0, 1.6, 0.3)  # m above the storey where the edges are looked for: a door, a high window, a low one
WIDEST, THICKEST, THINNEST = 6.0, 0.8, 0.04  # m: what is no hole in a wall but a room between two
BESIDE = 0.15  # m: one may point this far outside the wall's face
MIDDLE = 0.03  # m: this close to the middle of the hole it stands in the middle
SAME = 0.006  # m: both edges go equally far through the wall

aimed: Matrix | None = None  # where the next one goes: for the preview, and for add_occurrence


def is_for(relating_type) -> bool:
    return relating_type.is_a() in ("IfcDoorType", "IfcWindowType", "IfcDoorStyle", "IfcWindowStyle")


def pointed_at(context, event) -> Vector | None:
    """The place on the storey's level under the mouse."""
    region, view, mouse = context.region, context.region_data, (event.mouse_region_x, event.mouse_region_y)
    if view is None:
        return None
    origin, way = region_2d_to_origin_3d(region, view, mouse), region_2d_to_vector_3d(region, view, mouse)
    if abs(way.z) < 1e-4:
        return None
    far = (tool.Root.get_default_container_elevation() - origin.z) / way.z
    return origin + way * far


class Walls:
    """The walls of the linked files round a height, as one thing to look through holes of. Asking Blender's whole
    scene took 300 ms for every move of the mouse in a furnished building."""

    def __init__(self, level: float):
        from bonsai.bim.module.rooms import linked, operator

        zero = Vector(operator.ifc_to_blender(0.0, 0.0, 0.0))
        level -= zero.z  # the shapes are in the coordinates of the file
        points, faces = [], []
        for data in linked.shapes(level, ("IfcWall",)).values():
            if data["bottom_z"] < level + max(HEIGHTS) and data["top_z"] > level:
                first = sum(map(len, points))
                points.append(data["verts"])
                faces.append(data["faces"] + first)
        self.tree = None
        if points:
            turn = [Vector(operator.ifc_to_blender(*axis)) - zero for axis in np.eye(3).tolist()]
            there = np.concatenate(points) @ np.array(turn) + np.array(zero)
            self.tree = BVHTree.FromPolygons(there.tolist(), np.concatenate(faces).tolist())

    def cast(self, start: Vector, way: Vector, distance: float) -> tuple[Vector, Vector] | None:
        place, normal, _index, _far = self.tree.ray_cast(start, way, distance) if self.tree else (None,) * 4
        return None if place is None else (place, normal)


_walls: tuple | None = None  # (what they were read for, Walls)


def _walls_now(level: float) -> Walls:
    global _walls
    links = tool.Project.get_project_props().links
    key = (round(level, 4), tuple((link.name, link.is_loaded) for link in links))
    if _walls is None or _walls[0] != key:
        _walls = (key, Walls(level))
    return _walls[1]


def forget() -> None:
    """The tool is put down: a link may be loaded again or moved before the next time."""
    global aimed, _walls
    aimed = _walls = None


def _through(faces, place: Vector, normal: Vector, across: Vector) -> tuple[float, float]:
    """How far the edge of a hole goes through the wall, both ways from a place on it."""

    def is_there(s: float) -> bool:
        found = faces.cast(place + normal * 0.01 + across * s, -normal, 0.02)
        return found is not None and abs(found[1].dot(normal)) > 0.99

    ends = []
    for sense in (-1, 1):
        inside, outside = 0.0, None
        while outside is None and inside < THICKEST:
            if is_there(sense * (inside + 0.02)):
                inside += 0.02
            else:
                outside = inside + 0.02
        while outside is not None and outside - inside > 2e-4:
            middle = (inside + outside) / 2
            inside, outside = (middle, outside) if is_there(sense * middle) else (inside, middle)
        ends.append(sense * inside)
    return ends[0], ends[1]


def find(faces, point: Vector):
    """The hole at a place on the floor: a WallFrame with X from one edge to the other and Y through the wall."""
    from bonsai.bim.module.model.fill_rehost import WallFrame

    best = None
    for up in HEIGHTS:
        here, seen = point + Vector((0.0, 0.0, up)), []
        for i in range(24):
            way = Vector((math.cos(i * math.pi / 12), math.sin(i * math.pi / 12), 0.0))
            if (found := faces.cast(here, way, WIDEST)) is None:
                continue
            place, normal = found
            if abs(normal.z) > 0.05 or normal.dot(way) > -0.05:
                continue
            normal = Vector((normal.x, normal.y, 0.0)).normalized()
            if any(normal.dot(n) > 0.999 and abs((place - p).dot(n)) < 0.002 for p, n in seen):
                continue
            seen.append((place, normal))
            across = Vector((-normal.y, normal.x, 0.0))
            low, high = _through(faces, place, normal, across)
            if not THINNEST <= high - low <= THICKEST:
                continue
            middle = place + across * (low + high) / 2
            other = faces.cast(middle + normal * 0.005, normal, WIDEST)
            if other is None or other[1].dot(normal) > -0.99:
                continue
            width = (other[0] - middle).dot(normal)
            far = _through(faces, other[0], -normal, across)
            half = (high - low) / 2 - SAME
            if far[0] > -half or far[1] < half:  # it may go further: a wall that crosses right beside the hole
                continue
            out = abs((here - middle).dot(across)) - (high - low) / 2
            if out > BESIDE or not 0.0 <= (here - middle).dot(normal) <= width:
                continue
            if best is None or out < best[0] - 1e-4:
                best = (out, middle, normal, across, width, high - low)
        if best is not None:
            break
    if best is None:
        return None
    _out, middle, along, across, width, thick = best
    down = faces.cast(middle + along * (width / 2), Vector((0.0, 0.0, -1.0)), up + 0.1)
    floor = down[0].z if down is not None and down[0].z > point.z + 0.05 else point.z
    matrix = Matrix((along, across, Vector((0.0, 0.0, 1.0)))).transposed().to_4x4()
    matrix.translation = Vector((middle.x, middle.y, floor))
    return WallFrame(None, matrix, matrix.inverted(), -thick / 2, thick / 2, 0.0, width, 0.0, 2.0)


def aim(context, point: Vector, element_type, type_obj) -> tuple[Matrix, tuple[str, ...]] | None:
    """Where the door or window comes, and the words for the label at the mouse."""
    from bonsai.bim.module.cabinets import linked
    from bonsai.bim.module.model import fill_inset, fork_fill_place

    if type_obj is None or not linked.any_loaded():
        return None
    frame = find(_walls_now(point.z), point)
    if frame is None:
        return None
    local = frame.inverse @ point
    low, high = fork_fill_place.hole(element_type, type_obj)
    turned = fork_fill_place.turned(frame, local)
    if turned:
        low, high = -high, -low

    def within(x: float, left: float, right: float) -> float:
        middle = (left + right - low - high) / 2
        if abs(x - middle) < MIDDLE or high - low >= right - left:
            return middle
        return min(max(x, left - low), right - high)

    x, words = fork_fill_place.place(context, frame, local, element_type, type_obj, within)
    words = tuple(w.replace("To start", "To edge").replace("To end", "To edge") for w in words)
    if high - low > frame.x1 + 0.005:
        words = (*(w for w in words if w != "Outside the wall"), "Wider than the hole")
    matrix = frame.matrix @ Matrix.Translation((x, frame.side_y if turned else frame.base_y, 0.0))
    if turned:
        matrix = matrix @ Matrix.Rotation(math.pi, 4, "Z")
    props = tool.Model.get_model_props()
    if props.own_inset:  # the typed depth in the wall
        front = fill_inset.frame_front_local_y(element_type) or 0.0
        matrix = matrix @ Matrix.Translation((0.0, props.own_inset_value - front, 0.0))
    return matrix, words


def stand_new(obj: bpy.types.Object) -> None:
    """Called for a new object before it is written to the file, and again when its height has been set."""
    if aimed is not None:
        obj.matrix_world = aimed
