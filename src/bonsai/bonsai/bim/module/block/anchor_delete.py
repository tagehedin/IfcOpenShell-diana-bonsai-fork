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
"""Deleting copies of blocks (fork, 2026-12-15, audit BLK-10; copies in copies 2027-01-01).

A block copy's elements are parented to its origin (an empty). Deleting that empty with X or
Delete used to drop them at the world origin, still locked, and left the copy's IFC group
behind (the copy came back at the next open).

Called by Bonsai's IFC Delete (bim.override_object_delete, also used by the Outliner) before
anything is deleted, so it costs nothing at any other time:

- a copy that is selected (a click selects the whole copy) is deleted as a whole, with the copies in it and with its
  hidden elements (rooms are hidden by default), which a selection never contains. So is a copy whose elements are all
  selected. It does not matter whether it is the original: another copy takes over, and with the last copy the block is
  gone (block/copies.py).
- the origin alone: the copy is dissolved, as Dissolve Block does. Its elements stay where they are.
- some elements of a copy that is not being edited, or a copy inside one: not deleted, with a message naming the two
  ways to do it (Exclude from This Copy, or Edit Block). Deleting them would either be undone silently by the next Sync
  or delete them from every copy.
"""

from __future__ import annotations

import bpy

import bonsai.tool as tool


def _names(objs: list[bpy.types.Object]) -> str:
    return ", ".join(o.name for o in objs[:5]) + (" ..." if len(objs) > 5 else "")


def before_delete(operator: bpy.types.Operator, objects: list[bpy.types.Object]) -> list[bpy.types.Object]:
    """Handle block origins and protected block elements among the objects to delete.
    Returns the objects left to delete."""
    from bonsai.bim.module.block import copies, guard, ifc_store, nested
    from bonsai.bim.module.block.operator import _repair_block_identities

    in_copies = [o for o in objects if o.library is None and guard.copy_anchor(o) is not None]
    if not in_copies:
        return objects
    _repair_block_identities(operator)
    context = bpy.context
    tree = nested.Tree()
    pointers = {o.as_pointer() for o in objects}
    by_top: dict[int, tuple] = {}
    for obj in in_copies:
        anchor = guard.copy_anchor(obj)
        if anchor is None or guard.is_being_edited(anchor):
            continue  # an element of the copy being edited is an ordinary one; its origin is looked at below
        top = nested.top_of(anchor)
        by_top.setdefault(top.as_pointer(), (top, []))[1].append(obj)

    whole, origins, refused = [], [], []
    for top, objs in by_top.values():
        elements = {o.as_pointer() for o in tree.all_elements(top)}
        chosen = elements & pointers
        if top.as_pointer() in pointers and (chosen or not elements):
            whole.append(top)
        elif elements and chosen == elements:
            whole.append(top)
        elif top.as_pointer() in pointers:
            origins.append(top)
        else:
            refused += objs
    edited = guard.edited_anchor()
    keep = {o.as_pointer() for o in refused}
    if edited is not None and edited.as_pointer() in pointers:
        keep.add(edited.as_pointer())
        operator.report(
            {"WARNING"}, f"The origin of block '{edited.get('bim_block')}' was not deleted: the block is being edited."
        )
    holding = [a for a in whole + origins if edited is not None and edited in tree.all_inner(a)]
    if holding:
        operator.report({"WARNING"}, f"Not deleted: finish editing block '{edited.get('bim_block')}' first.")
        whole, origins = ([a for a in some if a not in holding] for some in (whole, origins))
        for anchor in holding:
            keep |= {o.as_pointer() for o in (anchor, *tree.all_inner(anchor), *tree.all_elements(anchor))}
    handled = set()
    for anchor in whole:
        handled |= {o.as_pointer() for o in (anchor, *tree.all_inner(anchor), *tree.all_elements(anchor))}
    handled |= {o.as_pointer() for o in origins}
    rest = [o for o in objects if o.as_pointer() not in handled | keep]
    if refused:
        block = nested.top_of(guard.copy_anchor(refused[0])).get("bim_block")
        operator.report(
            {"WARNING"},
            f"{len(refused)} element(s) belong to a copy of block '{block}' and were not deleted: {_names(refused)}. "
            "To leave an element out of this copy only, use Exclude from This Copy; to delete it from every copy, use "
            "Edit Block.",
        )

    for anchor in origins:
        name = anchor.get("bim_block")
        count, last = copies.dissolve(context, anchor)
        operator.report(
            {"INFO"},
            f"Deleted the origin of a copy of block '{name}'. Its {count} elements stay where they are as ordinary "
            "elements; they are no longer part of the block." + (" It was the last copy." if last else ""),
        )
    if whole:
        names: dict[str, int] = {}
        for anchor in whole:
            names[anchor.get("bim_block")] = names.get(anchor.get("bim_block"), 0) + 1
        elements, gone = copies.let_go(context, whole)
        for name, count in names.items():
            operator.report({"INFO"}, f"Deleted {'a copy' if count == 1 else f'{count} copies'} of block '{name}'.")
        for name in gone:
            operator.report({"INFO"}, f"It was the last copy of block '{name}', so the block is gone too.")
        # Bonsai's Delete refuses rooms while the spatial structure is locked (the default).
        # The copy's own rooms go with the copy.
        rooms = [o for o in elements if (e := tool.Ifc.get_entity(o)) is not None and e.is_a("IfcSpace")]
        rest += [o for o in elements if o not in rooms]
        copies.delete_elements(rooms)
    if origins or whole:
        ifc_store.write_blocks()
    return rest
