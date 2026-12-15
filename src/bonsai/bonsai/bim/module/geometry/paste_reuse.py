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

"""fork: IFC Paste reuses what the destination file already has (audit DW-07, 2026-12-15).

Before this, every Ctrl+V appended its own copy of each element type, material layer set, material and
surface style, even when the file already held the very same one, so a window type existed twice under
the same name and the pasted windows were not instances of the original type.

How a paste uses this module (see OverridePasteBuffer in operator.py):

1. ``plan_types`` (before the clipboard GUIDs are renewed) decides per clipboard type: reuse an existing
   destination type, or paste it as a new type. A type is reused when the destination has the same type
   (same GlobalId, i.e. a paste within the same file) or a type of the same class and name, and in both cases
   the two are equivalent: same predefined type, same material (layers, constituents, profiles) and the same
   representation-map geometry. A same-name type that differs is never merged: it is pasted under a new name
   with a " (2)" suffix and the user is told.
2. ``TypePlan.apply`` points each reused clipboard type at the destination GUID, so ``project.append_asset``
   finds the existing type instead of copying it, and renames the differing ones.
3. ``reconcile_occurrences`` (after appending) makes each pasted occurrence consistent with its type:
   mapped geometry maps the type's own representation maps, and a layer/profile set usage points at the
   type's set, instead of at private copies that append_asset made.
4. ``reuse_resources`` swaps every material set, material and surface style the paste created for an
   equivalent one that already existed, and removes the copies that are no longer used.

Equivalence is decided by a structural fingerprint (``Fingerprinter``): the same attribute values all the way
down, lengths compared in metres so files in different units still match, representation contexts compared by
type/identifier/target view, and surface styles included. Two things that merely share a name never count as
equal.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.util.element
import ifcopenshell.util.unit

MATERIAL_SET_CLASSES = ("IfcMaterialLayerSet", "IfcMaterialConstituentSet", "IfcMaterialProfileSet")
RESOURCE_CLASSES = MATERIAL_SET_CLASSES + ("IfcMaterial", "IfcSurfaceStyle")
# Owner-history actors. A paste copies them too, and a second IfcApplication with the same identifier breaks the
# IFC rule that application identifiers are unique. The application goes first: removing its copy frees the copied
# developer organisation.
ACTOR_CLASSES = ("IfcApplication", "IfcPersonAndOrganization", "IfcPerson", "IfcOrganization")
LAYER_CLASS = "IfcPresentationLayerAssignment"  # Includes IfcPresentationLayerWithStyle (CAD layers).

# Inverses that belong to the resource itself (its own colour, properties, external references) and are dropped
# together with a duplicate, instead of being moved onto the existing resource.
_OWNED_INVERSES = ("IfcMaterialDefinitionRepresentation", "IfcMaterialProperties", "IfcExternalReferenceRelationship")


def _round(value: float) -> float:
    return round(value, 6) + 0.0  # + 0.0 turns -0.0 into 0.0


class Fingerprinter:
    """Structural fingerprint of an entity subgraph, comparable across files and units."""

    def __init__(self, ifc_file: ifcopenshell.file):
        self.file = ifc_file
        self.scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        self.memo: dict[int, str] = {}
        self.length_attrs: dict[str, tuple[bool, ...]] = {}

    def _is_length(self, entity: ifcopenshell.entity_instance) -> tuple[bool, ...]:
        ifc_class = entity.is_a()
        if (flags := self.length_attrs.get(ifc_class)) is None:
            flags = tuple("LengthMeasure" in str(a.type_of_attribute()) for a in entity.declaration.all_attributes())
            self.length_attrs[ifc_class] = flags
        return flags

    def _value(self, value, is_length: bool):
        if isinstance(value, ifcopenshell.entity_instance):
            return self.of(value)
        if isinstance(value, (tuple, list)):
            return tuple(self._value(v, is_length) for v in value)
        if isinstance(value, float):
            return _round(value * self.scale if is_length else value)
        return value

    def of(self, entity: ifcopenshell.entity_instance | None) -> str | None:
        if entity is None:
            return None
        entity_id = entity.id()
        if entity_id == 0:  # A typed value inside a select, e.g. IfcLengthMeasure(200.)
            ifc_class = entity.is_a()
            value = entity.wrappedValue
            if isinstance(value, float):
                value = _round(value * self.scale if "LengthMeasure" in ifc_class else value)
            return repr((ifc_class, value))
        if (cached := self.memo.get(entity_id)) is not None:
            return cached
        if entity.is_a("IfcRepresentationContext"):
            parts = ("ctx", entity.ContextType, entity.ContextIdentifier, getattr(entity, "TargetView", None))
        elif entity.is_a("IfcOwnerHistory"):
            parts = ("history",)
        else:
            self.memo[entity_id] = "cycle"  # IFC graphs are acyclic; this only guards against a broken file.
            flags = self._is_length(entity)
            values = []
            for index, value in enumerate(entity):
                if entity.is_a("IfcRoot") and index == 0:
                    continue  # GlobalId says nothing about equivalence.
                values.append(self._value(value, flags[index] if index < len(flags) else False))
            extra = ()
            if entity.is_a("IfcRepresentationItem"):
                extra = tuple(sorted(self._styles(s) for s in entity.StyledByItem or ()))
            elif entity.is_a("IfcMaterial"):
                extra = tuple(
                    sorted(
                        self._styles(item)
                        for rep in entity.HasRepresentation or ()
                        for styled_rep in rep.Representations or ()
                        for item in styled_rep.Items or ()
                        if item.is_a("IfcStyledItem")
                    )
                )
            parts = (entity.is_a(), tuple(values), extra)
        digest = hashlib.sha1(repr(parts).encode("utf-8")).hexdigest()
        self.memo[entity_id] = digest
        return digest

    def _styles(self, styled_item: ifcopenshell.entity_instance) -> tuple:
        return tuple(sorted(self.of(s) or "" for s in styled_item.Styles or ()))


def type_signature(fp: Fingerprinter, element_type: ifcopenshell.entity_instance) -> tuple:
    """What has to match for two types to be the same type: class, predefined type, material, geometry."""
    material = ifcopenshell.util.element.get_material(element_type, should_skip_usage=True)
    return (
        element_type.is_a(),
        getattr(element_type, "PredefinedType", None),
        fp.of(material),
        tuple(fp.of(rm) for rm in element_type.RepresentationMaps or ()),
    )


@dataclass
class TypePlan:
    reused: dict[int, ifcopenshell.entity_instance] = field(default_factory=dict)  # clipboard type id -> dest type
    renamed: dict[int, tuple[str, str]] = field(default_factory=dict)  # clipboard type id -> (old name, new name)
    new: list[int] = field(default_factory=list)  # clipboard type ids pasted as new types

    def apply(self, clipboard: ifcopenshell.file) -> None:
        """Call after the clipboard GUIDs were renewed: reused types take the destination GUID (so
        append_asset reuses the existing type), differing same-name types get their new name."""
        for clip_id, dest_type in self.reused.items():
            clipboard.by_id(clip_id).GlobalId = dest_type.GlobalId
        for clip_id, (_, new_name) in self.renamed.items():
            clipboard.by_id(clip_id).Name = new_name


def _by_guid(ifc_file: ifcopenshell.file, guid: str) -> ifcopenshell.entity_instance | None:
    try:
        return ifc_file.by_guid(guid)
    except RuntimeError:
        return None


def _unique_name(base: str, taken: set[str]) -> str:
    n = 2
    while f"{base} ({n})" in taken:
        n += 1
    return f"{base} ({n})"


def plan_types(ifc: ifcopenshell.file, clipboard: ifcopenshell.file) -> TypePlan:
    """Decide, before the clipboard GUIDs are renewed, which clipboard types reuse an existing type."""
    plan = TypePlan()
    fp_dest = Fingerprinter(ifc)
    fp_clip = Fingerprinter(clipboard)
    names_by_class: dict[str, set[str]] = {}
    types_by_class: dict[str, list[ifcopenshell.entity_instance]] = {}
    for clip_type in clipboard.by_type("IfcTypeProduct"):
        ifc_class = clip_type.is_a()
        if (dest_types := types_by_class.get(ifc_class)) is None:
            dest_types = types_by_class[ifc_class] = [t for t in ifc.by_type(ifc_class) if t.is_a() == ifc_class]
        candidates = []
        same_guid = _by_guid(ifc, clip_type.GlobalId)
        if same_guid is not None and same_guid.is_a() == ifc_class:
            candidates.append(same_guid)
        same_name = []
        if clip_type.Name:
            same_name = [t for t in dest_types if t.Name == clip_type.Name]
            # A type an earlier paste renamed to "Name (2)" is the same type when pasted again.
            suffixed = re.compile(re.escape(clip_type.Name) + r" \(\d+\)")
            renamed_before = [t for t in dest_types if t.Name and suffixed.fullmatch(t.Name)]
            candidates.extend(t for t in same_name + renamed_before if t not in candidates)
        if candidates:
            signature = type_signature(fp_clip, clip_type)
            match = next((c for c in candidates if type_signature(fp_dest, c) == signature), None)
            if match is not None:
                plan.reused[clip_type.id()] = match
                continue
        plan.new.append(clip_type.id())
        if same_name:
            taken = names_by_class.setdefault(ifc_class, {t.Name for t in dest_types if t.Name})
            new_name = _unique_name(clip_type.Name, taken)
            taken.add(new_name)
            plan.renamed[clip_type.id()] = (clip_type.Name, new_name)
    return plan


def _remove_representation_map(ifc: ifcopenshell.file, rm: ifcopenshell.entity_instance) -> None:
    """Remove a representation map nobody maps any more (a private copy made by append_asset)."""
    if any(not i.is_a("IfcShapeAspect") for i in ifc.get_inverse(rm)):
        return
    for aspect in getattr(rm, "HasShapeAspects", None) or ():  # Not in IFC2X3.
        reps = list(aspect.ShapeRepresentations or ())
        ifc.remove(aspect)
        for rep in reps:
            if not ifc.get_total_inverses(rep):
                ifcopenshell.api.geometry.remove_representation(ifc, representation=rep)
    rep = rm.MappedRepresentation
    origin = rm.MappingOrigin
    ifc.remove(rm)
    if rep is not None and not ifc.get_total_inverses(rep):
        ifcopenshell.api.geometry.remove_representation(ifc, representation=rep)
    if origin is not None and origin.id() and not ifc.get_total_inverses(origin):
        ifcopenshell.util.element.remove_deep2(ifc, origin)


def reconcile_occurrences(
    ifc: ifcopenshell.file,
    clipboard: ifcopenshell.file,
    clipboard_to_target: dict[int, ifcopenshell.entity_instance],
) -> int:
    """Make pasted occurrences use their type's own representation maps and material set.

    append_asset copies an occurrence's mapped geometry and its layer set as private copies, so a pasted
    window mapped a representation map that its type does not own, and a pasted wall's layer set usage
    pointed at a copy of the type's layer set. Returns the number of references repointed."""
    fp = Fingerprinter(ifc)
    orphan_maps: dict[int, ifcopenshell.entity_instance] = {}
    fixed = 0
    for clip_id, target in clipboard_to_target.items():
        clip_el = clipboard.by_id(clip_id)
        clip_type = ifcopenshell.util.element.get_type(clip_el)
        dest_type = ifcopenshell.util.element.get_type(target)
        if clip_type is None or dest_type is None:
            continue

        # 1. Mapped geometry: the i-th map of the clipboard type is the i-th map of the destination type (the type
        # was either reused because its maps match in order, or appended as a copy that keeps the order).
        clip_maps = list(clip_type.RepresentationMaps or ())
        dest_maps = list(dest_type.RepresentationMaps or ())
        if clip_maps and len(clip_maps) == len(dest_maps) and clip_el.Representation and target.Representation:
            clip_reps = clip_el.Representation.Representations
            dest_reps = target.Representation.Representations
            if len(clip_reps) == len(dest_reps):
                for clip_rep, dest_rep in zip(clip_reps, dest_reps):
                    if len(clip_rep.Items) != len(dest_rep.Items):
                        continue
                    for clip_item, dest_item in zip(clip_rep.Items, dest_rep.Items):
                        if not (clip_item.is_a("IfcMappedItem") and dest_item.is_a("IfcMappedItem")):
                            continue
                        if clip_item.MappingSource not in clip_maps:
                            continue
                        wanted = dest_maps[clip_maps.index(clip_item.MappingSource)]
                        current = dest_item.MappingSource
                        if current != wanted:
                            dest_item.MappingSource = wanted
                            orphan_maps[current.id()] = current
                            fixed += 1

        # 2. Layer / profile set usage: point at the type's own set when it is the same set.
        usage = ifcopenshell.util.element.get_material(target, should_inherit=False)
        if usage is None:
            continue
        attr = {"IfcMaterialLayerSetUsage": "ForLayerSet", "IfcMaterialProfileSetUsage": "ForProfileSet"}.get(
            usage.is_a()
        )
        type_set = ifcopenshell.util.element.get_material(dest_type, should_skip_usage=True)
        if attr is None or type_set is None:
            continue
        current_set = getattr(usage, attr)
        if current_set is not None and current_set != type_set and current_set.is_a() == type_set.is_a():
            if fp.of(current_set) == fp.of(type_set):
                setattr(usage, attr, type_set)
                fixed += 1

    for rm in orphan_maps.values():
        _remove_representation_map(ifc, rm)  # Only removes it when no type and no mapped item uses it.
    return fixed


