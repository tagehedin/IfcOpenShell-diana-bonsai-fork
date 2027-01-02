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
"""The apartments of a block's rooms: each copy of a block has its own, see apartment/copies.py."""

from __future__ import annotations

from typing import Optional

import bpy

import bonsai.tool as tool
from bonsai.bim.module.apartment import copies as apartment_copies
from bonsai.bim.module.apartment import core as apartments
from bonsai.bim.module.block import guard, nested
from bonsai.bim.module.block import members as block_members


def _name_objects(rooms: list) -> None:
    for room in rooms:
        if (obj := tool.Ifc.get_object(room)) is not None:
            tool.Root.set_object_name(obj, room)


def settle(made: dict, source: Optional[bpy.types.Object] = None, target: Optional[bpy.types.Object] = None) -> None:
    """Call it after blocks were copied and the copies have their storeys. made: element -> its copy. source, target: the
    origins, when things were copied from one copy into another that may have rooms already."""
    from bonsai.bim.module.copy_storey import logic

    rooms = [(one, new) for one, new in made.items() if one.is_a("IfcSpace")]
    if not rooms:
        return
    storeys = [(block_members.get_storey(one), block_members.get_storey(new)) for one, new in rooms]
    steps = {(logic.storey_number(a.Name), logic.storey_number(b.Name)) for a, b in storeys if a and b and a != b}
    old, now = steps.pop() if len(steps) == 1 else ("", "")
    there = None
    if source is not None and target is not None:
        there = _counterparts(source, target)
    renamed = apartment_copies.settle(tool.Ifc.get(), made, lambda text: logic.renumber(text, old, now), there)
    _name_objects(renamed)


def _counterparts(source: bpy.types.Object, target: bpy.types.Object):
    """room of source's copy -> the same room in target's."""
    from bonsai.bim.module.block import operator as block_operator

    pairs: dict = {}

    def find(room):
        if not pairs:
            tree = nested.Tree()
            a, b = (tree.by_path(one, block_operator._source_key) for one in (source, target))
            pairs.update({tool.Ifc.get_entity(o): tool.Ifc.get_entity(b[path]) for path, o in a.items() if path in b})
            pairs.setdefault(None, None)
        return pairs.get(room)

    return find


def own_apartment(room):
    """The apartment of a room, for writing on it. Copies made by an older version share the apartment of the original:
    then the rooms of this copy are first given one of their own."""
    zone = apartments.apartment_of(room)
    obj = tool.Ifc.get_object(room)
    anchor = guard.copy_anchor(obj) if zone is not None and obj is not None else None
    if anchor is None:
        return zone
    from bonsai.bim.module.block import operator as block_operator

    tree, members = nested.Tree(), set(apartments.rooms_of(zone))
    anchor = nested.top_of(anchor)
    mine = tree.by_path(anchor, block_operator._source_key)
    mine = {path: e for path, o in mine.items() if (e := tool.Ifc.get_entity(o)) in members}
    for other in tree.copies(anchor.get("bim_block") or ""):
        if other is anchor:
            continue
        theirs = tree.by_path(other, block_operator._source_key)
        if any(path in theirs and tool.Ifc.get_entity(theirs[path]) in members for path in mine):
            new_zone, renamed = apartment_copies.split(tool.Ifc.get(), zone, list(mine.values()))
            _name_objects(renamed)
            return new_zone
    return zone
