# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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

import uuid
from typing import TYPE_CHECKING

import bpy
import ifcopenshell.api
import ifcopenshell.util.element
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.block import copies as block_copies
from bonsai.bim.module.block import guard, ifc_store, nested
from bonsai.bim.module.block import members as block_members
from bonsai.bim.module.block import mirror as block_mirror
from bonsai.bim.module.block import rooms as block_rooms
from bonsai.bim.module.block import varying as block_varying
from bonsai.bim.module.block.copies import BlockError

if TYPE_CHECKING:
    from bonsai.bim.module.block.prop import BIMBlockProperties


def _get_block_props(context: bpy.types.Context) -> "BIMBlockProperties":
    return context.scene.BIMBlockProperties


def _get_definition_objects(block_name: str) -> list[bpy.types.Object]:
    return [
        obj
        for obj in ifc_store.local_objects()
        if obj.get("bim_block") == block_name and obj.get("bim_block_role") == "definition"
    ]


def _property_value(prop: "ifcopenshell.entity_instance"):
    """Comparable value of a simple property, or None for kinds Sync does not handle."""
    if prop.is_a("IfcPropertySingleValue"):
        value = prop.NominalValue
        return ("single", value.is_a(), value.wrappedValue) if value is not None else ("single", None, None)
    if prop.is_a("IfcPropertyEnumeratedValue"):
        return ("enum", tuple(v.wrappedValue for v in prop.EnumerationValues or []))
    return None


def _own_property_sets(element: "ifcopenshell.entity_instance") -> dict[str, "ifcopenshell.entity_instance"]:
    """The element's own property sets that Sync handles, by name.

    Only sets on the occurrence itself (IsDefinedBy): the type's sets reach every copy through
    the type. A set with a type set's name on the occurrence holds values the user set on this
    element (Bonsai's override of the type's value), so it is synced like any other.
    One-element records (block/varying.py OWN_PSETS) are left out.
    """
    result = {}
    for rel in getattr(element, "IsDefinedBy", None) or []:
        if rel.is_a("IfcRelDefinesByProperties"):
            pdef = rel.RelatingPropertyDefinition
            if pdef.is_a("IfcPropertySet") and not block_varying.is_own_pset(pdef.Name):
                result[pdef.Name] = pdef
    return result


def _sync_element_properties(
    ifc: "ifcopenshell.file",
    def_element: "ifcopenshell.entity_instance",
    inst_element: "ifcopenshell.entity_instance",
) -> bool:
    """Make inst_element's non-positional, non-geometric data equal to def_element's.

    Covers: IFC attributes, the element's own property sets (added, changed and removed),
    direct material, classification and documents. Only what differs is written. Returns True
    if anything changed. Type assignment is handled separately (in sync_block).
    Values that each copy keeps (block/varying.py: Tag, room number and name, LGH nr. ...) and
    one-element records (BBIM_Block*, BBIM_Boolean, BIP ...) are never touched.
    Spatial container intentionally not synced (each instance lives on its own storey).
    """
    changed = False
    keep = block_varying.varying_attributes(inst_element)

    # 1. Direct IFC attributes
    for attr in ("Name", "Description", "ObjectType", "Tag", "LongName", "PredefinedType"):
        if attr in keep or not (hasattr(def_element, attr) and hasattr(inst_element, attr)):
            continue
        value = getattr(def_element, attr)
        if getattr(inst_element, attr) != value:
            try:
                setattr(inst_element, attr, value)
                changed = True
            except Exception:
                pass

    # 2. The element's own property sets (type psets reach every copy through the type).
    def_psets = _own_property_sets(def_element)
    inst_psets = _own_property_sets(inst_element)
    for pset_name, def_pset in def_psets.items():
        def_props = {p.Name: p for p in def_pset.HasProperties or [] if _property_value(p) is not None}
        inst_pset = inst_psets.get(pset_name)
        inst_props = (
            {p.Name: p for p in inst_pset.HasProperties or [] if _property_value(p) is not None} if inst_pset else {}
        )
        edits: dict[str, object] = {}
        for name, prop in def_props.items():
            if block_varying.is_varying_property(name):
                if name in inst_props:
                    continue  # the copy's own value (a new set or property takes the source's value once)
            if name in inst_props and _property_value(inst_props[name]) == _property_value(prop):
                continue
            if prop.is_a("IfcPropertySingleValue"):
                value = prop.NominalValue
                edits[name] = ifc.create_entity(value.is_a(), value.wrappedValue) if value is not None else None
            else:
                edits[name] = [v.wrappedValue for v in prop.EnumerationValues or []]
        for name in inst_props:
            if name not in def_props and not block_varying.is_varying_property(name):
                edits[name] = None  # removed in the source
        if not edits:
            continue
        if inst_pset is None:
            inst_pset = ifcopenshell.api.run("pset.add_pset", ifc, product=inst_element, name=pset_name)
        ifcopenshell.api.run("pset.edit_pset", ifc, pset=inst_pset, properties=edits)
        changed = True
    for pset_name, inst_pset in inst_psets.items():
        if pset_name in def_psets:
            continue
        # Removed in the source. A set that holds a value of this copy only keeps that value.
        own = [p for p in inst_pset.HasProperties or [] if block_varying.is_varying_property(p.Name)]
        if own:
            others = {
                p.Name: None
                for p in inst_pset.HasProperties or []
                if _property_value(p) is not None and not block_varying.is_varying_property(p.Name)
            }
            if others:
                ifcopenshell.api.run("pset.edit_pset", ifc, pset=inst_pset, properties=others)
                changed = True
        else:
            ifcopenshell.api.run("pset.remove_pset", ifc, product=inst_element, pset=inst_pset)
            changed = True

    # 3. Direct material — skip usage types; those come from type assignment
    def_material = ifcopenshell.util.element.get_material(def_element, should_inherit=False)
    if (
        def_material
        and not def_material.is_a("IfcMaterialLayerSetUsage")
        and not def_material.is_a("IfcMaterialProfileSetUsage")
    ):
        inst_material = ifcopenshell.util.element.get_material(inst_element, should_inherit=False)
        if def_material != inst_material:
            ifcopenshell.api.run(
                "material.assign_material",
                ifc,
                products=[inst_element],
                type=def_material.is_a(),
                material=def_material,
            )
            changed = True

    # 4. Classification references
    def_class_refs: dict[object, ifcopenshell.entity_instance] = {}
    for rel in getattr(def_element, "HasAssociations", None) or []:
        if rel.is_a("IfcRelAssociatesClassification"):
            ref = rel.RelatingClassification
            key = getattr(ref, "Identification", None) or getattr(ref, "ItemReference", None) or ref.id()
            def_class_refs[key] = ref

    inst_class_keys: set = set()
    for rel in getattr(inst_element, "HasAssociations", None) or []:
        if rel.is_a("IfcRelAssociatesClassification"):
            ref = rel.RelatingClassification
            inst_class_keys.add(getattr(ref, "Identification", None) or getattr(ref, "ItemReference", None) or ref.id())

    for key, ref in def_class_refs.items():
        if key not in inst_class_keys:
            ifcopenshell.api.run(
                "classification.add_reference",
                ifc,
                products=[inst_element],
                reference=ref,
                classification=getattr(ref, "ReferencedSource", None),
            )
            changed = True

    # 5. Document references
    def_docs: dict[int, ifcopenshell.entity_instance] = {}
    for rel in getattr(def_element, "HasAssociations", None) or []:
        if rel.is_a("IfcRelAssociatesDocument"):
            doc = rel.RelatingDocument
            def_docs[doc.id()] = doc

    inst_doc_ids: set[int] = set()
    for rel in getattr(inst_element, "HasAssociations", None) or []:
        if rel.is_a("IfcRelAssociatesDocument"):
            inst_doc_ids.add(rel.RelatingDocument.id())

    for doc_id, doc in def_docs.items():
        if doc_id not in inst_doc_ids:
            ifcopenshell.api.run("document.assign_document", ifc, products=[inst_element], document=doc)
            changed = True
    return changed


def _get_definition_anchor(block_name: str) -> bpy.types.Object | None:
    for obj in ifc_store.local_objects():
        if obj.get("bim_block") == block_name and obj.get("bim_block_role") == "definition_anchor":
            return obj
    return None


def _lock_obj(obj: bpy.types.Object, locked: bool) -> None:
    """Lock or unlock transform/rotate/scale on a block element (unlocking keeps Bonsai's own locks, see guard.lock)."""
    guard.lock(obj, locked)