def snapshot_resource_ids(ifc: ifcopenshell.file) -> dict[str, set[int]]:
    """Ids of the materials, material sets, styles and presentation layers that exist before the paste."""
    snapshot = {}
    for ifc_class in RESOURCE_CLASSES + ACTOR_CLASSES + (LAYER_CLASS, "IfcObjectPlacement"):
        try:
            snapshot[ifc_class] = {e.id() for e in ifc.by_type(ifc_class)}
        except RuntimeError:
            pass  # Not in this schema (IFC2X3 has no constituent or profile sets).
    return snapshot


def _resource_name(entity: ifcopenshell.entity_instance):
    if entity.is_a("IfcMaterialLayerSet"):
        return entity.LayerSetName
    if entity.is_a("IfcApplication"):
        return entity.ApplicationIdentifier
    return getattr(entity, "Name", None)


def _alive(ifc: ifcopenshell.file, entity_id: int) -> ifcopenshell.entity_instance | None:
    try:
        return ifc.by_id(entity_id)
    except RuntimeError:
        return None


def _drop_owned_inverse(ifc: ifcopenshell.file, inverse: ifcopenshell.entity_instance, copy) -> None:
    if inverse.is_a("IfcExternalReferenceRelationship"):
        others = [o for o in inverse.RelatedResourceObjects if o != copy]
        if others:
            inverse.RelatedResourceObjects = others
            return
    ifcopenshell.util.element.remove_deep2(ifc, inverse)


