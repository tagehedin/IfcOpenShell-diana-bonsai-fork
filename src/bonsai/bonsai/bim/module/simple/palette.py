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

"""All tools at once: More opens every tool in rows above the bar, and the one that is chosen brings its row to the bar.
One can make rows of one's own there, by dragging tools to them. They come first, and the first one is what the bar
shows when nothing is in hand. They are kept for the person on this computer, not in the project (fork)."""

import json
import os
from pathlib import Path

import bpy

from . import build

HIGH, HEAD = 62, 34
CROSS = [[(7, 7), (17, 17)], [(17, 7), (7, 17)]]

is_open = False
editing = False
first = 0  # of the rows that move, when there are more than there is room for
own: list[list[str]] = []
drag: dict | None = None  # thing, source (row, place), at, region, target (row, place)
_most = 0  # as far as it can be scrolled
_window: dict[int, tuple] = {}  # region: (x0, y0, x1, y1)
_track: dict[int, tuple] = {}  # region: (bottom, top) of the scrollbar
_places: dict[int, list[tuple]] = {}  # region: (row of one's own, y0, y1, left, width of a tool)


# --- the rows of one's own --------------------------------------------------------------------------------------


def _file() -> Path:
    return Path(bpy.utils.user_resource("DATAFILES", path="bonsai_simple")) / "tool_rows.json"


def read() -> None:
    try:
        found = json.loads(_file().read_text())
        rows = [list(dict.fromkeys(t for t in row if t in build.ALL and t != "OTHER")) for row in found]
        own[:] = [row[: build.ON_A_PAGE] for row in rows if row]
    except FileNotFoundError:
        pass
    except Exception as error:  # a broken file: there are the usual rows
        print("Simple: your own rows of tools could not be read:", error)


def _keep() -> str:
    """What went wrong, if anything."""
    try:
        file = _file()
        file.parent.mkdir(parents=True, exist_ok=True)
        new = file.with_suffix(".new")
        new.write_text(json.dumps([row for row in own if row]))
        os.replace(new, file)  # never half a file
    except OSError as error:
        return f"Your rows could not be saved: {error}"
    return ""


def put(rows: list[list[str]], thing: str, source: tuple | None, target: tuple | None) -> str:
    """Moves or copies a tool to a place in a row; without a target it is taken away. Says why when it can't be done."""
    if target:
        row, place = target
        there = rows[row].index(thing) if thing in rows[row] else -1
        if there < 0 and len(rows[row]) >= build.ON_A_PAGE:
            return f"That row is full: it holds {build.ON_A_PAGE} tools"
    if source:
        del rows[source[0]][source[1]]
    if target:
        if thing in rows[row]:  # once in a row is enough
            rows[row].remove(thing)
        if there >= 0 and there < place:
            place -= 1
        rows[row].insert(place, thing)
    return ""


# --- open, close and change ------------------------------------------------------------------------------------


def _to_the_bar() -> None:
    """The row of the tool in hand is on the bar; the first row when there is none."""
    build.page = next((i for i, row in enumerate(build.pages()) if build.current in row), 0)


def edit(on: bool) -> None:
    global editing, first
    if on and not editing:
        read()  # another Blender may have changed them
    if editing and not on:
        own[:] = [row for row in own if row]
    if on != editing:
        first = 0
        editing = on
        _to_the_bar()


def close() -> None:
    global is_open, first
    edit(False)
    is_open, first = False, 0
    _window.clear()
    _track.clear()
    _places.clear()


def toggle() -> None:
    global is_open
    if is_open:
        close()
    else:
        is_open = True


def back() -> None:
    """Esc: first out of the changes, then the rows close."""
    if editing:
        edit(False)
    else:
        close()


def show_row(index: int) -> None:
    if 0 <= index < len(build.pages()):
        build.page = index
        close()


def press(what: str, rest: list, operator) -> None:
    if what == "take":
        build.page = rest[0]
        bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing=rest[1], again=False)
        close()
    elif what == "row":
        show_row(rest[0])
    elif what == "edit":
        edit(True)
    elif what == "done":
        edit(False)
    elif what == "add":
        edit(True)
        if [] not in own:
            own.append([])
    elif what == "remove" and rest[0] < len(own):
        del own[rest[0]]
        if problem := _keep():
            operator.report({"WARNING"}, problem)


def about(action: tuple) -> str:
    what = action[1]
    if what == "hold":
        return "Drag it out of the row to take it away" if action[2] else "Drag it to a row of your own"
    return {
        "row": "Put this row on the bar. While all tools are shown, the number does the same",
        "edit": "Change your own rows: drag tools to them, within them or out of them",
        "done": "Keep the rows like this",
        "add": "A row of your own, to drag tools to",
        "remove": "Take this row away. The tools stay in the rows below",
        "bar": "Pull, or use the mouse wheel",
    }.get(what, "")


