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

"""What the pointer means in a drawing: the nearest corner or face of what is cut or seen there.

Everything is worked out on the paper: x to the right and y up in the drawing, in metres of the building."""

from __future__ import annotations

import re
import time
from typing import NamedTuple

import bpy
import ifcopenshell.util.element
import ifcopenshell.util.unit
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.cad2 import drawing_view, layer_colours
from bonsai.bim.module.model import fork_outer_first

STOREY = 3.0  # m
CORNER_PX, FACE_PX, AROUND_PX = 14.0, 11.0, 10.0
SLOW_RAY = 0.003  # s: in a large project one look down at what lies below takes much longer than this
MANY = 400  # faces: more than a wall with layers and windows has
MEETING = 0.2  # m: how far past the end of a face the corner with another one may be
STRAIGHT = 0.02  # sine: pieces of a face that go on in the same direction have no corner between them
JAMB = 0.06  # m: a corner of a wall this close to a door is the door's opening, and moves with the door
STUD = re.compile(r"regel|\bregl|\bstud", re.I)  # names of a wall's layers
NOT_MEASURED = ("IfcAnnotation", "IfcSpace", "IfcGrid", "IfcOpeningElement", "IfcVirtualElement")


class Place(NamedTuple):
    at: tuple[float, float]  # on the paper
    along: tuple[float, float] | None = None  # the direction of the face; None at a corner or in the open
    element: object = None  # what is measured; None in the open and in linked files
    found: bool = False


