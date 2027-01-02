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
"""The window at the right in Analysis and Cost Estimation: what a calculation says, line by line.

Every calculation gives an answer of the same shape (bim/module/analysis/answer.py) and keeps it. Nothing is worked out
here: the window only shows it, and a click on a line selects what the line is about. analysis_menu.py and costs_menu.py
say what is on the bar."""

import weakref

import bpy

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.analysis import answer
from bonsai.bim.module.project import hidden_list, link_visibility

from .menus import Tile

NAMES = {"DAYLIGHT": "Daylight", "ENERGY": "Energy", "FIRE": "Fire", "FRAME": "Frame", "COST": "Cost"}
OF_MODE = {"ANALYSIS": ("DAYLIGHT", "ENERGY", "FIRE", "FRAME"), "COSTS": ("COST",)}
# what works it out, and its settings
MAKERS = {
    "DAYLIGHT": ("fork_daylight", {}),
    "ENERGY": ("fork_energy", {}),
    "FIRE": ("fork_fire_check", {}),
    "FRAME": ("fork_frame", {"whole": True}),
    "COST": ("fork_cost_estimate", {}),
}
COLOURS = {"OK": (0.42, 0.78, 0.47, 1.0), "CLOSE": (0.96, 0.74, 0.25, 1.0), "BAD": (0.95, 0.31, 0.12, 1.0)}
ON_LIGHT = {"OK": (0.05, 0.42, 0.14, 1.0), "CLOSE": (0.55, 0.33, 0.0, 1.0), "BAD": (0.72, 0.16, 0.02, 1.0)}
# never by the colour alone
MARKS = {
    "OK": [[(4, 13), (10, 19), (20, 6)]],
    "CLOSE": [[(12, 4), (12, 14)], [(12, 18), (12, 20)]],
    "BAD": [[(5, 5), (19, 19)], [(19, 5), (5, 19)]],
    "MISSING": [[(7, 8), (9, 5), (14, 5), (17, 8), (16, 11), (12, 13), (12, 15)], [(12, 18), (12, 20)]],
}
FOLDS = {"RESTS": "What it rests on", "LEFT": "Not counted"}

# the key of a change is a uuid and then the class of the operator that made it
WRITERS = {"Daylight": "DAYLIGHT", "Energy": "ENERGY", "FireCheck": "FIRE", "CostEstimate": "COST"}
RESTS_ON = {"ENERGY": ("DAYLIGHT",)}  # the LT that daylight asks for
_changed: dict[str, tuple] = {}  # kind: ((since, until), whether the model has changed between them)
_on_card: tuple = (None, [])


def on_card(mode: str, element) -> list[tuple[str, str]]:
    """[(key of card.ITEMS, the text)]: what the calculations have written on this object. Read from the IFC once for every change."""
    global _on_card
    what = (mode, element.id(), IfcStore.last_transaction, id(tool.Ifc.get()))
    if _on_card[0] == what:
        return _on_card[1]
    from bonsai.bim.module.cost_estimate import operator as cost
    from bonsai.bim.module.daylight import operator as daylight
    from bonsai.bim.module.energy import read as energy
    from bonsai.bim.module.energy import window_values
    from bonsai.bim.module.fire_check import operator as fire

    found = []
    for kind, about in (("DAYLIGHT", daylight), ("ENERGY", energy), ("FIRE", fire), ("COST", cost)):
        if kind in OF_MODE.get(mode, ()):
            try:
                if kind == "ENERGY" and (text := window_values.words(element)):
                    found.append(("OUT_WINDOW", text))
                    continue
                text = about.card(element)
            except Exception as error:  # an unusual object: the rest of the card still works
                print(f"Simple: {NAMES[kind]} of {element} can't be read: {error!r}")
                continue
            if text:
                found.append((f"OUT_{kind}", text))
    _on_card = (what, found)
    return found


def on_card_of_several(mode: str, elements: list) -> list[tuple[str, str]]:
    """Only what can be typed for all of them at once: what windows let through."""
    global _on_card
    what = (mode, tuple(e.id() for e in elements), IfcStore.last_transaction, id(tool.Ifc.get()))
    if _on_card[0] == what:
        return _on_card[1]
    from bonsai.bim.module.energy import window_values

    found = []
    if "ENERGY" in OF_MODE.get(mode, ()):
        texts = {window_values.words(element) for element in elements}
        if None not in texts:
            found = [("OUT_WINDOW", texts.pop() if len(texts) == 1 else "differs")]
    _on_card = (what, found)
    return found