def wheel(region, x: float, y: float, step: int) -> bool:
    if not is_open or not (box := _window.get(region.as_pointer())):
        return False
    if not (box[0] <= x <= box[2] and box[1] <= y <= box[3]):
        return False
    scroll(first + step)
    return True


def scroll(to: int) -> None:
    global first
    first = max(0, min(to, _most))


# --- drawing ---------------------------------------------------------------------------------------------------


def _rows() -> tuple[list[tuple], list[tuple]]:
    """(those that stay in place, those that can be scrolled): (row of one's own or -1, row on the bar or -1, tools)"""
    mine, others, at = [], [], 0
    for i, row in enumerate(own):
        if row or editing:
            mine.append((i, at if row else -1, row))
        at += bool(row)
    for i, row in enumerate(build.usual_pages()):
        others.append((-1, at + i, row))
    return (mine, others) if editing else ([], mine + others)


def draw(s, context) -> None:
    global _most, first
    from . import overlay as o

    key = s.region.as_pointer()
    if not is_open:
        return
    u, high = s.u, HIGH * s.u
    x, w, _low, bar_top = o.bar_place(s)
    y0 = bar_top + 12 * u
    fit = max(1, int((s.top - 50 * u - y0 - (HEAD + 8) * u) / high))
    still, moving = _rows()
    if len(still) >= fit:  # too low a view to keep them in place
        still, moving = [], still + moving
    fits = min(len(moving), fit - len(still))
    _most = len(moving) - fits
    first = max(0, min(first, _most))
    shown = still + moving[first : first + fits]
    left, right = x - 4 * u, x + 9 * w + 4 * u
    top = y0 + len(shown) * high + HEAD * u
    s.buttons.append((left, y0 - 4 * u, right, top, ("nothing",)))
    _window[key] = (left, y0 - 4 * u, right, top)
    o._card(left, y0 - 4 * u, right, top, (*o.CARD[:3], 1.0), 9 * u)
    _draw_head(s, o, x, right, top)
    places = _places[key] = []
    y = top - HEAD * u
    for i, (mine, page, things) in enumerate(shown):
        if editing and mine >= 0:
            places.append((mine, y - high, y, x, w))
        _draw_row(s, o, context, mine, page, things, x, w, y)
        y -= high
        if still and i == len(still) - 1:
            o._card(x + 4 * u, y + 1 * u, right - 8 * u, y + 2 * u, o.OFF, 0)
    _track.pop(key, None)
    if _most:
        low, up = y0, y0 + fits * high
        _track[key] = (low, up)
        action, at = ("palette", "bar"), right - 9 * u
        s.buttons.append((at - 4 * u, low, right, up, action))
        o._card(at, low + 2 * u, at + 5 * u, up - 2 * u, o.HOVER_LESS, 2.5 * u)
        track = up - low - 4 * u
        long = max(18 * u, track * fits / len(moving))
        y = up - 2 * u - (track - long) * first / _most
        o._card(at, y - long, at + 5 * u, y, o.TEXT if o._hover == action else o.OFF, 2.5 * u)
    if drag and drag["region"] == key:
        _draw_drag(s, o, w)


def _draw_head(s, o, x: float, right: float, top: float) -> None:
    u, size = s.u, 11 * s.u
    text = "Drag tools to your own rows" if editing else "All Tools"
    offered = [("+ Row", "add")]
    if editing:
        offered.append(("Done", "done"))
    elif own:
        offered.append(("Edit", "edit"))
    x1 = right - 6 * u
    for name, what in reversed(offered):
        wide, action = o._width(name, size) + 20 * u, ("palette", what)
        s.button(x1 - wide, top - 29 * u, x1, top - 5 * u, action, o.HOVER if o._hover == action else o.HOVER_LESS)
        o._write(name, x1 - wide + 10 * u, top - 21 * u, size, o.TEXT)
        x1 -= wide + 5 * u
    o._write(o._short(text, size, x1 - x - 10 * u), x + 10 * u, top - 21 * u, size, o.DIM)


def _draw_row(s, o, context, mine: int, page: int, things: list[str], x: float, w: float, y: float) -> None:
    """y is its upper edge."""
    u, size, small = s.u, 11 * s.u, 9.5 * s.u
    low, up, middle = y - (HIGH - 2) * u, y - 2 * u, y - HIGH / 2 * u
    if editing and mine >= 0:
        o._card(x + 2 * u, low, x + build.ON_A_PAGE * w - 2 * u, up, o.HOVER_LESS, 6 * u)
        if not things:
            text = "Drop tools here"
            o._write(text, x + build.ON_A_PAGE * w / 2 - o._width(text, size) / 2, middle - 4 * u, size, o.DIM)
    for i, thing in enumerate(things):
        x0 = x + i * w
        on = not editing and build.is_chosen(context, thing)
        # where it comes from is a part of the action: a tool can be in several rows
        action = ("palette", "hold", (mine, i) if mine >= 0 else None, thing) if editing else ("palette", "take", page, thing)  # fmt: skip
        s.button(x0 + 1 * u, low, x0 + w - 1 * u, up, action, o.HOT if on else None)
        faint = editing and drag and drag["source"] == (mine, i)
        _draw_tool(o, u, thing, x0, w, up, o.DARK if on else o.OFF if faint else o.TEXT)
    x0, centre = x + build.ON_A_PAGE * w, x + (build.ON_A_PAGE + 0.5) * w - 4 * u
    if editing:
        if mine >= 0:
            s.button(centre - 14 * u, middle - 14 * u, centre + 14 * u, middle + 14 * u, ("palette", "remove", mine))
            o._icon(CROSS, centre - 10 * u, middle + 10 * u, 20 * u, o.TEXT)
        return
    s.button(x0 + 3 * u, low, x0 + w - 12 * u, up, ("palette", "row", page))
    name = o._short("My Row" if mine >= 0 else "Row", size, w - 16 * u)
    o._write(name, centre - o._width(name, size) / 2, middle, size, o.DIM)
    if page < 9:
        o._write(str(page + 1), centre - o._width(str(page + 1), small) / 2, middle - 14 * u, small, o.DIM)


