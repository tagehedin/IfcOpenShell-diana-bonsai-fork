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

"""The "BIP" property set on every element, computed from the model on each save.

diana-bonsai-fork 2026-12-11 (Martin: "ja allt låter bra, kör på"). Target: A-Sidan's Revit IFC export definition
(BIM/reference/bip/BIP_revit_conf.txt, BIP per bipkoder.se): one pset "BIP" on every IfcElement OCCURRENCE.

Where each value comes from (sources live on the TYPE, so a change on the type reaches every occurrence):
  TypeID           littra = first word of the type name when it looks like one (D10-1, YGP17-1, F7), else type Tag
  TypeDescription  type pset BIP.TypeDescription, else the type's Description
  BSABe, BSABwr    type pset BIP.BSABe / BIP.BSABwr
  FireRating       Pset_<Class>Common.FireRating (occurrence or type)
  Material         the element's (or type's) material or material set name
  StoreyName       the storey the element is contained in (through openings/aggregates)
  WallStoreyName   walls only: the same storey
  Width, Height    doors and windows: OverallWidth / OverallHeight (sidelights included)
  WallHeight       walls only: extrusion depth of the body
  SpaceName/Number IfcSpace: LongName / Name; elements contained in a space: that space's
Only non-empty values are written, as Revit's exporter does. The pset is overwritten on every save: edit the
type, not the occurrence's BIP pset. Models made in another program (Archicad, Revit) are never touched.
"""

from __future__ import annotations

import math
import re
from typing import Any, Optional

import ifcopenshell
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.unit

PSET = "BIP"
LITTRA = re.compile(r"^[A-ZÅÄÖ]{1,6}\d+[A-Za-z]?(-\d+)*$")


