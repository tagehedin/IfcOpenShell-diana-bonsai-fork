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
import bpy

from bonsai.bim.module.cad2 import drawing_view


class RefreshCad2DrawingLines(bpy.types.Operator):
    bl_idname = "bim.cad2_refresh_drawing_lines"
    bl_label = "Refresh Drawing Lines"
    bl_description = "Recompute the drawing lines, e.g. after the model has changed"
    bl_options = {"REGISTER"}

    def execute(self, context):
        context.scene.BIMCad2Properties.refresh_count += 1
        drawing_view.request_refresh()
        for area in context.screen.areas if context.screen else ():
            if area.type == "VIEW_3D":
                area.tag_redraw()
        return {"FINISHED"}
