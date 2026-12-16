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

"""Deleting a block origin (fork, 2026-12-15, audit BLK-10).

A block copy's elements are parented to its origin (an empty). Deleting that empty with X or
Delete used to drop them at the world origin, still locked, and left the copy's IFC group
behind (the copy came back at the next open).

Called by Bonsai's IFC Delete (bim.override_object_delete, also used by the Outliner) before
anything is deleted, so it costs nothing at any other time:

- the origin of a placed copy: the copy is dissolved, as Dissolve Block does. Its elements stay
  where they are as ordinary, unlocked elements and its IFC group is removed. If the elements
  were selected too, they are then deleted as usual.
- the origin of a block definition: not deleted (it would break the block and every copy). The
  user is told to use Remove Block.
- an element of a block copy that is not being edited (fork, blocks part 2): not deleted, with a
  message naming the two ways to do it (Exclude from This Copy, or Edit Block). Deleting it would
  either be undone silently by the next Sync or delete it from every copy. Elements selected
  together with their copy's origin (a click selects the whole copy) are deleted with the copy,
  and so is a placed copy whose elements are all selected.
"""

from __future__ import annotations

import bpy

import bonsai.tool as tool


def _protect_elements(operator: bpy.types.Operator, objects: list[bpy.types.Object]) -> list[bpy.types.Object]:
    """Leave out the protected block elements that may not be deleted; returns the objects to delete.

    A placed copy whose elements are all being deleted gets its origin added, so the copy is
    deleted as a whole (dissolved, then its elements deleted) instead of leaving an empty copy.
    """
    from bonsai.bim.module.block import guard

    protected = [o for o in objects if o.library is None and guard.is_protected(o)]
    if not protected:
        return objects
    pointers = {o.as_pointer() for o in objects}
    by_anchor: dict = {}
    for obj in protected:
        by_anchor.setdefault(guard.copy_anchor(obj), []).append(obj)
    refused: list[bpy.types.Object] = []
    refused_original: list[bpy.types.Object] = []
    added_anchors: list[bpy.types.Object] = []
    for anchor, objs in by_anchor.items():
        if anchor.get("bim_block_role") == "definition_anchor":
            refused_original.extend(objs)  # the original is never deleted piecemeal
            continue
        if anchor.as_pointer() in pointers:
            continue  # the whole copy is being deleted
        if {o.as_pointer() for o in guard.children_elements(anchor)} <= pointers:
            added_anchors.append(anchor)  # every element of the copy: delete the copy
            continue
        refused.extend(objs)
    if refused or refused_original:
        refused_pointers = {o.as_pointer() for o in refused + refused_original}
        objects = [o for o in objects if o.as_pointer() not in refused_pointers]
    if refused:
        names = ", ".join(o.name for o in refused[:5]) + (" ..." if len(refused) > 5 else "")
        operator.report(
            {"WARNING"},
            f"{len(refused)} element(s) belong to a block copy and were not deleted: {names}. To leave an element "
            "out of this copy only, use Exclude from This Copy; to delete it from every copy, use Edit Block.",
        )
    if refused_original:
        names = ", ".join(o.name for o in refused_original[:5]) + (" ..." if len(refused_original) > 5 else "")
        operator.report(
            {"WARNING"},
            f"{len(refused_original)} element(s) belong to a block's original copy and were not deleted: {names}. "
            "To delete an element from every copy, use Edit Block; to delete the block, use Remove Block.",
        )
    return objects + added_anchors


def before_delete(operator: bpy.types.Operator, objects: list[bpy.types.Object]) -> list[bpy.types.Object]:
    """Handle block origins and protected block elements among the objects to delete.
    Returns the objects left to delete."""
    objects = _protect_elements(operator, objects)
    anchors = [o for o in objects if o.get("bim_block_role") in ("instance", "definition_anchor") and o.library is None]
    if not anchors:
        return objects
    # A placed copy deleted together with (some of) its elements, as a click selects it, is
    # deleted as a whole: also its hidden elements (rooms are hidden by default), which a
    # selection never contains. Its origin alone is dissolved instead (below).
    from bonsai.bim.module.block import guard

    pointers = {o.as_pointer() for o in objects}
    for anchor in anchors:
        if anchor.get("bim_block_role") != "instance":
            continue
        elements = guard.children_elements(anchor)
        if any(o.as_pointer() in pointers for o in elements):
            for obj in elements:
                if obj.as_pointer() not in pointers:
                    objects.append(obj)
                    pointers.add(obj.as_pointer())
            # Bonsai's Delete refuses rooms while the spatial structure is locked (the default).
            # The copy's own rooms go with the copy.
            for obj in elements:
                element = tool.Ifc.get_entity(obj)
                if element is not None and element.is_a("IfcSpace"):
                    objects.remove(obj)
                    pointers.discard(obj.as_pointer())
                    tool.Geometry.delete_ifc_object(obj)

    from bonsai.bim.module.block import ifc_store
    from bonsai.bim.module.block.operator import _dissolve_instance, _repair_block_identities

    # Pointers taken now: a dissolved anchor is removed from Blender and cannot be compared later.
    anchor_pointers = {a.as_pointer() for a in anchors}
    rest = [o for o in objects if o.as_pointer() not in anchor_pointers]
    _repair_block_identities(operator)
    kept_definitions = []
    dissolved = []
    for anchor in anchors:
        if anchor.get("bim_block_role") == "definition_anchor":
            kept_definitions.append(anchor.get("bim_block") or anchor.name)
            continue
        block = anchor.get("bim_block") or ""
        instance_id = anchor.get("bim_block_id")
        if instance_id:
            rest_pointers = {o.as_pointer() for o in rest}
            elements = [
                o for o in ifc_store.local_objects() if o.get("bim_block_id") == instance_id and o is not anchor
            ]
            whole = bool(elements) and all(o.as_pointer() in rest_pointers for o in elements)
            count = _dissolve_instance(instance_id)  # also removes the anchor
            dissolved.append((block, count, whole))
    if dissolved:
        ifc_store.write_blocks()
        for block, count, whole in dissolved:
            if whole:
                operator.report({"INFO"}, f"Deleted a copy of block '{block}' ({count} elements).")
                continue
            operator.report(
                {"INFO"},
                f"Deleted the origin of a copy of block '{block}'. Its {count} elements stay where they are "
                "as ordinary elements; they are no longer part of the block.",
            )
    for block in kept_definitions:
        operator.report(
            {"WARNING"},
            f"The origin of block '{block}' was not deleted: the block and its copies need it. "
            "To delete the block, use Remove Block in the Blocks panel.",
        )
    return rest