@dataclass
class ResourceResult:
    reused: int = 0
    removed_unused: int = 0
    merged_layers: int = 0
    differing: dict[str, set[str]] = field(default_factory=dict)  # class -> names kept as separate new copies


def reuse_resources(ifc: ifcopenshell.file, pre_ids: dict[str, set[int]]) -> ResourceResult:
    """Replace each material set, material and style the paste created by an equivalent pre-existing one.

    Sets go first (removing a duplicate set frees its layers' material copies), then materials, then styles
    (removing a duplicate material frees the style copies that only its colour used)."""
    result = ResourceResult()
    fp = Fingerprinter(ifc)
    for ifc_class in RESOURCE_CLASSES + ACTOR_CLASSES:
        if (before := pre_ids.get(ifc_class)) is None:
            continue
        new_ids = [e.id() for e in ifc.by_type(ifc_class) if e.id() not in before and e.is_a() == ifc_class]
        if not new_ids:
            continue
        existing_by_name: dict = {}
        for e in ifc.by_type(ifc_class):
            if e.id() in before and e.is_a() == ifc_class:
                existing_by_name.setdefault(_resource_name(e), []).append(e)
        for copy_id in new_ids:
            copy = _alive(ifc, copy_id)
            if copy is None:
                continue
            if not ifc.get_total_inverses(copy):
                ifcopenshell.util.element.remove_deep2(ifc, copy)  # A private copy nothing uses any more.
                result.removed_unused += 1
                continue
            if ifc_class in MATERIAL_SET_CLASSES and any(
                i.is_a("IfcRelAssociatesMaterial") for i in ifc.get_inverse(copy)
            ):
                # A set assigned directly to a type or element is that object's own set, as Bonsai's duplicate
                # makes it (root.copy_class deep-copies it). Merging it into an equal existing set would make a
                # pasted "Name (2)" type share its layers with the original type, and editing one would silently
                # change the other. Only sets reached through a usage alone are shared, like copy_class does.
                continue
            candidates = existing_by_name.get(_resource_name(copy), [])
            signature = fp.of(copy)
            if ifc_class == "IfcApplication":
                existing = next(iter(candidates), None)  # The identifier is the application's identity in IFC.
            else:
                existing = next((c for c in candidates if fp.of(c) == signature), None)
            if existing is None:
                if candidates and _resource_name(copy) and ifc_class in RESOURCE_CLASSES:
                    result.differing.setdefault(ifc_class, set()).add(_resource_name(copy))
                continue
            owned = []
            for inverse in ifc.get_inverse(copy):
                if inverse.is_a() in _OWNED_INVERSES:
                    owned.append(inverse)
                else:
                    ifcopenshell.util.element.replace_attribute(inverse, copy, existing)
            for inverse in owned:
                if _alive(ifc, inverse.id()) is not None:
                    _drop_owned_inverse(ifc, inverse, copy)
            if (copy := _alive(ifc, copy_id)) is not None and not ifc.get_total_inverses(copy):
                ifcopenshell.util.element.remove_deep2(ifc, copy)
            if ifc_class in RESOURCE_CLASSES:
                result.reused += 1
    result.merged_layers = _merge_presentation_layers(ifc, pre_ids.get(LAYER_CLASS, set()), fp)
    _remove_unused_placements(ifc, pre_ids.get("IfcObjectPlacement", set()))
    return result