first: dict[str, int] = {}  # kind: the uppermost line that is shown
_shown: dict[str, str] = {}  # mode: the kind whose window is open
_unfolded: set[tuple[str, str]] = set()  # (kind, the part) that is open
_seen: dict[str, tuple] = {}  # kind: (the answer, the last change of the model when it came)
_window: dict[int, tuple] = {}  # region: (x0, y0, x1, y1, kind) that the wheel moves
_most: dict[str, int] = {}
_lines: tuple = (None, [])  # what they were laid out for, and the lines
_picked: dict[str, int] = {}  # kind: the line that was pressed last
_followed: tuple = ("", "")  # (kind, GlobalId) of the object that the list was scrolled to
_file = None  # the model that all of it is about


def forget() -> None:
    global _lines, _followed, _on_card
    for kept in (first, _shown, _unfolded, _seen, _changed, _window, _most, _picked):
        kept.clear()
    _lines, _followed, _on_card = (None, []), ("", ""), (None, [])
    answer.forget()


def kind_of(mode: str) -> str:
    return _shown.get(mode, "")


def is_open(mode: str) -> bool:
    return mode in OF_MODE and answer.current(kind_of(mode)) is not None


def show(mode: str, kind: str) -> None:
    _shown[mode] = kind


def is_built(kind: str) -> bool:
    try:
        getattr(bpy.ops.bim, MAKERS[kind][0]).get_rna_type()
    except (KeyError, AttributeError):
        return False
    return True


def is_stale(kind: str) -> bool:
    """The model has been changed since. A save is no change, and not that another calculation has written down its answer."""
    seen = _seen.get(kind)
    if seen is None or seen[1] == IfcStore.last_transaction:
        return False
    what = (seen[1], IfcStore.last_transaction)
    if _changed.get(kind, (None,))[0] != what:
        _changed[kind] = (what, _has_changed(kind, seen[1]))
    return _changed[kind][1]


def _has_changed(kind: str, since: str) -> bool:
    done = list(reversed(tool.Ifc.get().history))  # one for every step, but only the latest are kept
    for i, step in enumerate(reversed(IfcStore.history)):
        if step["key"] == since:
            return False
        name = step["key"][36:]
        if i < len(done) and not (_moves(done[i].operations) if name == "ExportIFC" else done[i].operations):
            continue  # nothing in the file was touched
        maker = WRITERS.get(name)
        if maker is None or maker in RESTS_ON.get(kind, ()):
            return True
    return bool(since)  # undone further back than that


def _moves(operations) -> bool:
    """A save writes down what was moved by hand, which is a change, and the storey in the properties of an object, which is none."""
    model = tool.Ifc.get()
    for o in operations:
        kind = o["value"]["type"] if o["action"] in ("create", "delete") else ""
        if not kind:
            try:
                kind = model.by_id(o["id"]).is_a()
            except (KeyError, RuntimeError):
                return True
        if kind not in ("IfcPropertySet", "IfcPropertySingleValue", "IfcRelDefinesByProperties"):
            return True
    return False


def notice(mode: str) -> str:
    """The kind of an answer that has come since the last picture; its window opens by itself. What was said about
    another file is forgotten."""
    global _file
    new, here = "", tool.Ifc.get()
    if _file is None or _file() is not here:
        if _file is not None and _file() is not None:
            forget()
        _file = weakref.ref(here)
    for kind in OF_MODE.get(mode, ()):
        now = answer.current(kind)
        if now is not None and (kind not in _seen or _seen[kind][0] is not now):
            _seen[kind] = (now, IfcStore.last_transaction)
            _shown[mode] = new = kind
            first[kind] = 0
            _picked.pop(kind, None)
    return new


# --- the bar and the line over it ------------------------------------------------------------------------------


def work_out(kind: str):
    def do(context, operator):
        name, settings = MAKERS[kind]
        getattr(bpy.ops.bim, name)("INVOKE_DEFAULT", True, **settings)

    return do


def press_bar(context, mode: str, kind: str, operator) -> None:
    """Shows it; works it out when it has not been. The same once more closes the window."""
    if kind_of(mode) == kind and answer.current(kind):
        show(mode, "")
        return
    show(mode, kind)
    if not answer.current(kind):
        work_out(kind)(context, operator)


def strip(context, mode: str) -> list[Tile]:
    kind = kind_of(mode)
    if not kind:
        return []
    if not answer.current(kind):
        return [Tile(NAMES[kind], work_out(kind), "Not worked out yet. Press to begin")]
    stale = is_stale(kind)
    about = "The model has changed since. Work it out again" if stale else "Change the settings, and work it out again"
    return [
        Tile(NAMES[kind], lambda context, operator: show(mode, ""), "Close the window"),
        Tile("Work Out Again..." if stale else "Settings...", work_out(kind), about, stale),
    ]


