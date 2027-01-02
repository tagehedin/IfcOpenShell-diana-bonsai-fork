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

"""Do Anything: type a few letters of what you want to do. It finds the tools, types, storeys, drawings and sheets, and what
can be done with the object that is selected, whatever mode is open; Enter does the one that is marked.

To add something to it, add a line to PROJECT, or to the bar, the row or the card where it belongs."""

import time
from collections.abc import Callable
from typing import NamedTuple

import bpy

import bonsai.tool as tool

from . import build, build_here, card, explore_menu, menus, modes, pieces, storeys

ROWS = 9
PATIENCE = 20.0  # seconds, for a mode that has to be opened first


class Entry(NamedTuple):
    name: str
    note: str  # where it is, so that it can be found without searching the next time
    do: Callable  # (context, operator)
    mode: str = ""  # that has to be open
    key: str = ""  # its hotkey
    also: str = ""  # other words that find it


# what an architect may call it instead; never shown
ALSO = {
    "Explore": "look titta utforska", "Wall": "vägg", "Floor": "slab golv bjälklag platta", "Ceiling": "undertak innertak",
    "Door": "dörr", "Window": "fönster", "Furniture": "möbler inredning", "Stair": "trappa", "Curtain Wall": "glass glasparti",
    "Pool": "bassäng damm vatten", "Plants": "växter träd", "Ground": "mark terräng", "Grid": "stomlinjer rutnät modul", "Column": "pelare", "Beam": "balk", "Railing": "räcke ledstång handledare balustrade guard glasräcke", "Sanitary": "wc toilet basin handfat porslin", "Roof": "tak yttertak",
    "Appliance": "vitvaror", "Light": "belysning lampa armatur", "Covering": "beklädnad", "Ramp Flight": "ramplopp", "Ramp": "ramp",
    "Footing": "grund sula", "Pile": "påle", "Pipe": "rör", "Duct": "kanal", "Cable Carrier": "kabelstege",
    "Length": "measure mät längd", "Area": "measure mät yta", "Clear All": "measurements mått rensa",
    "Hide": "göm dölj", "Unhide All": "show visa", "Add Clipping Plane": "cut section snitt klipp", "Copy": "kopiera",
    "Dimension": "måttsätt mått", "Dimension Chain": "måttkedja mått", "Dimension All Rooms": "måttsätt mått rum automatiskt", "Text": "skriv", "New View": "drawing ritning vy",
    "Title Block": "namnruta stämpel", "Revision Cloud": "moln molning ändring revidering", "Cloud Around": "moln molning ändring", "New PM": "ändrings-pm ändring revidering change memo", "Drawing List": "ritningsförteckning handlingsförteckning", "Changes": "ändringar revideringar pm", "Publish": "pdf print skriv ut", "Save": "spara", "Link IFC": "länka",
    "Picture from Here": "image render perspective bild foto perspektiv", "Exploded View": "axonometry sprängskiss",
    "Daylight": "dagsljus ljus fönster df", "Energy": "energi u-värde u-value primärenergi klimatskal", "Fire": "brand utrymning brandcell",
    "Frame": "stomme trä betong dimensionering timber", "Work Out": "kostnad kalkyl pris cost", "Price List": "prislista",
    "Arrange": "layout lägg ut ordna plansch", "Add Picture": "image bild foto",
}  # fmt: skip


def _call(name: str, **settings) -> Callable:
    return lambda context, operator: getattr(bpy.ops.bim, name)("INVOKE_DEFAULT", True, **settings)


