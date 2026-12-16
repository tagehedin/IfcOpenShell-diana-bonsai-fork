# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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

from typing import TYPE_CHECKING, Union

import bpy
from bpy.props import BoolProperty, CollectionProperty, IntProperty, StringProperty
from bpy.types import PropertyGroup

import bonsai.tool as tool


class BIMBlockDefinition(PropertyGroup):
    name: StringProperty(name="Name")

    if TYPE_CHECKING:
        name: str


class BIMBlockProperties(PropertyGroup):
    block_definitions: CollectionProperty(name="Block Definitions", type=BIMBlockDefinition)
    active_block_index: IntProperty(name="Active Block Index", default=0)
    # bim_block_id of the instance currently being edited, "definition:<name>" when the block's
    # original is edited, or "" if none (see block/guard.py)
    editing_instance_id: StringProperty(name="Editing Instance ID", default="")
    # Highest IFC id when Edit Block started: elements made after it may join the block at Finish.
    editing_start_id: IntProperty(name="Editing Start ID", default=0)
    select_whole_copy: BoolProperty(
        name="Click Selects Whole Copy",
        default=True,
        description=(
            "A click on an element of a block copy selects the whole copy; a second click picks the element "
            "alone. Turn off to always select single elements"
        ),
    )

    if TYPE_CHECKING:
        block_definitions: bpy.types.bpy_prop_collection_idprop[BIMBlockDefinition]
        active_block_index: int
        editing_instance_id: str
        editing_start_id: int
        select_whole_copy: bool

    @property
    def active_block(self) -> Union[BIMBlockDefinition, None]:
        return tool.Blender.get_active_uilist_element(self.block_definitions, self.active_block_index)

    @property
    def is_editing(self) -> bool:
        return bool(self.editing_instance_id)
