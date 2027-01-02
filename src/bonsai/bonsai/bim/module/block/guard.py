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

"""Which block copy an object belongs to, and whether it is protected (fork, 2026-12-16).

Every placed copy of a block, and the block's original (its definition), is a "copy": an origin
(an empty) with the copy's elements parented to it. Outside Edit Block the elements of a copy are
protected: they are locked against moving, a click selects the whole copy (block/selection.py),
Delete leaves them alone with a message (block/anchor_delete.py) and Tab opens Edit Block. While a
copy is being edited its elements are unparented and behave as ordinary elements.

The copy being edited is stored in BIMBlockProperties.editing_instance_id: a placed copy's id, or
"definition:<block name>" for the original.
"""

from __future__ import annotations

import collections
import json
from collections.abc import Iterable
from typing import Optional

import bpy

import bonsai.tool as tool

DEFINITION_EDIT_PREFIX = "definition:"
ANCHOR_ROLES = ("instance", "definition_anchor")
ELEMENT_ROLES = ("member", "definition")


def props() -> Optional[bpy.types.PropertyGroup]:
    scene = bpy.context.scene
    return getattr(scene, "BIMBlockProperties", None) if scene else None


def edit_id(anchor: bpy.types.Object) -> str:
    """The editing_instance_id value meaning "this copy is being edited"."""
    if anchor.get("bim_block_role") == "definition_anchor":
        return DEFINITION_EDIT_PREFIX + (anchor.get("bim_block") or "")
    return anchor.get("bim_block_id") or ""


def is_being_edited(anchor: bpy.types.Object) -> bool:
    block_props = props()
    if block_props is None or not block_props.editing_instance_id:
        return False
    return block_props.editing_instance_id == edit_id(anchor)


def copy_anchor(obj: Optional[bpy.types.Object]) -> Optional[bpy.types.Object]:
    """The origin of the block copy obj is part of (obj itself for an origin), else None.

    Uses parenting, so the elements of a copy being edited (unparented) have none.
    """
    if obj is None or obj.library is not None:
        return None
    role = obj.get("bim_block_role")
    if role in ANCHOR_ROLES:
        return obj
    if role in ELEMENT_ROLES:
        parent = obj.parent
        if parent is not None and parent.get("bim_block_role") in ANCHOR_ROLES:
            if parent.get("bim_block") == obj.get("bim_block"):
                return parent
    return None


def is_protected(obj: Optional[bpy.types.Object]) -> bool:
    """True for an element of a block copy that is not being edited (not for an origin)."""
    if obj is None or obj.get("bim_block_role") not in ELEMENT_ROLES:
        return False
    anchor = copy_anchor(obj)
    return anchor is not None and not is_being_edited(anchor)


def copy_elements(anchor: bpy.types.Object) -> list[bpy.types.Object]:
    """Elements of a copy, found by their tags (also while the copy is edited and unparented)."""
    from bonsai.bim.module.block import ifc_store

    if anchor.get("bim_block_role") == "definition_anchor":
        name = anchor.get("bim_block")
        return [
            o
            for o in ifc_store.local_objects()
            if o.get("bim_block_role") == "definition" and o.get("bim_block") == name
        ]
    instance_id = anchor.get("bim_block_id")
    return [
        o
        for o in ifc_store.local_objects()
        if o.get("bim_block_role") == "member" and instance_id and o.get("bim_block_id") == instance_id
    ]


def children_elements(anchor: bpy.types.Object) -> list[bpy.types.Object]:
    """Elements parented to a copy's origin (fast: no scan of the whole scene)."""
    return [o for o in anchor.children if o.get("bim_block_role") in ELEMENT_ROLES and o.library is None]


def take_home(anchor: bpy.types.Object) -> None:
    """An origin lies in the storey of what it holds, so that it is there when that is seen. A copy that was made on
    another storey left its origin behind: with that storey hidden it had no card and could not be opened."""
    _move_home(anchor, anchor.children_recursive)


