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
"""Renovation status of elements: Befintligt / Nytt / Rivs / Tillfälligt (diana-bonsai-fork, batch 2, proposal 4).

Stored the IFC way, as upstream Bonsai's own "Assign Status" (sequence module) does: the Status property of the
element's Pset_<Class>Common (IFC4: PEnum_ElementStatus = NEW / EXISTING / DEMOLISH / TEMPORARY / OTHER / NOTKNOWN /
UNSET). A class whose schema has no Common pset with Status gets upstream's EPset_Status instead. Readers accept
both, and also a Status set on the element's type (inherited), as files from Revit and others may carry it there.

Rules (judgment calls, see the batch-2 report):
- One status per element. IFC allows a list; reading a list, DEMOLISH wins over TEMPORARY over NEW over EXISTING.
- OTHER / NOTKNOWN / UNSET and no status at all count as "no status": such elements are shown in every drawing phase
  and counted in schedules, so nothing disappears silently.
- Doors and windows (fillings) follow their host wall: setting a wall to Rivs also sets every door and window in it
  to Rivs (a door cannot stay when its wall is removed). Setting the wall to another status gives its fillings that
  status only when they have none of their own (a new door in an existing wall keeps Nytt). A filling cannot be set
  to anything but Rivs while its host wall is Rivs; it is skipped and reported.
- Parts of an aggregate (stair flights, element assembly parts) get the status of the whole.
- The effective status used by drawings and schedules: the element's own status; for a filling without one, its
  host's; for a filling in a Rivs host, always Rivs; for an aggregate part without one, its whole's.
"""

from __future__ import annotations

from functools import lru_cache

import ifcopenshell
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.pset

STATUSES = ("EXISTING", "NEW", "DEMOLISH", "TEMPORARY")
PRECEDENCE = ("DEMOLISH", "TEMPORARY", "NEW", "EXISTING")
EPSET_NAME = "EPset_Status"  # upstream Bonsai's own fallback (sequence/operator.py AssignStatus)

# Display names and plain English, for the UI and reports (display only: the IFC stores the keys).
LABELS = {"EXISTING": "Existing", "NEW": "New", "DEMOLISH": "Demolished", "TEMPORARY": "Temporary"}
ENGLISH = {"EXISTING": "existing", "NEW": "new", "DEMOLISH": "to be demolished", "TEMPORARY": "temporary"}
# Viewport colours of the colour mode (RGBA): existing grey, new red, demolished yellow, temporary blue.
COLOURS = {
    "EXISTING": (0.55, 0.55, 0.55, 1.0),
    "NEW": (0.85, 0.22, 0.18, 1.0),
    "DEMOLISH": (1.0, 0.78, 0.1, 1.0),
    "TEMPORARY": (0.2, 0.55, 0.95, 1.0),
    None: (1.0, 1.0, 1.0, 1.0),
}


def _is_status_pset_name(name: str) -> bool:
    return name == EPSET_NAME or (name.startswith("Pset_") and name.endswith("Common"))


def _values(prop) -> list[str]:
    """Status values of an IfcProperty (enumerated, single or list value)."""
    if prop.is_a("IfcPropertyEnumeratedValue"):
        vals = prop.EnumerationValues or ()
    elif prop.is_a("IfcPropertySingleValue"):
        vals = (prop.NominalValue,) if prop.NominalValue else ()
    elif prop.is_a("IfcPropertyListValue"):
        vals = prop.ListValues or ()
    else:
        return []
    return [str(v.wrappedValue).strip().upper() for v in vals if v is not None]


def pick(values) -> str | None:
    """One status of a list of values (DEMOLISH > TEMPORARY > NEW > EXISTING); None for no known status."""
    if isinstance(values, str):
        values = [values]
    values = {str(v).strip().upper() for v in values or () if v is not None}
    for status in PRECEDENCE:
        if status in values:
            return status
    return None


def parse_value(value) -> str | None:
    """A status from a stored value: a list, "NEW", or the text of a list ("['NEW']", as the link cache
    (ExtractPropertiesToSQLite) stores enumerated values)."""
    if value is None:
        return None
    if isinstance(value, (list, tuple, set)):
        return pick(value)
    text = str(value).strip()
    if text.startswith(("[", "(")):
        return pick(p.strip(" '\"") for p in text.strip("[]()").split(","))
    return pick([text])


