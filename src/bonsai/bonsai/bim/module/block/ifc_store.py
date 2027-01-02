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

"""Blocks stored in the IFC (diana-bonsai-fork, 2026-12-15).

A block used to live only in the .blend (anchor empties and custom properties), so it was
lost when the IFC was opened without the .blend. The IFC now carries the block structure,
the way Revit exports model groups:

- every block definition is an IfcGroup with ObjectType "BBIM_BlockDefinition", Name = the
  block name, its definition elements assigned to it, and a pset BBIM_BlockDefinition with the
  block origin ("Transform": 4x4 matrix, JSON, metres, project coordinates);
- every placed instance is an IfcGroup with ObjectType "BBIM_BlockInstance", Name = the block
  name, its member elements assigned to it, and a pset BBIM_BlockInstance with the definition
  group's GlobalId ("Definition"), the instance origin ("Transform"), the mirror state
  ("MirroredX", "MirroredY") and "IsEditing" (the instance was in Edit Block mode at save);
- a copy that lies in another one (block/nested.py) has its group assigned to that one's group, and a "NestKey" in its
  pset: which of the copies in the block it is, the same in every copy of the outer block;
- every instance member has a pset BBIM_BlockMember whose "DefinitionElement" is the GlobalId
  of the definition element it is a copy of. That is the stable key Sync matches on.

The members stay ordinary elements contained in their storey (no IfcElementAssembly, no change
to IfcRelContainedInSpatialStructure), so any IFC reader sees normal walls, doors etc., plus
groups. The Blender side is unchanged: anchors, parenting and the bim_block_* tags; an
instance's bim_block_id is its group's GlobalId.

write_blocks() makes the IFC match the Blender tags. It is idempotent and only writes what
differs; every block operator calls it inside its IFC transaction (so Ctrl+Z covers it), and
so does Save IFC. rebuild_from_ifc() does the opposite when a project is opened.
"""

from __future__ import annotations

import json
from typing import Optional

import bpy
import ifcopenshell
import ifcopenshell.api
import ifcopenshell.util.element
import ifcopenshell.util.geolocation
import ifcopenshell.util.unit
import numpy as np
from mathutils import Matrix

import bonsai.tool as tool

DEFINITION_TYPE = "BBIM_BlockDefinition"
INSTANCE_TYPE = "BBIM_BlockInstance"
DEFINITION_PSET = "BBIM_BlockDefinition"
INSTANCE_PSET = "BBIM_BlockInstance"
MEMBER_PSET = "BBIM_BlockMember"
BLOCK_PSETS = (DEFINITION_PSET, INSTANCE_PSET, MEMBER_PSET)
# Pset values stored as IfcText (IfcLabel is limited to 255 characters).
TEXT_VALUES = ("Transform", "Excluded")
DEFINITION_EDIT_PREFIX = "definition:"  # same as guard.DEFINITION_EDIT_PREFIX

# Bumped by every write_blocks(): lets the UI cache block counts.
_generation = [0]


def generation() -> int:
    return _generation[0]


# ---------------------------------------------------------------------------------------------
# Matrices: Blender world <-> IFC project coordinates (metres), as tool.Surveyor does for
# element placements, so a project with a false origin (Blender offset) round-trips.
# ---------------------------------------------------------------------------------------------


def _blender_to_ifc_matrix(matrix: Matrix) -> np.ndarray:
    result = np.array(matrix, dtype=np.float64)
    props = tool.Georeference.get_georeference_props()
    if props.has_blender_offset:
        unit_scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
        result = np.array(
            ifcopenshell.util.geolocation.local2global(
                result,
                float(props.blender_offset_x) * unit_scale,
                float(props.blender_offset_y) * unit_scale,
                float(props.blender_offset_z) * unit_scale,
                float(props.blender_x_axis_abscissa),
                float(props.blender_x_axis_ordinate),
            )
        )
    return result


