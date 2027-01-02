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

"""At the end of the row of types: the height, level or sill of what is drawn next. Click, type, Enter."""

from typing import NamedTuple

import bpy

import bonsai.tool as tool
from bonsai.bim.module.base_point import logic as base_point
from bonsai.bim.module.model import value_live
from bonsai.bim.module.model.grid import parse_spacings
from bonsai.bim.module.ramp.operator import next_rise as next_ramp
from bonsai.bim.module.town import logic as town
from bonsai.bim.module.turning_stair.operator import next_rise
from bonsai.bim.module.vaulted_roof import operator as vaults

from . import card, pieces

LEVELS = {"rl1": "own_rl1", "rl2": "own_rl2"}  # of doors and windows: whether it was typed
LONGEST = 120  # of a name, or a list of names


class Next(NamedTuple):
    label: str
    prop: str  # of the model properties
    least: float = -1000.0
    about: str = ""
    choices: tuple = ()  # (value, how it is shown): a click takes the next one instead of typing
    of: str = ""  # a group of the window manager instead, which counts in mm
    turns_off: str = ""  # what would give another value than the typed one
    distances: bool = False  # several of them, as 6000, 2x5400: kept as they are written
    words: bool = False  # a name, kept as it is written
    degrees: bool = False  # an angle: counted as the millimetres are, and shown with its fractions
    seen: object = None  # what the next one gets, asked from the group, where that is not always the value itself

    def holder(self):
        return getattr(bpy.context.window_manager, self.of) if self.of else tool.Model.get_model_props()

    def read(self) -> float:
        if self.seen:
            return self.seen(self.holder())
        return getattr(self.holder(), self.prop) * (1 if self.of else 1000)

    def write(self, metres: float) -> None:
        with value_live.by_bonsai():  # only for the next one: what is selected stays as it is
            holder, number = self.holder(), metres * (1000 if self.of else 1)
            if self.of == "fork_furniture" and self.prop == "width" and holder.kind in pieces.foliage.KINDS:
                holder.depth *= number / holder.width  # there is no depth in the row: a tree stays as round as it is
            setattr(holder, self.prop, round(number) if isinstance(getattr(holder, self.prop), int) else number)
            if not self.of and self.prop in LEVELS:
                setattr(holder, LEVELS[self.prop], True)
            if self.turns_off:
                setattr(holder, self.turns_off, False)


