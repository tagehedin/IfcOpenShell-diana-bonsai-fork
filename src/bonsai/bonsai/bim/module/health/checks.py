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

"""Model checks for the Save Guard and Modellkontroll (diana-bonsai-fork, batch 2, proposal 5).

Pure ifcopenshell, no bpy: every check takes an ifcopenshell.file and returns Findings, so the same code runs at
save time, in the Modellkontroll panel and in headless tests.

Two levels:
- QUICK rules run after every IFC save. They look only at the structure of the file (relationships, IDs,
  shapes) and walk each list once, so they stay well under half a second on large models.
- DEEP rules run only when the user presses "Check Model": the quick rules plus the schema check
  (ifcopenshell.validate), A-Sidan's own rules (one storey per element, littera on door/window types, millimetre
  units, doors/windows in a wall) and, optionally, an IDS file.

A rule never changes the model. Fixes live in fixes.py and only run when the user presses a Fix button.
"""

from __future__ import annotations

import collections
import gc
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Optional

import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.unit

ERROR = "ERROR"
WARNING = "WARNING"
NOTE = "NOTE"


@dataclass
class Rule:
    id: str
    title: str  # one line in the list, the count is put in front: "3 elements are not on a storey"
    explain: str  # what it means and what to do, full sentences
    severity: str = ERROR
    quick: bool = True  # runs on every save
    fix: str = ""  # fix id in fixes.py, "" = no automatic fix
    fix_label: str = ""


@dataclass
class Item:
    element_id: int  # the element to select / zoom to (0 = nothing to select)
    text: str
    target_id: int = 0  # what a fix works on (a representation, an opening ...); 0 = the element
    fixable: bool = True  # False: the rule has a fix, but not for this item (it is only shown)
    object_name: str = ""  # Blender-side rules: the object (two objects may share one element)


@dataclass
class Finding:
    rule: Rule
    items: list[Item] = field(default_factory=list)


RULES: dict[str, Rule] = {}


def _rule(**kwargs) -> Rule:
    rule = Rule(**kwargs)
    RULES[rule.id] = rule
    return rule