def _ifc_to_blender_matrix(matrix: np.ndarray) -> Matrix:
    props = tool.Georeference.get_georeference_props()
    if props.has_blender_offset:
        unit_scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
        matrix = ifcopenshell.util.geolocation.global2local(
            np.array(matrix, dtype=np.float64),
            float(props.blender_offset_x) * unit_scale,
            float(props.blender_offset_y) * unit_scale,
            float(props.blender_offset_z) * unit_scale,
            float(props.blender_x_axis_abscissa),
            float(props.blender_x_axis_ordinate),
        )
    return Matrix(np.array(matrix).tolist())


def _encode_matrix(matrix: np.ndarray) -> str:
    return json.dumps([[round(float(v), 9) for v in row] for row in matrix])


def _decode_matrix(text) -> Optional[np.ndarray]:
    try:
        matrix = np.array(json.loads(text), dtype=np.float64)
    except Exception:
        return None
    return matrix if matrix.shape == (4, 4) else None


def block_element(obj: bpy.types.Object) -> Optional[ifcopenshell.entity_instance]:
    """The IFC element of a block object, or None.

    Only products count. A Blender object whose IFC id is stale (a .blend saved after the IFC,
    so its element was never written) can point at whatever entity now has that id, even a
    group or pset this module just created; that must never become a block member.
    """
    element = tool.Ifc.get_entity(obj)
    if element is None or not element.is_a("IfcProduct"):
        return None
    return element


def local_objects() -> list[bpy.types.Object]:
    """Objects of this file only. Linked models (other IFCs, loaded as Blender libraries) can
    contain blocks of their own, with the same tags; those are read-only and not ours."""
    return [o for o in bpy.data.objects if o.library is None]


# ---------------------------------------------------------------------------------------------
# IFC helpers
# ---------------------------------------------------------------------------------------------


def _by_guid(ifc: ifcopenshell.file, guid) -> Optional[ifcopenshell.entity_instance]:
    if not guid or not isinstance(guid, str):
        return None
    try:
        return ifc.by_guid(guid)
    except Exception:
        return None


def _block_group(ifc: ifcopenshell.file, guid, object_type: str) -> Optional[ifcopenshell.entity_instance]:
    group = _by_guid(ifc, guid)
    if group is not None and group.is_a("IfcGroup") and group.ObjectType == object_type:
        return group
    return None


def get_block_groups(ifc: ifcopenshell.file, object_type: str) -> list[ifcopenshell.entity_instance]:
    return [g for g in ifc.by_type("IfcGroup") if g.ObjectType == object_type]


def _pset_values(element: ifcopenshell.entity_instance, name: str) -> dict:
    return ifcopenshell.util.element.get_pset(element, name, should_inherit=False) or {}


def nest_key(group: ifcopenshell.entity_instance) -> str:
    """Which copy in the block around it this is, "" for a group of something else."""
    name = {DEFINITION_TYPE: DEFINITION_PSET, INSTANCE_TYPE: INSTANCE_PSET}.get(group.ObjectType or "")
    return (_pset_values(group, name).get("NestKey") or "") if name else ""


