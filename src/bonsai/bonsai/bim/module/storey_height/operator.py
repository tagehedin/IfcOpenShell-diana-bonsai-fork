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
import bpy
import ifcopenshell.util.unit

import bonsai.tool as tool
from bonsai.bim.module.storey_height import logic


class ChangeStoreyHeight(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.change_storey_height"
    bl_label = "Change Storey Height"
    bl_description = (
        "Change the height to the storey above: the storeys above move with everything in them, and walls that "
        "reached the storey above are made taller or lower to still reach it"
    )
    bl_options = {"REGISTER", "UNDO"}

    storey: bpy.props.IntProperty(options={"HIDDEN"})
    height: bpy.props.FloatProperty(name="Storey Height", subtype="DISTANCE", unit="LENGTH", min=0.01, max=50.0)

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        return True

    def invoke(self, context, event):
        ifc_file = tool.Ifc.get()
        h = logic.height_of(ifc_file, ifc_file.by_id(self.storey))
        if h is None:
            self.report({"WARNING"}, "The top storey has no storey above, so it has no height to change.")
            return {"CANCELLED"}
        self.height = h * ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        storey = tool.Ifc.get().by_id(self.storey)
        self.layout.label(text=f"{storey.Name}: height to the storey above")
        self.layout.prop(self, "height")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        storey = ifc_file.by_id(self.storey)
        # Right after an undo, matrix_world still holds stale values until the depsgraph is evaluated.
        context.view_layer.update()
        try:
            p = logic.plan(ifc_file, storey, self.height / scale)
        except ValueError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        if abs(p["delta"]) * scale < 1e-4:
            return {"CANCELLED"}
        logic.apply(ifc_file, p)
        dz = p["delta"] * scale
        placed = []
        for e in p["moved"]:
            obj = tool.Ifc.get_object(e)
            if obj is None:
                continue
            # An object with an uncommitted move keeps it, still flagged as moved, so Bonsai commits it later.
            pending = tool.Ifc.is_moved(obj)
            if obj.parent is None:
                obj.location.z += dz
            else:
                obj.matrix_world.translation.z += dz
            if not pending:
                placed.append(obj)
        context.view_layer.update()
        for obj in placed:
            tool.Geometry.record_object_position(obj)
        for wall in p["walls"]:
            obj = tool.Ifc.get_object(wall)
            if obj is None:
                continue
            if tool.Model.get_usage_type(wall) == "LAYER2":
                tool.Model.regenerate_wall(obj)
            else:
                tool.Geometry.reload_representation(obj)
        msg = f"{len(p['storeys'])} storeys and {len(p['moved'])} elements moved {dz * 1000:+.0f} mm, {len(p['walls'])} walls adjusted."
        self.report({"INFO"}, msg)
        if p["listed"]:
            names = ", ".join(e.Name or e.is_a() for e in p["listed"][:5])
            self.report(
                {"WARNING"},
                f"Top not adjusted (reaches the storey above; shared type shape, or it would get no height): {names}"
                + (" ..." if len(p["listed"]) > 5 else ""),
            )
        return {"FINISHED"}