# Note (audit 2026-12): there used to be a _consolidate_styles() here that merged every
# IfcMaterial and IfcSurfaceStyle in the whole project that shared a Name, then removed the
# "duplicates". It merged different materials/styles that only happened to share a name
# (common in Revit exports) and left IfcMaterialConstituent.Material,
# IfcMaterialDefinitionRepresentation.RepresentedMaterial etc. null, i.e. invalid IFC.
# It is not needed: copy_class shares IfcMaterial (layer/profile sets are copied, their
# materials are not) and styles come from the shared Blender materials, and SyncBlock's
# styled-item transfer below re-uses the source's style entities. Nothing creates duplicates.

BLOCK_TAGS = (
    "bim_block",
    "bim_block_role",
    "bim_block_id",
    "bim_block_key",
    "bim_block_offset",
    "bim_block_member_key",
    "bim_block_group",
    "bim_block_mirrored_x",
    "bim_block_mirrored_y",
    "bim_block_excluded",
)


def _strip_block_tags(obj: bpy.types.Object) -> None:
    for key in BLOCK_TAGS:
        if key in obj:
            del obj[key]


def _unparent_keep_world(obj: bpy.types.Object) -> None:
    world_matrix = obj.matrix_world.copy()
    obj.parent = None
    obj.matrix_world = world_matrix


def _definition_key(obj: bpy.types.Object) -> str:
    """Stable key that ties a definition object to its copies in every instance.

    The key is the GlobalId of the definition element (stored in the IFC on each member, pset
    BBIM_BlockMember.DefinitionElement), so it survives renames and reopening the IFC without
    the .blend. Blocks made earlier used the Blender name (frozen at creation) as key;
    _normalise_definition_keys() converts them. Objects without an IFC element keep the old key.
    """
    element = tool.Ifc.get_entity(obj)
    if element is not None and getattr(element, "GlobalId", None):
        key = element.GlobalId
        if obj.get("bim_block_member_key") != key:
            obj["bim_block_member_key"] = key
        return key
    key = obj.get("bim_block_member_key")
    if not key:
        key = obj.name
        obj["bim_block_member_key"] = key
    return key


def _normalise_definition_keys() -> None:
    """Turn old name-based block keys into definition element GlobalIds (see _definition_key).

    Members carrying a definition object's old key get its GlobalId, so Sync keeps matching.
    """
    remap: dict[tuple, str] = {}
    objects = sorted(ifc_store.local_objects(), key=lambda o: o.name)
    for obj in objects:
        if obj.get("bim_block_role") != "definition":
            continue
        # Blocks from before the audit stored no key: their members carry the object name.
        old = obj.get("bim_block_member_key") or obj.name
        new = _definition_key(obj)
        if old and old != new:
            remap.setdefault((obj.get("bim_block"), old), new)
    if not remap:
        return
    for obj in objects:
        if obj.get("bim_block_role") == "member":
            new = remap.get((obj.get("bim_block"), obj.get("bim_block_key")))
            if new:
                obj["bim_block_key"] = new


def _extra_originals(objects: list[bpy.types.Object]) -> list[bpy.types.Object]:
    """Origins that Shift+D made of a block's original: the elements of the real one have their own key."""
    by_name: dict[str, list[bpy.types.Object]] = {}
    for obj in objects:
        if obj.get("bim_block_role") == "definition_anchor":
            by_name.setdefault(obj.get("bim_block") or "", []).append(obj)
    extra = []
    for anchors in by_name.values():
        if len(anchors) < 2:
            continue

        def is_real(anchor: bpy.types.Object) -> bool:
            if guard.is_being_edited(anchor) and not anchor.children:
                return True
            for child in anchor.children:
                if child.get("bim_block_role") == "definition" and (element := tool.Ifc.get_entity(child)) is not None:
                    return child.get("bim_block_member_key") == element.GlobalId
            return False

        real = next((a for a in anchors if is_real(a)), anchors[0])
        extra += [a for a in anchors if a is not real]
    return extra


def _repair_block_identities(operator: bpy.types.Operator | None = None) -> list[str]:
    """Repair block tags that Blender/Bonsai duplication copied unchanged.

    Block identity lives in custom properties, which Shift+D copies. A duplicated instance
    anchor would share its bim_block_id with the original (so Edit/Finish/Dissolve acted on
    both), and a duplicated member or definition object would share its key (so only one of
    them was ever synced). Run at the start of every block operator; returns messages.
    With an operator, each repair is also reported to the user as a warning, so the model
    is never changed silently.
    """
    from collections import defaultdict

    messages: list[str] = []
    objects = sorted(ifc_store.local_objects(), key=lambda o: o.name)

    # 1. Instance anchors sharing an id: every anchor after the first gets a new id, and so do
    #    its own children (a duplicated anchor + members becomes a proper new instance).
    anchors_by_id: dict[str, list[bpy.types.Object]] = defaultdict(list)
    for obj in objects:
        if obj.get("bim_block_role") == "instance" and obj.get("bim_block_id"):
            anchors_by_id[obj["bim_block_id"]].append(obj)
    # Members of an instance being edited are unparented, so they keep the old id and stay
    # with the first anchor (by name), which is the original in a normal Shift+D.
    for anchors in anchors_by_id.values():
        if len(anchors) < 2:
            continue
        for anchor in anchors[1:]:
            new_id = str(uuid.uuid4())
            anchor["bim_block_id"] = new_id
            if (outer := nested.outer_of(anchor)) is not None:
                # copied together with the copy it lies in it keeps its key; copied alone it is one more in that one
                same = [a for a in anchors if a is not anchor and nested.outer_of(a) is outer]
                if any(a.get(nested.KEY) == anchor.get(nested.KEY) for a in same):
                    anchor[nested.KEY] = str(uuid.uuid4())
            for child in anchor.children:
                if child.get("bim_block_role") == "member":
                    child["bim_block_id"] = new_id
            messages.append(f"{anchor.name} was a copy of another instance and is now its own instance")

    # 1b. The original of a block copied with Shift+D: the copy is one more copy of the block.
    for obj in _extra_originals(objects):
        obj["bim_block_role"] = "instance"
        obj["bim_block_id"] = str(uuid.uuid4())
        if "bim_block_group" in obj:
            del obj["bim_block_group"]
        for child in obj.children:
            if child.get("bim_block_role") == "definition":
                block_copies.tag(child, obj, child.get("bim_block_member_key"))
                child["bim_block_offset"] = list(child.matrix_local.translation)
        outer = nested.outer_of(obj)
        if outer is not None and any(
            a is not obj and a.get(nested.KEY) == obj.get(nested.KEY) and nested.outer_of(a) is outer for a in objects
        ):
            obj[nested.KEY] = str(uuid.uuid4())
        messages.append(f"{obj.name} was a copy of the block's original and is now a copy of the block")

    # 2. Parented members always belong to their anchor's instance.
    for obj in objects:
        parent = obj.parent
        if obj.get("bim_block_role") == "member" and parent and parent.get("bim_block_role") == "instance":
            if obj.get("bim_block_id") != parent.get("bim_block_id"):
                obj["bim_block_id"] = parent.get("bim_block_id")

    # 3. Two members of one instance with the same key: the later one is a loose copy.
    seen: set[tuple] = set()
    for obj in objects:
        if obj.get("bim_block_role") != "member":
            continue
        sig = (obj.get("bim_block_id"), obj.get("bim_block_key"))
        # Members without a key were added to this copy during Edit Block: there can be many.
        if sig[1] and sig in seen:
            _unparent_keep_world(obj)
            _lock_obj(obj, False)
            _strip_block_tags(obj)
            messages.append(f"{obj.name} was a copy of a block member and is now independent")
        else:
            seen.add(sig)

    # 4. Two definition objects of one block with the same key: the later one is new.
    seen = set()
    for obj in objects:
        if obj.get("bim_block_role") != "definition":
            continue
        sig = (obj.get("bim_block"), obj.get("bim_block_member_key"))
        if sig[1] and sig in seen and guard.is_protected(obj):
            _unparent_keep_world(obj)
            _lock_obj(obj, False)
            _strip_block_tags(obj)
            messages.append(f"{obj.name} was a copy of a block element and is now independent")
        elif sig[1] and sig in seen:
            obj["bim_block_member_key"] = str(uuid.uuid4())
        else:
            seen.add(sig)

    # 5. Keys are definition element GlobalIds (a copied definition object has its own GlobalId,
    #    so this also settles step 4 for IFC elements).
    _normalise_definition_keys()
    if operator is None:
        for message in messages:
            print(f"Blocks: {message}")
    if operator is not None:
        for message in messages:
            operator.report({"WARNING"}, message)
    return messages


