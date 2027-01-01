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
"""Blocks in blocks: which copies lie inside which (fork, 2027-01-01).

A copy of one block can be part of another block: a bathroom in an apartment. The bathroom stays a copy of its own
block - change one bathroom and every bathroom changes, in every apartment - and the apartment knows where its
bathroom stands, which way it is turned and whether it is mirrored.

In Blender the inner copy's origin is parented to the outer copy's origin, so the whole moves as one. The origin has
"bim_block_in_key": the same key in every copy of the outer block, as elements have theirs. While the outer copy is
edited its contents are unparented; "bim_block_in_edit" then says what belongs to it.

In the IFC the inner copy's group is assigned to the outer copy's group, and has its key in its property set.

Tree reads all of it once. It is a snapshot: make a new one after something was added, removed or moved between copies."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Optional

import bpy
from mathutils import Matrix

from bonsai.bim.module.block import guard, ifc_store

KEY = "bim_block_in_key"
EDITED = "bim_block_in_edit"


def outer_of(anchor: bpy.types.Object) -> Optional[bpy.types.Object]:
    """The origin of the copy this copy lies in, None for a copy of its own."""
    parent = anchor.parent
    if parent is not None and parent.get("bim_block_role") in guard.ANCHOR_ROLES:
        return parent
    return guard.edited_anchor() if anchor.get(EDITED) else None


def top_of(anchor: bpy.types.Object) -> bpy.types.Object:
    """The outermost copy it lies in that is not being edited: what a click takes and what moves as one."""
    for _ in range(50):
        outer = outer_of(anchor)
        if outer is None or guard.is_being_edited(outer):
            break
        anchor = outer
    return anchor


def meant(anchor: bpy.types.Object, active: Optional[bpy.types.Object]) -> bpy.types.Object:
    """Which copy is meant by a selected element of one: the one whose origin is active (a click selects a copy with its
    origin active, and the next click goes one copy in), else the outermost."""
    top = top_of(anchor)
    while active is not None and anchor is not top:
        if anchor is active:
            return anchor
        anchor = outer_of(anchor)
    return top


def key_of(anchor: bpy.types.Object) -> str:
    if not anchor.get(KEY):
        anchor[KEY] = str(uuid.uuid4())
    return anchor[KEY]


def put_in(anchor: bpy.types.Object, outer: bpy.types.Object, key: str | None = None) -> None:
    """Make a copy part of outer, where it stands. The view layer must be up to date."""
    world = anchor.matrix_world.copy()
    if EDITED in anchor:
        del anchor[EDITED]
    if key:
        anchor[KEY] = key
    key_of(anchor)
    anchor.parent = outer
    anchor.matrix_parent_inverse = Matrix.Identity(4)
    anchor.matrix_basis = outer.matrix_world.inverted() @ world
    lock_origin(anchor, True)


def take_out(anchor: bpy.types.Object, forget_key: bool = True) -> None:
    """Make a copy stand on its own again, where it stands."""
    if anchor.parent is not None:
        world = anchor.matrix_world.copy()
        anchor.parent = None
        anchor.matrix_world = world
    for name in (EDITED, KEY) if forget_key else (EDITED,):
        if name in anchor:
            del anchor[name]
    lock_origin(anchor, False)


def lock_origin(anchor: bpy.types.Object, locked: bool) -> None:
    """A copy inside another one is moved with it, or while that one is edited. An origin is never scaled."""
    anchor.lock_location = (locked,) * 3
    anchor.lock_rotation = (locked,) * 3
    anchor.lock_scale = (True,) * 3


class Tree:
    """Every copy with its elements and the copies in it, read once."""

    def __init__(self):
        self._elements: dict[int, list[bpy.types.Object]] = {}
        self._inner: dict[int, list[bpy.types.Object]] = {}
        self.anchors: list[bpy.types.Object] = []
        edited = guard.edited_anchor()
        is_original = edited is not None and edited.get("bim_block_role") == "definition_anchor"
        for obj in ifc_store.local_objects():
            role = obj.get("bim_block_role")
            if role in guard.ANCHOR_ROLES:
                self.anchors.append(obj)
                if (outer := outer_of(obj)) is not None:
                    self._inner.setdefault(outer.as_pointer(), []).append(obj)
            elif role in guard.ELEMENT_ROLES:
                anchor = guard.copy_anchor(obj)
                if anchor is None and edited is not None:
                    if is_original and role == "definition" and obj.get("bim_block") == edited.get("bim_block"):
                        anchor = edited
                    elif not is_original and role == "member" and obj.get("bim_block_id") == edited["bim_block_id"]:
                        anchor = edited
                if anchor is not None:
                    self._elements.setdefault(anchor.as_pointer(), []).append(obj)

    def elements(self, anchor: bpy.types.Object) -> list[bpy.types.Object]:
        """Its own elements, not those of the copies in it."""
        return self._elements.get(anchor.as_pointer(), [])

    def inner(self, anchor: bpy.types.Object) -> list[bpy.types.Object]:
        """The copies directly in it."""
        return self._inner.get(anchor.as_pointer(), [])

    def inner_by_key(self, anchor: bpy.types.Object) -> dict[str, bpy.types.Object]:
        return {key_of(a): a for a in self.inner(anchor)}

    def all_inner(self, anchor: bpy.types.Object) -> list[bpy.types.Object]:
        """Every copy in it, at any depth, outer ones before those in them."""
        found, queue, seen = [], list(self.inner(anchor)), {anchor.as_pointer()}
        while queue:
            one = queue.pop(0)
            if one.as_pointer() in seen:
                continue
            seen.add(one.as_pointer())
            found.append(one)
            queue += self.inner(one)
        return found

    def all_elements(self, anchor: bpy.types.Object) -> list[bpy.types.Object]:
        """Its elements and those of every copy in it."""
        return [o for a in (anchor, *self.all_inner(anchor)) for o in self.elements(a)]

    def copies(self, name: str) -> list[bpy.types.Object]:
        """The origins of all copies of a block, the original first."""
        found = [a for a in self.anchors if a.get("bim_block") == name]
        return sorted(found, key=lambda a: (a.get("bim_block_role") != "definition_anchor", a.name))

    def original(self, name: str) -> Optional[bpy.types.Object]:
        found = self.copies(name)
        return found[0] if found and found[0].get("bim_block_role") == "definition_anchor" else None

    def names_in(self, name: str) -> set[str]:
        """The blocks that a block is made of, at any depth."""
        found, queue = set(), [name]
        while queue:
            for anchor in self.copies(queue.pop()):
                for one in self.inner(anchor):
                    inner = one.get("bim_block") or ""
                    if inner not in found:
                        found.add(inner)
                        queue.append(inner)
        return found

    def blocks_with(self, name: str) -> list[str]:
        """The blocks that have a copy of this one directly in them."""
        outers = {o.get("bim_block") for a in self.copies(name) if (o := outer_of(a)) is not None}
        return sorted(n for n in outers if n)

    def by_path(self, anchor: bpy.types.Object, keys_of) -> dict[str, bpy.types.Object]:
        """Every element at any depth by a key that is the same in every copy. keys_of(obj): its key in its own copy."""
        found = {key: o for o in self.elements(anchor) if (key := keys_of(o))}
        for one in self.inner(anchor):
            found.update({f"{key_of(one)}/{key}": o for key, o in self.by_path(one, keys_of).items()})
        return found


def would_hold_itself(tree: Tree, outer_name: str, anchors: Iterable[bpy.types.Object]) -> list[str]:
    """Those of the copies that can't go into block outer_name, as it would then be part of itself."""
    wrong = set()
    for anchor in anchors:
        name = anchor.get("bim_block") or ""
        if name == outer_name or outer_name in tree.names_in(name):
            wrong.add(name)
    return sorted(wrong)
