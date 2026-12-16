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

"""Blocks part 2 (fork, 2026-12-16): add/remove elements during Edit Block, leave an element out of
one copy and bring it back, and managing blocks (select every copy, count, rename, duplicate,
make one copy its own block).

Every operator here that changes the model is a Bonsai IFC operator: one undo step.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import bpy
from mathutils import Matrix

import bonsai.tool as tool
from bonsai.bim.module.block import guard, ifc_store
from bonsai.bim.module.block import members as block_members
from bonsai.bim.module.block import mirror as block_mirror
from bonsai.bim.module.block import operator as block_operator


def _names(objs, limit: int = 5) -> str:
    names = [o.name for o in objs]
    return ", ".join(names[:limit]) + (" ..." if len(names) > limit else "")


def _can_join(obj: bpy.types.Object) -> str | None:
    """None if obj can become a block element, else the reason it cannot."""
    if obj.library is not None:
        return "is part of a linked model"
    element = tool.Ifc.get_entity(obj)
    if element is None:
        return "is not an IFC element"
    if element.is_a("IfcSpace"):
        return None
    if not element.is_a("IfcElement") or element.is_a("IfcFeatureElement"):
        return "is not a building element or room"
    if obj.get("bim_block_role"):
        return "is already in a block"
    return None


def _unique_name(base: str) -> str:
    props = bpy.context.scene.BIMBlockProperties
    existing = {b.name for b in props.block_definitions}
    i = 2
    while f"{base} {i}" in existing:
        i += 1
    return f"{base} {i}"


def _check_new_name(operator: bpy.types.Operator, name: str) -> str | None:
    name = name.strip()
    if not name:
        operator.report({"ERROR"}, "Give the block a name.")
        return None
    if any(b.name == name for b in bpy.context.scene.BIMBlockProperties.block_definitions):
        operator.report({"ERROR"}, f"A block named '{name}' already exists.")
        return None
    return name


def _block_is_edited(block_name: str) -> bool:
    edited = guard.edited_anchor()
    return edited is not None and edited.get("bim_block") == block_name


# ---------------------------------------------------------------------------------------------
# Counting (cached: the panel draws often, and finding copies means a scan of all objects)
# ---------------------------------------------------------------------------------------------

_count_cache: dict = {"key": None, "counts": {}}


def copy_counts() -> dict[str, int]:
    """Block name -> number of placed copies (not counting the original)."""
    key = (len(bpy.data.objects), ifc_store.generation())
    if _count_cache["key"] != key:
        counts: dict[str, int] = {}
        for obj in ifc_store.local_objects():
            if obj.get("bim_block_role") == "instance":
                name = obj.get("bim_block") or ""
                counts[name] = counts.get(name, 0) + 1
        _count_cache["key"] = key
        _count_cache["counts"] = counts
    return _count_cache["counts"]


# ---------------------------------------------------------------------------------------------
# Adding and removing elements during Edit Block
# ---------------------------------------------------------------------------------------------


class AddToBlock(bpy.types.Operator, tool.Ifc.Operator):
    """Add the selected elements to the block being edited. When you click Finish Editing Block they
    are added to every copy"""

    bl_idname = "bim.add_to_block"
    bl_label = "Add Selected to Block"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not context.scene.BIMBlockProperties.is_editing:
            cls.poll_message_set("Click Edit Block on a copy first: elements are added while you edit a block.")
            return False
        return True

    def _execute(self, context):
        anchor = guard.edited_anchor()
        if anchor is None:
            self.report({"ERROR"}, "The block copy being edited was not found.")
            return {"CANCELLED"}
        is_definition = anchor.get("bim_block_role") == "definition_anchor"
        members = guard.copy_elements(anchor)
        member_set = set(members)
        added: list[bpy.types.Object] = []
        refused: dict[str, list[str]] = {}
        for obj in context.selected_objects:
            if obj in member_set:
                continue
            reason = _can_join(obj)
            if reason:
                refused.setdefault(reason, []).append(obj.name)
                continue
            added.append(obj)
        # A door or window goes with its wall.
        fillings = block_members.untagged_hosted_fillings(added)
        orphans = [
            o
            for o in added
            if (host := block_members.get_host(tool.Ifc.get_entity(o))) is not None
            and tool.Ifc.get_object(host) not in member_set | set(added)
        ]
        for obj in added + fillings:
            block_operator._strip_block_tags(obj)
            if "bim_block_removed" in obj:
                del obj["bim_block_removed"]
            obj["bim_block"] = anchor.get("bim_block")
            if is_definition:
                obj["bim_block_role"] = "definition"
                block_operator._definition_key(obj)
            else:
                obj["bim_block_role"] = "member"
                obj["bim_block_id"] = anchor.get("bim_block_id")
        for reason, names in refused.items():
            self.report({"WARNING"}, f"Not added, {len(names)} object(s) {reason}: " + ", ".join(names[:5]))
        if not added:
            self.report({"ERROR"}, "Select one or more elements that are not in a block yet.")
            return {"CANCELLED"}
        if orphans:
            self.report(
                {"WARNING"},
                f"{len(orphans)} door(s)/window(s) sit in a wall outside the block; their copies will not cut a hole: "
                + _names(orphans),
            )
        ifc_store.write_blocks()
        extra = f" (and {len(fillings)} door(s)/window(s) in them)" if fillings else ""
        self.report(
            {"INFO"},
            f"Added {len(added)} element(s){extra} to block '{anchor.get('bim_block')}'. Every copy gets them when "
            "you click Finish Editing Block.",
        )
        return {"FINISHED"}


class RemoveFromBlock(bpy.types.Operator, tool.Ifc.Operator):
    """Take the selected elements out of the block being edited. They stay here as ordinary elements;
    when you click Finish Editing Block they are deleted from every other copy"""

    bl_idname = "bim.remove_from_block"
    bl_label = "Remove Selected from Block"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not context.scene.BIMBlockProperties.is_editing:
            cls.poll_message_set("Click Edit Block on a copy first: elements are removed while you edit a block.")
            return False
        return True

    def _execute(self, context):
        anchor = guard.edited_anchor()
        if anchor is None:
            self.report({"ERROR"}, "The block copy being edited was not found.")
            return {"CANCELLED"}
        members = guard.copy_elements(anchor)
        member_set = set(members)
        chosen = [o for o in context.selected_objects if o in member_set]
        if not chosen:
            self.report({"ERROR"}, "Select elements of the block you are editing.")
            return {"CANCELLED"}
        # Doors and windows in a removed wall go with it.
        chosen_elements = {tool.Ifc.get_entity(o) for o in chosen}
        fillings = [
            o for o in members if o not in chosen and block_members.get_host(tool.Ifc.get_entity(o)) in chosen_elements
        ]
        removing = chosen + fillings
        if len(removing) >= len(members):
            self.report(
                {"ERROR"},
                "A block needs at least one element. To get rid of the whole block, use Remove Block.",
            )
            return {"CANCELLED"}
        for obj in removing:
            block_operator._strip_block_tags(obj)
            if "bim_block_member_key" in obj:
                del obj["bim_block_member_key"]
            obj["bim_block_removed"] = True  # not taken back in as "drawn during the edit"
            guard.lock(obj, False)
        ifc_store.write_blocks()
        extra = f" (and {len(fillings)} door(s)/window(s) in them)" if fillings else ""
        self.report(
            {"INFO"},
            f"Took {len(chosen)} element(s){extra} out of block '{anchor.get('bim_block')}'. They stay here as "
            "ordinary elements; Finish Editing Block deletes them from the other copies.",
        )
        return {"FINISHED"}


# ---------------------------------------------------------------------------------------------
# Exclude from one copy / restore
# ---------------------------------------------------------------------------------------------


class ExcludeFromBlockCopy(bpy.types.Operator, tool.Ifc.Operator):
    """Leave the selected elements out of this copy only (they are deleted here). The other copies
    keep them, later changes to the block do not bring them back, and Restore Excluded Elements does"""

    bl_idname = "bim.exclude_from_block_copy"
    bl_label = "Exclude from This Copy"
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        block_operator._repair_block_identities(self)
        by_anchor: dict[bpy.types.Object, list[bpy.types.Object]] = {}
        originals = []
        for obj in context.selected_objects:
            if obj.get("bim_block_role") not in guard.ELEMENT_ROLES:
                continue
            anchor = guard.copy_anchor(obj)
            if anchor is None or guard.is_being_edited(anchor):
                continue
            if anchor.get("bim_block_role") == "definition_anchor":
                originals.append(obj)
                continue
            by_anchor.setdefault(anchor, []).append(obj)
        if originals:
            self.report(
                {"WARNING"},
                f"{len(originals)} selected element(s) are in the block's original copy, which every copy is made "
                "from. Nothing can be left out of it: use Edit Block to remove an element from every copy, or "
                "Make Copy Unique.",
            )
        if not by_anchor:
            self.report(
                {"ERROR"},
                "Select the element(s) to leave out of a placed copy. A click selects the whole copy; click the "
                "element again to pick it alone.",
            )
            return {"CANCELLED"}

        total: list[str] = []
        for anchor, chosen in by_anchor.items():
            members = guard.children_elements(anchor)
            chosen_elements = {tool.Ifc.get_entity(o) for o in chosen}
            fillings = [
                o
                for o in members
                if o not in chosen and block_members.get_host(tool.Ifc.get_entity(o)) in chosen_elements
            ]
            leaving = chosen + fillings
            if len(leaving) >= len(members):
                self.report(
                    {"ERROR"},
                    f"That would leave the copy of '{anchor.get('bim_block')}' empty. To delete the whole copy, "
                    "select it and press Delete.",
                )
                continue
            keys = [o.get("bim_block_key") for o in leaving if o.get("bim_block_key")]
            # Doors/windows first, so a wall is not deleted under them.
            leaving.sort(key=lambda o: 0 if getattr(tool.Ifc.get_entity(o), "FillsVoids", None) else 1)
            for obj in leaving:
                total.append(block_operator._element_label(tool.Ifc.get_entity(obj), obj))
                if tool.Ifc.get_entity(obj) is not None:
                    tool.Geometry.delete_ifc_object(obj)
                else:
                    bpy.data.objects.remove(obj, do_unlink=True)
            guard.set_excluded_keys(anchor, guard.excluded_keys(anchor) + keys)
        if not total:
            return {"CANCELLED"}
        ifc_store.write_blocks()
        self.report(
            {"INFO"},
            f"Left {len(total)} element(s) out of this copy: "
            + ", ".join(total[:5])
            + (" ..." if len(total) > 5 else "")
            + ". The other copies keep them; Restore Excluded Elements brings them back.",
        )
        return {"FINISHED"}


class RestoreBlockCopy(bpy.types.Operator, tool.Ifc.Operator):
    """Bring back the elements left out of this copy (Exclude from This Copy), as they are in the
    block's original now"""

    bl_idname = "bim.restore_block_copy"
    bl_label = "Restore Excluded Elements"
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        block_operator._repair_block_identities(self)
        anchor = block_operator._anchor_from_context(context)
        if anchor is None or anchor.get("bim_block_role") != "instance":
            self.report({"ERROR"}, "Select a placed block copy (its origin or one of its elements).")
            return {"CANCELLED"}
        if guard.is_being_edited(anchor):
            self.report({"ERROR"}, "Finish editing this copy first.")
            return {"CANCELLED"}
        keys = guard.excluded_keys(anchor)
        if not keys:
            self.report({"INFO"}, "Nothing is left out of this copy.")
            return {"FINISHED"}
        block_name = anchor.get("bim_block")
        def_anchor = block_operator._get_definition_anchor(block_name)
        if def_anchor is None or guard.is_being_edited(def_anchor):
            self.report({"ERROR"}, f"Finish editing block '{block_name}' first.")
            return {"CANCELLED"}
        def_by_key = block_operator._objects_by_key(def_anchor)
        sources = [def_by_key[k] for k in keys if k in def_by_key]
        not_loaded = [k for k in keys if k not in def_by_key and k in block_operator._protected_keys(def_anchor)]
        gone = [k for k in keys if k not in def_by_key and k not in not_loaded]
        if not sources:
            guard.set_excluded_keys(anchor, not_loaded)
            ifc_store.write_blocks()
            self.report({"WARNING"}, "The elements left out of this copy are no longer in the block.")
            return {"FINISHED"}

        mirrored = bool(block_mirror.mirror_axes(anchor))
        if mirrored:
            block_mirror.unmirror(anchor)
        copies, skipped = block_operator._copy_members_into(context, sources, def_anchor, anchor)
        # A restored wall gets the original's wall joins with the copy's other walls (Bonsai's
        # duplicate keeps only joins between walls copied together; review 2026-12-16). Walls whose
        # joins changed are regenerated; in a mirrored copy remirror() regenerates every wall.
        target_by_key = block_operator._objects_by_key(anchor)
        joined = block_members.sync_path_joins(block_operator._objects_by_key(def_anchor), target_by_key)
        if not mirrored:
            for key in joined:
                obj = target_by_key.get(key)
                element = tool.Ifc.get_entity(obj) if obj else None
                if element is not None and block_mirror._is_layered_wall(element):
                    tool.Model.recreate_wall(element, obj)
        if mirrored:
            block_mirror.remirror(anchor)
        restored_keys = {block_operator._source_key(src) for src in copies}
        guard.set_excluded_keys(anchor, [k for k in keys if k not in restored_keys and k not in gone])
        context.view_layer.update()
        ifc_store.write_blocks(update_view_layer=False)
        self.report({"INFO"}, f"Restored {len(copies)} element(s) in this copy of '{block_name}'.")
        if skipped:
            self.report({"WARNING"}, f"{len(skipped)} element(s) could not be copied: " + _names(skipped))
        if not_loaded:
            self.report(
                {"WARNING"},
                f"{len(not_loaded)} element(s) are not loaded in the original (filtered load) and stay left out.",
            )
        return {"FINISHED"}


