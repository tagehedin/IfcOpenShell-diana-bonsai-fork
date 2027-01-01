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

"""Walls, columns and floors in linked models bound the rooms too: the concrete is often the structural engineer's.

They are read from the meshes the links show, with the class of every element from the link's own data file. A link
counts also when it is hidden: a room must not grow because something was switched off in the view."""

from __future__ import annotations

import os
import sqlite3
from functools import cache, lru_cache

import ifcopenshell
import numpy as np
from mathutils import Matrix

import bonsai.tool as tool

BELOW, ABOVE = 6.0, 9.0  # m round the storey: the floor of a tall room, and its ceiling
_read: dict = {}


class Element:
    """As much of an element in a linked file as the rooms ask for."""

    def __init__(self, ifc_class: str, predefined: str | None):
        self.ifc_class, self.PredefinedType = ifc_class, predefined

    def is_a(self, name: str) -> bool:
        return name in _parents(self.ifc_class)


@cache
def _parents(ifc_class: str) -> frozenset:
    for schema in ("IFC4X3_ADD2", "IFC2X3"):
        try:
            declaration = ifcopenshell.schema_by_name(schema).declaration_by_name(ifc_class)
        except RuntimeError:
            continue
        found = {ifc_class}
        while declaration := declaration.supertype():
            found.add(declaration.name())
        return frozenset(found)
    return frozenset((ifc_class,))


@lru_cache(maxsize=32)
def _classes(path: str, changed: float) -> dict:
    """{GlobalId: (class, predefined type)} of everything in a link"""
    db = sqlite3.connect(path)
    try:
        return {g: (c, p) for g, c, p in db.execute("SELECT global_id, ifc_class, predefined_type FROM elements")}
    except sqlite3.Error:
        return {}
    finally:
        db.close()


def _to_ifc() -> np.ndarray:
    """From Blender's coordinates to the file's, in metres: the reverse of operator.ifc_to_blender."""
    from . import operator

    zero = np.array(operator.ifc_to_blender(0.0, 0.0, 0.0))
    matrix = np.eye(4)
    for i in range(3):
        matrix[:3, i] = np.array(operator.ifc_to_blender(*(float(i == j) for j in range(3)))) - zero
    matrix[:3, 3] = zero
    return np.linalg.inv(matrix)


def _handles() -> list:
    return [
        handle
        for link in tool.Project.get_project_props().links
        if link.is_loaded and (handle := tool.Project.get_link_empty_handle(link)) and handle.instance_collection
    ]


def shapes(floor_z: float, classes: tuple) -> dict:
    """{number below zero: the same as rooms_core.build_shapes gives, and "element"} round a height (IFC, metres)"""
    to_ifc, found = _to_ifc(), {}
    for handle in _handles():
        root = handle.instance_collection
        world = np.array(handle.matrix_world @ Matrix.Translation(-root.instance_offset))
        for obj in root.all_objects:
            if obj.type != "MESH" or not tool.Project.Link.is_linked_element(obj) or not len(obj.data.polygons):
                continue
            if (path := tool.Project.Link.get_link_cache_sidecar(obj, ".cache.sqlite")) is None:
                continue
            changed = os.path.getmtime(path)
            matrix = to_ifc @ world @ np.array(obj.matrix_world)
            key = (path, changed, obj.name_full, tuple(matrix.round(7).ravel()), round(floor_z, 4), classes)
            if key not in _read:
                if len(_read) > 4000:
                    _read.clear()
                _read[key] = _of_object(obj, matrix, _classes(path, changed), floor_z, classes)
            for data in _read[key]:
                found[-1 - len(found)] = data
    return found


def _of_object(obj, matrix: np.ndarray, known: dict, floor_z: float, classes: tuple) -> list[dict]:
    """The elements that bound rooms, out of one of the meshes a link is put together of."""
    low, high = floor_z - BELOW, floor_z + ABOVE
    box = np.array([(*corner, 1.0) for corner in obj.bound_box]) @ matrix.T
    if box[:, 2].max() < low or box[:, 2].min() > high:
        return []
    wanted = {}
    for index, guid in enumerate(obj["guids"]):
        element = Element(*known.get(guid, ("", None)))
        if any(element.is_a(c) for c in classes):
            wanted[index] = element
    if not wanted:
        return []
    mesh = obj.data
    mesh.calc_loop_triangles()
    verts = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", verts)
    verts = np.c_[verts.reshape(-1, 3).astype(float), np.ones(len(verts) // 3)] @ matrix.T
    faces = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", faces)
    faces = faces.reshape(-1, 3)
    polygons = np.empty(len(faces), dtype=np.int32)
    mesh.loop_triangles.foreach_get("polygon_index", polygons)
    ends = np.asarray(tool.Project.Link.get_linked_element_guid_ids(obj, skip_hidden=False))
    order = np.searchsorted(ends, polygons, side="right")
    result = []
    for index, element in wanted.items():
        own = faces[order == index]
        if not len(own):
            continue
        used, own = np.unique(own, return_inverse=True)
        points = verts[used, :3]
        bottom, top = float(points[:, 2].min()), float(points[:, 2].max())
        if top < low or bottom > high:
            continue
        result.append(
            {"verts": points, "faces": own.reshape(-1, 3), "bottom_z": bottom, "top_z": top, "element": element}
        )
    return result
