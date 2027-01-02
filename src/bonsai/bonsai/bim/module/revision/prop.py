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


class BIMRevisionSheetChoice(bpy.types.PropertyGroup):
    sheet_id: IntProperty()
    label: StringProperty()
    chosen: BoolProperty(name="", default=False)
    letters: StringProperty()
    clouds: IntProperty()


class BIMRevisionProperties(bpy.types.PropertyGroup):
    new_text: StringProperty(name="Text", description="What the issue is, e.g. Bygghandling, Ändring 1")
    new_date: StringProperty(name="Date", description="YYYY-MM-DD; empty = today")
    choices: CollectionProperty(type=BIMRevisionSheetChoice)
    active_issue: IntProperty()
    active_choice: IntProperty()
    without_words: IntProperty()