def _first_littra(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    text = text.split(":", 1)[-1].strip()  # Revit exports "Family:Type"
    first = text.split(" ", 1)[0] if text else ""
    return first if first and LITTRA.match(first) else None


def _own_common_value(element: ifcopenshell.entity_instance, prop_name: str) -> Optional[Any]:
    """A property of the element's own Pset_<Class>Common, read directly (no inheritance, fast)."""
    for rel in getattr(element, "IsDefinedBy", None) or []:
        if not rel.is_a("IfcRelDefinesByProperties"):
            continue
        pset = rel.RelatingPropertyDefinition
        name = pset.Name or ""
        if name.startswith("Pset_") and name.endswith("Common"):
            for prop in getattr(pset, "HasProperties", None) or []:
                if prop.Name == prop_name and getattr(prop, "NominalValue", None) is not None:
                    return prop.NominalValue.wrappedValue
    for pset in getattr(element, "HasPropertySets", None) or []:  # type objects
        name = pset.Name or ""
        if name.startswith("Pset_") and name.endswith("Common"):
            for prop in getattr(pset, "HasProperties", None) or []:
                if prop.Name == prop_name and getattr(prop, "NominalValue", None) is not None:
                    return prop.NominalValue.wrappedValue
    return None


def littra(
    type_element: Optional[ifcopenshell.entity_instance], element: Optional[ifcopenshell.entity_instance] = None
) -> Optional[str]:
    """Type mark: first word of the type name (D10-1 Innerdörr), else of Pset_*Common.Reference, else the
    type's Tag unless it is a bare number (Revit writes its element id there)."""
    if type_element is not None and (found := _first_littra(type_element.Name)):
        return found
    for candidate in (type_element, element):
        if candidate is not None and (found := _first_littra(_own_common_value(candidate, "Reference"))):
            return found
    tag = getattr(type_element, "Tag", None) if type_element is not None else None
    return tag if tag and not str(tag).isdigit() else None


def _storey(element: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    seen = set()
    current = element
    while current is not None and current.id() not in seen:
        seen.add(current.id())
        container = ifcopenshell.util.element.get_container(current)
        if container is not None:
            while container is not None and not container.is_a("IfcBuildingStorey"):
                container = ifcopenshell.util.element.get_aggregate(container)
            if container is not None:
                return container
        # fillings sit in an opening which voids a host; aggregates have a parent
        filled = getattr(current, "FillsVoids", None)
        if filled:
            current = filled[0].RelatingOpeningElement.VoidsElements[0].RelatingBuildingElement
            continue
        current = ifcopenshell.util.element.get_aggregate(current)
    return None


def _space(element: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    container = ifcopenshell.util.element.get_container(element)
    return container if container is not None and container.is_a("IfcSpace") else None


def _material_name(element: ifcopenshell.entity_instance) -> Optional[str]:
    """A single material's name. Layered and profiled sets (walls, slabs, beams) are described by their type,
    so they get no Material value, as in the Revit export."""
    material = ifcopenshell.util.element.get_material(element, should_skip_usage=True)
    if material is None:
        return None
    if material.is_a("IfcMaterial"):
        return material.Name
    if material.is_a("IfcMaterialLayerSet") or material.is_a("IfcMaterialProfileSet"):
        return None
    materials = ifcopenshell.util.element.get_materials(element)
    return materials[0].Name if materials else None


def _wall_height(element: ifcopenshell.entity_instance) -> Optional[float]:
    representation = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
    if not representation:
        return None
    representation = ifcopenshell.util.representation.resolve_representation(representation)
    for item in representation.Items:
        while item.is_a("IfcBooleanResult"):
            item = item.FirstOperand
        if item.is_a("IfcExtrudedAreaSolid"):
            return float(item.Depth)
    return None


def _profile_size(type_element: ifcopenshell.entity_instance) -> Optional[tuple[float, float]]:
    """Width and height of the Model/Profile/ELEVATION_VIEW outline (the opening Bonsai cuts)."""
    representation = ifcopenshell.util.representation.get_representation(
        type_element, "Model", "Profile", "ELEVATION_VIEW"
    )
    if not representation:
        return None
    representation = ifcopenshell.util.representation.resolve_representation(representation)
    for item in representation.Items:
        points = getattr(getattr(item, "Points", None), "CoordList", None)
        if points:
            xs, zs = [p[0] for p in points], [p[-1] for p in points]
            return max(xs) - min(xs), max(zs) - min(zs)
    return None


def _common_fire_rating(element: ifcopenshell.entity_instance) -> Optional[str]:
    value = _own_common_value(element, "FireRating")
    return str(value) if value else None


def _scan_own_psets(element: ifcopenshell.entity_instance) -> tuple[Optional[ifcopenshell.entity_instance], dict]:
    """One pass over the occurrence's own psets: (its BIP pset, {Reference, FireRating} from Pset_*Common)."""
    bip, common = None, {}
    for rel in getattr(element, "IsDefinedBy", None) or []:
        if not rel.is_a("IfcRelDefinesByProperties"):
            continue
        pset = rel.RelatingPropertyDefinition
        name = pset.Name or ""
        if name == PSET:
            bip = pset
        elif name.startswith("Pset_") and name.endswith("Common"):
            for prop in getattr(pset, "HasProperties", None) or []:
                if prop.Name in ("Reference", "FireRating") and getattr(prop, "NominalValue", None) is not None:
                    common[prop.Name] = prop.NominalValue.wrappedValue
    return bip, common


def compute(
    element: ifcopenshell.entity_instance, cache: Optional[dict] = None, own: Optional[tuple] = None
) -> dict[str, Any]:
    """The BIP values of one element (occurrence or space); None for values that don't apply."""
    values: dict[str, Any] = {}
    if element.is_a("IfcSpace"):
        values["SpaceName"] = element.LongName
        values["SpaceNumber"] = element.Name
        storey = _storey(element)
        values["StoreyName"] = storey.Name if storey else None
        return values

    type_element = ifcopenshell.util.element.get_type(element)
    key = type_element.id() if type_element is not None else None
    if cache is not None and key is not None and key in cache:
        type_values = cache[key]
    else:
        type_bip = (ifcopenshell.util.element.get_pset(type_element, PSET) if type_element else None) or {}
        type_values = {
            "TypeID": littra(type_element),
            "TypeDescription": type_bip.get("TypeDescription") or (type_element.Description if type_element else None),
            "BSABe": type_bip.get("BSABe"),
            "BSABwr": type_bip.get("BSABwr"),
            "FireRating": _common_fire_rating(type_element) if type_element else None,
        }
        if cache is not None and key is not None:
            cache[key] = type_values
    values.update(type_values)
    # occurrence values override the type's
    _, common = own if own is not None else _scan_own_psets(element)
    if not values["TypeID"]:
        values["TypeID"] = _first_littra(common.get("Reference"))
    if common.get("FireRating"):
        values["FireRating"] = str(common["FireRating"])
    values["Material"] = _material_name(element)
    storey = _storey(element)
    values["StoreyName"] = storey.Name if storey else None
    space = _space(element)
    values["SpaceName"] = space.LongName if space else None
    values["SpaceNumber"] = space.Name if space else None
    if element.is_a("IfcDoor") or element.is_a("IfcWindow"):
        width, height = element.OverallWidth, element.OverallHeight
        if (not width or not height) and type_element is not None:
            # non-parametric types (e.g. our glaspartier) don't set OverallWidth: read the opening outline
            width, height = width or None, height or None
            outline = _profile_size(type_element)
            if outline:
                width, height = width or outline[0], height or outline[1]
        values["Width"] = width
        values["Height"] = height
    if element.is_a("IfcWall"):
        values["WallStoreyName"] = values["StoreyName"]
        values["WallHeight"] = _wall_height(element)
    return values


def _clean(values: dict[str, Any], digits: int = 4) -> dict[str, Any]:
    out = {}
    for k, v in values.items():
        if v is None or v == "":
            continue
        out[k] = round(float(v), digits) if isinstance(v, float) else v
    return out


# IFC data types as in A-Sidan's Revit export definition (BIP_revit_conf.txt)
LENGTHS = {"Height", "Width", "WallHeight"}
TEXTS = {"StoreyName", "WallStoreyName"}


def _typed(ifc_file: ifcopenshell.file, changes: dict[str, Any]) -> dict[str, Any]:
    typed = {}
    for k, v in changes.items():
        if v is None:
            typed[k] = None
        elif k in LENGTHS:
            typed[k] = ifc_file.createIfcLengthMeasure(float(v))
        elif k in TEXTS:
            typed[k] = ifc_file.createIfcText(str(v))
        else:
            typed[k] = ifc_file.createIfcLabel(str(v))
    return typed


# Programs whose models the fork writes the BIP pset for. A model whose IfcProject was made by another program
# (Archicad, Revit, ...) keeps its own BIP values: its author exported them, and the fork's computed values would
# overwrite or remove them (2026-12-17: one save of the Archicad A-40 model lost 15,234 values).
OWN_APPLICATIONS = ("bonsai", "blenderbim", "ifcopenshell")


def foreign_application(ifc_file: ifcopenshell.file) -> Optional[str]:
    """The program that made the model's IfcProject when it is not Bonsai/IfcOpenShell, else None.
    Bonsai-made projects have no owning application, and a foreign one survives a save in Bonsai."""
    for project in ifc_file.by_type("IfcProject"):
        history = getattr(project, "OwnerHistory", None)
        app = getattr(history, "OwningApplication", None) if history else None
        name = (
            (getattr(app, "ApplicationFullName", None) or getattr(app, "ApplicationIdentifier", None) or "")
            if app
            else ""
        )
        if name and not any(own in name.lower() for own in OWN_APPLICATIONS):
            return name
    return None


# Every property the fork computes (compute()); any other name in a BIP pset means another program wrote it.
COMPUTED = frozenset(
    {
        "TypeID",
        "TypeDescription",
        "BSABe",
        "BSABwr",
        "FireRating",
        "Material",
        "StoreyName",
        "WallStoreyName",
        "Width",
        "Height",
        "WallHeight",
        "SpaceName",
        "SpaceNumber",
    }
)


def _has_foreign_props(pset: ifcopenshell.entity_instance) -> bool:
    return any(p.Name not in COMPUTED for p in (getattr(pset, "HasProperties", None) or []))


def is_foreign_model(ifc_file: Optional[ifcopenshell.file]) -> Optional[str]:
    """Who made the model when it was made in another program (Archicad, Revit, MagiCAD, ...), else None.

    Fork data computed on save or load (BIP values, the Inset mirror) must not be added to such a model: it is
    another author's export, and Martin saves it in Bonsai to coordinate, not to take it over (2026-12-17: one
    save of the Archicad A-40 model added a 'Placement' pset to 107 windows/doors).
    Two signs, either one is enough:
    - the IfcProject names an owning application that is not Bonsai/IfcOpenShell (survives a save in Bonsai);
    - the IfcProject names none (e.g. MagiCAD) but at least half of the file's BIP psets hold properties the fork
      never writes. Fewer such psets (a few elements pasted into a fork model) do not make the model foreign."""
    if ifc_file is None:
        return None
    if app := foreign_application(ifc_file):
        return app
    bip_psets = [p for p in ifc_file.by_type("IfcPropertySet") if p.Name == PSET]
    foreign = sum(1 for p in bip_psets if _has_foreign_props(p))
    if bip_psets and foreign * 2 >= len(bip_psets):
        return "another program (its BIP properties are not the fork's)"
    return None


def sync(ifc_file: ifcopenshell.file, dry_run: bool = False) -> dict[str, Any]:
    """Write the BIP pset on every IfcElement occurrence and IfcSpace. Only changed psets are touched.
    Models made in another program are left alone, also the elements it exported without BIP (is_foreign_model);
    in a fork model, single elements with another program's BIP values are left alone one by one below."""
    stats = {"elements": 0, "changed": 0, "removed": 0}
    if who := is_foreign_model(ifc_file):
        stats["skipped_foreign"] = who
        return stats
    # lengths to 0.1 mm in project units (1 decimal in mm, 4 in m)
    scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    digits = max(0, round(math.log10(scale / 0.0001)))
    cache: dict = {}
    elements = list(ifc_file.by_type("IfcElement")) + list(ifc_file.by_type("IfcSpace"))
    for element in elements:
        if element.is_a("IfcFeatureElement"):  # openings, projections: not building parts
            continue
        stats["elements"] += 1
        own = _scan_own_psets(element)
        pset = own[0]
        wanted = _clean(compute(element, cache, own), digits)
        current = (
            {
                p.Name: p.NominalValue.wrappedValue
                for p in (getattr(pset, "HasProperties", None) or [])
                if getattr(p, "NominalValue", None) is not None
            }
            if pset is not None
            else {}
        )
        if not wanted:
            if pset is not None and _has_foreign_props(pset):
                stats["foreign_psets"] = stats.get("foreign_psets", 0) + 1
                continue
            if pset is not None and not dry_run:
                ifcopenshell.api.pset.remove_pset(ifc_file, product=element, pset=pset)
                stats["removed"] += 1
            continue
        # properties no longer applicable are removed (None purges them)
        changes = {k: v for k, v in wanted.items() if current.get(k) != v}
        changes.update({k: None for k in current if k not in wanted})
        if not changes:
            continue
        if pset is not None and _has_foreign_props(pset):
            # A BIP pset with properties the fork never writes was made by another program (e.g. MagiCAD's
            # 'Running Index'), also in files whose IfcProject names no application: leave it as its author made it.
            stats["foreign_psets"] = stats.get("foreign_psets", 0) + 1
            continue
        stats["changed"] += 1
        if dry_run:
            continue
        if pset is None:
            pset = ifcopenshell.api.pset.add_pset(ifc_file, product=element, name=PSET)
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=_typed(ifc_file, changes))
    return stats
