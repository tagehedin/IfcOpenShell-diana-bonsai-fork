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
"""Färgschema: colour a drawing's rooms by a property, with a legend (fork, batch 7b-19, 2026-12-22).

The scheme lives on the drawing (IfcAnnotation DRAWING), pset AS_Ritning, IfcText property "Färgschema" = JSON
{"property": "AS_Rum.Rumsfunktion", "colours": {"Kök": "#f2c48d", ...}, "legend": true}. The property is any
key ifcopenshell.util.selector.get_element_value understands ("Pset.Property", "Name", "LongName", ...).
Rooms whose value has no colour get none (they are left white), so a missing value is visible, not guessed.
Drawing it: fills.py (CAD2 linework). Never post-processes the SVG after export.
"""

from __future__ import annotations

import json

import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.selector

PSET = "AS_Ritning"
PROP = "Färgschema"
CLASSES = ("IfcSpace",)

# Light colours that keep black lines and text readable, in an order where neighbours differ.
PALETTE = (
    "#f6c89f",
    "#a9d4f5",
    "#c5e3a6",
    "#f3a9b9",
    "#d9c4ef",
    "#fbe39a",
    "#a8e2d8",
    "#e7c3a5",
    "#c9d1f7",
    "#f0b9e6",
    "#d6e8b0",
    "#b8d8e8",
)


def scheme_of(drawing) -> dict | None:
    text = ifcopenshell.util.element.get_pset(drawing, PSET, PROP)
    if not text:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or not data.get("property"):
        return None
    data.setdefault("colours", {})
    data.setdefault("legend", True)
    return data


def save_scheme(ifc_file, drawing, data: dict | None) -> None:
    pset = ifcopenshell.util.element.get_pset(drawing, PSET)
    if data is None:
        if pset:
            pset = ifc_file.by_id(pset["id"])
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={PROP: None}, should_purge=True)
            if not pset.HasProperties:
                ifcopenshell.api.pset.remove_pset(ifc_file, product=drawing, pset=pset)
        return
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=PSET)
    text = json.dumps(
        {"property": data["property"], "colours": data.get("colours", {}), "legend": bool(data.get("legend", True))},
        ensure_ascii=False,
    )
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={PROP: ifc_file.createIfcText(text)})


def value_of(element, key: str) -> str:
    try:
        value = ifcopenshell.util.selector.get_element_value(element, key)
    except Exception:
        return ""
    if value is None or isinstance(value, (list, tuple, dict)):
        return ""
    return str(value).strip()


def values_in_model(ifc_file, key: str) -> list[str]:
    values = {value_of(e, key) for c in CLASSES for e in ifc_file.by_type(c)}
    return sorted((v for v in values if v), key=str.lower)


def with_new_values(colours: dict[str, str], values: list[str]) -> dict[str, str]:
    """Keep existing colours; give each new value the next palette colour not in use."""
    out = dict(colours)
    used = set(out.values())
    free = [c for c in PALETTE if c not in used]
    i = 0
    for v in values:
        if v not in out:
            out[v] = free[i] if i < len(free) else PALETTE[(len(out)) % len(PALETTE)]
            i += 1
    return out


def hex_to_rgb(colour: str) -> tuple[int, int, int]:
    c = colour.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def rgb_to_hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v * 255))):02x}" for v in rgb[:3])
