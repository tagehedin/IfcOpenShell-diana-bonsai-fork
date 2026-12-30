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

import re
from typing import TYPE_CHECKING

import bpy
import ifcopenshell.api.grid
import ifcopenshell.util.unit
from bpy.props import FloatProperty, IntProperty, StringProperty
from bpy.types import Operator
from mathutils import Vector

import bonsai.core.geometry
import bonsai.core.root
import bonsai.tool as tool


def parse_spacings(text: str) -> list[float] | None:
    """fork: "1365, 2730, 2x2275" as metres, None when it can't be read. Numbers without a unit are project units."""
    spacings = []
    ifc_file = tool.Ifc.get()
    in_metres = bool(ifc_file) and ifcopenshell.util.unit.calculate_unit_scale(ifc_file) > 0.1
    # a comma between digits is a decimal comma (6,5), but 1365,2730 in millimetres is two distances
    decimal = r"(?<=\d),(?=\d)" if in_metres else r"(?<=\d),(?=\d{1,2}(?!\d))"
    for part in re.sub(decimal, ".", text).replace(";", " ").replace(",", " ").split():
        times, _, length = part.lower().rpartition("x")
        try:
            times = int(times) if times else 1
        except ValueError:
            return None
        is_valid, value = tool.Unit.parse_distance_string(length, use_project_unit=True)
        if not is_valid or value <= 0 or not 0 < times <= 200:
            return None
        spacings.extend([value] * times)
    return spacings


def places(spacings: list[float], start: float) -> list[float]:
    out = [start]
    for spacing in spacings:
        out.append(round(out[-1] + spacing, 6))
    return out


def letters(index: int) -> str:
    tag = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        tag = chr(ord("A") + rest) + tag
    return tag


def add_object(self: "BIM_OT_add_object", context: bpy.types.Context) -> None:
    ifc_file = tool.Ifc.get()
    obj = bpy.data.objects.new("Grid", None)
    obj.name = "Grid"

    bonsai.core.root.assign_class(
        tool.Ifc, tool.Collector, tool.Root, obj=obj, ifc_class="IfcGrid", should_add_representation=False
    )
    grid = tool.Ifc.get_entity(obj)
    assert grid

    # Requirement in IFC4+.
    if tool.Ifc.get_schema() != "IFC2X3":
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj)

    # fork: axes at the distances typed, or evenly spaced
    along_y = places(parse_spacings(self.y_spacings) or [self.u_spacing] * (self.total_u - 1), self.y_start)
    along_x = places(parse_spacings(self.x_spacings) or [self.v_spacing] * (self.total_v - 1), self.x_start)

    for i, y in enumerate(along_y):
        verts = [Vector((along_x[0] - 2, y, 0)), Vector((along_x[-1] + 2, y, 0))]
        edges = [[0, 1]]
        faces = []
        mesh = bpy.data.meshes.new(name="Grid Axis")
        mesh.from_pydata(verts, edges, faces)
        tag = letters(i)
        obj = bpy.data.objects.new(f"IfcGridAxis/{tag}", mesh)

        result = ifcopenshell.api.grid.create_grid_axis(ifc_file, axis_tag=tag, uvw_axes="UAxes", grid=grid)
        tool.Ifc.link(result, obj)
        tool.Model.create_axis_curve(obj, result)
        tool.Collector.assign(obj)

    for i, x in enumerate(along_x):
        verts = [Vector((x, along_y[0] - 2, 0)), Vector((x, along_y[-1] + 2, 0))]
        edges = [[0, 1]]
        faces = []
        mesh = bpy.data.meshes.new(name="Grid Axis")
        mesh.from_pydata(verts, edges, faces)
        tag = str(i + 1).zfill(2)
        obj = bpy.data.objects.new(f"IfcGridAxis/{tag}", mesh)

        result = ifcopenshell.api.grid.create_grid_axis(ifc_file, axis_tag=tag, uvw_axes="VAxes", grid=grid)
        tool.Ifc.link(result, obj)
        tool.Model.create_axis_curve(obj, result)
        tool.Collector.assign(obj)

    tool.Root.reload_grid_decorator()


class BIM_OT_add_object(Operator, tool.Ifc.Operator):
    bl_idname = "bim.add_grid"
    bl_label = "Grid"
    bl_description = "Add a grid. With snapping on (Ctrl) one draws from where its axes cross"
    bl_options = {"REGISTER", "UNDO"}

    u_spacing: FloatProperty(name="U Spacing", default=10, subtype="DISTANCE")
    total_u: IntProperty(name="Number of U Grids", default=3)
    v_spacing: FloatProperty(name="V Spacing", default=10, subtype="DISTANCE")
    total_v: IntProperty(name="Number of V Grids", default=3)
    x_spacings: StringProperty(
        name="Distances Along X",
        description="Distances between the numbered axes, such as 1365, 2x2730, 2275. Empty: evenly spaced",
        options={"SKIP_SAVE"},
    )
    y_spacings: StringProperty(
        name="Distances Along Y",
        description="Distances between the lettered axes, such as 1365, 2x2730, 2275. Empty: evenly spaced",
        options={"SKIP_SAVE"},
    )
    x_start: FloatProperty(name="First Axis X", subtype="DISTANCE", options={"SKIP_SAVE"})
    y_start: FloatProperty(name="First Axis Y", subtype="DISTANCE", options={"SKIP_SAVE"})

    if TYPE_CHECKING:
        u_spacing: float
        total_u: int
        v_spacing: float
        total_v: int
        x_spacings: str
        y_spacings: str
        x_start: float
        y_start: float

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() and context.mode == "OBJECT"

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=380, confirm_text="Add Grid")

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        for axis, count, spacing in (("x", "total_v", "v_spacing"), ("y", "total_u", "u_spacing")):
            box = layout.box().column()
            text = getattr(self, f"{axis}_spacings")
            row = box.row()
            row.alert = parse_spacings(text) is None
            row.prop(self, f"{axis}_spacings", placeholder="6000, 2x5400, 6000")
            if not text.strip():
                box.prop(self, count, text="Or Even: Number of Axes")
                box.prop(self, spacing, text="Distance")
            box.prop(self, f"{axis}_start")

    def _execute(self, context):
        if parse_spacings(self.x_spacings) is None or parse_spacings(self.y_spacings) is None:
            self.report({"ERROR"}, "Write the distances as 1365, 2x2730, 2275")
            return {"CANCELLED"}
        add_object(self, context)
        return {"FINISHED"}
