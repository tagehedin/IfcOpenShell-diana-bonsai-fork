# Bonsai - OpenBIM Blender Add-on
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

"""Links: every linked model in a list at the left, with an eye as in the Outliner, and at the right what can be done with
the ones that are chosen. The buttons are Bonsai's own, from its Links panel; Shift chooses more than one."""

import os

import bpy

import bonsai.tool as tool
from bonsai.bim.module.project import hidden_list, link_storeys, nav_proxy

MODE = "LINKS"
first = {"LINKS": 0, "STOREYS": 0}  # the uppermost line that is shown
_window: dict[int, list[tuple]] = {}  # region: (x0, y0, x1, y1, part) that the mouse wheel moves
_most = {"LINKS": 0, "STOREYS": 0}  # as far as each can be scrolled
_storeys: tuple = (None, [])  # of the chosen link: what it was looked up for, and the names

# the property, what it says, what is behind it, the operator that turns it
SWITCHES = (
    ("is_selectable", "Can be selected", "Click and select what is in this model", "toggle_link_selectability", {}),
    ("is_wireframe", "Wireframe", "Show only the edges of this model", "toggle_link_visibility", {"mode": "WIREFRAME"}),
    (
        "nav_show_shell",
        "Walls while the view turns",
        "In a heavy project the links are simplified while the view turns. On: walls, roofs and floors stay. Off: this model is hidden meanwhile",
        "toggle_link_nav_shell",
        {},
    ),
    (
        "generate_cut_fills",
        "Filled where it is cut",
        "Fill this model where a clipping plane cuts it, when Clipping Plane Fill is on",
        "toggle_link_generate_cut_fills",
        {},
    ),
)
ABOUT = {
    "choose": "Choose this link. Shift: one more",
    "eye": "Show or hide this model",
    "eyes": "Show all models, or hide them all",
    "link": "Link one or more IFC files",
    "latest": "Reload the files that are newer than what is shown. You can go on working meanwhile",
    "all": "Reload every file. You can go on working meanwhile",
    "load_all": "Load the links that are not loaded",
    "reload": "Read the file again. You can go on working meanwhile",
    "from": "Show another file instead: a newer version, or the same one in a new place",
    "move": "Unlock it and select it: G moves, R turns. Then Keep This Place",
    "keep": "It stays where it is now",
    "back": "Put it back where it was",
    "select": "Select its handle, the point the whole model hangs on",
    "find": "Find an object in this model by its GlobalId",
    "unload": "Take it out of the view and the memory. It stays in the list",
    "load": "Load it again",
    "remove": "Take it out of the project. The file itself is not touched",
    "storey": "Show or hide this storey of the model",
    "panels": "Bonsai's own panels, with all settings",
    "scroll": "Show more. The mouse wheel does the same",
}


def props():
    return tool.Project.get_project_props()


def forget() -> None:
    global _storeys
    _window.clear()
    first.update(LINKS=0, STOREYS=0)
    _storeys = (None, [])


def names() -> list[str]:
    """The file name of each link; a file that is linked several times gets a number."""
    found, seen = [], {}
    for link in props().links:
        name = os.path.basename(link.filepath.replace("\\", "/"))
        seen[name] = seen.get(name, 0) + 1
        found.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    return found


def chosen() -> list[int]:
    """The links that are chosen: those marked with Shift, or the active one."""
    links = props().links
    marked = [i for i, link in enumerate(links) if link.selected]
    if len(marked) > 1:
        return marked
    now = props().active_link_index
    return [now] if 0 <= now < len(links) else []


def choose(index: int, more: bool) -> None:
    links, before = props().links, chosen()
    if more:
        for i in before:
            links[i].selected = True
        links[index].selected = not (index in before)
        if (left := [i for i, link in enumerate(links) if link.selected]) and not links[index].selected:
            index = left[-1]
    if not more or sum(link.selected for link in links) < 2:
        for link in links:
            link.selected = False
    props().active_link_index, first["STOREYS"] = index, 0


def is_shown(link) -> bool:
    if link.is_hidden or not (handle := tool.Project.get_link_empty_handle(link)):
        return False
    if nav_proxy._State.shell_on and handle.name in nav_proxy._State.hidden_by_us:
        return True  # simplified while the view turns: it comes back by itself
    return not handle.hide_get()