def _from_psets(definitions) -> str | None:
    found: list[str] = []
    for pset in definitions or ():
        if not pset.is_a("IfcPropertySet") or not _is_status_pset_name(pset.Name or ""):
            continue
        for prop in pset.HasProperties or ():
            if prop.Name == "Status":
                found += _values(prop)
    return pick(found)


def own_status(element: ifcopenshell.entity_instance, _type_cache: dict | None = None) -> str | None:
    """The element's own status (occurrence psets, else its type's), None if it has none."""
    definitions = [
        rel.RelatingPropertyDefinition
        for rel in getattr(element, "IsDefinedBy", None) or ()
        if rel.is_a("IfcRelDefinesByProperties")
    ]
    status = _from_psets(definitions)
    if status is None and element.is_a("IfcObject"):
        for rel in getattr(element, "IsTypedBy", None) or getattr(element, "IsDefinedBy", None) or ():
            if not rel.is_a("IfcRelDefinesByType"):
                continue
            element_type = rel.RelatingType
            if _type_cache is not None and element_type.id() in _type_cache:
                return _type_cache[element_type.id()]
            status = _from_psets(getattr(element_type, "HasPropertySets", None))
            if _type_cache is not None:
                _type_cache[element_type.id()] = status
            break
    return status


def host_of(element: ifcopenshell.entity_instance) -> ifcopenshell.entity_instance | None:
    """The wall (or slab, ...) a door or window fills an opening of."""
    for rel in getattr(element, "FillsVoids", None) or ():
        opening = rel.RelatingOpeningElement
        for void in getattr(opening, "VoidsElements", None) or ():
            return void.RelatingBuildingElement
    return None


