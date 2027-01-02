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
"""Change memos (ändrings-PM) and the letters they give the sheets (fork, 2026-12-21 and 2027-01-02). IFC4/IFC4X3 only.

Storage, all standard IFC:
- an issue = IfcDocumentInformation, Scope "ISSUE", on the project: Identification = running number, Name = the
  issue text ("Bygghandling"), CreationTime = its date;
- per sheet and issue a record = IfcDocumentInformation, Scope "REVISION", child of the sheet (the parent is the
  current version, children older revisions, as the IFC docs describe): Identification = the sheet's letter,
  Name = the issue text, CreationTime = the date, Purpose = the issue's Identification;
- the sheet's own Revision and LastRevisionTime = its newest record (title blocks and the drawing register read
  them).
- an issue is a change memo: PM16 has Identification "16". Status DRAFT = open, clouds are being drawn for it; FINAL (or
  nothing, in older projects) = issued. IntendedUse = what the sheets' status becomes (GRANSKNING, GODKÄND), Description
  = "Godkänd av ..." who approved it;
- what stood in the sheet's title block before an issue is kept in the Description of its record, as JSON, and comes back
  when the issue is taken back;
- which clouds belong to a memo is said in clouds.py;
- fork review 12-22: the sheet's Revision from before its first issue (when it had one) is kept in the Revision
  attribute of its oldest record, and given back when the last issue on the sheet is removed.
No relationship from an issue to its sheets: removing an issue would then delete the sheets with it
(remove_information removes related documents recursively).
"""

from __future__ import annotations

import datetime
import json
import re
from typing import Optional

import ifcopenshell
import ifcopenshell.api.document

ISSUE = "ISSUE"
REVISION = "REVISION"
NO_REVISION = "-"
OPEN, ISSUED = "DRAFT", "FINAL"
STATUSES = ("GRANSKNING", "GODKÄND")
APPROVED = "Godkänd av "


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
    """Of "C", "AB" and also "Rev C"; -1 for anything else."""
    found = re.search(r"(?:^|[\s.:-])([A-Z]{1,2})$", (text or "").strip().upper())
    n = 0
    for ch in found[1] if found else "":
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _datetime(date: str) -> str:
    date = (date or "").strip() or datetime.date.today().isoformat()
    return date if "T" in date else f"{date}T00:00:00"


# --- the memos -------------------------------------------------------------------------------------------------


def number_of(issue) -> int:
    return _num(issue.Identification)


def label(issue) -> str:
    return pm_name(number_of(issue))


def pm_name(number: int) -> str:
    """As it stands in the title block: PM07, PM16"""
    return f"PM{number:02d}"


def is_open(issue) -> bool:
    return issue.Status == OPEN


def open_memo(ifc_file):
    """The one being worked on, or None."""
    return next((i for i in reversed(issues(ifc_file)) if is_open(i)), None) if supported(ifc_file) else None


def last(ifc_file):
    """The memo that was started last, whatever number it was given. There is only one open at a time, so the others were
    issued in this order too."""
    return max(issues(ifc_file), key=lambda d: d.id(), default=None)


def by_number(ifc_file, number: int):
    return next((i for i in issues(ifc_file) if number_of(i) == number), None)


def approved_by(issue) -> str:
    return (issue.Description or "").removeprefix(APPROVED).strip()


def date_of(issue) -> str:
    return (issue.CreationTime or "")[:10]


def next_number(ifc_file) -> int:
    """After the last one, also when it was made in another program and only stands in the title blocks."""
    from bonsai.bim.module.sheet_view import title_block

    typed = (title_block.sheet_values(s).get("AndringsPM", "") for s in sheets(ifc_file))
    numbers = [int(n) for text in typed for n in re.findall(r"\d+", text)[-1:]]
    return max([number_of(i) for i in issues(ifc_file)] + numbers + [0]) + 1


def add_memo(ifc_file, number: int = 0, title: str = "", date: str = "", status: str = "", approved: str = ""):
    """A new change memo, open until it is issued."""
    if open_memo(ifc_file) is not None:
        raise ValueError(f"{label(open_memo(ifc_file))} is still open")
    last = next((i.IntendedUse for i in reversed(issues(ifc_file)) if i.IntendedUse), None)
    number = number or next_number(ifc_file)
    _check_number(ifc_file, number)
    memo = ifcopenshell.api.document.add_information(ifc_file)
    edit_memo(ifc_file, memo, number, title, date, status or last or STATUSES[0], approved, _new=True)
    ifcopenshell.api.document.edit_information(ifc_file, information=memo, attributes={"Status": OPEN})
    return memo


