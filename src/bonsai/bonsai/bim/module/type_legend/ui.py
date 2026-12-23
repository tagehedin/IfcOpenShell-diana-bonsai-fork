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


class BIM_PT_type_legends(bpy.types.Panel):
    bl_label = "Legends and Type Sheets"
    bl_idname = "BIM_PT_type_legends"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_sheets"
    bl_order = 1  # its list of things to check must not push Sheet View off the screen
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        col = self.layout.column(align=True)
        col.operator("bim.type_legend_place", text="Wall Types", icon="MOD_SOLIDIFY").kind = "WALLS"
        col.operator("bim.type_legend_place", text="Doors and Windows", icon="MESH_PLANE").kind = "OPENINGS"
        from bonsai.bim.module.uppstallning import sheets

        sheets.draw_panel(self.layout, context)
        self.layout.label(text="Run again to update.", icon="INFO")