def fillings_of(element: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
    result = []
    for rel in getattr(element, "HasOpenings", None) or ():
        for fill in getattr(rel.RelatedOpeningElement, "HasFillings", None) or ():
            result.append(fill.RelatedBuildingElement)
    return result


def _whole_of(element: ifcopenshell.entity_instance) -> ifcopenshell.entity_instance | None:
    for rel in getattr(element, "Decomposes", None) or ():
        whole = rel.RelatingObject
        if whole.is_a("IfcElement"):
            return whole
    return None


def effective_status(element: ifcopenshell.entity_instance, _cache: dict | None = None) -> str | None:
    """The status drawings and schedules go by (see the module notes)."""
    if _cache is not None and element.id() in _cache:
        return _cache[element.id()]
    status = own_status(element)
    host = host_of(element) if element.is_a("IfcElement") else None
    if host is not None:
        host_status = own_status(host)
        if host_status == "DEMOLISH" or status is None:
            status = host_status or status
    if status is None and element.is_a("IfcElement"):
        whole = _whole_of(element)
        if whole is not None:
            status = own_status(whole)
    if _cache is not None:
        _cache[element.id()] = status
    return status


def _relation_maps(ifc_file: ifcopenshell.file) -> tuple[dict, dict, dict]:
    """filling id -> host, part id -> whole, occurrence id -> type, from the (few) relationship entities, so the
    per-element work is one inverse lookup instead of four."""
    host: dict[int, ifcopenshell.entity_instance] = {}
    for rel in ifc_file.by_type("IfcRelFillsElement"):
        for void in getattr(rel.RelatingOpeningElement, "VoidsElements", None) or ():
            host[rel.RelatedBuildingElement.id()] = void.RelatingBuildingElement
    whole: dict[int, ifcopenshell.entity_instance] = {}
    for rel in ifc_file.by_type("IfcRelAggregates"):
        if rel.RelatingObject.is_a("IfcElement"):
            for part in rel.RelatedObjects or ():
                whole[part.id()] = rel.RelatingObject
    types: dict[int, ifcopenshell.entity_instance] = {}
    for rel in ifc_file.by_type("IfcRelDefinesByType"):
        for occurrence in rel.RelatedObjects or ():
            types[occurrence.id()] = rel.RelatingType
    return host, whole, types


def effective_statuses(ifc_file: ifcopenshell.file, elements) -> dict[int, str | None]:
    """Effective status per element id, for many elements at once (drawing filters, schedules). Reads each
    element's own property sets (a scan of the file's property entities was measured at 16 s on a 180 MB Revit
    model with 1.7 million single values); relationships come from _relation_maps."""
    host, whole, types = _relation_maps(ifc_file)
    own_cache: dict[int, str | None] = {}
    type_cache: dict[int, str | None] = {}

    def own(e):
        key = e.id()
        if key not in own_cache:
            definitions = [
                rel.RelatingPropertyDefinition
                for rel in getattr(e, "IsDefinedBy", None) or ()
                if rel.is_a("IfcRelDefinesByProperties")
            ]
            status = _from_psets(definitions)
            if status is None and key in types:
                element_type = types[key]
                if element_type.id() not in type_cache:
                    type_cache[element_type.id()] = _from_psets(getattr(element_type, "HasPropertySets", None))
                status = type_cache[element_type.id()]
            own_cache[key] = status
        return own_cache[key]

    out: dict[int, str | None] = {}
    for element in elements:
        key = element.id()
        status = own(element)
        if key in host:
            host_status = own(host[key])
            if host_status == "DEMOLISH" or status is None:
                status = host_status or status
        if status is None and key in whole:
            status = own(whole[key])
        out[key] = status
    return out


@lru_cache(maxsize=512)
def _common_pset_name(ifc_class: str, schema: str) -> str | None:
    """The class's Pset_<Class>Common, if the schema's templates give it a Status property. Read from the same
    templates ifcopenshell.api.pset.edit_pset writes with (review 2026-12-16: Bonsai's own bim.schema object is
    the loaded project's schema, so a file of another schema got IFC4's answer, and IFC2X3 has no Status in its
    Common psets: edit_pset then raised and left an empty pset behind)."""
    for template in ifcopenshell.util.pset.get_template(schema).get_applicable(ifc_class, pset_only=True):
        name = template.Name
        if name.startswith("Pset_") and name.endswith("Common"):
            if any(p.Name == "Status" for p in template.HasPropertyTemplates or ()):
                return name
    return None


def _has_template(ifc_file: ifcopenshell.file, pset_name: str) -> bool:
    try:
        return ifcopenshell.util.pset.get_template(ifc_file.schema_identifier).get_by_name(pset_name) is not None
    except Exception:
        return False


def can_have_status(element: ifcopenshell.entity_instance) -> bool:
    """Physical elements only: no openings, spaces, storeys, annotations or types."""
    return element.is_a("IfcElement") and not element.is_a("IfcFeatureElement")


def _own_pset(ifc_file: ifcopenshell.file, element: ifcopenshell.entity_instance, pset_id: int):
    """The pset, unshared first when other elements use the same one (so only this element changes)."""
    pset = ifc_file.by_id(pset_id)
    users = set()
    for rel in getattr(pset, "DefinesOccurrence", None) or getattr(pset, "PropertyDefinitionOf", None) or ():
        users.update(o.id() for o in rel.RelatedObjects or ())
    if len(users) > 1:
        pset = ifcopenshell.api.pset.unshare_pset(ifc_file, products=[element], pset=pset)[0]
    return pset


def _clear(ifc_file: ifcopenshell.file, element: ifcopenshell.entity_instance, pset_id: int) -> None:
    pset = _own_pset(ifc_file, element, pset_id)
    if len(pset.HasProperties or ()) <= 1:
        ifcopenshell.api.pset.remove_pset(ifc_file, product=element, pset=pset)  # never leave an empty pset
    else:
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Status": None})


def write_status(ifc_file: ifcopenshell.file, element: ifcopenshell.entity_instance, status: str | None) -> bool:
    """Write (or with None remove) the element's own status. Returns True when something changed. Only the
    occurrence is changed, never its type (a type's status would reach every occurrence)."""
    psets = ifcopenshell.util.element.get_psets(element, psets_only=True, should_inherit=False)
    holders = [name for name, data in psets.items() if _is_status_pset_name(name) and "Status" in data]
    target = None if status is None else (_common_pset_name(element.is_a(), ifc_file.schema_identifier) or EPSET_NAME)
    changed = False
    for name in holders:
        if name != target:
            # one place only: a stale value elsewhere would contradict the new one
            _clear(ifc_file, element, psets[name]["id"])
            changed = True
    if status is None:
        return changed
    # the template makes this an IfcPropertyEnumeratedValue (PEnum_ElementStatus; Bonsai's EPset_Status template
    # EPEnum_ElementStatus). Always a list, as upstream's bim.assign_status writes it: upstream's Status panel
    # (tool.Sequence.get_element_status) asserts a list (review 2026-12-16). A plain label only if no template.
    value = [status] if target != EPSET_NAME or _has_template(ifc_file, EPSET_NAME) else status
    current = psets.get(target, {}).get("Status")
    if current == value:
        return changed
    if target in psets:
        pset = _own_pset(ifc_file, element, psets[target]["id"])
        if isinstance(value, list) and any(
            p.Name == "Status" and not p.is_a("IfcPropertyEnumeratedValue") for p in pset.HasProperties or ()
        ):
            # a label written by another program (e.g. IFCLABEL('EXISTING')): edit_pset cannot turn a single
            # value into an enumerated one, so the old property goes first
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Status": None})
    else:
        pset = ifcopenshell.api.pset.add_pset(ifc_file, product=element, name=target)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Status": value})
    return True


def set_status(ifc_file: ifcopenshell.file, elements, status: str | None) -> dict:
    """Set the status of elements, with the rules for fillings and aggregate parts (module notes).
    Returns a report: changed / fillings / parts (ids changed), refused (fillings in a Rivs host that were not
    set to Rivs), skipped (count of elements that cannot have a status: openings, spaces, annotations), from_type
    (elements cleared that still have a status through their type)."""
    report = {"changed": set(), "fillings": set(), "parts": set(), "refused": [], "skipped": 0, "from_type": []}
    todo = []
    seen = set()
    for element in elements:
        if element is None or element.id() in seen:
            continue
        seen.add(element.id())
        if not can_have_status(element):
            report["skipped"] += 1
            continue
        todo.append(element)
    explicit = {e.id() for e in todo}
    for element in todo:
        host = host_of(element)
        if host is not None and status != "DEMOLISH" and host.id() not in explicit and own_status(host) == "DEMOLISH":
            report["refused"].append(element)
            continue
        if write_status(ifc_file, element, status):
            report["changed"].add(element.id())
        if status is None and own_status(element) is not None:
            # review 2026-12-16: cleared on the element, but its type still carries a status, so it keeps that one
            report["from_type"].append(element)
        if status is not None:
            # its doors and windows: all of them when the wall goes, otherwise only those without a status
            for filling in fillings_of(element):
                if filling.id() in explicit or not can_have_status(filling):
                    continue
                if status == "DEMOLISH" or own_status(filling) is None:
                    if write_status(ifc_file, filling, status):
                        report["fillings"].add(filling.id())
        # parts of an aggregate (stair flights, assembly parts) follow the whole, also when it is cleared
        for part in ifcopenshell.util.element.get_parts(element) or ():
            if part.id() in explicit or not can_have_status(part):
                continue
            if write_status(ifc_file, part, status):
                report["parts"].add(part.id())
    return report


def contradictions(ifc_file: ifcopenshell.file) -> list[tuple[ifcopenshell.entity_instance, str]]:
    """Doors and windows whose status does not fit their host wall: (element, message)."""
    problems = []
    type_cache: dict[int, str | None] = {}
    for element in ifc_file.by_type("IfcElement"):
        if not getattr(element, "FillsVoids", None):
            continue
        host = host_of(element)
        if host is None:
            continue
        mine, theirs = own_status(element, type_cache), own_status(host, type_cache)
        name = element.Name or element.is_a()
        host_name = host.Name or host.is_a()
        if theirs == "DEMOLISH" and mine not in (None, "DEMOLISH"):
            problems.append(
                (
                    element,
                    f"{name} is {LABELS[mine]} but its wall {host_name} is Demolished: it is drawn and counted as Demolished",
                )
            )
        elif theirs == "NEW" and mine == "EXISTING":
            problems.append(
                (element, f"{name} is Existing in the new wall {host_name}: correct only for a reused door or window")
            )
    return problems