def _check_number(ifc_file, number: int, memo=None) -> None:
    if number < 1:
        raise ValueError("The number must be 1 or more")
    if by_number(ifc_file, number) not in (None, memo):
        raise ValueError(f"There is already a {pm_name(number)}")


def edit_memo(ifc_file, memo, number: int, title: str, date: str, status: str, approved: str, _new=False) -> None:
    """Change what is said about a memo; on the sheets it has been issued to as well."""
    _check_number(ifc_file, number, memo)
    before, was = (None, {}) if _new else (memo.Identification, _said(memo))
    attributes = {
        "Identification": str(number),
        "Name": title.strip() or pm_name(number),
        "Scope": ISSUE,
        "CreationTime": _datetime(date),
        "IntendedUse": status or None,
        "Description": f"{APPROVED}{approved.strip()}" if approved.strip() else None,
    }
    ifcopenshell.api.document.edit_information(ifc_file, information=memo, attributes=attributes)
    changed = {k: (was[k], v) for k, v in _said(memo).items() if before and was[k] != v}
    for sheet in sheets(ifc_file) if before else ():
        recs = records(sheet)
        for i, record in enumerate(recs):
            if record.Purpose != before:
                continue
            said = {"Purpose": str(number), "Name": memo.Name, "CreationTime": memo.CreationTime}
            ifcopenshell.api.document.edit_information(ifc_file, information=record, attributes=said)
            if i == len(recs) - 1:
                update_sheet(ifc_file, sheet)
            if _before(record) is not None:  # else its title block was never filled in by a memo
                _follow(ifc_file, sheet, recs[i + 1] if i < len(recs) - 1 else None, changed)


def _follow(ifc_file, sheet, later, changed: dict) -> None:
    """What a memo wrote in the title block follows the memo, but not what somebody has typed there since. later: the
    record that came after it, which keeps what stood there then."""
    from bonsai.bim.module.sheet_view import title_block

    now = title_block.sheet_values(sheet) if later is None else _before(later)
    new = {k: v for k, (was, v) in changed.items() if now is not None and (now.get(k) or "") == was}
    if not new:
        return
    if later is None:
        title_block.store(sheet, {}, {**now, **new})
    else:
        _keep(ifc_file, later, {**now, **new})


def issue_memo(ifc_file, memo, chosen_sheets: list) -> None:
    """Each chosen sheet gets its next letter, and the memo's number, date and status in its title block."""
    for sheet in chosen_sheets:
        _add_record(ifc_file, memo, sheet, stamp=True)
    ifcopenshell.api.document.edit_information(ifc_file, information=memo, attributes={"Status": ISSUED})


def take_back(ifc_file, memo) -> int:
    """The sheets get back what they had before this memo, and it is open again. Returns how many sheets."""
    if open_memo(ifc_file) is not None:
        raise ValueError(f"{label(open_memo(ifc_file))} is still open")
    touched = _remove_records(ifc_file, memo)
    ifcopenshell.api.document.edit_information(ifc_file, information=memo, attributes={"Status": OPEN})
    return touched


def sheets_of(ifc_file, issue) -> list:
    return [s for s in sheets(ifc_file) if any(r.Purpose == issue.Identification for r in records(s))]


def letter_of(sheet) -> str:
    """As it stands in its title block; nothing when it has never been changed."""
    from bonsai.bim.module.sheet_view import title_block

    now = title_block.sheet_values(sheet).get("Revision") or sheet.Revision or ""
    return "" if now == NO_REVISION else now


def next_letter(sheet) -> str:
    """After the last letter, also when that was given in another program or typed."""
    given = [r.Identification for r in records(sheet)] + [sheet.Revision, letter_of(sheet)]
    return letter(max(_letter_index(text) for text in given) + 1)


def add_issue(ifc_file, text: str, date: str, chosen_sheets: list) -> ifcopenshell.entity_instance:
    """A new issue in one step; each chosen sheet gets its next letter. Its title block is not filled in."""
    identification = str(max([_num(i.Identification) for i in issues(ifc_file)] + [0]) + 1)
    issue = ifcopenshell.api.document.add_information(ifc_file)
    ifcopenshell.api.document.edit_information(
        ifc_file,
        information=issue,
        attributes={"Identification": identification, "Name": text, "Scope": ISSUE, "CreationTime": _datetime(date)},
    )
    for sheet in chosen_sheets:
        _add_record(ifc_file, issue, sheet)
    return issue


