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

# This file was generated with the assistance of an AI coding tool.
"""Type-first modelling (diana-bonsai-fork, proposal 20): the IFC side, with no Blender in it.

- Make Type: turn a modelled object into a type and keep the object as its first copy. Its shape becomes the
  type's shape (IfcRepresentationMap) and the object maps it, so editing any copy edits them all.
- Type link check and repair: find copies whose shape is not linked to their type, empty type shapes, and copies
  with a private shape identical to their type's, and relink them. Shapes are only ever relinked when they are
  geometrically identical (same vertices to 0.5 mm, same faces, same surface styles), so a repair never changes
  what the model looks like.
- Match Properties: copy psets from one element to another.
- Type names: suggest the next free name in Martin's littera style (D10-1 -> D10-2, BSK01 -> BSK02).

Judgment calls are listed in the module docstrings below and in the batch report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.api.owner
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.guid
import ifcopenshell.util.attribute
import ifcopenshell.util.element
import ifcopenshell.util.pset
import ifcopenshell.util.type

PARAMETRIC_SETS = ("IfcMaterialLayerSet", "IfcMaterialProfileSet")
PARAMETRIC_USAGES = ("IfcMaterialLayerSetUsage", "IfcMaterialProfileSetUsage")


class TypeToolsError(Exception):
    """A refusal with a message the user can read."""


# ----------------------------------------------------------------------------------------------------------
# Small IFC helpers
# ----------------------------------------------------------------------------------------------------------


def is_ifc2x3(file: ifcopenshell.file) -> bool:
    return file.schema == "IFC2X3"


def type_class_for(element: ifcopenshell.entity_instance) -> str | None:
    """The type class for an occurrence: IfcFurniture -> IfcFurnitureType, IFC2X3 IfcDoor -> IfcDoorStyle."""
    classes = ifcopenshell.util.type.get_applicable_types(element.is_a(), schema=element.file.schema)
    if not classes:
        return None
    preferred = element.is_a() + "Type"
    return preferred if preferred in classes else classes[0]


def predefined_type_for(file: ifcopenshell.file, type_class: str, element: ifcopenshell.entity_instance) -> str | None:
    """The occurrence's PredefinedType if the type class accepts it, else NOTDEFINED (None if it has none)."""
    declaration = ifcopenshell.schema_by_name(file.schema).declaration_by_name(type_class)
    try:
        attribute = declaration.attribute_by_index(declaration.attribute_index("PredefinedType"))
    except Exception:
        return None
    items = ifcopenshell.util.attribute.get_enum_items(attribute)
    value = getattr(element, "PredefinedType", None)
    if value and value in items:
        return value
    return "NOTDEFINED" if "NOTDEFINED" in items else None