DUPLICATE_GUID = _rule(
    id="duplicate_guid",
    title="elements share an ID (GlobalId) with another element",
    explain="Every element must have its own GlobalId. When two share one, Dalux, Solibri and BCF issues mix them "
    "up, and a later merge can drop one of them. It usually comes from copying outside Bonsai. "
    "The fix gives each copy a new ID; the oldest element keeps its ID, so existing BCF issues still find it.",
    fix="new_guid",
    fix_label="Give New IDs",
)
NO_STOREY = _rule(
    id="no_storey",
    title="elements are not on any storey",
    explain="These elements are in the model but not placed on a storey (no spatial container). Plans, schedules, "
    "the BIP StoreyName and other programs will miss them. The fix puts each one on the storey at its height. "
    "You can also do it by hand: select them and use Spatial > Assign Container.",
    fix="assign_storey",
    fix_label="Put on Storey at Its Height",
)
MANY_CONTAINERS = _rule(
    id="many_containers",
    title="elements are placed in two places at once",
    explain="An element may sit in one storey only, and a part of an assembly sits in its assembly, not also in a "
    "storey. Two places at once makes storey filters and quantities count it twice. Select it and assign it "
    "to one storey again (Spatial > Assign Container), or take it out of the assembly.",
)
OPENING_NO_HOST = _rule(
    id="opening_no_host",
    title="openings do not cut any wall or slab",
    explain="An opening (the hole for a door or window) must belong to a wall, slab or other host. These belong "
    "to nothing, usually left over after a wall was deleted. Empty ones can be removed safely. An opening "
    "that still holds a door or window is not removed: move that door or window into a wall first.",
    fix="remove_opening",
    fix_label="Remove Empty Openings",
)
EMPTY_SHAPE = _rule(
    id="empty_shape",
    title="shapes are empty",
    explain="A shape (representation) without geometry, or without its drawing context, is invalid IFC; other "
    "programs may refuse the file or skip the element. The fix removes shapes that have no geometry (the "
    "element itself stays). A shape that has geometry but no context is only shown: it comes from the "
    "program that wrote the file, so report it to whoever made it.",
    fix="remove_empty_shape",
    fix_label="Remove Empty Shapes",
)
DETACHED_SHAPE = _rule(
    id="detached_shape",
    title="shapes are attached to no element",
    explain="A whole element shape (product definition shape) that no element uses is invalid IFC; it is left "
    "over from earlier edits. The fix removes it.",
    fix="remove_orphan_shape",
    fix_label="Remove Detached Shapes",
)
ORPHAN_SHAPE = _rule(
    id="orphan_shape",
    title="shapes are not used by any element",
    explain="These shapes are left over from earlier edits and nothing uses them. They do no harm in other "
    "programs, but they make the file bigger. The fix removes them.",
    severity=WARNING,
    fix="remove_orphan_shape",
    fix_label="Remove Unused Shapes",
)
TYPE_LINK = _rule(
    id="type_link",
    title="elements have a broken link to their type",
    explain="An element must have at most one type, and a type link must name both the type and its elements. "
    "Otherwise schedules count the element wrongly and a change to the type does not reach it. Select the "
    "element and assign its type again (Object > Type).",
)
TYPE_SHAPE = _rule(
    id="type_shape",
    title="typed elements do not use their type's shape",
    explain="These elements have a type, but their shape is a private copy, or the shape of a different type. A "
    "change to the type will not reach them, and the file grows. Select one and assign its type again to "
    "get the type's shape back.",
    severity=WARNING,
    quick=False,
)
BROKEN_REL = _rule(
    id="broken_relation",
    title="relationships are broken",
    explain="A relationship (storey, type, opening, group or property link) is missing one of its ends. It is "
    "invalid IFC and has no meaning. The fix removes the broken relationships; no element is removed.",
    fix="remove_relation",
    fix_label="Remove Broken Relationships",
)
BAD_AGGREGATE = _rule(
    id="bad_aggregate",
    title="elements have a broken assembly or group structure",
    explain="An element can be part of only one assembly, an assembly cannot contain itself, and a Block copy "
    "must point to a Block that exists. Select the element and remove it from the assembly, or remove the "
    "Block copy and place it again.",
)
# Blender-side rules: filled by blender_checks in save_guard.py, listed here so the UI knows them.
EDITED_NOT_WRITTEN = _rule(
    id="edited_not_written",
    title="objects have shape edits that are not saved to the IFC",
    explain="These objects were edited in Blender (mesh edit or scale) but the change was never written to the "
    "IFC, so the saved file still has the old shape. The fix writes the current shape to the IFC; save "
    "again afterwards.",
    severity=WARNING,
    fix="write_edits",
    fix_label="Write Edits to IFC",
)
SHARED_ELEMENT = _rule(
    id="shared_element",
    title="Blender objects share one IFC element with another object",
    explain="Two Blender objects point to the same IFC element, usually after a plain Blender duplicate. Only one "
    "of them is saved, and edits to the other are lost or damage the first. Delete the extra copy and "
    "copy with Bonsai's Duplicate (Shift+D) instead.",
)
NOT_SAVED = _rule(
    id="not_saved",
    title="objects in the IFC model's collections are not IFC elements",
    explain="These objects sit among the model's storeys in the Outliner, but they are only Blender objects and "
    "are not saved in the IFC file. Assign an IFC class to them (Object > IFC Class) or move them out of "
    "the model's collections.",
    severity=WARNING,
    quick=False,
)
# Deep rules
SCHEMA = _rule(
    id="schema",
    title="schema errors (ifcopenshell.validate)",
    explain="The IFC schema check found data that breaks the IFC rules. Other programs may refuse such a file or "
    "read it differently. Each line names the element and the wrong value; select it and correct it, or "
    "ask for help if the cause is unclear.",
    quick=False,
)
NOT_ON_STOREY_LEVEL = _rule(
    id="not_on_storey_level",
    title="elements are placed on the building or site, not on a storey",
    explain="A-Sidan's rule: every building element sits on exactly one storey, and an element that spans "
    "several storeys is split per storey. These are placed directly on the site or building. That is valid "
    "IFC (site elements such as paving may stay), but building parts should go on a storey.",
    severity=NOTE,
    quick=False,
    fix="assign_storey",
    fix_label="Put on Storey at Its Height",
)
NOT_IN_WALL = _rule(
    id="not_in_wall",
    title="doors or windows are not in a wall",
    explain="These doors or windows do not fill an opening, so no wall is cut and the BIP StoreyName and "
    "schedules may not follow the wall. Place them again with the door/window tool into a wall, or ignore "
    "this if the door really stands free.",
    severity=WARNING,
    quick=False,
)
NO_LITTERA = _rule(
    id="no_littera",
    title="door or window types have no type mark",
    explain="A door or window type needs a type mark (e.g. D10-1 or F7) at the start of its name, or "
    "in its Tag, so that schedules, the BIP TypeID and drawing tags can show it. Rename the type so its "
    "name starts with the type mark (Object > Type > Edit).",
    severity=WARNING,
    quick=False,
)
BAD_LITTERA = _rule(
    id="bad_littera",
    title="door or window types have a type mark that is not a BIP code",
    explain="A type mark starts with a BIP code (bipkoder.se), then the module width and the variant: DS9-1 is "
    "a steel door (DS), 9M, variant 1. These types start with letters BIP does not have (e.g. DSN9-X), or a "
    "variant that is not a number. Each line says the valid type mark to use. A Troax mesh door is DS (steel "
    "door): write 'mesh' in the type name after the type mark. Nothing is renamed for you: rename the type yourself "
    "(Object > Type > Edit) so schedules, the BIP TypeID and drawing tags show the right code.",
    severity=WARNING,
    quick=False,
)
NO_TYPE = _rule(
    id="no_type",
    title="doors or windows have no type",
    explain="Doors and windows without a type get no type mark and are not counted in door and window schedules. "
    "Assign a type to them (Object > Type).",
    severity=WARNING,
    quick=False,
)
UNITS = _rule(
    id="units_mm",
    title="the project length unit is not millimetres",
    explain="A-Sidan works in millimetres. This project uses another length unit, so dimensions, schedules and "
    "exchanged files may show other numbers than you expect. Change it under Project > Units only at the "
    "start of a project.",
    severity=NOTE,
    quick=False,
)
WINDOW_TRIM_MISMATCH = _rule(
    id="window_trim_mismatch",
    title="windows do not fit the wall their type's trim is made for",
    explain="The window trim (reveal linings, window board, architraves, flashing) is part of the window type, made "
    "for one wall "
    "thickness and one Inset. These windows sit in another wall or at another Inset (moved, re-hosted, Inset "
    "changed or the wall type changed), so their reveal linings are too short or too long; or they face the other way, so the "
    "trim sits on the façade side (seen from the door/window data or the wall's layers). Nothing changes by itself. "
    "The fix gives each selected window the variant of its type made for its wall and room side (FO05-2 ...), "
    "making missing variants "
    "with proposed names; the original type is never renamed. Windows in a Block are left alone (change the "
    "Block's definition). In the Window Trim panel you can instead turn a window (Turn the Window).",
    severity=WARNING,
    fix="fit_window_trim",
    fix_label="Switch to Fitting Variant",
)
WINDOW_TRIM_STALE = _rule(
    id="window_trim_stale",
    title="window types have trim that is out of date",
    explain="The trim of these window types no longer matches the window (its size was changed another way, or a "
    "part switch was edited in the property panel). The fix builds the trim again for the type's wall. A type whose "
    "shape was edited by hand is only listed: its trim is no longer generated.",
    severity=WARNING,
    fix="rebuild_window_trim",
    fix_label="Rebuild Trim",
)
WINDOW_TRIM_LEGACY = _rule(
    id="window_trim_legacy",
    title="windows still have window trim from the old way (separate objects)",
    explain="Until 2026-12-16 the fork made the window trim as separate objects (IfcCovering) at every window, "
    "rebuilt on every save. Now the trim is part of the window type and nothing is made on save, so these old "
    "objects no longer follow the windows. The fix moves the trim into the window types (Upgrade "
    "Window Trim): the old objects are removed, windows in other walls get variants, drawings keep their "
    "trim setting. One step, Ctrl+Z undoes it.",
    severity=WARNING,
    fix="upgrade_window_trim",
    fix_label="Upgrade Window Trim",
)
DOOR_FODER_MISMATCH = _rule(
    id="door_foder_mismatch",
    title="doors sit in another wall than their type's architraves are made for",
    explain="These door types have architraves that follow the wall (Door Architraves panel): the architraves are "
    "part of the door type, made for one wall thickness and one Inset. The frame keeps the type's fixed depth. These doors sit in another "
    "wall or at another Inset (moved, re-hosted, Inset changed or the wall type changed), so the architraves float "
    "in front of the wall or inside it. Nothing changes by itself. The fix gives each door the variant of its type made "
    "for its wall (DT01-2 ...), making missing variants with proposed names; the original type is never renamed. "
    "Doors in a Block are left alone (change the Block's definition).",
    severity=WARNING,
    fix="fit_door_foder",
    fix_label="Switch to Fitting Variant",
)
DOOR_FODER_STALE = _rule(
    id="door_foder_stale",
    title="door types have architraves that are out of date",
    explain="The wall-following architraves of these door types no longer match the door (its size was changed "
    "another way, or the door was regenerated without its architraves). The fix builds the architraves again for "
    "the type's wall. A type whose shape was edited by hand is only listed: its architraves are no longer generated.",
    severity=WARNING,
    fix="rebuild_door_foder",
    fix_label="Rebuild Architraves",
)
IDS = _rule(
    id="ids",
    title="IDS requirements are not met",
    explain="The IDS file lists what the delivery must contain. Each line names an element and what is missing.",
    quick=False,
)