def _remove_unused_placements(ifc: ifcopenshell.file, pre_ids: set[int]) -> None:
    """append_asset copies an element's whole placement chain (storey, building, site placements) and then gives
    the element a new placement; the copied chain is left placing nothing. IFC2X3 forbids such placements."""
    for placement in ifc.by_type("IfcObjectPlacement"):
        if placement.id() not in pre_ids and not ifc.get_total_inverses(placement):
            ifcopenshell.util.element.remove_deep2(ifc, placement)


def _layer_key(fp: Fingerprinter, layer: ifcopenshell.entity_instance) -> tuple:
    key = (layer.is_a(), layer.Name, layer.Description, layer.Identifier)
    if layer.is_a("IfcPresentationLayerWithStyle"):
        styles = tuple(sorted(fp.of(s) or "" for s in layer.LayerStyles or ()))
        key += (layer.LayerOn, layer.LayerFrozen, layer.LayerBlocked, styles)
    return key


def _merge_presentation_layers(ifc: ifcopenshell.file, pre_ids: set[int], fp: Fingerprinter) -> int:
    """Move the items of each presentation (CAD) layer the paste created into the existing layer of the same
    name and settings, instead of keeping a second layer with the same name."""
    new_layers = [e for e in ifc.by_type(LAYER_CLASS) if e.id() not in pre_ids]
    if not new_layers:
        return 0
    existing: dict[tuple, ifcopenshell.entity_instance] = {}
    for layer in ifc.by_type(LAYER_CLASS):
        if layer.id() in pre_ids and layer.Name:
            existing.setdefault(_layer_key(fp, layer), layer)
    merged = 0
    for layer in new_layers:
        target = existing.get(_layer_key(fp, layer)) if layer.Name else None
        if target is None or ifc.get_total_inverses(layer):
            continue
        items = list(target.AssignedItems)
        items.extend(i for i in layer.AssignedItems if i not in items)
        target.AssignedItems = items
        ifcopenshell.util.element.remove_deep2(ifc, layer)  # Keeps the items: the existing layer holds them now.
        merged += 1
    return merged


