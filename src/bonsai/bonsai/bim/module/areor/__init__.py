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
"""Areor: SS 21054 areas per storey and area plans (fork)."""

import bpy

import bonsai.tool as tool

from . import operator


class BIM_PT_areor(bpy.types.Panel):
    bl_label = "Areas (SS 21054)"
    bl_idname = "BIM_PT_areor"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        col = self.layout.column(align=True)
        col.operator("bim.fork_areor_compute", icon="MOD_BUILD")
        col.operator("bim.fork_areor_plans", icon="TEXTURE")
        ifc_file = tool.Ifc.get()
        building = (ifc_file.by_type("IfcBuilding") or [None])[0]
        ps = ifcopenshell_pset(building)
        if ps:
            box = self.layout.box().column(align=True)
            for key, label in (
                ("BTA_ovan_mark", "BTA above ground"),
                ("BTA_totalt", "BTA total"),
                ("BRA", "BRA"),
                ("BOA", "BOA"),
                ("BIA", "BIA"),
                ("OPA", "OPA"),
                ("BYA", "BYA"),
                ("Atemp", "A_temp"),
            ):
                if key in ps:
                    row = box.row()
                    row.label(text=label)
                    row.label(text=operator.logic.fmt(float(ps[key])))
            box.label(text="Rules and simplifications: see tooltips", icon="INFO")


def ifcopenshell_pset(element):
    import ifcopenshell.util.element

    return ifcopenshell.util.element.get_pset(element, operator.PSET) if element is not None else None


classes = (operator.ComputeAreas, operator.MakeAreaPlans, BIM_PT_areor)


def register():
    pass


def unregister():
    pass
