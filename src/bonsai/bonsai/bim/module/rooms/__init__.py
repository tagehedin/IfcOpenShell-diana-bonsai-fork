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

"""Rooms that follow their walls, room data, numbering and functions; door and window data
(From/To room, hand, door numbers). diana-bonsai-fork bolt-on."""

import bpy

from . import door_operator, operator, prop, ui

classes = (
    operator.CheckRooms,
    operator.UpdateRooms,
    operator.PlaceRooms,
    operator.NumberRooms,
    operator.SetRetireRoomNumbers,
    operator.NumberRoomsAllStoreys,
    operator.SetRoomNumberLocked,
    operator.SetRoomFunction,
    operator.SetRoomFollowsWalls,
    operator.SelectRoom,
    door_operator.CheckDoorData,
    door_operator.UpdateDoorData,
    door_operator.SelectDoorResult,
    door_operator.SwitchDoorHandSide,
    prop.BIMRoomResult,
    prop.BIMRoomsProperties,
    ui.BIM_UL_room_results,
    ui.BIM_PT_rooms,
    ui.BIM_UL_door_results,
    ui.BIM_PT_door_data,
)


def register():
    bpy.types.Scene.BIMRoomsProperties = bpy.props.PointerProperty(type=prop.BIMRoomsProperties)


def unregister():
    del bpy.types.Scene.BIMRoomsProperties
