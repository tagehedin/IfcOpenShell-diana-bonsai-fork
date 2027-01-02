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

"""Changes, on the bar of Sheets: the change memos (PM) of the project, and the drawing list. A press on a memo shows
what can be done with it; Changes on the bar goes back to all of them."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.revision import clouds, core, pages
from bonsai.bim.module.revision.data import MemoData
from bonsai.bim.module.revision.ui import about

from .menus import Tile

KEY, MEMO = "CHANGES", "CHANGES_"  # the second with a number after it: what can be done with that memo


def _run(name: str, **settings):
    """The row stays open, so that one sees what became of it."""

    def do(context, operator):
        getattr(bpy.ops.bim, name)("INVOKE_DEFAULT", True, **settings)

    return do


def _call(name: str, **settings):
    """It asks nothing."""

    def do(context, operator):
        getattr(bpy.ops.bim, name)("EXEC_DEFAULT", True, **settings)
        from . import sheet_menu

        sheet_menu.look_again()

    return do


def _make(kind: str, number: int = 0):
    """Make or update it, and show it."""

    def do(context, operator):
        _call("revision_make_pages", kind=kind, number=number)(context, operator)
        _open_first(kind, number)(context, operator)

    return do


def _show(key: str):
    def do(context, operator):
        from . import menus, sheet_menu

        menus.show(sheet_menu.MODE, key)

    return do


def _open_first(kind: str, number: int = 0):
    def do(context, operator):
        from . import sheet_menu

        if found := pages.made(kind, number):
            sheet_menu.open_sheet(next(iter(found.values())).id())(context, operator)

    return do


def _list_tile(data: dict) -> list[Tile]:
    made, missing = data["list_pages"], data["list_missing"]
    if not data["list_rows"]:
        return []
    note = (
        "not made yet" if not made else "is missing a page" if missing else "1 page" if made == 1 else f"{made} pages"
    )
    make = _make(pages.LIST)
    return [
        Tile("Drawing List", make if missing or not made else _open_first(pages.LIST), note, bool(made and missing))
    ]


def tiles(context, key: str) -> list[Tile]:
    data = MemoData.get()
    if key != KEY:
        return _of_memo(next((m for m in data["memos"] if f"{MEMO}{m['number']}" == key), None))
    if not data["supported"]:
        return [Tile("New PM", _why_not, "needs an IFC4 project"), *_list_tile(data)]
    memos = data["memos"]
    first = next((m for m in memos if m["open"]), None)
    if first:
        out = [Tile(f"Issue {first['label']}", _run("revision_issue_memo"), about(first).removeprefix("Open, "))]
    else:
        out = [Tile("New PM", _run("revision_new_memo"), core.pm_name(data["next"]))]
    return [
        *out,
        *_list_tile(data),
        *(Tile(m["label"], _show(f"{MEMO}{m['number']}"), m["title"] or about(m), m["open"]) for m in memos),
    ]


def _why_not(context, operator) -> None:
    from bonsai.bim.module.revision.operator import LACKS

    operator.report({"INFO"}, LACKS)


def _of_memo(memo: dict | None) -> list[Tile]:
    if memo is None:
        return [Tile("All PM", _show(KEY))]
    number, looked_at = memo["number"], clouds.looking() == memo["number"]
    out = [Tile(memo["label"], _run("revision_edit_memo", memo_id=memo["id"]), "number, title, date, status")]
    if memo["open"]:
        out.append(Tile("Issue", _run("revision_issue_memo"), about(memo).removeprefix("Open, ")))
    if memo["clouds"]:
        out.append(
            Tile("Show Its Clouds", _run("revision_show_clouds", number=number), "only on the screen", looked_at)
        )
    name = "Update the PM" if memo["made"] else "Make the PM"
    out.append(Tile(name, _make(pages.MEMO, number), "as a sheet, A4"))
    if memo["made"]:
        out.append(Tile("Open the PM", _open_first(pages.MEMO, number)))
    if memo["open"]:
        out.append(Tile("Delete", _run("revision_delete_memo", memo_id=memo["id"]), "and its clouds"))
    elif memo["last"]:
        out.append(Tile("Take Back", _run("revision_take_back", memo_id=memo["id"]), "the sheets as before it"))
    return [*out, Tile("All PM", _show(KEY))]


def strip() -> list[Tile]:
    """In the line above the bar, in Drawings and in Sheets, while other clouds are shown than those that are printed."""
    if not clouds.looking():
        return []
    about_it = "These clouds are not the ones that are printed. Press to see those again"
    return [Tile(f"Clouds of {core.pm_name(clouds.looked_at)}", _run("revision_show_clouds", number=0), about_it, True)]


def why_not_seen(target, context):
    """For Why Can't I See It?"""
    from bonsai.bim.module.project.visibility_why import Reason

    element, drawing = target.element, clouds.active_drawing() if tool.Ifc.get() else None
    if (
        element is None
        or drawing is None
        or not clouds.is_ours(element)
        or element in clouds.index().on_screen(drawing)
    ):
        return None
    number = clouds.index().numbers.get(element.id(), 0)
    if not number:
        return None
    return Reason(
        f"The cloud belongs to {core.pm_name(number)}. Only the clouds of the last change memo are shown. "
        "Changes in Sheets can show those of an earlier one"
    )