def _maps_type_representations(
    element: "ifcopenshell.entity_instance", relating_type: "ifcopenshell.entity_instance"
) -> bool:
    """True if every item of element's representations is a mapped item of the type's maps."""
    if not element.Representation or not element.Representation.Representations:
        return False
    type_maps = set(relating_type.RepresentationMaps or [])
    for rep in element.Representation.Representations:
        for item in rep.Items:
            if not item.is_a("IfcMappedItem") or item.MappingSource not in type_maps:
                return False
    return True


def _remove_product_shapes(ifc_file: "ifcopenshell.file", shapes: list) -> None:
    """Remove old IfcProductDefinitionShapes that SyncBlock replaced, once nothing uses them.

    A shape is kept when anything in the IFC still refers to it, or when a Blender mesh is
    still linked to one of its representations (e.g. two objects wrongly sharing one IFC
    element after a plain Blender duplicate): removing it would leave that mesh pointing at
    a deleted entity. remove_representation keeps the type's RepresentationMaps and named
    profiles.
    """
    if not shapes:
        return
    # Only meshes of this file: a linked model's meshes carry ids of another IFC, which
    # collide with ours and used to keep replaced shapes alive (orphans, invalid IFC).
    meshes_in_use = {m.BIMMeshProperties.ifc_definition_id for m in bpy.data.meshes if m.users and m.library is None}
    for shape in shapes:
        _remove_product_shape(ifc_file, shape, meshes_in_use)


def _remove_product_shape(
    ifc_file: "ifcopenshell.file", shape: "ifcopenshell.entity_instance | None", meshes_in_use: set[int]
) -> None:
    if shape is None or ifc_file.get_total_inverses(shape) > 0:
        return
    representations = list(shape.Representations or [])
    if any(rep.id() in meshes_in_use for rep in representations):
        return
    ifc_file.remove(shape)
    for rep in representations:
        if ifc_file.get_total_inverses(rep) == 0:
            ifcopenshell.api.run("geometry.remove_representation", ifc_file, representation=rep)


def _storey_for_placement(
    def_element: "ifcopenshell.entity_instance", delta_z: float
) -> "ifcopenshell.entity_instance | None":
    """Storey a placed copy of def_element belongs on, when moved delta_z metres up or down.

    Returns None when the definition element is not contained in a storey. Picks, among the
    storeys of the same building, the one whose elevation is nearest to the definition's
    storey elevation + delta_z (Revit places a group on the level it is placed on).
    """
    container = block_members.get_storey(def_element)
    if not container:
        return None
    building = ifcopenshell.util.element.get_aggregate(container)
    if building:
        storeys = [e for e in ifcopenshell.util.element.get_parts(building) or [] if e.is_a("IfcBuildingStorey")]
    else:
        storeys = []
    if container not in storeys:
        storeys.append(container)
    target = tool.Misc.get_storey_elevation_in_si(container) + delta_z
    return min(storeys, key=lambda s: abs(tool.Misc.get_storey_elevation_in_si(s) - target))


def _objects_by_key(anchor: bpy.types.Object) -> dict[str, bpy.types.Object]:
    """key -> object for the block objects under anchor (definition or instance).

    Definition objects carry their stable key (bim_block_member_key, see _definition_key).
    Instance members use bim_block_key (= the matching definition object's key); a member
    without a key (a door/window added to this copy only) is not included.
    """
    result = {}
    is_definition = anchor.get("bim_block_role") == "definition_anchor"
    for o in ifc_store.local_objects():
        if o.parent != anchor:
            continue
        if is_definition:
            if o.get("bim_block_role") == "definition":
                result[_definition_key(o)] = o
        elif o.get("bim_block_role") == "member":
            key = o.get("bim_block_key")
            if key:
                result[key] = o
    return result


def _source_key(obj: bpy.types.Object) -> str | None:
    if obj.get("bim_block_role") == "definition":
        return _definition_key(obj)
    return obj.get("bim_block_key")


def _tag_into(obj: bpy.types.Object, anchor: bpy.types.Object, key: str | None = None) -> None:
    """Make obj a block object of anchor (definition or instance), keeping its world position."""
    world = obj.matrix_world.copy()
    _strip_block_tags(obj)
    obj["bim_block"] = anchor.get("bim_block")
    if anchor.get("bim_block_role") == "definition_anchor":
        obj["bim_block_role"] = "definition"
    else:
        obj["bim_block_role"] = "member"
        obj["bim_block_id"] = anchor.get("bim_block_id")
        if key:
            obj["bim_block_key"] = key
    obj.parent = anchor
    obj.matrix_parent_inverse = Matrix.Identity(4)
    obj.matrix_world = world
    obj["bim_block_offset"] = list((anchor.matrix_world.inverted() @ world).translation)
    if obj.get("bim_block_role") == "definition":
        _definition_key(obj)


def _adopt_hosted_fillings(objs: list[bpy.types.Object], anchor: bpy.types.Object) -> list[bpy.types.Object]:
    """Take doors/windows sitting in the block objects objs into anchor's block.

    A door or window belongs to its wall: copying the wall without it would leave a hole with
    nothing in it in every copy. Only fillings that are in no block yet are taken.
    """
    adopted = block_members.untagged_hosted_fillings(objs)
    for obj in adopted:
        _tag_into(obj, anchor)
        _lock_obj(obj, True)
    return adopted


def _protected_keys(anchor: bpy.types.Object) -> set[str]:
    """Keys of anchor's block elements that still exist in its IFC group.

    Sync deletes an element from the other copies only when it was really deleted in the
    source, i.e. its IFC element is gone. An element that is merely not loaded (filtered load),
    or whose Blender object lost its parent (Alt+P), still exists and is protected; before
    (review 2026-12-15) the second case made Sync delete it, and its GlobalId, from every copy.
    """
    ifc = tool.Ifc.get()
    keys: set[str] = set()
    if anchor.get("bim_block_role") == "definition_anchor":
        group = ifc_store._block_group(ifc, anchor.get("bim_block_group"), ifc_store.DEFINITION_TYPE)
    else:
        group = ifc_store._block_group(ifc, anchor.get("bim_block_id"), ifc_store.INSTANCE_TYPE)
    if group is None:
        return keys
    for element in ifcopenshell.util.element.get_grouped_by(group, is_recursive=False):
        if anchor.get("bim_block_role") == "definition_anchor":
            keys.add(element.GlobalId)
        elif key := ifc_store._pset_values(element, ifc_store.MEMBER_PSET).get("DefinitionElement"):
            keys.add(key)
        if element.is_a("IfcGroup") and (key := ifc_store.nest_key(element)):  # a copy of another block in it
            keys.add(key)
    return keys


def _room_text(room: bpy.types.Object) -> str:
    space = tool.Ifc.get_entity(room)
    return " ".join(filter(None, (space.Name, space.LongName))) or "a room without a name"


def make_block(
    context: bpy.types.Context,
    name: str,
    objs: list[bpy.types.Object],
    inner: list[bpy.types.Object],
    rooms: list[bpy.types.Object] = [],
    at_corner: bool = False,
) -> bpy.types.Object:
    """A new block of free elements, and of copies of other blocks by their origins. Nothing moves. Returns its origin;
    the caller writes it to the IFC (ifc_store.write_blocks). rooms: what came along, it does not move the origin."""
    props, edited = _get_block_props(context), guard.edited_anchor()
    # Block origin: centre of the object origins in X/Y, lowest origin in Z, so the origin
    # sits at floor level (like a Revit group origin on its level) and a window's sill height
    # does not lift it. Placing at the 3D cursor then puts the block's floor at the cursor.
    context.view_layer.update()
    positions = [obj.matrix_world.translation.copy() for obj in objs + inner]
    centroid = sum(positions, Vector()) / len(positions)
    centroid.z = min(p.z for p in positions)
    objs = [*objs, *rooms]  # after the origin: a room added or not does not move it

    place = Matrix.Translation(centroid)
    corner = block_copies.corner_of(objs) if at_corner else None
    if corner is not None:
        place = Matrix.Translation((0, 0, centroid.z)) @ corner
    anchor = block_copies.new_origin(context, name, "definition_anchor", place)
    context.view_layer.update()
    for obj in objs:
        local = anchor.matrix_world.inverted() @ obj.matrix_world
        block_copies.tag(obj, anchor)
        # The original is protected like every copy: change it with Edit Block.
        block_copies.hang(obj, anchor, local)
    for one in inner:
        nested.take_out(one)
        nested.put_in(one, anchor)
    if edited is not None:  # made while another block is edited: it is part of that one
        anchor[nested.EDITED] = True
        nested.key_of(anchor)
    props.block_definitions.add().name = name
    props.active_block_index = len(props.block_definitions) - 1
    return anchor