# ---------------------------------------------------------------------------------------------
# Managing blocks
# ---------------------------------------------------------------------------------------------


def _block_from_context(context: bpy.types.Context) -> str | None:
    obj = context.active_object
    if obj is not None and obj.get("bim_block") and obj.library is None:
        return obj.get("bim_block")
    active = context.scene.BIMBlockProperties.active_block
    return active.name if active else None


class SelectBlockCopies(bpy.types.Operator):
    """Select every copy of the block, the original included"""

    bl_idname = "bim.select_block_copies"
    bl_label = "Select All Copies"
    bl_options = {"REGISTER", "UNDO"}

    block_name: bpy.props.StringProperty(name="Block", default="")

    if TYPE_CHECKING:
        block_name: str

    def execute(self, context):
        block_name = self.block_name or _block_from_context(context)
        if not block_name:
            self.report({"ERROR"}, "Select a block in the list or an element of a block.")
            return {"CANCELLED"}
        anchors = [
            o
            for o in ifc_store.local_objects()
            if o.get("bim_block") == block_name and o.get("bim_block_role") in guard.ANCHOR_ROLES
        ]
        for obj in context.selected_objects:
            obj.select_set(False)
        for anchor in anchors:
            for obj in [anchor] + guard.copy_elements(anchor):
                try:
                    obj.select_set(True)
                except RuntimeError:
                    pass  # hidden or in an excluded collection
        definition = next((a for a in anchors if a.get("bim_block_role") == "definition_anchor"), None)
        if definition is not None:
            context.view_layer.objects.active = definition
        copies = len(anchors) - (1 if definition is not None else 0)
        self.report({"INFO"}, f"Block '{block_name}': selected the original and {copies} placed copies.")
        return {"FINISHED"}