def _add_record(ifc_file, issue, sheet, stamp: bool = False) -> None:
    existing = records(sheet)
    attributes = {
        "Identification": next_letter(sheet),
        "Name": issue.Name,
        "Scope": REVISION,
        "CreationTime": issue.CreationTime,
        "Purpose": issue.Identification,
    }
    if not existing and sheet.Revision:
        attributes["Revision"] = sheet.Revision  # fork review 12-22: the value before the first issue
    date = None if existing else sheet.LastRevisionTime  # from another program
    record = ifcopenshell.api.document.add_information(ifc_file, parent=sheet)
    ifcopenshell.api.document.edit_information(ifc_file, information=record, attributes=attributes)
    if stamp:
        _keep(ifc_file, record, _fill_in(sheet, _said(issue)), date)
    update_sheet(ifc_file, sheet)


def _said(memo) -> dict[str, str]:
    """What stands in the title blocks. Nobody has approved it: nor does the sheet say so."""
    return {
        "AndringsPM": label(memo),
        "Datum": date_of(memo),
        "Status": memo.IntendedUse or "",
        "GodkandAv": approved_by(memo),
    }


def _fill_in(sheet, values: dict) -> dict:
    """Write in the sheet's title block. Returns what stood there, None where there was nothing."""
    from bonsai.bim.module.sheet_view import title_block

    now = title_block.sheet_values(sheet)
    before = {k: now.get(k) for k in values}
    if "Revision" in now:  # typed by hand: the letter would hide behind it
        before["Revision"] = now.pop("Revision")
    title_block.store(sheet, {}, {**now, **values})
    return before


def _kept(record) -> dict:
    try:
        kept = json.loads(record.Description or "{}")
    except ValueError:
        return {}
    return kept if isinstance(kept, dict) else {}


def _before(record) -> Optional[dict]:
    """What stood in the title block before this record. None: it has never been filled in, as with the issues from
    before there were memos."""
    found = _kept(record).get("before")
    return found if isinstance(found, dict) else None


def _keep(ifc_file, record, before: dict, date: Optional[str] = None) -> None:
    kept = {**_kept(record), "before": before, **({"date": date} if date else {})}
    text = json.dumps(kept, ensure_ascii=False, sort_keys=True)
    ifcopenshell.api.document.edit_information(ifc_file, information=record, attributes={"Description": text})


def update_sheet(ifc_file, sheet, before: Optional[str] = None, date: Optional[str] = None) -> None:
    """The sheet's Revision / LastRevisionTime = its newest record (without records: `before` and `date`, the values
    from before the first issue)."""
    recs = records(sheet)
    newest = recs[-1] if recs else None
    ifcopenshell.api.document.edit_information(
        ifc_file,
        information=sheet,
        attributes={
            "Revision": newest.Identification if newest else before,
            "LastRevisionTime": newest.CreationTime if newest else date,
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
    touched = _remove_records(ifc_file, issue)
    ifcopenshell.api.document.remove_information(ifc_file, information=issue)
    return touched


def _remove_records(ifc_file, issue) -> int:
    touched = {}
    for sheet in sheets(ifc_file):
        recs = records(sheet)
        before, date = (recs[0].Revision, _kept(recs[0]).get("date")) if recs else (None, None)
        for i, record in enumerate(recs):
            if record.Purpose != issue.Identification:
                continue
            kept = _before(record)
            if kept is None:
                pass
            elif i == len(recs) - 1:
                _fill_in(sheet, {k: v or "" for k, v in kept.items()})
            elif (later := _before(recs[i + 1])) is not None:  # what stood there before this one is now what the
                _keep(ifc_file, recs[i + 1], {**later, **kept})  # next one came after
            _remove_record(ifc_file, record)
            touched[sheet] = before, date
    for sheet, (before, date) in touched.items():
        # fork review 12-22: the pre-issue Revision moves to the new oldest record, or back onto the sheet
        remaining = records(sheet)
        if remaining and before and not remaining[0].Revision:
            ifcopenshell.api.document.edit_information(
                ifc_file, information=remaining[0], attributes={"Revision": before}
            )
        update_sheet(ifc_file, sheet, before, date)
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
        data[f"Rev{i}PM"] = pm_name(_num(record.Purpose)) if record.Purpose else ""
    return data


def issue_label(issue) -> str:
    name = issue.Name or ""
    if issue.Status and not name.startswith(label(issue)):  # a change memo, not an issue from before there were any
        name = f"{label(issue)} {name}".strip()
    return f"{name} {(issue.CreationTime or '')[:10]}".strip()
