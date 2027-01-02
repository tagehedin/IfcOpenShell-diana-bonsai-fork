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
the wall as in one of our own. Before, it could only be placed loose, with Ctrl, and had to be turned by hand.

Which hole is read from the wall that is pointed at: all its holes are worked out from its shape, once, and the one the
pointer is in is taken, else the nearest in that wall. So a small window high up is found too."""

from __future__ import annotations

import math
from dataclasses import dataclass

import bpy
import numpy as np
from bpy_extras.view3d_utils import region_2d_to_origin_3d, region_2d_to_vector_3d
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

import bonsai.tool as tool

HEIGHTS = (1.0, 1.6, 0.3)  # m above the storey, where a gap between two walls is looked for: that is in no wall's shape
HIGHEST = 3.0  # m above the storey: what begins higher belongs to the next one
SMALLEST = 0.1  # m, a side of a hole. Smaller ones are for pipes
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


@dataclass
class Hole:
    """A hole in the shape of one wall: a rectangle round it, upright, half way through the wall."""

    middle: Vector
    along: Vector
    across: Vector
    width: float
    height: float
    thick: float

    def in_it(self, place: Vector) -> tuple[float, float]:
        """How far outside the rectangle a place on the wall is, and how far from its middle."""
        u, v = abs((place - self.middle).dot(self.along)), abs(place.z - self.middle.z)
        return math.hypot(max(u - self.width / 2, 0.0), max(v - self.height / 2, 0.0)), math.hypot(u, v)


def holes_of(points: np.ndarray, faces: np.ndarray) -> list[Hole]:
    """The holes of a straight wall: what is missing in its largest side, also at its foot, as under a door."""
    import shapely

    a, b, c = (points[faces[:, i]] for i in range(3))
    normals = np.cross(b - a, c - a)
    areas = np.linalg.norm(normals, axis=1)
    upright = (areas > 1e-9) & (np.abs(normals[:, 2]) < 0.05 * np.maximum(areas, 1e-12))
    if not upright.any():
        return []
    normals = normals[upright] / areas[upright, None]
    a, b, c, areas = a[upright], b[upright], c[upright], areas[upright]
    # The side: the triangles in one plane with the largest area together
    keys = np.c_[normals[:, :2].round(2) + 0.0, np.einsum("ij,ij->i", a, normals).round(2)]
    _planes, which = np.unique(keys, axis=0, return_inverse=True)
    which = which.ravel()
    side = which == np.bincount(which, areas).argmax()
    across = np.average(normals[side], axis=0, weights=areas[side])
    across[2] = 0.0
    across /= np.linalg.norm(across)
    along = np.array((-across[1], across[0], 0.0))
    flat = np.stack([np.stack((p[side] @ along, p[side][:, 2]), axis=1) for p in (a, b, c)], axis=1)
    face = shapely.union_all(shapely.buffer(shapely.polygons(flat), 1e-4, join_style="mitre"))
    near = float(a[side][0] @ across)
    through = points @ across
    far = float(through.min()) if near - through.min() > through.max() - near else float(through.max())
    thick, half_way = abs(near - far), (near + far) / 2
    if not THINNEST <= thick <= THICKEST:
        return []
    found = []
    for piece in shapely.get_parts(face.convex_hull.difference(face)):
        u0, v0, u1, v1 = piece.bounds
        if min(u1 - u0, v1 - v0) < SMALLEST or u1 - u0 > WIDEST:
            continue
        middle = along * (u0 + u1) / 2 + across * half_way + np.array((0.0, 0.0, (v0 + v1) / 2))
        found.append(Hole(Vector(middle), Vector(along), Vector(across), u1 - u0, v1 - v0, thick))
    return found


class Walls:
    """The walls of the linked files round a height, as one thing to look through holes of. Asking Blender's whole
    scene took 300 ms for every move of the mouse in a furnished building."""

    def __init__(self, level: float):
        from bonsai.bim.module.rooms import linked, operator

        zero = Vector(operator.ifc_to_blender(0.0, 0.0, 0.0))
        level -= zero.z  # the shapes are in the coordinates of the file
        self.level, self.shapes = level + zero.z, []
        turn = np.array([Vector(operator.ifc_to_blender(*axis)) - zero for axis in np.eye(3).tolist()])
        for data in linked.shapes(level, ("IfcWall",)).values():
            if data["bottom_z"] < level + HIGHEST and data["top_z"] > level:
                self.shapes.append((data["verts"] @ turn + np.array(zero), data["faces"]))
        self.tree, self._holes = None, {}
        if self.shapes:
            firsts = np.cumsum([0, *(len(points) for points, _faces in self.shapes)])
            points = np.concatenate([points for points, _faces in self.shapes])
            faces = np.concatenate([faces + first for (_points, faces), first in zip(self.shapes, firsts)])
            self.tree = BVHTree.FromPolygons(points.tolist(), faces.tolist())
            self.low = np.array([points.min(axis=0) for points, _faces in self.shapes]) - BESIDE
            self.high = np.array([points.max(axis=0) for points, _faces in self.shapes]) + BESIDE

    def holes(self, index: int) -> list[Hole]:
        """Those of one wall that begin on this storey."""
        if index not in self._holes:
            found = holes_of(*self.shapes[index])
            low, high = self.level, self.level + HIGHEST
            self._holes[index] = [
                h for h in found if h.middle.z - h.height / 2 < high and h.middle.z + h.height / 2 > low + 0.05
            ]
        return self._holes[index]

    def crossed(self, origin: Vector, way: Vector) -> list[int]:
        """The walls whose boxes a line of sight goes through."""
        if self.tree is None:
            return []
        start, step = np.array(origin), np.array(way)
        step = np.where(np.abs(step) < 1e-9, 1e-9, step)
        a, b = (self.low - start) / step, (self.high - start) / step
        enters, leaves = np.minimum(a, b).max(axis=1), np.maximum(a, b).min(axis=1)
        return np.nonzero(leaves >= np.maximum(enters, 0.0))[0].tolist()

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


def find(faces, point: Vector, heights: tuple = HEIGHTS, along: Vector | None = None):
    """The hole at a place on the floor: a WallFrame with X from one edge to the other and Y through the wall. along: the
    way of the wall, when it is known."""
    from bonsai.bim.module.model.fill_rehost import WallFrame

    best = None
    ways = [Vector((math.cos(i * math.pi / 12), math.sin(i * math.pi / 12), 0.0)) for i in range(24)]
    if along is not None:
        ways = [along, -along]
    for up in heights:
        here, seen = point + Vector((0.0, 0.0, up)), []
        for way in ways:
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


def _is_open(faces, hole: Hole) -> bool:
    """Nothing in it: a niche has a back."""
    way, far = hole.across, hole.thick / 2 + 0.01
    return faces.cast(hole.middle, way, far) is None and faces.cast(hole.middle, -way, far) is None


def _frame(walls: Walls, hole: Hole):
    """The hole as a WallFrame. None when it is no hole that goes through, with an edge on both sides."""
    if not _is_open(walls, hole):
        return None
    foot = Vector((hole.middle.x, hole.middle.y, walls.level))
    return find(walls, foot, (hole.middle.z - walls.level,), hole.along)


def _seen_from_above(walls: Walls, point: Vector):
    """In a plan: the hole above or below the place. Of several above each other the one at a door's height."""
    found = []
    for index in walls.crossed(Vector((point.x, point.y, walls.level - 100.0)), Vector((0.0, 0.0, 1.0))):
        for hole in walls.holes(index):
            there = point - hole.middle
            beside = abs(there.dot(hole.across)) - hole.thick / 2
            if beside > BESIDE or abs(there.dot(hole.along)) > hole.width / 2:
                continue
            away = max(abs(walls.level + HEIGHTS[0] - hole.middle.z) - hole.height / 2, 0.0)
            found.append((away, max(beside, 0.0), hole))
    return next(((f, point) for *_far, h in sorted(found, key=lambda x: x[:2]) if (f := _frame(walls, h))), None)