class CreateBlock(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.create_block"
    bl_label = "Create Block"
    bl_options = {"REGISTER", "UNDO"}
    block_name: bpy.props.StringProperty(name="Name", default="Block")
    at_corner: bpy.props.BoolProperty(
        name="Held by a Corner",
        default=False,
        description="The origin comes in the corner of its walls, along them, and not in the middle",
        options={"SKIP_SAVE"},
    )

    if TYPE_CHECKING:
        block_name: str
        at_corner: bool

    def invoke(self, context, event):
        taken = {b.name for b in _get_block_props(context).block_definitions}
        if not self.properties.is_property_set("block_name") or self.block_name in taken:
            number = next(i for i in range(1, len(taken) + 2) if f"Block {i}" not in taken)
            self.block_name = f"Block {number}"
        return context.window_manager.invoke_props_dialog(self, confirm_text="Make Block")

    def draw(self, context):
        self.layout.activate_init = True
        self.layout.prop(self, "block_name", text="Name")

    def _execute(self, context):
        _repair_block_identities(self)
        props = _get_block_props(context)

        self.block_name = self.block_name.strip()
        if not self.block_name:
            self.report({"ERROR"}, "Give the block a name.")
            return {"CANCELLED"}

        ifc_objects = []
        skipped = []
        from bonsai.bim.module.curtain_wall import builder as curtain_wall
        from bonsai.bim.module.turning_stair import builder as turning_stair

        # A curtain wall or turning stair is nothing without its parts
        own = [o for o in context.selected_objects if not o.library]
        # Copies of other blocks go in as they are: they stay copies of their own blocks
        edited = guard.edited_anchor()
        inner: list[bpy.types.Object] = []
        for obj in own:
            one = guard.copy_anchor(obj)
            if one is not None and not guard.is_being_edited(one) and (one := nested.top_of(one)) not in inner:
                inner.append(one)
        own = [o for o in own if guard.copy_anchor(o) is None and o is not edited]
        for obj in turning_stair.with_parts(curtain_wall.with_parts(own)):
            if obj.library:
                continue  # an element of a linked model, not of this IFC
            element = tool.Ifc.get_entity(obj)
            if not element:
                continue
            # Storeys, buildings and types are not things you place repeatedly. Rooms
            # (IfcSpace) are: an apartment block carries its rooms.
            if element.is_a("IfcDocumentReference"):
                continue  # a linked model that came along with the box
            if (
                guard.is_protected(obj)
                or (element.is_a("IfcSpatialElement") and not element.is_a("IfcSpace"))
                or element.is_a("IfcTypeObject")
                or element.is_a("IfcFeatureElement")
            ):
                skipped.append(obj.name)
                continue
            ifc_objects.append(obj)
        if skipped:
            self.report(
                {"WARNING"},
                f"Left out {len(skipped)} object(s) that are part of a copy, or are storeys, openings or types: "
                + ", ".join(skipped[:5])
                + (" ..." if len(skipped) > 5 else ""),
            )
        if not ifc_objects and not inner:
            self.report({"ERROR"}, "Select at least one element to create a block.")
            return {"CANCELLED"}

        # Doors and windows go with their wall: a wall copied without them would get a hole with
        # nothing in it (or, without its opening, no hole at all) in every placed copy.
        fillings = block_members.untagged_hosted_fillings(ifc_objects)
        if fillings:
            ifc_objects.extend(fillings)
            self.report(
                {"INFO"},
                f"Also added {len(fillings)} door(s)/window(s) that sit in the selected walls: "
                + ", ".join(o.name for o in fillings[:5])
                + (" ..." if len(fillings) > 5 else ""),
            )
        selected_elements = {tool.Ifc.get_entity(o) for o in ifc_objects}
        orphans = [
            o.name
            for o in ifc_objects
            if (host := block_members.get_host(tool.Ifc.get_entity(o))) is not None and host not in selected_elements
        ]
        if orphans:
            self.report(
                {"WARNING"},
                f"{len(orphans)} door(s)/window(s) are in the block without their wall, so placed copies of them "
                "will not cut a hole: " + ", ".join(orphans[:5]) + (" ..." if len(orphans) > 5 else ""),
            )

        if any(b.name == self.block_name for b in props.block_definitions):
            self.report({"ERROR"}, f"A block named '{self.block_name}' already exists.")
            return {"CANCELLED"}

        # Rooms are locked in Bonsai, so they can't be picked with the walls of a flat: its own rooms come along.
        rooms = block_rooms.belonging(ifc_objects)
        if rooms:
            self.report(
                {"INFO"},
                f"{len(rooms)} room{'s' if len(rooms) > 1 else ''} came along: "
                + ", ".join(_room_text(o) for o in rooms[:5])
                + (" ..." if len(rooms) > 5 else ""),
            )

        anchor = make_block(context, self.block_name, ifc_objects, inner, rooms, self.at_corner)
        ifc_objects += rooms
        ifc_store.write_blocks()
        if edited is None:
            from bonsai.bim.module.block import selection

            selection.select_whole(anchor, context)  # its card comes up: Put Down Another, Edit Block

        self.report(
            {"INFO"},
            f"Block '{self.block_name}' created from {len(ifc_objects)} objects"
            + (f" and {len(inner)} cop{'ies' if len(inner) > 1 else 'y'} of other blocks" if inner else "")
            + ". Tab changes it, in every copy; the Block tool puts down another.",
        )
        return {"FINISHED"}


class PlaceBlock(bpy.types.Operator, tool.Ifc.Operator):
    """Put a copy of the block at the 3D cursor"""

    bl_idname = "bim.place_block"
    bl_label = "Place Block"
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        _repair_block_identities(self)
        active = _get_block_props(context).active_block
        if not active:
            self.report({"ERROR"}, "No block selected.")
            return {"CANCELLED"}
        try:
            _anchor, copies, skipped = block_copies.place(
                context, active.name, Matrix.Translation(context.scene.cursor.location)
            )
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if skipped:
            self.report(
                {"WARNING"},
                f"{len(skipped)} element(s) of the block could not be copied (locked or a drawing): "
                + ", ".join(o.name for o in skipped[:5]),
            )
        ifc_store.write_blocks()
        self.report({"INFO"}, f"Placed block '{active.name}' with {len(copies)} elements.")
        return {"FINISHED"}


def chosen_copies(context: bpy.types.Context) -> list[bpy.types.Object]:
    """The origins of the copies that are selected, as wholes: the outermost ones that are not being edited.
    Raises BlockError when one that lies in another copy is chosen: it changes only with the block it lies in."""
    anchors: list[bpy.types.Object] = []
    active = guard.copy_anchor(context.active_object)
    if active is not None and active is context.active_object and active.select_get():
        if not guard.is_being_edited(active) and (top := nested.top_of(active)) is not active:
            inner, outer = active.get("bim_block"), top.get("bim_block")
            raise BlockError(f"This copy of '{inner}' is part of block '{outer}'. Edit '{outer}' to change it there.")
    for obj in context.selected_objects:
        anchor = guard.copy_anchor(obj)
        if anchor is None or guard.is_being_edited(anchor):
            continue
        if (anchor := nested.top_of(anchor)) not in anchors:
            anchors.append(anchor)
    return anchors


class DissolveBlock(bpy.types.Operator, tool.Ifc.Operator):
    """Turn the selected copy into ordinary elements. Copies of other blocks in it become copies of their own"""

    bl_idname = "bim.dissolve_block"
    bl_label = "Dissolve Block Instance"
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        _repair_block_identities(self)
        try:
            anchors = chosen_copies(context)
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if not anchors and (anchor := _anchor_from_context(context)) is not None:
            anchors = [nested.top_of(anchor)]
        edited = guard.edited_anchor()
        if edited is not None and (not anchors or edited in nested.Tree().all_inner(anchors[0])):
            self.report({"ERROR"}, f"Finish editing block '{edited.get('bim_block')}' first.")
            return {"CANCELLED"}
        if len(anchors) != 1:
            self.report({"ERROR"}, "Select one block copy (its origin or one of its elements).")
            return {"CANCELLED"}
        name = anchors[0].get("bim_block")
        count, last = block_copies.dissolve(context, anchors[0])
        ifc_store.write_blocks()
        text = f"Dissolved a copy of block '{name}': {count} elements are ordinary elements now."
        self.report({"INFO"}, text + (" It was the last copy, so the block is gone too." if last else ""))
        return {"FINISHED"}


class RemoveBlock(bpy.types.Operator, tool.Ifc.Operator):
    """Delete the block definition. The elements of all its copies stay, as ordinary elements. Where copies lie in
    other blocks, their elements become part of those blocks"""

    bl_idname = "bim.remove_block"
    bl_label = "Remove Block"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def _execute(self, context):
        active = _get_block_props(context).active_block
        if not active:
            self.report({"ERROR"}, "No block selected.")
            return {"CANCELLED"}
        name = active.name
        _repair_block_identities(self)
        edited = guard.edited_anchor()
        if edited is not None and edited.get("bim_block") == name:
            self.report({"ERROR"}, f"Finish editing block '{name}' before removing it.")
            return {"CANCELLED"}
        block_copies.dissolve_block(context, name)
        ifc_store.write_blocks()
        self.report({"INFO"}, f"Block '{name}' removed. Instance elements remain as independent IFC objects.")
        return {"FINISHED"}


class MirrorBlockInstance(bpy.types.Operator, tool.Ifc.Operator):
    """Mirror the selected block copies. Walls get their layers on the mirrored side; doors are hung on the other side,
    and things that are not alike on both sides get the mirrored version of their type"""

    bl_idname = "bim.mirror_block_instance"
    bl_label = "Mirror Block Instance"
    bl_options = {"REGISTER", "UNDO"}
    axis: bpy.props.EnumProperty(
        name="Axis",
        items=[("X", "Mirror X", "Mirror across the YZ plane"), ("Y", "Mirror Y", "Mirror across the XZ plane")],
        default="X",
    )

    if TYPE_CHECKING:
        axis: str

    def _execute(self, context):
        _repair_block_identities(self)
        try:
            anchors = chosen_copies(context)
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        edited = guard.edited_anchor()
        if edited is not None and any(edited in nested.Tree().all_inner(a) for a in anchors):
            self.report({"ERROR"}, f"Finish editing block '{edited.get('bim_block')}' first.")
            return {"CANCELLED"}
        if not anchors:
            if edited is not None:
                self.report({"WARNING"}, "The block copy you are editing was not mirrored. Finish editing it first.")
            self.report({"ERROR"}, "Select a placed block copy (its origin or one of its elements) to mirror it.")
            return {"CANCELLED"}

        totals = {"wall": 0, "turn": 0, "flip": 0, "openings_kept": 0, "turned_only": 0}
        for anchor in anchors:
            counts = block_mirror.mirror_members(anchor, self.axis)
            for key, value in counts.items():
                totals[key] += value
            # Mirror state of the instance, stored in the IFC (two mirrors on one axis cancel).
            block_mirror.toggle_flag(anchor, self.axis)

        context.view_layer.update()
        ifc_store.write_blocks(update_view_layer=False)
        count = totals["wall"] + totals["turn"] + totals["flip"]
        self.report({"INFO"}, f"Mirrored {count} elements in {self.axis} across {len(anchors)} block copy(ies).")
        if totals["turned_only"]:
            self.report(
                {"WARNING"},
                f"{totals['turned_only']} element(s) are not alike on both sides, but their shape can't be mirrored. "
                "They were turned instead. Check them.",
            )
        if totals["openings_kept"]:
            self.report(
                {"WARNING"},
                f"{totals['openings_kept']} opening(s) have a shape that cannot be mirrored. They were moved with "
                "their wall but keep their shape. Check them.",
            )
        return {"FINISHED"}


class SyncSummary:
    """What a Sync changed, for the one-line report ("Updated 24 copies: 3 changed ...")."""

    def __init__(self, block: str):
        self.block = block
        self.copies = 0
        self.changed: set[str] = set()
        self.changed_labels: dict[str, str] = {}
        self.added: set[str] = set()
        self.removed: dict[str, str] = {}
        self.adopted = 0
        self.skipped_names: set[str] = set()
        self.editing_skipped = False

    def message(self) -> str:
        n = self.copies
        what = f"{n} {'copy' if n == 1 else 'copies'} of '{self.block}'"
        if not n:
            return f"Block '{self.block}' has no other copies to update."
        if not (self.changed or self.added or self.removed):
            if n == 1:
                return f"The other copy of '{self.block}' was already up to date."
            return f"All {what} were already up to date."
        message = (
            f"Updated {what}: {len(self.changed)} element(s) changed, {len(self.added)} added, "
            f"{len(self.removed)} removed."
        )
        if self.removed:
            names = sorted(set(self.removed.values()))
            message += " Removed from every copy: " + ", ".join(names[:5]) + (" ..." if len(names) > 5 else "") + "."
        return message

    def report(self, operator: bpy.types.Operator) -> None:
        operator.report({"INFO"}, self.message())
        if self.changed_labels:
            # The full list goes to the system console (the report line has room for counts only).
            print(
                f"Blocks: changed in every copy of '{self.block}': " + ", ".join(sorted(self.changed_labels.values()))
            )
        if self.adopted:
            operator.report({"INFO"}, f"{self.adopted} door(s)/window(s) in the block's walls were added to the block.")
        if self.editing_skipped:
            operator.report(
                {"WARNING"},
                "The block copy you are editing got no new or deleted elements. Finish editing it, then sync again.",
            )
        if self.skipped_names:
            operator.report(
                {"WARNING"},
                f"{len(self.skipped_names)} element(s) could not be copied (locked or a drawing): "
                + ", ".join(sorted(self.skipped_names)[:5]),
            )


def _element_label(element: "ifcopenshell.entity_instance | None", obj: bpy.types.Object) -> str:
    if element is None:
        return obj.name
    name = getattr(element, "Name", None)
    kind = element.is_a()[3:] if element.is_a().startswith("Ifc") else element.is_a()
    return f"{kind} {name}" if name and name != kind else kind


def _same_local(obj: bpy.types.Object, location: Vector, rotation) -> bool:
    """True if obj's position relative to its origin is already location/rotation."""
    current = obj.matrix_local
    if (current.translation - location).length > 1e-5:
        return False
    return current.to_quaternion().rotation_difference(rotation).angle < 1e-5


def _remap_key(block_name: str, old: str, new: str) -> None:
    """A definition element got a new key: every copy's element with the old key follows."""
    for obj in ifc_store.local_objects():
        if obj.get("bim_block") != block_name:
            continue
        if obj.get("bim_block_role") == "member" and obj.get("bim_block_key") == old:
            obj["bim_block_key"] = new
        elif obj.get("bim_block_role") == "instance":
            keys = guard.excluded_keys(obj)
            if old in keys:
                guard.set_excluded_keys(obj, [new if k == old else k for k in keys])


def sync_block(
    context: bpy.types.Context,
    block_name: str,
    source_anchor: bpy.types.Object | None = None,
    only: list[bpy.types.Object] | None = None,
) -> SyncSummary:
    """Make every copy of block_name equal to source_anchor's copy (default: the original).

    Edit once, update every copy: changed elements are updated (placement, type, data, shape),
    elements new in the source are copied into every copy and elements deleted from the source are
    deleted from every copy. Values each copy keeps (block/varying.py) are not touched, and an
    element left out of one copy (Exclude from This Copy) is neither re-added there nor deleted
    from the others. Copies of other blocks in it are moved, mirrored, added and removed in the same way; what
    they look like is their own block's business. Runs inside the caller's IFC operator: one undo step.
    Raises BlockError when the block cannot be synced now. only: these copies, and not the others.
    """
    summary = SyncSummary(block_name)
    def_anchor = _get_definition_anchor(block_name)
    if def_anchor is None:
        raise BlockError(f"Block '{block_name}' has no original (its origin was not found).")
    if guard.is_being_edited(def_anchor):
        raise BlockError(f"Finish editing block '{block_name}' first.")
    source_anchor = source_anchor or def_anchor
    if guard.is_being_edited(source_anchor):
        raise BlockError("Finish editing this block copy first.")
    tree = nested.Tree()
    all_inst_anchors = [a for a in tree.copies(block_name) if a is not def_anchor and (only is None or a in only)]
    edited = guard.edited_anchor()
    if edited is not None and any(edited in tree.all_inner(a) for a in tree.copies(block_name)):
        raise BlockError(f"Finish editing block '{edited.get('bim_block')}' first.")

    # Doors/windows added to a wall of the source since the last sync go with it (fork, BLK-09).
    source_is_definition = source_anchor is def_anchor
    source_children = [
        o
        for o in ifc_store.local_objects()
        if o.parent == source_anchor and o.get("bim_block_role") in ("definition", "member")
    ]
    summary.adopted = len(_adopt_hosted_fillings(source_children, source_anchor))
    # Members of an instance without a key were added to that copy only (added during Edit Block):
    # they are new to the definition and to every other copy.
    keyless = [
        o
        for o in ifc_store.local_objects()
        if o.parent == source_anchor and o.get("bim_block_role") == "member" and not o.get("bim_block_key")
    ]
    protected_keys = _protected_keys(source_anchor)
    if not source_is_definition:
        # Left out of the source copy only: not deleted from the others.
        protected_keys |= set(guard.excluded_keys(source_anchor))

    # fork (BLK-08): every mirrored copy taking part is synced in its unmirrored state and
    # mirrored again at the end. A copy being edited is left alone.
    mirrored_anchors = [
        a for a in [def_anchor] + all_inst_anchors if block_mirror.mirror_axes(a) and not guard.is_being_edited(a)
    ]
    for anchor in mirrored_anchors:
        # A target's walls get the source's body below and are regenerated by remirror().
        block_mirror.unmirror(anchor, regenerate_walls=anchor is source_anchor)

    context.view_layer.update()
    source_objs = _objects_by_key(source_anchor)
    # A source copy moved or turned with G/R has its new place written to the IFC now too.
    for src_obj in source_objs.values():
        tool.Geometry.commit_placement_if_moved(src_obj)

    # Positions relative to the origin, the same in every copy.
    source_anchor_inv = source_anchor.matrix_world.inverted()
    new_locations: dict[str, Vector] = {}
    new_rotations: dict[str, object] = {}
    for key, src_obj in source_objs.items():
        src_local = source_anchor_inv @ src_obj.matrix_world
        location, rotation, _scale = src_local.decompose()
        src_obj["bim_block_offset"] = list(location)
        new_locations[key] = location
        new_rotations[key] = rotation

    target_anchors = [a for a in [def_anchor] + all_inst_anchors if a is not source_anchor]
    summary.copies = len(target_anchors)

    # Pass 1: Blender transforms of the elements that moved in the source.
    placement_queue: list[tuple] = []
    for tgt_anchor in target_anchors:
        for key, tgt_obj in _objects_by_key(tgt_anchor).items():
            if key not in source_objs:
                continue
            location, rotation = new_locations[key], new_rotations[key]
            moved = not _same_local(tgt_obj, location, rotation)
            if moved:
                tgt_obj.matrix_parent_inverse = Matrix.Identity(4)
                tgt_obj.location = location
                tgt_obj.rotation_euler = rotation.to_euler(
                    tgt_obj.rotation_mode if len(tgt_obj.rotation_mode) == 3 else "XYZ"
                )
                tgt_obj["bim_block_offset"] = list(location)
            src_obj = source_objs[key]
            placement_queue.append(
                (key, tgt_obj, moved, tool.Ifc.get_entity(tgt_obj), tool.Ifc.get_entity(src_obj), src_obj)
            )

    # Update depsgraph so matrix_world is correct before IFC placement writes.
    context.view_layer.update()

    # Copies of other blocks in it: their places, and which way round they are.
    tree = nested.Tree()
    source_inner = tree.inner_by_key(source_anchor)
    structure_targets = [a for a in target_anchors if not guard.is_being_edited(a)]
    for tgt_anchor in structure_targets:
        for key, one in tree.inner_by_key(tgt_anchor).items():
            source = source_inner.get(key)
            if source is None or source.get("bim_block") != one.get("bim_block"):
                continue
            local = source_anchor_inv @ source.matrix_world
            moved = not _same_local(one, local.translation, local.to_quaternion())
            axes = block_mirror.mirror_axes(source)
            if moved:
                one.matrix_basis = local
                context.view_layer.update()
                for obj in tree.all_elements(one):
                    tool.Geometry.commit_placement_if_moved(obj)
            if axes != block_mirror.mirror_axes(one):
                block_copies.mirror_to(one, axes)
                moved = True
            if moved:
                summary.changed.add(key)
                summary.changed_labels[key] = f"Block {one.get('bim_block')}"

    old_shapes: list = []
    hosts_to_recut: list = []
    for key, tgt_obj, moved, element, src_element, src_obj in placement_queue:
        _lock_obj(tgt_obj, True)
        if not element:
            continue
        changed = False
        if moved:
            # Use bonsai.core.geometry so Surveyor applies the project unit scale
            bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=tgt_obj)
            changed = True
        else:
            # Its copy may have been moved as a whole (G on the origin) since the last save.
            tool.Geometry.commit_placement_if_moved(tgt_obj)

        if src_element:
            # Type
            src_type = ifcopenshell.util.element.get_type(src_element)
            tgt_type = ifcopenshell.util.element.get_type(element)
            if src_type != tgt_type:
                if src_type:
                    tool.Ifc.run("type.assign_type", related_objects=[element], relating_type=src_type)
                else:
                    tool.Ifc.run("type.unassign_type", related_objects=[element])
                changed = True

            # Properties, material, classification, documents (not the values each copy keeps)
            if _sync_element_properties(tool.Ifc.get(), src_element, element):
                changed = True
            # Which side of its reference line a wall's layers are on (fork, BLK-08).
            if block_mirror.copy_layer_side(tool.Ifc.get(), src_element, element):
                changed = True

            # Geometry
            if (
                src_type
                and tool.Root.does_type_have_representations(src_type)
                and _maps_type_representations(src_element, src_type)
            ):
                # Type-based element (door, window, furniture): the geometry belongs to the type.
                # Map the type's RepresentationMaps instead of deep-copying them, so later edits
                # to the type still reach every block instance.
                if not _maps_type_representations(element, src_type):
                    tool.Ifc.run("type.map_type_representations", related_object=element, relating_type=src_type)
                    changed = True
                type_obj = tool.Ifc.get_object(src_type)
                mesh = type_obj.data if type_obj and type_obj.data else src_obj.data
                old_mesh = tgt_obj.data
                if mesh is not None and old_mesh is not mesh:
                    tool.Root.link_object_data(type_obj if type_obj and type_obj.data else src_obj, tgt_obj)
                    if old_mesh and old_mesh.users == 0:
                        bpy.data.meshes.remove(old_mesh)
            elif src_element.Representation and not block_members.same_shape(src_element, element):
                # (An equal shape is kept: re-copying it only made new entities and a recut of
                # every copied wall with openings, review 2026-12-15.)
                old_mesh = tgt_obj.data
                old_shape = element.Representation
                copied = tool.Root.copy_representation(src_element, element)
                if copied:
                    changed = True
                    new_data = tool.Geometry.duplicate_object_data(src_obj)
                    if new_data:
                        tool.Geometry.copy_data_links(new_data, copied)
                        tgt_obj.data = new_data
                        new_data.name = tool.Geometry.get_representation_name(tool.Ifc.get_entity(new_data))
                        # Share the source's Blender materials, don't copy them.
                        new_data.materials.clear()
                        for slot in src_obj.material_slots:
                            new_data.materials.append(slot.material)
                        if old_mesh and old_mesh.users == 0:
                            bpy.data.meshes.remove(old_mesh)
                    # copy_representation only replaces element.Representation: remove the old
                    # shape, or every sync leaves an orphan IfcProductDefinitionShape.
                    old_shapes.append(old_shape)
                    if getattr(element, "HasOpenings", None):
                        # The copied mesh shows the source's holes: rebuild it from this
                        # element's own openings.
                        hosts_to_recut.append(element)
        if changed:
            summary.changed.add(key)
            summary.changed_labels[key] = _element_label(src_element, src_obj)

    _remove_product_shapes(tool.Ifc.get(), old_shapes)

    # Openings of doors/windows that moved (or changed shape) in the source follow them in
    # every copy, then the walls are rebuilt to show their holes.
    for key, tgt_obj, moved, element, src_element, src_obj in placement_queue:
        if element and src_element and block_members.get_opening(src_element):
            host = block_members.match_opening(src_element, element)
            if host is not None:
                hosts_to_recut.append(host)
                summary.changed.add(key)
                summary.changed_labels[key] = _element_label(src_element, src_obj)
    if source_inner:
        # The same for those whose wall, or which themselves, are in a copy inside this one
        source_paths = tree.by_path(source_anchor, _source_key)
        for tgt_anchor in target_anchors:
            in_target = tree.by_path(tgt_anchor, _source_key)
            for path, obj in source_paths.items():
                src_element = tool.Ifc.get_entity(obj)
                if path in source_objs or path not in in_target or not block_members.get_opening(src_element):
                    continue
                host = block_members.match_opening(src_element, tool.Ifc.get_entity(in_target[path]))
                if host is not None:
                    hosts_to_recut.append(host)
    block_members.recut(hosts_to_recut)

    # Elements deleted from the source are deleted from every copy. Elements of the source that
    # are only not loaded (filtered load) are not "deleted". A copy in Edit Block mode has its
    # members unparented: it would look empty and get every element again. It is left alone.
    summary.editing_skipped = len(structure_targets) < len(target_anchors)
    for tgt_anchor in structure_targets:
        extra = {
            key: o
            for key, o in _objects_by_key(tgt_anchor).items()
            if key not in source_objs and key not in protected_keys
        }
        for key, obj in extra.items():
            summary.removed.setdefault(key, _element_label(tool.Ifc.get_entity(obj), obj))
        extra_inner = []
        for key, one in tree.inner_by_key(tgt_anchor).items():
            source = source_inner.get(key)
            if source is None and key not in protected_keys:
                summary.removed.setdefault(key, f"Block {one.get('bim_block')}")
                extra_inner.append(one)
            elif source is not None and source.get("bim_block") != one.get("bim_block"):
                extra_inner.append(one)  # another block stands there now: it is copied below
        if extra_inner:
            block_copies.delete(context, extra_inner)
        block_copies.delete_elements(list(extra.values()))

    # Elements new in the source are copied into every copy (Bonsai's duplicate, with openings).
    if keyless:
        copies, skipped = block_copies.copy_into(context, source_anchor, def_anchor, keyless)
        summary.skipped_names.update(o.name for o in skipped)
        for src_obj, new_obj in copies.items():
            key = _definition_key(new_obj)
            src_obj["bim_block_key"] = key
            source_objs[key] = src_obj
            summary.added.add(key)
    for tgt_anchor in structure_targets:
        # A target element that is only not loaded (filtered load) exists: do not copy it again.
        existing = set(_objects_by_key(tgt_anchor)) | _protected_keys(tgt_anchor)
        if tgt_anchor.get("bim_block_role") == "instance":
            existing |= set(guard.excluded_keys(tgt_anchor))  # left out of this copy on purpose
        tree = nested.Tree()
        missing = [o for key, o in source_objs.items() if key not in existing]
        existing |= set(tree.inner_by_key(tgt_anchor))
        source_inner = tree.inner_by_key(source_anchor)
        missing_inner = {key: one for key, one in source_inner.items() if key not in existing}
        if not missing and not missing_inner:
            continue
        copies, skipped = block_copies.copy_into(
            context, source_anchor, tgt_anchor, missing, missing_inner.values(), tree
        )
        summary.skipped_names.update(o.name for o in skipped)
        summary.added.update(missing_inner)
        for src_obj, new_obj in copies.items():
            if src_obj.parent is not source_anchor:
                continue  # an element of a copy in it
            old_key = _source_key(src_obj)
            summary.added.add(old_key)
            if tgt_anchor is def_anchor:
                # The original holds the keys: a copy made in it is the element every copy matches.
                new_key = _definition_key(new_obj)
                if old_key and new_key != old_key:
                    _remap_key(block_name, old_key, new_key)
                    source_objs[new_key] = source_objs.pop(old_key, src_obj)

    # Wall joins between block walls follow the source (a wall added, moved or turned in the
    # source joins the same walls in every copy). Walls whose joins changed are regenerated;
    # in a mirrored copy remirror() below regenerates every wall anyway.
    tree = nested.Tree()
    source_paths = tree.by_path(source_anchor, _source_key)
    for tgt_anchor in structure_targets:
        tgt_by_key = tree.by_path(tgt_anchor, _source_key)
        joined = block_members.sync_path_joins(source_paths, tgt_by_key)
        block_members.sync_coverings(source_paths, tgt_by_key)
        for key in joined:
            summary.changed.add(key)
            if key in source_paths:
                summary.changed_labels[key] = _element_label(tool.Ifc.get_entity(source_paths[key]), source_paths[key])
            tgt_obj = tgt_by_key.get(key)
            element = tool.Ifc.get_entity(tgt_obj) if tgt_obj else None
            if element is not None and tgt_anchor not in mirrored_anchors and block_mirror._is_layered_wall(element):
                tool.Model.recreate_wall(element, tgt_obj)

    # Exclusions of elements that are no longer in the block are dropped.
    design_keys = set(source_objs) | protected_keys | set(tree.inner_by_key(source_anchor))
    for anchor in all_inst_anchors:
        keys = guard.excluded_keys(anchor)
        if keys and any(k not in design_keys for k in keys):
            guard.set_excluded_keys(anchor, [k for k in keys if k in design_keys])

    for anchor in mirrored_anchors:
        block_mirror.remirror(anchor)

    context.view_layer.update()
    # What lies in a copy that was moved as a whole since the last save
    tree = nested.Tree()
    for anchor in tree.copies(block_name):
        block_members.write_moved(tree.all_elements(anchor))
    ifc_store.write_blocks(update_view_layer=False)
    return summary