def take_all_home(anchors: Iterable[bpy.types.Object], objects: Iterable[bpy.types.Object]) -> None:
    """The same for many origins at once. objects: all that may lie in them"""
    inside = collections.defaultdict(list)
    for obj in objects:
        up = obj.parent
        while up is not None:
            inside[up].append(obj)
            up = up.parent
    for anchor in anchors:
        _move_home(anchor, inside.get(anchor, ()))


def _move_home(anchor: bpy.types.Object, held: Iterable[bpy.types.Object]) -> None:
    home = next((c for o in held if o.get("bim_block_role") in ELEMENT_ROLES for c in o.users_collection), None)
    if home is None or anchor.name in home.objects:
        return
    for collection in list(anchor.users_collection):
        collection.objects.unlink(anchor)
    home.objects.link(anchor)


def edited_anchor() -> Optional[bpy.types.Object]:
    """The origin of the copy being edited, or None."""
    from bonsai.bim.module.block import ifc_store

    block_props = props()
    if block_props is None or not block_props.editing_instance_id:
        return None
    current = block_props.editing_instance_id
    # Review BLK-4: the panel asks on every redraw while a block is edited; a full scan costs ~18 ms with 22,000
    # (linked) objects. Remember the anchor by name (never the Object itself: undo frees it) and check it again.
    global _anchor_hint
    if _anchor_hint is not None and _anchor_hint[0] == current:
        obj = bpy.data.objects.get(_anchor_hint[1])
        if (
            obj is not None
            and obj.library is None
            and obj.get("bim_block_role") in ANCHOR_ROLES
            and edit_id(obj) == current
        ):
            return obj
    for obj in ifc_store.local_objects():
        role = obj.get("bim_block_role")
        if role in ANCHOR_ROLES and edit_id(obj) == current:
            _anchor_hint = (current, obj.name)
            return obj
    _anchor_hint = None
    return None


_anchor_hint: Optional[tuple] = None  # (editing_instance_id, anchor object name), see edited_anchor


def excluded_keys(anchor: bpy.types.Object) -> list[str]:
    """Keys of the block elements left out of this copy (Exclude from This Copy)."""
    text = anchor.get("bim_block_excluded")
    if not text:
        return []
    try:
        keys = json.loads(text)
    except Exception:
        return []
    return [k for k in keys if isinstance(k, str)] if isinstance(keys, list) else []


def set_excluded_keys(anchor: bpy.types.Object, keys) -> None:
    keys = sorted(set(keys))
    if keys:
        anchor["bim_block_excluded"] = json.dumps(keys)
    elif "bim_block_excluded" in anchor:
        del anchor["bim_block_excluded"]


def lock(obj: bpy.types.Object, locked: bool) -> None:
    """Lock a block element against moving, turning and scaling, or give it back Bonsai's own locks.

    Unlocking does not free everything: Bonsai keeps the scale of every IFC element locked (a scaled
    object would not match its IFC shape) and the X rotation of slabs (tool.Collector.assign). Review
    2026-12-16: unlocking used to free those too, during Edit Block and after Remove/Dissolve."""
    if locked:
        obj.lock_location = (True, True, True)
        obj.lock_rotation = (True, True, True)
        obj.lock_scale = (True, True, True)
        return
    element = tool.Ifc.get_entity(obj)
    obj.lock_location = (False, False, False)
    obj.lock_rotation = (element is not None and element.is_a("IfcSlab"), False, False)
    obj.lock_scale = (element is not None,) * 3


def lock_all_protected() -> int:
    """Lock every protected block element (blocks made before the original was protected
    had unlocked definition elements). Returns how many were changed."""
    from bonsai.bim.module.block import ifc_store

    changed = 0
    for obj in ifc_store.local_objects():
        if obj.get("bim_block_role") in ELEMENT_ROLES and is_protected(obj) and not all(obj.lock_location):
            lock(obj, True)
            changed += 1
    return changed
