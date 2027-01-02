"""Turning stair (fork): L, U and round stairs with winders, guards and a centre post, as one editable IfcStair."""

import bpy

import bonsai.tool as tool

from . import builder as builder
from . import operator


class BIM_PT_fork_turning_stair(bpy.types.Panel):
    bl_label = "Stair"
    bl_idname = "BIM_PT_fork_turning_stair"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        stair = operator.active_stair(context) if context.selected_objects else None
        if stair is not None:
            data = operator.builder.data_of(stair)
            self.layout.label(text=stair.Name or "Stair", icon="MOD_ARRAY")
            self.layout.operator("bim.fork_turning_stair_edit", icon="GREASEPENCIL")
            if data.get("shape") in ("L", "U"):
                self.layout.operator("bim.fork_turning_stair_flip", icon="ARROW_LEFTRIGHT")
            operator.draw_facts(self.layout, data)
            if result := operator.headroom.known(stair):
                text, bad = operator.headroom.text(result)
                self.layout.label(text=f"Last check: {text}", icon=operator.ICONS[bad])
            self.layout.operator("bim.fork_turning_stair_check", icon="FILE_REFRESH")
            return
        props = context.window_manager.fork_turning_stair
        self.layout.row(align=True).prop(props, "shape", expand=True)
        to_next = None
        if props.shape == "CUSTOM":
            self.layout.operator("bim.fork_turning_stair_add", icon="ADD")
        else:
            self.layout.operator("bim.fork_turning_stair_draw", icon="GREASEPENCIL")
            to_next = operator.next_rise(props) if props.to_next_storey else None
            text = f"Up to the Next Storey: {to_next:.0f} mm" if to_next else "Up to the Next Storey"
            self.layout.prop(props, "to_next_storey", text=text)
            if props.shape != "STRAIGHT":
                self.layout.prop(props, "flip")
        self.layout.prop(props, "stair_name")
        props.draw_settings(self.layout, to_next)


classes = (
    operator.ForkTurningStairProperties,
    operator.AddTurningStair,
    operator.EditTurningStair,
    operator.DrawStair,
    operator.FlipStair,
    operator.CheckStair,
    BIM_PT_fork_turning_stair,
)


def register():
    bpy.types.WindowManager.fork_turning_stair = bpy.props.PointerProperty(type=operator.ForkTurningStairProperties)


def unregister():
    del bpy.types.WindowManager.fork_turning_stair