class SelectBlockDefinition(bpy.types.Operator):
    """From a selected block member, select the elements of the block's original copy"""

    bl_idname = "bim.select_block_definition"
    bl_label = "Select Block Original"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        active_obj = context.active_object
        if not active_obj:
            self.report({"ERROR"}, "No active object.")
            return {"CANCELLED"}

        block_name = active_obj.get("bim_block")
        if not block_name:
            self.report({"ERROR"}, "Active object is not part of a block.")
            return {"CANCELLED"}

        bpy.ops.object.select_all(action="DESELECT")
        def_objects = _get_definition_objects(block_name)
        for obj in def_objects:
            obj.select_set(True)
        if def_objects:
            context.view_layer.objects.active = def_objects[0]

        self.report({"INFO"}, f"Selected the {len(def_objects)} elements of block '{block_name}''s original.")
        return {"FINISHED"}


def _anchor_from_context(context: bpy.types.Context) -> bpy.types.Object | None:
    """The block copy of the active object (or of a selected one): see nested.meant."""
    for obj in (context.active_object, *context.selected_objects):
        if (anchor := guard.copy_anchor(obj)) is not None:
            return anchor if guard.is_being_edited(anchor) else nested.meant(anchor, context.active_object)
    return None


ROOM_NAME = "bim_block_room_name"  # what a room was called when the editing began