# --- drawing ---------------------------------------------------------------------------------------------------


def wheel(region, x: float, y: float, step: int) -> bool:
    if not (found := _window.get(region.as_pointer())):
        return False
    x0, y0, x1, y1, kind = found
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    scroll(kind, step * 2)
    return True


def box(region) -> tuple | None:
    """(left, lower edge) of the window, for what has to make way."""
    return _window.get(region.as_pointer(), ())[:2] or None


def scroll(kind: str, step: int) -> None:
    first[kind] = max(0, min(first.get(kind, 0) + step, _most.get(kind, 0)))


def _wrapped(o, text: str, size: float, most: float, lines: int = 99) -> list[str]:
    out, line = [], ""
    for word in text.split():
        if line and o._width(f"{line} {word}", size) > most:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    out = [*out, line] if line else out
    return out if len(out) <= lines else [*out[: lines - 1], o._short(" ".join(out[lines - 1 :]), size, most)]


def _laid_out(o, u: float, now, kind: str, wide: float) -> list[tuple]:
    """(height, what, its data): a head, a row, a text or a fold. Kept: hundreds of rooms are measured once."""
    global _lines
    unfolded = tuple(part for k, part in sorted(_unfolded) if k == kind)
    key = (id(now), u, round(wide), unfolded)
    if _lines[0] == key:
        return _lines[1]
    small, out, group = 10 * u, [], None
    for i, row in enumerate(now.rows):
        if row.group != group and row.group:
            out.append((24 * u, "head", row.group))
        group = row.group
        said = (
            _wrapped(o, row.note, small, wide - 30 * u, 3)
            if row.state in ("BAD", "CLOSE", "MISSING") or not row.value
            else []
        )
        out.append((23 * u + 13 * u * len(said), "row", ("rows", i, said)))
    for part, entries in (("RESTS", now.rests_on), ("LEFT", now.left_out)):
        if not entries:
            continue
        out.append((28 * u, "fold", (part, len(entries))))
        if (kind, part) not in _unfolded:
            continue
        for i, entry in enumerate(entries):
            if part == "LEFT":
                said = _wrapped(o, entry.note, small, wide - 30 * u, 3)
                out.append((23 * u + 13 * u * len(said), "row", ("left_out", i, said)))
                continue
            for n, line in enumerate(_wrapped(o, entry, small, wide - 26 * u)):
                out.append((15 * u, "text", (line, n == 0)))
    _lines = (key, out)
    return out


def _chosen_id(context) -> str:
    obj = context.active_object
    element = tool.Ifc.get_entity(obj) if obj is not None and obj.select_get() else None
    return getattr(element, "GlobalId", "") if element else ""


def _follow(context, now, kind: str, lines: list) -> str:
    """What is chosen in the model is seen in the list."""
    global _followed
    guid = _chosen_id(context)
    if (kind, guid) == _followed:
        return guid
    _followed = (kind, guid)
    if guid:
        for place, (_high, what, data) in enumerate(lines):
            if what == "row" and guid in getattr(now, data[0])[data[1]].ids and _picked.get(kind) is None:
                first[kind] = min(max(0, place - 3), _most.get(kind, len(lines)))
                break
    else:
        _picked.pop(kind, None)
    return guid