def show(index: int, on: bool) -> None:
    link = props().links[index]
    if on and link.is_hidden:  # hidden in the Links panel, which takes it out of the view layer
        bpy.ops.bim.toggle_link_visibility(link_index=index, mode="VISIBLE")
    if handle := tool.Project.get_link_empty_handle(link):
        if not on and handle.name in nav_proxy._State.hidden_by_us:
            nav_proxy._State.hidden_by_us.remove(handle.name)  # or it is shown again when the view stops
        handle.hide_set(not on)


def redraw() -> None:
    """A reload in the background has come further."""
    from . import modes

    for window in bpy.context.window_manager.windows:
        if modes.mode_of(window.workspace) == MODE:
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()


def _state(link) -> tuple[str, bool]:
    """(what is to be said about it in the list, is it urgent)"""
    from bonsai.bim.module.project import operator
    from bonsai.bim.module.project.link_jobs import LinkJobs

    if stage := LinkJobs.stage_of(link.filepath):
        return {"waiting": "waiting", "reloading...": "reloading"}.get(stage, "ready"), False
    if not link.is_loaded:
        return "not loaded", False
    if link.filepath in operator._stale_link_paths:
        return "newer file", True
    return ("moving", True) if link.is_editing else ("", False)


def storeys_of(index: int) -> list[str]:
    """The names of the storeys of a link, as they are in its cache."""
    global _storeys
    from bonsai.bim.module.project.ui import _link_root_collection

    link = props().links[index]
    now = (link.filepath, link.is_loaded, len(bpy.data.collections))
    if _storeys[0] != now:
        root = _link_root_collection(link.filepath) if link.is_loaded else None
        _storeys = (now, [c.name for c in root.children] if root else [])
    return _storeys[1]


# --- drawing ---------------------------------------------------------------------------------------------------


def wheel(region, x: float, y: float, step: int) -> bool:
    for x0, y0, x1, y1, part in _window.get(region.as_pointer(), ()):
        if x0 <= x <= x1 and y0 <= y <= y1:
            _scroll(part, first[part] + step)
            return True
    return False


def _scroll(part: str, to: int) -> None:
    first[part] = max(0, min(to, _most[part]))


def draw(s, context, right: float, top: float) -> None:
    _window[s.region.as_pointer()] = []
    _draw_list(s)
    _draw_actions(s, right, top)


def _fit(part: str, count: int, fit: int) -> int:
    """The first line to show."""
    _most[part] = max(0, count - fit)
    first[part] = max(0, min(first[part], _most[part]))
    return first[part]


def _more(s, o, part: str, x0: float, x1: float, y: float, step: int, text: str) -> None:
    s.button(x0, y - 17 * s.u, x1, y, ("links", "scroll", part, step))
    o._write(text, x0 + 10 * s.u, y - 12 * s.u, 10 * s.u, o.DIM)


