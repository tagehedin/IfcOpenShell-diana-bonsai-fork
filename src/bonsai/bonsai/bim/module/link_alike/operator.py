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

"""The window "Link Alike": what was found, and which of it to link."""

from __future__ import annotations

import time

import bpy

import bonsai.tool as tool
from bonsai.bim.module.block import guard, ifc_store, nested, selection
from bonsai.bim.module.block import operator as block_operator
from bonsai.bim.module.block.copies import BlockError
from bonsai.bim.module.copy_storey import copier

from . import find, flat, link

WIDE = 62  # letters in a line of the window


class LinkAlikeRow(bpy.types.PropertyGroup):
    number: bpy.props.IntProperty()
    alike: bpy.props.BoolProperty()
    about: bpy.props.StringProperty()
    use: bpy.props.BoolProperty(name="", description="Make it a copy of the block")


def _lines(text: str, width: int = WIDE) -> list[str]:
    import textwrap

    return textwrap.wrap(text, width)


def block_of(context) -> bpy.types.Object | None:
    """The origin of the copy that is selected."""
    return block_operator._anchor_from_context(context)


class LinkAlike(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_link_alike"
    bl_label = "Link Alike"
    bl_description = (
        "Find what is already the same as this block, on all storeys, also turned and mirrored, and make copies of it. "
        "Nothing moves, and everything keeps its number"
    )
    bl_options = {"UNDO"}

    name: bpy.props.StringProperty(name="Block", options={"SKIP_SAVE"})
    nearly: bpy.props.BoolProperty(
        name="Also Nearly Alike",
        description="Scripts only: the window has a tick for each",
        default=False,
        options={"SKIP_SAVE"},
    )
    silent: bpy.props.BoolProperty(description="Say nothing when nothing is found", options={"SKIP_SAVE", "HIDDEN"})
    rows: bpy.props.CollectionProperty(type=LinkAlikeRow, options={"SKIP_SAVE"})

    found = None

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or context.mode != "OBJECT":
            return False
        if guard.edited_anchor() is not None:
            cls.poll_message_set("Finish editing the block first")
            return False
        return True

    def _look(self, context) -> bool:
        """Find what is alike. False, and a message, when there is nothing to link."""
        block_operator._repair_block_identities(self)
        if not self.name:
            anchor = block_of(context)
            if anchor is None:
                self.report({"ERROR"}, "Select a copy of a block first")
                return False
            self.name = anchor.get("bim_block") or ""
        began = time.monotonic()
        try:
            self.found = find.find(self.name)
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return False
        print(f"Link Alike: looked for '{self.name}' in {time.monotonic() - began:.2f} s. {find.text(self.found)}")
        if any(not one.skipped for one in self.found):
            return True
        if not self.silent:
            words = f"Nothing else is the same as '{self.name}'"
            self.report({"INFO"}, ". ".join([words, *([find.text(self.found)] if self.found else [])]))
        return False

    def invoke(self, context, event):
        if not self._look(context):
            return {"CANCELLED"}
        self.rows.clear()
        for number, one in enumerate(self.found):
            if one.skipped:
                continue
            row = self.rows.add()
            row.name = f"{one.name}   {one.storey}" if one.storey and one.storey not in one.name else one.name
            row.number, row.alike, row.use = number, one.is_alike, one.is_alike
        return context.window_manager.invoke_props_dialog(
            self, width=440, title=f"Alike: {self.name}", confirm_text="Link"
        )

    def draw(self, context):
        layout = self.layout
        alike = [r for r in self.rows if r.alike]
        nearly = [r for r in self.rows if not r.alike]
        column = layout.column(align=True)
        if alike:
            column.label(text=f"{len(alike)} alike", icon="CHECKMARK")
            for row in alike:
                self._draw_row(column, row)
        if nearly:
            column.separator()
            column.label(text=f"{len(nearly)} nearly alike", icon="INFO")
            for row in nearly:
                self._draw_row(column, row)
        if skipped := [one for one in self.found if one.skipped]:
            column.separator()
            for one in skipped:
                column.label(text=f"{one.name} can't be linked: it is {find._why(one)}")
        column.separator()
        column.label(text="Nothing that is alike moves. Numbers and apartments stay.")

    def _draw_row(self, column, row) -> None:
        one = self.found[row.number]
        column.prop(row, "use", text=row.name)
        said = []
        if one.changes:
            words = ", ".join(one.differences_of_changes())
            said.append(f"{words}: becomes as in the block")
        if one.missing:
            said.append(f"{', '.join(one.differences_of_missing())}: left out of this copy")
        said += one.remarks()
        for text in said:
            for line in _lines(text):
                inner = column.row()
                inner.active = row.use
                inner.separator(factor=2.5)
                inner.label(text=line)

    def _execute(self, context):
        if self.found is None and not self._look(context):
            return {"CANCELLED"}
        if self.rows:
            chosen = [self.found[r.number] for r in self.rows if r.use]
        else:
            chosen = [one for one in self.found if not one.skipped and (one.is_alike or self.nearly)]
        self.found = None
        if not chosen:
            self.report({"INFO"}, "Nothing was ticked, so nothing was linked")
            return {"CANCELLED"}
        try:
            made = link.link(context, self.name, chosen)
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        total = len(nested.Tree().copies(self.name))
        words = f"Linked {', '.join(one.name for one in chosen)}. '{self.name}' is in {total} places now"
        if changed := sum(len(one.changes) for one in chosen):
            words += f". {changed} thing{' was' if changed == 1 else 's were'} made as in the block"
        self.report({"INFO"}, words)
        return {"FINISHED"} if made else {"CANCELLED"}


def rooms_chosen(context) -> list:
    """The rooms that are selected, or those of the one that is active."""
    found = [tool.Ifc.get_entity(o) for o in context.selected_objects]
    return [e for e in found if e is not None and e.is_a("IfcSpace")]


def make_flat(context, zone, name: str = "") -> tuple[bpy.types.Object, flat.Flat]:
    """An apartment becomes a block. Returns (its origin, what it was made of)."""
    if already := flat.block_of(zone):
        raise BlockError(f"The apartment is a copy of block '{already}' already")
    found = flat.gather(zone)
    for obj in list(found.objects):
        if guard.copy_anchor(obj) is not None:
            raise BlockError(f"{obj.name} is part of a block")
    objs = copier._with_parts(found.objects)
    anchor = block_operator.make_block(context, name or flat.name_for(zone), objs, found.copies, at_corner=True)
    guard.take_home(anchor)
    ifc_store.write_blocks()
    return anchor, found


class ApartmentAsBlock(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_apartment_as_block"
    bl_label = "Apartment as Block"
    bl_description = (
        "Make one block of the whole apartment: its rooms with their floors and ceilings, the walls and doors between "
        "them, and everything that stands in them. What it shares with others stays out"
    )
    bl_options = {"UNDO"}

    name: bpy.props.StringProperty(name="Name", options={"SKIP_SAVE"})

    poll = classmethod(LinkAlike.poll.__func__)

    def _zone(self, context):
        rooms = rooms_chosen(context)
        if not rooms:
            self.report({"ERROR"}, "Select a room of the apartment first")
            return None
        try:
            zone = flat.apartment_of_rooms(rooms)
            if already := flat.block_of(zone):
                self.report({"INFO"}, f"The apartment is a copy of block '{already}' already. Nothing was done")
                return None
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return None
        return zone

    def invoke(self, context, event):
        if (zone := self._zone(context)) is None:
            return {"CANCELLED"}
        try:
            self.found = flat.gather(zone)
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self.name = flat.name_for(zone)
        return context.window_manager.invoke_props_dialog(self, width=400, confirm_text="Make Block")

    def draw(self, context):
        layout = self.layout
        layout.activate_init = True
        layout.prop(self, "name")
        column = layout.column(align=True)
        for line in _lines(f"In it: {self.found.taken()}"):
            column.label(text=line)
        if left := self.found.left_out():
            column.separator()
            for line in _lines(f"Shared with others, stays out: {left}"):
                column.label(text=line)

    def _execute(self, context):
        block_operator._repair_block_identities(self)
        if (zone := self._zone(context)) is None:
            return {"CANCELLED"}
        name = self.name.strip()
        if name and name in {b.name for b in context.scene.BIMBlockProperties.block_definitions}:
            self.report({"ERROR"}, f"A block named '{name}' already exists.")
            return {"CANCELLED"}
        try:
            anchor, found = make_flat(context, zone, name)
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        name = anchor.get("bim_block")
        selection.select_whole(anchor, context)
        left = found.left_out()
        self.report({"INFO"}, f"Block '{name}': {found.taken()}" + (f". Left out: {left}" if left else ""))
        offer(name)
        return {"FINISHED"}


def offer(name: str) -> None:
    """Open the window by itself when what was just done has ended. Says nothing when nothing is alike."""
    if bpy.app.background:
        return

    def ask():
        if guard.edited_anchor() is None and tool.Ifc.get() is not None:
            window = bpy.context.window or bpy.context.window_manager.windows[0]
            area = next((a for a in window.screen.areas if a.type == "VIEW_3D"), None)
            region = next((r for r in area.regions if r.type == "WINDOW"), None) if area else None
            with bpy.context.temp_override(window=window, area=area, region=region):
                bpy.ops.bim.fork_link_alike("INVOKE_DEFAULT", True, name=name, silent=True)
        return None

    bpy.app.timers.register(ask, first_interval=0.1)
