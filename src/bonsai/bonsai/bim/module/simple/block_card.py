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
"""Blocks on the card: a whole copy, several of them, one element in a copy, and loose things that can become a block
(fork, 2027-01-01)."""

import time

import bpy

import bonsai.tool as tool
from bonsai.bim.module.block import draw_tool, guard, nested

from . import build_here, modes

LARGEST = 3000  # objects that are selected: what comes above that is not looked at
_seen: tuple = (None, 0.0, None)

ONE = (
    "BLOCK_EDIT",
    "BLOCK_MIRROR",
    "BLOCK_TURN",
    "BLOCK_ANOTHER",
    "BLOCK_ALIKE",
    "BLOCK_UNIQUE",
    "BLOCK_ORIGIN",
    "BLOCK_DISSOLVE",
)
LOOK = ("PIECE_RENEW", "ANOTHER", "READ", "HIDE", "HIDE_CLASS", "CLIP", "MEASURE")  # of an element in a copy


def forget() -> None:
    global _seen
    _seen = (None, 0.0, None)


def wanted(context) -> bool:
    now = modes.mode_of(context.workspace)
    return (
        context.mode == "OBJECT"
        and now not in ("SHEETS", "SPACES", "ANALYSIS", "COSTS")
        and (now != "DRAWINGS" or build_here.now(context))
    )


def chosen(context) -> tuple[list[bpy.types.Object], list[bpy.types.Object]]:
    """(copies selected as wholes, other elements that are selected)."""
    from . import card

    selected, active = card.own_selection(context)
    if len(selected) > LARGEST or active not in selected:
        return [], []
    picked = set(selected)
    copies, loose = [], []
    for obj in selected:
        anchor = guard.copy_anchor(obj)
        if anchor is not None and not guard.is_being_edited(anchor):
            whole = nested.meant(anchor, active)
            if whole in picked:
                if whole not in copies:
                    copies.append(whole)
                continue
        loose.append(obj)
    return copies, loose


def elements(context) -> list:
    """What is built of the copies and other things that are selected."""
    copies, loose = chosen(context)
    if not copies:
        return []
    tree = nested.Tree()
    found = [tool.Ifc.get_entity(o) for o in (*(o for c in copies for o in tree.all_elements(c)), *loose)]
    return [e for e in found if e is not None]


def shown(context):
    """A card when a copy is selected as a whole; None when the usual card has to do with it."""
    global _seen
    from . import card

    selected, active = card.own_selection(context)
    if not selected or active not in selected or not wanted(context):
        return None
    if guard.copy_anchor(active) is None and not any(o.type == "EMPTY" for o in selected):
        return None  # as most of the time
    what = (tool.Ifc.get(), active.name, len(selected), tuple(map(tuple, active.matrix_world)), card.in_hand(context))
    if _seen[0] == what and time.monotonic() - _seen[1] < 0.5:
        return _seen[2]
    found = _made(context, card)
    _seen = (what, time.monotonic(), found)
    return found


def _made(context, card):
    copies, loose = chosen(context)
    loose = [o for o in loose if tool.Ifc.get_entity(o) is not None]
    if not copies:
        return None
    tree = nested.Tree()
    objects = [o for c in copies for o in tree.all_elements(c)] + loose
    ids = tuple(sorted(c.as_pointer() for c in copies))

    def items(keys) -> list:
        return [(k, card.ITEMS[k], True) for k in keys]

    if loose or len(copies) > 1:
        names = {c.get("bim_block") for c in copies}
        title = f"{len(copies) + len(loose)} Things" if loose else f"{len(copies)} Blocks"
        keys = ["BLOCK_MAKE", *(() if loose else ("BLOCK_MIRROR", "BLOCK_TURN")), "COPY", "HIDE"]
        facts = (
            [("BLOCK_NAME", card.ITEMS["BLOCK_NAME"]._replace(kind=card.FACT), names.pop())]
            if len(names) == 1 and not loose
            else []
        )
        return card.Card(objects or copies, ids, title, facts + items(keys))
    one = copies[0]
    name, outer = one.get("bim_block") or "", nested.outer_of(one)
    count = len(tree.copies(name))
    facts = [("BLOCK_NAME", card.ITEMS["BLOCK_NAME"], name)]
    facts.append(("BLOCK_COPIES", card.ITEMS["BLOCK_COPIES"], f"in {count} places" if count > 1 else "in one place"))
    if outer is not None and not guard.is_being_edited(outer):
        facts.append(("BLOCK_INSIDE", card.ITEMS["BLOCK_INSIDE"], outer.get("bim_block") or ""))
        return card.Card(
            objects or copies, ids, "Block", facts + items(("BLOCK_EDIT", "BLOCK_ANOTHER", "BLOCK_LEAVE_OUT", "HIDE"))
        )
    angle = draw_tool.degrees(one.matrix_world)
    words = ([f"{angle:g}°"] if angle else []) + (["mirrored"] if draw_tool.is_mirrored(one) else [])
    if words:
        facts.append(("BLOCK_LIES", card.ITEMS["BLOCK_LIES"], ", ".join(words)))
    keys = [k for k in ONE if k != "BLOCK_UNIQUE" or count > 1]
    return card.Card(objects or copies, ids, "Block", facts + items((*keys, "COPY", "HIDE")))


def inside(context, now):
    """The usual card of an element that lies in a copy: it is read there, and changed in Edit Block."""
    if not (loose := [o for o in now.objects if guard.copy_anchor(o) is not None]):
        return now
    from . import card

    anchor = nested.top_of(guard.copy_anchor(loose[0]))
    if guard.is_being_edited(guard.copy_anchor(loose[0])):
        return now
    kept = [
        (k, item if item.kind == card.BUTTON else item._replace(kind=card.FACT), value)
        for k, item, value in now.items
        if item.kind != card.BUTTON or k in LOOK
    ]
    block = [("BLOCK_INSIDE", card.ITEMS["BLOCK_INSIDE"], guard.copy_anchor(loose[0]).get("bim_block") or "")]
    block.append(("BLOCK_EDIT", card.ITEMS["BLOCK_EDIT"], True))
    if anchor.get("bim_block_role") != "definition_anchor":
        block.append(("BLOCK_LEAVE_OUT", card.ITEMS["BLOCK_LEAVE_OUT"], True))
    return now._replace(items=block + kept)


# --- what a click does -----------------------------------------------------------------------------------------


def _copy(context) -> bpy.types.Object | None:
    copies, _loose = chosen(context)
    return copies[0] if copies else None


def another() -> None:
    """Take the Block tool with this block, as it stands here."""
    if (one := _copy(bpy.context)) is None:
        return
    own = draw_tool.props()
    own.name, own.angle = one.get("bim_block") or "", draw_tool.degrees(one.matrix_world)
    own.mirrored = draw_tool.is_mirrored(one)
    bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing="BLOCK", draw=True)


def rename() -> None:
    """The panel of the blocks asks for the one that is marked in its list."""
    if (one := _copy(bpy.context)) is None:
        return
    blocks = bpy.context.scene.BIMBlockProperties
    index = blocks.block_definitions.find(one.get("bim_block") or "")
    if index >= 0:
        blocks.active_block_index = index
        bpy.ops.bim.rename_block("INVOKE_DEFAULT", True)


def finish_words() -> str:
    """Of the button that ends the editing of a block; empty when none is edited."""
    if tool.Ifc.get() is None or (edited := guard.edited_anchor()) is None:
        return ""
    return f"Finish Editing {edited.get('bim_block') or 'Block'}"
