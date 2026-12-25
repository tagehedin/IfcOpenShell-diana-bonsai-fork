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
from bonsai.bim.module.furniture import foliage, logic
from bonsai.bim.module.terrain import builder as terrain

SHOWN = 5  # in the row; all of them in the menu
# the order they are usually wanted in; the rest follow in the menu
FIRST = {
    "FURNITURE": ("CHAIR", "TABLE", "SOFA", "BED", "WC"),
    "PLANTS": ("TREE", "BUSH", "PLANT", "CONIFER", "PERSON"),
}
GROUND = {"LINE": "Height Line", "AREA": "Level Ground", "STREAM": "Stream", "GROUND": "New Ground"}
_ground = "LINE"  # what is drawn on the ground
_asked = ""  # the thing whose pieces the menu shows


def of(thing: str) -> list[tuple[str, str]]:
    """[(kind, name)] of what this tool can place."""
    if thing == "GROUND":
        return [(k, name) for k, name in GROUND.items() if k == "GROUND" or terrain.terrains()]
    if thing not in FIRST:
        return []
    kinds = [k for k in logic.KINDS if (k in foliage.KINDS) == (thing == "PLANTS")]
    kinds.sort(key=lambda k: (FIRST[thing].index(k) if k in FIRST[thing] else SHOWN, logic.KINDS[k][0]))
    return [(k, logic.KINDS[k][0]) for k in kinds]


def swedish(kind: str) -> str:
    """What the type is called in the project; it finds the piece as well."""
    return logic.KINDS[kind][1] if kind in logic.KINDS else ""


def props():
    return bpy.context.window_manager.fork_furniture


def chosen(thing: str) -> str:
    if thing == "GROUND":
        return _ground if terrain.terrains() else "GROUND"
    return props().kind if props().kind in [k for k, _name in of(thing)] else ""


def row(thing: str) -> list[tuple[str, str]]:
    """The first ones never move; another one that is chosen takes the last place."""
    found, now = of(thing), chosen(thing)
    shown = found[:SHOWN]
    if now and now not in [k for k, _name in shown]:
        shown[-1] = next(f for f in found if f[0] == now)
    return shown


def choose(thing: str, kind: str = "") -> None:
    """A piece of this tool, with its usual size. Without a kind: the one before, or the first."""
    global _ground
    kind = kind or chosen(thing) or of(thing)[0][0]
    if thing == "GROUND":
        _ground = kind
    elif props().kind != kind:
        props().kind = kind


def step(thing: str, by: int) -> None:
    kinds, now = [k for k, _name in of(thing)], chosen(thing)
    choose(thing, kinds[max(0, min(kinds.index(now) + by, len(kinds) - 1))] if now else kinds[0])


def settings(thing: str) -> dict:
    """For the operator that draws. What is drawn on the ground needs the ground to be selected."""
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
        found, columns = sorted(of(_asked), key=lambda f: f[1]), self.layout.row()
        for start in range(0, len(found), 10):
            column = columns.column()
            column.ui_units_x = 7
            column.operator_context = "INVOKE_REGION_WIN"
            for kind, name in found[start : start + 10]:
                op = column.operator(Piece.bl_idname, text=name)
                op.thing, op.kind = _asked, kind


def show_all(thing: str) -> None:
    global _asked
    _asked = thing
    bpy.ops.wm.call_menu(name=PieceMenu.bl_idname)
