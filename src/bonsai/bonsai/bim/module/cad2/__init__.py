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
"""CAD2 (diana-bonsai-fork): the fork's CAD drawing function, step one of which is the CAD2 engine
(cad2engine.py), a fast viewport drawing layer shared by the measurement tools, clash and, later,
CAD annotations. Named cad2 because upstream Bonsai already has its own `cad` module (CAD Tool:
trim, fillet, offset); a fork-only name can never collide with upstream in a merge.

drawing_view.py shows the active drawing's cut and projection lines in their DXF layer colours.
"""

import bpy

from . import aci_picker, drawing_standard, drawing_view, layer_colours, line_weights, operator, prop, ui

classes = (
    prop.BIMCad2Properties,
    operator.RefreshCad2DrawingLines,
    operator.ToggleDrawingWindowTrim,
    operator.ToggleDrawingVoidCrosses,
    operator.ToggleSurfaceColours,
    operator.TogglePresentation,
    aci_picker.Cad2AciPicker,
    aci_picker.Cad2SetAci,
    aci_picker.Cad2StepAci,
    *layer_colours.CLASSES_TO_REGISTER,
    *line_weights.CLASSES_TO_REGISTER,
    *drawing_standard.CLASSES_TO_REGISTER,
    ui.BIM_PT_cad2_drawing_view,
)


def register():
    bpy.types.Scene.BIMCad2Properties = bpy.props.PointerProperty(type=prop.BIMCad2Properties)
    drawing_view.install()
    aci_picker.register_icons()


def unregister():
    drawing_view.uninstall()
    aci_picker.unregister_icons()
    del bpy.types.Scene.BIMCad2Properties
