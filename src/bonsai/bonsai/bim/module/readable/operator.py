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

"""Makes the texts of a drawing readable: none stands on another. Runs by itself after All Rooms and Tags and when a
drawing is updated; only texts that stand badly move, and what somebody has placed by hand stays."""

from __future__ import annotations

import json
import os

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.drawing import dimension_row

from . import collect, tags
from .page import ON_TEXT

DIMENSION = "BBIM_Dimension"


def linework_of(drawing) -> str | None:
    """The picture of the building's lines from the last time the drawing was made."""
    document = tool.Drawing.get_drawing_document(drawing)
    path = tool.Drawing.get_document_uri(document) if document else None
    if not path:
        return None
    name = tool.Drawing.sanitise_filename(f"{drawing.Name}-linework.svg")
    path = os.path.join(os.path.dirname(path), "cache", name)
    return path if os.path.isfile(path) else None


class Tidy:
    """Finds better places; nothing is changed in the file before it is written."""

    def __init__(self, drawing, linework: str | None = None):
        self.drawing_id = drawing.id()
        camera = tool.Ifc.get_object(drawing)
        self.reader = collect.Reader(camera, drawing, linework or linework_of(drawing))
        self.page = self.reader.read(tags.notes)
        self.tags = [n for n in self.page.settle() if isinstance(n.key, list)]
        self.figures = _new_figures(self.reader)

    def __bool__(self) -> bool:
        return bool(self.tags or self.figures)

    def write(self) -> tuple[int, int]:
        """Inside an IFC operator. Returns (how many texts have moved, how many still stand on another)."""
        left = sum(self.page.notes[i].places is not None for i in self.page.troubled(ON_TEXT))
        return _write_figures(self.figures) + tags.write(self.reader, self.tags), left


def arrange(drawing) -> str:
    """Inside an IFC operator, when notes have been added. Returns what there is to say about it."""
    bpy.context.view_layer.update()
    moved, left = Tidy(drawing).write()
    return said(moved, left) if moved or left else ""


def said(moved: int, left: int) -> str:
    told = f"{moved} texts moved so that they can be read" if moved else "No text had to move"
    return told + (f", {left} still stand on another" if left else "")


_ready: Tidy | None = None


def before_printing(drawing, linework: str | None) -> None:
    """When a drawing is made. The file is only touched when a text has to move."""
    global _ready
    _ready = Tidy(drawing, linework)
    try:
        if _ready:
            bpy.ops.bim.fork_readable_texts()
            if not bpy.app.background:  # making a drawing is no step to undo, but this is
                bpy.ops.ed.undo_push(message=ReadableTexts.bl_label)
    finally:
        _ready = None


def _new_figures(reader: collect.Reader) -> list[tuple[int, list, list | None]]:
    """(dimension, where its figures were, where they are to be) Every figure is laid out from the beginning each time,
    so that it goes back when there is room again."""
    found = []
    for annotation_id, notes in reader.figures.items():
        pset = ifcopenshell.util.element.get_pset(tool.Ifc.get().by_id(annotation_id), DIMENSION) or {}
        names = [n.what for n in notes]
        before, after = dimension_row.names_in(pset), names if any(names) else None
        if before != after:
            found.append((annotation_id, before or [None] * len(names), after))
    return found


def _write_figures(figures: list) -> int:
    from bonsai.bim.module.drawing.data import DecoratorData

    ifc_file, count = tool.Ifc.get(), 0
    for annotation_id, before, after in figures:
        annotation = ifc_file.by_id(annotation_id)
        pset = ifcopenshell.util.element.get_pset(annotation, DIMENSION) or {}
        found = (
            ifc_file.by_id(pset["id"])
            if pset
            else ifcopenshell.api.pset.add_pset(ifc_file, product=annotation, name=DIMENSION)
        )
        value = ifc_file.create_entity("IfcText", json.dumps(after, separators=(",", ":"))) if after else None
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=found, properties={dimension_row.NAMES: value})
        count += sum(a != b for a, b in zip(before, after or [None] * len(before))) or 1
        if obj := tool.Ifc.get_object(annotation):
            DecoratorData.data.get("dimension", {}).pop(obj.name, None)
    return count


class ReadableTexts(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_readable_texts"
    bl_label = "Make Texts Readable"
    bl_description = (
        "Move texts that stand on each other in the open drawing. A text that has to leave its place gets a line to "
        "what it is about. What you have placed by hand stays"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get() or not tool.Drawing.is_drawing_active():
            cls.poll_message_set("Open a drawing first")
            return False
        return True

    def _execute(self, context):
        drawing = tool.Ifc.get_entity(context.scene.camera)
        ready = _ready if _ready is not None and _ready.drawing_id == drawing.id() else Tidy(drawing)
        self.report({"INFO"}, said(*ready.write()))
        return {"FINISHED"}
