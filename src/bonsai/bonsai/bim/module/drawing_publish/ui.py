# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Dion Moult <dion@thinkmoult.com>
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


class BIM_PT_publish_drawing_set(Panel):
    bl_label = "Publish Drawing Set"
    bl_idname = "BIM_PT_publish_drawing_set"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_sheets"

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        props = context.scene.BIMPublishSetProperties
        layout = self.layout
        layout.operator("bim.publish_drawing_set", icon="EXPORT", text="Publish Drawing Set...")
        if props.last_message:
            box = layout.box()
            col = box.column(align=True)
            # Blender labels don't wrap: show the message in short lines
            words, line = props.last_message.split(), ""
            for word in words:
                if len(line) + len(word) > 60:
                    col.label(text=line)
                    line = ""
                line = f"{line} {word}".strip()
            if line:
                col.label(text=line)
            if props.last_folder:
                box.operator("bim.open_publish_folder", icon="FILE_FOLDER")
