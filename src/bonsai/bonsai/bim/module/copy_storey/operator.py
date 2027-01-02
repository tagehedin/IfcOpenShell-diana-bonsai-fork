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

"""The window "Copy to Other Storeys"."""

from __future__ import annotations

import collections

import bpy

import bonsai.tool as tool
from bonsai.bim.module.spatial import storey_order

from . import copier, logic

BLOCKS = "Blocks"
NAMES = {  # the class as people say it
    "Space": "Rooms",
    "Wall": "Walls",
    "WallStandardCase": "Walls, standard",
    "Door": "Doors",
    "Window": "Windows",
    "Covering": "Floors and Ceilings",
    "Slab": "Slabs",
    "Furniture": "Furniture",
    "FurnishingElement": "Furniture",
    "SanitaryTerminal": "Sanitary",
    "ElectricAppliance": "Appliances",
    "CurtainWall": "Curtain Walls",
    "Railing": "Railings",
    "Stair": "Stairs",
    "Column": "Columns",
    "Beam": "Beams",
    "VirtualElement": "Room Borders",
    "TransportElement": "Lifts",
    "BuildingElementProxy": "Other",
}
MANY = 400


def _name(kind: str) -> str:
    return NAMES.get(kind) or "".join(f" {c}" if c.isupper() else c for c in kind).strip()


class CopyStoreyRow(bpy.types.PropertyGroup):
    key: bpy.props.StringProperty()
    count: bpy.props.IntProperty()
    use: bpy.props.BoolProperty(name="", default=False)


def _whats(self, context):
    return _items


_items: list[tuple[str, str, str]] = [("STOREY", "Everything", "")]