def draw(s, context, right: float, top: float, mode: str) -> None:
    """At the right, under Blender's axes."""
    from . import overlay as o

    _window.pop(s.region.as_pointer(), None)
    kind = kind_of(mode)
    now = answer.current(kind) if kind else None
    if now is None:
        return
    u, size, small, big = s.u, 11 * s.u, 10 * s.u, 14 * s.u
    wide = max(270 * u, min(400 * u, (s.right - s.left) * 0.36))
    x1, x0 = right, right - wide
    low = max(s.bottom + 14 * u, hidden_list.tops.get(s.region.as_pointer(), 0.0) + 10 * u)
    low = o._clear_of_the_bar(s, x0, low)
    headline = _wrapped(o, now.headline, big, wide - 24 * u, 4)
    stale = is_stale(kind)
    head = 30 * u + 19 * u * len(headline) + (17 * u if stale else 0) + 6 * u
    room = top - low - head - 10 * u
    if room < 60 * u:
        return
    lines = _laid_out(o, u, now, kind, wide - 12 * u)
    guid = _follow(context, now, kind, lines)
    all_of_it = sum(line[0] for line in lines)
    fits_all = all_of_it <= room
    space = room if fits_all else room - 18 * u
    # the last lines fill the window when it is scrolled to its end
    left, last = space, len(lines)
    while last and lines[last - 1][0] <= left:
        last -= 1
        left -= lines[last][0]
    _most[kind] = 0 if fits_all else last
    start = first[kind] = max(0, min(first.get(kind, 0), _most[kind]))
    shown, used = [], 0.0
    for line in lines[start:]:
        if used + line[0] > space:
            break
        shown.append(line)
        used += line[0]
    tall = head + used + (18 * u if not fits_all else 0) + 8 * u
    y = top
    o._card(x0 - 3 * u, y - tall - 3 * u, x1 + 3 * u, y + 3 * u, (*o.CARD[:3], 0.97), 9 * u)
    s.buttons.append((x0 - 3 * u, y - tall - 3 * u, x1 + 3 * u, y + 3 * u, ("nothing",)))
    _window[s.region.as_pointer()] = (x0, y - tall, x1, y, kind)
    o._write(NAMES[kind], x0 + 12 * u, y - 18 * u, size, o.DIM)
    if len(now.files) > 1:
        text = f"{len(now.files)} files"
        o._write(text, x1 - 34 * u - o._width(text, small), y - 18 * u, small, o.DIM)
    s.button(x1 - 26 * u, y - 25 * u, x1 - 4 * u, y - 4 * u, ("answer", "close"))
    o._icon(MARKS["BAD"], x1 - 22 * u, y - 8 * u, 13 * u, o.TEXT)
    y -= 30 * u
    ink = COLOURS.get(now.state, o.TEXT)
    for line in headline:
        o._write(line, x0 + 12 * u, y - 14 * u, big, ink)
        y -= 19 * u
    if stale:
        o._write("The model has changed since", x0 + 12 * u, y - 11 * u, small, o.HOT)
        y -= 17 * u
    y -= 6 * u
    picked = _picked.get(kind)
    for high, what, data in shown:
        if what == "head":
            o._write(o._short(data, small, wide - 24 * u), x0 + 12 * u, y - 16 * u, small, o.DIM)
        elif what == "text":
            text, begins = data
            if begins:
                o._write("-", x0 + 12 * u, y - 11 * u, small, o.DIM)
            o._write(text, x0 + 22 * u, y - 11 * u, small, o.TEXT)
        elif what == "fold":
            part, count = data
            is_open = (kind, part) in _unfolded
            s.button(x0 + 4 * u, y - 26 * u, x1 - 4 * u, y - 4 * u, ("answer", "fold", part))
            arrow = [[(6, 9), (12, 15), (18, 9)]] if is_open else [[(9, 6), (15, 12), (9, 18)]]
            o._icon(arrow, x0 + 9 * u, y - 9 * u, 12 * u, o.DIM)
            o._write(f"{FOLDS[part]} ({count})", x0 + 26 * u, y - 19 * u, size, o.DIM)
        else:
            _row(s, o, now, data, x0 + 5 * u, x1 - 5 * u, y, high, guid, picked)
        y -= high
    if not fits_all:
        below = len(lines) - start - len(shown)
        text = f"{below} more below" if below else f"{start} more above"
        s.button(x0 + 5 * u, y - 17 * u, x1 - 5 * u, y, ("answer", "scroll", 6 if below else -len(lines)))
        o._write(text, x0 + 12 * u, y - 12 * u, small, o.DIM)


def _row(s, o, now, data: tuple, x0: float, x1: float, y: float, high: float, guid: str, picked) -> None:
    part, index, said = data
    row, u, size, small = getattr(now, part)[index], s.u, 11 * s.u, 10 * s.u
    on = picked == (part, index) or picked is None and guid != "" and guid in row.ids
    action = ("answer", "row", part, index)
    if row.ids or row.note:
        s.button(x0, y - high + u, x1, y - u, action, o.LIGHT if on else None)
    elif on:
        o._card(x0, y - high + u, x1, y - u, o.LIGHT, 5 * u)
    ink, dim = (o.DARK, o.DARK) if on else (o.TEXT, o.DIM)
    if row.state in MARKS:
        colour = (ON_LIGHT if on else COLOURS).get(row.state, dim)
        o._icon(MARKS[row.state], x0 + 5 * u, y - 5 * u, 13 * u, colour)
    end = x1 - 7 * u - o._width(row.value, size)
    o._write(row.value, end, y - 16 * u, size, ink)
    o._write(o._short(row.name, size, end - x0 - 32 * u), x0 + 24 * u, y - 16 * u, size, ink)
    y -= 16 * u
    for line in said:
        y -= 13 * u
        o._write(line, x0 + 24 * u, y, small, dim)


# --- what the buttons do ---------------------------------------------------------------------------------------


