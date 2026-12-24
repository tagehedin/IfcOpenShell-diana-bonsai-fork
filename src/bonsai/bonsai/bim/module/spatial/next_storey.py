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

"""What the "+" for a storey proposes: the next name and level, instead of "My BuildingStorey" at 0."""

from __future__ import annotations

import re

import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.unit

from bonsai.bim.module.spatial import storey_order

HEIGHT = 3.0  # metres, when there is only one storey to go by
NUMBER = re.compile(r"\d+")


def next_name(name: str) -> str | None:
    """E.g. "Plan 11" -> "Plan 12", "Plan 09" -> "Plan 10", "01 Entré" -> "02 Entré". None without a number."""
    found = list(NUMBER.finditer(name))
    if not found:
        return None
    match = found[-1]
    number = str(int(match[0]) + 1).zfill(len(match[0]))
    return name[: match.start()] + number + name[match.end() :]


def propose(storeys: list[tuple[str, float]]) -> tuple[str, float]:
    """(name, level in metres) after these storeys: (name, level), lowest first."""
    names = {name for name, _ in storeys}
    if not storeys:
        return "Plan 10", 0.0
    numbered = [i for i, (name, _) in enumerate(storeys) if next_name(name)]
    if numbered:
        i = numbered[-1]
        name = next_name(storeys[i][0])
        while name in names:
            name = next_name(name)
    else:
        i = len(storeys) - 1
        name = "Plan 11"  # the lowest storey is Plan 10 in the office's numbering
    level = storeys[i][1]
    below = [z for _, z in storeys[:i] if level - z > 1.0]  # not a landing half a metre down
    return name, round(level + (level - below[-1] if below else HEIGHT), 5)


def building_of(element: ifcopenshell.entity_instance) -> ifcopenshell.entity_instance:
    """Where a new storey belongs when this is chosen in the list: beside a storey, not inside it."""
    parent = element
    while parent is not None and (parent.is_a("IfcBuildingStorey") or parent.is_a("IfcSpace")):
        parent = ifcopenshell.util.element.get_aggregate(parent)
    return parent or element


def for_building(ifc_file: ifcopenshell.file, building: ifcopenshell.entity_instance) -> tuple[str, float]:
    scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    own = {part.id() for part in ifcopenshell.util.element.get_parts(building)}
    storeys = [s for s in storey_order.sorted_storeys(ifc_file) if s.id() in own]
    return propose([(s.Name or "", storey_order.elevation(s) * scale) for s in storeys])
