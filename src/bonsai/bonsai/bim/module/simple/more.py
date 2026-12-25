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

"""The card's two further depths: More shows fire, sound and layers, All IFC Data the rest of what the project knows.
They stay open for the next object until they are closed. Nothing is changed here."""

import time
from typing import Any, NamedTuple

import ifcopenshell.util.element
import ifcopenshell.util.pset
import ifcopenshell.util.unit

import bonsai.tool as tool

CARD, MORE, ALL = 0, 1, 2
# property of Pset_<class>Common: what the card calls it. Shown when the class has it, also when nobody has filled it in
WANTED = {
    "IsExternal": "Outside",
    "FireRating": "Fire",
    "AcousticRating": "Sound",
    "LoadBearing": "Load Bearing",
    "ThermalTransmittance": "U-value",
    "SecurityRating": "Security",
    "Status": "Status",
}
QUANTITIES = {
    "NetSideArea": ("Net Area", "AREAUNIT", "m²"),
    "NetArea": ("Net Area", "AREAUNIT", "m²"),
    "Area": ("Area", "AREAUNIT", "m²"),
    "NetVolume": ("Net Volume", "VOLUMEUNIT", "m³"),
}
EMPTY = "–"

depth = CARD
first = 0  # of the rows that are shown, when there are more than there is room for
opened = ""  # the property set that is open
_seen: tuple = (None, 0.0, [])


class Row(NamedTuple):
    label: str
    value: str = ""
    press: str = ""  # a property set that a click opens
    within: bool = False


def words(value: Any) -> str:
    if value is None or value == "":
        return EMPTY
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        return f"{round(value, 3):g}" if abs(value) < 1e6 else f"{value:.0f}"
    if isinstance(value, (list, tuple)):
        return ", ".join(words(v) for v in value) or EMPTY
    if isinstance(value, dict):  # a complex property
        return ", ".join(f"{k}: {words(v)}" for k, v in value.items() if k != "id") or EMPTY
    return str(value)


def spaced(name: str) -> str:
    """ThermalTransmittance: Thermal Transmittance"""
    return "".join(f" {c}" if i and c.isupper() and name[i - 1].islower() else c for i, c in enumerate(name))


def _usual(element, psets: dict) -> list[Row]:
    ifc_file = tool.Ifc.get()
    of_type = ifcopenshell.util.element.get_type(element)
    found = []
    for label, holder in (("Mark", element), ("Type Mark", of_type)):
        mark = getattr(holder, "Tag", None) if holder is not None else None
        if mark and not mark.isdigit():  # Revit writes its element id there
            found.append(Row(label, mark))
    name = f"Pset_{element.is_a()[3:].removesuffix('StandardCase')}Common"
    template = ifcopenshell.util.pset.get_template(ifc_file.schema_identifier).get_by_name(name)
    known = {t.Name for t in template.HasPropertyTemplates} if template else set()
    values = psets.get(name, {})
    for prop, label in WANTED.items():
        if prop in known or prop in values:
            value = words(values.get(prop))
            found.append(Row(label, value.capitalize() if prop == "Status" else value))
    for quantity, (label, unit, symbol) in QUANTITIES.items():
        value = next((p[quantity] for n, p in psets.items() if n.startswith("Qto_") and p.get(quantity)), None)
        if isinstance(value, (int, float)) and label not in [r.label for r in found]:
            value *= ifcopenshell.util.unit.calculate_unit_scale(ifc_file, unit)
            found.append(Row(label, f"{value:.2f} {symbol}"))
    return found + _layers(element, ifc_file)


def _layers(element, ifc_file) -> list[Row]:
    material = ifcopenshell.util.element.get_material(element, should_skip_usage=True)
    if material is None:
        return []
    if not material.is_a("IfcMaterialLayerSet"):
        names = dict.fromkeys(m.Name or "Unnamed" for m in ifcopenshell.util.element.get_materials(element))
        return [Row("Material" if not i else "", name) for i, name in enumerate(names)]
    mm = ifcopenshell.util.unit.calculate_unit_scale(ifc_file) * 1000
    return [
        Row("" if i else "Layers", f"{layer.LayerThickness * mm:g} {layer.Material.Name if layer.Material else EMPTY}")
        for i, layer in enumerate(material.MaterialLayers)
    ]


def _all(element, psets: dict) -> list[Row]:
    found = [
        Row("Class", element.is_a()),
        Row("Predefined Type", words(ifcopenshell.util.element.get_predefined_type(element))),
        Row("Name", words(element.Name)),
        Row("Description", words(element.Description)),
        Row("GlobalId", element.GlobalId),
    ]
    for name in sorted(psets):
        found.append(Row(name, press=name))
        if name == opened:
            values = {k: v for k, v in psets[name].items() if k != "id"}
            found += [Row(spaced(k), words(v), within=True) for k, v in values.items()]
    return found


def rows(element) -> list[Row]:
    """What is shown below the card's buttons. Read again twice a second at most."""
    global _seen, first
    if depth == CARD:
        return []
    what = (element.id(), id(tool.Ifc.get()), depth, opened)
    if _seen[0] == what and 0 <= time.monotonic() - _seen[1] < 0.5:
        return _seen[2]
    if _seen[0] is not None and _seen[0][0] != what[0]:
        first = 0
    try:
        psets = ifcopenshell.util.element.get_psets(element)
        found = _usual(element, psets) or [Row("Nothing more is known")]
        if depth == ALL:
            found += _all(element, psets)
    except Exception as error:  # an unusual object: the rest of the card still works
        print(f"Simple: the data of {element} can't be read: {error!r}")
        found = [Row("Can't be read")]
    _seen = (what, time.monotonic(), found)
    return found


def part(found: list[Row], room: int) -> tuple[list[Row], int]:
    """(the rows there is room for, how many are left out). Room is kept for the line that turns to the others."""
    if len(found) <= room:
        return found, 0
    at = first if first < len(found) else 0
    shown = found[at : at + max(1, room - 1)]
    return shown, len(found) - len(shown)


def press(what: str, name: str, step: int = 0) -> None:
    global depth, first, opened
    if what == "MORE":
        depth, first = (MORE if depth == CARD else CARD), 0
    elif what == "ALL":
        depth, first = (ALL if depth != ALL else MORE), 0
    elif what == "TURN":
        first += step
    elif what == "OPEN":
        opened = "" if opened == name else name


def forget() -> None:
    global _seen
    _seen = (None, 0.0, [])
