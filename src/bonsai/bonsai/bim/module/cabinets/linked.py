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
"""Walls and floors of linked files, for the tools that stand things against walls: a kitchen is often in another file
than the walls behind it (fork)."""

import contextlib
import sqlite3

import bpy
from mathutils import Vector

import bonsai.tool as tool

STEPS = 12  # other things a ray goes through before it gives up
_classes: dict[tuple[str, str], str] = {}  # (name of the linked mesh object, GlobalId): IFC class


def any_loaded() -> bool:
    return any(link.is_loaded for link in tool.Project.get_project_props().links)


def _class_of(obj: bpy.types.Object, face: int) -> str:
    guid = tool.Project.Link.get_guid_by_face_index(obj, face)
    if guid is None:
        return ""
    if (obj.name_full, guid) not in _classes:
        found, database = None, tool.Project.Link.open_link_cache_db(obj)
        if database is not None:
            with contextlib.suppress(sqlite3.Error), contextlib.closing(database):
                found = database.execute(
                    "SELECT ifc_class FROM elements WHERE global_id = ? LIMIT 1", (guid,)
                ).fetchone()
        # IfcWallStandardCase is a wall
        name = (found[0] if found else "").replace("StandardCase", "").replace("ElementedCase", "")
        _classes[obj.name_full, guid] = name
    return _classes[obj.name_full, guid]


class Faces:
    """What is seen of these IFC classes in the linked files. Everything else is looked through."""

    def __init__(self, context: bpy.types.Context, classes: tuple[str, ...]):
        self.scene, self.classes = context.scene, classes
        self.depsgraph = context.evaluated_depsgraph_get()

    def cast(self, start: Vector, direction: Vector, distance: float) -> tuple[Vector, Vector] | None:
        """(place, normal) of the nearest one, in the model."""
        way, gone = direction.normalized(), 0.0
        for _ in range(STEPS):
            hit, place, normal, index, obj, _matrix = self.scene.ray_cast(
                self.depsgraph, start + way * gone, way, distance=distance - gone
            )
            if not hit:
                return None
            if tool.Project.Link.is_linked_element(obj.original) and _class_of(obj.original, index) in self.classes:
                return place, normal
            gone = (place - start).length + 0.0005
            if gone >= distance:
                return None
        return None
