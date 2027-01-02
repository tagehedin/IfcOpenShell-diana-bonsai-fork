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

"""What a dimension measures, kept with it in the IFC file: for each point the GlobalId of the element and the place in
the element's own axes. Moved or turned, the element takes the point with it. A changed size does not move the point."""

from __future__ import annotations

import json

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import numpy as np
from mathutils import Vector

import bonsai.tool as tool

PSET, NAME = "BBIM_Dimension", "Measures"
SAME = 0.0005  # m
_known: tuple = (None, {})  # (state of the file, {annotation id: points})


def active_camera():
    camera = bpy.context.scene.camera
    element = tool.Ifc.get_entity(camera) if camera else None
    return camera if element is not None and element.ObjectType == "DRAWING" else None


def note(element, world) -> list | None:
    """[GlobalId, x, y, z] of a place on an element."""
    obj = tool.Ifc.get_object(element) if element is not None else None
    if obj is None:
        return None
    at = obj.matrix_world.inverted() @ Vector(world)
    return [element.GlobalId, *(round(v, 5) for v in at)]


def note_linked(camera, world, way) -> list | None:
    """[GlobalId@number of its link, x, y, z, file] of a place on a wall, a door or a window of a linked model, in its own
    axes. way: of the dimension, in the building. Where two walls meet, the one that lies across it is what it measures.
    None: nothing of that kind is there, or the link's cache is older than its axes (loading the link anew makes them)."""
    from bonsai.bim.module.drawing_tags import autotag, linked

    drawing = tool.Ifc.get_entity(camera)
    if drawing is None or not linked.any_in_drawings():
        return None
    found = linked.Scene(autotag.Frame(camera, drawing)).at(np.array(world, float), np.array(way, float))
    if found is None or found.axes is None:
        return None
    at = np.linalg.inv(found.axes) @ np.array((*world, 1.0))
    return [
        f"{found.GlobalId}@{found.source.reference}",
        *(round(float(v), 5) for v in at[:3]),
        found.source.location,
    ]


def measure(paper, place, way) -> list | None:
    """What a place of snap.Paper is on. way: of the dimension, on the paper."""
    world = paper.world(place.at)
    if place.element is not None or not place.found:
        return note(place.element, world)
    way = paper.matrix[:3, :2] @ np.asarray(way, float)
    return note_linked(paper.camera, world, way / (np.linalg.norm(way) or 1.0))


def is_linked(one: list | None) -> bool:
    """Whether a point is on something in a linked model."""
    return bool(one) and "@" in (one[0] or "")


def write(annotation, points: list) -> None:
    ifc_file = tool.Ifc.get()
    pset = ifcopenshell.util.element.get_pset(annotation, PSET)
    pset = (
        ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=annotation, name=PSET)
    )
    text = ifc_file.create_entity("IfcText", json.dumps(points, separators=(",", ":")))
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={NAME: text})
    from . import locks

    locks.read_again()


def _state() -> tuple:
    from bonsai.bim.file_token import file_token
    from bonsai.bim.ifc import IfcStore

    camera = active_camera()
    return (file_token(IfcStore.file), IfcStore.last_transaction, len(IfcStore.history), len(IfcStore.future), camera.name if camera else "")  # fmt: skip


def of_drawing() -> dict[int, list]:
    """{annotation: its points} in the open drawing. Read again only when the file has changed."""
    global _known
    if (camera := active_camera()) is None:
        return {}
    if _known[0] == (state := _state()):
        return _known[1]
    out = {}
    group = tool.Drawing.get_drawing_group(tool.Ifc.get_entity(camera))
    for element in tool.Drawing.get_group_elements(group) if group else ():
        if element.is_a("IfcAnnotation") and ifcopenshell.util.element.get_predefined_type(element) == "DIMENSION":
            if text := ifcopenshell.util.element.get_pset(element, PSET, NAME):
                try:
                    out[element.id()] = json.loads(text)
                except ValueError:
                    continue
    _known = state, out
    return out


def forget() -> None:
    global _known
    _known = (None, {})


def _element(guid: str):
    try:
        return tool.Ifc.get().by_guid(guid)
    except RuntimeError:
        return None  # it is deleted: the point stays where it is


