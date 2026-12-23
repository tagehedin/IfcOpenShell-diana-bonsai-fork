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
"""Ytskikt i rum: room finishes as IfcCovering + Rumsbeskrivning (fork)."""

import bpy
import ifcopenshell.util.unit

import bonsai.tool as tool

from . import floor_area, floor_pattern, operator


class BIM_PT_room_finish(bpy.types.Panel):
    bl_label = "Room Finishes"
    bl_idname = "BIM_PT_room_finish"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        col = self.layout.column(align=True)
        col.operator("bim.fork_room_finish", icon="MOD_SOLIDIFY")
        col.operator("bim.fork_room_finish_schedule", icon="SPREADSHEET")
        col.operator("bim.fork_floor_area", icon="SELECT_SET")
        col.operator("bim.fork_floor_pattern", icon="MESH_GRID")
        obj = context.active_object
        space = tool.Ifc.get_entity(obj) if obj else None
        if space is not None and space.is_a("IfcSpace"):
            # fork review 12-22: the active room only (this runs on every redraw), not a scan of all rooms.
            area_unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get(), "AREAUNIT")
            for label, value in zip(("Floor", "Walls", "Ceiling"), operator.room_cells(space, area_unit)[2:]):
                if value:
                    self.layout.label(text=f"{label}: {value}")


classes = (
    operator.ApplyRoomFinish,
    operator.RoomFinishSchedule,
    floor_area.FloorArea,
    floor_area.DrawFloorArea,
    floor_pattern.SetFloorPattern,
    BIM_PT_room_finish,
)


def register():
    pass


def unregister():
    pass
