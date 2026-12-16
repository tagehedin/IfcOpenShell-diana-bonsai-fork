# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""fork: fast IFC Delete of many elements (audit proposal 30, 2026-12-16).

Bonsai's IFC Delete (``bim.override_object_delete``) removes one element at a time. Measured on a
3,106-element storey (showcase house copied 90 times), about 13 ms per element, 42 s in all, and the cost
per element grows with the size of the storey, so it is quadratic:

1. Undo recording. Every ``file.remove`` inside a transaction serialises every entity that references the
   removed one, in full. The storey's IfcRelContainedInSpatialStructure lists all 3,106 elements, so it was
   written into the undo record once per deleted element (about 3,000 references each time).
2. ``remove_product`` asks ``len(rel.RelatedElements) == 1`` of that same containment relationship for
   every element, which builds a Python object for each of the 3,106 members, and the C++ removal edits
   the long list once per element.
3. Blender side: each wall with openings was re-cut once per opening, also when the wall itself was being
   deleted, and every ``bpy.data.objects.remove`` / ``meshes.remove`` remaps users across the whole file.

What this module does while the delete loop runs (``begin`` / ``end``, called by the operator), without
changing what is deleted or how:

1. The undo record keeps each referencing entity once per delete: the first time one of the entities it
   references is deleted. Undo restores it there, which is exactly its state before the delete began
   (later deletions are undone before it, so the full list comes back). Undo and redo stay exact; see the
   tests in BIM/.tmp/features/bulk-delete.
2. Elements about to be deleted are taken out of their containment and type relationships in one edit
   per relationship before the loop (one undo record each; a type with 2,000 occurrences had the same
   quadratic cost through ``unassign_type``). When every member goes, one stays as the anchor,
   so its own removal deletes the relationship exactly as before. Anything that was taken out but is not
   deleted after all (an element the delete refuses, or an error) is put back in its original place at the
   end, so nothing is ever left without a container.
3. Hosts are re-cut once, at the end, and only if they still exist (``Geometry.batch_host_recut``), and
   deleted objects and meshes are removed together with one ``bpy.data.batch_remove``.

