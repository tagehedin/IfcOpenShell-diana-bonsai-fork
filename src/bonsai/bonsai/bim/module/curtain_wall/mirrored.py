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

# This file was generated with the assistance of an AI coding tool.
"""Mirroring curtain walls, turning stairs and railings (fork).

Both are built from settings kept in their own frame. Mirroring only their objects leaves those settings as they were,
and the next edit put everything back unmirrored, beside the place. So the settings are mirrored too (their frame's Y)
and the parts are built from them."""

from mathutils import Matrix

import bonsai.tool as tool
from bonsai.bim.module.curtain_wall import builder, logic
from bonsai.bim.module.railing import builder as railing_builder
from bonsai.bim.module.railing import logic as railing_logic
from bonsai.bim.module.turning_stair import builder as stair_builder
from bonsai.bim.module.turning_stair import logic as stair_logic

_SY = Matrix.Diagonal((1.0, -1.0, 1.0, 1.0))
_OTHER = {"LEFT": "RIGHT", "RIGHT": "LEFT"}


def wall_data(data: dict) -> dict:
    settings = dict(data["settings"])
    line = settings.get("line", logic.DEFAULTS["line"])
    settings["line"] = _OTHER.get(line, line)
    cells = []
    for cell in data["cells"]:
        # The hinges stay on the same post and the door opens to the other side, so its hand changes
        side, hand = cell.get("side", "RIGHT"), cell.get("hand", "H")
        cells.append(dict(cell, side=_OTHER[side], hand="V" if hand == "H" else "H"))
    return dict(data, settings=settings, path=[[x, -y] for x, y in data["path"]], cells=cells)


def stair_data(data: dict) -> dict:
    out = dict(data, turn=_OTHER.get(data.get("turn"), "RIGHT"))
    if data.get("span"):
        out["span"] = [data["span"][0], -data["span"][1]]
    return out


def places(objects) -> dict:
    """object -> its place now, for the walls and stairs of these tools among the objects."""
    out = {}
    for obj in objects:
        element = tool.Ifc.get_entity(obj)
        if element is None:
            continue
        if element.is_a("IfcCurtainWall") and builder.data_of(element):
            out[obj] = obj.matrix_world.copy()
        elif element.is_a("IfcStair") and stair_builder.data_of(element):
            out[obj] = obj.matrix_world.copy()
        elif railing_builder.line_of(element) and railing_builder.type_of(element):
            out[obj] = obj.matrix_world.copy()
    return out


def mirror(assemblies: dict, reflection: Matrix) -> None:
    """Mirror them from the places they had. Their parts may stand anywhere: they are put where they belong."""
    for obj, before in assemblies.items():
        element = tool.Ifc.get_entity(obj)
        obj.matrix_world = reflection @ before @ _SY
        try:
            if element.is_a("IfcCurtainWall"):
                builder.rebuild(element, wall_data(builder.data_of(element)), force=True)
            elif element.is_a("IfcRailing"):
                railing_builder.rebuild(element, railing_builder.mirrored(railing_builder.line_of(element)))
            else:
                stair_builder.rebuild(element, stair_data(stair_builder.data_of(element)), keep_start=False)
        except (logic.LayoutError, stair_logic.StairError, railing_logic.RailingError) as error:
            print(f"{obj.name}: mirrored without building it again ({error})")