def _draw_tool(o, u: float, thing: str, x0: float, w: float, up: float, colour) -> None:
    size, middle = 11 * u, x0 + w / 2
    o._icon(build.ALL[thing][5], middle - 12 * u, up - 7 * u, 24 * u, colour, True)
    name = o._short(build.ALL[thing][0], size, w - 4 * u)
    o._write(name, middle - o._width(name, size) / 2, up - 46 * u, size, colour)


def _draw_drag(s, o, w: float) -> None:
    u, (px, py) = s.u, drag["at"]
    o._card(px - w / 2, py - 28 * u, px + w / 2, py + 28 * u, (*o.HOVER[:3], 0.9), 6 * u)
    _draw_tool(o, u, drag["thing"], px - w / 2, w, py + 28 * u, o.TEXT)
    if drag["target"]:
        row, place = drag["target"]
        for mine, low, up, x, wide in _places[s.region.as_pointer()]:
            if mine == row:
                o._card(x + place * wide - 2 * u, low + 3 * u, x + place * wide + 2 * u, up - 3 * u, o.HOT, 2 * u)


# --- the mouse -------------------------------------------------------------------------------------------------


def target_at(region, x: float, y: float) -> tuple[int, int] | None:
    for mine, low, up, left, w in _places.get(region.as_pointer(), ()):
        if low <= y <= up and left - w / 2 <= x <= left + (build.ON_A_PAGE + 0.5) * w and mine < len(own):
            return mine, max(0, min(round((x - left) / w), len(own[mine])))
    return None


class DragTool(bpy.types.Operator):
    """As long as the button is down."""

    bl_idname = "bim.fork_palette_drag"
    bl_label = "Move a Tool"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        global drag
        from . import overlay

        _palette, _hold, source, thing = overlay._hover
        self.area, self.region, self.start = context.area, context.region, (event.mouse_x, event.mouse_y)
        self.far = 5 * context.preferences.system.ui_scale
        self.held = {"thing": thing, "source": source, "region": self.region.as_pointer(), "target": None}
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        global drag
        x, y = event.mouse_x - self.region.x, event.mouse_y - self.region.y
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            scroll(first + (1 if event.type == "WHEELDOWNMOUSE" else -1))
        elif event.type in {"ESC", "RIGHTMOUSE", "WINDOW_DEACTIVATE"} or not editing:
            return self.end({"CANCELLED"})
        elif event.type == "LEFTMOUSE" and event.value == "RELEASE":
            if drag:
                problem = put(own, drag["thing"], drag["source"], target_at(self.region, x, y)) or _keep()
                if problem:
                    self.report({"WARNING"}, problem)
            return self.end({"FINISHED"})
        elif abs(event.mouse_x - self.start[0]) + abs(event.mouse_y - self.start[1]) < self.far and not drag:
            return {"RUNNING_MODAL"}  # a click alone moves nothing
        drag = {**self.held, "at": (x, y), "target": target_at(self.region, x, y)}
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def end(self, result):
        global drag
        drag = None
        self.area.tag_redraw()
        return result

    def cancel(self, context):
        self.end({"CANCELLED"})


class PullRows(bpy.types.Operator):
    """The scrollbar, as long as the button is down."""

    bl_idname = "bim.fork_palette_scroll"
    bl_label = "Scroll the Tools"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        self.area, self.region = context.area, context.region
        self.pull(event)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def pull(self, event) -> None:
        if track := _track.get(self.region.as_pointer()):
            part = (track[1] - (event.mouse_y - self.region.y)) / max(track[1] - track[0], 1)
            scroll(round(part * _most))
            self.area.tag_redraw()

    def modal(self, context, event):
        if event.type == "MOUSEMOVE":
            self.pull(event)
        elif event.type in {"LEFTMOUSE", "ESC", "RIGHTMOUSE", "WINDOW_DEACTIVATE"}:
            return {"FINISHED"}
        return {"RUNNING_MODAL"}
