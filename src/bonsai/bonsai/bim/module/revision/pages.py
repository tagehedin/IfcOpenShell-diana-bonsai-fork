# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2027 diana-bonsai-fork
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

"""The change memo itself and the list of all sheets, as A4 sheets in the project.

What stands on them is worked out from the sheets, their title blocks and the clouds, every time such a sheet is shown
or printed (freshen). So they are right also after a new number or Ctrl+Z; only when there are to be more or fewer pages
must they be made again. A page says itself what it is (Purpose: "CHANGE MEMO 7, page 1", "DRAWING LIST, page 1"), so its
number, name and title block can be changed, and a table that somebody puts on another sheet does not make that a page."""

from __future__ import annotations

import datetime
import os
import re
import xml.etree.ElementTree as ET
from typing import NamedTuple

import ifcopenshell.api.document
import ifcopenshell.util.element

import bonsai.core.drawing
import bonsai.tool as tool
from bonsai.bim.module.drawing import drawing_font

from . import clouds, core

LIST, MEMO = "LIST", "MEMO"
_PAGE = re.compile(r"(?:DRAWING LIST|CHANGE MEMO (\d+)), page (\d+)$")
_TABLE = re.compile(r"references/(ritningsforteckning|andrings_pm)_[\d_]+\.svg$")
BLOCKS = {LIST: "Drawing List A4", MEMO: "Change Memo A4"}
LIST_NAME = "HANDLINGSFÖRTECKNING"
PER_PAGE = 30
SVG = "{http://www.w3.org/2000/svg}"
FONT, BOLD = drawing_font.CSS, drawing_font.CSS_BOLD
SIZE, ROW = 2.85, 3.85  # mm
EDGE = 0.5  # mm round the table, so that the frame is not cut
# Where the table is on the paper, and its columns: (heading, left edge, centred?), all in mm.
LIST_AT, LIST_WIDE = (10.5, 43.9), 276.0
LIST_COLUMNS = (
    ("DOKUMENTNUMMER", 0.0, False),
    ("SKALA", 44.0, False),
    ("SPECIFIKATION", 59.0, False),
    ("STATUS", 138.0, False),
    ("HANDLING", 191.0, False),
    ("BH DATUM", 237.0, False),
    ("ÄNDRING", 261.0, True),
)
MEMO_AT, MEMO_WIDE = (10.5, 59.0), 189.0
MEMO_COLUMNS = (
    ("DOKUMENTNUMMER", 0.0, False),
    ("SPECIFIKATION", 38.0, False),
    ("ÄNDRINGEN AVSER", 88.0, False),
    ("ÄNDRING", 172.0, True),
)
MEMO_ROWS = 58  # lines on a page


class Page(NamedTuple):
    kind: str
    number: int  # of the memo
    page: int


def _free_uri(page: Page) -> str:
    """For a new table. Another memo may have had this number, and its file is still there."""
    from bonsai.bim.module.type_legend.operator import _reference_document

    name = "ritningsforteckning" if page.kind == LIST else f"andrings_pm_{page.number}"
    found, n = f"references/{name}_{page.page}.svg", 1
    while _reference_document(tool.Ifc.get(), found) is not None:
        n += 1
        found = f"references/{name}_{page.page}_{n}.svg"
    return found


def _says(page: Page) -> str:
    return f"{'DRAWING LIST' if page.kind == LIST else f'CHANGE MEMO {page.number}'}, page {page.page}"


def _table_of(sheet):
    """The reference to the table on one of these sheets."""
    for reference in tool.Drawing.get_document_references(sheet):
        if _TABLE.search((reference.Location or "").replace("\\", "/")):
            return reference
    return None


def page_of(sheet) -> Page | None:
    """Is this sheet one of ours?"""
    if not (found := _PAGE.match(sheet.Purpose or "")) or _table_of(sheet) is None:
        return None
    return Page(MEMO if found[1] else LIST, int(found[1] or 0), int(found[2]))


def _mark(sheet, page: Page | None) -> None:
    attributes = {"Purpose": _says(page) if page else None}
    ifcopenshell.api.document.edit_information(tool.Ifc.get(), information=sheet, attributes=attributes)