The IFC result is the same as the one-at-a-time path (compared entity by entity in the tests).
"""

from __future__ import annotations

import functools
import types
from contextlib import ExitStack
from typing import Optional

import bpy
import ifcopenshell
import ifcopenshell.api.owner
import ifcopenshell.api.spatial
import ifcopenshell.guid
import ifcopenshell.util.element

import bonsai.tool as tool

_session: Optional[_Session] = None


def _alive(ifc_file: ifcopenshell.file, element: ifcopenshell.entity_instance) -> bool:
    try:
        return ifc_file.by_id(element.id()) == element
    except RuntimeError:
        return False


# ---------------------------------------------------------------------------
# 1. Undo record: each referencing entity once per delete
# ---------------------------------------------------------------------------


def _store_delete_once(self, element: ifcopenshell.entity_instance) -> None:
    """Replacement for ``Transaction.store_delete`` on one transaction instance.

    Same record as upstream, except that an inverse already recorded by an earlier deletion of this
    bulk delete is not recorded again. Batched removal (``file.batch()``, used by remove_deep2) keeps
    upstream's own once-per-batch bookkeeping.
    """
    if self.is_batched:
        return type(self).store_delete(self, element)
    recorded = self._fork_recorded_inverses
    inverses = {}
    for inverse in self.file.get_inverse(element):
        inverse_id = inverse.id()
        if inverse_id in recorded:
            continue
        recorded.add(inverse_id)
        inverses[inverse_id] = self.get_entity_references(inverse)
    self.operations.append({"action": "delete", "inverses": inverses, "value": self.serialise_entity_instance(element)})


# ---------------------------------------------------------------------------
# The session
# ---------------------------------------------------------------------------


class _Session:
    def __init__(self, ifc_file: ifcopenshell.file):
        self.file = ifc_file
        self.stack = ExitStack()
        self.transaction = None
        self.owner = None
        # (relationship, its structure, members before, ids taken out)
        self.detached: list[tuple] = []

    # -- undo record ---------------------------------------------------------
    def install_undo_dedup(self) -> None:
        transaction = self.file.transaction
        if transaction is None or "store_delete" in vars(transaction):
            return
        transaction._fork_recorded_inverses = set()
        transaction.store_delete = types.MethodType(_store_delete_once, transaction)
        self.transaction = transaction

    def remove_undo_dedup(self) -> None:
        if self.transaction is not None:
            vars(self.transaction).pop("store_delete", None)
            vars(self.transaction).pop("_fork_recorded_inverses", None)
            self.transaction = None

    # -- containment and type: long shared lists ----------------------------
    # (relationship class, list attribute, owner attribute, how an element reaches it)
    LISTS = (
        ("IfcRelContainedInSpatialStructure", "RelatedElements", "RelatingStructure", "ContainedInStructure"),
        ("IfcRelDefinesByType", "RelatedObjects", "RelatingType", "IsTypedBy"),
    )

    def _rels_of(self, element: ifcopenshell.entity_instance, rel_class: str, inverse: str) -> list:
        if rel_class == "IfcRelDefinesByType" and self.file.schema == "IFC2X3":
            inverse = "IsDefinedBy"  # IFC2X3 has no IsTypedBy
        return [r for r in (getattr(element, inverse, ()) or ()) if r.is_a(rel_class)]

    def detach_lists(self, elements: list[ifcopenshell.entity_instance], being_deleted_ids: set[int]) -> None:
        """Take the elements out of their containment and type relationships, one edit per relationship.

        elements: in the order the delete loop will remove them.
        being_deleted_ids: every element the delete was asked to remove, also those not detached (a type
        or a storey selected with its elements): their relationships are left to the normal path."""
        ids = {e.id() for e in elements}
        order = {e.id(): i for i, e in enumerate(elements)}
        for rel_class, attribute, owner_attribute, inverse in self.LISTS:
            rels: dict[int, ifcopenshell.entity_instance] = {}
            for element in elements:
                for rel in self._rels_of(element, rel_class, inverse):
                    rels[rel.id()] = rel
            for rel in rels.values():
                owner = getattr(rel, owner_attribute)
                if owner is not None and (owner.id() in ids or owner.id() in being_deleted_ids):
                    # The structure or type itself goes; remove_product handles the relationship. (Review
                    # 2026-12-16: the type is never in `ids`, so a type deleted with some of its occurrences
                    # gave a different result from the one-at-a-time path.)
                    continue
                members = list(getattr(rel, attribute))
                if len(members) < 3:
                    continue  # nothing to gain
                remaining = [m for m in members if m.id() not in ids]
                taken = {m.id() for m in members} - {m.id() for m in remaining}
                if not remaining:
                    # Keep one member as the anchor: its own removal then deletes the relationship (and its
                    # owner history) exactly as the one-at-a-time path does for the last member. The anchor
                    # is the member the loop removes last, so the relationship outlives every other member.
                    anchor = max(members, key=lambda m: order[m.id()])
                    remaining = [anchor]
                    taken.discard(anchor.id())
                if not taken:
                    continue
                setattr(rel, attribute, remaining)
                if rel_class == "IfcRelDefinesByType":
                    # unassign_type marks the relationship modified (when the project tracks owner history)
                    ifcopenshell.api.owner.update_owner_history(self.file, element=rel)
                self.detached.append((rel_class, attribute, rel, owner, members, taken))

    def reattach_survivors(self) -> None:
        """Put back what was taken out but not deleted, at its original place in the list."""
        detached, self.detached = self.detached, []
        for rel_class, attribute, rel, owner, members, taken in detached:
            survivors = [m for m in members if m.id() in taken and _alive(self.file, m)]
            if not survivors:
                continue
            if _alive(self.file, rel):
                current = list(getattr(rel, attribute))
                current_ids = {m.id() for m in current}
                survivor_ids = {m.id() for m in survivors}
                member_ids = {m.id() for m in members}
                new = [m for m in members if (m.id() in current_ids or m.id() in survivor_ids) and _alive(self.file, m)]
                new += [m for m in current if m.id() not in member_ids]
                setattr(rel, attribute, new)
            elif owner is not None and _alive(self.file, owner):
                # The relationship went with its anchor: relate the survivors to their structure or type again.
                if rel_class == "IfcRelContainedInSpatialStructure":
                    ifcopenshell.api.spatial.assign_container(self.file, products=survivors, relating_structure=owner)
                else:
                    self.file.create_entity(
                        rel_class,
                        GlobalId=ifcopenshell.guid.new(),
                        OwnerHistory=ifcopenshell.api.owner.create_owner_history(self.file),
                        RelatedObjects=survivors,
                        RelatingType=owner,
                    )
            else:
                print(f"Bulk delete: {len(survivors)} kept element(s) lost their {owner_attribute_label(rel_class)}.")

    # -- Blender objects -----------------------------------------------------
    def begin_deferred_removal(self) -> None:
        tool.Geometry._deferred_object_deletes = []

    def flush_deferred_removal(self) -> None:
        pending, tool.Geometry._deferred_object_deletes = tool.Geometry._deferred_object_deletes, None
        if not pending:
            return
        alive = []
        seen = set()
        for data_block in pending:
            if not tool.Blender.is_valid_data_block(data_block):
                continue
            key = (type(data_block).__name__, data_block.as_pointer())
            if key in seen:
                continue
            seen.add(key)
            alive.append(data_block)
        if alive:
            bpy.data.batch_remove(alive)


def owner_attribute_label(rel_class: str) -> str:
    return "container" if rel_class == "IfcRelContainedInSpatialStructure" else "type"


def _eligible_for_detach(obj: bpy.types.Object, element: ifcopenshell.entity_instance) -> bool:
    """Elements the delete loop will remove. Mirrors the loop's own refusals (locked, part of an array,
    reference annotation), so a refused element keeps its place; anything else that survives is put back."""
    if not element.is_a("IfcElement") or element.is_a("IfcFeatureElement"):
        return False
    if tool.Blender.get_object_bim_props(obj).collection:
        return False  # aggregates move their collection to their container on delete; leave them alone
    if tool.Geometry.is_locked(element):
        return False
    if ifcopenshell.util.element.get_pset(element, "BBIM_Array"):
        return False
    if tool.Drawing.is_auto_annotation(element):
        return False
    return True


def begin(owner, objects: list[bpy.types.Object], being_deleted_ids: set[int]) -> None:
    """Start a bulk delete. Call right before the delete loop; ``end(owner)`` (or the decorator) finishes it.

    A delete nested inside another one (an operator calling IFC Delete while a session is open) joins the
    open session instead of starting its own.
    """
    global _session
    if _session is not None or (ifc_file := tool.Ifc.get()) is None:
        return
    session = _Session(ifc_file)
    session.owner = owner
    _session = session
    session.install_undo_dedup()
    session.stack.enter_context(tool.Geometry.batch_host_recut())
    session.begin_deferred_removal()
    elements = []
    for obj in objects:
        if not tool.Blender.is_valid_data_block(obj):
            continue
        element = tool.Ifc.get_entity(obj)
        if element is not None and element.id() in being_deleted_ids and _eligible_for_detach(obj, element):
            elements.append(element)
    session.detach_lists(elements, being_deleted_ids)


def end(owner) -> None:
    """Finish the bulk delete ``owner`` started: re-cut surviving hosts once, remove objects together,
    restore containment of anything that was not deleted. Safe to call more than once."""
    global _session
    if _session is None or _session.owner is not owner:
        return
    session, _session = _session, None
    try:
        try:
            session.stack.close()  # drains the host re-cut batch and its deferred meshes
        finally:
            session.flush_deferred_removal()
    finally:
        try:
            session.reattach_survivors()
        finally:
            session.remove_undo_dedup()


def finishes_session(method):
    """Decorator for the operator's ``_execute``: always ends a session it started, also on errors."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        finally:
            end(self)

    return wrapper
