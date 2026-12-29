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
"""What stands with its back against a wall, such as a toilet or a wash basin, turns itself that way when it is placed
near one, and stands on the wall's face. R turns it a quarter. Upstream gave every type the same direction (fork)."""

import math

import bpy
import numpy as np
from mathutils import Matrix, Vector

import bonsai.tool as tool

CLASSES = (
    "IfcSanitaryTerminalType",
    "IfcFurnishingElementType",  # furniture too
    "IfcElectricApplianceType",
    "IfcSpaceHeaterType",
)
REACH = 0.25  # m from the wall's face, on both sides of it
CLOSE = 0.02  # m: with Ctrl or typed the place is exact, and only a wall that is right there turns it
HEIGHTS = (1.2, 0.3)  # above the point: under a window, and beside a low wall
ORIGIN_IS_BACK = 0.05  # m: pipes and the like may reach this far into the wall

aimed: Matrix | None = None  # where the next one goes: for the preview, and for add_occurrence


def is_for(relating_type) -> bool:
    return relating_type is not None and any(relating_type.is_a(c) for c in CLASSES)


class Aim:
    """Made when the tool starts: the walls that are seen then."""

    def __init__(self) -> None:
        from bonsai.bim.module.cabinets import operator as cabinets

        self.quarters = 0
        self.walls, boxes = [], []
        for ifc_class in cabinets.WALLS:
            for element in tool.Ifc.get().by_type(ifc_class):
                obj = tool.Ifc.get_object(element)
                if not isinstance(obj, bpy.types.Object) or obj.type != "MESH" or not obj.visible_get():
                    continue
                corners = np.array([obj.matrix_world @ Vector(c) for c in obj.bound_box])
                self.walls.append(obj)
                boxes.append((corners.min(0), corners.max(0)))
        self.boxes = np.array(boxes).reshape(-1, 2, 3)
        self.has_links = any(link.is_loaded for link in tool.Project.get_project_props().links)

    def _hits(self, context, at: Vector, reach: float):
        """(normal, how far in front of the face) of what is near, seen in 24 directions."""
        from bonsai.bim.module.cabinets import operator as cabinets

        here = np.array(at)
        near = ((self.boxes[:, 0] - reach <= here) & (self.boxes[:, 1] + reach >= here)).all(axis=1)
        objects = [self.walls[i] for i in np.flatnonzero(near)]
        depsgraph = context.evaluated_depsgraph_get() if self.has_links and not objects else None
        if not objects and depsgraph is None:
            return
        for i in range(24):
            way = Vector((math.cos(i * math.pi / 12), math.sin(i * math.pi / 12), 0.0))
            if objects:
                found = cabinets._cast(objects, at, way, reach * 1.1)
            else:  # the walls may be those of a linked file
                hit, place, normal, _index, obj, _matrix = tool.Raycast.visible_ray_cast(context, depsgraph, at, way)
                seen = hit and (place - at).length <= reach * 1.1 and tool.Ifc.get_entity(obj.original) is None
                found = (place, normal) if seen else None
            if found is None or abs(found[1].z) > 0.1 or abs(found[1].dot(way)) < 0.5:
                continue
            normal = Vector((found[1].x, found[1].y, 0.0)).normalized()
            gap = (at - found[0]).dot(normal)  # below zero: one points inside the wall
            if abs(gap) <= reach:
                yield normal, gap

    def place(self, context, relating_type, point: Vector, exact: bool = False) -> Matrix:
        type_obj = tool.Ifc.get_object(relating_type)
        corners = [Vector(c) for c in type_obj.bound_box] if type_obj and type_obj.type == "MESH" else [Vector()]
        low, high = min(c.y for c in corners), max(c.y for c in corners)
        # the origin stands at the back: what lies in front of it says which way that is
        around = math.pi if abs(low) < 0.01 < high else 0.0
        turn = Matrix.Rotation(around + self.quarters * math.pi / 2, 4, "Z")
        for up in HEIGHTS:
            hits = list(self._hits(context, point + Vector((0.0, 0.0, up)), CLOSE if exact else REACH))
            if hits:
                break
        else:
            return Matrix.Translation(point) @ Matrix.Rotation(self.quarters * math.pi / 2, 4, "Z")
        normal, gap = min(hits, key=lambda h: abs(h[1]))
        turn = Matrix.Rotation(math.atan2(normal.x, -normal.y), 4, "Z") @ turn  # its own +Y goes into the wall
        if exact:
            return Matrix.Translation(point) @ turn
        behind = max((turn @ c).dot(-normal) for c in corners)
        if self.quarters % 4 == 0 and abs(behind) <= ORIGIN_IS_BACK:
            behind = 0.0
        return Matrix.Translation(point + normal * (behind - gap)) @ turn


def turn_new(obj: bpy.types.Object) -> None:
    """Called for a new object that has got its place, before it is written to the file."""
    if aimed is not None:
        obj.rotation_euler = aimed.to_euler()