def made(kind: str, number: int = 0) -> dict[int, object]:
    """{page: its sheet}"""
    out = {}
    for sheet in core.sheets(tool.Ifc.get()):
        page = page_of(sheet)
        if page and page.kind == kind and page.number == number:
            out[page.page] = sheet
    return dict(sorted(out.items()))


# --- what stands in them ---------------------------------------------------------------------------------------


def _by_number(sheet):
    from bonsai.bim.module.drawing_publish.publish import natural_key

    return natural_key(tool.Drawing.get_sheet_identification(sheet) or "")


def listed() -> list:
    """The sheets of the drawing list, the list itself first and no change memos."""
    found = [(s, page_of(s)) for s in core.sheets(tool.Ifc.get())]
    found = [(s, p) for s, p in found if p is None or p.kind == LIST]
    return [s for s, p in sorted(found, key=lambda f: (f[1] is None, f[1].page if f[1] else 0, _by_number(f[0])))]


def values_of(sheet) -> dict[str, str]:
    """What the lists say of a sheet: as in its title block, without reading every drawing in the project."""
    from bonsai.bim.module.drawing import titleblock_data
    from bonsai.bim.module.sheet_view import title_block

    typed = title_block.sheet_values(sheet)
    said = {**title_block._project_values(sheet.file), **typed}
    scale = said.get("Skala", "")
    if "Skala" not in typed:
        scales = {titleblock_data._of_drawing(d).get("Skala", "") for d in clouds.index().drawings.get(sheet.id(), ())}
        scale = scales.pop() if len(scales) == 1 else ""
    date = getattr(sheet, "LastRevisionTime", None) if core.supported(sheet.file) else None
    return {
        "number": tool.Drawing.get_sheet_identification(sheet) or "",
        "scale": scale,
        "what": typed.get("Specifikation") or sheet.Name or "",
        "status": said.get("Status", ""),
        "kind": said.get("Handling", ""),
        "date": said.get("Datum") or (date or "")[:10],
        "letter": core.letter_of(sheet),
    }


def changes(number: int) -> list[tuple[object, list[str]]]:
    """[(sheet, what was changed on it)] of a change memo, in the order of the sheets."""
    index, memo = clouds.index(), core.by_number(tool.Ifc.get(), number)
    touched = core.sheets_of(tool.Ifc.get(), memo) if memo else []
    out = []
    for sheet in sorted(index.sheets, key=_by_number):
        found = index.of_sheet(sheet, number)
        page = page_of(sheet)
        if page and page.kind == MEMO or not (sheet in touched or found and number == index.open):
            continue
        words = list(dict.fromkeys(" ".join(text.split()) for text, _cloud in found if text.strip()))
        if not words:
            words = ["Handlingsförteckningen uppdaterad."] if page else [_title(memo)] if _title(memo) else []
        out.append((sheet, words))
    return out


def _title(memo) -> str:
    return "" if memo is None or memo.Name == core.label(memo) else memo.Name or ""


def _list_rows() -> list[tuple[str, ...]]:
    rows = []
    for sheet in listed():
        v = values_of(sheet)
        rows.append((v["number"], v["scale"], v["what"], v["status"], v["kind"], v["date"], v["letter"]))
    return rows


def _memo_pages(number: int) -> list[list[tuple[list[str], ...]]]:
    """Rows of cells of lines, on as many pages as they need."""
    pages, left = [[]], 0
    for sheet, words in changes(number):
        v = values_of(sheet)
        lines = [line for text in words for line in _lines(text, 82.0)]
        letter = core.sheet_letter_for_issue(sheet, memo) if (memo := core.by_number(sheet.file, number)) else ""
        cells = ([v["number"]], _lines(v["what"], 48.0), lines, [letter or core.next_letter(sheet)])
        high = max(len(c) for c in cells)
        if left + high > MEMO_ROWS and pages[-1]:
            pages.append([])
            left = 0
        pages[-1].append(cells)
        left += high
    return pages


def page_count(kind: str, number: int = 0) -> int:
    if kind == MEMO:
        return len(_memo_pages(number))
    others = sum(page_of(s) is None for s in listed())
    pages = 1
    while others + pages > pages * PER_PAGE:
        pages += 1
    return pages


