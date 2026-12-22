"""Cabinets (fork): kitchens and wardrobes as rows of whole modules, one IfcFurniture per cabinet with shared types."""

import bpy

import bonsai.tool as tool

from . import builder, logic, operator


class BIM_PT_fork_cabinets(bpy.types.Panel):
    bl_label = "Cabinets"
    bl_idname = "BIM_PT_fork_cabinets"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout, props = self.layout, context.window_manager.fork_cabinets
        # only the active one is looked at here: a panel is redrawn all the time
        active = context.active_object if context.selected_objects else None
        data = builder.data_of(tool.Ifc.get_entity(active)) if active else None
        if data:
            layout.label(text=f"Change to ({data['width']:.0f} wide):")
            col = layout.column(align=True)
            run = logic.KINDS[data["kind"]][0]
            for key, (other_run, label, _, _) in logic.KINDS.items():
                if other_run == run:
                    col.operator("bim.fork_cabinets_change", text=label, depress=key == data["kind"]).kind = key
            layout.separator()
        layout.row(align=True).prop(props, "run", expand=True)
        layout.operator("bim.fork_cabinets_draw", icon="GREASEPENCIL")
        col = layout.column(align=True)
        col.prop(props, "depth")
        col.prop(props, "height")
        if props.run == "BASE":
            layout.prop(props, "worktop")
        layout.prop(props, "filler_at_start")
        col = layout.column(align=True)
        names = ("front", "carcass") if props.run == "WALL" else ("front", "carcass", "plinth")
        for name in names + (("top",) if props.run == "BASE" and props.worktop else ()):
            col.prop(props, name)


classes = (
    operator.ForkCabinetProperties,
    operator.DrawCabinets,
    operator.ChangeCabinet,
    BIM_PT_fork_cabinets,
)


def register():
    bpy.types.WindowManager.fork_cabinets = bpy.props.PointerProperty(type=operator.ForkCabinetProperties)


def unregister():
    del bpy.types.WindowManager.fork_cabinets
