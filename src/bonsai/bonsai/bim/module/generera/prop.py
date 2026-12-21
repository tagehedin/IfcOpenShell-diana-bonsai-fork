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
from bpy.props import BoolProperty, CollectionProperty, IntProperty, StringProperty


class BIMGenereraRow(bpy.types.PropertyGroup):
    kind: StringProperty()  # STEP, CHANGE, PROBLEM, NOTE
    label: StringProperty()
    message: StringProperty()
    element_id: IntProperty()


class BIMGenereraProperties(bpy.types.PropertyGroup):
    do_rooms: BoolProperty(
        name="Rooms Follow Walls",
        default=True,
        description="Reshape rooms whose walls moved (rooms set to keep their own shape are left)",
    )
    do_numbers: BoolProperty(
        name="Number New Rooms", default=True, description="Rooms without a number get one; no room is renumbered"
    )
    do_room_data: BoolProperty(
        name="Room Data", default=True, description="Area, perimeter, skirting, door and window area, free height"
    )
    do_doors: BoolProperty(
        name="Doors and Windows", default=True, description="From/To room, hand and door numbers, as Update Doors"
    )
    do_bip: BoolProperty(
        name="BIP", default=True, description="BIP codes on every element (skipped for models made in another program)"
    )
    rows: CollectionProperty(type=BIMGenereraRow)
    active_row: IntProperty()
    title: StringProperty()