class RenameBlock(bpy.types.Operator, tool.Ifc.Operator):
    """Rename the block. Every copy follows"""

    bl_idname = "bim.rename_block"
    bl_label = "Rename Block"
    bl_options = {"REGISTER", "UNDO"}

    new_name: bpy.props.StringProperty(name="New Name", default="")

    if TYPE_CHECKING:
        new_name: str

    def invoke(self, context, event):
        active = context.scene.BIMBlockProperties.active_block
        if not active:
            self.report({"ERROR"}, "Select a block in the list first.")
            return {"CANCELLED"}
        self.new_name = active.name
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop(self, "new_name", text="New Name")

    def _execute(self, context):
        props = context.scene.BIMBlockProperties
        active = props.active_block
        if not active:
            self.report({"ERROR"}, "Select a block in the list first.")
            return {"CANCELLED"}
        old = active.name
        if self.new_name.strip() == old:
            return {"FINISHED"}
        name = _check_new_name(self, self.new_name)
        if name is None:
            return {"CANCELLED"}
        if _block_is_edited(old):
            self.report({"ERROR"}, f"Finish editing block '{old}' before renaming it.")
            return {"CANCELLED"}
        count = 0
        for obj in ifc_store.local_objects():
            if obj.get("bim_block") != old:
                continue
            obj["bim_block"] = name
            if obj.get("bim_block_role") in guard.ANCHOR_ROLES:
                obj.name = f"Block: {name}"
                count += 1
        active.name = name
        ifc_store.write_blocks()
        self.report({"INFO"}, f"Renamed block '{old}' to '{name}' (the original and {count - 1} copies).")
        return {"FINISHED"}


