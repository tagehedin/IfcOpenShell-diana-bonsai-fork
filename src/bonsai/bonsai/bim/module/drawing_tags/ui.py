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
from bpy.types import Panel

import bonsai.tool as tool


class BIM_PT_drawing_tags(Panel):
    bl_label = "Tag Drawing"
    bl_idname = "BIM_PT_drawing_tags"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_drawings"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        props = context.scene.BIMDrawingTagsProperties
        layout = self.layout
        col = layout.column(align=True)
        col.prop(props, "littera")
        col.prop(props, "rooms")
        col.prop(props, "walls")
        col.prop(props, "fire")
        if any(link.is_loaded and not link.is_hidden for link in tool.Project.get_project_props().links):
            col.prop(props, "linked")
        col = layout.column(align=True)
        col.prop(props, "fill_type_marks")
        col.prop(props, "own_marks")
        col.prop(props, "calculate_room_areas")
        if not tool.Drawing.is_drawing_active():
            layout.label(text="Activate a drawing to tag it", icon="INFO")
        layout.operator("bim.tag_drawing", icon="FONT_DATA")
