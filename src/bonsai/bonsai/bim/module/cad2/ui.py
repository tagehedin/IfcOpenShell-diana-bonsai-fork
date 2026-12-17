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
import os

from bpy.types import Panel

import bonsai.tool as tool
from bonsai.bim.module.cad2 import drawing_trim, drawing_view, layer_standard


class BIM_PT_cad2_drawing_view(Panel):
    bl_label = "CAD View (DXF Colours)"
    bl_idname = "BIM_PT_cad2_drawing_view"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_drawings"

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        props = context.scene.BIMCad2Properties
        layout = self.layout
        row = layout.row(align=True)
        row.prop(props, "show_drawing_lines", text="Show Drawing Lines")
        sub = row.row(align=True)
        sub.enabled = props.show_drawing_lines
        sub.prop(props, "show_line_weights", text="", icon="MOD_THICKNESS")
        sub.operator("bim.cad2_refresh_drawing_lines", text="", icon="FILE_REFRESH")
        layout.prop(props, "radiators_as_boxes", icon="MESH_CUBE")
        if tool.Drawing.is_drawing_active():
            # diana-bonsai-fork 2026-12-11: window trim per drawing (cad2/drawing_trim.py)
            # 2026-12-16: the trim is part of the window type; only plans can leave it out
            drawing = tool.Ifc.get_entity(context.scene.camera)
            if drawing is not None and drawing_trim.is_plan(drawing):
                shown = drawing_trim.is_shown(drawing)
                layout.operator(
                    "bim.cad2_toggle_window_trim",
                    text="Window Trim: Shown" if shown else "Window Trim: Hidden",
                    icon="HIDE_OFF" if shown else "HIDE_ON",
                    depress=shown,
                )
            elif drawing is not None:
                layout.label(text="Window trim is part of the window: always shown here", icon="INFO")
        if not props.show_drawing_lines:
            return
        if not tool.Drawing.is_drawing_active():
            layout.label(text="Activate a drawing to see its lines", icon="INFO")
        elif drawing_view._state["stats"]:
            layout.label(text=drawing_view._state["stats"])
        layout.label(text="Colours and weights: Layer Properties", icon="RENDERLAYERS")


def draw_layer_settings(layout, context, linework_mode: str) -> None:
    """DXF layer names (Martin 2026-12-10): IFC classes as before, or SB11. Drawn in the drawing's
    settings, under Linework Mode."""
    props = context.scene.BIMCad2Properties
    layout.row().prop(props, "layer_standard", text="DXF Layers")
    if props.layer_standard != "SB11":
        return
    if linework_mode != "CAD2":
        layout.label(text="SB11 names need Linework Mode CAD2", icon="INFO")
        return
    box = layout.box()
    box.prop(props, "sb11_part", text="This Project")
    for link in tool.Project.get_project_props().get_loaded_links():
        row = box.row(align=True)
        row.prop(link, "sb11_part", text=os.path.basename(link.filepath))
        if link.sb11_part == "AUTO":
            row.label(text=layer_standard.guess_part(link.filepath))
