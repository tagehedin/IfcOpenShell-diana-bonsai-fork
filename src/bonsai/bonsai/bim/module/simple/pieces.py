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

"""Things without types in the project: furniture, plants and the ground. Their pieces stand in the row above the bar
as types do for walls. A click draws with it; Ctrl and the wheel, or All Pieces, choose another (fork)."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.block import draw_tool as blocks
from bonsai.bim.module.cabinets import logic as cabinets
from bonsai.bim.module.furniture import foliage, logic
from bonsai.bim.module.roof_parts.operator import THINGS as ROOF_PARTS
from bonsai.bim.module.terrain import builder as terrain
from bonsai.bim.module.town.operator import THINGS as TOWN
from bonsai.bim.module.underlag import picture
from bonsai.bim.module.vaulted_roof import builder as vaults
from bonsai.bim.module.vaulted_roof.operator import THINGS as VAULTS

SHOWN = 5  # in the row; all of them in the menu
LATEST = 3  # and the last ones that were taken from the menu, so that the next one is in the row
# the menu, by what they are for
GROUPS = {
    "FURNITURE": (
        ("Seating", ("CHAIR", "SOFA", "L_SOFA", "ARMCHAIR", "LOUNGE_CHAIR", "OTTOMAN", "STOOL", "BENCH")),
        ("Tables", ("TABLE", "ROUND_TABLE", "FIVE_TABLE", "DESK", "COFFEE_TABLE")),
        ("Living Room", ("TV", "TV_STAND", "TV_BENCH")),
        (
            "Beds and Storage",
            ("BED", "SHELF", "SIDEBOARD", "WALL_SHELF", "COAT_SHELF", "HOOKS", "SLIDING_WARDROBE", "SLIDING_DOORS"),
        ),
        ("Kitchen and Laundry", ("HOB", "WASHING_MACHINE", "DRYER")),
        (
            "Bathroom",
            ("WC", "BASIN", "BATH", "SHOWER_CORNER", "SHOWER_MIXER", "MIRROR_CABINET", "TOWEL_RAIL", "PAPER_HOLDER"),
        ),
        ("Light", ("PENDANT", "PAPER_LAMP", "FLOOR_LAMP")),
        ("Lifts and Switches", ("LIFT", "LIFT_BUTTON", "ELBOW_SWITCH")),
        ("Roof and Shops", ("SOLAR_PANEL", "MARKET_STALL")),
        ("Rugs, Curtains, More", ("RUG", "CURTAIN", "MAILBOX", "LADDER", "WHEELCHAIR", "CONSUMER_UNIT")),
    ),
    "PLANTS": (
        ("Trees", ("TREE", "SLIM_TREE", "FOREST_TREE", "CONIFER")),
        ("On the Ground", ("BUSH", "UNDERGROWTH", "FERN", "LOW_PLANT", "BOULDER", "ROCK_LEDGE")),
        ("Large Leaves", ("PLANT", "LONG_LEAF", "BANANA", "FAN_PALM", "UPRIGHT")),
        ("People", ("PERSON",)),
    ),
    "CABINETS": tuple(
        (about[0], tuple(k if k != about[4] else run for k, kind in cabinets.KINDS.items() if kind[0] == run))
        for run, about in cabinets.RUNS.items()
    ),
    "ROOF_PARTS": (
        ("The Roof Itself", ("SLOPE", "WINDOW", "HATCH", "RAFTERS", "BEAM")),
        ("Water", ("GUTTER", "PIPE")),
        ("Safety", ("GUARD", "RAIL", "WALKWAY", "LADDER", "ANCHOR")),
        ("Air", ("VENT",)),
    ),
}
# a run of ordinary cabinets has the name of the run itself; its list has the others
CABINETS = {"BASE": "kök bänkskåp", "WALL": "kök väggskåp", "TALL": "kök högskåp", "WARDROBE": "garderob"}
_latest: dict[str, list[str]] = {}  # thing: what was taken outside the first ones, the oldest first
# the order they are usually wanted in; the rest follow in the menu
FIRST = {
    "FURNITURE": ("CHAIR", "TABLE", "SOFA", "BED", "WC"),
    "PLANTS": ("TREE", "BUSH", "PLANT", "CONIFER", "PERSON"),
    "BLOCK": (),
    "CABINETS": ("BASE", "WALL", "TALL", "WARDROBE", "FRIDGE_FREEZER"),
    "ROOF_PARTS": ("SLOPE", "WINDOW", "RAFTERS", "GUTTER", "PIPE"),
}
GROUND = {"LINE": "Height Line", "AREA": "Level Ground", "STREAM": "Stream", "GROUND": "New Ground"}
_ground = "LINE"  # what is drawn on the ground
UNDERLAY = {"PICTURE": "Picture", "SCALE": "Set Scale", "DXF": "DXF Drawing", "REMOVE": "Remove Picture"}
_underlay = "PICTURE"
_town = "BLOCKS"  # what is drawn of a town
_vaults = "LINE"  # what is drawn of a vaulted roof
_asked = ""  # the thing whose pieces the menu shows


def of(thing: str) -> list[tuple[str, str]]:
    """[(kind, name)] of what this tool can place."""
    if thing == "BLOCK":
        return [(name, name) for name in blocks.names()]
    if thing == "GROUND":
        return [(k, name) for k, name in GROUND.items() if k == "GROUND" or terrain.terrains()]
    if thing == "TOWN":
        return [(k, about[0]) for k, about in TOWN.items()]
    if thing == "VAULTS":
        return [(k, about[0]) for k, about in VAULTS.items() if k != "NEW" or vaults.roofs()]
    if thing == "ROOF_PARTS":  # the usual ones first
        usual = {k: ROOF_PARTS[k] for k in FIRST[thing]}
        return [(k, about[0]) for k, about in {**usual, **ROOF_PARTS}.items()]
    if thing == "UNDERLAY":
        return [(k, name) for k, name in UNDERLAY.items() if k in ("PICTURE", "DXF") or picture.pictures()]
    if thing == "CABINETS":
        usual = {about[4]: run for run, about in cabinets.RUNS.items()}
        names = {k: cabinets.name_of(k) for k in cabinets.KINDS if k not in usual}
        names.update((run, about[0]) for run, about in cabinets.RUNS.items())
        return [(k, names.pop(k)) for k in FIRST[thing]] + list(names.items())
    if thing not in FIRST:
        return []
    kinds = [k for k in logic.KINDS if (k in foliage.KINDS) == (thing == "PLANTS")]
    kinds.sort(key=lambda k: (FIRST[thing].index(k) if k in FIRST[thing] else SHOWN, logic.KINDS[k][0]))
    return [(k, logic.KINDS[k][0]) for k in kinds]


def swedish(kind: str) -> str:
    """What the type is called in the project; it finds the piece as well."""
    if kind in CABINETS:
        return CABINETS[kind]
    return logic.KINDS[kind][1] if kind in logic.KINDS else cabinets.KINDS[kind][2] if kind in cabinets.KINDS else ""


def props():
    return bpy.context.window_manager.fork_furniture


def chosen(thing: str) -> str:
    if thing == "BLOCK":
        return blocks.chosen()
    if thing == "GROUND":
        return _ground if terrain.terrains() else "GROUND"
    if thing == "TOWN":
        return _town
    if thing == "VAULTS":
        return _vaults
    if thing == "CABINETS":
        kind = bpy.context.window_manager.fork_cabinets.kind
        return next((run for run, about in cabinets.RUNS.items() if about[4] == kind), kind)
    if thing == "ROOF_PARTS":
        return bpy.context.window_manager.fork_roof_parts.what
    if thing == "UNDERLAY":
        return _underlay if picture.pictures() else "PICTURE"  # a picture goes on with its scale
    return props().kind if props().kind in [k for k, _name in of(thing)] else ""


def row(thing: str) -> list[tuple[str, str]]:
    """The first ones never move; the last ones that were taken from the menu stand after them."""
    found, names = of(thing), dict(of(thing))
    if thing not in FIRST:  # few enough to show them all
        return found
    after = list(_latest.get(thing, ()))
    if thing == "BLOCK" and found:  # the newest one is what one has just made to put down
        after += [blocks.chosen(), found[-1][0]]
    first = [k for k, _name in found[:SHOWN]]
    return found[:SHOWN] + [(k, names[k]) for k in dict.fromkeys(after) if k in names and k not in first]


def grouped(thing: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """[(heading, pieces)] of the menu. A new kind that nobody has put in a group is shown too."""
    names = dict(of(thing))
    groups = [(title, [(k, names.pop(k)) for k in kinds if k in names]) for title, kinds in GROUPS.get(thing, ())]
    return [*groups, *([("Blocks" if thing == "BLOCK" else "Other", list(names.items()))] if names else [])]


def remember(thing: str, kind: str) -> None:
    """In the row from now on. One that is there already keeps its place."""
    if thing not in FIRST or not kind or kind in [k for k, _name in row(thing)]:
        return
    _latest[thing] = [*_latest.get(thing, ()), kind][-LATEST:]


def choose(thing: str, kind: str = "") -> None:
    """A piece of this tool, with its usual size. Without a kind: the one before, or the first."""
    global _ground, _town, _underlay, _vaults
    kind = kind or chosen(thing) or of(thing)[0][0]
    if thing == "BLOCK":
        blocks.choose(kind)
        remember(thing, kind)
        return
    if thing == "TOWN":
        _town = kind
        return
    if thing == "VAULTS":
        _vaults = kind
        return
    if thing == "ROOF_PARTS":
        if bpy.context.window_manager.fork_roof_parts.what != kind:
            bpy.context.window_manager.fork_roof_parts.what = kind
        remember(thing, kind)
        return
    if thing == "CABINETS":
        wanted = cabinets.RUNS[kind][4] if kind in cabinets.RUNS else kind
        if bpy.context.window_manager.fork_cabinets.kind != wanted:  # or a size that was typed is forgotten
            bpy.context.window_manager.fork_cabinets.kind = wanted
        remember(thing, kind)
        return
    if thing == "UNDERLAY":
        _underlay = kind
        return
    if thing == "GROUND":
        _ground = kind
        return
    if props().kind != kind:
        props().kind = kind
    remember(thing, kind)


def step(thing: str, by: int) -> None:
    kinds, now = [k for k, _name in of(thing)], chosen(thing)
    choose(thing, kinds[max(0, min(kinds.index(now) + by, len(kinds) - 1))] if now else kinds[0])


def settings(thing: str) -> dict:
    """For the operator that draws. What is drawn on the ground needs the ground to be selected."""
    if thing == "TOWN":
        return {"what": _town}
    if thing == "VAULTS":
        global _vaults
        what, _vaults = _vaults, "LINE" if _vaults == "NEW" else _vaults
        return {"what": what}
    if thing == "UNDERLAY":
        global _underlay
        what, _underlay = chosen(thing), "SCALE"
        return {"what": what}
    if thing != "GROUND":
        return {}
    kind = chosen(thing)
    if kind != "GROUND" and (obj := tool.Ifc.get_object(terrain.terrains()[0])):
        tool.Blender.select_and_activate_single_object(bpy.context, obj)
    return {"what": kind}


class Piece(bpy.types.Operator):
    bl_idname = "bim.fork_simple_piece"
    bl_label = "Place"
    bl_description = "Place this one"
    bl_options = {"INTERNAL"}

    thing: bpy.props.StringProperty()
    kind: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.mode == "OBJECT"

    def execute(self, context):
        choose(self.thing, self.kind)
        bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing=self.thing, draw=True)
        return {"FINISHED"}


class PieceMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_simple_pieces"
    bl_label = "All Pieces"

    def draw(self, context):
        columns = self.layout.row()
        for title, found in grouped(_asked):
            column = columns.column()
            column.ui_units_x = 7
            column.operator_context = "INVOKE_REGION_WIN"
            column.label(text=title)
            column.separator()
            for kind, name in found:
                op = column.operator(Piece.bl_idname, text=name)
                op.thing, op.kind = _asked, kind


def show_all(thing: str) -> None:
    global _asked
    _asked = thing
    bpy.ops.wm.call_menu(name=PieceMenu.bl_idname)
