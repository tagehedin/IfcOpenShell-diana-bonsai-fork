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
from bpy.props import BoolProperty, CollectionProperty, FloatVectorProperty, IntProperty, StringProperty


class BIMColourSchemeRow(bpy.types.PropertyGroup):
    value: StringProperty(name="Value")
    colour: FloatVectorProperty(name="Colour", subtype="COLOR_GAMMA", size=3, min=0.0, max=1.0, default=(1, 1, 1))
    count: IntProperty()


class BIMColourSchemeProperties(bpy.types.PropertyGroup):
    # fork review 12-22: the GlobalId of the drawing the list shows (a step id can be reused after undo/reload)
    drawing_guid: StringProperty(default="")
    property: StringProperty(
        name="Property",
        description="What to colour by: Pset.Property (e.g. AS_Rum.Rumsfunktion), Name or LongName",
        default="AS_Rum.Rumsfunktion",
    )
    legend: BoolProperty(
        name="Colour Legend", description="Write a legend with value and area on the drawing", default=True
    )
    rows: CollectionProperty(type=BIMColourSchemeRow)
