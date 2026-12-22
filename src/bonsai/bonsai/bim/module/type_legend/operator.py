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
from bonsai.bim.module.type_legend import logic


def _reference_document(ifc_file, uri: str):
    for info in ifc_file.by_type("IfcDocumentInformation"):
        if info.Scope != "REFERENCE":
            continue
        for ref in getattr(info, "HasDocumentReferences", None) or []:
            if ref.Location == uri:
                return info
    return None


class PlaceTypeLegend(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.type_legend_place"
    bl_label = "Teckenförklaring"
    bl_description = (
        "Write the type legend (wall layers, or door/window symbols) as an SVG reference and put it on the active "
        "sheet. Run it again to update the legend after the model has changed"
    )
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(
        items=[("WALLS", "Väggtyper", ""), ("OPENINGS", "Dörrar och fönster", "")], name="Typer"
    )
    on_sheet: bpy.props.BoolProperty(name="Lägg på aktivt ark", default=True)

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first (the legend is stored next to it).")
            return False
        return True

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        text, n = logic.build(ifc_file, self.kind)
        if not n:
            self.report({"WARNING"}, "No types of that kind are in use.")
            return {"CANCELLED"}
        uri = f"references/{logic.KINDS[self.kind][1]}"
        path = tool.Ifc.resolve_uri(uri)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        info = _reference_document(ifc_file, uri)
        if info is None:
            drawing_core.add_document(tool.Ifc, tool.Drawing, "REFERENCE", uri=uri)
            info = _reference_document(ifc_file, uri)
            info.Name = f"Teckenförklaring {logic.KINDS[self.kind][0].lower()}"
        placed = False
        props = tool.Drawing.get_document_props()
        if self.on_sheet and len(props.sheets):
            sheet = ifc_file.by_id(tool.Drawing.get_active_sheet().ifc_definition_id)
            references = tool.Drawing.get_document_references(sheet)
            if not any(r.Location == uri for r in references):
                reference = ifcopenshell.api.document.add_reference(ifc_file, information=sheet)
                attributes = tool.Drawing.generate_reference_attributes(
                    reference,
                    Identification=str(
                        len(
                            [
                                r
                                for r in references
                                if tool.Drawing.get_reference_description(r) in ("DRAWING", "SCHEDULE", "REFERENCE")
                            ]
                        )
                        + 1
                    ),
                    Location=uri,
                    Description="REFERENCE",
                )
                ifcopenshell.api.document.edit_reference(ifc_file, reference=reference, attributes=attributes)
                sheeter.SheetBuilder().add_document(reference, info, sheet)
                placed = True
            tool.Drawing.import_sheets()
        self.report({"INFO"}, f"Legend with {n} types written" + (" and placed on the sheet." if placed else "."))
        return {"FINISHED"}
