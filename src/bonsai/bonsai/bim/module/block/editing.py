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

"""Elements drawn during Edit Block join the block (fork, 2026-12-16).

Revit's Edit Group adds everything drawn while the group is open. Here, Edit Block remembers the
highest IFC id at its start (BIMBlockProperties.editing_start_id); Finish looks only at the
entities made since then (cheap: no scan of the model) and takes the new elements that lie in the
block's area: inside the box around the copy's elements, plus a margin. Elements drawn elsewhere
during the edit (a corridor wall) are reported, not added: Add Selected to Block adds them on
purpose. Doors and windows follow their wall: one in a wall of the block joins it, one in a wall
outside it does not.

Never added: openings, window trim made by the fork's reveal-trim tool (made on save), parts of an
assembly (the assembly joins as a whole), elements already in a block, linked-model objects, and
elements taken out with Remove Selected from Block during this edit.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import bpy
import ifcopenshell
import ifcopenshell.util.element
from mathutils import Vector

import bonsai.tool as tool

MARGIN = 0.5  # metres around the copy's elements that still count as "in the block"


@dataclass
class NewElements:
    inside: list[bpy.types.Object] = field(default_factory=list)
    outside: list[bpy.types.Object] = field(default_factory=list)
    unknown: bool = False  # the start of the edit is not known (edit begun in another session)


def _world_box(objs: list[bpy.types.Object]) -> tuple[Vector, Vector] | None:
    lo = Vector((float("inf"),) * 3)
    hi = Vector((float("-inf"),) * 3)
    found = False
    for obj in objs:
        corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box] if obj.type == "MESH" else []
        corners = corners or [obj.matrix_world.translation]
        for c in corners:
            found = True
            lo = Vector(map(min, lo, c))
            hi = Vector(map(max, hi, c))
    return (lo, hi) if found else None


def _centre(obj: bpy.types.Object) -> Vector:
    if obj.type == "MESH" and obj.data is not None and len(obj.data.vertices):
        return obj.matrix_world @ (sum((Vector(c) for c in obj.bound_box), Vector()) / 8.0)
    return obj.matrix_world.translation.copy()


def _is_candidate(element: ifcopenshell.entity_instance) -> bool:
    if element.is_a("IfcSpace"):
        return True
    if not element.is_a("IfcElement") or element.is_a("IfcFeatureElement"):
        return False
    if ifcopenshell.util.element.get_pset(element, "BBIM_RevealTrim"):
        return False  # window trim, made and replaced by the fork on every save
    aggregate = ifcopenshell.util.element.get_aggregate(element)
    if aggregate is not None and aggregate.is_a("IfcElement"):
        return False  # a part: its assembly joins as a whole
    return True


def new_elements(copy_objs: list[bpy.types.Object], start_id: int) -> NewElements:
    """IFC elements made since the edit started, split into those in the block's area and others."""
    result = NewElements()
    ifc = tool.Ifc.get()
    if ifc is None:
        return result
    if start_id <= 0:
        result.unknown = True
        return result
    from bonsai.bim.module.block import members as block_members

    candidates: list[bpy.types.Object] = []
    for step_id in range(start_id + 1, ifc.get_max_id() + 1):
        try:
            element = ifc.by_id(step_id)
        except RuntimeError:
            continue  # removed again (deleted or undone)
        if not _is_candidate(element):
            continue
        obj = tool.Ifc.get_object(element)
        if obj is None or obj.library is not None:
            continue
        if obj.get("bim_block_role") or obj.get("bim_block_removed"):
            continue
        candidates.append(obj)
    if not candidates:
        return result

    box = _world_box(copy_objs)
    inside: set[bpy.types.Object] = set()
    for obj in candidates:
        if box is None:
            break
        c = _centre(obj)
        lo, hi = box
        if all(lo[i] - MARGIN <= c[i] <= hi[i] + MARGIN for i in range(3)):
            inside.add(obj)

    # Doors and windows go with their wall.
    in_block = {tool.Ifc.get_entity(o) for o in copy_objs} | {tool.Ifc.get_entity(o) for o in inside}
    for obj in candidates:
        host = block_members.get_host(tool.Ifc.get_entity(obj))
        if host is None:
            continue
        if host in in_block:
            inside.add(obj)
        else:
            inside.discard(obj)
    result.inside = [o for o in candidates if o in inside]
    result.outside = [o for o in candidates if o not in inside]
    return result


def new_copies(tree, anchor: bpy.types.Object, area: list[bpy.types.Object], start_id: int):
    """Copies of other blocks that were placed in the block's area since the edit started.
    Returns (their origins, those that lie outside the area, names of blocks that would then hold themselves)."""
    from bonsai.bim.module.block import guard, nested

    box = _world_box(area)
    joining, outside, apart = [], [], []
    for one in tree.anchors:
        if one is anchor or nested.outer_of(one) is not None or guard.is_being_edited(one):
            continue
        elements = [e for o in tree.all_elements(one) if (e := tool.Ifc.get_entity(o)) is not None]
        if not start_id or not elements or min(e.id() for e in elements) <= start_id:
            continue
        lo, hi = _world_box(tree.all_elements(one))
        c = (lo + hi) / 2
        if box is not None and not all(box[0][i] - MARGIN <= c[i] <= box[1][i] + MARGIN for i in range(3)):
            outside.append(one)
            continue
        if nested.would_hold_itself(tree, anchor.get("bim_block") or "", [one]):
            apart.append(one.get("bim_block") or "")
        else:
            joining.append(one)
    return joining, outside, apart
