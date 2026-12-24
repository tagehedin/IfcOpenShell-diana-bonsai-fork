# This file was generated with the assistance of an AI coding tool.

"""Rails bent from one steel rod (fork, 2026-12-24): an arch on two legs, or a loop from the wall. IfcRailing."""

import bpy

import bonsai.tool as tool

from . import operator


class BIM_PT_fork_bent_rail(bpy.types.Panel):
    bl_label = "Bent Rail"
    bl_idname = "BIM_PT_fork_bent_rail"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        active = context.active_object if context.selected_objects else None
        if active and operator.data_of(tool.Ifc.get_entity(active)):
            layout.operator("bim.fork_bent_rail_edit", icon="GREASEPENCIL")
            return
        layout.operator("bim.fork_bent_rail_draw", icon="GREASEPENCIL")
        operator.draw_settings(layout, context.window_manager.fork_bent_rail)


classes = (operator.ForkBentRailProperties, operator.DrawBentRail, operator.EditBentRail, BIM_PT_fork_bent_rail)


def register():
    bpy.types.WindowManager.fork_bent_rail = bpy.props.PointerProperty(type=operator.ForkBentRailProperties)


def unregister():
    del bpy.types.WindowManager.fork_bent_rail