class DuplicateBlock(bpy.types.Operator, tool.Ifc.Operator):
    """Make a new block from this one: a copy of its original is placed at the 3D cursor as the new
    block's original. Change it with Edit Block; the old block and its copies stay as they are"""

    bl_idname = "bim.duplicate_block"
    bl_label = "Duplicate Block"
    bl_options = {"REGISTER", "UNDO"}

    new_name: bpy.props.StringProperty(name="New Name", default="")

    if TYPE_CHECKING:
        new_name: str

    def invoke(self, context, event):
        active = context.scene.BIMBlockProperties.active_block
        if not active:
            self.report({"ERROR"}, "Select a block in the list first.")
            return {"CANCELLED"}
        self.new_name = _unique_name(active.name)
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop(self, "new_name", text="New Block Name")
        self.layout.label(text="The new block's original is placed at the 3D cursor.")

    def _execute(self, context):
        block_operator._repair_block_identities(self)
        props = context.scene.BIMBlockProperties
        active = props.active_block
        if not active:
            self.report({"ERROR"}, "Select a block in the list first.")
            return {"CANCELLED"}
        old = active.name
        name = _check_new_name(self, self.new_name or _unique_name(old))
        if name is None:
            return {"CANCELLED"}
        def_anchor = block_operator._get_definition_anchor(old)
        if def_anchor is None:
            self.report({"ERROR"}, f"Block '{old}' has no original to copy.")
            return {"CANCELLED"}
        if _block_is_edited(old):
            self.report({"ERROR"}, f"Finish editing block '{old}' first.")
            return {"CANCELLED"}
        def_objects = block_operator._get_definition_objects(old)
        if not def_objects:
            self.report({"ERROR"}, f"Block '{old}' has no elements.")
            return {"CANCELLED"}
        rotation = def_anchor.matrix_world.to_3x3().normalized().to_4x4()
        anchor = bpy.data.objects.new(f"Block: {name}", None)
        anchor.empty_display_type = "PLAIN_AXES"
        anchor.empty_display_size = 0.5
        anchor.matrix_world = Matrix.Translation(context.scene.cursor.location) @ rotation
        anchor["bim_block"] = name
        anchor["bim_block_role"] = "definition_anchor"
        context.collection.objects.link(anchor)
        context.view_layer.update()
        copies, skipped = block_operator._copy_members_into(context, def_objects, def_anchor, anchor)
        if not copies:
            bpy.data.objects.remove(anchor, do_unlink=True)
            self.report({"ERROR"}, "None of the block's elements could be copied.")
            return {"CANCELLED"}
        entry = props.block_definitions.add()
        entry.name = name
        props.active_block_index = len(props.block_definitions) - 1
        ifc_store.write_blocks(update_view_layer=False)
        self.report(
            {"INFO"},
            f"Made block '{name}' from '{old}': its original ({len(copies)} new elements) is at the 3D cursor. "
            "Change it with Edit Block.",
        )
        if skipped:
            self.report({"WARNING"}, f"{len(skipped)} element(s) could not be copied: " + _names(skipped))
        return {"FINISHED"}


