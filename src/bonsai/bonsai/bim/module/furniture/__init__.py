"""Furniture (fork): simple furniture, sanitary ware, lamps and plants in any size, placed with two clicks."""

import bpy

import bonsai.tool as tool

from . import crowd, foliage, logic, operator


class BIM_PT_fork_furniture(bpy.types.Panel):
    bl_label = "Furniture"
    bl_idname = "BIM_PT_fork_furniture"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout, props = self.layout, context.window_manager.fork_furniture
        layout.prop(props, "kind")
        layout.operator("bim.fork_furniture_place", icon="GREASEPENCIL")
        if props.kind == "PERSON":
            row = layout.row(align=True)
            row.prop(props, "people")
            row.operator("bim.fork_people", icon="COMMUNITY")
        col = layout.column(align=True)
        for name in ("width", "depth", "height"):
            col.prop(props, name)
        if props.kind in logic.ABOVE_FLOOR:
            col.prop(props, "above_floor")
        if props.kind in foliage.KINDS and props.kind != "PERSON":
            layout.prop(props, "pot")
        col = layout.column(align=True)
        col.prop(props, "count")
        if props.count > 1:
            col.prop(props, "spacing")
        col = layout.column(align=True)
        col.prop(props, "main")
        if "legs" in logic.KINDS[props.kind][5]:
            col.prop(props, "legs")
        layout.operator("bim.fork_furniture_change")
        layout.operator("bim.fork_furniture_shapes", icon="MOD_OUTLINE")


classes = (
    operator.ForkFurnitureProperties,
    operator.PlaceFurniture,
    crowd.PlaceCrowd,
    operator.ChangeFurniture,
    operator.MirrorPiece,
    operator.RenewPieces,
    operator.StoreFurnitureShapes,
    BIM_PT_fork_furniture,
)


def register():
    bpy.types.WindowManager.fork_furniture = bpy.props.PointerProperty(type=operator.ForkFurnitureProperties)


def unregister():
    del bpy.types.WindowManager.fork_furniture