HEIGHT = Next("Height", "extrusion_depth", 0.001, "Height of the next one")
LINE = Next(
    "Drawn Along",
    "offset_type_vertical",
    about="Which line of the wall the points are on (O while drawing)",
    choices=(("EXTERIOR", "Outside"), ("CENTER", "Centre"), ("INTERIOR", "Inside")),
)
IN_A_ROW = Next("In a Row", "count", 0.001, "How many are placed beside each other", of="fork_furniture")
ABOVE_FLOOR = Next("Above Floor", "above_floor", 0.0, "From the floor to its underside", of="fork_furniture")
INSET = Next("Inset", "next_inset", -10, "From the face of the wall it faces to the frame of the next one")
SPACING = Next("Every", "spacing", 0.05, "From the middle of one to the middle of the next", of="fork_furniture")
UNDERSIDE = Next("Underside", "underside", 0.0, "From the floor to the underside of the next ones", of="fork_cabinets")
WORKTOP = Next(
    "",
    "worktop",
    about="Whether the next base cabinets get a worktop",
    choices=((True, "Worktop"), (False, "No Worktop")),
    of="fork_cabinets",
)
VALUES = {
    "BLOCK": (
        Next(
            "Turned",
            "angle",
            -1000.0,
            "How far the next one is turned, in degrees (R while it is put down)",
            of="fork_block",
            degrees=True,
        ),
        Next(
            "",
            "mirrored",
            about="Whether the next one is the mirror image (M while it is put down)",
            choices=((False, "Not Mirrored"), (True, "Mirrored")),
            of="fork_block",
        ),
    ),
    "GRID": (
        Next(
            "Between 01, 02 …",
            "along",
            about="Distances between the numbered axes, such as 6000, 2x5400, 6000",
            of="fork_grid",
            distances=True,
        ),
        Next("From", "along_first", about="Name of the first of these axes: 01, or B1", of="fork_grid", words=True),
        Next(
            "Between A, B …",
            "across",
            about="Distances between the lettered axes, such as 6000, 2x5400, 6000",
            of="fork_grid",
            distances=True,
        ),
        Next("From", "across_first", about="Name of the first of these axes: A, or A1", of="fork_grid", words=True),
    ),
    "WALL": (HEIGHT, Next("Base", "rl1", about="How high above the storey the next one starts"), LINE),
    "FLOOR": (Next("Level", "rl_slab", about="Height of the next floor's top above the storey"),),
    "ROOF": (Next("Level", "rl_slab", about="Height of the next one's top above the storey"),),
    "DOOR": (Next("Level", "rl1", about="Height of the next door's threshold above the storey"), INSET),
    "WINDOW": (Next("Sill", "rl2", about="Height of the next window's sill above the storey"), INSET),
    "FURNITURE": tuple(
        Next(name, prop, least, f"{name} of the next piece", of="fork_furniture")
        for name, prop, least in (("Width", "width", 0.02), ("Depth", "depth", 0.01), ("Height", "height", 0.005))
    )
    + (IN_A_ROW,),
    "CABINETS": (
        Next("Width", "module", 0.1, "Width of each of the next cabinets, as often as it fits", of="fork_cabinets"),
        Next("Depth", "depth", 0.1, "Depth of the next cabinets", of="fork_cabinets"),
        Next("Height", "height", 0.1, "Height of the next cabinets, without the worktop", of="fork_cabinets"),
    ),
    "PLANTS": (
        Next("Width", "width", 0.1, "Width of the next one", of="fork_furniture"),
        Next("Height", "height", 0.1, "Height of the next one", of="fork_furniture"),
        IN_A_ROW,
    ),
    "GROUND": (Next("Height", "height", about="Above the project's zero level", of="fork_terrain"),),
    "STAIR": (
        Next("Steps", "risers", 0.003, "Steps up, counting the last one onto the floor above", of="fork_turning_stair"),
        Next("Width", "width", 0.4, "Width of the next stair", of="fork_turning_stair"),
        Next(
            "Rise",
            "rise",
            0.3,
            "From floor to floor",
            of="fork_turning_stair",
            turns_off="to_next_storey",
            seen=next_rise,
        ),
        Next("Base", "base", about="How high above the storey the next stair starts", of="fork_turning_stair"),
        Next(
            "",
            "shape",
            about="The next stair is straight, turns once, or turns back",
            choices=(("U", "U Shape"), ("L", "L Shape"), ("STRAIGHT", "Straight")),
            of="fork_turning_stair",
        ),
        Next(
            "",
            "kind",
            about="Steel plates that turn on the treads, or concrete flights with a landing. More under Edit Stair",
            choices=(("STEEL", "Steel"), ("CONCRETE", "Concrete")),
            of="fork_turning_stair",
        ),
    ),
    "INCLINE": (
        Next("Width", "width", 0.3, "Width of the next ramp", of="fork_ramp"),
        Next("Rise", "rise", 0.05, "From floor to floor", of="fork_ramp", turns_off="to_next_storey", seen=next_ramp),
        Next("Base", "base", about="How high above the storey the next ramp starts", of="fork_ramp"),
        Next(
            "",
            "shape",
            about="The next ramp is one slope, or goes up to a landing and back",
            choices=(("U", "U Shape"), ("STRAIGHT", "Straight")),
            of="fork_ramp",
        ),
    ),
    "RAILING": (
        Next("Base", "base", about="How high above the storey the next one stands", of="fork_railing"),
        Next(
            "From Edge", "from_edge", about="From the edge of the floor to its middle, along edges", of="fork_railing"
        ),
    ),
    "GLASS": (
        Next("Height", "height", 0.2, "Height of the next curtain wall", of="fork_curtain_wall"),
        Next(
            "Widest Pane",
            "column_max",
            0.1,
            "The panes are equally wide, and no wider than this",
            of="fork_curtain_wall",
        ),
    ),
    "BASE_POINT": (
        Next(
            "Discipline",
            "discipline",
            about="Whose model this is. Each has its own eighth of the pie",
            choices=tuple((k, f"{k} {about}") for k, (about, _eighth, _colour) in base_point.DISCIPLINES.items()),
            of="fork_base_point",
        ),
    ),
    "POOL": (
        Next("Depth", "depth", 0.05, "From the floor to the bottom of the next pool", of="fork_pool"),
        Next("Water", "water", 0.0, "How far below the floor the water lies", of="fork_pool"),
        Next("Level", "rl_slab", about="Height of the floor round the next pool, above the storey"),
    ),
    "COLUMN": (HEIGHT, Next("Base", "rl_column", about="How high above the storey the next one starts")),
    "PILE": (HEIGHT, Next("Base", "rl_column", about="How high above the storey the next one starts")),
    "BEAM": (Next("Length", "extrusion_depth", 0.001, "Length of the next one"),),
    "MEMBER": (Next("Length", "extrusion_depth", 0.001, "Length of the next one"),),
}


