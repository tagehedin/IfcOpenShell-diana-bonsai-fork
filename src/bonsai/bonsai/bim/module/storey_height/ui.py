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
import ifcopenshell.util.unit

import bonsai.tool as tool
from bonsai.bim.module.storey_height import logic


class BIM_PT_storey_heights(bpy.types.Panel):
    bl_label = "Storey Heights"
    bl_idname = "BIM_PT_storey_heights"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        ifc_file = tool.Ifc.get()
        scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file) * 1000.0
        storeys = logic.storeys_sorted(ifc_file)
        col = self.layout.column(align=True)
        for i, s in enumerate(reversed(storeys)):
            row = col.row(align=True)
            z = logic.z_of(s) * scale
            above = storeys[len(storeys) - i] if i else None
            h = (logic.z_of(above) * scale - z) if above is not None else None
            row.label(text=s.Name or "-")
            row.label(text=f"+{z:.0f}")
            row.label(text=f"h {h:.0f}" if h is not None else "")
            sub = row.row(align=True)
            sub.enabled = h is not None
            sub.operator("bim.change_storey_height", text="", icon="GREASEPENCIL").storey = s.id()