PROJECT = (
    Entry("Save", "Project", _call("save_project"), "", "Ctrl S"),
    Entry("Link IFC", "Project", _call("link_ifc")),
    Entry(
        "Column on Every Crossing",
        "Column, with a grid",
        _call("fork_grid_columns"),
        "MODEL",
        "",
        "pelare stomlinjer grid",
    ),
    Entry("People in an Area", "Plants & people", _call("fork_people"), "MODEL", "", "crowd folk människor personer"),
    Entry("Project Name", "Project", _call("fork_simple_project_name"), "", "", "projektnamn byt namn rename"),
    Entry(
        "Parallax",
        "View, on and off",
        _call("fork_parallax"),
        "",
        "",
        "webcam camera head face kamera ansikte huvud djup",
    ),
    Entry("Light View", "View", _call("fork_light_view"), "", "", "dark white background grid ljus mörk vit bakgrund"),
    Entry("Parallax Settings", "View", _call("fork_parallax_settings"), "", "", "strength styrka kamera"),
    Entry(
        "Copy to Other Storeys",
        "Selected things, or the whole storey",
        _call("fork_copy_to_storeys"),
        "MODEL",
        "",
        "duplicate paste aligned level floor kopiera våning plan klistra in",
    ),
    Entry(
        "Apartment as Block",
        "The apartment of the selected room",
        _call("fork_apartment_as_block"),
        "",
        "",
        "lägenhet block flat group länka",
    ),
    Entry(
        "Link Alike",
        "What is the same as the selected block",
        _call("fork_link_alike"),
        "MODEL",
        "",
        "same equal flats copies lika länka lägenheter block",
    ),
    Entry(
        "Make Others Like This",
        "The open view's scale, look, notes and tags",
        _call("fork_views_like_this"),
        "DRAWINGS",
        "",
        "view template vymall copy settings same look all plans kopiera inställningar mått taggar lika",
    ),
    Entry("New Storey", "Project", _call("fork_simple_add_storey"), "MODEL", "", "level floor våning plan"),
)
# the keys of the bars that open a row; what is in the row is offered instead
WITH_ROWS = {
    "DRAWINGS": ("PLANS", "SECTIONS", "ELEVATIONS", "OTHERS", "ANNOTATE", "UPDATE", "NEW"),
    "SHEETS": ("SHEETS", "WRITE", "NEW", "CHANGES"),
    "LINKS": (),
    "CLASHES": ("SETS", "ISSUES"),
    "ANALYSIS": (),
    "COSTS": (),
}

text = ""
marked = 0  # which of the found ones Enter does
found: list[Entry] = []
_all: list[Entry] = []
_used: list[tuple[str, str]] = []  # (name, note), the last one first
_waiting: Entry | None = None
_until = 0.0
_open_in = 0  # the region it is open in


def is_open(region) -> bool:
    return _open_in != 0 and region is not None and region.as_pointer() == _open_in


def forget() -> None:
    global text, marked, found, _all, _open_in
    text, marked, found, _all, _open_in = "", 0, [], [], 0


# --- what there is ---------------------------------------------------------------------------------------------


def _card(context) -> list[Entry]:
    if (now := card.shown(context)) is None:
        return []

    def do(key: str) -> Callable:
        return lambda context, operator: card.do(context, key)

    return [
        Entry(item.label, f"The selected {now.title}" if len(now.objects) == 1 else now.title, do(key))
        for key, item, _value in now.items
        if item.about != card.NOT_BUILT and (item.do or item.kind == card.NUMBER)
    ]


def _take(thing: str, type_id: int = 0) -> Callable:
    def do(context, operator):
        bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing=thing, type_id=type_id, again=False)

    return do


def _tools() -> list[Entry]:
    entries = []
    for number, page in enumerate(build.pages()):
        for i, thing in enumerate(page):
            entries.append(Entry(build.ALL[thing][0], "Tool", _take(thing), "MODEL", str(i + 1) if number == 0 else ""))
    for group, (name, _colour, tools) in enumerate(explore_menu.MENU):
        for i, (label, _do) in enumerate(tools):

            def do(context, operator, group=group, i=i):
                bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing="EXPLORE")
                explore_menu.show(group)
                explore_menu.start(group, i, operator)

            entries.append(Entry(label, f"Explore, {name}", do, "MODEL"))
    return entries


def _types() -> list[Entry]:
    return [
        Entry(name, f"Draw {build.ALL[thing][0]}", _take(thing, i), "MODEL")
        for thing in build.ALL
        for i, name in build.all_types(thing)
        if thing != "COVERING" or not build.is_ceiling(tool.Ifc.get().by_id(i))
    ]


def _pieces() -> list[Entry]:
    def place(thing: str, kind: str) -> Callable:
        def take(context, operator):  # into the hand: its size can be looked at first, and Space places it
            bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing=thing, again=False)
            pieces.choose(thing, kind)

        return take

    return [
        Entry(name, build.ALL[thing][0], place(thing, kind), "MODEL", "", pieces.swedish(kind))
        for thing in ("FURNITURE", "CABINETS", "PLANTS", "GROUND", "TOWN", "VAULTS", "ROOF_PARTS")
        for kind, name in pieces.of(thing)
    ]


def _places() -> list[Entry]:
    def go(storey: int) -> Callable:
        return lambda context, operator: bpy.ops.bim.fork_simple_storey(
            "EXEC_DEFAULT", True, storey=storey, show="HERE"
        )

    entries = [Entry(row[1], "Go to storey", go(row[0]), "MODEL", "", "våning level") for row in storeys.rows()]
    names = {
        "SPACES": "rum utrymmen",
        "DRAWINGS": "ritningar",
        "SHEETS": "blad ritningsblad",
        "LINKS": "länkar länkade modeller",
        "CLASHES": "kollisioner bcf",
        "ANALYSIS": "analys dagsljus energi brand stomme",
        "COSTS": "kostnad kalkyl pris",
        "MODEL": "modell 3d",
    }
    entries += [Entry(name, "Mode", lambda c, o: None, mode, "", names[mode]) for mode, name in modes.MODES.items()]
    return entries


