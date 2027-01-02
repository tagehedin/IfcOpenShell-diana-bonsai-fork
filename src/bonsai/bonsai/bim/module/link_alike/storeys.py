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

"""Before a storey is copied its apartments become blocks, so that the copies are linked from the start. Apartments on
the storey that are the same, also mirrored, become copies of one block."""

from __future__ import annotations

from dataclasses import dataclass, field

import bpy

import bonsai.tool as tool
from bonsai.bim.module.apartment import core as apartments
from bonsai.bim.module.block import guard, nested
from bonsai.bim.module.block import members as block_members
from bonsai.bim.module.block.copies import BlockError

from . import find, flat, link


@dataclass
class Linked:
    blocks: list[bpy.types.Object] = field(default_factory=list)  # the apartments of the storey, by their origins
    made: list[str] = field(default_factory=list)  # names of the new blocks
    alike: int = 0  # apartments that became copies of one of them
    not_done: list[str] = field(default_factory=list)  # in words


def apartments_on(storey) -> list:
    """Those with rooms on the storey."""
    found = []
    for zone in apartments.apartments(tool.Ifc.get()):
        if any(block_members.get_storey(r) == storey for r in apartments.rooms_of(zone)):
            found.append(zone)
    return found


def link_apartments(context, storey) -> Linked:
    """Every apartment on the storey becomes a block, or a copy of the block of one that is the same."""
    from .operator import make_flat

    result = Linked()
    zones = apartments_on(storey)
    for zone in zones:
        name = apartments.number_of(zone) or zone.Name or "An apartment"
        if flat.block_of(zone):
            continue
        if any(block_members.get_storey(r) != storey for r in apartments.rooms_of(zone)):
            result.not_done.append(f"{name} has rooms on more than one storey and was not made a block")
            continue
        try:
            anchor, _found = make_flat(context, zone)
            block = anchor.get("bim_block")
            result.made.append(block)
            same = [one for one in find.find(block, {storey}, nearly=False) if one.is_alike and not one.skipped]
            result.alike += len(link.link(context, block, same))
        except BlockError as error:
            result.not_done.append(f"{name}: {error}")
    for zone in zones:
        if flat.block_of(zone):
            room = next(o for r in apartments.rooms_of(zone) if (o := tool.Ifc.get_object(r)) is not None)
            top = nested.top_of(guard.copy_anchor(room))
            if top not in result.blocks:
                result.blocks.append(top)
    return result
