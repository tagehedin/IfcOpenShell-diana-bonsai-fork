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
from bonsai.bim.module.colour_scheme import core
from bonsai.bim.module.colour_scheme.operator import active_drawing
from bonsai.bim.module.drawing_template.ui import draw_template_warning


class BIM_PT_colour_scheme(bpy.types.Panel):
    bl_label = "Colour Scheme"
    bl_idname = "BIM_PT_colour_scheme"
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
        drawing = active_drawing()
        if drawing is None:
            layout.label(text="Activate a drawing to colour its rooms.", icon="INFO")
            return
        draw_template_warning(layout, tool.Ifc.get(), drawing, "colours")  # fork review 12-22
        props = context.scene.BIMColourSchemeProperties
        if props.drawing_guid != drawing.GlobalId:
            has = core.scheme_of(drawing) is not None
            layout.label(text=f"{drawing.Name}: " + ("has a colour scheme" if has else "no colour scheme"))
            layout.operator("bim.colour_scheme_read", text="Show" if has else "New Colour Scheme", icon="COLOR")
            return
        layout.prop(props, "property")
        layout.operator("bim.colour_scheme_values", icon="FILE_REFRESH")
        col = layout.column(align=True)
        for row in props.rows:
            r = col.row(align=True)
            r.prop(row, "colour", text="")
            r.label(text=f"{row.value}  ({row.count})")
        layout.prop(props, "legend")
        row = layout.row(align=True)
        row.operator("bim.colour_scheme_save", icon="FILE_TICK")
        row.operator("bim.colour_scheme_remove", text="", icon="X")