# ---------------------------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------------------------


def label(element: Optional[ifcopenshell.entity_instance]) -> str:
    """'Wall "Vägg 1"' style label for a list line."""
    if element is None:
        return "(nothing)"
    name = getattr(element, "Name", None)
    cls = element.is_a()
    pretty = cls[3:] if cls.startswith("Ifc") else cls
    return f'{pretty} "{name}"' if name else f"{pretty} #{element.id()}"


class OutOfTime(Exception):
    """A quick rule ran past the Save Guard's time budget; it is reported as 'not checked this time'."""


class Scan:
    """One check run: lists are read from the file once and shared by the rules.

    Speed matters (Save Guard): reading an attribute through ifcopenshell costs a few microseconds per value,
    so the rules read positional arguments (get_argument), compare step ids, let the C++ side count inverse
    references, and only resolve names and inverse links for the few elements that fail. A quick run has a
    deadline: long loops call tick(), which stops the rule when the time is up."""

    TICK = 4096

    def __init__(self, ifc: ifcopenshell.file, full: bool = False, deadline: Optional[float] = None):
        self.ifc = ifc
        self.full = full  # deep check: all IfcRoot for IDs, property/material links, type shapes
        self.deadline = deadline  # time.perf_counter() value, None = no limit
        self._lists: dict[str, tuple] = {}
        self._index: dict[tuple[str, str], int] = {}
        self._ends: dict[str, list] = {}
        self._schema = None

    def tick(self, counter: int) -> None:
        if self.deadline is not None and counter % self.TICK == 0 and time.perf_counter() > self.deadline:
            raise OutOfTime()

    def by_type(self, cls: str) -> tuple:
        if cls not in self._lists:
            try:
                self._lists[cls] = self.ifc.by_type(cls)
            except RuntimeError:  # class not in this schema
                self._lists[cls] = ()
        return self._lists[cls]

    def index(self, cls: str, attribute: str) -> int:
        """Position of an attribute in a class (the same for its subtypes)."""
        key = (cls, attribute)
        if key not in self._index:
            if self._schema is None:
                self._schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name(self.ifc.schema_identifier)
            self._index[key] = self._schema.declaration_by_name(cls).attribute_index(attribute)
        return self._index[key]

    def ends(self, cls: str, relating_attr: str, related_attr: str) -> list[tuple]:
        """[(rel, relating, (related, ...)), ...] for a relationship class, read once per run."""
        if cls not in self._ends:
            rels = self.by_type(cls)
            result = []
            if rels:
                relating_idx = self.index(cls, relating_attr)
                related_idx = self.index(cls, related_attr)
                for counter, rel in enumerate(rels, 1):
                    self.tick(counter)
                    result.append((rel, rel.get_argument(relating_idx), _as_tuple(rel.get_argument(related_idx))))
            self._ends[cls] = result
        return self._ends[cls]


def _as_tuple(value) -> tuple:
    if value is None:
        return ()
    return value if isinstance(value, tuple) else (value,)


