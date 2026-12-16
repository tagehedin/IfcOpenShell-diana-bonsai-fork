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

# This file was generated with the assistance of an AI coding tool.

from typing import TYPE_CHECKING

from bpy.props import BoolProperty, StringProperty
from bpy.types import PropertyGroup


class BIMHealthProperties(PropertyGroup):
    check_on_save: BoolProperty(
        name="Check on Save",
        description=(
            "After every Save IFC, run a quick check of the model's structure (under half a second) and warn "
            "if something is broken. The save itself is never stopped"
        ),
        default=True,
    )
    run_schema: BoolProperty(
        name="Schema Check",
        description=(
            "Also check the whole file against the IFC schema (ifcopenshell.validate). "
            "Thorough, but takes from seconds to minutes on large models"
        ),
        default=True,
    )
    ids_path: StringProperty(
        name="IDS File",
        description=(
            "Optional IDS file (information delivery specification) with the delivery requirements. "
            "Check Model checks this model against it; Check Links checks the loaded links"
        ),
        subtype="FILE_PATH",
        default="",
    )
    ignored: StringProperty(
        name="Ignored Rules",
        description="Rules the user chose to ignore in this project (comma separated rule ids)",
        default="",
        options={"HIDDEN"},
    )
    show_ignored: BoolProperty(name="Show Ignored Rules", default=False)
    show_settings: BoolProperty(name="Settings", default=False)

    if TYPE_CHECKING:
        check_on_save: bool
        run_schema: bool
        ids_path: str
        ignored: str
        show_ignored: bool
        show_settings: bool