def _remember_room_names(members: list[bpy.types.Object]) -> None:
    for obj in members:
        element = tool.Ifc.get_entity(obj)
        if element is not None and element.is_a("IfcSpace"):
            obj[ROOM_NAME] = element.LongName or ""


def _rename_rooms_alike(anchor: bpy.types.Object, members: list[bpy.types.Object]) -> int:
    """A room that got another name while the block was edited gets it in every copy where it had the same name as here. A
    copy whose room has a name of its own keeps it, and the numbers stay."""
    renamed = {}
    for obj in members:
        if ROOM_NAME not in obj:
            continue
        was = obj[ROOM_NAME]
        del obj[ROOM_NAME]
        element, key = tool.Ifc.get_entity(obj), _source_key(obj)
        if element is not None and key and (element.LongName or "") != was:
            renamed[key] = (was, element.LongName)
    count = 0
    for other in nested.Tree().copies(anchor.get("bim_block")) if renamed else ():
        for key, obj in _objects_by_key(other).items() if other is not anchor else ():
            element = tool.Ifc.get_entity(obj)
            if key in renamed and element is not None and (element.LongName or "") == renamed[key][0]:
                element.LongName = renamed[key][1]
                tool.Root.set_object_name(obj, element)
                count += 1
    return count


class EnterBlockEdit(bpy.types.Operator, tool.Ifc.Operator):
    """Edit this block copy with Bonsai's tools. Move, change, add or delete elements; when you click
    Finish Editing Block every copy of the block is updated"""

    bl_idname = "bim.enter_block_edit"
    bl_label = "Edit Block"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if _get_block_props(context).is_editing:
            cls.poll_message_set("Finish editing the current block first.")
            return False
        return True

    def _execute(self, context):
        _repair_block_identities(self)
        props = _get_block_props(context)
        if props.is_editing:
            self.report({"WARNING"}, "Already editing a block. Finish first.")
            return {"CANCELLED"}

        # The origin, when it is active, says which copy: also one that lies in another (see block/selection.py)
        anchor = _anchor_from_context(context)
        if anchor is None:
            self.report({"ERROR"}, "Select a block copy (or one of its elements) to edit it.")
            return {"CANCELLED"}
        if anchor.get("bim_block_role") == "instance" and not anchor.get("bim_block_id"):
            self.report({"ERROR"}, "Block instance has no ID.")
            return {"CANCELLED"}

        # Unparent all elements (keep world positions) and unlock them: Bonsai's tools assume
        # top-level objects.
        members = guard.copy_elements(anchor)
        for m in members:
            world = m.matrix_world.copy()
            m.parent = None
            m.matrix_world = world
            _lock_obj(m, False)
        _remember_room_names(members)
        # Copies of other blocks in it can now be moved, mirrored and deleted, each as a whole.
        inner = nested.Tree().inner(anchor)
        for one in inner:
            nested.take_out(one, forget_key=False)
            one[nested.EDITED] = True
            nested.key_of(one)

        # Deselect anchor, select all members for immediate editing
        bpy.ops.object.select_all(action="DESELECT")
        for m in members:
            try:
                m.select_set(True)
            except RuntimeError:
                pass  # hidden or not in this view layer
        if members:
            context.view_layer.objects.active = members[0]
        from bonsai.bim.module.block import selection

        selection.reset()

        props.editing_instance_id = guard.edit_id(anchor)
        # Elements created from now on (IFC ids above this one) join the block at Finish.
        props.editing_start_id = tool.Ifc.get().get_max_id()
        ifc_store.write_blocks()
        which = "the original of" if anchor.get("bim_block_role") == "definition_anchor" else "a copy of"
        self.report(
            {"INFO"},
            f"Editing {which} block '{anchor.get('bim_block')}' ({len(members)} elements). Change, add or delete "
            "elements with Bonsai's tools, then click Finish Editing Block to update every copy.",
        )
        return {"FINISHED"}


