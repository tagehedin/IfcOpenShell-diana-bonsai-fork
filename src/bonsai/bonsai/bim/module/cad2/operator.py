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

import bonsai.tool as tool
from bonsai.bim.module.cad2 import drawing_trim, drawing_view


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


class ToggleDrawingWindowTrim(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.cad2_toggle_window_trim"
    bl_label = "Window Trim in Drawing"
    bl_description = (
        "Show or hide the window trim (reveal boards, sill, casings, flashings) in the active drawing. "
        "Stored in the drawing's own filter (EPset_Drawing Exclude)"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Drawing.is_drawing_active():
            cls.poll_message_set("Activate a drawing first")
            return False
        return True

    def _execute(self, context):
        drawing = tool.Ifc.get_entity(context.scene.camera)
        if not drawing_trim.is_editable(drawing):
            self.report({"ERROR"}, "This drawing's Exclude filter is a saved search - edit it in the drawing's filter")
            return {"CANCELLED"}
        drawing_trim.set_hidden(drawing, not drawing_trim.is_hidden(drawing))
        bpy.ops.bim.activate_drawing(drawing=drawing.id())  # apply the filter now
        drawing_view.request_refresh()
