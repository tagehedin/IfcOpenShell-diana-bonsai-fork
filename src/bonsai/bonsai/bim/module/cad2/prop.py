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

from bpy.props import BoolProperty, EnumProperty, IntProperty
from bpy.types import PropertyGroup

from bonsai.bim.module.cad2 import layer_standard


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
    # Martin 2026-12-10: DXF layers follow SB11 (BSAB 96), the office standard.
    layer_standard: EnumProperty(
        name="DXF Layer Names",
        description="How the drawing export names its DXF layers",
        items=[
            ("SB11", "SB11 (BSAB 96)", "SB11 layer names, e.g. A-27C---E-N, with the office colours and linetypes"),
            ("IFC", "IFC Classes", "One layer per IFC class, e.g. IfcWall-cut, with the Layer Properties colours"),
        ],
        default="SB11",
        update=_redraw,
    )
    sb11_part: EnumProperty(
        name="SB11 Part",
        description="Who is responsible for this project's own elements: the first two characters of their "
        "SB11 layer names (links have their own, under Linked Projects to Draw)",
        items=[(code, f"{code} {name}", name) for code, name in layer_standard.PARTS.items()],
        default="A-",
        update=_redraw,
    )
    refresh_count: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