def report_message(pasted_count: int, plan: TypePlan, resources: ResourceResult) -> tuple[str, str]:
    """One plain-English line for the status bar, and the report level ("INFO" or "WARNING")."""
    parts = [f"{pasted_count} element(s) pasted."]
    if plan.reused:
        n = len(plan.reused)
        parts.append(f"Reused {n} existing type{'s' if n != 1 else ''}.")
    plain_new = len(plan.new) - len(plan.renamed)
    if plain_new > 0:
        parts.append(f"Added {plain_new} new type{'s' if plain_new != 1 else ''}.")
    if plan.renamed:
        names = ", ".join(f"'{new}'" for _, new in plan.renamed.values())
        n = len(plan.renamed)
        parts.append(
            f"{n} type{'s' if n != 1 else ''} had the same name as an existing type but different layers or "
            f"geometry, so {'they were' if n != 1 else 'it was'} pasted as {names}. Check them in the Types panel."
        )
    differing = sorted(name for names in resources.differing.values() for name in names)
    if differing:
        parts.append(
            "These materials or styles have the same name as existing ones but differ, so they were kept as "
            "separate copies: " + ", ".join(f"'{n}'" for n in differing) + "."
        )
    return " ".join(parts), ("WARNING" if plan.renamed or differing else "INFO")


