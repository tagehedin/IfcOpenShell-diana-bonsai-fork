# This file was generated with the assistance of an AI coding tool.

"""Material patterns of linked models (fork, Martin 2026-12-23: we work with linked models, not a central file).

A link's own pattern and placement are read from the linked IFC, never changed here. That file is only opened when it
has patterns at all: a text search tells, so a large link without them costs one look at it."""

from __future__ import annotations

import json
import mmap
import os
import re

import ifcopenshell
import ifcopenshell.util.geolocation
import ifcopenshell.util.placement
import numpy as np

from bonsai.bim.module.surface_pattern import core

# the property sets' names, as they are and as STEP writes their ö (\X2\00F6\X0\ or \X\F6)
MARKS = re.compile(rb"AS_Ytm(?:\xc3\xb6|\\X)|AS_Golvm(?:\xc3\xb6|\\X)")
# path -> (stamp, patterned elements by GlobalId, rotation into the link's own axes, their file: elements don't keep
# it alive themselves)
_known: dict[str, tuple] = {}


def path_of(obj) -> str:
    """The linked IFC. The stored path goes stale when the project is moved: then the file beside the cache."""
    path = obj.get("ifc_filepath", "")
    if not os.path.exists(path) and obj.library:
        import bpy

        beside = bpy.path.abspath(obj.library.filepath)
        path = beside.removesuffix(".cache.blend")
    return path


def _has_marks(path: str) -> bool:
    if not path.lower().endswith(".ifc"):
        return True  # zipped or JSON: can't be searched
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as text:
        return MARKS.search(text) is not None


def _turn(path: str) -> np.ndarray:
    """The rotation a link's geometry got with its false origin (project/operator.py LoadLinkedProject)."""
    try:
        with open(path + ".cache.json") as f:
            data = json.load(f)
        if str(data.get("has_blender_offset")) != "True":
            return np.eye(3)
        axis = float(data["blender_x_axis_abscissa"]), float(data["blender_x_axis_ordinate"])
    except (OSError, ValueError, KeyError):
        return np.eye(3)
    return np.array(ifcopenshell.util.geolocation.global2local(np.eye(4), 0.0, 0.0, 0.0, *axis))[:3, :3]


def patterned(path: str) -> tuple[dict, np.ndarray]:
    """({GlobalId: element} of the link's patterned surfaces, rotation)"""
    try:
        stat = os.stat(path)
    except OSError:
        return {}, np.eye(3)
    stamp = stat.st_mtime_ns, stat.st_size
    if (known := _known.get(path)) and known[0] == stamp:
        return known[1:3]
    found, file = {}, None
    try:
        if stat.st_size and _has_marks(path):
            file = ifcopenshell.open(path)
            for ifc_class in (*core.CLASSES, "IfcFurnishingElement"):
                found.update((e.GlobalId, e) for e in file.by_type(ifc_class) if core.sides(e))
    except Exception as e:  # locked, half written or damaged: without patterns until the file changes
        print(f"Material patterns: {path} could not be read: {e}")
        found = {}
    _known[path] = stamp, found, _turn(path), file if found else None
    return _known[path][1:3]


def pieces(obj, elem: np.ndarray, tris: np.ndarray):
    """[(element, its triangles, rotation from its own axes into the object's)] of a link's object.
    elem: which of the object's GlobalIds each triangle belongs to."""
    elements, turn = patterned(path_of(obj))
    if not elements:
        return
    own = np.array(obj.original.matrix_world if obj.original else obj.matrix_world)[:3, :3]
    for i, guid in enumerate(obj["guids"]):
        element = elements.get(guid)
        if element is None:
            continue
        mine = tris[elem == i]
        if len(mine):
            place = ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)[:3, :3]
            yield element, mine, own.T @ turn @ place


def materials(paths) -> set[str]:
    """Names of the materials that have a pattern in these links."""
    return {p.material for path in paths for e in patterned(path)[0].values() for _, p in core.sides(e)}


def clear() -> None:
    _known.clear()
