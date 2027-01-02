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

"""The bar at the bottom in every tab but Model: a few things to press, each may open rows of tiles above it.

The numbers mean the bar, or the tiles while they are open; Esc closes the tiles. What is on the bar and what the tiles
do is said by one module for each mode (spaces_menu.py, drawing_menu.py, analysis_menu.py ...), which has:
    BAR = ((key, name, icon), ...)      in the order the work is done
    ready(context, key) -> bool         dimmed when something has to be done first
    shows(context, key) -> bool     only where a key opens a window: is it open?
    press(context, key, operator)   a press on the bar; may call show(key) to open its tiles
    tiles(context, key) -> [Tile]
    strip(context) -> Tile, [Tile] or None   the line above the bar while no tiles are open: what is open now, and what
                                    can be done with it. In a list the notes are said when the pointer rests on them"""

from collections.abc import Callable
from typing import NamedTuple

import bpy

import bonsai.tool as tool


class Tile(NamedTuple):
    name: str
    do: Callable  # (context, operator)
    note: str = ""
    on: bool = False


SOON = "SOON_"  # a key on the bar that starts with this is a place for something still to be built


def not_built(context, operator) -> None:
    operator.report({"INFO"}, "Not built yet")


def soon(name: str) -> Tile:
    return Tile(name, not_built)


_open: dict[str, str] = {}  # mode: the key on the bar whose tiles are open
first: dict[str, int] = {}  # mode: tiles left out before those that are shown


def module(mode: str):
    from . import analysis_menu, clash_menu, costs_menu, drawing_menu, links_menu, sheet_menu, spaces_menu

    return {
        "SPACES": spaces_menu,
        "DRAWINGS": drawing_menu,
        "SHEETS": sheet_menu,
        "LINKS": links_menu,
        "CLASHES": clash_menu,
        "ANALYSIS": analysis_menu,
        "COSTS": costs_menu,
    }.get(mode)


def mode(context) -> str:
    """The mode, when its bar can be used now."""
    from . import build_here, modes

    now = modes.mode_of(context.workspace)
    ready = tool.Ifc.get() is not None and context.mode == "OBJECT" and context.area and context.area.type == "VIEW_3D"
    if now == "DRAWINGS" and build_here.now(context):
        return ""  # its place is taken by the bar with the tools
    if now == "SHEETS" and ready:
        from bonsai.bim.module.sheet_view import views

        if views.BackToSheet.poll(context):  # gone into a view of the sheet: now it is a drawing one works in
            return "DRAWINGS"
    return now if ready and module(now) else ""


def opened(now: str) -> str:
    if now not in _open and hasattr(module(now), "at_first"):
        _open[now] = module(now).at_first()
    return _open.get(now, "")


def strip_of(context, now: str) -> list[Tile]:
    found = module(now).strip(context)
    return found if isinstance(found, list) else [found] if found else []


def show(now: str, key: str) -> None:
    _open[now], first[now] = key, 0


def forget() -> None:
    _open.clear()
    first.clear()


def press_bar(context, key: str, operator) -> None:
    now = mode(context)
    if key.startswith(SOON):
        not_built(context, operator)
    elif opened(now) == key:  # the same once more closes it
        show(now, "")
    elif now:
        show(now, "")
        module(now).press(context, key, operator)


def press_tile(context, index: int, operator) -> None:
    now = mode(context)
    found = module(now).tiles(context, opened(now)) if opened(now) else []
    if index < len(found):
        run(context, found[index], operator)


def run(context, tile: Tile, operator) -> None:
    try:
        tile.do(context, operator)
    except RuntimeError as error:  # it can't be used now; Blender says why
        text = str(error).strip().splitlines()
        message = text[-1] if text else "not possible now"
        operator.report({"WARNING"}, f"{tile.name}: {message.split('poll() ')[-1].removeprefix('Error:').strip()}")


def has_numbers(now: str) -> bool:
    """Not in Clashes: one writes a lot there, and a digit beside a field must not start anything."""
    return now != "CLASHES"


def press_number(context, number: int, operator) -> None:
    now = mode(context)
    if not has_numbers(now):
        return  # the key is ours all the same, so nothing else hears it either
    if opened(now):
        press_tile(context, first.get(now, 0) + number - 1, operator)
    elif number <= len(module(now).BAR):
        press_bar(context, module(now).BAR[number - 1][0], operator)


def _something_in_hand(context) -> bool:
    """A tool of the bar, or another page of it than the first."""
    from . import build, card, palette

    if not build.Build.poll(context):
        return False
    return palette.is_open or bool(card.in_hand(context)) or build.page > 0


def _info(context) -> bool:
    """Is what the project says about an object shown?"""
    from bonsai.bim.module.project import hidden_list

    from . import build_here

    building = build_here.can_build(context) and context.mode == "OBJECT"
    return building and context.area is not None and bool(hidden_list.queried(context.scene))


def _can_let_go(context) -> bool:
    """Nothing else is open and something of the building is selected: Esc lets it go, as in other programs."""
    from . import modes

    if context.mode != "OBJECT" or context.area is None or context.area.type != "VIEW_3D" or not tool.Ifc.get():
        return False
    return modes.mode_of(context.workspace) in {"MODEL", "SPACES"} and bool(context.selected_objects)


class Back(bpy.types.Operator):
    bl_idname = "bim.fork_simple_back"
    bl_label = "Simple: One Step Back"
    bl_description = "Close the row that was opened last, put down the tool in hand, or let go of what is selected"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        from bonsai.bim.module.painted_view import frame

        from . import answers, build_here, issues

        if frame.is_open(context) and mode(context) == "DRAWINGS":
            return True
        if mode(context) == "CLASHES" and issues.is_open or answers.is_open(mode(context)):
            return True
        if build_here.now(context):
            return (
                build_here.is_list_open or _something_in_hand(context) or bool(_info(context))
            )  # only Done ends it: Esc is often pressed twice
        return bool(opened(mode(context))) or _something_in_hand(context) or _info(context) or _can_let_go(context)

    def execute(self, context):
        from . import answers, build_here, palette

        if build_here.is_list_open:
            build_here.is_list_open = False
        elif opened(mode(context)):
            show(mode(context), "")
        elif mode(context) == "CLASHES":
            from . import issues

            issues.show(False)
        elif answers.is_open(mode(context)):
            answers.show(mode(context), "")
        elif mode(context) == "DRAWINGS":
            from . import picture_menu

            picture_menu.stop()
        elif palette.is_open:
            palette.back()
        else:
            from . import build

            info = _info(context)
            if in_hand := _something_in_hand(context):
                build.put_down()
            if info:
                from bonsai.bim.module.project import hidden_list

                selected, active = context.selected_objects, context.active_object
                hidden_list.query(context, None)
                for obj in selected:  # only the text goes away
                    obj.select_set(True)
                context.view_layer.objects.active = active
            elif not in_hand and _can_let_go(context):
                for obj in context.selected_objects:
                    obj.select_set(False)
        context.area.tag_redraw()
        return {"FINISHED"}