def about(context, action: tuple) -> str:
    if action[1] == "row":
        now = answer.current(kind_of(_mode(context)))
        if now is None or action[3] >= len(getattr(now, action[2])):
            return ""
        row = getattr(now, action[2])[action[3]]
        what = "Click: select it. Once more: look at it" if row.ids else ""
        return "\n".join(text for text in (row.note, what) if text)
    return {"close": "Close the window. The button on the bar opens it again", "scroll": "The mouse wheel does the same"}.get(
        action[1], ""
    )  # fmt: skip


def _mode(context) -> str:
    from . import modes

    return modes.mode_of(context.workspace)


def press(context, what: str, rest: list, operator) -> None:
    mode = _mode(context)
    kind = kind_of(mode)
    if what == "close":
        show(mode, "")
    elif what == "scroll":
        scroll(kind, rest[0])
    elif what == "fold":
        _unfolded.symmetric_difference_update({(kind, rest[0])})
    elif what == "row":
        now = answer.current(kind)
        row = getattr(now, rest[0])[rest[1]] if now else None
        if row is None or not row.ids:
            return
        again = _picked.get(kind) == tuple(rest)
        _picked[kind] = tuple(rest)
        select(context, row.ids, again, operator)


def select(context, guids: list[str], look: bool, operator) -> None:
    ifc_file, found = tool.Ifc.get(), []
    for guid in guids:
        try:
            element = ifc_file.by_guid(guid)
        except RuntimeError:
            continue  # in a linked file
        if isinstance(obj := tool.Ifc.get_object(element), bpy.types.Object):
            found.append((element, obj))
    if found and found[0][0].is_a("IfcSpace"):
        go_to_room(context, found[0][0], found[0][1].visible_get())
    for obj in context.selected_objects:
        obj.select_set(False)
    seen = [obj for _element, obj in found if obj.visible_get()]
    for obj in seen:
        obj.select_set(True)
    if seen:
        context.view_layer.objects.active = seen[0]
        if look:
            bpy.ops.view3d.view_selected()
        if len(seen) < len(found):
            operator.report({"INFO"}, f"{len(seen)} selected, {len(found) - len(seen)} more are hidden")
    elif found:
        operator.report({"INFO"}, "It is hidden now. Unhide All under Explore shows it")
    elif not _select_linked(context, guids, operator):
        operator.report({"INFO"}, "It is no longer in the model")


def _select_linked(context, guids: list[str], operator) -> bool:
    """Linked files can only have one object chosen at a time."""
    for link in tool.Project.get_project_props().links:
        if not link.is_loaded:
            continue
        for guid in guids[:50]:
            if chunk := link_visibility.find_chunk(link, guid):
                tool.Project.Link.select_linked_element(context, chunk, guid)
                more = f", the first of {len(guids)}" if len(guids) > 1 else ""
                operator.report({"INFO"}, f"In the linked file {bpy.path.basename(link.filepath)}{more}")
                return True
    return False


def go_to_room(context, space, is_seen: bool = False) -> None:
    """Shows its storey from above; is_seen: unless the whole building is looked at, and the room is there."""
    from . import spaces_menu

    storey = next(
        (r.RelatingObject for r in getattr(space, "Decomposes", ()) if r.RelatingObject.is_a("IfcBuildingStorey")), None
    )
    if storey is None or is_seen and (not spaces_menu.is_on() or storey == spaces_menu.storey()):
        return
    if not spaces_menu.is_on():
        spaces_menu.enter(context, always=True)
    spaces_menu.go(context, storey.id(), "ONLY")


class AnswerReport(bpy.types.Operator):
    bl_idname = "bim.fork_answer_report"
    bl_label = "Report as PDF"
    bl_description = "Write what the window says as a PDF beside the project, and open it"
    bl_options = {"INTERNAL"}

    kind: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def execute(self, context):
        from bonsai.bim.module.analysis import report

        now = answer.current(self.kind)
        if now is None:
            self.report({"INFO"}, f"Work out {NAMES.get(self.kind, 'it')} first")
            return {"CANCELLED"}
        path = tool.Ifc.get_path()
        if not path:
            self.report({"WARNING"}, "Save the project first: the report is put beside it")
            return {"CANCELLED"}
        try:
            target = report.write(now, NAMES[self.kind], path, is_stale(self.kind))
        except PermissionError:
            self.report({"ERROR"}, "The report is open in another program. Close it there first")
            return {"CANCELLED"}
        if not bpy.app.background:
            bpy.ops.wm.path_open(filepath=str(target))
        self.report({"INFO"}, f"Written: {target}")
        return {"FINISHED"}


CLASSES = (AnswerReport,)
