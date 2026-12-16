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

from typing import TYPE_CHECKING

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty
from bpy.types import PropertyGroup


class BIMRoomResult(PropertyGroup):
    space_id: IntProperty(name="Space ID")
    label: StringProperty(name="Room")
    status: StringProperty(name="Status")
    message: StringProperty(name="Message")

    if TYPE_CHECKING:
        space_id: int
        label: str
        status: str
        message: str


class BIMRoomsProperties(PropertyGroup):
    results: CollectionProperty(name="Results", type=BIMRoomResult)
    active_result_index: IntProperty(name="Active Result", default=0)
    storey_name: StringProperty(name="Storey")

    # Door and window data (door_core.py)
    door_results: CollectionProperty(name="Door Results", type=BIMRoomResult)
    active_door_result_index: IntProperty(name="Active Door Result", default=0)
    door_results_title: StringProperty(name="Door Results Title")
    door_number_format: EnumProperty(
        name="Door Number",
        description="How a door number is made from the number of the room it belongs to",
        items=[
            ("DASH_LETTER", "1012-A, 1012-B", "Room number, dash and a letter"),
            ("DOT_NUMBER", "1012.1, 1012.2", "Room number, dot and a running number"),
            ("LETTER", "1012A, 1012B", "Room number and a letter"),
        ],
        default="DASH_LETTER",
    )
    door_lone_without_suffix: BoolProperty(
        name="Only Door Gets the Room Number",
        description="A room's only door gets just the room number (1012), without a letter",
        default=True,
    )
    door_room_rule: EnumProperty(
        name="Door Belongs To",
        description="Which of the two rooms beside a door gives the door its number",
        items=[
            (
                "NOT_COMMUNICATION",
                "Room That Is Not a Corridor",
                "The room that is not a corridor, hall, entrance, stair, lift or lobby. If both or neither "
                "are, the room the door opens into",
            ),
            ("TO_ROOM", "Room It Opens Into", "The room on the side the door opens towards (Till rum)"),
            ("FROM_ROOM", "Room It Opens From", "The room on the other side (Från rum)"),
        ],
        default="NOT_COMMUNICATION",
    )
    door_renumber_all: BoolProperty(
        name="Renumber All",
        description=(
            "Also give new numbers to doors whose number still fits their room. Numbers typed by hand "
            "are still kept unless you also choose to replace them"
        ),
        default=False,
    )
    door_replace_typed: BoolProperty(
        name="Replace Numbers Typed by Hand",
        description=(
            "Also renumber doors whose number was typed by hand or comes from another program. "
            "Normally those are kept and no other door gets the same number"
        ),
        default=False,
    )

    if TYPE_CHECKING:
        results: bpy.types.bpy_prop_collection_idprop[BIMRoomResult]
        active_result_index: int
        storey_name: str
        door_results: bpy.types.bpy_prop_collection_idprop[BIMRoomResult]
        active_door_result_index: int
        door_results_title: str
        door_number_format: str
        door_lone_without_suffix: bool
        door_room_rule: str
        door_renumber_all: bool
        door_replace_typed: bool
