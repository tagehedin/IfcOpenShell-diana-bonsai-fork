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

ICONS = {"STEP": "TRIA_RIGHT", "CHANGE": "FILE_REFRESH", "PROBLEM": "ERROR", "NOTE": "INFO"}


class BIM_UL_generera_rows(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        row = layout.row(align=True)
        if item.kind == "STEP":
            row.label(text=f"{item.label}: {item.message}", icon=ICONS["STEP"])
            return
        row.label(text=item.label, icon=ICONS.get(item.kind, "DOT"))
        if item.element_id:
            row.operator("bim.generera_select", text="", icon="RESTRICT_SELECT_OFF").element_id = item.element_id


class BIM_PT_generera(bpy.types.Panel):
    bl_label = "Generera"
    bl_idname = "BIM_PT_generera"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        props = context.scene.BIMGenereraProperties
        col = layout.column(align=True)
        for name in ("do_rooms", "do_numbers", "do_room_data", "do_doors", "do_bip"):
            col.prop(props, name)
        row = layout.row(align=True)
        row.operator("bim.generera_check", icon="VIEWZOOM")
        row.operator("bim.generera", icon="PLAY")
        if props.rows:
            layout.label(text=props.title)
            layout.template_list("BIM_UL_generera_rows", "", props, "rows", props, "active_row", rows=6)
            if 0 <= props.active_row < len(props.rows) and props.rows[props.active_row].message:
                box = layout.box()
                for line in _wrap(props.rows[props.active_row].message):
                    box.label(text=line)


def _wrap(text: str, width: int = 48) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        if len(line) + len(word) + 1 > width and line:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        lines.append(line)
    return lines
