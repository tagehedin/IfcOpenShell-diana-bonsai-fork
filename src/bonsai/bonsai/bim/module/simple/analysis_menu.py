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
"""The bar of Analysis: daylight, energy, fire and the frame. What each says stands in the window at the right
(answers.py). When it is about rooms, the storey is seen from above, as in Spaces, and every room says its own part."""

import bpy

import bonsai.tool as tool

from . import answers, menus, modes, spaces_menu, storeys
from .menus import Tile

MODE = "ANALYSIS"
SUN = [((12, 12), 4.0), *[[a, b] for a, b in (((12, 2), (12, 5)), ((12, 19), (12, 22)), ((2, 12), (5, 12)), ((19, 12), (22, 12)), ((5, 5), (7, 7)), ((17, 17), (19, 19)), ((19, 5), (17, 7)), ((7, 17), (5, 19)))]]  # fmt: skip
HOUSE = [[(3, 12), (12, 4), (21, 12)], [(5, 10.5), (5, 20), (19, 20), (19, 10.5)], [(13, 9), (9, 15), (14, 14), (11, 19)]]  # fmt: skip
FLAME = [[(12, 2), (17, 8), (18, 14), (15, 20), (9, 20), (6, 15), (7, 11), (10, 13), (10, 8), (12, 2)], [(12, 20), (10, 17), (12, 14), (14, 17), (12, 20)]]  # fmt: skip
BEAMS = [[(3, 5), (21, 5), (21, 8), (3, 8), (3, 5)], [(5, 8), (5, 20)], [(12, 8), (12, 20)], [(19, 8), (19, 20)], [(3, 20), (21, 20)]]  # fmt: skip
PAGE = [[(5, 3), (15, 3), (19, 7), (19, 21), (5, 21), (5, 3)], [(15, 3), (15, 7), (19, 7)], [(8, 12), (16, 12)], [(8, 16), (16, 16)]]  # fmt: skip
BAR = (
    ("DAYLIGHT", "Daylight", SUN),
    ("ENERGY", "Energy", HOUSE),
    ("FIRE", "Fire", FLAME),
    ("FRAME", "Frame", BEAMS),
    ("REPORT", "Report", PAGE),
    ("PANELS", "Panels", [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(9, 5), (9, 19)], [(5, 9), (7, 9)], [(5, 12), (7, 12)]]),
)  # fmt: skip


def shows(context, key: str) -> bool:
    return key == answers.kind_of(MODE) and answers.answer.current(key) is not None


def ready(context, key: str) -> bool:
    if key == "PANELS":
        return True
    if key == "REPORT":
        return answers.answer.current(answers.kind_of(MODE)) is not None
    return answers.is_built(key)


def press(context, key: str, operator) -> None:
    if key == "PANELS":
        modes.toggle_panels(context.window, MODE)
    elif key == "REPORT":
        if not ready(context, key):
            operator.report({"INFO"}, "Open what the report is to be about first: Daylight, Energy, Fire or Frame")
            return
        bpy.ops.bim.fork_answer_report("EXEC_DEFAULT", kind=answers.kind_of(MODE))
    elif not answers.is_built(key):
        menus.not_built(context, operator)
    else:
        if key == "FRAME" and not answers.answer.current(key):
            from bonsai.bim.module.frame import tell

            tell.keep()  # frames that were made earlier are in the model
        answers.press_bar(context, MODE, key, operator)
        stand_right(context)


def tiles(context, key: str) -> list[Tile]:
    return []


def has_rooms() -> bool:
    now = answers.answer.current(answers.kind_of(MODE))
    return now is not None and bool(now.rooms)


_look: dict | None = None  # where one looked before the storey was shown from above


def stand_right(context) -> None:
    """From above for what is about rooms, and the whole building for the rest."""
    if has_rooms() != spaces_menu.is_on():
        _turn(context)


def _to_the_worst(context) -> None:
    """The storey that is drawn on may have no rooms at all."""
    rooms = answers.answer.current(answers.kind_of(MODE)).rooms
    if any(label.guid in rooms for label in spaces_menu.labels()):
        return
    order = ("BAD", "CLOSE", "MISSING", "OK", "FACT")
    for guid in sorted(rooms, key=lambda g: order.index(rooms[g][1])):
        if (space := storeys.by_guid(guid)) is not None:  # not in a linked file
            answers.go_to_room(context, space)
            return


def _turn(context, operator=None) -> None:
    global _look
    if not spaces_menu.is_on():
        _look = modes._looking(context.window)
        spaces_menu.enter(context, always=True)
        _to_the_worst(context)
        return
    spaces_menu.leave()
    if _look is not None:
        modes._look_as(context.space_data, _look)
        _look = None


def strip(context) -> list[Tile]:
    from bonsai.bim.module.frame import operator as frames

    out = answers.strip(context, MODE)
    kind = answers.kind_of(MODE)
    if len(out) < 2:
        return out
    if has_rooms():
        above = spaces_menu.is_on()
        name = "Whole Building" if above else "Rooms from Above"
        note = "Show the building again" if above else "One storey, cut above the floor, with what every room gets"
        out.append(Tile(name, _turn, note))
    if kind == "FRAME":
        alone = frames.alone(context)
        name = "Show Building" if alone else "Show Only Frames"
        out.append(Tile(name, lambda c, o: bpy.ops.bim.fork_frame_show("EXEC_DEFAULT", True), "The frames lie inside walls and floors", alone))  # fmt: skip
        out.append(Tile("Price List", lambda c, o: bpy.ops.bim.fork_frame_prices(), "Timber, concrete and fittings, in Excel"))  # fmt: skip
    return out


def said_of(guid: str) -> tuple[str, str] | None:
    """(what it gets, state) for the text in a room, or None where nothing is known."""
    now = answers.answer.current(answers.kind_of(MODE))
    return now.rooms.get(guid) if now else None


def arrived():
    """A new answer about rooms has come: the storey is shown from above. A timer: not while a picture is drawn."""
    context = bpy.context
    for window in context.window_manager.windows:
        if modes.mode_of(window.workspace) != MODE or tool.Ifc.get() is None:
            continue
        area = modes._biggest(window.screen)
        region = next((r for r in area.regions if r.type == "WINDOW"), None)
        if area.type == "VIEW_3D" and region is not None:
            with context.temp_override(window=window, screen=window.screen, area=area, region=region):
                for obj in bpy.context.selected_objects if has_rooms() else ():
                    if (element := tool.Ifc.get_entity(obj)) is None or not element.is_a("IfcSpace"):
                        obj.select_set(False)  # its card would lie over the rooms
                stand_right(bpy.context)
                area.tag_redraw()
    return None
