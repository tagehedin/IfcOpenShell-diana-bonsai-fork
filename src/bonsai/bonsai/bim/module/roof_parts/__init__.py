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

"""What belongs to a roof (diana-bonsai-fork, 2027-01-02): slopes with layers that meet in hips, roof windows, hatches,
gutters, down pipes, snow guards, safety rails, walkways, ladders, vents and anchor eyes.

logic.py: the shapes, without Blender. builder.py: IFC. operator.py: drawing. Everything is drawn in plan, and finds the
height and the slope of the roof under it by itself, also of a roof in a linked file."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.roof_parts import operator, walls


class BIM_PT_fork_roof_parts(bpy.types.Panel):
    bl_label = "Roof"
    bl_idname = "BIM_PT_fork_roof_parts"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Roof"

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        from bonsai.bim.module.rafters import operator as rafters

        layout, props = self.layout, context.window_manager.fork_roof_parts
        layout.grid_flow(columns=2, align=True).prop(props, "what", expand=True)
        operator.draw_settings(layout, props)
        row = layout.row()
        row.scale_y = 1.4
        row.operator("bim.fork_roof_part_draw", text=f"Draw {operator.THINGS[props.what][0]}", icon="GREASEPENCIL")
        col = layout.column(align=True)
        if props.what == "SLOPE":
            col.operator("bim.fork_roof_meet")
            col.operator("bim.fork_walls_cut_by_roof")
            col.operator("bim.fork_walls_on_roof")
        elif props.what == "RAFTERS":
            col.operator("bim.fork_rafters", text="Rafters in Selected Slopes")
            col.operator("bim.fork_rafters_remove")
            col.operator("bim.fork_rafters_list", icon="FILE_TEXT")
            if rafters.DashedRafters.poll(context):
                col.operator("bim.fork_rafters_dashed")
        else:
            col.operator("bim.fork_roof_part_take")
            if props.what in operator.builder.ON_LINE:
                col.operator("bim.fork_roof_part_apply")


classes = (
    operator.ForkRoofPartProperties,
    operator.DrawRoofPart,
    operator.MeetInHip,
    operator.ApplyToSelected,
    operator.TakeFromSelected,
    walls.WallsStandOnRoof,
    walls.WallsCutByRoof,
    walls.WallsLetGoOfRoof,
    BIM_PT_fork_roof_parts,
)


def register():
    bpy.types.WindowManager.fork_roof_parts = bpy.props.PointerProperty(type=operator.ForkRoofPartProperties)


def unregister():
    del bpy.types.WindowManager.fork_roof_parts