class CopyToStoreys(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_copy_to_storeys"
    bl_label = "Copy to Other Storeys"
    bl_description = (
        "Copy what is selected, or everything on the storey, to the same place on other storeys. Blocks stay blocks, and "
        "rooms and apartments get the numbers of their new storey"
    )
    bl_options = {"UNDO"}

    what: bpy.props.EnumProperty(name="Copy", items=_whats, options={"SKIP_SAVE"})
    storeys: bpy.props.CollectionProperty(type=CopyStoreyRow, options={"SKIP_SAVE"})
    kinds: bpy.props.CollectionProperty(type=CopyStoreyRow, options={"SKIP_SAVE"})
    link_apartments: bpy.props.BoolProperty(
        name="Apartments Stay Linked",
        description="Every apartment becomes a block before it is copied: change one of the copies, and all change. "
        "Apartments that are the same already, also mirrored, become copies of one block",
        default=True,
        options={"SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.mode == "OBJECT"

    def invoke(self, context, event):
        global _items
        here = tool.Root.get_default_container()
        here = here if here is not None and here.is_a("IfcBuildingStorey") else None
        chosen = copier.selected(context) if context.selected_objects else None
        if here is None and not chosen:
            self.report({"ERROR"}, "Click the storey to copy from first, or select things")
            return {"CANCELLED"}
        _items, self.has_apartments = [], False
        if chosen and not chosen.refusal:
            _items.append(
                ("SELECTED", "1 Selected Thing" if len(chosen) == 1 else f"{len(chosen)} Selected Things", "")
            )
        elif chosen:
            self.report({"WARNING"}, chosen.refusal)
        if here is not None:
            _items.append(("STOREY", f"Everything on {here.Name}", ""))
            from bonsai.bim.module.link_alike import storeys as linking

            self.has_apartments = bool(linking.apartments_on(here))
            everything = copier.on_storey(here)
            count = collections.Counter(
                copier.kind_of(e)
                for o in everything.loose
                if not (whole := copier.whole_of(e := tool.Ifc.get_entity(o))) or not whole.is_a("IfcElement")
            )
            if everything.blocks:
                count[BLOCKS] = len(everything.blocks)
            for kind, number in sorted(count.items(), key=lambda kv: -kv[1]):
                row = self.kinds.add()
                row.name, row.key, row.count, row.use = _name(kind), kind, number, True
        if not _items:
            return {"CANCELLED"}
        self.what = _items[0][0]
        self.source, self.chosen = here, chosen.storey if chosen and not chosen.refusal else None
        for storey in reversed(storey_order.sorted_storeys(tool.Ifc.get())):
            row = self.storeys.add()
            row.name, row.key = storey.Name or "No name", str(storey.id())
        return context.window_manager.invoke_props_dialog(self, width=340, confirm_text="Copy")

    def _from(self):
        return self.source if self.what == "STOREY" else self.chosen

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "what", text="")
        source = self._from()
        layout.label(text="To")
        box = layout.column(align=True)
        for row in self.storeys:
            if row.key != str(source.id()):
                box.prop(row, "use", text=row.name, toggle=True)
        if self.what == "STOREY":
            layout.label(text="What")
            grid = layout.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
            for row in self.kinds:
                grid.prop(row, "use", text=f"{row.name}  {row.count}")
            if self.has_apartments:
                layout.prop(self, "link_apartments")
        old = logic.storey_number(source.Name)
        new = next((n for r in self.storeys if r.use and (n := logic.storey_number(r.name))), "")
        column = layout.column(align=True)
        column.label(text="What stands there already is left out.")
        if self.what == "STOREY" and self.has_apartments and self.link_apartments:
            column.label(text="Apartments go whole, with all that stands in them.")
        if old and new and old != new:
            column.label(text=f"Rooms and apartments: {old}01 becomes {new}01.")
        if self.what == "STOREY" and sum(r.count for r in self.kinds if r.use) > MANY:
            column.label(text="So much at a time can take a few minutes.")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        source = self._from()
        targets = [ifc_file.by_id(int(r.key)) for r in self.storeys if r.use and r.key != str(source.id())]
        if not targets:
            self.report({"ERROR"}, "Choose the storeys to copy to")
            return {"CANCELLED"}
        if self.what == "STOREY":
            things = copier.on_storey(source)
            kinds = {r.key for r in self.kinds if r.use}
            if BLOCKS not in kinds and any(r.key == BLOCKS for r in self.kinds):
                things.blocks = []
        else:
            things, kinds = copier.selected(context), None
        said, kept = [], 0
        context.window.cursor_set("WAIT")
        try:
            if self.what == "STOREY" and self.has_apartments and self.link_apartments:
                things = self._with_linked_apartments(context, source, things, said)
            for target in targets:
                result = copier.copy(context, things, target, kinds)
                kept += result.numbers_kept
                words = f"{target.Name}: {result.copied} copied"
                if result.there:
                    words += f", {result.there} were there already"
                if result.failed:
                    words += f", {result.failed} are locked and were not copied"
                if result.changed:
                    words += f", {' and '.join(result.changed)} there but not the same: Link Alike tells what differs"
                said.append(words)
        finally:
            context.window.cursor_set("DEFAULT")
        if kept:
            said.append(f"{kept} rooms kept their number: it does not begin with that of the storey")
        self.report({"WARNING"} if kept else {"INFO"}, ". ".join(said))
        return {"FINISHED"}

    def _with_linked_apartments(self, context, source, things, said: list[str]):
        """Make blocks of the apartments first. What is to be copied after that."""
        from bonsai.bim.module.block import guard
        from bonsai.bim.module.block import operator as block_operator
        from bonsai.bim.module.link_alike import storeys as linking

        if guard.edited_anchor() is not None:
            said.append("A block is being edited, so the apartments were not linked")
            return things
        block_operator._repair_block_identities(self)
        wanted = bool(things.blocks) or not any(r.key == BLOCKS for r in self.kinds)
        linked = linking.link_apartments(context, source)
        if linked.made:
            count, same = len(linked.made) + linked.alike, linked.alike
            words = f"{count} apartment{' is a block' if count == 1 else 's are blocks'} now: {', '.join(linked.made)}"
            if same:
                words += f" ({same} {'is' if same == 1 else 'are'} the same as another)"
            said.append(words)
        said += linked.not_done
        things = copier.on_storey(source)
        things.apartments = linked.blocks
        if not wanted:  # other blocks were not to be copied
            things.blocks = list(linked.blocks)
        return things
