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

import bonsai.tool as tool
from bonsai.bim.module.drawing_template import core
from bonsai.bim.module.drawing_template.operator import _active_drawing


def draw_template_warning(layout, ifc_file, drawing, group: str) -> None:
    """fork review 12-22: a warning in a panel whose setting the drawing's view template overwrites."""
    if drawing is None or (name := core.controlling_template(ifc_file, drawing, group)) is None:
        return
    col = layout.column(align=True)
    col.label(text=f"Controlled by view template {name}:", icon="ERROR")
    col.label(text="changes here are replaced when the template is applied")


class BIM_PT_drawing_templates(bpy.types.Panel):
    bl_label = "View Templates"
    bl_idname = "BIM_PT_drawing_templates"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_drawings"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        ifc_file = tool.Ifc.get()
        active = _active_drawing()
        if active is not None:
            current = core.template_of(active)
            row = layout.row(align=True)
            row.label(
                text=f"{active.Name}: " + (f"follows {current}" if current else "no view template"), icon="CAMERA_DATA"
            )
            if current:
                row.operator("bim.drawing_template_detach", text="", icon="UNLINKED")
        layout.operator("bim.drawing_template_create", icon="ADD")
        for name, data in core.templates(ifc_file).items():
            box = layout.box()
            row = box.row(align=True)
            n = len(core.drawings_using(ifc_file, name))
            row.label(text=f"{name}  ({n})", icon="PRESET")
            row.operator("bim.drawing_template_apply", text="", icon="CHECKBOX_HLT").template = name
            row.operator("bim.drawing_template_edit", text="", icon="GREASEPENCIL").template = name
            row.operator("bim.drawing_template_remove", text="", icon="X").template = name
            box.label(text="Controls: " + ", ".join(core.GROUP_LABELS[g] for g in data["controls"]) or "-")
