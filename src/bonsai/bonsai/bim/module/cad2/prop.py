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
"""CAD2 settings (Scene.BIMCad2Properties)."""

from bpy.props import BoolProperty, IntProperty
from bpy.types import PropertyGroup


def _redraw(self, context):
    for area in context.screen.areas if context.screen else ():
        if area.type == "VIEW_3D":
            area.tag_redraw()


class BIMCad2Properties(PropertyGroup):
    show_drawing_lines: BoolProperty(
        name="Show Drawing Lines",
        description="Show the active drawing's cut and projection lines in the viewport, in their DXF layer colours",
        default=False,
        update=_redraw,
    )
    show_line_weights: BoolProperty(
        name="Line Weights",
        description="Draw lines thicker or thinner according to each layer's line weight",
        default=True,
        update=_redraw,
    )
    radiators_as_boxes: BoolProperty(
        name="Radiators as Boxes",
        description=(
            "Draw each radiator (IfcSpaceHeater, or an element typed by IfcSpaceHeaterType) as one box "
            "fitted around it, instead of its ribs and valves. Hidden lines are still removed. Applies to "
            "the CAD View and to drawings made with Linework Mode CAD2"
        ),
        default=True,
        update=_redraw,
    )
    refresh_count: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
