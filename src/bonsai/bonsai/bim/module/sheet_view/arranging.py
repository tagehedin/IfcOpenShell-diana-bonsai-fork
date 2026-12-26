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
"""The button that lays out the open sheet (the sums are in arrange.py)."""

import os

import bpy

import bonsai.tool as tool

from . import add_views, arrange, display, marks, pictures, placement, session


def _title_block() -> tuple[float, float]:
    """(kept free along the bottom, kept free along the right side), mm."""
    _w, height, path, _entries = placement.read_layout(placement.layout_path(session.sheet()))
    if os.path.basename(path.replace("\\", "/")).startswith("Competition"):  # one line of text along the bottom
        return height * 20 / 594, 0.0
    return 10.0, add_views.STAMP[0]


def _rows(objects) -> list:
    """In reading order: those that begin at about the same height from left to right."""

    def at(obj):
        x, y = session.to_paper(obj.matrix_world.translation)
        w, h = pictures.size(obj) if pictures.FILE in obj else (0.0, 0.0)
        return round((y - h / 2) / 40), x - w / 2

    return sorted(objects, key=at)


def lay_out() -> list[str]:
    """Moves everything on the open sheet. Gives the names of what there was no room for."""
    paper = session.paper_size()
    foot, aside = _title_block()
    objects = session.view_objects()
    _w, _h, _path, entries = placement.read_layout(placement.layout_path(session.sheet()))
    boxes = {e.ref: (add_views._box(e), e.centre) for e in entries if e.ref in objects}
    found_pictures = _rows(pictures.objects())
    if not objects:  # the largest one leads
        found_pictures.sort(key=lambda o: -round(pictures.size(o)[0] * pictures.size(o)[1], -3))
    level = [o for o in marks.objects() if o[marks.KIND] == "text" and abs(o.matrix_world.to_euler().z) < 0.01]
    texts = {o.name: o for o in _rows(level)}

    def measure(name: str, width: float) -> float:
        obj = texts[name]
        return marks.text_size(str(obj[marks.TEXT]), obj[marks.HEIGHT], width)[1]

    found = arrange.arrange(
        paper, foot, aside,
        [arrange.View(ref, box[2] - box[0], box[3] - box[1]) for ref, (box, _centre) in boxes.items()],
        [arrange.Picture(o.name, pictures.size(o)[1] / pictures.size(o)[0], pictures.space_below(o)) for o in found_pictures],
        [arrange.Text(name, float(obj[marks.HEIGHT])) for name, obj in texts.items()],
        measure,
    )  # fmt: skip
    by_name = {o.name: o for o in found_pictures}
    for ref, (left, top) in found.views.items():
        box, centre = boxes[ref]
        _put(objects[ref], centre[0] + left - box[0], centre[1] + top - box[1])
    for name, (left, top, width) in found.pictures.items():
        obj = by_name[name]
        pictures.set_width(obj, width)
        w, h = pictures.size(obj)
        _put(obj, left + w / 2, top + h / 2)
    for name, (left, top, width) in found.texts.items():
        obj = texts[name]
        if width and obj[marks.HEIGHT] < arrange.HEADING:
            obj[marks.WIDTH] = round(width, 1)
        _put(obj, left, top)
        marks.fit(obj)
    bpy.context.view_layer.update()
    return [session.view_name(key) if isinstance(key, int) else key for key in found.left_over]


def _put(obj, x: float, y: float) -> None:
    at = session.to_world(x, y)
    obj.location.x, obj.location.y = at.x, at.y


class ArrangeSheet(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_arrange"
    bl_label = "Arrange the Sheet"
    bl_description = (
        "Lay out what is on the sheet: views keep their scale, pictures become as large as there is room for, and "
        "texts go in columns under them. Move anything by hand afterwards"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return session.sheet() is not None

    def _execute(self, context):
        left = lay_out()
        session.store()
        display.redraw()
        if left:
            names = ", ".join(left[:3]) + ("..." if len(left) > 3 else "")
            self.report({"WARNING"}, f"There is no room for {names}. Use another sheet or a smaller scale")
        return {"FINISHED"}
