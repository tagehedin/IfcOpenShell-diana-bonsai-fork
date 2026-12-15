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
"""

from __future__ import annotations

import bpy


def before_delete(operator: bpy.types.Operator, objects: list[bpy.types.Object]) -> list[bpy.types.Object]:
    """Handle block origins among the objects to delete. Returns the objects left to delete."""
    anchors = [o for o in objects if o.get("bim_block_role") in ("instance", "definition_anchor") and o.library is None]
    if not anchors:
        return objects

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
            count = _dissolve_instance(instance_id)  # also removes the anchor
            dissolved.append((block, count))
    if dissolved:
        ifc_store.write_blocks()
        for block, count in dissolved:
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
