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
"""Littera wizard logic (fork, batch 7c-21, 2026-12-22). No bpy.

A door/window/glazed-partition type gets the office's littera (Martin's convention, memory
feedback_martin_littra_convention): <BIP code><module width or running number>-<variant>, e.g. DT10-1, YGPA15-2,
F7-1. Windows (F...) and roof windows (TF) count a running number; everything else the module width (width in mm
/ 100). The variant is the next free one for that code and number. Applying writes the type Name
("<littera> <description>"), its Tag (the littera) and one IfcClassificationReference in an IfcClassification "BIP"
(Identification = the code, Name = its Swedish name), replacing an earlier BIP reference.

Only the BIP opening codes already shipped with the fork (health/littera_bip.py) are offered. The full BIP list
(with its BSAB columns) is not shipped: its licence could not be read on bipkoder.se (2026-12-22).
"""

from __future__ import annotations

import re
from typing import Optional

import ifcopenshell.api.classification
import ifcopenshell.util.classification
import ifcopenshell.util.element
import ifcopenshell.util.unit

from bonsai.bim.module.health.littera_bip import BIP_OPENING_CODES, check, first_word

CLASSIFICATION = "BIP"
RUNNING_NUMBER = ("F", "FD", "FF", "FL", "FO", "TF")
_LITTERA = re.compile(r"^([A-ZÅÄÖ]{1,6})(\d{1,3})([A-Za-z]?)((?:-\d+)*)$")

OPENING_TYPES = ("IfcDoorType", "IfcWindowType", "IfcDoorStyle", "IfcWindowStyle", "IfcCurtainWallType")


def applies_to(element_type) -> bool:
    return element_type is not None and element_type.is_a() in OPENING_TYPES


def littera_of(element_type) -> str:
    tag = getattr(element_type, "Tag", None) or ""
    word = tag if _LITTERA.match(tag or "") else first_word(element_type.Name)
    return word if _LITTERA.match(word or "") else ""


def has_valid_littera(element_type) -> bool:
    word = littera_of(element_type)
    return bool(word) and check(word, element_type.is_a(), element_type.Name or "").ok


def _is_external(element_type) -> bool:
    for pset in ("Pset_DoorCommon", "Pset_WindowCommon"):
        if ifcopenshell.util.element.get_pset(element_type, pset, "IsExternal"):
            return True
    for occurrence in ifcopenshell.util.element.get_types(element_type)[:20]:
        for pset in ("Pset_DoorCommon", "Pset_WindowCommon"):
            if ifcopenshell.util.element.get_pset(occurrence, pset, "IsExternal"):
                return True
    return False


def default_code(element_type) -> str:
    word = littera_of(element_type)
    m = _LITTERA.match(word) if word else None
    if m and m.group(1) in BIP_OPENING_CODES:
        return m.group(1)
    if element_type.is_a() in ("IfcWindowType", "IfcWindowStyle"):
        return "F"
    if element_type.is_a() == "IfcCurtainWallType":
        return "YGP" if _is_external(element_type) else "GP"
    named = re.match(r"([A-ZÅÄÖ]+)\s?\d", element_type.Name or "")  # "YD9x21 Förråd"
    if named and named.group(1) in BIP_OPENING_CODES and named.group(1) != "F":
        return named.group(1)
    return "YD" if _is_external(element_type) else "D"


def width_mm(ifc_file, element_type) -> Optional[float]:
    """The type's width: its occurrences' OverallWidth (the most common), else none."""
    scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file) * 1000.0
    widths = [
        float(o.OverallWidth) * scale
        for o in ifcopenshell.util.element.get_types(element_type)
        if getattr(o, "OverallWidth", None)
    ]
    if not widths:
        return None
    return max(set(round(w) for w in widths), key=[round(w) for w in widths].count)


# what tells a door type from its mirrored twin
SIDE_WORDS = re.compile(r"\s*\(spegelvänd\)|\s*\b(vänster|höger)(hängd)?\b", re.IGNORECASE)