def _product_of_representation(rep: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    for pds in getattr(rep, "OfProductRepresentation", None) or ():
        for product in getattr(pds, "ShapeOfProduct", None) or ():
            return product
    return None


# relationship class -> (relating attribute, related attribute, read by the quick check). The quick check reads
# the ones that place and type elements; the deep check also the ones that come in tens of thousands.
_RELATION_ENDS = {
    "IfcRelContainedInSpatialStructure": ("RelatingStructure", "RelatedElements", True),
    "IfcRelAggregates": ("RelatingObject", "RelatedObjects", True),
    "IfcRelNests": ("RelatingObject", "RelatedObjects", True),
    "IfcRelVoidsElement": ("RelatingBuildingElement", "RelatedOpeningElement", True),
    "IfcRelFillsElement": ("RelatingOpeningElement", "RelatedBuildingElement", True),
    "IfcRelProjectsElement": ("RelatingElement", "RelatedFeatureElement", True),
    "IfcRelAdheresToElement": ("RelatingBuildingElement", "RelatedSurfaceFeatures", True),
    "IfcRelCoversBldgElements": ("RelatingBuildingElement", "RelatedCoverings", True),
    "IfcRelCoversSpaces": ("RelatingSpace", "RelatedCoverings", True),
    "IfcRelDefinesByType": ("RelatingType", "RelatedObjects", True),
    "IfcRelAssignsToGroup": ("RelatingGroup", "RelatedObjects", True),
    "IfcRelAssociatesMaterial": ("RelatingMaterial", "RelatedObjects", False),
    "IfcRelDefinesByProperties": ("RelatingPropertyDefinition", "RelatedObjects", False),
    "IfcRelSpaceBoundary": ("RelatingSpace", "RelatedBuildingElement", False),
}


def _ends(scan: Scan, cls: str) -> list[tuple]:
    relating_attr, related_attr, _ = _RELATION_ENDS[cls]
    return scan.ends(cls, relating_attr, related_attr)


# ---------------------------------------------------------------------------------------------------------------
# Structural rules (quick at save; the deep check runs them with full=True)
# ---------------------------------------------------------------------------------------------------------------


def check_duplicate_guids(scan: Scan) -> list[Finding]:
    """Quick: objects and types (what BCF, Dalux and merges care about). Deep: every IfcRoot."""
    finding = Finding(DUPLICATE_GUID)
    entities = scan.by_type("IfcRoot" if scan.full else "IfcObjectDefinition")
    guids = []
    for counter, entity in enumerate(entities, 1):
        scan.tick(counter)
        guids.append(entity.get_argument(0))
    if len(set(guids)) == len(guids):
        return [finding]
    first: dict[str, ifcopenshell.entity_instance] = {}
    for entity, guid in zip(entities, guids):
        other = first.get(guid)
        if other is None:
            first[guid] = entity
            continue
        older, newer = (other, entity) if other.id() < entity.id() else (entity, other)
        first[guid] = older
        finding.items.append(
            Item(newer.id(), f"{label(newer)} has the same ID as {label(older)} ({guid}).", target_id=newer.id())
        )
    return [finding]


# Relationships that place a product inside another one, so it needs no storey of its own.
_DECOMPOSED_BY = (
    "IfcRelAggregates",
    "IfcRelNests",
    "IfcRelVoidsElement",
    "IfcRelProjectsElement",
    "IfcRelAdheresToElement",
    "IfcRelFillsElement",  # a filling follows its opening's host
    "IfcRelCoversBldgElements",  # IFC2X3 coverings may hang on their wall ...
    "IfcRelCoversSpaces",  # ... or on their space
)


def check_spatial(scan: Scan) -> list[Finding]:
    no_storey = Finding(NO_STOREY)
    many = Finding(MANY_CONTAINERS)
    contained: collections.Counter = collections.Counter()
    for _, _, related in _ends(scan, "IfcRelContainedInSpatialStructure"):
        contained.update(e.id() for e in related)
    decomposed: set[int] = set()
    parts: set[int] = set()
    for cls in _DECOMPOSED_BY:
        for _, _, related in _ends(scan, cls):
            ids = [e.id() for e in related]
            decomposed.update(ids)
            if cls == "IfcRelAggregates":
                parts.update(ids)
    for counter, element in enumerate(scan.by_type("IfcElement"), 1):
        scan.tick(counter)
        step_id = element.id()
        count = contained.get(step_id, 0)
        if count > 1:
            many.items.append(Item(step_id, f"{label(element)} is in {count} storeys or spaces at once."))
        elif count == 1 and step_id in parts:
            many.items.append(Item(step_id, f"{label(element)} is on a storey and also part of an assembly."))
        if count or step_id in decomposed:
            continue
        if element.is_a("IfcFeatureElement"):  # openings: check_openings
            continue
        no_storey.items.append(Item(step_id, f"{label(element)} is not on any storey."))
    return [no_storey, many]


def check_openings(scan: Scan) -> list[Finding]:
    finding = Finding(OPENING_NO_HOST)
    openings = scan.by_type("IfcOpeningElement")
    if not openings:
        return [finding]
    hosted = {opening.id() for _, host, related in _ends(scan, "IfcRelVoidsElement") if host for opening in related}
    for opening in openings:
        if opening.id() in hosted:
            continue
        fillings = [
            rel.RelatedBuildingElement
            for rel in getattr(opening, "HasFillings", None) or ()
            if rel.RelatedBuildingElement is not None
        ]
        if fillings:
            names = ", ".join(label(f) for f in fillings[:3])
            # select the door/window: that is what the user sees and must move
            finding.items.append(
                Item(
                    fillings[0].id(),
                    f"{names} sits in an opening that is not in any wall.",
                    target_id=opening.id(),
                    fixable=False,
                )
            )
        else:
            finding.items.append(Item(opening.id(), f"{label(opening)} is not in any wall or slab."))
    return [finding]


def _referenced_only_within(ifc: ifcopenshell.file, ids: list[int]) -> Optional[set[int]]:
    """C++ helper of the shipped IfcOpenShell (used by util.element.remove_deep2); None if this build lacks it."""
    helper = getattr(ifc, "_ids_referenced_only_within", None)
    if helper is None:
        return None
    return set(helper(ids))


def check_shapes(scan: Scan) -> list[Finding]:
    """Whole element shapes (IfcProductDefinitionShape): attached to an element, not empty."""
    empty = Finding(EMPTY_SHAPE)
    detached = Finding(DETACHED_SHAPE)
    ifc = scan.ifc
    reps_idx = scan.index("IfcProductRepresentation", "Representations")
    for counter, pds in enumerate(scan.by_type("IfcProductDefinitionShape"), 1):
        scan.tick(counter)
        if not ifc.get_total_inverses(pds):  # no product, no shape aspect
            detached.items.append(Item(0, f"Shape #{pds.id()} is attached to no element.", pds.id()))
        elif not pds.get_argument(reps_idx):
            owner = (getattr(pds, "ShapeOfProduct", None) or (None,))[0]
            empty.items.append(
                Item(owner.id() if owner else 0, f"{label(owner)} has a shape with no geometry in it.", pds.id())
            )
    return [empty, detached]


def check_representations(scan: Scan) -> list[Finding]:
    """Single representations (IfcShapeRepresentation): geometry and context present, used by something."""
    empty = Finding(EMPTY_SHAPE)
    orphan = Finding(ORPHAN_SHAPE)
    ifc = scan.ifc
    reps = scan.by_type("IfcShapeRepresentation")
    items_idx = scan.index("IfcRepresentation", "Items")
    rep_ids = []
    for counter, rep in enumerate(reps, 1):
        scan.tick(counter)
        rep_ids.append(rep.id())
        items = rep.get_argument(items_idx)
        if items and rep.get_argument(0) is not None:
            continue
        product = _product_of_representation(rep)
        what = "no geometry" if not items else "no drawing context"
        identifier = rep.RepresentationIdentifier or "a"
        text = f"{label(product)}: its {identifier} shape has {what}." if product else f"Shape #{rep.id()} has {what}."
        empty.items.append(Item(product.id() if product else 0, text, rep.id(), fixable=not items))
    # unused: nothing refers to the representation except presentation layers (Revit puts every shape on one)
    layer_ids = [layer.id() for layer in scan.by_type("IfcPresentationLayerAssignment")]
    unused = _referenced_only_within(ifc, rep_ids + layer_ids)
    if unused is None:  # older IfcOpenShell: count references in Python
        used: set[int] = set()
        reps_idx = scan.index("IfcProductRepresentation", "Representations")
        for pds in scan.by_type("IfcProductDefinitionShape"):
            used.update(r.id() for r in pds.get_argument(reps_idx) or ())
        for rep_map in scan.by_type("IfcRepresentationMap"):
            if rep_map.get_argument(1) is not None:
                used.add(rep_map.get_argument(1).id())
        for aspect in scan.by_type("IfcShapeAspect"):
            used.update(r.id() for r in aspect.get_argument(0) or ())
        unused = set(rep_ids) - used
    empty_ids = {item.target_id for item in empty.items}
    for rep_id in sorted(unused.intersection(rep_ids) - empty_ids):
        rep = ifc.by_id(rep_id)
        orphan.items.append(Item(0, f"Unused {rep.RepresentationIdentifier or ''} shape #{rep_id}.", rep_id))
    return [empty, orphan]


def check_types(scan: Scan) -> list[Finding]:
    broken = Finding(TYPE_LINK)
    ifc = scan.ifc
    type_of: dict[int, set[int]] = {}
    for _, relating, related in _ends(scan, "IfcRelDefinesByType"):
        if relating is None:
            continue  # check_relations
        relating_id = relating.id()
        for element in related:
            type_of.setdefault(element.id(), set()).add(relating_id)
    for step_id, types in type_of.items():
        if len(types) > 1:
            names = ", ".join(label(ifc.by_id(t)) for t in sorted(types))
            broken.items.append(Item(step_id, f"{label(ifc.by_id(step_id))} has {len(types)} types: {names}."))
    findings = [broken]
    if scan.full:
        findings.append(_check_type_shapes(scan, type_of))
    return findings


def _check_type_shapes(scan: Scan, type_of: dict[int, set[int]]) -> Finding:
    wrong_shape = Finding(TYPE_SHAPE)
    ifc = scan.ifc
    map_owner: dict[int, int] = {}
    for type_element in scan.by_type("IfcTypeProduct"):
        for rep_map in type_element.RepresentationMaps or ():
            map_owner[rep_map.id()] = type_element.id()
    if not map_owner:
        return wrong_shape
    # only the typed occurrences' own shapes (one level of mapped items); maps nested in a type's shape are
    # the type's business
    for step_id, types in type_of.items():
        element = ifc.by_id(step_id)
        pds = getattr(element, "Representation", None)
        if pds is None:
            continue
        problem = None
        for rep in pds.Representations or ():
            for item in rep.Items or ():
                if not item.is_a("IfcMappedItem") or item.MappingSource is None:
                    continue
                owner = map_owner.get(item.MappingSource.id())
                if owner is None:
                    problem = f"{label(element)} uses a private copy of a type shape."
                elif owner not in types:
                    problem = f"{label(element)} uses the shape of {label(ifc.by_id(owner))}, not its own type."
                if problem:
                    break
            if problem:
                break
        if problem:
            wrong_shape.items.append(Item(step_id, problem))
    return wrong_shape


def check_relations(scan: Scan) -> list[Finding]:
    finding = Finding(BROKEN_REL)
    for cls, (_, _, quick) in _RELATION_ENDS.items():
        if not quick and not scan.full:
            continue
        for rel, relating, related in _ends(scan, cls):
            if relating is not None and related:
                continue
            if relating is not None and cls == "IfcRelSpaceBoundary":
                continue  # virtual boundaries may have no element
            short = cls[6:]
            if relating is None:
                what = ", ".join(label(e) for e in related[:3]) or "nothing"
                text = f"A {short} link of {what} has nothing to link to."
            elif cls == "IfcRelDefinesByProperties":
                text = f'Property set "{getattr(relating, "Name", "")}" is linked to no element.'
            else:
                text = f"A {short} link of {label(relating)} links no elements."
            select = relating if relating is not None and relating.is_a("IfcProduct") else None
            if select is None and related and related[0].is_a("IfcProduct"):
                select = related[0]
            finding.items.append(Item(select.id() if select else 0, text, rel.id()))
    return [finding]


def check_aggregates(scan: Scan) -> list[Finding]:
    finding = Finding(BAD_AGGREGATE)
    ifc = scan.ifc
    parent: dict[int, list[int]] = {}
    for _, whole, related in _ends(scan, "IfcRelAggregates"):
        if whole is None:
            continue
        for part in related:
            parent.setdefault(part.id(), []).append(whole.id())
    for part_id, wholes in parent.items():
        if len(set(wholes)) > 1:
            finding.items.append(
                Item(part_id, f"{label(ifc.by_id(part_id))} is a part of {len(set(wholes))} assemblies at once.")
            )
    # loops: follow the first parent; a chain that returns to itself is a loop
    looped: set[int] = set()
    for start in parent:
        if start in looped:
            continue
        seen = [start]
        current = parent[start][0]
        while current in parent and current not in seen:
            seen.append(current)
            current = parent[current][0]
        if current in seen:
            loop = seen[seen.index(current) :]
            if not looped.intersection(loop):
                finding.items.append(
                    Item(current, f"{label(ifc.by_id(current))} is (through its parts) a part of itself.")
                )
            looped.update(loop)
    # Blocks (fork, bim/module/block/ifc_store.py): a block copy must point to a block definition that exists
    for group in scan.by_type("IfcGroup"):
        if group.ObjectType != "BBIM_BlockInstance":
            continue
        definition = ifcopenshell.util.element.get_pset(group, "BBIM_BlockInstance", "Definition")
        if not definition:
            continue
        try:
            target = ifc.by_guid(definition)
        except RuntimeError:
            target = None
        if target is None or not target.is_a("IfcGroup"):
            finding.items.append(
                Item(0, f'Block copy "{group.Name}" points to a Block definition that no longer exists.', group.id())
            )
    return [finding]


def check_window_trim(scan: Scan) -> list[Finding]:
    """Window trim in the window type (window_trim): windows that no longer fit their type's wall, types whose trim
    is out of date, and old generated trim objects. Only types with trim are looked at, so foreign models and
    IFC2X3 files are never flagged (except old trim objects, which only the fork made)."""
    from bonsai.bim.module.window_trim import logic as trim

    ifc = scan.ifc
    mismatch, stale, legacy = Finding(WINDOW_TRIM_MISMATCH), Finding(WINDOW_TRIM_STALE), Finding(WINDOW_TRIM_LEGACY)
    old = trim.legacy_windows(ifc)
    for window_id, coverings in old.items():
        window = ifc.by_id(window_id) if window_id else None
        where = label(window) if window is not None else "a window that no longer exists"
        legacy.items.append(Item(window_id, f"{where} has {len(coverings)} old trim objects."))
    if trim.supported(ifc):
        for fit in trim.mismatches(ifc, tick=lambda i: scan.tick(i * 64)):
            text = f"{label(fit.window)}: {fit.text()}."
            mismatch.items.append(Item(fit.window.id(), text, fixable=not trim.is_block_member(fit.window)))
        for counter, element_type in enumerate(scan.by_type("IfcWindowType"), 1):
            scan.tick(counter * 64)
            reason = trim.stale_reason(element_type)
            if reason is None:
                continue
            windows = ifcopenshell.util.element.get_types(element_type)
            shown = windows[0].id() if windows else element_type.id()
            if reason == "handmade":
                text = f"{label(element_type)} was edited by hand: its trim is no longer generated."
            else:
                text = f"{label(element_type)}: {reason}."
            stale.items.append(Item(shown, text, target_id=element_type.id(), fixable=reason != "handmade"))
    return [mismatch, stale, legacy]


def check_door_foder(scan: Scan) -> list[Finding]:
    """Door foder that follows the wall (door_trim): doors in another wall than their type's foder is made for, and
    types whose foder is out of date. Only types with such foder are looked at (none by default), so foreign models
    and IFC2X3 files are never flagged."""
    from bonsai.bim.module.door_trim import logic as foder
    from bonsai.bim.module.window_trim import logic as trim

    ifc = scan.ifc
    mismatch, stale = Finding(DOOR_FODER_MISMATCH), Finding(DOOR_FODER_STALE)
    if not foder.supported(ifc):
        return [mismatch, stale]
    for fit in foder.mismatches(ifc, tick=lambda i: scan.tick(i * 64)):
        text = f"{label(fit.door)}: {fit.text()}."
        mismatch.items.append(Item(fit.door.id(), text, fixable=not trim.is_block_member(fit.door)))
    for counter, element_type in enumerate(scan.by_type("IfcDoorType"), 1):
        scan.tick(counter * 64)
        reason = foder.stale_reason(element_type)
        if reason is None:
            continue
        doors = ifcopenshell.util.element.get_types(element_type)
        shown = doors[0].id() if doors else element_type.id()
        if reason == "handmade":
            text = f"{label(element_type)} was edited by hand: its architraves are no longer generated."
        else:
            text = f"{label(element_type)}: {reason}."
        stale.items.append(Item(shown, text, target_id=element_type.id(), fixable=reason != "handmade"))
    return [mismatch, stale]


# Order = what matters most when time is short on a big model: IDs and storeys first, unused shapes last.
QUICK_CHECKS: list[Callable[[Scan], list[Finding]]] = [
    check_duplicate_guids,
    check_spatial,
    check_openings,
    check_relations,
    check_aggregates,
    check_types,
    check_shapes,
    check_representations,
    check_window_trim,  # fork 2026-12-16: window trim in the window type
    check_door_foder,  # fork 2026-12-17: door foder that follows the wall, in the door type
]


# ---------------------------------------------------------------------------------------------------------------
# Deep-only rules (A-Sidan's rules, schema, IDS)
# ---------------------------------------------------------------------------------------------------------------


def check_storey_level(scan: Scan) -> list[Finding]:
    """A-Sidan's rule: building parts sit on a storey (or in a space on a storey), not on the site or building."""
    finding = Finding(NOT_ON_STOREY_LEVEL)
    for rel in scan.by_type("IfcRelContainedInSpatialStructure"):
        structure = rel.RelatingStructure
        if structure is None or not (structure.is_a("IfcSite") or structure.is_a("IfcBuilding")):
            continue
        for element in rel.RelatedElements or ():
            if not element.is_a("IfcElement") or element.is_a("IfcGeographicElement"):
                continue
            where = "site" if structure.is_a("IfcSite") else "building"
            finding.items.append(Item(element.id(), f"{label(element)} is placed on the {where}, not on a storey."))
    return [finding]


def check_doors_windows(scan: Scan) -> list[Finding]:
    not_in_wall = Finding(NOT_IN_WALL)
    no_type = Finding(NO_TYPE)
    no_littera = Finding(NO_LITTERA)
    bad_littera = Finding(BAD_LITTERA)
    from . import littera_bip

    try:
        from bonsai.bim.module.project import bip_pset

        littra = bip_pset.littra
    except Exception:  # headless tests outside Blender
        littra = None
    seen_types: set[int] = set()
    for cls in ("IfcDoor", "IfcWindow"):
        for element in scan.by_type(cls):
            if not (getattr(element, "FillsVoids", None) or ()):
                not_in_wall.items.append(Item(element.id(), f"{label(element)} is not in a wall."))
            type_element = ifcopenshell.util.element.get_type(element)
            if type_element is None:
                no_type.items.append(Item(element.id(), f"{label(element)} has no type."))
                continue
            if type_element.id() in seen_types:
                continue
            seen_types.add(type_element.id())
            # fork batch 6: the littera must be a BIP code (Martin 12-16/17: Troax door = DS9-1, no 'DSN')
            word = littera_bip.first_word(type_element.Name)
            if littera_bip.looks_like_littera(word):
                found = word  # what the architect typed and sees, even when bip_pset would not read it (DSN9-X)
            elif littra is not None:
                found = littra(type_element)
            else:
                continue  # headless tests outside Blender
            if not found:
                no_littera.items.append(
                    Item(element.id(), f"{label(type_element)} has no type mark (used by {label(element)} and others).")
                )
                continue
            if not littera_bip.looks_like_littera(found):
                continue  # a Tag from another program (a GUID or id): accepted as before, not judged as BIP
            verdict = littera_bip.check(found, type_element.is_a(), type_element.Name or "")
            if not verdict.ok:
                bad_littera.items.append(Item(element.id(), f"{label(type_element)}: {verdict.reason}"))
    return [not_in_wall, no_type, no_littera, bad_littera]


def check_units(scan: Scan) -> list[Finding]:
    finding = Finding(UNITS)
    unit = ifcopenshell.util.unit.get_project_unit(scan.ifc, "LENGTHUNIT")
    if unit is None:
        finding.items.append(Item(0, "The project has no length unit."))
        return [finding]
    name = ifcopenshell.util.unit.get_full_unit_name(unit)
    if name.upper() not in ("MILLIMETRE", "MILLIMETER"):
        finding.items.append(Item(0, f"The project length unit is {name.lower()}."))
    return [finding]


SCHEMA_LIMIT = 500  # lines listed; the count stays exact


def check_schema(scan: Scan) -> list[Finding]:
    import ifcopenshell.validate

    finding = Finding(SCHEMA)
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(scan.ifc, logger)
    hidden = 0
    for statement in logger.statements:
        if str(statement.get("level", "error")).lower() != "error":
            continue
        if len(finding.items) >= SCHEMA_LIMIT:
            hidden += 1
            continue
        instance = statement.get("instance")
        message = " ".join(str(statement.get("message", "")).split())[:240]
        element_id = 0
        if isinstance(instance, ifcopenshell.entity_instance):
            try:
                element_id = instance.id() if instance.is_a("IfcProduct") else 0
                where = label(instance) if instance.is_a("IfcRoot") else f"{instance.is_a()} #{instance.id()}"
                attribute = statement.get("attribute")
                if attribute:
                    where += f", {str(attribute).split('.')[-1]}"
                message = f"{where}: {message}"
            except Exception:
                pass
        finding.items.append(Item(element_id, message))
    if hidden:
        finding.items.append(
            Item(0, f"... and {hidden} more schema errors (only the first {SCHEMA_LIMIT} are listed).")
        )
    return [finding]


def check_ids(ifc: ifcopenshell.file, ids_path: str, limit: int = 2000) -> list[Finding]:
    """One finding per failed IDS specification; each item is an element and the reason."""
    import ifctester.ids

    specs = ifctester.ids.open(ids_path)
    specs.validate(ifc)
    findings = []
    for spec in specs.specifications:
        if spec.status is not False:
            continue
        rule = Rule(
            id=f"ids:{spec.name}",
            title=f'elements fail the IDS requirement "{spec.name}"',
            explain=getattr(spec, "description", None) or getattr(spec, "instructions", None) or IDS.explain,
            severity=ERROR,
            quick=False,
        )
        finding = Finding(rule)
        for facet in spec.requirements:
            for failure in getattr(facet, "failures", ()):
                element = failure.get("element") if isinstance(failure, dict) else getattr(failure, "element", None)
                reason = failure.get("reason") if isinstance(failure, dict) else getattr(failure, "reason", "")
                if len(finding.items) >= limit:
                    break
                element_id = element.id() if isinstance(element, ifcopenshell.entity_instance) else 0
                finding.items.append(Item(element_id, f"{label(element)}: {reason}"))
        if not finding.items and spec.maxOccurs == 0:  # prohibited: every element it applies to is the failure
            for element in list(spec.applicable_entities)[:limit]:
                element_id = element.id() if element.is_a("IfcProduct") else 0
                finding.items.append(Item(element_id, f"{label(element)} is not allowed by the IDS."))
        if not finding.items:  # required, but no element of that kind is in the model
            finding.items.append(
                Item(0, f'The model has no element that "{spec.name}" applies to; the IDS requires at least one.')
            )
        findings.append(finding)
    return findings


DEEP_CHECKS: list[Callable[[Scan], list[Finding]]] = [check_storey_level, check_doors_windows, check_units]


# ---------------------------------------------------------------------------------------------------------------
# Runners
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class Report:
    findings: list[Finding]
    deep: bool = False
    seconds: float = 0.0
    skipped: list[str] = field(default_factory=list)  # quick rules not run this time (time budget), by name
    ids_path: str = ""
    errors: list[str] = field(default_factory=list)  # a rule that crashed: said, never hidden
    covered: set[str] = field(default_factory=set)  # rule ids this run looked at ("ids:*" = every IDS rule)
    too_big: list[str] = field(default_factory=list)  # quick rules that do not fit the budget even when run first


# what a skipped quick rule is called in the message
CHECK_NAMES = {
    "check_duplicate_guids": "duplicate IDs",
    "check_spatial": "storeys",
    "check_openings": "openings",
    "check_relations": "relationships",
    "check_aggregates": "assemblies and Blocks",
    "check_types": "types",
    "check_shapes": "element shapes",
    "check_representations": "single shapes",
    "check_window_trim": "window trim",
    "check_door_foder": "door architraves",
}


# which rules each check function decides (a rule not covered by a run keeps its older result)
CHECK_RULES = {
    "check_duplicate_guids": {"duplicate_guid"},
    "check_spatial": {"no_storey", "many_containers"},
    "check_openings": {"opening_no_host"},
    "check_relations": {"broken_relation"},
    "check_aggregates": {"bad_aggregate"},
    "check_types": {"type_link", "type_shape"},
    "check_shapes": {"empty_shape", "detached_shape"},
    "check_representations": {"empty_shape", "orphan_shape"},
    "check_window_trim": {"window_trim_mismatch", "window_trim_stale", "window_trim_legacy"},
    "check_door_foder": {"door_foder_mismatch", "door_foder_stale"},
    "check_storey_level": {"not_on_storey_level"},
    "check_doors_windows": {"not_in_wall", "no_type", "no_littera", "bad_littera"},
    "check_units": {"units_mm"},
    "check_schema": {"schema"},
}


def _run(scan: Scan, checks, timings: Optional[dict], report: Report) -> None:
    gc_was_enabled = gc.isenabled()
    gc.disable()  # tens of thousands of short-lived wrappers: the cyclic GC only costs time here
    try:
        for check in checks:
            name = getattr(check, "__name__", str(check))
            start = time.perf_counter()
            if scan.deadline is not None and start > scan.deadline:
                report.skipped.append(name)
                continue
            try:
                report.findings.extend(check(scan))
                report.covered.update(CHECK_RULES.get(name, ()))
                if name == "check_types" and not scan.full:
                    report.covered.discard("type_shape")
            except OutOfTime:
                report.skipped.append(name)
                if not report.covered:  # it ran first and still did not fit: too big for a save check
                    report.too_big.append(name)
            except Exception as error:  # a rule must never stop a save or the other rules
                report.errors.append(f"{CHECK_NAMES.get(name, name)}: {error}")
            if timings is not None:
                timings[name] = time.perf_counter() - start
    finally:
        if gc_was_enabled:
            gc.enable()
    report.findings = [f for f in report.findings if f.items]


SAVE_BUDGET = 0.35  # seconds; the Save Guard must add less than half a second to a save (a rule may overrun
# its last tick by up to ~0.1 s on a slow laptop, and the Blender-side checks come on top)


def run_quick(
    ifc: ifcopenshell.file,
    budget: Optional[float] = SAVE_BUDGET,
    first: Iterable[str] = (),
    timings: Optional[dict] = None,
    exclude: Iterable[str] = (),
) -> Report:
    """The Save Guard rules: structure only, no geometry, no schema check.

    With a budget, rules that do not fit are skipped and named in report.skipped; pass them as `first` next time
    so that on a very large model every rule still gets its turn over a few saves."""
    start = time.perf_counter()
    first = list(first)
    exclude = set(exclude)
    # the rules skipped last time first, in the order they were skipped, then the rest in priority order
    checks = sorted(
        (c for c in QUICK_CHECKS if c.__name__ not in exclude),
        key=lambda c: first.index(c.__name__) if c.__name__ in first else len(first),
    )
    scan = Scan(ifc, deadline=start + budget if budget else None)
    report = Report([])
    _run(scan, checks, timings, report)
    report.seconds = time.perf_counter() - start
    return report


def run_deep(
    ifc: ifcopenshell.file,
    schema: bool = True,
    ids_path: str = "",
    timings: Optional[dict] = None,
    only: Optional[Iterable[str]] = None,
) -> Report:
    """Modellkontroll: every structural rule in full, A-Sidan's rules, optionally the schema check and an IDS.
    `only`: names of check functions to run (e.g. after a fix), default all."""
    start = time.perf_counter()
    scan = Scan(ifc, full=True)
    checks: list = list(QUICK_CHECKS) + list(DEEP_CHECKS)
    if schema:
        checks.append(check_schema)
    if only is not None:
        only = set(only)
        checks = [c for c in checks if c.__name__ in only]
    report = Report([], deep=True, ids_path=ids_path)
    _run(scan, checks, timings, report)
    if ids_path:
        t = time.perf_counter()
        try:
            report.findings.extend(f for f in check_ids(ifc, ids_path) if f.items)
            report.covered.add("ids:*")
        except Exception as error:
            report.errors.append(f"IDS file could not be used: {error}")
        if timings is not None:
            timings["check_ids"] = time.perf_counter() - t
    report.seconds = time.perf_counter() - start
    return report


def count_problems(findings: Iterable[Finding], ignored: Iterable[str] = ()) -> int:
    ignored = set(ignored)
    return sum(len(f.items) for f in findings if f.rule.severity != NOTE and f.rule.id not in ignored)


def summary(findings: Iterable[Finding], ignored: Iterable[str] = (), limit: int = 3) -> str:
    """'2 elements are not on any storey, 1 opening ...' for the status bar."""
    parts = [
        f"{len(f.items)} {f.rule.title}"
        for f in sorted(findings, key=lambda f: (f.rule.severity != ERROR, -len(f.items)))
        if f.rule.severity != NOTE and f.rule.id not in set(ignored)
    ]
    text = "; ".join(parts[:limit])
    if len(parts) > limit:
        text += f"; and {len(parts) - limit} more kinds"
    return text