def types_owning_map(rmap: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
    return [i for i in rmap.file.get_inverse(rmap) if i.is_a("IfcTypeProduct")]


def mapped_items(representation: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
    return [i for i in (representation.Items or ()) if i.is_a("IfcMappedItem")]


def is_mapped(representation: ifcopenshell.entity_instance) -> bool:
    items = representation.Items or ()
    return bool(items) and all(i.is_a("IfcMappedItem") for i in items)


def _is_identity_placement(placement) -> bool:
    if placement is None:
        return True
    if placement.is_a("IfcAxis2Placement2D") or placement.is_a("IfcAxis2Placement3D"):
        loc = placement.Location.Coordinates if placement.Location else (0, 0, 0)
        if any(abs(c) > 1e-9 for c in loc):
            return False
        axis = getattr(placement, "Axis", None)
        ref = getattr(placement, "RefDirection", None)
        if axis and tuple(round(c, 9) for c in axis.DirectionRatios) not in ((0, 0, 1), (0.0, 0.0, 1.0)):
            return False
        if ref and tuple(round(c, 9) for c in ref.DirectionRatios)[:2] not in ((1, 0), (1.0, 0.0)):
            return False
        return True
    return False


def _is_identity_operator(op) -> bool:
    if op is None:
        return True
    if op.LocalOrigin and any(abs(c) > 1e-9 for c in op.LocalOrigin.Coordinates):
        return False
    scale = getattr(op, "Scale", None)
    if scale not in (None, 1, 1.0):
        return False
    for attr in ("Scale2", "Scale3"):
        s = getattr(op, attr, None)
        if s not in (None, 1, 1.0):
            return False
    for attr, expected in (("Axis1", (1, 0, 0)), ("Axis2", (0, 1, 0)), ("Axis3", (0, 0, 1))):
        d = getattr(op, attr, None)
        if (
            d
            and tuple(round(c, 9) for c in d.DirectionRatios)
            != tuple(float(x) for x in expected)[: len(d.DirectionRatios)]
        ):
            return False
    return True


def is_plain_mapping(item: ifcopenshell.entity_instance) -> bool:
    """A mapped item whose shape lands exactly where the map's shape is (no offset, turn or scale)."""
    return _is_identity_operator(item.MappingTarget) and _is_identity_placement(item.MappingSource.MappingOrigin)


def representation_users(representation: ifcopenshell.entity_instance) -> set[ifcopenshell.entity_instance]:
    """Products and types that use this representation directly (not through a map)."""
    users = set()
    for inv in representation.file.get_inverse(representation):
        if inv.is_a("IfcProductDefinitionShape"):
            users.update(inv.ShapeOfProduct or ())
        elif inv.is_a("IfcRepresentationMap"):
            users.update(types_owning_map(inv))
    return users


def map_users(rmap: ifcopenshell.entity_instance) -> set[ifcopenshell.entity_instance]:
    """Products that show this map's shape through a mapped item."""
    users = set()
    for item in rmap.MapUsage or ():
        for rep in item.file.get_inverse(item):
            if not rep.is_a("IfcShapeRepresentation"):
                continue
            for pds in rep.OfProductRepresentation or ():
                users.update(pds.ShapeOfProduct or ())
    return users


def copy_representation_with_styles(
    file: ifcopenshell.file, representation: ifcopenshell.entity_instance
) -> ifcopenshell.entity_instance:
    """Deep copy of a shape representation, keeping its surface styles (styled items point at items, so a plain
    copy_deep loses them) and sharing contexts and named profiles, as Bonsai's own copy does."""
    copied: dict[int, ifcopenshell.entity_instance] = {}
    new = ifcopenshell.util.element.copy_deep(
        file,
        representation,
        exclude=["IfcGeometricRepresentationContext"],
        exclude_callback=lambda a: a.is_a("IfcProfileDef") and bool(a.ProfileName),
        copied_entities=copied,
    )
    for old_id, new_entity in list(copied.items()):
        old = file.by_id(old_id)
        if not old.is_a("IfcRepresentationItem"):
            continue
        for styled in old.StyledByItem or ():
            file.create_entity("IfcStyledItem", Item=new_entity, Styles=styled.Styles, Name=styled.Name)
    return new


def associate_material(
    file: ifcopenshell.file, product: ifcopenshell.entity_instance, material: ifcopenshell.entity_instance
) -> None:
    """Associate an existing material (or set) with a product as is. ifcopenshell.api.material.assign_material
    would build a new, empty set when given a set, so the association is made directly."""
    file.create_entity(
        "IfcRelAssociatesMaterial",
        GlobalId=ifcopenshell.guid.new(),
        OwnerHistory=ifcopenshell.api.owner.create_owner_history(file),
        RelatedObjects=[product],
        RelatingMaterial=material,
    )


def dissociate_material(file: ifcopenshell.file, product: ifcopenshell.entity_instance) -> None:
    """Remove the product from its own material association without deleting the material."""
    for rel in list(getattr(product, "HasAssociations", ()) or ()):
        if not rel.is_a("IfcRelAssociatesMaterial"):
            continue
        others = [o for o in rel.RelatedObjects if o != product]
        if others:
            rel.RelatedObjects = others
        else:
            history = rel.OwnerHistory
            file.remove(rel)
            if history:
                ifcopenshell.util.element.remove_deep2(file, history)


def _detach_representation(
    file: ifcopenshell.file, product: ifcopenshell.entity_instance, representation: ifcopenshell.entity_instance
) -> None:
    """Take a representation off a product without deleting it (unassign_representation would also delete shape
    aspects when the product's last representation goes)."""
    pds = product.Representation
    remaining = [r for r in pds.Representations if r != representation]
    if remaining:
        pds.Representations = remaining
        return
    aspects = list(getattr(pds, "HasShapeAspects", ()) or ())
    if aspects:
        raise TypeToolsError("internal: shape aspects must be moved before the last representation is detached")
    product.Representation = None
    file.remove(pds)


# ----------------------------------------------------------------------------------------------------------
# Names
# ----------------------------------------------------------------------------------------------------------

_BLENDER_SUFFIX = re.compile(r"\.\d{3}$")
_TRAILING_NUMBER = re.compile(r"^(.*?)(\d+)$")


def clean_name(name: str | None, ifc_class: str = "") -> str:
    """A name worth suggesting: no Blender .001 suffix, no 'IfcFurniture/' prefix, and not just the class name."""
    if not name:
        return ""
    name = _BLENDER_SUFFIX.sub("", name.strip())
    if "/" in name and name.split("/", 1)[0].startswith("Ifc"):
        name = name.split("/", 1)[1]
    bare = ifc_class[3:] if ifc_class.startswith("Ifc") else ifc_class
    if name.lower() in {ifc_class.lower(), bare.lower(), "unnamed", ""}:
        return ""
    return name


def existing_type_names(file: ifcopenshell.file) -> set[str]:
    return {t.Name for t in file.by_type("IfcTypeProduct") if t.Name}


def next_type_name(file: ifcopenshell.file, name: str) -> str:
    """The next free variant of a type name. The first word is the type mark: its last number is counted up
    (D10-1 -> D10-2, D9-1-2 -> D9-1-3, BSK01 -> BSK02) and the description after it is kept. A name with no
    number gets ' 2', ' 3' ... added."""
    taken = existing_type_names(file)
    taken_marks = {n.split(" ", 1)[0] for n in taken}
    head, sep, tail = (name or "").strip().partition(" ")
    match = _TRAILING_NUMBER.match(head)
    if match:
        prefix, digits = match.groups()
        number = int(digits)
        while True:
            number += 1
            mark = f"{prefix}{str(number).zfill(len(digits))}"
            candidate = mark + sep + tail
            if mark not in taken_marks and candidate not in taken:
                return candidate
    base = (name or "Type").strip()
    number = 1
    while True:
        number += 1
        candidate = f"{base} {number}"
        if candidate not in taken:
            return candidate


def name_problem(file: ifcopenshell.file, name: str, type_class: str) -> str | None:
    """Why this name cannot be used for a new type of this class, or None."""
    if not name.strip():
        return "Give the type a name, for example its type mark (D10-1) and a short description."
    for t in file.by_type(type_class):
        if (t.Name or "").strip() == name.strip():
            return f"A {type_class[3:]} called '{name}' already exists. Choose another name, or use Paint Type."
    return None


# ----------------------------------------------------------------------------------------------------------
# Make Type (from an object that has no type yet)
# ----------------------------------------------------------------------------------------------------------


def make_type_refusal(element: ifcopenshell.entity_instance) -> str | None:
    """Why Make Type cannot run on this element, or None."""
    if not element.is_a("IfcElement") and not element.is_a("IfcProduct"):
        return "Only building elements and other products can become a type."
    if element.is_a("IfcOpeningElement") or element.is_a("IfcSpatialElement") or element.is_a("IfcAnnotation"):
        return f"A {element.is_a()[3:]} cannot have a type."
    if ifcopenshell.util.element.get_type(element):
        return "This object already has a type. Use New Type from This Copy to start a new type from it."
    if not type_class_for(element):
        return f"IFC has no type class for {element.is_a()}."
    material = ifcopenshell.util.element.get_material(element, should_inherit=False)
    if material and material.is_a() in PARAMETRIC_USAGES:
        return None  # walls, slabs, members: the type carries the layers/profile, not a shape
    pds = element.Representation
    if not pds or not pds.Representations:
        return "This object has no shape to make a type from."
    if getattr(pds, "HasShapeAspects", None) and is_ifc2x3(element.file):
        return "This IFC2X3 object has shape aspects, which cannot move to a type in IFC2X3."
    for rep in pds.Representations:
        for item in mapped_items(rep):
            if not is_plain_mapping(item):
                return "This object's shape is placed through an offset or scaled mapping, which Make Type does not handle."
    return None


def make_type(
    file: ifcopenshell.file, element: ifcopenshell.entity_instance, name: str
) -> ifcopenshell.entity_instance:
    """Create a type from an untyped element. The element's shapes become the type's shapes (moved, not copied,
    so the geometry, styles and Bonsai's mesh link stay the same); its own material moves to the type; its
    classification references are also given to the type. The caller then assigns the type to the element
    (core.type.assign_type), which maps the shapes back onto it.

    Returns the new type."""
    refusal = make_type_refusal(element)
    if refusal:
        raise TypeToolsError(refusal)
    type_class = type_class_for(element)
    assert type_class
    problem = name_problem(file, name, type_class)
    if problem:
        raise TypeToolsError(problem)

    predefined = predefined_type_for(file, type_class, element)
    kwargs = {"ifc_class": type_class, "name": name.strip()}
    if predefined:
        kwargs["predefined_type"] = predefined
    element_type = ifcopenshell.api.root.create_entity(file, **kwargs)
    if predefined == "USERDEFINED" and hasattr(element_type, "ElementType"):
        element_type.ElementType = getattr(element, "ObjectType", None)
    if getattr(element, "Description", None) and hasattr(element_type, "Description"):
        element_type.Description = element.Description

    material = ifcopenshell.util.element.get_material(element, should_inherit=False)
    if material and material.is_a() in PARAMETRIC_USAGES:
        # The type carries the layer or profile set; the element keeps its usage (and its own body).
        material_set = getattr(material, "ForLayerSet", None) or getattr(material, "ForProfileSet", None)
        associate_material(file, element_type, material_set)
    else:
        _move_shapes_to_type(file, element, element_type)
        if material:
            associate_material(file, element_type, material)
            dissociate_material(file, element)

    for rel in list(getattr(element, "HasAssociations", ()) or ()):
        if rel.is_a("IfcRelAssociatesClassification") and element_type not in rel.RelatedObjects:
            rel.RelatedObjects = list(rel.RelatedObjects) + [element_type]
    return element_type


def _move_shapes_to_type(
    file: ifcopenshell.file, element: ifcopenshell.entity_instance, element_type: ifcopenshell.entity_instance
) -> None:
    pds = element.Representation
    representations = list(pds.Representations)
    new_maps: list[ifcopenshell.entity_instance] = []
    to_detach: list[ifcopenshell.entity_instance] = []
    body_map = None
    for rep in representations:
        if is_mapped(rep):
            items = mapped_items(rep)
            source = items[0].MappingSource
            if len(items) == 1 and not types_owning_map(source):
                # An orphan map (typical of imported files): the new type adopts it as it is.
                if source not in new_maps:
                    new_maps.append(source)
                continue
            # The shape belongs to another type: the new type gets its own copy.
            copy = copy_representation_with_styles(file, source.MappedRepresentation)
            new_maps.append(_add_map(file, element_type, copy, register=False))
            continue
        if representation_users(rep) == {element}:
            to_detach.append(rep)
        else:
            copy = copy_representation_with_styles(file, rep)
            new_maps.append(_add_map(file, element_type, copy, register=False))

    for rep in to_detach:
        rmap = _add_map(file, element_type, rep, register=False)
        new_maps.append(rmap)
        if rep.RepresentationIdentifier == "Body" and body_map is None:
            body_map = rmap

    # Shape aspects (IFC4) move to the type's body map, so they are not deleted with the element's shapes.
    if body_map is None and new_maps:
        body_map = new_maps[0]
    for aspect in list(getattr(pds, "HasShapeAspects", ()) or ()):
        aspect.PartOfProductDefinitionShape = body_map

    for rep in to_detach:
        _detach_representation(file, element, rep)
    element_type.RepresentationMaps = new_maps or None
    ifcopenshell.api.owner.update_owner_history(file, element=element_type)


def _add_map(
    file: ifcopenshell.file,
    element_type: ifcopenshell.entity_instance,
    representation: ifcopenshell.entity_instance,
    register: bool = True,
) -> ifcopenshell.entity_instance:
    origin = file.createIfcAxis2Placement3D(
        file.createIfcCartesianPoint((0.0, 0.0, 0.0)),
        file.createIfcDirection((0.0, 0.0, 1.0)),
        file.createIfcDirection((1.0, 0.0, 0.0)),
    )
    rmap = file.create_entity("IfcRepresentationMap", MappingOrigin=origin, MappedRepresentation=representation)
    if register:
        element_type.RepresentationMaps = list(element_type.RepresentationMaps or ()) + [rmap]
    return rmap


# ----------------------------------------------------------------------------------------------------------
# Shape identity (for the repair: only identical shapes are ever relinked)
# ----------------------------------------------------------------------------------------------------------

GRID = 0.0005  # metres: vertices equal to half a millimetre count as the same point


class ShapeComparer:
    """Compares representations by their tessellated geometry and surface styles, with a cache."""

    def __init__(self, file: ifcopenshell.file):
        self.file = file
        self.cache: dict[int, object] = {}
        self._settings = None

    def _geom_settings(self):
        if self._settings is None:
            import ifcopenshell.geom

            settings = ifcopenshell.geom.settings()
            # Coarse meshing is enough to tell shapes apart (identical input meshes identically) and is much
            # faster on curved solids.
            settings.set("mesher-linear-deflection", 0.02)
            settings.set("mesher-angular-deflection", 0.5)
            self._settings = settings
        return self._settings

    def _styles(self, representation) -> tuple:
        styles = set()
        queue = list(representation.Items or ())
        seen = set()
        while queue:
            item = queue.pop()
            if item.id() in seen:
                continue
            seen.add(item.id())
            if item.is_a("IfcMappedItem"):
                queue.extend(item.MappingSource.MappedRepresentation.Items or ())
                continue
            for styled in item.StyledByItem or ():
                for style in styled.Styles or ():
                    if style.is_a("IfcPresentationStyleAssignment"):
                        styles.update(s.id() for s in style.Styles if hasattr(s, "id"))
                    else:
                        styles.add(style.id())
            for attr in ("FirstOperand", "SecondOperand"):
                operand = getattr(item, attr, None)
                if operand is not None and operand.is_a("IfcRepresentationItem"):
                    queue.append(operand)
        return tuple(sorted(styles))

    def fingerprint(self, representation):
        rid = representation.id()
        if rid in self.cache:
            return self.cache[rid]
        result = None
        try:
            import ifcopenshell.geom
            import numpy as np

            shape = ifcopenshell.geom.create_shape(self._geom_settings(), representation)
            geometry = getattr(shape, "geometry", shape)
            verts = np.asarray(geometry.verts, dtype=float).reshape(-1, 3)
            faces = np.asarray(geometry.faces, dtype=int).reshape(-1, 3)
            snapped = np.round(verts / GRID).astype(np.int64)
            if len(faces):
                tri = snapped[faces]  # (n, 3, 3)
                # Order the corners of each triangle, then the triangles, so vertex order does not matter.
                keys = [tuple(sorted(map(tuple, t))) for t in tri.tolist()]
                keys.sort()
                face_key = hash(tuple(keys))
            else:
                face_key = 0
            edges = np.asarray(getattr(geometry, "edges", ()), dtype=int).reshape(-1, 2)
            if len(edges):
                seg = snapped[edges]
                edge_keys = sorted(tuple(sorted(map(tuple, e))) for e in seg.tolist())
                edge_key = hash(tuple(edge_keys))
            else:
                edge_key = 0
            unique = sorted(set(map(tuple, snapped.tolist())))
            if not unique:
                return self.cache.setdefault(rid, None)
            result = (len(unique), hash(tuple(unique)), len(faces), face_key, len(edges), edge_key)
            result += (self._styles(representation),)
        except Exception:
            result = None
        self.cache[rid] = result
        return result

    def structural_key(self, representation):
        """The representation's data as nested tuples (entity ids left out, floats rounded), styles included.
        Equal keys mean the same shape written the same way; this also covers 2D shapes the mesher cannot
        tessellate (text, annotation curves)."""
        rid = representation.id()
        cache_key = ("s", rid)
        if cache_key in self.cache:
            return self.cache[cache_key]
        memo: dict[int, object] = {}

        def walk(value):
            if isinstance(value, ifcopenshell.entity_instance):
                eid = value.id()
                if eid and eid in memo:
                    return memo[eid]
                if value.is_a("IfcRepresentationContext") or value.is_a("IfcNamedUnit"):
                    return ("ref", value.is_a(), eid)
                if not eid:  # a typed value such as IfcLabel('x')
                    return (value.is_a(), walk(value.wrappedValue))
                memo[eid] = ("cycle", eid)
                out = [value.is_a()] + [walk(a) for a in value]
                if value.is_a("IfcRepresentationItem"):
                    styles = []
                    for styled in value.StyledByItem or ():
                        for style in styled.Styles or ():
                            styles.append(style.id())
                    out.append(tuple(sorted(styles)))
                result = tuple(out)
                memo[eid] = result
                return result
            if isinstance(value, float):
                return round(value, 6)
            if isinstance(value, (tuple, list)):
                return tuple(walk(v) for v in value)
            return value

        try:
            key = hash(walk(representation))
        except Exception:
            key = None
        self.cache[cache_key] = key
        return key

    @staticmethod
    def _item_classes(representation) -> tuple:
        return tuple(sorted(i.is_a() for i in representation.Items or ()))

    def same(self, rep_a, rep_b) -> bool:
        if rep_a == rep_b:
            return True
        if rep_a.RepresentationType != rep_b.RepresentationType:
            return False
        ka = self.structural_key(rep_a)
        if ka is not None and ka == self.structural_key(rep_b):
            return True
        # Written differently: only worth meshing if the items are of the same kinds (conservative: a solid and a
        # mesh of the same shape count as different, so nothing is relinked that might look different).
        if self._item_classes(rep_a) != self._item_classes(rep_b):
            return False
        a = self.fingerprint(rep_a)
        b = self.fingerprint(rep_b)
        return a is not None and a == b


# ----------------------------------------------------------------------------------------------------------
# Type link check and repair
# ----------------------------------------------------------------------------------------------------------

KIND_LABELS = {
    "unregistered": "Copies whose shape is not linked to their type",
    "own_shape": "Copies with their own shape instead of their type's",
    "empty_map": "Types with an empty shape",
    "unshared": "Types whose copies all have identical private shapes",
}


@dataclass
class Finding:
    kind: str
    type_id: int
    type_name: str
    element_ids: list[int] = field(default_factory=list)
    fixable: bool = False
    note: str = ""
    # What the fix does: list of (action, data) tuples, see apply_fixes.
    actions: list[tuple] = field(default_factory=list)


def _context_key(representation) -> tuple:
    """Shapes are matched per context, identifier and kind (a Body tessellation and a Body Annotation2D are two
    different shapes of one type)."""
    context = representation.ContextOfItems.id() if representation.ContextOfItems else 0
    return (context, representation.RepresentationIdentifier or "", representation.RepresentationType or "")


def _origin_matrix(rmap):
    import numpy as np

    origin = rmap.MappingOrigin
    if origin is None or _is_identity_placement(origin):
        return np.eye(4)
    try:
        import ifcopenshell.util.placement

        return np.asarray(ifcopenshell.util.placement.get_axis2placement(origin), dtype=float)
    except Exception:
        return None


def same_origin(map_a, map_b) -> bool:
    """Do two maps put their shape at the same place (MappingOrigin)? Relinking a copy from one map to the other
    keeps it where it is only then (review 2026-12-16)."""
    import numpy as np

    a, b = _origin_matrix(map_a), _origin_matrix(map_b)
    return a is not None and b is not None and bool(np.allclose(a, b, atol=1e-6))


def _single_mapped(rep) -> bool:
    """A representation that is exactly one mapped item: the only kind a relink may replace (a representation
    with more items would lose the others)."""
    items = rep.Items or ()
    return len(items) == 1 and items[0].is_a("IfcMappedItem")


def _type_is_parametric(element_type) -> bool:
    material = ifcopenshell.util.element.get_material(element_type, should_inherit=False)
    return bool(material and material.is_a() in PARAMETRIC_SETS)


def check_types(
    file: ifcopenshell.file, include_unshared: bool = False, comparer: ShapeComparer | None = None
) -> list[Finding]:
    """Scan every type in the file. Nothing is changed."""
    comparer = comparer or ShapeComparer(file)
    findings: list[Finding] = []
    for element_type in file.by_type("IfcTypeProduct"):
        if not hasattr(element_type, "RepresentationMaps"):
            continue
        # Only building elements: annotation types (tags, dimension chains) and spaces keep their own logic.
        occurrences = [o for o in ifcopenshell.util.element.get_types(element_type) if o.is_a("IfcElement")]
        maps = list(element_type.RepresentationMaps or ())
        name = element_type.Name or f"{element_type.is_a()} #{element_type.id()}"
        type_maps_by_context: dict[tuple, ifcopenshell.entity_instance] = {}
        for rmap in maps:
            rep = rmap.MappedRepresentation
            if not rep.Items:
                users = map_users(rmap)
                findings.append(
                    Finding(
                        "empty_map",
                        element_type.id(),
                        name,
                        [u.id() for u in users],
                        True,
                        f"Its {rep.RepresentationIdentifier or 'shape'} shape has no geometry; it is removed "
                        "(nothing visible changes).",
                        [("remove_map", rmap.id())],
                    )
                )
                continue
            type_maps_by_context.setdefault(_context_key(rep), rmap)

        if not occurrences:
            continue
        parametric = _type_is_parametric(element_type)

        unregistered: dict[tuple, dict[int, list]] = {}  # context key -> source map id -> [(occurrence, rep)]
        private: dict[tuple, list] = {}  # context key -> [(occurrence, rep)]
        all_private = True
        for occurrence in occurrences:
            pds = occurrence.Representation
            if not pds:
                all_private = False
                continue
            for rep in pds.Representations or ():
                items = mapped_items(rep)
                if items:
                    all_private = False
                    for item in items:
                        source = item.MappingSource
                        if source in maps:
                            continue
                        ctx = _context_key(source.MappedRepresentation)
                        unregistered.setdefault(ctx, {}).setdefault(source.id(), []).append((occurrence, rep))
                elif not parametric and _context_key(rep) in type_maps_by_context:
                    private.setdefault(_context_key(rep), []).append((occurrence, rep))

        for ctx, sources in unregistered.items():
            type_map = type_maps_by_context.get(ctx)
            source_maps = [file.by_id(i) for i in sources]
            if type_map is None:
                # The type has no shape here. Register one source map if every copy uses the same shape.
                first = source_maps[0]
                owned_elsewhere = [t for t in types_owning_map(first) if t != element_type]
                same = all(comparer.same(first.MappedRepresentation, m.MappedRepresentation) for m in source_maps[1:])
                elements = [o.id() for users in sources.values() for o, _ in users]
                if owned_elsewhere:
                    findings.append(
                        Finding(
                            "unregistered",
                            element_type.id(),
                            name,
                            elements,
                            False,
                            f"The copies use the shape of another type ({owned_elsewhere[0].Name}). Give them "
                            "the right type with Paint Type, or start a new type with New Type from This Copy.",
                        )
                    )
                elif same and all(
                    same_origin(first, m) and all(_single_mapped(r) for _, r in sources[m.id()])
                    for m in source_maps[1:]
                ):
                    actions = [("register_map", element_type.id(), first.id())]
                    for m in source_maps[1:]:
                        for occurrence, rep in sources[m.id()]:
                            actions.append(("relink", occurrence.id(), rep.id(), first.id()))
                    findings.append(
                        Finding(
                            "unregistered",
                            element_type.id(),
                            name,
                            elements,
                            True,
                            "The shape the copies show is linked to the type, so editing the type reaches them.",
                            actions,
                        )
                    )
                elif same:
                    findings.append(
                        Finding(
                            "unregistered",
                            element_type.id(),
                            name,
                            elements,
                            False,
                            "The copies show the same shape, but stored with different origins or combined with "
                            "other shapes. Relinking could move them, so they are left as they are.",
                        )
                    )
                else:
                    findings.append(
                        Finding(
                            "unregistered",
                            element_type.id(),
                            name,
                            elements,
                            False,
                            f"The copies of this type use {len(source_maps)} different shapes, so no single shape "
                            "can be the type's. Select one copy of each shape and use New Type from This Copy.",
                        )
                    )
                continue
            fixable_actions = []
            fixable_elements = []
            other_elements = []
            placed_elements = []
            for source in source_maps:
                if comparer.same(source.MappedRepresentation, type_map.MappedRepresentation):
                    for occurrence, rep in sources[source.id()]:
                        if same_origin(source, type_map) and _single_mapped(rep):
                            fixable_actions.append(("relink", occurrence.id(), rep.id(), type_map.id()))
                            fixable_elements.append(occurrence.id())
                        else:
                            placed_elements.append(occurrence.id())
                else:
                    other_elements.extend(o.id() for o, _ in sources[source.id()])
            if placed_elements:
                findings.append(
                    Finding(
                        "unregistered",
                        element_type.id(),
                        name,
                        placed_elements,
                        False,
                        "These copies show the type's shape, but stored with another origin or combined with other "
                        "shapes. Relinking could move them, so they are left as they are.",
                    )
                )
            if fixable_elements:
                findings.append(
                    Finding(
                        "unregistered",
                        element_type.id(),
                        name,
                        fixable_elements,
                        True,
                        "These copies show a duplicate of the type's shape; they are linked to the type's own shape.",
                        fixable_actions,
                    )
                )
            if other_elements:
                findings.append(
                    Finding(
                        "unregistered",
                        element_type.id(),
                        name,
                        other_elements,
                        False,
                        "These copies show a different shape than their type. Use New Type from This Copy, or "
                        "Paint Type to give them the type's shape.",
                    )
                )

        for ctx, pairs in private.items():
            type_map = type_maps_by_context[ctx]
            # A private shape sits in the copy's own axes; the type's map shows it there only if its origin is
            # the identity (review 2026-12-16). Otherwise the copies are listed, never moved.
            relinkable = _is_identity_placement(type_map.MappingOrigin)
            same = [(o, r) for o, r in pairs if relinkable and comparer.same(r, type_map.MappedRepresentation)]
            differ = [(o, r) for o, r in pairs if (o, r) not in same]
            if same:
                findings.append(
                    Finding(
                        "own_shape",
                        element_type.id(),
                        name,
                        [o.id() for o, _ in same],
                        True,
                        "These copies carry a private duplicate of the type's shape; they are linked to the type's.",
                        [("relink", o.id(), r.id(), type_map.id()) for o, r in same],
                    )
                )
            if differ:
                findings.append(
                    Finding(
                        "own_shape",
                        element_type.id(),
                        name,
                        [o.id() for o, _ in differ],
                        False,
                        (
                            "These copies have their own shape, different from the type's. Editing the type does not "
                            "change them. Leave them, or use New Type from This Copy."
                            if relinkable
                            else "These copies have their own shape. The type stores its shape with an offset origin, "
                            "so they are not relinked automatically (it could move them)."
                        ),
                    )
                )

        if include_unshared and not maps and not parametric and all_private and len(occurrences) > 1:
            finding = _check_unshared(file, element_type, name, occurrences, comparer)
            if finding:
                findings.append(finding)
    return _merge(findings)


def _merge(findings: list[Finding]) -> list[Finding]:
    """One line per type, kind and outcome (a type with a Body and a Plan shape gives one finding, not two)."""
    merged: dict[tuple, Finding] = {}
    for finding in findings:
        key = (finding.kind, finding.type_id, finding.fixable, finding.note)
        if key not in merged:
            merged[key] = finding
            continue
        target = merged[key]
        target.element_ids += [i for i in finding.element_ids if i not in target.element_ids]
        target.actions += [a for a in finding.actions if a not in target.actions]
    return list(merged.values())


def _check_unshared(file, element_type, name, occurrences, comparer) -> Finding | None:
    first = occurrences[0]
    if not first.Representation:
        return None
    first_reps = {_context_key(r): r for r in first.Representation.Representations}
    if len(first_reps) != len(first.Representation.Representations):
        return None  # two shapes in one context: leave it alone
    if any(getattr(o.Representation, "HasShapeAspects", None) for o in occurrences if o.Representation):
        return None
    for occurrence in occurrences:
        if not occurrence.Representation:
            return None
        material = ifcopenshell.util.element.get_material(occurrence, should_inherit=False)
        if material and material.is_a() in PARAMETRIC_USAGES:
            return None
        reps = {_context_key(r): r for r in occurrence.Representation.Representations}
        if reps.keys() != first_reps.keys():
            return None
        for ctx, rep in reps.items():
            if representation_users(rep) != {occurrence}:
                return None
    for occurrence in occurrences[1:]:
        reps = {_context_key(r): r for r in occurrence.Representation.Representations}
        for ctx, rep in reps.items():
            if not comparer.same(rep, first_reps[ctx]):
                return None
    actions = [("share", element_type.id(), first.id())]
    return Finding(
        "unshared",
        element_type.id(),
        name,
        [o.id() for o in occurrences],
        True,
        f"All {len(occurrences)} copies have identical private shapes. The first copy's shape becomes the type's "
        "and every copy shows it, so editing the type reaches them all.",
        actions,
    )


def apply_fixes(file: ifcopenshell.file, findings: list[Finding]) -> dict:
    """Apply the fixable findings. Returns {"types": set of type ids, "elements": set of element ids,
    "removed_shapes": int}."""
    touched_types: set[int] = set()
    touched_elements: set[int] = set()
    removed = 0
    for finding in findings:
        if not finding.fixable:
            continue
        for action in finding.actions:
            kind = action[0]
            if kind == "register_map":
                _, type_id, map_id = action
                element_type = file.by_id(type_id)
                rmap = file.by_id(map_id)
                if rmap not in (element_type.RepresentationMaps or ()):
                    element_type.RepresentationMaps = list(element_type.RepresentationMaps or ()) + [rmap]
                touched_types.add(type_id)
            elif kind == "relink":
                _, element_id, rep_id, map_id = action
                element = file.by_id(element_id)
                try:
                    old = file.by_id(rep_id)
                except RuntimeError:
                    continue
                rmap = file.by_id(map_id)
                new = ifcopenshell.api.geometry.map_representation(file, representation=rmap.MappedRepresentation)
                # Keep the copy's own mapping transform (offset, turn, scale or mirror written by the exporter):
                # without it the relinked copy would jump to the map's origin (review 2026-12-16).
                old_items = old.Items or ()
                if len(old_items) == 1 and old_items[0].is_a("IfcMappedItem"):
                    target = old_items[0].MappingTarget
                    if target is not None and not _is_identity_operator(target):
                        identity = new.Items[0].MappingTarget
                        new.Items[0].MappingTarget = ifcopenshell.util.element.copy_deep(file, target)
                        ifcopenshell.util.element.remove_deep2(file, identity)
                pds = element.Representation
                pds.Representations = [new if r == old else r for r in pds.Representations]
                ifcopenshell.api.geometry.remove_representation(file, representation=old)
                removed += 1
                touched_elements.add(element_id)
                touched_types.add(finding.type_id)
            elif kind == "remove_map":
                _, map_id = action
                rmap = file.by_id(map_id)
                owner = types_owning_map(rmap)
                users = map_users(rmap)
                rep = rmap.MappedRepresentation
                for element_type in owner:
                    ifcopenshell.api.geometry.unassign_representation(file, product=element_type, representation=rep)
                if not file.get_total_inverses(rep):
                    ifcopenshell.api.geometry.remove_representation(file, representation=rep)
                removed += 1
                touched_elements.update(u.id() for u in users)
                touched_types.add(finding.type_id)
            elif kind == "share":
                _, type_id, first_id = action
                element_type = file.by_id(type_id)
                first = file.by_id(first_id)
                occurrences = [o for o in ifcopenshell.util.element.get_types(element_type) if o.is_a("IfcProduct")]
                first_reps = list(first.Representation.Representations)
                for occurrence in occurrences:
                    if occurrence == first:
                        continue
                    for rep in list(occurrence.Representation.Representations):
                        ifcopenshell.api.geometry.unassign_representation(file, product=occurrence, representation=rep)
                        ifcopenshell.api.geometry.remove_representation(file, representation=rep)
                        removed += 1
                for rep in first_reps:
                    _detach_representation(file, first, rep)
                for rep in first_reps:
                    # Maps every occurrence of the type (the first one included) onto the new map.
                    ifcopenshell.api.geometry.assign_representation(file, product=element_type, representation=rep)
                touched_types.add(type_id)
                touched_elements.update(o.id() for o in occurrences)
    return {"types": touched_types, "elements": touched_elements, "removed_shapes": removed}


# ----------------------------------------------------------------------------------------------------------
# Shape link of one copy (for the edit banner and Edit Type)
# ----------------------------------------------------------------------------------------------------------


@dataclass
class ShapeLink:
    element_type: ifcopenshell.entity_instance | None
    copies: int  # products showing this shape (the edited one included)
    linked_to_type: bool  # the shape is one of the type's own maps
    shared: bool  # the shape is mapped (shared), not private


def shape_link(element: ifcopenshell.entity_instance, representation: ifcopenshell.entity_instance) -> ShapeLink:
    """How the shape a copy shows is shared. `representation` is the resolved shape (what Bonsai links the mesh
    to), not the copy's mapped representation."""
    element_type = ifcopenshell.util.element.get_type(element) if element.is_a("IfcProduct") else element
    file = element.file
    maps = [i for i in file.get_inverse(representation) if i.is_a("IfcRepresentationMap")]
    if not maps:
        return ShapeLink(element_type, 1, False, False)
    users = set()
    for rmap in maps:
        users |= map_users(rmap)
    type_maps = set(element_type.RepresentationMaps or ()) if element_type is not None else set()
    return ShapeLink(element_type, len(users), any(m in type_maps for m in maps), True)


# ----------------------------------------------------------------------------------------------------------
# Match Properties: psets
# ----------------------------------------------------------------------------------------------------------

SKIPPED_PSET_PREFIXES = ("BBIM_", "Qto_", "EPset_Status")


def own_pset_names(element: ifcopenshell.entity_instance) -> list[str]:
    """The element's own property sets that make sense to copy (not quantities, not Bonsai's internal ones)."""
    psets = ifcopenshell.util.element.get_psets(element, psets_only=True, should_inherit=False)
    return sorted(n for n in psets if not n.startswith(SKIPPED_PSET_PREFIXES))


def pset_applies(file: ifcopenshell.file, pset_name: str, target: ifcopenshell.entity_instance) -> bool:
    """Standard psets (Pset_WallCommon ...) only go to the classes the IFC standard allows; custom ones anywhere."""
    if not pset_name.startswith("Pset_"):
        return True
    try:
        templates = ifcopenshell.util.pset.get_template(file.schema_identifier)
        if not templates.get_by_name(pset_name):
            return True
        return pset_name in templates.get_applicable_names(target.is_a(), pset_only=True, schema=file.schema)
    except Exception:
        return True


def copy_pset(
    file: ifcopenshell.file, source: ifcopenshell.entity_instance, target: ifcopenshell.entity_instance, name: str
) -> bool:
    """Copy one property set from source to target. Properties of the same name on the target are replaced,
    others on the target are kept. Values keep their IFC types (copied as entities). Returns False if skipped."""
    psets = ifcopenshell.util.element.get_psets(source, psets_only=True, should_inherit=False)
    if name not in psets:
        return False
    source_pset = file.by_id(psets[name]["id"])
    target_psets = ifcopenshell.util.element.get_psets(target, psets_only=True, should_inherit=False)
    if name in target_psets:
        target_pset = file.by_id(target_psets[name]["id"])
        # A property set shared with other elements (one IfcRelDefinesByProperties for many, as some exporters
        # write) gets a copy of its own first, so only the target changes (review 2026-12-16).
        if len(ifcopenshell.util.element.get_elements_by_pset(target_pset)) > 1:
            target_pset = ifcopenshell.api.pset.unshare_pset(file, products=[target], pset=target_pset)[0]
    else:
        target_pset = ifcopenshell.api.pset.add_pset(file, product=target, name=name)
    source_props = list(source_pset.HasProperties or ())
    if not source_props:
        return False
    replaced = {p.Name for p in source_props}
    kept = [p for p in target_pset.HasProperties or () if p.Name not in replaced]
    dropped = [p for p in target_pset.HasProperties or () if p.Name in replaced]
    copies = [
        ifcopenshell.util.element.copy_deep(
            file, p, exclude=["IfcNamedUnit", "IfcDerivedUnit", "IfcMonetaryUnit", "IfcPropertyEnumeration"]
        )
        for p in source_props
    ]
    target_pset.HasProperties = kept + copies
    for prop in dropped:
        if not file.get_total_inverses(prop):
            ifcopenshell.util.element.remove_deep2(file, prop)
    ifcopenshell.api.owner.update_owner_history(file, element=target_pset)
    return True