OPENING = (  # the door tool without a door
    Next("Width", "width", 0.05, "Width of the next opening", of="fork_wall_opening"),
    Next("Height", "height", 0.05, "Height of the next opening", of="fork_wall_opening"),
    Next("Level", "level", about="Height of the next opening's foot above the storey", of="fork_wall_opening"),
)


def _town(prop: str, label: str, least: float, about: str) -> Next:
    return Next(label, prop, least, about, of="fork_town")


TOWN = {  # what is drawn: its values
    "BLOCKS": (
        _town("block", "Block", 20, "Side of a block, from street to street"),
        _town("street", "Street", 0, "Between two blocks"),
        _town("height", "Height", 2, "Of the buildings"),
        Next(
            "",
            "pattern",
            about="Where the buildings of a block stand",
            choices=tuple((k, v[0]) for k, v in town.PATTERNS.items()),
            of="fork_town",
        ),
        Next(
            "",
            "edge",
            about="Along the outline: only whole blocks, or blocks that are cut by it",
            choices=(("WHOLE", "Whole Blocks"), ("CUT", "Cut Blocks")),
            of="fork_town",
        ),
    ),
    "BUILDING": (_town("height", "Height", 2, "Of the next building"),),
    "ROAD": (_town("width", "Width", 2, "28 m or more: rows of trees"),),
    "RAILWAY": (_town("track", "Width", 2, "Of the ground the railway takes"),),
    "OLD": (
        _town("quarter", "Quarter", 15, "About how large a quarter is"),
        _town("lane", "Lane", 1, "Between the quarters"),
    ),
}


PICTURE = {
    "SCALE": (
        Next("Real Length", "length", 0.001, "Between the two points you click on the picture", of="fork_picture"),
        Next(
            "",
            "level",
            about="Whether the picture is turned, so that the line between the points becomes level",
            choices=(("KEEP", "Do Not Turn"), ("LEVEL", "Make It Level")),
            of="fork_picture",
        ),
    ),
    "PICTURE": (
        Next(
            "Show",
            "depth",
            about="Whether the picture lies behind the model or on top of it",
            choices=(("BACK", "Behind"), ("FRONT", "On Top")),
            of="fork_picture",
        ),
    ),
}


def _vault(prop: str, label: str, least: float, about: str, choices: tuple = ()) -> Next:
    return Next(label, prop, least, about, choices, "fork_vaulted_roof")


_LINE = (
    _vault("start", "Start", -100, "Height of the line where it starts, above the storey"),
    _vault("middle", "Middle", -100, "Height of the line half way"),
    _vault("end", "End", -100, "Height of the line where it ends"),
    _vault("rise", "Vault Rise", -50, "How far the vault to the next line goes up over it. Below 0: it hangs down"),
    _vault("curve", "", 0, "Through the points that are clicked", tuple(vaults.CURVES.items())),
)
VAULTS = {
    "LINE": _LINE,
    "NEW": _LINE,
    "ARCH": (
        _vault("arch_base", "Base", -100, "Height of its feet above the storey"),
        _vault("arch_rise", "Rise", 0.2, "From the feet to the top"),
        _vault("arch_depth", "Depth", 0.2, "Between its two pipes"),
    ),
    "TREE": (
        _vault("fork", "Branches From", 0.3, "Height where the branches start"),
        _vault("spread", "Spread", 0.3, "Between the ends of the branches, across"),
        _vault("trunk", "Trunk", 0.1, "Its width"),
    ),
}


def _roof(prop: str, label: str, least: float, about: str, **more) -> Next:
    return Next(label, prop, least, about, of="fork_roof_parts", **more)