class Paper:
    """The drawing seen through its camera."""

    def __init__(self, context, camera: bpy.types.Object):
        self.camera = camera
        self.region, self.view = context.region, context.region_data
        self.matrix = np.array(camera.matrix_world)
        self.inverse = np.linalg.inv(self.matrix)
        self.point, self.normal = drawing_view.cut_plane(camera)
        self.depth = float((self.inverse @ np.append(self.point, 1.0))[2])
        self._cuts: dict[tuple, tuple[np.ndarray, np.ndarray]] = {}
        self.studs = False  # partitions are measured to their studs, not to the boards on them
        self._layers: dict[int, tuple | None] = {}
        self._symbols: list[tuple] | None = None
        self._symbol_boxes = np.zeros((0, 4))
        self.middle = False  # the next place is the middle of what is pointed at
        self.slow = False  # what lies below the cut is then only looked for where the pointer rests
        self._things, self._boxes = self._cut_through(context)
        self._levels = self._storeys()
        self.look()

    def look(self) -> bool:
        """How the paper lies in the window; it changes with every zoom."""
        seen = [
            location_3d_to_region_2d(self.region, self.view, Vector(self.world(p))) for p in ((0, 0), (1, 0), (0, 1))
        ]
        if None in seen:
            return False
        zero, right, up = (np.array(p) for p in seen)
        self.zero, self.to_px = zero, np.column_stack((right - zero, up - zero))
        self.px = float(np.linalg.norm(right - zero))  # pixels in a metre
        return self.px > 1e-6

    def world(self, at) -> np.ndarray:
        return (self.matrix @ np.array((at[0], at[1], self.depth, 1.0)))[:3]

    def flat(self, world) -> np.ndarray:
        """(N, 3) in the building to (N, 2) on the paper."""
        world = np.atleast_2d(np.asarray(world, float))
        return (world @ self.inverse[:3, :3].T + self.inverse[:3, 3])[:, :2]

    def on_paper(self, mouse) -> np.ndarray:
        return np.linalg.solve(self.to_px, np.asarray(mouse, float) - self.zero)

    def on_screen(self, at) -> np.ndarray:
        return self.zero + self.to_px @ np.asarray(at, float)

    # --- what is there ---------------------------------------------------------------------------------------

    def _cut_through(self, context) -> tuple[list[tuple], np.ndarray]:
        """Everything the drawing cuts, linked files too: (object, matrix, element), and where it is on the paper. A ray
        would often miss a wall: its underside lies exactly on the floor."""
        things, boxes = [], []
        for instance in context.evaluated_depsgraph_get().object_instances:
            obj = instance.object
            if obj.type != "MESH" or not instance.show_self:
                continue
            corners = np.array(obj.bound_box) @ (m := np.array(instance.matrix_world))[:3, :3].T + m[:3, 3]
            ahead = (corners - self.point) @ self.normal
            if ahead.min() > 0 or ahead.max() < 0:
                continue
            element = tool.Ifc.get_entity(obj.original)
            if element is None or not any(element.is_a(c) for c in NOT_MEASURED):
                flat = self.flat(corners)
                things.append((obj.original, instance.matrix_world.copy(), element))
                boxes.append((*flat.min(axis=0), *flat.max(axis=0)))
        return things, np.array(boxes).reshape(-1, 4)

    def _without_faces(self, depsgraph) -> list[tuple]:
        """Furniture and fittings drawn as lines only, which no ray can hit, as far as a storey below the cut; and the
        lines drawn by hand in this drawing, such as a wall that may be built later."""
        out = []
        group = tool.Drawing.get_drawing_group(tool.Ifc.get_entity(self.camera))
        by_hand = {e for e in tool.Drawing.get_group_elements(group) if _is_line(e)} if group else set()
        for instance in depsgraph.object_instances:
            obj = instance.object
            if obj.type != "MESH" or not instance.show_self or len(obj.data.polygons) or not len(obj.data.edges):
                continue
            element = tool.Ifc.get_entity(obj.original)
            matrix = instance.matrix_world.copy()
            if element in by_hand:
                out.append((obj.original, matrix, element))
                continue
            if element is None or any(element.is_a(c) for c in NOT_MEASURED):
                continue
            ahead = (np.array(matrix @ Vector(obj.bound_box[0])) - self.point) @ self.normal
            if -0.01 < ahead < STOREY:
                out.append((obj.original, matrix, element))
        return out

    def _symbols_here(self, here, depsgraph) -> list[tuple]:
        """The lines of the furniture and fittings at the pointer that are drawn as lines only."""
        if self._symbols is None:
            self._symbols = self._without_faces(depsgraph)
            boxes = []
            for obj, matrix, _element in self._symbols:
                m = np.array(matrix)
                flat = self.flat(np.array(obj.bound_box) @ m[:3, :3].T + m[:3, 3])
                boxes.append((*flat.min(axis=0), *flat.max(axis=0)))
            self._symbol_boxes = np.array(boxes).reshape(-1, 4)
        near, (x0, y0, x1, y1) = CORNER_PX / self.px, self._symbol_boxes.T
        inside = (x0 < here[0] + near) & (x1 > here[0] - near) & (y0 < here[1] + near) & (y1 > here[1] - near)
        out = []
        for i in np.flatnonzero(inside):
            obj, matrix, element = self._symbols[i]
            key = (obj.name_full, tuple(round(v, 5) for row in matrix for v in row))
            if (known := self._cuts.get(key)) is None:
                mesh = obj.data
                co = np.empty(len(mesh.vertices) * 3, np.float32)
                edges = np.empty(len(mesh.edges) * 2, np.int32)
                mesh.vertices.foreach_get("co", co)
                mesh.edges.foreach_get("vertices", edges)
                m = np.array(matrix)
                pieces = self.flat(co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3])[edges].reshape(-1, 2, 2)
                pieces = pieces[np.linalg.norm(pieces[:, 1] - pieces[:, 0], axis=1) > 1e-4]
                known = self._cuts[key] = pieces, _corners(pieces)
            out.append((1, element, known, obj, matrix))
        return out

    def _storeys(self) -> list[tuple]:
        """In a section or elevation the storeys' levels are lines right across the paper."""
        if abs(self.matrix[2, 2]) > 0.01 or tool.Ifc.get() is None:
            return []
        out, wide = [], tool.Drawing.get_camera_props(self.camera.data).width
        for storey in tool.Ifc.get().by_type("IfcBuildingStorey"):
            if (obj := tool.Ifc.get_object(storey)) is not None:
                y = float(self.flat((*self.point[:2], obj.matrix_world.translation.z))[0][1])
                out.append((2, storey, (np.array([[[-wide / 2, y], [wide / 2, y]]]), np.zeros((0, 2))), None, None))
        return out

    def _cut_here(self, here) -> list[tuple]:
        near, (x0, y0, x1, y1) = CORNER_PX / self.px, self._boxes.T
        inside = (x0 < here[0] + near) & (x1 > here[0] - near) & (y0 < here[1] + near) & (y1 > here[1] - near)
        return [self._things[i] for i in np.flatnonzero(inside)]

    def _cut(self, obj, matrix, depsgraph) -> tuple[np.ndarray, np.ndarray]:
        """(pieces (N, 2, 2), corners (M, 2)) of the outline where the drawing cuts the object."""
        key = (obj.name_full, tuple(round(v, 5) for row in matrix for v in row))
        if (known := self._cuts.get(key)) is not None:
            return known
        pieces, corners = np.zeros((0, 2, 2)), np.zeros((0, 2))
        mesh = obj.evaluated_get(depsgraph).data
        if isinstance(mesh, bpy.types.Mesh) and len(mesh.polygons):
            co, triangles, _polygons = drawing_view._mesh_arrays(mesh)
            found, _ = drawing_view.slice_mesh(co, triangles, np.array(matrix), self.point, self.normal)
            if len(found):
                pieces = self.flat(found.reshape(-1, 3)).reshape(-1, 2, 2)
                pieces = pieces[np.linalg.norm(pieces[:, 1] - pieces[:, 0], axis=1) > 1e-4]
                corners = _corners(pieces)
        self._cuts[key] = pieces, corners
        return pieces, corners

    def _stud_faces(self, element) -> tuple | None:
        """(axis across the wall, where the layers with studs begin and end) in the wall's own coordinates."""
        if (key := element.id()) not in self._layers:
            self._layers[key] = None
            external = ifcopenshell.util.element.get_pset(element, "Pset_WallCommon", "IsExternal")
            if element.is_a("IfcWall") and not external:  # an outer wall is measured to its finished inside
                unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
                axis, layers = layer_colours.layers_of(element, unit)
                names = {i: tool.Ifc.get().by_id(i).Name or "" for *_, i in layers if i}
                faces = {round(v, 5) for low, high, i in layers if STUD.search(names.get(i, "")) for v in (low, high)}
                if faces and all(map(np.isfinite, faces)):
                    self._layers[key] = axis, np.array(sorted(faces))
        return self._layers[key]

    def _to_studs(self, element, matrix, some: tuple[np.ndarray, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
        """Of a partition only the faces of its studs, its ends and its openings. Its mesh is usually one body without
        its layers: each face of it is then moved in to the studs behind it."""
        if not self.studs or element is None or (wanted := self._stud_faces(element)) is None:
            return some
        axis, faces = wanted
        inverse = np.linalg.inv(np.array(matrix))[axis]

        def across(points: np.ndarray) -> np.ndarray:
            flat = points.reshape(-1, 2)
            world = np.column_stack((flat, np.full(len(flat), self.depth), np.ones(len(flat)))) @ self.matrix.T
            return (world @ inverse).reshape(points.shape[:-1])

        def moved_in(points: np.ndarray, v: np.ndarray) -> np.ndarray:
            """points (N, ..., 2) that lie at v (N,): a copy at every face of studs on their side of the wall."""
            if not len(points):
                return points
            low, high = v.min(), v.max()
            out = []
            for face in faces:
                side = low if face - low < high - face else high
                those = np.abs(v - face) < 0.0006
                if not those.any():
                    those = np.abs(v - side) < 0.0006
                step = way * (face - v[those])[:, None]
                out.append(points[those] + step.reshape(-1, *(1,) * (points.ndim - 2), 2))
            return np.concatenate(out)

        way = self.inverse[:2, :3] @ np.array(matrix)[:3, axis]
        pieces, corners = some
        if len(pieces):
            v = across(pieces)
            along = np.abs(v[:, 1] - v[:, 0]) < 0.0005
            pieces = np.concatenate((pieces[~along], moved_in(pieces[along], v[along, 0])))
        if len(corners):
            corners = moved_in(corners, across(corners))
        return pieces, corners

    def _hits(self, context, depsgraph, mouse) -> list[tuple]:
        ways = [(0, 0)] + [(AROUND_PX * x, AROUND_PX * y) for x, y in ((1, 0), (0, 1), (-1, 0), (0, -1), (0.7, 0.7), (-0.7, 0.7), (-0.7, -0.7), (0.7, -0.7))]  # fmt: skip
        out, seen, direction = [], set(), Vector(self.normal)
        for x, y in ways:
            if self.slow and (x or y):
                break
            started = time.perf_counter()
            origin = Vector(self.world(self.on_paper((mouse[0] + x, mouse[1] + y))))
            hit, _at, _normal, face, obj, matrix = tool.Raycast.visible_ray_cast(context, depsgraph, origin, direction)
            self.slow = self.slow or time.perf_counter() - started > SLOW_RAY
            if not hit or obj is None:
                continue
            key = (obj.name_full, face, tuple(round(v, 4) for v in matrix.translation))
            if key in seen:
                continue
            seen.add(key)
            element = tool.Ifc.get_entity(obj.original)
            if element is None or not any(element.is_a(c) for c in NOT_MEASURED):
                out.append((obj, matrix.copy(), face, element))
        return out

    def place(self, context, mouse, moving: bool = False) -> Place:
        depsgraph = context.evaluated_depsgraph_get()
        here = self.on_paper(mouse)
        if self.middle:
            return self._middle(here, self._cut_here(here), context, depsgraph, mouse)
        there = [(0, e, self._to_studs(e, m, self._cut(o, m, depsgraph)), o, m) for o, m, e in self._cut_here(here)]
        there += self._symbols_here(here, depsgraph)
        best = self._nearest(here, there)
        if best is None or not self.slow:  # what is cut is nearly always what is measured, and is found at once
            if not (moving and self.slow):
                there += [(1, e, self._to_studs(e, m, self._seen(o, m, face, depsgraph)), o, m) for o, m, face, e in self._hits(context, depsgraph, mouse)]  # fmt: skip
                best = self._nearest(here, there)
        if best is None:  # what is built goes first: a floor's top is usually at the same place
            best = self._nearest(here, self._levels)
        if best is None:
            return Place(tuple(here))
        return best._replace(element=self._opening(best))

    def _middle(self, here, cut: list[tuple], context, depsgraph, mouse) -> Place:
        """The middle of the smallest thing under the pointer: of a window, not of the wall it is in."""
        below = [(o, m, e) for o, m, _face, e in self._hits(context, depsgraph, mouse)]
        self._symbols_here(here, depsgraph)
        best, near = (np.inf, Place(tuple(here))), np.full(2, CORNER_PX / self.px)
        for obj, matrix, element in [*cut, *below, *self._symbols]:
            box = np.array(obj.bound_box)
            m = np.array(matrix)
            corners = self.flat(box @ m[:3, :3].T + m[:3, 3])
            low, high = corners.min(axis=0), corners.max(axis=0)
            size = float(np.prod(high - low))
            if size < best[0] and (here > low - near).all() and (here < high + near).all():
                best = size, Place(tuple(corners.mean(axis=0)), None, element, True)
        return best[1]

    def _nearest(self, here, there: list[tuple]) -> Place | None:
        corner = (CORNER_PX / self.px, None)
        faces: list[tuple[float, Place]] = []
        for rank, element, (some, points), obj, matrix in there:
            behind = rank * 3 / self.px  # what is cut counts before what lies below
            if len(points):
                far = np.linalg.norm(points - here, axis=1)
                i = self._outermost(obj, matrix, element, points, far)
                if far[i] + behind < corner[0]:
                    corner = far[i] + behind, Place(tuple(points[i]), None, element, True)
            if len(some):
                way = some[:, 1] - some[:, 0]
                long = np.maximum((way**2).sum(axis=1), 1e-12)
                part = np.clip(((here - some[:, 0]) * way).sum(axis=1) / long, 0, 1)
                foot = some[:, 0] + way * part[:, None]
                far = np.linalg.norm(foot - here, axis=1)
                i = self._outermost(obj, matrix, element, foot, far)
                if far[i] + behind < FACE_PX / self.px:
                    faces.append(
                        (far[i] + behind, Place(tuple(foot[i]), tuple(way[i] / long[i] ** 0.5), element, True))
                    )
        meeting = self._meeting(here, there)
        if meeting is not None and meeting[0] < corner[0] - 1 / self.px:  # a corner that is built goes first
            return meeting[1]
        return corner[1] or (min(faces, key=lambda f: f[0])[1] if faces else None)

    def _meeting(self, here, there: list[tuple]) -> tuple[float, Place] | None:
        """(how far away, the place): the corner where the faces of two things would meet, when neither has a corner
        there: the studs of two partitions inside their boards, or a concrete wall that goes on into the facade."""
        near = CORNER_PX / self.px
        lines = []
        for rank, element, (some, _points), obj, _matrix in there:
            if rank or not len(some):
                continue
            way = some[:, 1] - some[:, 0]
            long = np.linalg.norm(way, axis=1)
            some, way, long = some[long > 0.02], way[long > 0.02], long[long > 0.02]
            way = way / long[:, None]
            off = here - some[:, 0]
            along = (off * way).sum(axis=1)
            aside = np.abs(off[:, 0] * way[:, 1] - off[:, 1] * way[:, 0])
            for i in np.flatnonzero((aside < near) & (along > -MEETING) & (along < long + MEETING)):
                lines.append((some[i, 0], way[i], long[i], obj, element))
        best = None
        for i, (p, u, _l, obj, element) in enumerate(lines):
            for q, v, _m, other, its_element in lines[:i]:
                cross = u[0] * v[1] - u[1] * v[0]
                if obj == other and element == its_element or abs(cross) < 0.17:  # less than 10 degrees
                    continue
                r = q - p
                at = p + u * ((r[0] * v[1] - r[1] * v[0]) / cross)
                far = float(np.linalg.norm(at - here))
                if far < near and (best is None or far < best[0]):
                    best = far, Place(tuple(at), None, element if element is not None else its_element, True)
        return best

    def _outermost(self, obj, matrix, element, points: np.ndarray, far: np.ndarray) -> int:
        """The nearest one, or one nearly as near on the outside: plaster is a pixel thick, and the dimension of a wall
        was then 10 mm short."""
        nearest = int(np.argmin(far))
        if obj is None or element is not None and not (element.is_a("IfcWall") or element.is_a("IfcSlab")):
            return nearest
        if self.studs and element is not None and self._stud_faces(element) is not None:
            return nearest  # every face of its studs is one that is measured
        close = fork_outer_first.TOO_CLOSE / self.px
        if far[nearest] > CORNER_PX / self.px:  # too far away to be chosen at all
            return nearest
        near = np.flatnonzero(far < far[nearest] + close)
        near = near[np.linalg.norm(points[near] - points[nearest], axis=1) < close]
        if len(near) < 2:
            return nearest
        flat = np.column_stack((points[near], np.full(len(near), self.depth)))
        outside = fork_outer_first.sides(obj, flat @ self.matrix[:3, :3].T + self.matrix[:3, 3], matrix)
        return int(near[np.lexsort((far[near], -outside))[0]])

    def _seen(self, obj, matrix, face: int, depsgraph) -> tuple[np.ndarray, np.ndarray]:
        """The outline of the face that was hit, below the cut. Of a wall also the other layers' faces beside it."""
        mesh = obj.evaluated_get(depsgraph).data
        if not isinstance(mesh, bpy.types.Mesh) or not 0 <= face < len(mesh.polygons):
            return np.zeros((0, 2, 2)), np.zeros((0, 2))
        hit, those = mesh.polygons[face], [face]
        element = tool.Ifc.get_entity(obj.original)
        if len(mesh.polygons) < MANY and (element is None or element.is_a("IfcWall") or element.is_a("IfcSlab")):
            normal, far = hit.normal, hit.normal.dot(hit.center)
            those = [p.index for p in mesh.polygons if p.normal.dot(normal) > 0.9999 and abs(normal.dot(p.center) - far) < 1e-4]  # fmt: skip
        found = [self._outline(mesh, matrix, i) for i in those]
        return np.concatenate([f[0] for f in found]), np.concatenate([f[1] for f in found])

    def _outline(self, mesh, matrix, face: int) -> tuple[np.ndarray, np.ndarray]:
        points = self.flat([matrix @ mesh.vertices[i].co for i in mesh.polygons[face].vertices])
        pieces = np.stack((points, np.roll(points, -1, axis=0)), axis=1)
        long = np.linalg.norm(pieces[:, 1] - pieces[:, 0], axis=1)
        if len(points) == 3:  # half of a rectangle: its longest side is no edge that one sees
            pieces, long = np.delete(pieces, int(np.argmax(long)), axis=0), np.delete(long, int(np.argmax(long)))
        return pieces[long > 1e-4], points

    def _opening(self, place: Place):
        """The door or window, when it is its opening in the wall that is pointed at: that is what can be moved."""
        element = place.element
        if element is None:
            return None
        for rel in getattr(element, "HasOpenings", None) or ():
            for fills in rel.RelatedOpeningElement.HasFillings or ():
                obj = tool.Ifc.get_object(fills.RelatedBuildingElement)
                if obj is None or not obj.data:
                    continue
                inverse = obj.matrix_world.inverted()
                at = inverse @ Vector(self.world(place.at))
                low, high = Vector(obj.bound_box[0]), Vector(obj.bound_box[6])
                thick = max(high.y - low.y, 0.5)  # the wall can be thicker than the door
                if not (low.x - JAMB <= at.x <= high.x + JAMB and low.y - thick <= at.y <= high.y + thick):
                    continue
                if place.along is not None:  # the face of the wall beside the door is the wall's own
                    way = inverse.to_3x3() @ Vector(self.matrix[:3, :2] @ np.array(place.along))
                    if abs(way.normalized().x) > 0.5:
                        continue
                return fills.RelatedBuildingElement
        return element


def _is_line(element) -> bool:
    return element.is_a("IfcAnnotation") and element.ObjectType == "LINEWORK"


def _corners(pieces: np.ndarray) -> np.ndarray:
    """Ends where the outline turns: a straight face is cut in several pieces."""
    ways = pieces[:, 1] - pieces[:, 0]
    ways = ways / np.linalg.norm(ways, axis=1)[:, None]
    ends = np.concatenate((pieces[:, 0], pieces[:, 1]))
    ways = np.concatenate((ways, ways))
    met: dict[tuple, list[int]] = {}
    for i, key in enumerate(map(tuple, np.round(ends, 4).tolist())):
        met.setdefault(key, []).append(i)
    out = []
    for those in met.values():
        first = ways[those[0]]
        if len(those) == 1 or any(abs(first[0] * ways[i][1] - first[1] * ways[i][0]) > STRAIGHT for i in those[1:]):
            out.append(ends[those[0]])
    return np.array(out).reshape(-1, 2)
