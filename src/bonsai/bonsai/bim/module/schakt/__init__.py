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
"""Schakt: shafts through several slabs (fork)."""

import bpy

import bonsai.tool as tool

from . import operator


class BIM_PT_schakt(bpy.types.Panel):
    bl_label = "Shafts"
    bl_idname = "BIM_PT_schakt"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        ifc_file = tool.Ifc.get()
        row = self.layout.row(align=True)
        row.operator("bim.fork_shaft_add", icon="ADD")
        row.operator("bim.fork_shaft_update", icon="FILE_REFRESH", text="Update All").group = 0
        names = {s.GlobalId: s.Name for s in ifc_file.by_type("IfcBuildingStorey")}
        for group in operator.shafts(ifc_file):
            data = operator.data_of(group)
            box = self.layout.box()
            row = box.row(align=True)
            row.label(
                text=f"{group.Name}: {names.get(data.get('Fran'), '?')} – {names.get(data.get('Till'), '?')}, {len(operator.openings_of(group))} openings"
            )
            row.operator("bim.fork_shaft_update", icon="FILE_REFRESH", text="").group = group.id()
            row.operator("bim.fork_shaft_move", icon="PIVOT_CURSOR", text="").group = group.id()
            row.operator("bim.fork_shaft_remove", icon="X", text="").group = group.id()


classes = (operator.AddShaft, operator.UpdateShafts, operator.MoveShaft, operator.RemoveShaft, BIM_PT_schakt)


def register():
    pass


def unregister():
    pass