class MakeBlockCopyUnique(bpy.types.Operator, tool.Ifc.Operator):
    """Make this copy its own block. Its elements stay where they are (same IDs); later changes to
    the old block no longer reach it"""

    bl_idname = "bim.make_block_copy_unique"
    bl_label = "Make Copy Unique"
    bl_options = {"REGISTER", "UNDO"}

    new_name: bpy.props.StringProperty(name="New Name", default="")

    if TYPE_CHECKING:
        new_name: str

    def invoke(self, context, event):
        anchor = block_operator._anchor_from_context(context)
        if anchor is None or anchor.get("bim_block_role") != "instance":
            self.report({"ERROR"}, "Select a placed block copy (its origin or one of its elements).")
            return {"CANCELLED"}
        self.new_name = _unique_name(anchor.get("bim_block") or "Block")
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop(self, "new_name", text="New Block Name")

    def _execute(self, context):
        block_operator._repair_block_identities(self)
        props = context.scene.BIMBlockProperties
        anchor = block_operator._anchor_from_context(context)
        if anchor is None or anchor.get("bim_block_role") != "instance":
            self.report({"ERROR"}, "Select a placed block copy (its origin or one of its elements).")
            return {"CANCELLED"}
        if guard.is_being_edited(anchor):
            self.report({"ERROR"}, "Finish editing this copy first.")
            return {"CANCELLED"}
        old = anchor.get("bim_block") or ""
        name = _check_new_name(self, self.new_name or _unique_name(old))
        if name is None:
            return {"CANCELLED"}
        members = guard.copy_elements(anchor)
        # The copy's IFC group (and its members' records) goes; write_blocks makes the new block's.
        ifc_store.remove_instance_group(anchor.get("bim_block_id") or "")
        for key in ("bim_block_id", "bim_block_mirrored_x", "bim_block_mirrored_y", "bim_block_excluded"):
            if key in anchor:
                del anchor[key]
        anchor["bim_block"] = name
        anchor["bim_block_role"] = "definition_anchor"
        anchor.name = f"Block: {name}"
        for obj in members:
            for key in ("bim_block_id", "bim_block_key", "bim_block_member_key"):
                if key in obj:
                    del obj[key]
            obj["bim_block"] = name
            obj["bim_block_role"] = "definition"
            block_operator._definition_key(obj)
            guard.lock(obj, True)
        entry = props.block_definitions.add()
        entry.name = name
        props.active_block_index = len(props.block_definitions) - 1
        ifc_store.write_blocks()
        self.report(
            {"INFO"},
            f"This copy is now block '{name}' ({len(members)} elements, same IDs). Changes to '{old}' no longer "
            "reach it.",
        )
        return {"FINISHED"}
