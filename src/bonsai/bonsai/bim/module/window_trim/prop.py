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
import bpy
from bpy.types import PropertyGroup


class BIMWindowTrimProperties(PropertyGroup):
    whole_family: bpy.props.BoolProperty(
        name="Also the Family's Other Variants",
        description=(
            "When a part is switched on or off, also change the other variants of this window type "
            "(FO05, FO05-2, FO05-3 ...). Off: only this type"
        ),
        default=False,
    )