def outer_group(group: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    """The group of the copy that this copy lies in."""
    for rel in group.HasAssignments or []:
        if rel.is_a("IfcRelAssignsToGroup") and rel.RelatingGroup.ObjectType in (DEFINITION_TYPE, INSTANCE_TYPE):
            return rel.RelatingGroup
    return None


def _put_in_groups(ifc: ifcopenshell.file, groups: dict[int, ifcopenshell.entity_instance], anchors: list) -> int:
    """Assign the group of every copy to the group of the copy it lies in. groups: by the origin's pointer."""
    from bonsai.bim.module.block import nested

    changes = 0
    for anchor in anchors:
        group, outer = groups.get(anchor.as_pointer()), nested.outer_of(anchor)
        if group is None:
            continue
        wanted, now = groups.get(outer.as_pointer()) if outer is not None else None, outer_group(group)
        if now != wanted:
            if now is not None:
                ifcopenshell.api.run("group.unassign_group", ifc, products=[group], group=now)
            if wanted is not None:
                ifcopenshell.api.run("group.assign_group", ifc, products=[group], group=wanted)
            changes += 1
        key = nested.key_of(anchor) if wanted is not None else ""
        if key or nest_key(group):
            pset = DEFINITION_PSET if group.ObjectType == DEFINITION_TYPE else INSTANCE_PSET
            changes += _edit_pset(ifc, group, pset, {"NestKey": key})
    return changes


def _edit_pset(ifc: ifcopenshell.file, element: ifcopenshell.entity_instance, name: str, values: dict) -> int:
    """Write values into the element's own pset `name`; only what differs. Returns 1 if written."""
    current = _pset_values(element, name)
    changed = {}
    for key, value in values.items():
        old = current.get(key)
        if key == "Transform":
            # Blender matrices are single precision: compare with a tolerance (10 micrometres),
            # or a reopened file would always look changed.
            old_matrix = _decode_matrix(old) if old else None
            new_matrix = _decode_matrix(value)
            if (
                old_matrix is not None
                and new_matrix is not None
                and np.allclose(old_matrix, new_matrix, rtol=1e-6, atol=1e-5)
            ):
                continue
            changed[key] = ifc.create_entity("IfcText", value)
        elif old != value:
            if isinstance(value, str):
                changed[key] = ifc.create_entity("IfcText" if key in TEXT_VALUES else "IfcLabel", value)
            else:
                changed[key] = value
    if not changed:
        return 0
    if current:
        pset = ifc.by_id(current["id"])
    else:
        pset = ifcopenshell.api.run("pset.add_pset", ifc, product=element, name=name)
    ifcopenshell.api.run("pset.edit_pset", ifc, pset=pset, properties=changed)
    return 1


def _remove_pset(ifc: ifcopenshell.file, element: ifcopenshell.entity_instance, name: str) -> None:
    current = _pset_values(element, name)
    if current:
        ifcopenshell.api.run("pset.remove_pset", ifc, product=element, pset=ifc.by_id(current["id"]))


def _sync_membership(
    ifc: ifcopenshell.file,
    group: ifcopenshell.entity_instance,
    desired: set[ifcopenshell.entity_instance],
    strip_member_pset: bool,
) -> int:
    """Make the group's elements the desired ones.

    An element that is in the group but has no Blender object is left alone: it may simply not
    be loaded (filtered load), and removing it would lose its membership on the next save.
    """
    current = set(ifcopenshell.util.element.get_grouped_by(group, is_recursive=False))
    changes = 0
    to_add = [e for e in desired if e not in current]
    if to_add:
        ifcopenshell.api.run("group.assign_group", ifc, products=to_add, group=group)
        changes += 1
    to_remove = [e for e in current - desired if tool.Ifc.get_object(e) is not None]
    if to_remove:
        ifcopenshell.api.run("group.unassign_group", ifc, products=to_remove, group=group)
        if strip_member_pset:
            for element in to_remove:
                _remove_pset(ifc, element, MEMBER_PSET)
        changes += 1
    return changes


def _new_group(ifc: ifcopenshell.file, name: str, object_type: str, description: str) -> ifcopenshell.entity_instance:
    group = ifcopenshell.api.run("group.add_group", ifc, name=name, description=description)
    ifcopenshell.api.run("group.edit_group", ifc, group=group, attributes={"ObjectType": object_type})
    return group


def remove_block_group(ifc: ifcopenshell.file, group: ifcopenshell.entity_instance) -> None:
    """Remove a block group and the member psets of its elements. The elements stay."""
    if group.ObjectType == INSTANCE_TYPE:
        for element in ifcopenshell.util.element.get_grouped_by(group, is_recursive=False):
            _remove_pset(ifc, element, MEMBER_PSET)
    ifcopenshell.api.run("group.remove_group", ifc, group=group)


def remove_instance_group(instance_id: str) -> bool:
    """Remove the IFC group of a dissolved instance. Returns True if one was removed."""
    ifc = tool.Ifc.get()
    if not ifc:
        return False
    group = _block_group(ifc, instance_id, INSTANCE_TYPE)
    if group is None:
        return False
    remove_block_group(ifc, group)
    return True


def remove_definition_groups(block_name: str, definition_anchor: Optional[bpy.types.Object]) -> int:
    """Remove a block's definition group and every instance group that refers to it.

    Instance groups whose members are not loaded in Blender (filtered load) are removed too, so
    no instance is left pointing at a deleted definition. Returns the number of groups removed.
    """
    ifc = tool.Ifc.get()
    if not ifc:
        return 0
    definitions = []
    if definition_anchor is not None:
        group = _block_group(ifc, definition_anchor.get("bim_block_group"), DEFINITION_TYPE)
        if group is not None:
            definitions.append(group)
    if not definitions:
        definitions = [g for g in get_block_groups(ifc, DEFINITION_TYPE) if g.Name == block_name]
    removed = 0
    for definition in definitions:
        guid = definition.GlobalId
        for group in get_block_groups(ifc, INSTANCE_TYPE):
            if _pset_values(group, INSTANCE_PSET).get("Definition") == guid:
                remove_block_group(ifc, group)
                removed += 1
        remove_block_group(ifc, definition)
        removed += 1
    return removed


# ---------------------------------------------------------------------------------------------
# Blender -> IFC
# ---------------------------------------------------------------------------------------------


def _block_props() -> Optional[bpy.types.PropertyGroup]:
    scene = bpy.context.scene
    return getattr(scene, "BIMBlockProperties", None) if scene else None


def write_blocks(update_view_layer: bool = True) -> int:
    """Make the IFC block groups match the Blender block tags. Returns the number of writes.

    Call it after _repair_block_identities() (duplicated ids must be split first). Groups whose
    block is not in Blender at all are left alone, except empty instance groups (all their
    elements were deleted), which are removed.
    """
    ifc = tool.Ifc.get()
    if not ifc:
        return 0
    _generation[0] += 1
    tagged = sorted((o for o in local_objects() if o.get("bim_block_role")), key=lambda o: o.name)
    if not tagged and not get_block_groups(ifc, INSTANCE_TYPE):
        return 0  # no blocks: keep load and save of large models free of this
    if update_view_layer and bpy.context.view_layer:
        bpy.context.view_layer.update()

    definition_anchors: dict[str, bpy.types.Object] = {}
    instance_anchors: list[bpy.types.Object] = []
    definition_objects: dict[str, list[bpy.types.Object]] = {}
    members_by_id: dict[str, list[bpy.types.Object]] = {}
    for obj in tagged:
        role = obj.get("bim_block_role")
        if role == "definition_anchor":
            definition_anchors.setdefault(obj.get("bim_block", ""), obj)
        elif role == "instance":
            instance_anchors.append(obj)
        elif role == "definition":
            definition_objects.setdefault(obj.get("bim_block", ""), []).append(obj)
        elif role == "member":
            members_by_id.setdefault(obj.get("bim_block_id", ""), []).append(obj)

    from bonsai.bim.module.block import nested

    tree = nested.Tree()
    groups: dict[int, ifcopenshell.entity_instance] = {}  # by the origin's pointer
    changes = 0
    claimed: set[ifcopenshell.entity_instance] = set()
    props = _block_props()

    # 1. Definition groups.
    definition_groups: dict[str, ifcopenshell.entity_instance] = {}
    unclaimed_definitions = get_block_groups(ifc, DEFINITION_TYPE)
    for name, anchor in definition_anchors.items():
        group = _block_group(ifc, anchor.get("bim_block_group"), DEFINITION_TYPE)
        if group is None or group in claimed:
            group = next((g for g in unclaimed_definitions if g.Name == name and g not in claimed), None)
        if group is None:
            group = _new_group(ifc, name, DEFINITION_TYPE, "Block definition")
            changes += 1
        claimed.add(group)
        definition_groups[name] = group
        groups[anchor.as_pointer()] = group
        if group.Name != name:
            ifcopenshell.api.run("group.edit_group", ifc, group=group, attributes={"Name": name})
            changes += 1
        if anchor.get("bim_block_group") != group.GlobalId:
            anchor["bim_block_group"] = group.GlobalId
        transform = _encode_matrix(_blender_to_ifc_matrix(anchor.matrix_world))
        values = {"Transform": transform}
        # The original being edited (Edit Block on it) is remembered like an edited copy. Written
        # only when true or already present, so files without it do not change on open.
        editing = props is not None and props.editing_instance_id == DEFINITION_EDIT_PREFIX + name
        now = _pset_values(group, DEFINITION_PSET)
        if editing or "IsEditing" in now:
            values["IsEditing"] = editing
        for axis in ("x", "y"):
            mirrored = bool(anchor.get(f"bim_block_mirrored_{axis}", False))
            if mirrored or f"Mirrored{axis.upper()}" in now:
                values[f"Mirrored{axis.upper()}"] = mirrored
        changes += _edit_pset(ifc, group, DEFINITION_PSET, values)
        desired = {e for o in definition_objects.get(name, []) if (e := block_element(o))}
        changes += _sync_membership(ifc, group, desired, strip_member_pset=False)
        for element in desired:
            # A definition element is never a member of an instance.
            if _pset_values(element, MEMBER_PSET):
                _remove_pset(ifc, element, MEMBER_PSET)
                changes += 1

    # 2. Instance groups. An instance's bim_block_id is its group's GlobalId; an anchor whose id
    #    is not (a new placement, a split duplicate, a block made before blocks were stored in the
    #    IFC) gets a new group, and its id is rewritten on the anchor and its members.
    for anchor in instance_anchors:
        name = anchor.get("bim_block", "")
        definition = definition_groups.get(name)
        if definition is None:
            continue  # no definition in this file: nothing to refer to
        old_id = anchor.get("bim_block_id", "")
        members = members_by_id.get(old_id, [])
        if not any(block_element(m) for m in members) and not tree.inner(anchor):
            # No element of this copy is in the IFC (all deleted, or a .blend newer than its
            # IFC): nothing to group. An existing group is left to step 3 (removed if empty).
            continue
        group = _block_group(ifc, old_id, INSTANCE_TYPE)
        if group is None or group in claimed:
            group = _new_group(ifc, name, INSTANCE_TYPE, "Block instance")
            changes += 1
        claimed.add(group)
        groups[anchor.as_pointer()] = group
        if group.Name != name:
            ifcopenshell.api.run("group.edit_group", ifc, group=group, attributes={"Name": name})
            changes += 1
        new_id = group.GlobalId
        if new_id != old_id:
            anchor["bim_block_id"] = new_id
            for member in members:
                member["bim_block_id"] = new_id
            members_by_id[new_id] = members
            if props is not None and props.editing_instance_id == old_id:
                props.editing_instance_id = new_id
        values = {
            "Definition": definition.GlobalId,
            "Transform": _encode_matrix(_blender_to_ifc_matrix(anchor.matrix_world)),
            "MirroredX": bool(anchor.get("bim_block_mirrored_x", False)),
            "MirroredY": bool(anchor.get("bim_block_mirrored_y", False)),
            "IsEditing": bool(props is not None and props.editing_instance_id == new_id),
        }
        # Keys of the elements left out of this copy (Exclude from This Copy), as JSON. Written only
        # when there are some or the value is already present, so older files do not change.
        excluded = anchor.get("bim_block_excluded") or ""
        if excluded == "[]":
            excluded = ""
        if excluded or _pset_values(group, INSTANCE_PSET).get("Excluded"):
            values["Excluded"] = excluded or "[]"
        changes += _edit_pset(ifc, group, INSTANCE_PSET, values)
        desired = set()
        for member in members:
            element = block_element(member)
            if not element:
                continue
            desired.add(element)
            key = member.get("bim_block_key")
            if key:
                changes += _edit_pset(ifc, element, MEMBER_PSET, {"DefinitionElement": key})
        changes += _sync_membership(ifc, group, desired, strip_member_pset=True)

    changes += _put_in_groups(ifc, groups, [*definition_anchors.values(), *instance_anchors])

    # Copies inherit their original's groups (root.copy_class): a placed copy lands in the
    # definition group, a Shift+D copy of a member in its instance group. _sync_membership above
    # takes them out again, because they have a Blender object but are not tagged for that group.

    # 3. Instance groups without an anchor are left alone (the block may not be loaded), unless
    #    every element of the instance was deleted: then the group is an empty leftover.
    for group in get_block_groups(ifc, INSTANCE_TYPE):
        if group in claimed:
            continue
        if not ifcopenshell.util.element.get_grouped_by(group, is_recursive=False):
            remove_block_group(ifc, group)
            changes += 1
    return changes


# ---------------------------------------------------------------------------------------------
# IFC -> Blender
# ---------------------------------------------------------------------------------------------


def _new_anchor(name: str, matrix: Matrix) -> bpy.types.Object:
    anchor = bpy.data.objects.new(f"Block: {name}", None)
    anchor.empty_display_type = "PLAIN_AXES"
    anchor.empty_display_size = 0.5
    anchor.matrix_world = matrix
    bpy.context.scene.collection.objects.link(anchor)
    return anchor


def _anchor_matrix(group: ifcopenshell.entity_instance, pset_name: str, objects: list[bpy.types.Object]) -> Matrix:
    matrix = _decode_matrix(_pset_values(group, pset_name).get("Transform"))
    if matrix is not None:
        return _ifc_to_blender_matrix(matrix)
    # No stored origin (hand-made group): like Create Block, centre in X/Y, lowest in Z.
    if not objects:
        return Matrix.Identity(4)
    positions = [o.matrix_world.translation for o in objects]
    x = sum(p.x for p in positions) / len(positions)
    y = sum(p.y for p in positions) / len(positions)
    z = min(p.z for p in positions)
    return Matrix.Translation((x, y, z))


def _attach(obj: bpy.types.Object, anchor: bpy.types.Object, anchor_matrix: Matrix, parent: bool) -> None:
    world = obj.matrix_world.copy()
    local = anchor_matrix.inverted() @ world
    obj["bim_block_offset"] = list(local.translation)
    if parent:
        if obj.parent is anchor:
            return
        obj.parent = anchor
        obj.matrix_parent_inverse = Matrix.Identity(4)
        obj.matrix_basis = local
    elif obj.parent is anchor:
        obj.parent = None
        obj.matrix_world = world


def _has_objects(group: ifcopenshell.entity_instance, depth: int = 0) -> bool:
    """Whether anything of a copy, or of the copies in it, is loaded in Blender."""
    members = ifcopenshell.util.element.get_grouped_by(group, False)
    return any(
        _has_objects(e, depth + 1) if e.is_a("IfcGroup") and depth < 50 else tool.Ifc.get_object(e) is not None
        for e in members
    )


def _nest_origins(ifc: ifcopenshell.file, anchors: dict[str, bpy.types.Object]) -> None:
    """Hang the origins of copies that lie in another copy on that one's origin."""
    from bonsai.bim.module.block import guard, nested

    bpy.context.view_layer.update()
    for guid, anchor in anchors.items():
        group = _by_guid(ifc, guid)
        around = outer_group(group) if group is not None else None
        outer = anchors.get(around.GlobalId) if around is not None else None
        if outer is None:
            continue
        key = nest_key(group) or None
        if guard.is_being_edited(outer):
            anchor[nested.EDITED] = True
            if key:
                anchor[nested.KEY] = key
        elif anchor.parent is not outer:
            nested.put_in(anchor, outer, key)


def rebuild_from_ifc() -> dict[str, int]:
    """Create the Blender side (anchors, tags, parenting) of the blocks stored in the IFC.

    Blocks already in Blender (a .blend reopened) are kept; only what is missing is added.
    Elements without a Blender object (filtered load) are skipped.
    """
    from bonsai.bim.module.block import guard
    from bonsai.bim.module.block.operator import _lock_obj

    stats = {"definitions": 0, "instances": 0, "objects": 0}
    ifc = tool.Ifc.get()
    props = _block_props()
    if not ifc or props is None:
        return stats

    # Opening a file again in the same session empties the collections but leaves the old origins in memory: they can't
    # be seen or picked, and would be taken for this file's.
    gone = [o for o in local_objects() if o.get("bim_block_role") in guard.ANCHOR_ROLES and not o.users_collection]
    for obj in gone:
        bpy.data.objects.remove(obj)

    anchors_by_group: dict[str, bpy.types.Object] = {}
    definition_anchor_by_name: dict[str, bpy.types.Object] = {}
    for obj in local_objects():
        role = obj.get("bim_block_role")
        if role == "definition_anchor":
            definition_anchor_by_name.setdefault(obj.get("bim_block", ""), obj)
            if obj.get("bim_block_group"):
                anchors_by_group[obj["bim_block_group"]] = obj
        elif role == "instance" and obj.get("bim_block_id"):
            anchors_by_group[obj["bim_block_id"]] = obj

    known_names = {b.name for b in props.block_definitions}
    definition_names: dict[str, str] = {}
    for group in get_block_groups(ifc, DEFINITION_TYPE):
        name = group.Name or "Block"
        definition_names[group.GlobalId] = name
        objects = [o for e in ifcopenshell.util.element.get_grouped_by(group, False) if (o := tool.Ifc.get_object(e))]
        anchor = anchors_by_group.get(group.GlobalId) or definition_anchor_by_name.get(name)
        if anchor is None:
            if not _has_objects(group):
                continue
            anchor = _new_anchor(name, _anchor_matrix(group, DEFINITION_PSET, objects))
            anchor["bim_block"] = name
            anchor["bim_block_role"] = "definition_anchor"
            stats["definitions"] += 1
        anchor["bim_block_group"] = group.GlobalId
        anchors_by_group[group.GlobalId] = anchor
        for axis in ("x", "y"):
            if _pset_values(group, DEFINITION_PSET).get(f"Mirrored{axis.upper()}"):
                anchor[f"bim_block_mirrored_{axis}"] = True
            elif f"bim_block_mirrored_{axis}" in anchor:
                del anchor[f"bim_block_mirrored_{axis}"]
        edit_value = DEFINITION_EDIT_PREFIX + name
        editing = bool(_pset_values(group, DEFINITION_PSET).get("IsEditing")) and props.editing_instance_id in (
            "",
            edit_value,
        )
        if editing:
            props.editing_instance_id = edit_value
        anchor_matrix = anchor.matrix_world.copy()
        for obj in objects:
            if (
                obj.get("bim_block_role") == "definition"
                and obj.get("bim_block") == name
                and (obj.parent is anchor or editing)
            ):
                continue
            obj["bim_block"] = name
            obj["bim_block_role"] = "definition"
            obj["bim_block_member_key"] = tool.Ifc.get_entity(obj).GlobalId
            for key in ("bim_block_id", "bim_block_key"):
                if key in obj:
                    del obj[key]
            _attach(obj, anchor, anchor_matrix, parent=not editing)
            _lock_obj(obj, not editing)
            stats["objects"] += 1
        if name not in known_names:
            props.block_definitions.add().name = name
            known_names.add(name)

    for group in get_block_groups(ifc, INSTANCE_TYPE):
        values = _pset_values(group, INSTANCE_PSET)
        name = definition_names.get(values.get("Definition"))
        if name is None:
            print(f"Blocks: instance group {group.GlobalId} refers to a missing block definition; left as it is.")
            continue
        objects = [o for e in ifcopenshell.util.element.get_grouped_by(group, False) if (o := tool.Ifc.get_object(e))]
        anchor = anchors_by_group.get(group.GlobalId)
        if anchor is None:
            if not _has_objects(group):
                continue
            anchor = _new_anchor(name, _anchor_matrix(group, INSTANCE_PSET, objects))
            anchor["bim_block"] = name
            anchor["bim_block_role"] = "instance"
            anchor["bim_block_id"] = group.GlobalId
            anchors_by_group[group.GlobalId] = anchor
            stats["instances"] += 1
        excluded = values.get("Excluded")
        if excluded and excluded != "[]":
            anchor["bim_block_excluded"] = excluded
        elif "bim_block_excluded" in anchor:
            del anchor["bim_block_excluded"]
        for axis in ("x", "y"):
            if values.get(f"Mirrored{axis.upper()}"):
                anchor[f"bim_block_mirrored_{axis}"] = True
            elif f"bim_block_mirrored_{axis}" in anchor:
                del anchor[f"bim_block_mirrored_{axis}"]
        editing = bool(values.get("IsEditing")) and props.editing_instance_id in ("", group.GlobalId)
        if editing:
            props.editing_instance_id = group.GlobalId
        anchor_matrix = anchor.matrix_world.copy()
        for obj in objects:
            element = tool.Ifc.get_entity(obj)
            key = _pset_values(element, MEMBER_PSET).get("DefinitionElement")
            if (
                obj.get("bim_block_role") == "member"
                and obj.get("bim_block_id") == group.GlobalId
                and (obj.parent is anchor or editing)
            ):
                continue
            obj["bim_block"] = name
            obj["bim_block_role"] = "member"
            obj["bim_block_id"] = group.GlobalId
            if key:
                obj["bim_block_key"] = key
            if "bim_block_member_key" in obj:
                del obj["bim_block_member_key"]
            _attach(obj, anchor, anchor_matrix, parent=not editing)
            _lock_obj(obj, not editing)
            stats["objects"] += 1
    _nest_origins(ifc, anchors_by_group)
    guard.take_all_home(anchors_by_group.values(), local_objects())
    return stats


# ---------------------------------------------------------------------------------------------
# Hooks
# ---------------------------------------------------------------------------------------------


def on_project_loaded() -> None:
    """After an IFC project or a .blend with an IFC is opened: rebuild, then migrate.

    Blocks stored in the IFC get their anchors and tags back. Blocks that exist only in the
    .blend (made before blocks were stored in the IFC) are then written into the IFC once; the
    user is told to save the IFC to keep them.
    """
    ifc = tool.Ifc.get()
    if not ifc:
        return
    has_groups = bool(get_block_groups(ifc, DEFINITION_TYPE) or get_block_groups(ifc, INSTANCE_TYPE))
    if not has_groups and not any(o.get("bim_block_role") for o in local_objects()):
        return
    from bonsai.bim.module.block.operator import _repair_block_identities

    stats = rebuild_from_ifc()
    if any(stats.values()):
        print(
            f"Blocks: rebuilt {stats['definitions']} block definition(s) and {stats['instances']} instance(s) "
            f"from the IFC ({stats['objects']} objects)."
        )
    _repair_block_identities(None)
    from bonsai.bim.module.block import guard

    # Blocks made before the original was protected have unlocked original elements.
    guard.lock_all_protected()
    if write_blocks(update_view_layer=True):
        tool.Blender.get_bim_props().is_dirty = True
        print("Blocks: block data from the .blend file was written into the IFC. Save the IFC project to keep it.")


def remove_stray_member_psets(ifc: ifcopenshell.file) -> int:
    """Remove BBIM_BlockMember psets from elements that are in no block instance group.

    Copies of block members made by Copy/Paste, arrays or other copy tools get the member pset
    but not the group; the pset would then wrongly tell other programs (Dalux) that the copy is
    part of a block. Returns the number removed. Costs one pass over the psets (save only).
    """
    removed = 0
    for pset in ifc.by_type("IfcPropertySet"):
        if pset.Name != MEMBER_PSET:
            continue
        for rel in list(getattr(pset, "DefinesOccurrence", None) or []):
            for element in list(rel.RelatedObjects):
                in_instance = any(
                    a.is_a("IfcRelAssignsToGroup")
                    and a.RelatingGroup.is_a("IfcGroup")
                    and a.RelatingGroup.ObjectType == INSTANCE_TYPE
                    for a in getattr(element, "HasAssignments", None) or []
                )
                if not in_instance:
                    _remove_pset(ifc, element, MEMBER_PSET)
                    removed += 1
    return removed


def sync_before_save() -> int:
    """Called by Save IFC: anchors moved since the last block operation get their new origin."""
    from bonsai.bim.module.block.operator import _repair_block_identities

    if not any(o.get("bim_block_role") for o in local_objects()):
        return 0
    _repair_block_identities(None)
    changes = write_blocks(update_view_layer=True)
    return changes + remove_stray_member_psets(tool.Ifc.get())


@bpy.app.handlers.persistent
def load_post(*args) -> None:
    # Runs after Bonsai's loadIfcStore (registered earlier), so tool.Ifc.get() is the opened IFC.
    try:
        on_project_loaded()
    except Exception as error:
        print(f"Blocks: could not restore blocks from the IFC: {error}")
