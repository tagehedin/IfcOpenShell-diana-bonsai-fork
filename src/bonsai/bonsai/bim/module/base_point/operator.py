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

import datetime

import bpy

import bonsai.tool as tool
from bonsai.bim.module.base_point import builder, logic


def _today() -> str:
    return datetime.date.today().isoformat()


class ForkBasePointProperties(bpy.types.PropertyGroup):
    discipline: bpy.props.EnumProperty(
        name="Discipline",
        items=[(k, k, about) for k, (about, _eighth, _colour) in logic.DISCIPLINES.items()],
        default="A",
        description="Whose model this is. Each has its own eighth of the pie",
    )


class PutBasePoint(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_base_point"
    bl_label = "Base Point"
    bl_description = (
        "A slice of a pie with its tip in the model's origin, turned to the north, with the discipline and the date. "
        "With those of the other models it shows at once whether they lie right"
    )
    bl_options = {"REGISTER", "UNDO"}

    discipline: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"}, description="Empty: the chosen one")

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.mode == "OBJECT"

    def _execute(self, context):
        letter = self.discipline or context.window_manager.fork_base_point.discipline
        was = builder.existing() is not None
        try:
            element = builder.put(letter, _today())
        except builder.BasePointError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        context.window_manager.fork_base_point.discipline = letter
        tool.Blender.select_and_activate_single_object(context, tool.Ifc.get_object(element))
        said = "The base point is up to date" if was else "The base point is in the origin"
        if not builder.on_the_map():
            said += ". The project does not say where on the map the origin is"
        self.report({"INFO"}, said)
        return {"FINISHED"}


class PlaceOnMap(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_base_point_map"
    bl_label = "Place on the Map"
    bl_description = "Say where on the map the model's origin is, and where its north is. Nothing in the model is moved"
    bl_options = {"REGISTER", "UNDO"}

    system: bpy.props.EnumProperty(
        name="System",
        items=[(code, name, code) for code, name in logic.SYSTEMS] + [("OTHER", "Another", "Its EPSG code")],
        default="EPSG:3006",
        options={"SKIP_SAVE"},
    )
    other: bpy.props.StringProperty(name="EPSG Code", default="EPSG:", options={"SKIP_SAVE"})
    # texts: Blender's numbers would round a northing to half a metre
    east: bpy.props.StringProperty(name="East", default="0", description="In metres", options={"SKIP_SAVE"})
    north: bpy.props.StringProperty(name="North", default="0", description="In metres", options={"SKIP_SAVE"})
    height: bpy.props.StringProperty(
        name="Height", default="0", description="In metres: the level of the model's +0", options={"SKIP_SAVE"}
    )
    turned: bpy.props.StringProperty(
        name="North Is Turned",
        default="0",
        description="In degrees, anticlockwise from straight up in the model",
        options={"SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.mode == "OBJECT"

    def invoke(self, context, event):
        if now := builder.on_the_map():
            self.east, self.north, self.height = (f"{c:.3f}" for c in now)
        self.turned = f"{builder.north():.6f}".rstrip("0").rstrip(".")
        if name := builder.system():
            known = name in [code for code, _name in logic.SYSTEMS]
            self.system, self.other = (name, self.other) if known else ("OTHER", name)
        return context.window_manager.invoke_props_dialog(self, width=340, confirm_text="Place")

    def draw(self, context):
        column = self.layout.column()
        column.use_property_split, column.use_property_decorate = True, False
        column.prop(self, "system")
        if self.system == "OTHER":
            column.prop(self, "other")
        for name in ("east", "north", "height", "turned"):
            column.prop(self, name)

    def _execute(self, context):
        name = self.other.strip() if self.system == "OTHER" else self.system
        if not name or name == "EPSG:":
            self.report({"ERROR"}, "Which system is it? Write its code, as EPSG:3011")
            return {"CANCELLED"}
        try:
            values = [logic.number(text) for text in (self.east, self.north, self.height, self.turned)]
        except ValueError as error:
            self.report({"ERROR"}, f"Not a number: {error}")
            return {"CANCELLED"}
        builder.set_on_the_map(name, *values)
        if element := builder.existing():
            data = builder.data_of(element)
            builder.put(data["Discipline"], data["Date"])
        self.report({"INFO"}, "The model has its place on the map. Nothing in it was moved")
        return {"FINISHED"}