def types_of(elements) -> list[ifcopenshell.entity_instance]:
    """The element types of the given occurrences, each once, in a stable order."""
    seen: dict[int, ifcopenshell.entity_instance] = {}
    for element in elements:
        element_type = ifcopenshell.util.element.get_type(element)
        if element_type is not None and element_type.is_a("IfcTypeProduct"):
            seen.setdefault(element_type.id(), element_type)
    return list(seen.values())


def forget_owner_cache() -> None:
    """Forget Bonsai's cached owner-history user and application ids.

    Bonsai caches the user and the application id together with one file, but the two ids are stored at different
    moments: after the copy wrote the clipboard (a different file), the first owner history in the destination
    used the clipboard's application id, which in the destination is an unrelated entity (seen as an
    IfcOwnerHistory whose OwningApplication is an IfcDirection in an IFC2X3 file). Call before and after
    working in the clipboard file."""
    try:
        from bonsai.bim.handler import SettingsCache
    except ImportError:
        return
    SettingsCache.APPLICATION_ID = None
    SettingsCache.USER_ID = None
    SettingsCache._file = None


def copy_units(source: ifcopenshell.file, clipboard: ifcopenshell.file) -> None:
    """Give the clipboard the source file's unit assignment (or Bonsai's default units if it has none)."""
    project = clipboard.by_type("IfcProject")[0]
    units = ifcopenshell.util.unit.get_unit_assignment(source)
    if units is None:
        ifcopenshell.api.run("unit.assign_unit", clipboard)
        return
    project.UnitsInContext = clipboard.add(units)


def _length_unit_name(ifc_file: ifcopenshell.file) -> str | None:
    unit = ifcopenshell.util.unit.get_project_unit(ifc_file, "LENGTHUNIT")
    if unit is None:
        return None
    if unit.is_a("IfcSIUnit"):
        return f"{unit.Prefix or ''}METER"
    return unit.Name  # A conversion-based unit such as "foot" or "inch".


def match_length_units(clipboard: ifcopenshell.file, ifc: ifcopenshell.file) -> ifcopenshell.file:
    """Return the clipboard in the destination's length unit (append_asset copies values without converting)."""
    clip_scale = ifcopenshell.util.unit.calculate_unit_scale(clipboard)
    dest_scale = ifcopenshell.util.unit.calculate_unit_scale(ifc)
    if abs(clip_scale - dest_scale) <= 1e-12 * max(clip_scale, dest_scale):
        return clipboard
    target = _length_unit_name(ifc)
    if target is None:
        return clipboard
    return ifcopenshell.util.unit.convert_file_length_units(clipboard, target_units=target)
