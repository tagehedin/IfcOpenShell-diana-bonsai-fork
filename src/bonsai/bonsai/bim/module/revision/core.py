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
"""Utgåvor: drawing issues and per-sheet revisions (fork, batch 7a-7, 2026-12-21). IFC4/IFC4X3 only.

Storage, all standard IFC:
- an issue = IfcDocumentInformation, Scope "ISSUE", on the project: Identification = running number, Name = the
  issue text ("Bygghandling"), CreationTime = its date;
- per sheet and issue a record = IfcDocumentInformation, Scope "REVISION", child of the sheet (the parent is the
  current version, children older revisions, as the IFC docs describe): Identification = the sheet's letter,
  Name = the issue text, CreationTime = the date, Purpose = the issue's Identification;
- the sheet's own Revision and LastRevisionTime = its newest record (title blocks and the drawing register read
  them).
- fork review 12-22: the sheet's Revision from before its first issue (when it had one) is kept in the Revision
  attribute of its oldest record, and given back when the last issue on the sheet is removed.
No relationship from an issue to its sheets: removing an issue would then delete the sheets with it
(remove_information removes related documents recursively).
"""

from __future__ import annotations

import datetime
from typing import Optional

import ifcopenshell
import ifcopenshell.api.document

ISSUE = "ISSUE"
REVISION = "REVISION"
NO_REVISION = "-"


def supported(ifc_file) -> bool:
    return ifc_file is not None and ifc_file.schema != "IFC2X3"


def sheets(ifc_file) -> list:
    return [d for d in ifc_file.by_type("IfcDocumentInformation") if d.Scope == "SHEET"]


def issues(ifc_file) -> list:
    out = [d for d in ifc_file.by_type("IfcDocumentInformation") if d.Scope == ISSUE]
    return sorted(out, key=lambda d: (_num(d.Identification), d.id()))


def _num(text) -> int:
    try:
        return int(text)
    except (TypeError, ValueError):
        return 0


def records(sheet) -> list:
    """The sheet's revision records, oldest first."""
    out = []
    for rel in sheet.IsPointer or []:
        out += [d for d in rel.RelatedDocuments if d.Scope == REVISION]
    return sorted(out, key=lambda d: (_letter_index(d.Identification), d.CreationTime or "", d.id()))


def letter(n: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _letter_index(text) -> int:
    n = 0
    for ch in text or "":
        if not ch.isalpha():
            return -1
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def _datetime(date: str) -> str:
    date = (date or "").strip() or datetime.date.today().isoformat()
    return date if "T" in date else f"{date}T00:00:00"


def add_issue(ifc_file, text: str, date: str, chosen_sheets: list) -> ifcopenshell.entity_instance:
    """A new issue; each chosen sheet gets its next letter."""
    identification = str(max([_num(i.Identification) for i in issues(ifc_file)] + [0]) + 1)
    when = _datetime(date)
    issue = ifcopenshell.api.document.add_information(ifc_file)
    ifcopenshell.api.document.edit_information(
        ifc_file,
        information=issue,
        attributes={"Identification": identification, "Name": text, "Scope": ISSUE, "CreationTime": when},
    )
    for sheet in chosen_sheets:
        existing = records(sheet)
        next_letter = letter(max([_letter_index(r.Identification) for r in existing] + [-1]) + 1)
        attributes = {
            "Identification": next_letter,
            "Name": text,
            "Scope": REVISION,
            "CreationTime": when,
            "Purpose": identification,
        }
        if not existing and sheet.Revision and sheet.Revision != NO_REVISION:
            attributes["Revision"] = sheet.Revision  # fork review 12-22: the value before the first issue
        record = ifcopenshell.api.document.add_information(ifc_file, parent=sheet)
        ifcopenshell.api.document.edit_information(ifc_file, information=record, attributes=attributes)
        update_sheet(ifc_file, sheet)
    return issue


def update_sheet(ifc_file, sheet, before: Optional[str] = None) -> None:
    """The sheet's Revision / LastRevisionTime = its newest record (without records: `before`, the value from before
    the first issue, else "-")."""
    recs = records(sheet)
    newest = recs[-1] if recs else None
    ifcopenshell.api.document.edit_information(
        ifc_file,
        information=sheet,
        attributes={
            "Revision": newest.Identification if newest else (before or NO_REVISION),
            "LastRevisionTime": newest.CreationTime if newest else None,
        },
    )


def _sheet_of(record):
    for rel in record.IsPointedTo or []:
        return rel.RelatingDocument
    return None


def _remove_record(ifc_file, record) -> None:
    for rel in list(record.IsPointedTo or []):
        if len(rel.RelatedDocuments) > 1:
            rel.RelatedDocuments = [d for d in rel.RelatedDocuments if d != record]
    ifcopenshell.api.document.remove_information(ifc_file, information=record)


def remove_issue(ifc_file, issue) -> int:
    """Remove an issue and its records (never a sheet). Returns the number of sheets touched."""
    touched = {}
    for sheet in sheets(ifc_file):
        recs = records(sheet)
        before = recs[0].Revision if recs else None
        for record in recs:
            if record.Purpose == issue.Identification:
                _remove_record(ifc_file, record)
                touched[sheet] = before
    for sheet, before in touched.items():
        # fork review 12-22: the pre-issue Revision moves to the new oldest record, or back onto the sheet
        remaining = records(sheet)
        if remaining and before and not remaining[0].Revision:
            ifcopenshell.api.document.edit_information(
                ifc_file, information=remaining[0], attributes={"Revision": before}
            )
        update_sheet(ifc_file, sheet, before)
    ifcopenshell.api.document.remove_information(ifc_file, information=issue)
    return len(touched)


def sheet_letter_for_issue(sheet, issue) -> Optional[str]:
    for record in records(sheet):
        if record.Purpose == issue.Identification:
            return record.Identification
    return None


def titleblock_fields(sheet, count: int = 5) -> dict:
    """Rev1.. (newest first): RevN, RevNDatum, RevNText for the stamp's revision table."""
    data = {}
    for i, record in enumerate(reversed(records(sheet)[-count:]), start=1):
        data[f"Rev{i}"] = record.Identification or ""
        data[f"Rev{i}Datum"] = (record.CreationTime or "")[:10]
        data[f"Rev{i}Text"] = record.Name or ""
    return data


def issue_label(issue) -> str:
    return f"{issue.Name or ''} {(issue.CreationTime or '')[:10]}".strip()
