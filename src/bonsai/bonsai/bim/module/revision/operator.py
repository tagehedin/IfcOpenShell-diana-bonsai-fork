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
import datetime

import bpy

import bonsai.tool as tool
from bonsai.bim.module.revision import core


def _poll(cls) -> bool:
    ifc_file = tool.Ifc.get()
    if ifc_file is None:
        cls.poll_message_set("Open or start an IFC project first.")
        return False
    if not core.supported(ifc_file):
        cls.poll_message_set("Issues need an IFC4 file (IFC2X3 sheets have no revision date).")
        return False
    return True


class NewIssue(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.revision_new_issue"
    bl_label = "Ny utgåva…"
    bl_description = "Issue the ticked sheets: each gets its next revision letter (A, B, C …) with this date and text"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _poll(cls):
            return False
        if not core.sheets(tool.Ifc.get()):
            cls.poll_message_set("There are no sheets yet.")
            return False
        return True

    def invoke(self, context, event):
        props = context.scene.BIMRevisionProperties
        props.new_date = datetime.date.today().isoformat()
        props.choices.clear()
        for sheet in sorted(core.sheets(tool.Ifc.get()), key=lambda s: s.Identification or ""):
            item = props.choices.add()
            item.sheet_id = sheet.id()
            item.label = f"{sheet.Identification or ''} {sheet.Name or ''}  ({sheet.Revision or core.NO_REVISION})"
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        props = context.scene.BIMRevisionProperties
        layout = self.layout
        layout.prop(props, "new_text")
        layout.prop(props, "new_date")
        row = layout.row(align=True)
        row.operator("bim.revision_choose_all", text="Markera alla").chosen = True
        row.operator("bim.revision_choose_all", text="Inga").chosen = False
        col = layout.column(align=True)
        for item in props.choices:
            col.prop(item, "chosen", text=item.label)

    def _execute(self, context):
        props = context.scene.BIMRevisionProperties
        ifc_file = tool.Ifc.get()
        chosen = [ifc_file.by_id(c.sheet_id) for c in props.choices if c.chosen]
        if not chosen:
            self.report({"ERROR"}, "Tick at least one sheet.")
            return {"CANCELLED"}
        if not props.new_text.strip():
            self.report({"ERROR"}, "Write what the issue is, e.g. Bygghandling.")
            return {"CANCELLED"}
        try:
            datetime.date.fromisoformat(props.new_date.strip() or datetime.date.today().isoformat())
        except ValueError:
            self.report({"ERROR"}, "The date must be YYYY-MM-DD.")
            return {"CANCELLED"}
        core.add_issue(ifc_file, props.new_text.strip(), props.new_date.strip(), chosen)
        tool.Drawing.import_sheets()
        self.report({"INFO"}, f"{len(chosen)} sheets issued: {props.new_text.strip()}.")


class ChooseAll(bpy.types.Operator):
    bl_idname = "bim.revision_choose_all"
    bl_label = "Choose All"
    bl_options = {"INTERNAL"}

    chosen: bpy.props.BoolProperty()

    def execute(self, context):
        for item in context.scene.BIMRevisionProperties.choices:
            item.chosen = self.chosen
        return {"FINISHED"}


class RemoveIssue(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.revision_remove_issue"
    bl_label = "Remove Issue"
    bl_description = "Remove this issue and its revision letters on the sheets (the sheets stay)"
    bl_options = {"REGISTER", "UNDO"}

    issue_id: bpy.props.IntProperty()

    @classmethod
    def poll(cls, context):
        return _poll(cls)

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        try:
            issue = ifc_file.by_id(self.issue_id)
        except RuntimeError:
            return {"CANCELLED"}
        n = core.remove_issue(ifc_file, issue)
        tool.Drawing.import_sheets()
        self.report({"INFO"}, f"Issue removed from {n} sheets.")