def twins(ifc_file, element_type) -> list:
    """The same type hung the other way: its own type in IFC, but one mark at the office (fork, 2026-12-23)."""
    name = SIDE_WORDS.sub("", element_type.Name or "").strip()
    return [
        t
        for t in ifc_file.by_type(element_type.is_a())
        if name
        and t != element_type
        and t.Name != element_type.Name
        and SIDE_WORDS.sub("", t.Name or "").strip() == name
    ]


def _all_litteras(ifc_file, exclude=None) -> list[str]:
    out = []
    own = [exclude, *twins(ifc_file, exclude)] if exclude is not None else []
    for t in ifc_file.by_type("IfcTypeProduct"):
        if t not in own and (w := littera_of(t)):
            out.append(w)
    return out


def propose_number(ifc_file, element_type, code: str) -> str:
    if code in RUNNING_NUMBER:
        used = []
        for w in _all_litteras(ifc_file, element_type):
            m = _LITTERA.match(w)
            if m and m.group(1) == code:
                used.append(int(m.group(2)))
        return str(max(used, default=0) + 1)
    width = width_mm(ifc_file, element_type)
    return str(max(1, round(width / 100.0))) if width else ""


def next_variant(ifc_file, element_type, code: str, number: str) -> int:
    base = f"{code}{number}"
    used = set()
    for w in _all_litteras(ifc_file, element_type):
        m = _LITTERA.match(w)
        if m and f"{m.group(1)}{m.group(2)}{m.group(3)}" == base and m.group(4):
            used.add(int(m.group(4).split("-")[1]))
    n = 1
    while n in used:
        n += 1
    return n


def description_of(element_type, code: str) -> str:
    name = (element_type.Name or "").strip()
    word = first_word(name)
    if word and _LITTERA.match(word):
        name = name.split(":", 1)[-1].strip()[len(word) :].strip()
    return name or BIP_OPENING_CODES.get(code, "")


def compose(code: str, number: str, variant: int) -> str:
    return f"{code}{number}-{variant}"


def problem(ifc_file, element_type, littera: str) -> str:
    """'' when the littera can be used; else a sentence why not."""
    verdict = check(littera, element_type.is_a(), element_type.Name or "")
    if not verdict.ok:
        return verdict.reason
    if not re.search(r"\d", littera):
        return "the number is missing."
    if littera in _all_litteras(ifc_file, element_type):
        return f"{littera} is already used by another type."
    return ""


def apply(ifc_file, element_type, littera: str, description: str) -> None:
    from bonsai.bim.module.littera import instances

    code, old = _LITTERA.match(littera).group(1), littera_of(element_type)
    element_type.Name = f"{littera} {description}".strip()
    element_type.Tag = littera
    classification = next((c for c in ifc_file.by_type("IfcClassification") if c.Name == CLASSIFICATION), None)
    if classification is None:
        classification = ifcopenshell.api.classification.add_classification(ifc_file, classification=CLASSIFICATION)
    if ifc_file.schema == "IFC2X3":  # wants more fields than the API fills in, and no relation to the project
        classification.Source = classification.Source or CLASSIFICATION
        classification.Edition = classification.Edition or "-"
        for rel in ifc_file.by_type("IfcRelAssociatesClassification"):
            if rel.RelatingClassification == classification:
                ifc_file.remove(rel)
    for ref in list(ifcopenshell.util.classification.get_references(element_type, should_inherit=False)):
        if ifcopenshell.util.classification.get_classification(ref) == classification:
            ifcopenshell.api.classification.remove_reference(ifc_file, reference=ref, products=[element_type])
    ifcopenshell.api.classification.add_reference(
        ifc_file,
        products=[element_type],
        identification=code,
        name=BIP_OPENING_CODES.get(code, code),
        classification=classification,
    )
    instances.follow_mark(ifc_file, element_type, old if old != littera else "")
