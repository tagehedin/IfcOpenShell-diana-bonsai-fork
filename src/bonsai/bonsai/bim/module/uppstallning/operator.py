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
import os

import bpy
import ifcopenshell.api.document

import bonsai.bim.module.drawing.sheeter as sheeter
import bonsai.core.drawing as drawing_core
import bonsai.tool as tool
from bonsai.bim.module.type_legend.operator import _reference_document, refresh_sheet_sizes, write_svg
from bonsai.bim.module.uppstallning import logic


class PlaceUppstallning(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_uppstallning_place"
    bl_label = "Door/Window Elevations"
    bl_description = (
        "Write the door or window schedule with elevations (1:50), dimensions, type marks (littera), plan symbols and a property "
        "table as an SVG reference, and put it on the active sheet. Run it again to update it"
    )
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(
        items=[("DOORS", "Doors", ""), ("WINDOWS", "Windows and Glazed Partitions", "")], name="Types"
    )
    prefix: bpy.props.StringProperty(
        name="Type Mark Starts With",
        description="Only types whose type mark (littera) starts with this, e.g. DT or YD, YGP (one schedule per category); empty = all",
    )
    on_sheet: bpy.props.BoolProperty(name="Place on Active Sheet", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=320)

    def draw(self, context):
        self.layout.prop(self, "prefix")
        self.layout.prop(self, "on_sheet")

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first (the schedule is stored next to it).")
            return False
        return True

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        text, n = logic.build(ifc_file, self.kind, self.prefix)
        if not n:
            self.report({"WARNING"}, "No types of that kind (and type mark) are in use.")
            return {"CANCELLED"}
        uri = f"references/{logic.file_name(self.kind, self.prefix)}"
        path = tool.Ifc.resolve_uri(uri)
        try:
            write_svg(path, text)
        except OSError:
            self.report({"WARNING"}, f"{os.path.basename(path)} is open in another program; close it and run again")
            return {"CANCELLED"}
        refresh_sheet_sizes(ifc_file, uri, path)
        info = _reference_document(ifc_file, uri)
        if info is None:
            drawing_core.add_document(tool.Ifc, tool.Drawing, "REFERENCE", uri=uri)
            info = _reference_document(ifc_file, uri)
            tags = ", ".join(logic.prefixes(self.prefix))
            info.Name = f"Uppställning {logic.KINDS[self.kind][0].lower()}" + (f" {tags}" if tags else "")
        placed = False
        props = tool.Drawing.get_document_props()
        if self.on_sheet and len(props.sheets):
            sheet = ifc_file.by_id(tool.Drawing.get_active_sheet().ifc_definition_id)
            references = tool.Drawing.get_document_references(sheet)
            if not any(r.Location == uri for r in references):
                reference = ifcopenshell.api.document.add_reference(ifc_file, information=sheet)
                count = len(
                    [
                        r
                        for r in references
                        if tool.Drawing.get_reference_description(r) in ("DRAWING", "SCHEDULE", "REFERENCE")
                    ]
                )
                attributes = tool.Drawing.generate_reference_attributes(
                    reference, Identification=str(count + 1), Location=uri, Description="REFERENCE"
                )
                ifcopenshell.api.document.edit_reference(ifc_file, reference=reference, attributes=attributes)
                sheeter.SheetBuilder().add_document(reference, info, sheet)
                placed = True
            tool.Drawing.import_sheets()
        self.report(
            {"INFO"},
            f"Door/window elevations with {n} types written" + (" and placed on the sheet." if placed else "."),
        )
        return {"FINISHED"}