def _split_new_duplicates(members: list[bpy.types.Object], start_id: int) -> None:
    """Shift+D of an element during Edit Block copies its block tags. The copy (an IFC element made
    during the edit) is a new element of the block, not a second copy of the same one."""
    by_key: dict[str, list[bpy.types.Object]] = {}
    for obj in members:
        key = obj.get("bim_block_key") if obj.get("bim_block_role") == "member" else None
        if key:
            by_key.setdefault(key, []).append(obj)
    for objs in by_key.values():
        if len(objs) < 2:
            continue
        for obj in objs:
            element = tool.Ifc.get_entity(obj)
            if element is not None and start_id and element.id() > start_id:
                del obj["bim_block_key"]


class ExitBlockEdit(bpy.types.Operator, tool.Ifc.Operator):
    """Finish editing the block and update every copy of it (one undo step). New elements drawn during
    the edit inside the block's area join the block"""

    bl_idname = "bim.exit_block_edit"
    bl_label = "Finish Editing Block"
    bl_options = {"REGISTER", "UNDO"}
    sync_others: bpy.props.BoolProperty(
        name="Update Every Copy",
        default=True,
        description="Update every other copy of the block (scripts only; the button always does)",
    )

    if TYPE_CHECKING:
        sync_others: bool

    def _execute(self, context):
        from bonsai.bim.module.block import editing as block_editing

        props = _get_block_props(context)
        if not props.editing_instance_id:
            self.report({"ERROR"}, "Not currently editing a block.")
            return {"CANCELLED"}
        anchor = guard.edited_anchor()
        if not anchor:
            props.editing_instance_id = ""
            props.editing_start_id = 0
            self.report({"ERROR"}, "The block copy being edited was not found (was its origin deleted?).")
            return {"CANCELLED"}
        block_name = anchor.get("bim_block")
        is_definition = anchor.get("bim_block_role") == "definition_anchor"
        start_id = props.editing_start_id

        if not is_definition:
            _split_new_duplicates(guard.copy_elements(anchor), start_id)
        _repair_block_identities(self)
        context.view_layer.update()
        members = guard.copy_elements(anchor)

        # New elements drawn during the edit, inside the block's area, join the block (Revit's
        # Edit Group adds what you draw); doors/windows put into its walls always do.
        tree = nested.Tree()
        area = tree.all_elements(anchor)
        joining, outside, apart = block_editing.new_copies(tree, anchor, area, start_id)
        for one in joining:
            one[nested.EDITED] = True
            nested.key_of(one)
        found = block_editing.new_elements(area, start_id)
        added = found.inside
        adopted = block_members.untagged_hosted_fillings(members + added)
        for obj in added + adopted:
            _strip_block_tags(obj)
            obj["bim_block"] = block_name
            if is_definition:
                obj["bim_block_role"] = "definition"
            else:
                obj["bim_block_role"] = "member"
                obj["bim_block_id"] = anchor.get("bim_block_id")
        for obj in ifc_store.local_objects():
            if "bim_block_removed" in obj:
                del obj["bim_block_removed"]
        members = members + added + adopted

        context.view_layer.update()
        anchor_inv = anchor.matrix_world.inverted()
        for m in members:
            world = m.matrix_world.copy()
            m.parent = anchor
            m.matrix_parent_inverse = Matrix.Identity(4)
            # Full local transform (position + rotation) so rotation isn't doubled
            local_matrix = anchor_inv @ world
            m.matrix_local = local_matrix
            m["bim_block_offset"] = list(local_matrix.translation)
            _lock_obj(m, True)
            if is_definition:
                _definition_key(m)
        for one in tree.inner(anchor) + joining:
            nested.put_in(one, anchor)
        context.view_layer.update()
        # A copy of another block that was moved carries its elements along: theirs are new places in the IFC too
        block_members.write_moved(nested.Tree().all_elements(anchor))
        for name in apart:
            self.report({"WARNING"}, f"The new copy of block '{name}' did not join: a block can't be part of itself.")
        if not members and not tree.inner(anchor) and not joining:
            self.report({"ERROR"}, "A block needs at least one element. To get rid of it, delete its copies.")
            return {"CANCELLED"}

        props.editing_instance_id = ""
        props.editing_start_id = 0
        ifc_store.write_blocks()

        new_count = len(added) + len(adopted) + len(joining)
        if new_count:
            names = [o.name for o in (added + adopted + joining)[:5]]
            self.report(
                {"INFO"},
                f"{new_count} new element(s) joined block '{block_name}': "
                + ", ".join(names)
                + (" ..." if new_count > 5 else ""),
            )
        if outside := found.outside + outside:
            self.report(
                {"WARNING"},
                f"{len(outside)} new element(s) are outside the block or sit in a wall outside it, so they did "
                "not join it: "
                + ", ".join(o.name for o in outside[:5])
                + (" ..." if len(outside) > 5 else "")
                + ". To add one, select it, click Edit Block and Add Selected to Block.",
            )
        if found.unknown:
            self.report(
                {"WARNING"},
                "New elements drawn during this edit could not be found (the edit was started in another session). "
                "Use Add Selected to Block for them.",
            )

        if self.sync_others:
            try:
                summary = sync_block(context, block_name, anchor)
            except BlockError as error:
                self.report({"ERROR"}, str(error))
                return {"FINISHED"}
            summary.report(self)
            if rooms := _rename_rooms_alike(anchor, members):
                self.report({"INFO"}, f"{rooms} room(s) in the other copies got the new name too.")
        else:
            self.report({"INFO"}, f"Finished editing block '{block_name}'. The other copies were not updated.")

        # Leave the whole copy selected, as a click on it would.
        for obj in context.selected_objects:
            obj.select_set(False)
        from bonsai.bim.module.block import selection

        selection.select_whole(anchor, context)
        return {"FINISHED"}


class SyncBlock(bpy.types.Operator, tool.Ifc.Operator):
    """Make every copy of the block equal to the selected copy (or to the original when no copy is
    selected). Each copy keeps its own room numbers, door numbers and apartment number"""

    bl_idname = "bim.sync_block"
    bl_label = "Sync Block"
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        _repair_block_identities(self)
        props = _get_block_props(context)
        # The block to sync is the block of the active object (the source anchor comes from it
        # too). The UI list row is only a fallback: it may show another block, e.g. the one the
        # user was about to place, and syncing that one would match nothing yet report success.
        active_obj = context.active_object
        block_name = active_obj.get("bim_block") if active_obj else None
        if not block_name:
            active_block = props.active_block
            if not active_block:
                self.report({"ERROR"}, "No block selected.")
                return
            block_name = active_block.name

        source_anchor = None
        if active_obj and active_obj.get("bim_block") == block_name:
            role = active_obj.get("bim_block_role", "")
            if role in guard.ANCHOR_ROLES:
                source_anchor = active_obj
            elif role in guard.ELEMENT_ROLES and active_obj.parent:
                source_anchor = active_obj.parent
        try:
            summary = sync_block(context, block_name, source_anchor)
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        summary.report(self)
        return {"FINISHED"}
