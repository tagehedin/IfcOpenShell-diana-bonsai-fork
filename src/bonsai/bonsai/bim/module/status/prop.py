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
from bpy.props import BoolProperty, IntProperty, StringProperty
from bpy.types import PropertyGroup


class BIMRenovationStatusProperties(PropertyGroup):
    colour_mode: BoolProperty(name="Colour by Status", default=False)
    # statuses hidden in the viewport, space separated ("DEMOLISH NONE")
    hidden_statuses: StringProperty(default="")
    has_checked: BoolProperty(default=False)
    check_count: IntProperty(default=0)
    check_messages: StringProperty(default="")
