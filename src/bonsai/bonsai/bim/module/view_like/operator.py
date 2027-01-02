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

from __future__ import annotations

import bpy
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.auto_dimension import operator as auto_dimension
from bonsai.bim.module.axis_grid import bubbles
from bonsai.bim.module.drawing import view_framing
from bonsai.bim.module.simple import tags

from . import core, measured


def _open():
    from bonsai.bim.module.simple import view_card

    return view_card._open()


def others(drawing) -> list:
    """The views that can be like it: plans like plans, and what stands up like what stands up. Those of the sheets of
    rooms, stairs and balconies are made by their own tools, which know how they should be."""
    from bonsai.bim.module.rumsuppstallning import operator as sheets
    from bonsai.bim.module.simple import view_card

    def is_part(view) -> bool:
        said = ifcopenshell.util.element.get_psets(view, psets_only=True)
        return bool(view_framing.part_of(view)) or any(
            name in said for name in (sheets.PSET, *sheets.FORK_DRAWING_PSETS)
        )

    part = is_part(drawing)
    return [d for d in view_card._like(drawing) if is_part(d) == part]


class ViewRow(bpy.types.PropertyGroup):
    """name: the view's"""

    view: bpy.props.IntProperty()
    use: bpy.props.BoolProperty(name="", default=False)


class MakeOthersLikeThis(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_views_like_this"
    bl_label = "Make Others Like This"
    bl_description = (
        "Give other views the scale, the frame and the look of this one, and for plans also what is drawn in it, its "
        "dimensions and its tags. Press again after changes here"
    )
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    views: bpy.props.CollectionProperty(type=ViewRow, options={"SKIP_SAVE", "HIDDEN"})
    frame: bpy.props.BoolProperty(name="Scale and Frame", default=True, options={"SKIP_SAVE"})
    look: bpy.props.BoolProperty(
        name="Look", description="Lines, colours, and what is shown and hidden", default=True, options={"SKIP_SAVE"}
    )
    notes: bpy.props.BoolProperty(
        name="Drawn by Hand",
        description="Dimensions, texts and lines at the same place in other plans. They measure the walls of their own "
        "storey. Copies that are changed afterwards stay as they are",
        default=True,
        options={"SKIP_SAVE"},
    )
    dimensions: bpy.props.BoolProperty(
        name="Dimensions of All Rooms",
        description="Made from the rooms of each plan",
        default=True,
        options={"SKIP_SAVE"},
    )
    tags: bpy.props.BoolProperty(
        name="Tags", description="The same kinds, written the same way", default=True, options={"SKIP_SAVE"}
    )

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or _open() is None:
            cls.poll_message_set("Open the view that the others should be like")
            return False
        return True

    def invoke(self, context, event):
        drawing = _open()
        self.views.clear()
        for other in others(drawing):
            row = self.views.add()
            row.name, row.view = other.Name or "Unnamed", other.id()
        if not self.views:
            self.report({"INFO"}, "There is no other view of this kind")
            return {"CANCELLED"}
        plan = core.is_plan(drawing)
        self.count = len(core.notes(drawing)) if plan else 0
        self.has_dimensions = plan and core.has_automatic_dimensions(drawing)
        self.has_tags = bool(tags.now_in(drawing)[0])
        return context.window_manager.invoke_props_dialog(self, width=340, confirm_text="Draw Them")

    def draw(self, context):
        column = self.layout.column(align=True)
        for row in self.views:
            column.prop(row, "use", text=row.name, toggle=True)
        column = self.layout.column()
        column.prop(self, "frame", text="Scale and Frame" if core.is_plan(_open()) else "Scale")
        column.prop(self, "look")
        if self.count:
            column.prop(self, "notes", text=f"Drawn by Hand  {self.count}")
        if self.has_dimensions:
            column.prop(self, "dimensions")
        if self.has_tags:
            column.prop(self, "tags")
        chosen = sum(r.use for r in self.views)
        column = self.layout.column(align=True)
        column.label(text="What you have drawn in the others stays.")
        if chosen and (self.count or self.has_tags):
            column.label(text="It can take a minute or two for each view.")

    def _execute(self, context):
        from bonsai.bim.module.simple import view_card

        ifc_file, source = tool.Ifc.get(), _open()
        targets = [ifc_file.by_id(r.view) for r in self.views if r.use]
        if not targets:
            self.report({"ERROR"}, "Choose the views that should be like this one")
            return {"CANCELLED"}
        written = tags.choices_now(source) if self.tags else None
        measure = self.dimensions and core.has_automatic_dimensions(source)
        context.window.cursor_set("WAIT")
        said, left, told = [], 0, {}
        try:
            if self.notes and any(core.same_kind(source, d) for d in targets):
                told = measured.read(context, source)
            for drawing in targets:  # with this view open: its notes are only in Blender as long as it is
                if self.frame:
                    core.frame_as(source, drawing)
                if self.look:
                    core.look_as(source, drawing)
                words = []
                if self.notes and core.same_kind(source, drawing):
                    copied, kept, out, strange = core.copy_notes(source, drawing)
                    left += out
                    if copied or kept:
                        words.append(f"{copied} notes copied" + (f", {kept} were there already" if kept else ""))
                    if strange:
                        words.append(f"{strange} left out that stand in rooms which are others here")
                said.append(words)
            for drawing, words in zip(targets, said):
                bpy.ops.bim.activate_drawing(drawing=drawing.id(), should_view_from_camera=False)
                if self.frame:
                    camera = tool.Ifc.get_object(drawing)
                    tool.Drawing.sync_object_placement(camera)
                    bpy.ops.bim.update_representation(obj=camera.name, ifc_representation_class="")
                    view_framing.sync_marks(drawing)
                out, homes = 0, set()
                if told and core.same_kind(source, drawing):
                    out, homes = measured.settle(context, source, drawing, told)
                if measure and core.same_kind(source, drawing):
                    words.append(f"{auto_dimension.dimension(context, drawing)[0]} dimensions")
                elif homes:
                    words.append(f"{auto_dimension.dimension(context, drawing, names=homes)[0]} dimensions made anew")
                if out:
                    words.append(f"{out} dimensions left out whose walls are not there")
                if written:
                    tags.write(drawing, written)
                    words.append("tagged")
                if self.look and core.same_kind(source, drawing):  # now that the new view has its grid lines
                    bubbles.as_in(source, drawing)
                view_card._again(context, self, drawing)
            bpy.ops.bim.activate_drawing(drawing=source.id(), should_view_from_camera=True)
        finally:
            context.window.cursor_set("DEFAULT")
        view_card.see_all_of_it(context)
        told = ". ".join(f"{d.Name}: {', '.join(w) or 'done'}" for d, w in zip(targets, said))
        if left:
            told += f". {left} notes tell of things that are not there, and were left out"
        self.report({"INFO"}, told)
        return {"FINISHED"}
