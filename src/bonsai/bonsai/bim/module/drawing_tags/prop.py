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

# This file was generated with the assistance of an AI coding tool.
from bpy.props import BoolProperty
from bpy.types import PropertyGroup


class BIMDrawingTagsProperties(PropertyGroup):
    littera: BoolProperty(
        name="Door and Window Type Marks",
        description="Tag every door and window in the drawing with its type mark, e.g. D9-1",
        default=True,
    )
    rooms: BoolProperty(
        name="Rooms",
        description="Tag every room with its name, number and floor area",
        default=True,
    )
    walls: BoolProperty(
        name="Wall Types",
        description="Tag every cut wall with its type mark, in the middle of its longest stretch without openings",
        default=True,
    )
    fire: BoolProperty(
        name="Fire Class",
        description="Tag walls, doors and windows that have a fire rating (e.g. EI60) with it",
        default=True,
    )
    linked: BoolProperty(
        name="Linked Models Too",
        description="Tag the walls, doors and windows of linked models too, not their rooms",
        default=True,
    )
    fill_type_marks: BoolProperty(
        name="Fill Missing Type Marks",
        description=(
            "When a type has no type mark and its name starts with one, set it from that first word "
            '("DT10-12 Hall door" gets "DT10-12"; "Gyproc ..." is left alone). '
            "Off: such elements get no type mark tag"
        ),
        default=True,
    )
    own_marks: BoolProperty(
        name="Each Door's Own Mark",
        description="Tag doors and windows with their own mark (D9-1-2) instead of their type's (D9-1)",
        default=False,
    )
    calculate_room_areas: BoolProperty(
        name="Calculate Missing Room Areas",
        description=(
            "Rooms without a floor area quantity get one calculated from their shape (Bonsai's quantity "
            "take-off), so the room tag can show it"
        ),
        default=True,
    )