def _bars(context) -> list[Entry]:
    entries = []
    for mode, with_rows in WITH_ROWS.items():
        bar = menus.module(mode)

        def press(key: str, bar=bar) -> Callable:
            return lambda context, operator: bar.press(context, key, operator)

        for key, name, _icon in bar.BAR:
            if key.startswith(menus.SOON) or key in ("PANELS", "link"):  # link stands among the others
                continue
            where = f"{modes.MODES[mode]}, {name}"
            if key not in with_rows:
                entries.append(Entry(name, modes.MODES[mode], press(key), mode))
                continue
            for tile in bar.tiles(context, key):

                def do(context, operator, tile=tile, key=key, bar=bar):
                    if key == "ANNOTATE" and not bar.ready(context, key):
                        operator.report({"INFO"}, "Open the drawing to write on first")
                    elif not bar.ready(context, key):
                        operator.report({"INFO"}, "Open a sheet first")
                    else:
                        menus.run(context, tile, operator)

                entries.append(Entry(tile.name, where, do, mode))
    return entries


def _line(context) -> list[Entry]:
    """What can be done with what is open now: the drawing, the sheet, the picture's frame."""
    if (now := modes.mode_of(context.workspace)) not in WITH_ROWS:
        return []
    where = f"{modes.MODES[now]}, the line above the bar"
    return [
        Entry(tile.name, where, lambda context, operator, tile=tile: menus.run(context, tile, operator), now)
        for tile in menus.strip_of(context, now)
    ]


def everything(context) -> list[Entry]:
    entries = [
        *_card(context),
        *_line(context),
        *_tools(),
        *_places(),
        *PROJECT,
        *_types(),
        *_pieces(),
        *_bars(context),
    ]
    return [e._replace(also=f"{e.also} {ALSO.get(e.name, '')}") for e in entries]


# --- finding ---------------------------------------------------------------------------------------------------


def _worth(entry: Entry, words: list[str]) -> int | None:
    """Lower is better; None: not found. Every word has to be somewhere."""
    name, worth = entry.name.lower(), 0
    begins, also = name.replace("-", " ").split(), entry.also.lower().split()
    for i, word in enumerate(words):
        if i == 0 and name.startswith(word):
            worth += 0 if name == word else 1
        elif any(b.startswith(word) for b in begins):
            worth += 2
        elif any(a.startswith(word) for a in also):
            worth += 3
        elif word in name:
            worth += 4
        elif word in entry.note.lower():
            worth += 6
        else:
            return None
    return worth


def look() -> None:
    global found, marked
    marked, words = 0, text.lower().split()
    recent = {what: i for i, what in enumerate(_used)}
    if not words:
        known = sorted((e for e in _all if (e.name, e.note) in recent), key=lambda e: recent[(e.name, e.note)])
        found = (known + [e for e in _all if e not in known])[:ROWS]
        return
    worth = [(_worth(e, words), recent.get((e.name, e.note), len(recent)), i) for i, e in enumerate(_all)]
    found = [_all[i] for w, _r, i in sorted(w for w in worth if w[0] is not None)][: ROWS - 1]
    found.append(Entry("All of Blender's Commands", "Search there instead", _blender))


def _blender(context, operator) -> None:
    bpy.ops.wm.search_menu("INVOKE_DEFAULT")


# --- doing -----------------------------------------------------------------------------------------------------


def _start(context, entry: Entry, operator) -> None:
    global _waiting, _until
    what = (entry.name, entry.note)
    if what in _used:
        _used.remove(what)
    _used.insert(0, what)
    del _used[ROWS:]
    here = entry.mode == "MODEL" and build_here.now(context) and entry.note != "Go to storey"
    if not entry.mode or here or modes.mode_of(context.workspace) == entry.mode:
        menus.run(context, menus.Tile(entry.name, entry.do), operator)
        return
    bpy.ops.bim.fork_simple_mode(mode=entry.mode)
    _waiting, _until = entry, time.monotonic() + PATIENCE
    if not bpy.app.timers.is_registered(_when_there):
        bpy.app.timers.register(_when_there, first_interval=0.1)


