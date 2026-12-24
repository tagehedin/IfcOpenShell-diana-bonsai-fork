# This file was generated with the assistance of an AI coding tool.

import bpy

import bonsai.tool as tool

from . import core, operator, texture


class BIM_PT_fork_surface_pattern(bpy.types.Panel):
    bl_label = "Material Patterns"
    bl_idname = "BIM_PT_fork_surface_pattern"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        element = tool.Ifc.get_entity(obj) if obj and obj.select_get() else None
        sides = core.sides(element) if element is not None and element.is_a("IfcElement") else ()
        for now in dict.fromkeys(pattern for _, pattern in sides):
            size = f"{now.width:g} x {now.height:g}" if now.height else f"boards {now.width:g}"
            layout.label(text=f"{now.material}: {size} mm", icon="MATERIAL")
        layout.operator("bim.fork_surface_pattern", icon="MESH_GRID")
        col = layout.column(align=True)
        col.operator("bim.fork_surface_pattern_place", icon="GREASEPENCIL")
        col.operator("bim.fork_surface_pattern_numbers", icon="DRIVER_TRANSFORM")
        col.operator("bim.fork_surface_pattern_from_uv", icon="UV")
        layout.operator("bim.fork_battens", icon="ALIGN_JUSTIFY")
        on = texture.is_on()
        layout.operator("bim.fork_surface_pattern_texture", icon="HIDE_OFF" if on else "HIDE_ON", depress=on)
        layout.operator("bim.fork_surface_patterns_shown", icon="CAMERA_DATA")


classes = (
    operator.PatternInDrawing,
    operator.SetSurfacePattern,
    operator.PlaceSurfacePattern,
    operator.EditPatternPlacement,
    operator.PatternFromUV,
    operator.BattensOnJoints,
    operator.ToggleSurfaceTexture,
    operator.PatternsInDrawing,
    BIM_PT_fork_surface_pattern,
)


def register():
    pass


def unregister():
    pass
