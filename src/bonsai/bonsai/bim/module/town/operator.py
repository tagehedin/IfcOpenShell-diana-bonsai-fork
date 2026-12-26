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

"""Town plans: settings and drawing (fork, 2026-12-26)."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.pool.operator import DrawOutline
from bonsai.bim.module.town import builder, logic, reach

THINGS = {  # name, how it is drawn, least number of points
    "BLOCKS": (
        "Blocks",
        "Click round the area, then press Enter. The first side is a street front, and the grid starts in its first corner",
        3,
    ),
    "BUILDING": ("Building", "Click round one building, then press Enter. It gets the height in the row", 3),
    "ROAD": ("Road", "Click along its middle, then press Enter. Blocks in its way are cut and get new corners", 2),
    "PARK": ("Park", "Click round it, then press Enter. Blocks in its way are cut", 3),
    "SEA": ("Sea", "Click along the shore, press S where the shore ends, go on round the water, then press Enter", 3),
    "OLD": ("Old Town", "Click round it, then press Enter. It is filled with irregular quarters and lanes", 3),
    "RAILWAY": ("Railway", "Click along its middle, then press Enter. Blocks in its way are cut", 2),
    "LAND": ("Land", "Click round the ground that everything stands on, then press Enter. The sea is left open", 3),
}
MM = ("block", "street", "corner", "height", "depth", "width", "track", "quarter", "lane")


def _length(name: str, metres: float, least: float, about: str = ""):
    return bpy.props.FloatProperty(
        name=name + " (mm)",
        default=metres * 1000,
        min=least * 1000,
        max=1e6,
        precision=0,
        step=100000,
        description=about,
    )


class ForkTownProperties(bpy.types.PropertyGroup):
    block: _length("Block", logic.BLOCK, 20, "Side of a block, from street to street")
    street: _length("Street", logic.STREET, 0, "Between two blocks")
    corner: _length("Cut Corner", logic.CORNER, 0, "Width of the cut across a corner. 0: sharp corners")
    height: _length("Height", logic.HEIGHT, 2, "Of the buildings")
    depth: _length("Building Depth", logic.DEPTH, 4, "From the street to the garden")
    pattern: bpy.props.EnumProperty(
        name="Pattern",
        items=[(k, v[0], "") for k, v in logic.PATTERNS.items()],
        description="Where the buildings stand",
    )
    edge: bpy.props.EnumProperty(
        name="At the Edge",
        items=[
            ("WHOLE", "Whole Blocks", "Only blocks that have room"),
            ("CUT", "Cut Blocks", "Blocks are cut along the outline and get buildings along it"),
        ],
    )
    width: _length("Road Width", 50, 2, "28 m or more: rows of trees")
    track: _length("Railway Width", 12, 2)
    quarter: _length("Quarter", 45, 15, "About how large a quarter of the old town is")
    lane: _length("Lane", 6, 1, "Between the quarters")
    trees: bpy.props.BoolProperty(name="Trees", default=True, description="Along wide roads and in parks")
    seed: bpy.props.IntProperty(name="Variation", default=1, min=1, description="Another number: other lanes")

    def to_settings(self) -> dict:
        values = {k: round(getattr(self, k) / 1000, 4) for k in MM}
        return {**values, "pattern": self.pattern, "edge": self.edge, "trees": self.trees, "seed": self.seed}


class DrawTown(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_town_draw"
    bl_label = "Draw Town"
    mends = True
    bl_options = {"REGISTER", "UNDO"}

    what: bpy.props.EnumProperty(items=[(k, v[0], "") for k, v in THINGS.items()])

    @classmethod
    def description(cls, context, properties):
        return THINGS[properties.what][1]

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.space_data is not None and context.space_data.type == "VIEW_3D"

    def _invoke(self, context, event):
        self.shore = 0
        return super()._invoke(context, event)

    def _modal(self, context, event):
        if self.what == "SEA" and event.type == "S" and not self.tool_state.is_input_on:
            if event.value == "PRESS" and len(self._points()) > 1:
                self.shore = len(self._points())
                self.report({"INFO"}, "The shore ends here. Go on round the water")
            return {"RUNNING_MODAL"}
        return super()._modal(context, event)

    def _finish(self, context):
        if THINGS[self.what][2] > 2:
            return super()._finish(context)
        points = self._points()
        if len(points) < 2:
            self.report({"INFO"}, "Click at least 2 points")
            return {"RUNNING_MODAL"}
        self.tool_state.plane_method = None
        self.cleanup(context)
        return self.build(context, points)

    def build(self, context, points):
        settings = context.window_manager.fork_town.to_settings()
        try:
            if self.what == "BLOCKS":
                made = builder.draw_blocks(points, settings)
            elif self.what == "BUILDING":
                made = [builder.draw_building(points, settings)]
            elif self.what == "OLD":
                made = builder.draw_old_town(points, settings)
            else:
                shore = min(getattr(self, "shore", 0), len(points))
                made = [builder.draw_flat(self.what, points, {**settings, "shore": shore})]
        except logic.TownError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        xs, ys = zip(*[p[:2] for p in points])
        reach.see(max(max(xs) - min(xs), max(ys) - min(ys)))
        for obj in context.selected_objects:
            obj.select_set(False)
        if len(made) == 1:
            tool.Blender.set_active_object(tool.Ifc.get_object(made[0]))
        else:
            self.report({"INFO"}, f"{len(made)} blocks")
        return {"FINISHED"}


def chosen_blocks(context) -> list:
    found = [tool.Ifc.get_entity(obj) for obj in context.selected_objects]
    return [e for e in found if e is not None and e.is_a("IfcBuildingElementProxy")
            and (builder.data_of(e) or {}).get("role") == "BLOCK"]  # fmt: skip


class ChangeBlocks(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_town_change"
    bl_label = "Change Blocks"
    bl_description = "Change the selected blocks"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    what: bpy.props.EnumProperty(items=[(k, k.title(), "") for k in ("pattern", "height", "depth", "corner")])
    value: bpy.props.FloatProperty(description="mm")
    pattern: bpy.props.EnumProperty(items=[(k, v[0], "") for k, v in logic.PATTERNS.items() if k != "MIXED"])

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and bool(chosen_blocks(context))

    def _execute(self, context):
        value = self.pattern if self.what == "pattern" else round(self.value / 1000, 4)
        for element in chosen_blocks(context):
            builder.change_block(element, **{self.what: value})
        return {"FINISHED"}


class RoadWidth(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_town_width"
    bl_label = "Road Width"
    bl_description = "Another width for the selected roads or railways. Blocks in the way of a wider one are cut"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    value: bpy.props.FloatProperty(description="mm")

    def _execute(self, context):
        for element in [tool.Ifc.get_entity(o) for o in context.selected_objects]:
            data = builder.flat_of(element) if element is not None else None
            if not data or "line" not in data:
                continue
            try:
                builder.change_width(element, round(self.value / 1000, 4))
            except logic.TownError as error:
                self.report({"ERROR"}, str(error))
                return {"CANCELLED"}
        return {"FINISHED"}