def fields(sheet) -> dict[str, str]:
    """For the title block of one of these sheets."""
    if (page := page_of(sheet)) is None:
        return {}
    out = {"Sidnr": f"{page.page} ({page_count(page.kind, page.number)})"}
    if page.kind == MEMO and (memo := core.by_number(sheet.file, page.number)):
        out.update(PMNummer=str(page.number), PMTitel=_title(memo), Datum=core.date_of(memo))
        out.update(Status=memo.IntendedUse or "", GodkandAv=core.approved_by(memo))
    return out


# --- the tables as SVG -----------------------------------------------------------------------------------------


def _long(text: str, size: float = SIZE) -> float:
    from bonsai.bim.module.sheet_view import marks

    return marks._long(text, size * marks.CAPITAL)


def _lines(text: str, wide: float) -> list[str]:
    from bonsai.bim.module.sheet_view import marks

    return [text[a:b] for a, b in marks.rows_of(text, SIZE * marks.CAPITAL, wide)]


def _table(columns, wide: float, high: float, rows: list[tuple[list[str], ...]]) -> str:
    """The SVG is always as large as a full page, so its place on the sheet does not change."""
    root = ET.Element(
        f"{SVG}svg",
        {
            "width": f"{wide + 2 * EDGE:g}mm",
            "height": f"{high + 2 * EDGE:g}mm",
            "viewBox": f"0 0 {wide + 2 * EDGE:g} {high + 2 * EDGE:g}",  # a sheet only takes one from 0 0
        },
    )
    rights = [left for _name, left, _middle in columns[1:]] + [wide]

    def line(x1: float, y1: float, x2: float, y2: float, pen: float) -> None:
        place = {k: f"{v + EDGE:.3f}" for k, v in zip(("x1", "y1", "x2", "y2"), (x1, y1, x2, y2))}
        ET.SubElement(root, f"{SVG}line", {**place, "stroke": "#000000", "stroke-width": f"{pen:g}"})

    def write(text: str, column: int, y: float, bold: bool = False) -> None:
        _name, left, middle = columns[column]
        size, room = SIZE, rights[column] - left - 1.0
        if (long := _long(text) * (1.08 if bold else 1.0)) > room:
            size = max(SIZE * room / long, SIZE * 0.6)  # a long name is written smaller
            while len(text) > 1 and _long(text, size) > room:
                text = text[:-2] + "…" if text.endswith("…") else text[:-1] + "…"
        look = {"font-family": BOLD if bold else FONT, "font-size": f"{size:.3f}", "fill": "#000000"}
        if bold:
            look["font-weight"] = "bold"
        if middle:
            look["text-anchor"] = "middle"
        x = (left + rights[column]) / 2 if middle else left + 0.6
        ET.SubElement(root, f"{SVG}text", {"x": f"{x + EDGE:.3f}", "y": f"{y + EDGE:.3f}", **look}).text = text

    y = ROW
    for i, (name, _left, _middle) in enumerate(columns):
        write(name, i, y - 1.0, True)
    for cells in rows:
        line(0, y, wide, y, 0.18)
        for i, lines in enumerate(cells):
            for n, text in enumerate(lines):
                if text:
                    write(text, i, y + ROW * (n + 1) - 1.0)
        y += ROW * max(len(c) for c in cells)
    for _name, left, _middle in columns[1:]:
        line(left, 0, left, y, 0.18)
    for ends in ((0, 0, wide, 0), (wide, 0, wide, y), (wide, y, 0, y), (0, y, 0, 0)):
        line(*ends, 0.5)
    ET.register_namespace("", SVG[1:-1])
    return ET.tostring(root, encoding="unicode")


def picture(page: Page) -> str:
    if page.kind == LIST:
        rows = _list_rows()[(page.page - 1) * PER_PAGE : page.page * PER_PAGE]
        return _table(LIST_COLUMNS, LIST_WIDE, ROW * (PER_PAGE + 1), [tuple([c] for c in row) for row in rows])
    pages = _memo_pages(page.number)
    rows = pages[page.page - 1] if page.page <= len(pages) else []
    return _table(MEMO_COLUMNS, MEMO_WIDE, ROW * (MEMO_ROWS + 1), rows)


def now(reference, sheet) -> str:
    """The table as it is to be on the sheet that is being built, whatever its file says. "" for anything else."""
    page = page_of(sheet)
    return picture(page) if page and _table_of(sheet) == reference else ""


