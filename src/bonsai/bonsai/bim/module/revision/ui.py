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
from bonsai.bim.module.revision import clouds, pages
from bonsai.bim.module.revision.data import MemoData


class BIM_UL_revision_sheets(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        row = layout.split(factor=0.06)
        row.prop(item, "chosen", text="")
        row = row.split(factor=0.62)
        row.label(text=item.label)
        row = row.split(factor=0.5)
        row.label(text="" if not item.clouds else "1 cloud" if item.clouds == 1 else f"{item.clouds} clouds")
        row.label(text=item.letters)


class BIM_PT_revisions(bpy.types.Panel):
    bl_label = "Changes (PM)"
    bl_idname = "BIM_PT_revisions"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_sheets"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout, data = self.layout, MemoData.get()
        layout.operator("bim.revision_make_pages", text="Drawing List", icon="PRESET").kind = pages.LIST
        if not data["supported"]:
            layout.label(text="Change memos need an IFC4 project (IFC2X3 has no dates for documents)", icon="INFO")
            layout.label(text="Revision clouds can be drawn all the same")
            return
        is_one_open = any(memo["open"] for memo in data["memos"])
        if is_one_open:
            layout.operator("bim.revision_issue_memo", icon="CHECKMARK")
        else:
            layout.operator("bim.revision_new_memo", icon="ADD")
        for n, memo in enumerate(data["memos"]):
            box = layout.box()
            row = box.row(align=True)
            row.label(
                text=f"{memo['label']}  {memo['title']}".strip(), icon="GREASEPENCIL" if memo["open"] else "FILE_TICK"
            )
            row.operator("bim.revision_edit_memo", text="", icon="PREFERENCES").memo_id = memo["id"]
            eye = "HIDE_OFF" if clouds.looked_at == memo["number"] else "HIDE_ON"
            row.operator("bim.revision_show_clouds", text="", icon=eye).number = memo["number"]
            make = row.operator("bim.revision_make_pages", text="", icon="FILE_REFRESH")
            make.kind, make.number = pages.MEMO, memo["number"]
            if memo["open"]:
                row.operator("bim.revision_delete_memo", text="", icon="X").memo_id = memo["id"]
            elif n == 0:
                row.operator("bim.revision_take_back", text="", icon="LOOP_BACK").memo_id = memo["id"]
            box.label(text=about(memo))
        if clouds.looked_at:
            layout.label(text="The clouds on the screen are not those that are printed", icon="INFO")


def about(memo: dict) -> str:
    """Open, 3 clouds   /   2027-01-02, 5 sheets, 3 clouds"""
    marked = "1 cloud" if memo["clouds"] == 1 else f"{memo['clouds']} clouds"
    if memo["open"]:
        return f"Open, {marked}"
    touched = "1 sheet" if memo["sheets"] == 1 else f"{memo['sheets']} sheets"
    return f"{memo['date']}, {touched}, {marked}"
