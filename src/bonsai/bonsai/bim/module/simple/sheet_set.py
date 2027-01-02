# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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

"""All Views on Sheets: every drawing that is on no sheet yet is put on one, plans, sections and elevations by themselves,
a new sheet when one is full. The numbers and names are those of a Swedish set of drawings (fork)."""

import datetime
import os
import re

import bpy

import bonsai.core.drawing
import bonsai.tool as tool
from bonsai.bim.module.revision import pages
from bonsai.bim.module.sheet_view import add_views, placement, title_block

# the third part of the number, the drawing category in the title block, target views
KINDS = (
    (1, "PLAN", ("PLAN_VIEW", "REFLECTED_PLAN_VIEW")),
    (2, "SEKTION", ("SECTION_VIEW",)),
    (3, "FASAD", ("ELEVATION_VIEW",)),
    (9, "", ("MODEL_VIEW",)),
)
PAPERS = ("BEAst A1", "BEAst A3", "Competition A1", "A1", "A3")
TITLE = 14.0  # mm for the view's title
_paper = ""


def waiting() -> list:
    """The drawings that are on no sheet."""
    return [d for d in add_views.drawings() if not add_views.sheets_of(d)]


def paper() -> str:
    """The one chosen here, or that of the newest sheet."""
    if _paper:
        return _paper
    for sheet in reversed(tool.Ifc.get().by_type("IfcDocumentInformation")):
        if (
            sheet.Scope == "SHEET"
            and pages.page_of(sheet) is None
            and (uri := tool.Drawing.get_document_uri(sheet, "TITLEBLOCK"))
        ):
            return os.path.splitext(os.path.basename(uri))[0]
    return PAPERS[0]


def next_paper() -> None:
    global _paper
    now = paper()
    _paper = PAPERS[(PAPERS.index(now) + 1) % len(PAPERS)] if now in PAPERS else PAPERS[0]


def forget() -> None:
    global _paper
    _paper = ""


def _size(drawing) -> tuple[float, float]:
    """mm on paper, with its title."""
    with open(add_views.svg_path(drawing), encoding="utf-8") as file:
        head = file.read(2000)
    width, height = (float(re.search(rf'\s{what}="([\d.]+)mm"', head)[1]) for what in ("width", "height"))
    return width, height + TITLE


def _has_room(sheet, size) -> bool:
    width, height, _titleblock, entries = placement.read_layout(placement.layout_path(sheet))
    taken = [add_views._box(e) for e in entries]
    taken.append((width - add_views.STAMP[0], height - add_views.STAMP[1], width, height))
    return add_views.free_spot(size, taken, (width, height)) is not None


def _number(kind: int) -> str:
    taken = {
        tool.Drawing.get_sheet_identification(s)
        for s in tool.Ifc.get().by_type("IfcDocumentInformation")
        if s.Scope == "SHEET"
    }
    return next(n for i in range(10, 1000) if (n := f"A-40-{kind}-{i * 10:04d}") not in taken)


def joined(names: list[str]) -> str:
    """Fasad mot norr, Fasad mot söder: Fasad mot norr och söder."""
    words = [n.split() for n in names]
    same = 0
    while len(names) > 1 and all(len(w) > same + 1 for w in words) and len({w[same] for w in words}) == 1:
        same += 1
    rest = [" ".join(w[same:]) for w in words]
    ending = rest[0] if len(rest) == 1 else f"{', '.join(rest[:-1])} och {rest[-1]}"
    return " ".join([*words[0][:same], ending])


def _new_sheet(kind: int, category: str, project: dict[str, str]):
    ifc_file = tool.Ifc.get()
    before = {s.id() for s in ifc_file.by_type("IfcDocumentInformation")}
    bonsai.core.drawing.add_sheet(tool.Ifc, tool.Drawing, titleblock=paper())
    found = ifc_file.by_type("IfcDocumentInformation")
    sheet = next(s for s in found if s.id() not in before and s.Scope == "SHEET")
    number = _number(kind)
    bonsai.core.drawing.rename_sheet(
        tool.Ifc, tool.Drawing, sheet=sheet, identification=number, name=category or number
    )
    fields = title_block.suggested(sheet)  # who drew it, status: as on the sheet before
    fields |= {"Datum": datetime.date.today().isoformat(), "Ritningskategori": category}
    title_block.store(sheet, project, fields)
    return sheet


def make(context, operator) -> tuple[list, list[str]]:
    """(the new sheets, what went wrong)"""
    from bonsai.bim.module.drawing_publish import publish

    made, wrong, views = [], [], waiting()
    for kind, category, targets in KINDS:
        sheet, names = None, []

        def finish():
            if sheet is not None:
                number = tool.Drawing.get_sheet_identification(sheet)
                name = joined(names)
                bonsai.core.drawing.rename_sheet(
                    tool.Ifc, tool.Drawing, sheet=sheet, identification=number, name=name[:80]
                )

        for drawing in views:
            if tool.Drawing.get_drawing_target_view(drawing) not in targets:
                continue
            if not os.path.exists(add_views.svg_path(drawing)) and (error := publish.rebuild_drawing(context, drawing)):
                wrong.append(f"{drawing.Name}: {error}")
                continue
            if sheet is None or not _has_room(sheet, _size(drawing)):
                finish()
                sheet, names = _new_sheet(kind, category, {}), []
                made.append(sheet)
            if not add_views.add(sheet, drawing)[1]:
                wrong.append(f"{drawing.Name} is larger than the paper")
            names.append(drawing.Name or "Unnamed")
        finish()
    return made, wrong


class ViewsOnSheets(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_views_on_sheets"
    bl_label = "All Views on Sheets"
    bl_description = "Put every drawing that is on no sheet yet on new ones"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def _execute(self, context):
        from . import sheet_menu

        made, wrong = make(context, self)
        if not made:
            self.report(
                {"WARNING"} if wrong else {"INFO"}, wrong[0] if wrong else "Every drawing is on a sheet already"
            )
            return {"CANCELLED"}
        tool.Drawing.import_sheets()
        sheet_menu.look_again()
        sheet_menu.open_sheet(made[0].id())(context, self)
        if wrong:
            self.report({"WARNING"}, "; ".join(wrong))
        else:
            self.report({"INFO"}, f"{len(made)} sheet{'' if len(made) == 1 else 's'} made")
        return {"FINISHED"}
