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
import xml.etree.ElementTree as ET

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
        # fork review 12-22: schema-aware (IFC2X3 calls the inverse DocumentReferences)
        for ref in tool.Drawing.get_document_references(info):
            if ref.Location == uri:
                return info
    return None


def write_svg(path: str, text: str) -> None:
    """Write via a temp file + os.replace, so a failed write never leaves half a file. Raises OSError."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def refresh_sheet_sizes(ifc_file, uri: str, svg_path: str) -> int:
    """fork review 12-22: after a re-run rewrote the SVG at svg_path, give every sheet layout that shows it (a
    <g data-type="reference"> whose data-id is a sheet reference with this Location) the new width and height,
    so a grown legend or schedule is not clipped. The view title moves with the bottom edge. Returns the number
    of layouts changed; layouts that cannot be read are skipped."""
    builder = sheeter.SheetBuilder()
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    root = ET.parse(svg_path).getroot()
    width = builder.convert_to_mm(root.attrib.get("width"))
    height = builder.convert_to_mm(root.attrib.get("height"))
    changed = 0
    for sheet in ifc_file.by_type("IfcDocumentInformation"):
        if sheet.Scope != "SHEET":
            continue
        ids = {str(r.id()) for r in tool.Drawing.get_document_references(sheet) if r.Location == uri}
        if not ids:
            continue
        layout_path = tool.Drawing.get_document_uri(sheet, "LAYOUT")
        if not layout_path or not os.path.exists(layout_path):
            continue
        try:
            tree = ET.parse(layout_path)
        except ET.ParseError:
            continue
        dirty = False
        for g in tree.getroot().findall(f'{sheeter.SVG}g[@data-type="reference"]'):
            if g.attrib.get("data-id") not in ids:
                continue
            content = g.find(f'{sheeter.SVG}image[@data-type="content"]')
            if content is None:
                continue
            old_height = float(content.attrib.get("height", height))
            if abs(float(content.attrib.get("width", width)) - width) < 1e-6 and abs(old_height - height) < 1e-6:
                continue
            content.attrib["width"] = str(width)
            content.attrib["height"] = str(height)
            for title in g.findall(f'{sheeter.SVG}image[@data-type="view-title"]'):
                title.attrib["y"] = str(float(title.attrib["y"]) + height - old_height)
            dirty = True
        if dirty:
            tmp = layout_path + ".tmp"
            try:
                tree.write(tmp)
                os.replace(tmp, layout_path)
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            changed += 1
    return changed


class PlaceTypeLegend(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.type_legend_place"
    bl_label = "Type Legend"
    bl_description = (
        "Write the type legend (wall layers, or door/window symbols) as an SVG reference and put it on the active "
        "sheet. Run it again to update the legend after the model has changed"
    )
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(
        items=[("WALLS", "Wall Types", ""), ("OPENINGS", "Doors and Windows", "")], name="Types"
    )
    on_sheet: bpy.props.BoolProperty(name="Place on Active Sheet", default=True)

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
