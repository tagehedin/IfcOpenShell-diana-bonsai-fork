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
"""Vaulted roofs: settings, drawing and changing (fork, 2026-12-26)."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.pool.operator import DrawOutline
from bonsai.bim.module.underlag import picture
from bonsai.bim.module.vaulted_roof import builder, logic

THINGS = {  # name, how it is drawn, least number of points
    "LINE": (
        "Roof Line",
        "Click along a line of the roof, then press Enter. Draw the next one beside it: a vault spans between them",
        2,
    ),
    "NEW": ("New Roof", "The first line of another roof", 2),
    "ARCH": ("Arch", "Click its two feet, then press Enter", 2),
    "TREE": ("Tree Column", "Click where the columns stand, then press Enter. Their branches reach the roof above", 1),
}
MOSAICS = {"FRUIT": "Fruit", "PICTURE": "From Underlay", "PLAIN": "One Colour"}
CURVES = {"SMOOTH": "Soft Curve", "STRAIGHT": "Straight"}


def _length(name: str, metres: float, least: float, about: str = ""):
    return bpy.props.FloatProperty(
        name=name + " (mm)",
        default=metres * 1000,
        min=least * 1000,
        max=1e6,
        precision=0,
        step=10000,
        description=about,
    )


LENGTHS = ("start", "middle", "end", "rise", "thickness", "tile", "seam", "ribs", "arch_base", "arch_rise", "arch_depth",
           "fork", "spread", "trunk", "tree_height")  # fmt: skip


class ForkVaultedRoofProperties(bpy.types.PropertyGroup):
    start: _length("Start", 9, -100, "Height of the line where it starts, above the storey")
    middle: _length("Middle", 11, -100, "Height of the line half way, above the storey")
    end: _length("End", 9, -100, "Height of the line where it ends, above the storey")
    rise: _length("Vault Rise", 2, -50, "How far the vault to the next line goes up over it. Below 0: it hangs down")
    curve: bpy.props.EnumProperty(name="Line", items=[(k, v, "") for k, v in CURVES.items()])
    thickness: _length("Thickness", 0.3, 0.02)
    tile: _length("Tile", 1.2, 0.3, "Width of the six-sided tiles")
    seam: _length("Seam", 0.9, 0, "Width of the band between two vaults. 0: none")
    ribs: _length("Ribs Every", 0, 0, "Timber arches under the vaults. 0: none")
    mosaic: bpy.props.EnumProperty(name="Mosaic", items=[(k, v, "") for k, v in MOSAICS.items()])
    arch_base: _length("Base", 6, -100, "Height of the feet above the storey")
    arch_rise: _length("Arch Rise", 6, 0.2, "From the feet to the top")
    arch_depth: _length("Arch Depth", 1, 0.2, "Between its two pipes")
    fork: _length("Branches From", 4, 0.3, "Height where the branches start")
    spread: _length("Spread", 6, 0.3, "Between the ends of the branches, across")
    trunk: _length("Trunk", 0.8, 0.1, "Its width")
    tree_height: _length("Height", 8, 0.5, "Where there is no roof above")
    branches: bpy.props.IntProperty(name="Branches", default=4, min=2, max=12)
    line: bpy.props.IntProperty(name="Line", min=0)

    def to_settings(self) -> dict:
        values = {k: round(getattr(self, k) / 1000, 4) for k in LENGTHS}
        return {**values, "curve": self.curve, "mosaic": self.mosaic, "branches": self.branches}


def chosen_roof(context):
    """The selected one, or else the last that was made."""
    for obj in (context.active_object, *context.selected_objects):
        element = tool.Ifc.get_entity(obj) if obj and obj.select_get() else None
        if element is not None and element.is_a("IfcRoof") and builder.data_of(element):
            return element
    return max(builder.roofs(), key=lambda e: e.id(), default=None)


class DrawVaultedRoof(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_vaulted_roof_draw"
    bl_label = "Draw Vaulted Roof"
    bl_options = {"REGISTER", "UNDO"}

    what: bpy.props.EnumProperty(items=[(k, v[0], "") for k, v in THINGS.items()])

    @classmethod
    def description(cls, context, properties):
        return THINGS[properties.what][1]

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.space_data is not None and context.space_data.type == "VIEW_3D"

    def _invoke(self, context, event):
        self._show_plan(True)
        return super()._invoke(context, event)

    def _show_plan(self, on_top: bool) -> None:
        """While a line is drawn, the picture under the model lies over it: the vaults would hide what is traced."""
        if self.what not in ("LINE", "NEW") or not (found := picture.pictures()):
            return
        found[0].empty_image_depth = "FRONT" if on_top else bpy.context.window_manager.fork_picture.depth

    def cleanup(self, context):
        self._show_plan(False)
        super().cleanup(context)

    def cancel(self, context):
        self._show_plan(False)
        if hasattr(super(), "cancel"):
            super().cancel(context)

    def _finish(self, context):
        points, least = self._points(), THINGS[self.what][2]
        if len(points) < least:
            self.report({"INFO"}, f"Click at least {least} point{'s' if least > 1 else ''}")
            return {"RUNNING_MODAL"}
        self.tool_state.plane_method = None
        self.cleanup(context)
        return self.build(context, points)

    def build(self, context, points):
        props = context.window_manager.fork_vaulted_roof
        settings = props.to_settings()
        try:
            if self.what in ("LINE", "NEW"):
                roof = chosen_roof(context) if self.what == "LINE" else None
                element, props.line = builder.add_line(points, settings, roof)
                made = [element]
            elif self.what == "ARCH":
                made = [builder.add_arch(points[0], points[1], settings)]
            else:
                made = builder.add_trees(points, settings)
        except logic.RoofError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        for obj in context.selected_objects:
            obj.select_set(False)
        tool.Blender.set_active_object(tool.Ifc.get_object(made[-1]))
        if self.what in ("LINE", "NEW") and len(builder.data_of(made[0])["lines"]) == 1:
            self.report({"INFO"}, "Now draw the next line beside it")
        return {"FINISHED"}


class ChangeVaultedRoof(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_vaulted_roof_change"
    bl_label = "Change Vaulted Roof"
    bl_description = "Change the selected roof"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    what: bpy.props.StringProperty()
    value: bpy.props.FloatProperty(description="mm")
    choice: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.active_object is not None

    def _execute(self, context):
        element = tool.Ifc.get_entity(context.active_object)
        data = builder.data_of(element)
        if not data:
            return {"CANCELLED"}
        props, metres = context.window_manager.fork_vaulted_roof, round(self.value / 1000, 4)
        at = min(props.line, len(data.get("lines", (0,))) - 1)
        try:
            if data["role"] == "ARCH":
                builder.change_arch(element, **{self.what: metres})
            elif data["role"] != "ROOF":
                return {"CANCELLED"}
            elif self.what == "beams":
                builder.remove_beams(element) if builder.beams_of(element) else builder.add_beams(element)
            elif self.what == "remove":
                if len(data["lines"]) < 2:
                    self.report({"INFO"}, "This is its only line. X deletes the roof")
                    return {"CANCELLED"}
                builder.rebuild(element, {**data, "lines": data["lines"][:at] + data["lines"][at + 1 :]})
                props.line = max(0, at - 1)
            elif self.what in ("thickness", "tile", "seam", "ribs"):
                if self.what == "ribs" and 0 < metres < 0.3:
                    self.report({"ERROR"}, "Ribs stand at least 300 mm apart. 0 takes them away")
                    return {"CANCELLED"}
                builder.rebuild(element, {**data, self.what: metres})
            elif self.what == "mosaic":
                builder.rebuild(element, {**data, "mosaic": self.choice})
            elif self.what == "colour" and self.choice in logic.PALETTE:
                builder.rebuild(element, {**data, "colour": self.choice})
            elif self.what in ("start", "middle", "end", "rise", "curve"):
                lines = [dict(line) for line in data["lines"]]
                lines[at][self.what] = self.choice if self.what == "curve" else metres
                builder.rebuild(element, {**data, "lines": lines})
        except logic.RoofError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        for obj in context.selected_objects:
            obj.select_set(False)
        tool.Blender.set_active_object(tool.Ifc.get_object(element))
        return {"FINISHED"}
