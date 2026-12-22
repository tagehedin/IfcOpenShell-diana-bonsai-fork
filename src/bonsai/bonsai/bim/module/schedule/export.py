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
"""Schedule export: to Excel (.xlsx) and onto sheets (fork, larger items, 2026-12-22).

The active schedule template is refreshed (filters, sort, grouping and Rivs rule as on screen, all pages) and written
as an .xlsx next to the IFC (schedules/<name>.xlsx): a title row, a header row, one row per schedule row; numbers as
numbers (decimal comma in Swedish Excel). The same file is registered as a Bonsai SCHEDULE document, so Bonsai turns
it into an SVG and places it on the active sheet; running the export again rewrites the file and the SVG, so the
sheet shows the current schedule at its next build. openpyxl ships with Bonsai already.
"""

import os
import re

import bpy
import ifcopenshell.api.document

import bonsai.bim.module.drawing.sheeter as sheeter
import bonsai.core.drawing as drawing_core
import bonsai.tool as tool
from bonsai.bim.module.schedule.operator import _to_number, get_schedule_props


def safe_name(name: str) -> str:
    return re.sub(r"[^\w\-. ]+", "_", name, flags=re.UNICODE).strip() or "schedule"


def write_xlsx(path: str, title: str, headers: list[str], rows: list[list[str]]) -> None:
    import openpyxl
    from openpyxl.styles import Border, Font, Side

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = safe_name(title)[:31]
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=12)
    ws.append(headers)
    thin = Side(style="thin")
    for cell in ws[2]:
        cell.font = Font(bold=True)
        cell.border = Border(bottom=thin)
    for row in rows:
        values = []
        for text in row:
            number = _to_number(text) if text not in ("", None) else None
            # 0012 and long ids stay text; fork review 12-22: no 6-digit rounding (1234567 was written 1234570)
            keep_text = number is None or re.match(r"^0\d", text.strip()) or re.fullmatch(r"\d{13,}", text.strip())
            if keep_text:
                values.append(text)
            elif abs(number - round(number)) <= 1e-6 * max(1.0, abs(number)):  # float noise: 1309.99997 -> 1310
                values.append(int(round(number)))
            else:
                values.append(float(f"{number:.12g}"))
        ws.append(values)
    for i, header in enumerate(headers, start=1):
        width = max([len(str(header))] + [len(str(r[i - 1])) for r in rows if i - 1 < len(r)])
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = min(max(width + 2, 6), 50)
    wb.save(path)


def _schedule_document(ifc_file, uri: str):
    for info in ifc_file.by_type("IfcDocumentInformation"):
        if info.Scope != "SCHEDULE":
            continue
        for ref in tool.Drawing.get_document_references(info):  # fork review 12-22: IFC2X3 safe
            if ref.Location == uri:
                return info
    return None


class ExportSchedule(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.schedule_export"
    bl_label = "Export"
    bl_description = (
        "Write the schedule (all rows, as filtered and sorted) to Excel next to the IFC; with 'on sheet' it is also "
        "placed on the active sheet. Run again to update"
    )
    bl_options = {"REGISTER", "UNDO"}

    on_sheet: bpy.props.BoolProperty(name="Place on Active Sheet", default=False)

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first (the file is written next to it).")
            return False
        props = get_schedule_props()
        if not props.templates:
            cls.poll_message_set("Add a schedule first.")
            return False
        return True

    def _execute(self, context):
        if bpy.ops.bim.refresh_schedule() != {"FINISHED"}:
            return {"CANCELLED"}
        props = get_schedule_props()
        template = props.templates[props.active_template_index]
        headers = [c.name for c in template.columns]
        rows = [[cell.value for cell in row.cells] for row in props.rows]
        uri = f"schedules/{safe_name(template.name)}.xlsx"
        path = tool.Ifc.resolve_uri(uri)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            write_xlsx(path, template.name, headers, rows)
        except PermissionError:
            self.report({"ERROR"}, f"{os.path.basename(path)} is open in another program; close it and try again.")
            return {"CANCELLED"}
        ifc_file = tool.Ifc.get()
        info = _schedule_document(ifc_file, uri)
        placed = False
        if self.on_sheet:
            if info is None:
                drawing_core.add_document(tool.Ifc, tool.Drawing, "SCHEDULE", uri=uri)
                info = _schedule_document(ifc_file, uri)
                info.Name = template.name
            tool.Drawing.create_svg_schedule(info)
            placed = self._place(ifc_file, info)
        elif info is not None:
            tool.Drawing.create_svg_schedule(info)  # already on sheets: keep their SVG current
        self.report({"INFO"}, f"{len(rows)} rows written to {uri}" + (" and placed on the sheet." if placed else "."))
        return {"FINISHED"}

    def _place(self, ifc_file, info) -> bool:
        dprops = tool.Drawing.get_document_props()
        if not len(dprops.sheets):
            self.report({"WARNING"}, "No sheet to place it on.")
            return False
        try:
            sheet = ifc_file.by_id(tool.Drawing.get_active_sheet().ifc_definition_id)
        except (StopIteration, RuntimeError):  # fork review 12-22: no sheet item at or above the active row
            self.report({"WARNING"}, "Select a sheet in the Sheets list to place it on.")
            return False
        location = tool.Drawing.get_path_with_ext(tool.Drawing.get_document_references(info)[0].Location, "svg")
        references = tool.Drawing.get_document_references(sheet)
        if any(r.Location == location for r in references):
            return False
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
            Location=location,
            Description="SCHEDULE",
        )
        ifcopenshell.api.document.edit_reference(ifc_file, reference=reference, attributes=attributes)
        sheeter.SheetBuilder().add_document(reference, info, sheet)
        tool.Drawing.import_sheets()
        return True
