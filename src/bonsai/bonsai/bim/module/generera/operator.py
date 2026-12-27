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

import bonsai.tool as tool
from bonsai.bim.module.generera import core


class _Base:
    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        props = context.scene.BIMGenereraProperties
        if not any((props.do_rooms, props.do_numbers, props.do_room_data, props.do_doors, props.do_bip)):
            cls.poll_message_set("Tick at least one step.")
            return False
        return True


class GenereraCheck(_Base, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.generera_check"
    bl_label = "Check"
    bl_description = (
        "List what Generate would change, step by step, and what needs your attention. Nothing is generated "
        "(objects you moved are written to the IFC, as every check does)"
    )
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        results = core.run_all(context, write=False)
        core.store(context, results, write=False)
        changes = sum(r.changes for r in results)
        self.report({"INFO"}, f"Generate would change {changes} things. " + "; ".join(r.summary for r in results))


class Generera(_Base, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.generera"
    bl_label = "Generate"
    bl_description = (
        "Bring every computed value up to date in one step (one undo): rooms follow their walls, new rooms get "
        "numbers, room data, door and window data, BIP. Same rules as each step's own button"
    )
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        results = core.run_all(context, write=True)
        core.store(context, results, write=True)
        total = sum(r.seconds for r in results)
        self.report({"INFO"}, f"Generated in {total:.1f} s. " + "; ".join(r.summary for r in results))


class GenereraSelect(bpy.types.Operator):
    bl_idname = "bim.generera_select"
    bl_label = "Select"
    bl_description = "Select this element and frame it"
    bl_options = {"REGISTER", "UNDO"}

    element_id: bpy.props.IntProperty()

    def execute(self, context):
        try:
            element = tool.Ifc.get().by_id(self.element_id)
        except RuntimeError:
            self.report({"ERROR"}, "It no longer exists. Run Check again.")
            return {"CANCELLED"}
        obj = tool.Ifc.get_object(element)
        if obj is None or obj.name not in context.view_layer.objects:
            self.report({"ERROR"}, "It is not loaded in the 3D view.")
            return {"CANCELLED"}
        if element.is_a("IfcSpace") and not obj.visible_get():
            tool.Spatial.set_space_visibility(True)
        for o in context.selected_objects:
            o.select_set(False)
        obj.hide_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        for area in context.screen.areas if context.screen else []:
            if area.type == "VIEW_3D":
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if region is not None:
                    with context.temp_override(area=area, region=region):
                        bpy.ops.view3d.view_selected()
                break
        return {"FINISHED"}