def freshen(sheet) -> str:
    """Before one of these sheets is shown. Never stops it, but says what went wrong."""
    if (page := page_of(sheet)) is None:
        return ""
    path = tool.Ifc.resolve_uri(_table_of(sheet).Location)
    try:
        text = picture(page)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as file:
                if file.read() == text:
                    return ""
        _write(path, text)
    except OSError as e:
        why = f"{os.path.basename(path)} could not be written, so this table may be old ({e.__class__.__name__})"
        print("Change memos:", why)
        return why
    return ""


def _write(path: str, text: str) -> None:
    from bonsai.bim.module.type_legend.operator import write_svg

    write_svg(path, text)


# --- the sheets ------------------------------------------------------------------------------------------------


def _title_block(kind: str) -> str:
    """An office's own, when there is one for this among the project's title blocks."""
    if kind == LIST:
        pset = ifcopenshell.util.element.get_pset(tool.Ifc.get().by_type("IfcProject")[0], "BBIM_Documentation") or {}
        folder = pset.get("TitleblocksDir") or tool.Blender.get_addon_preferences().doc.titleblocks_dir
        folder = tool.Ifc.resolve_uri(folder)
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
            found = name[:-4]
            if name.lower().endswith(".svg") and "förteckning" in name.lower():
                if tool.Drawing.sanitise_filename(found) == found:  # Bonsai can't find one with brackets in its name
                    return found
    return BLOCKS[kind]


def _number_for(page: Page, first) -> tuple[str, str]:
    used = {tool.Drawing.get_sheet_identification(s) or "" for s in core.sheets(tool.Ifc.get())}
    if page.kind == MEMO:
        number, name = core.pm_name(page.number), f"ÄNDRINGS-PM {page.number}"
        number += f"-{page.page}" if page.page > 1 else ""
    else:
        from bonsai.bim.module.sheet_view import title_block

        letter = title_block._project_values(tool.Ifc.get()).get("Disciplin") or "A"
        base = tool.Drawing.get_sheet_identification(first) if first else f"{letter}-40-00-HF"
        number, name = base + (str(page.page) if page.page > 1 else ""), LIST_NAME
    while number in used:
        number += "X"
    return number, name


def _new_sheet(page: Page, first):
    from bonsai.bim.module.sheet_view import title_block

    before = {s.id() for s in core.sheets(tool.Ifc.get())}
    bonsai.core.drawing.add_sheet(tool.Ifc, tool.Drawing, titleblock=_title_block(page.kind))
    sheet = next(s for s in core.sheets(tool.Ifc.get()) if s.id() not in before)
    bonsai.core.drawing.rename_sheet(tool.Ifc, tool.Drawing, sheet, *_number_for(page, first))
    values = title_block.sheet_values(first) if first else title_block.suggested(sheet)
    values = {k: v for k, v in values.items() if k in ("Status", "Handling", "Datum")}
    if page.kind == LIST:
        if first is None:  # it says how the sheets stand now
            memo = next((i for i in reversed(core.issues(tool.Ifc.get())) if not core.is_open(i)), None)
            values["Datum"] = core.date_of(memo) if memo else datetime.date.today().isoformat()
            if memo and memo.IntendedUse:
                values["Status"] = memo.IntendedUse
        title_block.store(sheet, {}, {**values, "Ritningskategori": "FÖRTECKNING", "Specifikation": LIST_NAME})
    else:
        title_block.store(sheet, {}, {k: v for k, v in values.items() if k == "Handling"})
    return sheet


def _table_name(page: Page) -> str:
    return "Handlingsförteckning" if page.kind == LIST else f"Ändrings-PM {page.number}"