_BARS = (
    _roof("bars", "Bars", 0.001, "How many, above each other"),
    _roof("first", "First", 0.01, "From the roof to the middle of the first bar"),
    _roof("spacing", "Between", 0.01, "From bar to bar"),
)
ROOF_PARTS = {
    "SLOPE": (
        _roof("slope", "Slope", 0, "Of the next one, in degrees. 0 for a flat roof", degrees=True),
        _roof("level", "Eave", -1000, "Top of the roof at its first side, from zero of the project"),
    ),
    "WINDOW": (
        _roof("window_width", "Width", 0.2, "Of the frame and the hole, along the eave"),
        _roof("window_height", "Height", 0.2, "Of the frame and the hole, up the slope"),
    ),
    "HATCH": (
        _roof("hatch_width", "Width", 0.2, "Free width"),
        _roof("hatch_height", "Length", 0.2, "Free length, up the slope"),
    ),
    "GUTTER": (
        _roof("width", "Width", 0.03, "Of the next gutter"),
        _roof("form", "", 0, "The next gutter is half round or square", choices=(("ROUND", "Half Round"), ("SQUARE", "Square"))),
    ),
    "PIPE": (
        _roof("diameter", "Diameter", 0.02, "Of the next pipe"),
        _roof("pipe_bottom", "Foot", -1000, "Of the next pipe, above the storey"),
    ),
    "GUARD": _BARS,
    "RAIL": _BARS,
    "WALKWAY": (
        _roof("walk_width", "Width", 0.1, "Of the next walkway"),
        _roof("walk_above", "Above Roof", 0, "To its underside, in the middle"),
    ),
    "LADDER": (
        _roof("ladder_form", "", 0, "The next ladder is upright or lies on the roof", choices=(("UPRIGHT", "Upright"), ("ROOF", "On the Roof"))),
        _roof("ladder_width", "Width", 0.2, "Of the next ladder"),
        _roof("ladder_height", "Height", 0.3, "Of an upright one"),
    ),
    "VENT": (
        _roof("vent_form", "", 0, "What the next one looks like", choices=(("PIPE", "Pipe"), ("OVAL", "Oval Hood"), ("BOX", "Square Hood"))),
        _roof("vent_width", "Width", 0.03, "Of a hood, or the pipe's diameter"),
        _roof("vent_height", "Height", 0.05, "Above the roof"),
    ),
    "ANCHOR": (_roof("anchor_height", "Height", 0.1, "Of the next one"),),
    "BEAM": (
        _roof("beam_width", "Width", 0.01, "Of the next beam"),
        _roof("beam_height", "Height", 0.01, "Square to the beam"),
        _roof("beam_below", "Below Roof", 0.0, "From the top of the roof straight down to the top of the beam"),
    ),
    "RAFTERS": (
        Next("Size", "size", 0, "Width x height of the next ones", of="fork_rafters", words=True),
        Next("Spacing", "spacing", 0.02, "From middle to middle", of="fork_rafters"),
        Next("", "place", 0, "Where the first one lies", of="fork_rafters", choices=(("EVEN", "Evenly"), ("EAVES", "From the Edge"), ("MIDDLE", "From the Middle"), ("POINT", "From a Point"))),
    ),
}  # fmt: skip


def of_thing(thing: str) -> tuple:
    """The values of the next one. Those of a town depend on what is drawn of it."""
    if thing == "DOOR":
        from . import build

        if build.bare:
            return OPENING
    if thing == "BLOCK" and not pieces.of(thing):
        return ()
    if thing == "UNDERLAY":
        return PICTURE.get(pieces.chosen(thing), ()) if pieces.picture.pictures() else ()
    if thing == "CABINETS":
        run = bpy.context.window_manager.fork_cabinets.run
        return (*VALUES[thing], *{"BASE": (WORKTOP,), "WALL": (UNDERSIDE,)}.get(run, ()))
    if thing == "ROOF_PARTS":
        return ROOF_PARTS.get(pieces.chosen(thing), ())
    if thing == "VAULTS":
        return VAULTS.get(pieces.chosen(thing), ())
    if thing in ("FURNITURE", "PLANTS"):
        piece = bpy.context.window_manager.fork_furniture
        hanging = (ABOVE_FLOOR,) if thing == "FURNITURE" and piece.kind in pieces.logic.ABOVE_FLOOR else ()
        return (*VALUES[thing], *hanging, *((SPACING,) if piece.count > 1 else ()))
    return TOWN.get(pieces.chosen(thing), ()) if thing == "TOWN" else VALUES.get(thing, ())


_kept: dict = {}  # (thing, prop): its value when the tool was put down
_kept_for = None  # the file they are for
typing: str = ""  # the prop that is open for typing
text: str = ""
wrong: bool = False


def forget() -> None:
    global typing, text, wrong
    typing, text, wrong = "", "", False


