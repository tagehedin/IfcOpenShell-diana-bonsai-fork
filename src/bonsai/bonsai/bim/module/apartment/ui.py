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
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.apartment import core


class BIM_PT_apartments(bpy.types.Panel):
    bl_label = "Apartments"
    bl_idname = "BIM_PT_apartments"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        ifc_file = tool.Ifc.get()
        n = len(core.apartments(ifc_file))
        layout.label(text=f"{n} apartments")
        row = layout.row(align=True)
        row.operator("bim.apartment_find", icon="VIEWZOOM")
        row.operator("bim.apartment_new", text="", icon="ADD")
        row.operator("bim.apartment_dissolve", text="", icon="X")
        row.operator("bim.apartment_select", text="", icon="RESTRICT_SELECT_OFF")
        obj = context.active_object
        element = tool.Ifc.get_entity(obj) if obj else None
        if element is not None and element.is_a("IfcSpace"):
            zone = core.apartment_of(element)
            if zone is not None:
                box = layout.box()
                pset = ifcopenshell.util.element.get_pset(zone, core.PSET) or {}
                box.label(text=f"{zone.Name}  {pset.get('Typ') or ''}  BOA {pset.get('BOA_rumsbaserad', '-')} m²")
            elif core.is_stair(element):
                arrival = core.arrival_of(element)
                layout.label(
                    text=f"Stairwell: arrival {arrival:.0f}°"
                    if arrival is not None
                    else "Stairwell: no arrival direction",
                    icon="SORT_ASC",
                )
        col = layout.column(align=True)
        col.operator("bim.apartment_set_entry_storey", icon="HOME")
        col.operator("bim.apartment_set_arrival", icon="ORIENTATION_CURSOR")
        row = layout.row(align=True)
        row.operator("bim.apartment_number", icon="LINENUMBERS_ON")
        row.operator("bim.apartment_check", text="", icon="VIEWZOOM")
        props = context.scene.BIMApartmentProperties
        if props.last_check:
            layout.label(text=f"Check: {props.last_check}")
        layout.operator("bim.apartment_register", icon="SPREADSHEET")