def _put_table(sheet, page: Page, location: str) -> None:
    from bonsai.bim.module.drawing import sheeter
    from bonsai.bim.module.sheet_view import placement
    from bonsai.bim.module.type_legend.operator import _reference_document

    ifc_file = tool.Ifc.get()
    if (info := _reference_document(ifc_file, location)) is None:
        bonsai.core.drawing.add_document(tool.Ifc, tool.Drawing, "REFERENCE", uri=location)
        info = _reference_document(ifc_file, location)
        info.Name = _table_name(page)
    reference = ifcopenshell.api.document.add_reference(ifc_file, information=sheet)
    attributes = tool.Drawing.generate_reference_attributes(
        reference, Identification="1", Location=location, Description="REFERENCE"
    )
    ifcopenshell.api.document.edit_reference(ifc_file, reference=reference, attributes=attributes)
    sheeter.SheetBuilder().add_document(reference, info, sheet)
    path = placement.layout_path(sheet)
    tree = ET.parse(path)
    for group in tree.getroot().findall(f"{SVG}g"):
        if group.get("data-id") == str(reference.id()):
            for title in group.findall(f'{SVG}image[@data-type="view-title"]'):
                group.remove(title)
    tree.write(path, encoding="utf-8", xml_declaration=True)
    (x, y), wide, rows = (LIST_AT, LIST_WIDE, PER_PAGE) if page.kind == LIST else (MEMO_AT, MEMO_WIDE, MEMO_ROWS)
    placement.move_in_layout(path, {reference.id(): (x + wide / 2, y + ROW * (rows + 1) / 2)})


def make(kind: str, number: int = 0) -> tuple[list, int]:
    """Make the pages that are missing and take away those that are not needed. Returns (its sheets, how many are new)."""
    new = 0
    clouds.forget()
    while len(now := made(kind, number)) < (count := page_count(kind, number)):
        page = Page(kind, number, next(n for n in range(1, count + 1) if n not in now))
        location = _free_uri(page)
        _write(tool.Ifc.resolve_uri(location), picture(page))
        sheet = _new_sheet(page, now.get(1))
        _put_table(sheet, page, location)
        _mark(sheet, page)
        clouds.forget()
        new += 1
    count = page_count(kind, number)
    for n, sheet in now.items():
        if n > count:
            remove(sheet)
    clouds.forget()
    found = made(kind, number)
    for sheet in found.values():
        freshen(sheet)
    tool.Drawing.import_sheets()
    return list(found.values()), new


def remove(sheet) -> bool:
    """Out of the project. Its files are left, so that Ctrl+Z can bring it back. False when somebody has put views on it:
    then the sheet stays, without the table."""
    from bonsai.bim.module.sheet_view import session
    from bonsai.bim.module.type_legend.operator import _reference_document

    ifc_file, table = tool.Ifc.get(), _table_of(sheet)
    location = table.Location if table else ""
    views = [
        r
        for r in tool.Drawing.get_document_references(sheet)
        if r != table and tool.Drawing.get_reference_description(r) in ("DRAWING", "SCHEDULE", "REFERENCE")
    ]
    if session.sheet() == sheet:
        session.close()
    if views:
        _mark(sheet, None)
        if table:
            tool.Drawing.remove_drawing_from_sheet(table)
    else:
        tool.Drawing.with_sheet_records(
            sheet, lambda: ifcopenshell.api.document.remove_information(ifc_file, information=sheet)
        )
    used = any(
        (r.Location or "") == location for s in core.sheets(ifc_file) for r in tool.Drawing.get_document_references(s)
    )
    if location and not used and (info := _reference_document(ifc_file, location)) is not None:
        ifcopenshell.api.document.remove_information(ifc_file, information=info)
    return not views


def renumber(before: int, number: int) -> None:
    """The memo has got another number: its sheets keep everything else."""
    from bonsai.bim.module.type_legend.operator import _reference_document

    for n, sheet in made(MEMO, before).items():
        page = Page(MEMO, number, n)
        _mark(sheet, page)
        mine, name = tool.Drawing.get_sheet_identification(sheet) or "", sheet.Name or ""
        new_mine, new_name = _number_for(page, None)
        if not mine.startswith(core.pm_name(before)):  # somebody has given it a number of their own
            new_mine = mine
        if name != f"ÄNDRINGS-PM {before}":
            new_name = name
        if (new_mine, new_name) != (mine, name):
            bonsai.core.drawing.rename_sheet(tool.Ifc, tool.Drawing, sheet, new_mine, new_name)
        if (info := _reference_document(tool.Ifc.get(), _table_of(sheet).Location)) is not None:
            info.Name = _table_name(page)
    clouds.forget()


def missing_pages() -> int:
    """How many pages the drawing list lacks since there came more sheets."""
    now = len(made(LIST))
    return max(page_count(LIST) - now, 0) if now else 0
