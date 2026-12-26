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

# This file was generated with the assistance of an AI coding tool.
"""Add Views: choose drawings in one list, and they are laid out on the free paper of the sheet.

Bonsai's own way is a sheet in one list, a drawing in another and a button, once per drawing.
"""

import os

import bpy
import ifcopenshell.api.document

import bonsai.tool as tool

from . import display, placement, session

GAP = 10.0  # mm between views
EDGE = (25.0, 15.0, 15.0, 15.0)  # left (binding), top, right, bottom: inside the sheet's frame
STAMP = (115.0, 219.0)  # the lower right corner, where Swedish title blocks are


def drawings() -> list:
    found = [a for a in tool.Ifc.get().by_type("IfcAnnotation") if a.ObjectType == "DRAWING"]
    return sorted(found, key=lambda d: d.Name or "")


def svg_path(drawing) -> str:
    return tool.Drawing.get_document_uri(tool.Drawing.get_drawing_reference(drawing)) or ""


def sheets_of(drawing) -> list:
    """The sheets the drawing is on."""
    location = tool.Drawing.get_drawing_reference(drawing).Location
    return [
        sheet
        for sheet in tool.Ifc.get().by_type("IfcDocumentInformation")
        if sheet.Scope == "SHEET"
        and any(
            r.Location == location and tool.Drawing.get_reference_description(r) == "DRAWING"
            for r in tool.Drawing.get_document_references(sheet)
        )
    ]


def _box(entry: placement.Entry) -> tuple[float, float, float, float]:
    """The view with its title, relative to nothing: (left, top, right, bottom) in mm."""
    x0, y0, x1, y1 = entry.x, entry.y, entry.x + entry.width, entry.y + entry.height
    if entry.title_path:
        cx, cy = entry.centre
        tx, ty = cx + entry.title_offset[0], cy + entry.title_offset[1]
        x0, y0 = min(x0, tx), min(y0, ty)
        # Its width is that of an empty title; a long name runs over the free paper beside it.
        x1, y1 = max(x1, min(tx + entry.title_size[0], x1)), max(y1, ty + entry.title_size[1])
    return x0, y0, x1, y1


def free_spot(size, taken, paper) -> tuple[float, float] | None:
    """Top left corner for a box of this size: as high as possible, then as far left as possible."""
    w, h = size
    right, bottom = paper[0] - EDGE[2], paper[1] - EDGE[3]
    y = EDGE[1]
    while y + h <= bottom + 0.01:
        x = EDGE[0]
        while x + w <= right + 0.01:
            hit = next(
                (b for b in taken if x < b[2] + GAP and b[0] < x + w + GAP and y < b[3] + GAP and b[1] < y + h + GAP),
                None,
            )
            if hit is None:
                return x, y
            x = hit[2] + GAP + 0.01
        y += 5.0
    return None


def add(sheet, drawing) -> tuple[int, bool]:
    """Put a drawing on a sheet. Returns (reference id, was there room for it?)."""
    from bonsai.bim.module.drawing import sheeter

    ifc_file = tool.Ifc.get()
    kinds = ("DRAWING", "SCHEDULE", "REFERENCE")
    n = sum(tool.Drawing.get_reference_description(r) in kinds for r in tool.Drawing.get_document_references(sheet))
    reference = ifcopenshell.api.document.add_reference(ifc_file, information=sheet)
    attributes = tool.Drawing.generate_reference_attributes(
        reference,
        Identification=str(n + 1),
        Location=tool.Drawing.get_drawing_reference(drawing).Location,
        Description="DRAWING",
    )
    ifcopenshell.api.document.edit_reference(ifc_file, reference=reference, attributes=attributes)
    sheeter.SheetBuilder().add_drawing(reference, drawing, sheet)
    path = placement.layout_path(sheet)
    width, height, _titleblock, entries = placement.read_layout(path)
    entry = next(e for e in entries if e.ref == reference.id())
    box = _box(entry)
    taken = [_box(e) for e in entries if e.ref != entry.ref]
    taken.append((width - STAMP[0], height - STAMP[1], width, height))
    spot = free_spot((box[2] - box[0], box[3] - box[1]), taken, (width, height))
    x, y = spot or ((width - box[2] + box[0]) / 2, (height - box[3] + box[1]) / 2)
    cx, cy = entry.centre
    placement.move_in_layout(path, {entry.ref: (cx + x - box[0], cy + y - box[1])})
    return entry.ref, spot is not None


class ViewChoice(bpy.types.PropertyGroup):
    guid: bpy.props.StringProperty()
    use: bpy.props.BoolProperty(name="", default=False)
    note: bpy.props.StringProperty()
    ready: bpy.props.BoolProperty(default=True)


class AddViews(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_view_add"
    bl_label = "Add Views"
    bl_description = "Choose drawings and put them on this sheet, side by side on the free paper"
    bl_options = {"REGISTER", "UNDO"}

    views: bpy.props.CollectionProperty(type=ViewChoice)

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            return False
        if session.sheet() is None:
            cls.poll_message_set("Open a sheet first")
            return False
        return True

    def invoke(self, context, event):
        sheet = session.sheet()
        self.views.clear()
        for drawing in drawings():
            on = sheets_of(drawing)
            if sheet in on:
                continue
            item = self.views.add()
            item.guid, item.name = drawing.GlobalId, drawing.Name or "Unnamed"
            item.ready = os.path.exists(svg_path(drawing))
            if not item.ready:
                item.note = "not created yet: use Create Drawing"
            elif on:
                item.note = "on " + ", ".join(tool.Drawing.get_sheet_identification(s) or "?" for s in on)
        return context.window_manager.invoke_props_dialog(self, width=420, confirm_text="Add")

    def draw(self, context):
        if not self.views:
            self.layout.label(text="Every drawing is on this sheet already", icon="INFO")
        col = self.layout.column(align=True)
        for item in self.views:
            row = col.split(factor=0.55)
            row.enabled = item.ready
            row.prop(item, "use", text=item.name)
            row.label(text=item.note)

    def _execute(self, context):
        chosen = [v for v in self.views if v.use and v.ready]
        if not chosen:
            return {"CANCELLED"}
        sheet = session.sheet()
        session.store()
        placement.bring_layout_in_line(sheet)  # new views keep clear of where the others are now
        crowded = [item.name for item in chosen if not add(sheet, tool.Ifc.get().by_guid(item.guid))[1]]
        tool.Drawing.import_sheets()
        session.add_missing_views()
        session.store()
        display.load()
        display.redraw()
        if crowded:
            self.report({"WARNING"}, f"No free paper for {', '.join(crowded)}: placed in the middle, move it with G")
        else:
            self.report({"INFO"}, f"{len(chosen)} view{'' if len(chosen) == 1 else 's'} added")
        return {"FINISHED"}