def line(annotation_id: int) -> tuple[bpy.types.Object, np.ndarray] | None:
    """The dimension and its points in the building."""
    obj = tool.Ifc.get_object_by_identifier(annotation_id)
    if obj is None or obj.type != "CURVE" or len(obj.data.splines) != 1:
        return None
    points = np.array([obj.matrix_world @ p.co.to_3d() for p in obj.data.splines[0].points], float).reshape(-1, 3)
    return (obj, points) if len(points) > 1 and np.linalg.norm(points[-1] - points[0]) > 1e-6 else None


def draw_line(obj: bpy.types.Object, points) -> None:
    """Puts the dimension's points there, in the building, and writes them to the file."""
    inverse = obj.matrix_world.inverted()
    obj.data.splines.clear()
    spline = obj.data.splines.new("POLY")
    spline.points.add(len(points) - 1)
    for p, world in zip(spline.points, points):
        p.co = (*(inverse @ Vector(world)), 1.0)
    tool.Geometry.run_geometry_update_representation(obj=obj)


def outdated() -> list[tuple]:
    """(annotation id, its points in the building, what they measure) of the dimensions whose elements have moved."""
    from bonsai.bim.module.drawing_tags import linked

    out, links = [], None
    for annotation_id, measured in of_drawing().items():
        if (now := line(annotation_id)) is None or len(now[1]) != len(measured):
            continue  # its points were changed by hand: they are the user's own
        points = now[1]
        start, way = points[0], points[-1] - points[0]
        way = way / np.linalg.norm(way)
        places = [float((p - start) @ way) for p in points]
        moved = list(places)
        for i, one in enumerate(measured):
            if is_linked(one):
                if links is None:
                    links = linked.Axes()
                if (axes := links.of(one[0], one[4])) is not None:  # None: it is not loaded, or is gone
                    moved[i] = float(((axes @ np.array((*one[1:4], 1.0)))[:3] - start) @ way)
                continue
            element = _element(one[0]) if one else None
            obj = tool.Ifc.get_object(element) if element is not None else None
            if obj is not None:
                moved[i] = float((np.array(obj.matrix_world @ Vector(one[1:])) - start) @ way)
        if max(abs(a - b) for a, b in zip(places, moved)) < SAME:
            continue
        if sum(one is not None for one in measured) == 1 and least(annotation_id):  # an arrow for a free space
            step = next(b - a for a, b, one in zip(places, moved, measured) if one is not None)
            moved = [a + step for a in places]
        order = sorted(range(len(moved)), key=lambda i: moved[i])  # something can have been moved past another
        out.append((annotation_id, [start + way * moved[i] for i in order], [measured[i] for i in order], order))
    return out


def least(annotation_id: int) -> bool:
    return bool(ifcopenshell.util.element.get_pset(tool.Ifc.get().by_id(annotation_id), PSET, "Least"))


def follow() -> int:
    """Must run inside an IFC operator."""
    changed = outdated()
    for annotation_id, points, measured, order in changed:
        draw_line(tool.Ifc.get_object_by_identifier(annotation_id), points)
        if order != sorted(order):
            from . import locks

            locks.reordered(tool.Ifc.get().by_id(annotation_id), order)
            write(tool.Ifc.get().by_id(annotation_id), measured)
    if changed:
        forget()
    return len(changed)


def after_reload() -> None:
    """A linked model has been loaded: the dimensions of the open drawing that measure it follow, if it has changed."""
    try:
        if active_camera() is None or not any(is_linked(one) for points in of_drawing().values() for one in points):
            return
        bpy.context.view_layer.update()
        if outdated():
            bpy.ops.bim.fork_dimensions_follow()
    except Exception as error:  # neither a link nor a drawing must be stopped by a dimension
        print(f"Dimensions could not follow the linked model: {error!r}")


def after_move() -> tuple[str, str] | None:
    """The last step of every move: the locked dimensions hold, and those of the open drawing follow, in the same undo
    step. Returns what to tell the user."""
    from . import locks

    told = None
    try:
        if tool.Ifc.get() and (locks.of_file() or of_drawing()):
            bpy.context.view_layer.update()  # where things are now: not known yet when the move was typed
        told = locks.after_move()
        if tool.Ifc.get() and outdated():
            bpy.ops.bim.fork_dimensions_follow()
    except Exception as error:  # a move must never be stopped by a dimension
        print(f"Dimensions could not follow: {error!r}")
    return told
