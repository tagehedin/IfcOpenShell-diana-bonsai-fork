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
from bonsai.bim.module.revision import core


class BIM_PT_revisions(bpy.types.Panel):
    bl_label = "Utgåvor"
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
        layout = self.layout
        ifc_file = tool.Ifc.get()
        if not core.supported(ifc_file):
            layout.label(text="Issues need an IFC4 file.", icon="INFO")
            return
        layout.operator("bim.revision_new_issue", icon="ADD")
        all_sheets = core.sheets(ifc_file)
        for issue in reversed(core.issues(ifc_file)):
            row = layout.row(align=True)
            n = sum(1 for s in all_sheets if core.sheet_letter_for_issue(s, issue))
            row.label(text=f"{issue.Identification}. {core.issue_label(issue)}  ({n} sheets)", icon="FILE_TICK")
            row.operator("bim.revision_remove_issue", text="", icon="X").issue_id = issue.id()
