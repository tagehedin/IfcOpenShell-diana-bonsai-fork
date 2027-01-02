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
"""Ramps with landing and guards (fork, 2026-12-24)."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.ramp import builder, logic, operator


class BIM_PT_fork_ramp(bpy.types.Panel):
    bl_label = "Ramp"
    bl_idname = "BIM_PT_fork_ramp"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        ramp = operator.active_ramp(context)
        if ramp is not None:
            layout.label(text=ramp.Name or "Ramp", icon="IPO_LINEAR")
            layout.operator("bim.fork_ramp_edit", icon="GREASEPENCIL")
            try:
                layout.label(text=logic.Ramp(builder.data_of(ramp)).facts(), icon="INFO")
            except logic.RampError as error:
                layout.label(text=str(error), icon="ERROR")
            return
        props = context.window_manager.fork_ramp
        layout.row(align=True).prop(props, "shape", expand=True)
        layout.operator("bim.fork_ramp_draw", icon="GREASEPENCIL")
        layout.prop(props, "to_next_storey")
        layout.prop(props, "base")
        layout.prop(props, "ramp_name")
        props.draw_settings(layout, drawn=False)


classes = (operator.ForkRampProperties, operator.DrawRamp, operator.EditRamp, BIM_PT_fork_ramp)


def register():
    bpy.types.WindowManager.fork_ramp = bpy.props.PointerProperty(type=operator.ForkRampProperties)


def unregister():
    del bpy.types.WindowManager.fork_ramp