def _draw_list(s) -> None:
    from . import overlay as o

    u, size, small, high = s.u, 11 * s.u, 10 * s.u, 26 * s.u
    links, called = props().links, names()
    if not links:
        return
    states = [_state(link) for link in links]
    texts = [o._width(n, size) + (o._width(t, small) + 14 * u if t else 0) for n, (t, _) in zip(called, states)]
    wide = max(190 * u, min(380 * u, (s.right - s.left) * 0.34, max(texts) + 60 * u))
    fit = min(len(links), max(3, int((s.top - s.bottom - 210 * u) // high)))
    top = _fit("LINKS", len(links), fit)
    more = 18 * u if len(links) > fit else 0
    tall = 32 * u + fit * high + 2 * more
    x0, y = s.left + 12 * u, (s.top + s.bottom + tall) / 2
    x1 = x0 + wide
    o._card(x0 - 3 * u, y - tall - 3 * u, x1 + 3 * u, y + 3 * u, o.CARD, 8 * u)
    s.buttons.append((x0 - 3 * u, y - tall - 3 * u, x1 + 3 * u, y + 3 * u, ("nothing",)))
    _window[s.region.as_pointer()].append((x0, y - tall, x1, y, "LINKS"))
    seen = [is_shown(link) for link in links]
    s.button(x0 + 3 * u, y - 27 * u, x0 + 29 * u, y - 2 * u, ("links", "eyes", not all(seen)))
    o._icon(o.EYE if any(seen) else o.EYE + o.CROSSED, x0 + 8 * u, y - 6 * u, 16 * u, o.TEXT if all(seen) else o.DIM)
    o._write("Linked files", x0 + 36 * u, y - 19 * u, size, o.DIM)
    o._write(str(len(links)), x1 - 10 * u - o._width(str(len(links)), size), y - 19 * u, size, o.DIM)
    y -= 32 * u
    if more:
        if top:
            _more(s, o, "LINKS", x0, x1, y, -3, f"{top} more above")
        y -= more
    picked = chosen()
    for i in range(top, top + fit):
        on, (state, urgent) = i in picked, states[i]
        ink = o.DARK if on else o.TEXT if seen[i] else o.DIM
        s.button(x0, y - high + u, x1, y - u, ("links", "choose", i), o.LIGHT if on else None)
        if links[i].is_loaded:
            eye = ("links", "eye", i)
            s.button(x0 + 3 * u, y - high + u, x0 + 29 * u, y - u, eye, o.HOVER if o._hover == eye and not on else None)
            o._icon(o.EYE if seen[i] else o.EYE + o.CROSSED, x0 + 8 * u, y - 5 * u, 16 * u, ink)
        end = x1 - 10 * u - o._width(state, small)
        if state:
            o._write(state, end, y - 17 * u, small, o.HOT if urgent else o.DARK if on else o.DIM)
        o._write(o._short(called[i], size, end - x0 - 44 * u), x0 + 36 * u, y - 17 * u, size, ink)
        y -= high
    if more and top + fit < len(links):
        _more(s, o, "LINKS", x0, x1, y, 3, f"{len(links) - top - fit} more below")


def _draw_actions(s, right: float, top: float) -> None:
    """At the right, under Blender's axes, as the issues in Clashes."""
    from bonsai.bim.module.project import operator

    from . import overlay as o

    u, size, small = s.u, 11 * s.u, 10 * s.u
    links, called, picked = props().links, names(), chosen()
    wide = 300 * u
    x1, x0 = right, right - wide
    low = max(s.bottom + 14 * u, hidden_list.tops.get(s.region.as_pointer(), 0.0) + 10 * u)
    lines = []  # (height, paint(y))

    def gap(tall: float = 8):
        lines.append((tall * u, lambda y: None))

    def text(words: str, colour=o.DIM, tall: float = 16, large: float = small):
        lines.append(
            (
                tall * u,
                lambda y: o._write(o._short(words, large, wide - 24 * u), x0 + 12 * u, y - 12 * u, large, colour),
            )
        )

    def buttons(*row):
        """(key, name, back) side by side, over the whole width."""

        def paint(y):
            w = (wide - 16 * u - 4 * u * (len(row) - 1)) / len(row)
            for i, (key, name, back) in enumerate(row):
                x = x0 + 8 * u + i * (w + 4 * u)
                action = ("links", key)
                s.button(
                    x,
                    y - 28 * u,
                    x + w,
                    y,
                    action,
                    o.HOVER if o._hover == action and not back else back or o.HOVER_LESS,
                )
                name = o._short(name, size, w - 8 * u)
                o._write(name, x + (w - o._width(name, size)) / 2, y - 18 * u, size, o.TEXT)

        lines.append((32 * u, paint))

    stale = sum(link.filepath in operator._stale_link_paths for link in links)
    gap()
    buttons(("link", "Link IFC", None if links else o.HOT))
    if links:
        latest = f"Reload Latest ({stale})" if stale else "Reload Latest"
        buttons(("latest", latest, o.HOT if stale else None), ("all", "Reload All", None))
        if any(not link.is_loaded for link in links):
            buttons(("load_all", "Load All", None))
    if picked:
        chosen_links = [links[i] for i in picked]
        one = chosen_links[0] if len(picked) == 1 else None
        loaded = all(link.is_loaded for link in chosen_links)
        lines.append((13 * u, lambda y: o._card(x0 + 10 * u, y - 6 * u, x1 - 10 * u, y - 5 * u, o.HOVER, 0)))
        text(called[picked[0]] if one else f"{len(picked)} links are chosen", o.TEXT, 19, 12 * u)
        if one and loaded:
            text(
                {
                    "FULL_COMPATIBLE": "Same coordinate system",
                    "NOT_COMPATIBLE": "Another coordinate system than this project",
                }.get(one.georeferenced, "Has no coordinate system")
                + (", moved" if one.has_transformation else "")
            )
        gap(5)
        if one and one.is_editing:
            buttons(("keep", "Keep This Place", o.HOT), ("back", "Put It Back", None))
        buttons(("reload", "Reload", None), *([("from", "Reload From...", None)] if one else []))
        if loaded:
            move = [("move", "Move", None)] if one and not one.is_editing else []
            buttons(*move, ("select", "Select", None), *([("find", "Find Object...", None)] if one else []))
        buttons(("unload", "Unload", None) if loaded else ("load", "Load", None), ("remove", "Remove...", None))
        if loaded:
            gap(4)
            for prop, name, _about, _op, _more_ in SWITCHES:
                lines.append(
                    (25 * u, lambda y, prop=prop, name=name: _switch(s, o, chosen_links, prop, name, x0, x1, y))
                )
    gap(3)
    lines.append((26 * u, lambda y: _quiet(s, o, "panels", "All settings", x0, x1, y)))
    room = top - low - sum(line[0] for line in lines)
    rows, handle = [], None
    if picked and one and loaded and (handle := tool.Project.get_link_empty_handle(one)):
        rows = storeys_of(picked[0])
    fit = min(len(rows), int((room - 24 * u) // (22 * u)))
    if fit < min(3, len(rows)):
        rows, fit = [], 0
    if rows:
        start, hidden = _fit("STOREYS", len(rows), fit), link_storeys.hidden(handle)
        at = len(lines) - 2
        words = "Storeys" if fit == len(rows) else f"Storeys   {start + 1}-{start + fit} of {len(rows)}"
        new = [(20 * u, lambda y: o._write(words, x0 + 12 * u, y - 15 * u, small, o.DIM))]
        for name in rows[start : start + fit]:
            new.append((22 * u, lambda y, name=name: _storey(s, o, name, name not in hidden, x0, x1, y)))
        lines[at:at] = new
    tall = sum(line[0] for line in lines)
    o._card(x0 - 3 * u, top - tall - 3 * u, x1 + 3 * u, top + 3 * u, (*o.CARD[:3], 0.97), 9 * u)
    s.buttons.append((x0 - 3 * u, top - tall - 3 * u, x1 + 3 * u, top + 3 * u, ("nothing",)))
    _window[s.region.as_pointer()].append((x0, top - tall, x1, top, "STOREYS"))
    y = top
    for high, paint in lines:
        paint(y)
        y -= high


def _switch(s, o, links: list, prop: str, name: str, x0: float, x1: float, y: float) -> None:
    u, on = s.u, all(getattr(link, prop) for link in links)
    s.button(x0 + 8 * u, y - 24 * u, x1 - 8 * u, y - u, ("links", "switch", prop))
    o._write(name, x0 + 14 * u, y - 16 * u, 11 * u, o.TEXT if on else o.DIM)
    left, middle = x1 - 42 * u, y - 12.5 * u
    o._card(left, middle - 7 * u, left + 26 * u, middle + 7 * u, o.HOT if on else o.OFF, 7 * u)
    knob = left + (14 if on else 2) * u
    o._card(knob, middle - 5 * u, knob + 10 * u, middle + 5 * u, o.LIGHT, 5 * u)


def _storey(s, o, name: str, on: bool, x0: float, x1: float, y: float) -> None:
    u = s.u
    s.button(x0 + 8 * u, y - 21 * u, x1 - 8 * u, y, ("links", "storey", name))
    o._icon(o.EYE if on else o.EYE + o.CROSSED, x0 + 13 * u, y - 3 * u, 15 * u, o.TEXT if on else o.DIM)
    o._write(o._short(name, 11 * u, x1 - x0 - 56 * u), x0 + 36 * u, y - 14 * u, 11 * u, o.TEXT if on else o.DIM)


def _quiet(s, o, key: str, name: str, x0: float, x1: float, y: float) -> None:
    u, action = s.u, ("links", key)
    s.button(x0 + 8 * u, y - 23 * u, x1 - 8 * u, y - u, action)
    o._write(name, x0 + 14 * u, y - 16 * u, 11 * u, o.TEXT if o._hover == action else o.DIM)


# --- what the buttons do ---------------------------------------------------------------------------------------


def about(action: tuple) -> str:
    if action[1] == "switch":
        return next(what for prop, _name, what, _op, _more in SWITCHES if prop == action[2])
    return ABOUT.get(action[1], "")


def press(context, what: str, rest: list, more: bool, operator) -> None:
    from . import modes

    links, picked, run = props().links, chosen(), bpy.ops.bim
    if what == "choose":
        choose(rest[0], more)
    elif what == "eye":
        # a chosen one takes the others that are chosen with it, as in the Outliner
        on = not is_shown(links[rest[0]])
        for i in picked if rest[0] in picked else [rest[0]]:
            show(i, on)
    elif what == "eyes":
        for i in range(len(links)):
            show(i, rest[0])
    elif what == "scroll":
        _scroll(rest[0], first[rest[0]] + rest[1])
    elif what == "link":
        run.link_ifc("INVOKE_DEFAULT", True)
    elif what == "latest":
        run.reload_latest_links("EXEC_DEFAULT", True)
    elif what == "all":
        run.reload_all_links("EXEC_DEFAULT", True)
    elif what == "load_all":
        run.load_all_links("EXEC_DEFAULT", True)
    elif what == "panels":
        modes.toggle_panels(context.window, MODE)
    elif not picked:
        return
    elif what == "from":
        run.reload_link_from("INVOKE_DEFAULT", True, link_index=picked[0])
    elif what == "move":
        run.enable_editing_link("EXEC_DEFAULT", True)
        run.select_link_handle("EXEC_DEFAULT", True, link_index=picked[0])
        operator.report({"INFO"}, "G moves it, R turns it. Then press Keep This Place")
    elif what == "keep":
        run.edit_link("EXEC_DEFAULT", True)
    elif what == "back":
        run.disable_editing_link("EXEC_DEFAULT", True)
    elif what == "select":
        if len(picked) > 1:
            run.select_selected_link_handles("EXEC_DEFAULT", True)
        else:
            run.select_link_handle("EXEC_DEFAULT", True, link_index=picked[0])
    elif what == "find":
        run.select_linked_model_element("INVOKE_DEFAULT")
    elif what == "remove":
        bpy.ops.ed.undo_push(message="Choose Link")  # so that Ctrl Z comes back to this choice
        run.fork_simple_remove_links("INVOKE_DEFAULT")
    elif what in ("reload", "unload", "load"):
        for i in picked:
            if what == "reload" or links[i].is_loaded == (what == "unload"):
                getattr(run, f"{what}_link")("EXEC_DEFAULT", True, link_index=i)
    elif what == "storey":
        run.toggle_link_storey_visibility("EXEC_DEFAULT", True, link_index=picked[0], storey_collection_name=rest[0])
    elif what == "switch":
        _prop, _name, _about, name, settings = next(entry for entry in SWITCHES if entry[0] == rest[0])
        on = not all(getattr(links[i], rest[0]) for i in picked)
        for i in picked:
            if getattr(links[i], rest[0]) != on:
                getattr(run, name)("EXEC_DEFAULT", True, link_index=i, **settings)


class RemoveLinks(bpy.types.Operator):
    bl_idname = "bim.fork_simple_remove_links"
    bl_label = "Remove Links"
    bl_description = "Take the chosen links out of the project"
    bl_options = {"UNDO", "INTERNAL"}

    def invoke(self, context, event):
        picked = chosen()
        what = names()[picked[0]] if len(picked) == 1 else f"{len(picked)} links"
        return context.window_manager.invoke_confirm(
            self,
            event,
            title="Remove from the Project",
            message=f"Remove {what}? The file itself is not touched",
            confirm_text="Remove",
        )

    def execute(self, context):
        for i in sorted(chosen(), reverse=True):  # the last one first: the others keep their places
            bpy.ops.bim.unlink_ifc(link_index=i)
        links = props().links
        for link in links:
            link.selected = False
        props().active_link_index = max(0, min(props().active_link_index, len(links) - 1))
        for area in context.screen.areas:
            area.tag_redraw()
        return {"FINISHED"}