def keep(thing: str) -> None:
    """Remember what the tool that is put down stood on."""
    global _kept_for
    if _kept_for is not tool.Ifc.get():
        _kept.clear()
        _kept_for = tool.Ifc.get()
    if not _kept_for or not thing:
        return
    props = tool.Model.get_model_props()
    for value in of_thing(thing):
        if not value.of:
            _kept[thing, value.prop] = getattr(props, value.prop)
            if value.prop in LEVELS:
                _kept[thing, LEVELS[value.prop]] = getattr(props, LEVELS[value.prop])
    if not props.own_inset:  # nothing typed: the next type says it again
        _kept.pop((thing, "next_inset"), None)


def change_tool(before: str, now: str) -> None:
    """Bonsai has one level for walls and doors, and one height for walls, columns and beams. Here every tool has its
    own: a door must not end up below the floor because the wall before it did."""
    if before == now:
        return
    keep(before)
    props = tool.Model.get_model_props()
    props.own_inset = False  # of its own for doors and for windows
    for value in of_thing(now):
        if value.of:
            continue
        kept = _kept.get((now, value.prop))
        if kept is None and value.prop in ("rl1", "rl_slab", "rl_column"):
            kept = 0.0  # on the floor. The sill of windows and heights stay what they were
        if kept is not None and getattr(props, value.prop) != kept:
            with value_live.by_bonsai():
                setattr(props, value.prop, kept)
        if value.prop in LEVELS:
            setattr(props, LEVELS[value.prop], _kept.get((now, LEVELS[value.prop]), False))


def shown(value: Next) -> str:
    if value.choices:
        return dict(value.choices).get(getattr(value.holder(), value.prop), "")
    if typing == value.prop:
        return f"{text}|"
    if value.degrees:
        return f"{round(value.read(), 3):g}°"
    if value.distances or value.words:
        return getattr(value.holder(), value.prop)
    return f"{value.read():.0f}"


class TypeNext(bpy.types.Operator):
    bl_idname = "bim.fork_simple_next"
    bl_label = "Of the Next One"
    bl_options = {"INTERNAL"}

    thing: bpy.props.StringProperty()
    prop: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.area is not None and context.area.type == "VIEW_3D"

    def invoke(self, context, event):
        global typing, text, wrong
        value = next((v for v in of_thing(self.thing) if v.prop == self.prop), None)
        if value is None:
            return {"CANCELLED"}
        if value.choices:
            keys = [key for key, _name in value.choices]
            now = getattr(value.holder(), value.prop)
            setattr(value.holder(), value.prop, keys[(keys.index(now) + 1) % len(keys) if now in keys else 0])
            context.area.tag_redraw()
            return {"FINISHED"}
        self.area = context.area
        typing, text, wrong = self.prop, "", False
        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        forget()

    def end(self):
        forget()
        self.area.tag_redraw()
        return {"FINISHED"}

    def apply(self) -> bool:
        global wrong
        if text:
            value = next(v for v in of_thing(self.thing) if v.prop == typing)
            if value.words:
                setattr(value.holder(), value.prop, " ".join(text.split()))
                return True
            if value.distances:
                wrong = not parse_spacings(text)
                if not wrong:
                    setattr(value.holder(), value.prop, " ".join(text.split()))
                return not wrong
            typed = card.metres(text, value.least)
            if typed is None:
                wrong = True
                return False
            value.write(typed)
        return True

    def typed(self, context, event) -> str:
        value = next(v for v in of_thing(self.thing) if v.prop == typing)
        pasted = event.type == "V" and (event.ctrl or event.oskey)
        if value.words:
            new = context.window_manager.clipboard[:LONGEST] if pasted else event.unicode
            return new if new.isprintable() and "/" not in new and len(text) + len(new) <= LONGEST else ""
        if not value.distances:
            return card.typed(context, event)
        new = " ".join(context.window_manager.clipboard.split())[:200] if pasted else event.ascii.lower()
        return new if all(c in "0123456789.,;x m" for c in new) else ""

    def modal(self, context, event):
        global typing, text, wrong
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TIMER", "MOUSEMOVE"}:
            return {"PASS_THROUGH"}
        if event.value != "PRESS":
            return {"RUNNING_MODAL"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            return self.end()
        if event.type in {"RET", "NUMPAD_ENTER", "LEFTMOUSE"}:
            return self.end() if self.apply() else {"RUNNING_MODAL"}
        if event.type == "TAB":
            if self.apply():
                props = [v.prop for v in of_thing(self.thing) if not v.choices]
                typing, text = props[(props.index(typing) + 1) % len(props)], ""
        elif event.type == "BACK_SPACE":
            text, wrong = text[:-1], False
        elif new := self.typed(context, event):
            text, wrong = text + new, False
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}