def _when_there() -> float | None:
    """The mode may have to be made first, and is not open until Blender has drawn it."""
    global _waiting
    if _waiting is None or time.monotonic() > _until:
        _waiting = None
        return None
    window = next((w for w in bpy.context.window_manager.windows if modes.mode_of(w.workspace) == _waiting.mode), None)
    if window is None or modes._making is not None:
        return 0.1
    area = modes._biggest(window.screen)
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    if area.type == "VIEW_3D" and region is not None:
        with bpy.context.temp_override(window=window, screen=window.screen, area=area, region=region):
            bpy.ops.bim.fork_simple_arrived("INVOKE_DEFAULT")
    _waiting = None
    return None


def stop() -> None:
    global _waiting
    _waiting = None
    if bpy.app.timers.is_registered(_when_there):
        bpy.app.timers.unregister(_when_there)
    forget()


class Arrived(bpy.types.Operator):
    bl_idname = "bim.fork_simple_arrived"
    bl_label = "Do Anything"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        if _waiting is not None:
            menus.run(context, menus.Tile(_waiting.name, _waiting.do), self)
            context.area.tag_redraw()
        return {"FINISHED"}


class DoAnything(bpy.types.Operator):
    bl_idname = "bim.fork_simple_find"
    bl_label = "Do Anything"
    bl_description = "Type what you want to do: a tool, a type, a storey, a drawing, or something with what is selected"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        from . import overlay

        if not modes.mode_of(context.workspace) or context.mode != "OBJECT" or tool.Ifc.get() is None:
            return False
        in_view = context.area is not None and context.area.type == "VIEW_3D" and context.region is not None
        return in_view and _open_in == 0 and not overlay.is_drawing(context)

    def invoke(self, context, event):
        global _all, _open_in, text
        self.area, self.region, self.file = context.area, context.region, tool.Ifc.get()
        if self.region.type != "WINDOW":
            self.region = next(r for r in self.area.regions if r.type == "WINDOW")
        self.enter = False
        text, _all = "", everything(context)
        _open_in = self.region.as_pointer()
        look()
        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        forget()

    def end(self) -> None:
        forget()
        self.area.tag_redraw()

    def under(self, event) -> int | None:
        """The line under the mouse; -1 elsewhere on the box, None beside it."""
        from . import overlay

        x, y = event.mouse_x - self.region.x, event.mouse_y - self.region.y
        at = None
        for x0, y0, x1, y1, action in overlay._buttons.get(self.region.as_pointer(), ()):
            if action[0] == "found" and x0 <= x <= x1 and y0 <= y <= y1:
                at = action[1]
        return at

    def modal(self, context, event):
        global text, marked
        if tool.Ifc.get() is not self.file or not is_open(self.region):
            self.end()
            return {"CANCELLED"}
        if event.type == "MOUSEMOVE":
            at = self.under(event)
            if at is not None and 0 <= at < len(found) and at != marked:
                marked = at
                self.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if event.type in {"MIDDLEMOUSE", "TIMER"}:
            return {"PASS_THROUGH"}
        chosen = None
        if event.type == "LEFTMOUSE":
            at = self.under(event)
            if event.value == "PRESS" and at is None:  # beside the box: never mind
                self.end()
                return {"CANCELLED"}
            if event.value == "RELEASE" and at is not None and at >= 0:  # a tool would take the release for a point
                chosen = at
        elif event.type in {"RET", "NUMPAD_ENTER"}:  # when it is let go: the drawing tools end what they draw on that
            self.enter |= event.value == "PRESS"
            if event.value != "RELEASE" or not self.enter:
                return {"RUNNING_MODAL"}
            chosen = marked
        elif event.value not in {"PRESS", "DOUBLE_CLICK"}:
            return {"RUNNING_MODAL"}
        elif event.type in {"ESC", "RIGHTMOUSE"}:
            self.end()
            return {"CANCELLED"}
        elif event.type in {"DOWN_ARROW", "WHEELDOWNMOUSE", "TAB"}:
            marked = (marked + 1) % max(1, len(found))
        elif event.type in {"UP_ARROW", "WHEELUPMOUSE"}:
            marked = (marked - 1) % max(1, len(found))
        elif event.type == "BACK_SPACE":
            text = "" if event.ctrl else text[:-1]
            look()
        elif event.type == "V" and (event.ctrl or event.oskey):
            text += " ".join(context.window_manager.clipboard.split())[:60]
            look()
        elif event.unicode and event.unicode.isprintable() and not event.ctrl and not event.oskey:
            text += event.unicode
            look()
        self.area.tag_redraw()
        if chosen is None or chosen >= len(found):
            return {"RUNNING_MODAL"}
        entry = found[chosen]
        self.end()
        with context.temp_override(area=self.area, region=self.region):
            _start(context, entry, self)
        return {"FINISHED"}