def _seen_from_the_side(walls: Walls, origin: Vector, way: Vector):
    """The hole one looks through, else the nearest one in the wall that is pointed at, and the place on the wall."""
    stop = walls.cast(origin, way, 1e4)
    blocked = (stop[0] - origin).length if stop is not None else 1e4
    through, near = [], []
    for index in walls.crossed(origin, way):
        for hole in walls.holes(index):
            slant = way.dot(hole.across)
            if abs(slant) < 0.02:
                continue
            face = hole.middle - hole.across * math.copysign(hole.thick / 2, slant)  # the one on our side
            far = (face - origin).dot(hole.across) / slant
            if far <= 0.0 or far > blocked + 0.01:
                continue  # behind another wall
            place = origin + way * far
            outside, off = hole.in_it(place)
            if outside < 1e-4:
                through.append((far, off, hole, place))
            elif stop is not None and abs(far - blocked) < 0.01:
                near.append((outside, off, hole, place))
    for *_far, hole, place in sorted(through, key=lambda x: x[:2]) + sorted(near, key=lambda x: x[:2]):
        if (frame := _frame(walls, hole)) is not None:
            return frame, place
    return None


STEEP = 0.94  # the line of sight's way down (70 degrees): from here on one looks at the floor, not at a wall


def _pointed_hole(context, event):
    """(frame, the place pointed at) of the hole under the mouse."""
    region, view = context.region, context.region_data
    if view is None:
        return None
    level = tool.Root.get_default_container_elevation()
    walls, point = _walls_now(level), pointed_at(context, event)
    mouse = (event.mouse_region_x, event.mouse_region_y)
    way = region_2d_to_vector_3d(region, view, mouse).normalized()
    found = None
    if abs(way.z) < STEEP:
        origin = region_2d_to_origin_3d(region, view, mouse)
        if view.view_perspective != "PERSP":  # Blender lets it begin in the middle of the model
            origin = origin - way * 1000.0
        found = _seen_from_the_side(walls, origin, way)
    elif point is not None:
        found = _seen_from_above(walls, point)
    if found is None and point is not None and (frame := find(walls, point)) is not None:
        found = frame, point
    return found


def aim(context, event, element_type, type_obj) -> tuple[Matrix, tuple[str, ...]] | None:
    """Where the door or window comes, and the words for the label at the mouse."""
    from bonsai.bim.module.cabinets import linked
    from bonsai.bim.module.model import fill_inset, fork_fill_place

    if type_obj is None or not linked.any_loaded():
        return None
    if (found := _pointed_hole(context, event)) is None:
        return None
    frame, point = found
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
    is_door = "Door" in element_type.is_a()
    if props.own_rl1 if is_door else props.own_rl2:  # a typed level goes before the bottom of the hole
        matrix.translation.z = tool.Root.get_default_container_elevation() + (props.rl1 if is_door else props.rl2)
    if props.own_inset:  # the typed depth in the wall
        front = fill_inset.frame_front_local_y(element_type) or 0.0
        matrix = matrix @ Matrix.Translation((0.0, props.own_inset_value - front, 0.0))
    return matrix, words


def stand_new(obj: bpy.types.Object) -> None:
    """Called for a new object before it is written to the file, and again when its height has been set."""
    if aimed is not None:
        obj.matrix_world = aimed
