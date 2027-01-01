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
"""Which doors and windows belong in a plan (fork, 2027-01-01).

A door's swing is a flat symbol at its threshold, so a plan that sees down past its own floor (a railing or a column of
the storey reaches further down) also got the swings of the doors on the storey below. Where the upper floor covered a
swing it was hidden; an entrance door that opens outwards was not. A plan now shows the doors and windows of its own
floor, a few steps down included, and those of a lower part of its own storey.
"""

from __future__ import annotations

from typing import NamedTuple

import ifcopenshell.util.element
import ifcopenshell.util.unit
from mathutils import Vector

import bonsai.tool as tool

REACH = 0.6  # m: a few steps down is still this floor; half a storey is not
STATED = 2.0  # m: the plan's stored storey counts when the cut is this near above it (a plan copied upwards keeps it)
APART = 1.0  # m: a level closer than this under the floor is no storey of its own


class Floor(NamedTuple):
    storey: object
    level: float
    under: float | None  # the level of the storey below
    cut: float
    unit: float


def of(camera) -> Floor | None:
    """The floor a plan shows; None for other views, and when no storey lies under the cut."""
    file = tool.Ifc.get()
    if camera is None or not file:
        return None
    if (camera.matrix_world.to_3x3() @ Vector((0, 0, -1))).normalized().z > -0.99:
        return None
    cut = camera.matrix_world.translation.z
    levels = [(o.matrix_world.translation.z, s) for s in file.by_type("IfcBuildingStorey") if (o := tool.Ifc.get_object(s))]  # fmt: skip
    below = [one for one in levels if one[0] <= cut + 1e-4]
    if not below:
        return None
    drawing = tool.Ifc.get_entity(camera)
    stated = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "AssociatedLevel") if drawing else None
    own = [one for one in below if stated and one[1].GlobalId == stated and cut - one[0] <= STATED]
    level, storey = own[0] if own else max(below, key=lambda one: one[0])
    under = max((z for z, _ in levels if z < level - APART), default=None)
    return Floor(storey, level, under, cut, ifcopenshell.util.unit.calculate_unit_scale(file))


def shows(floor: Floor | None, entity, z: float) -> bool:
    """z: the height of the threshold or the sill, in the world."""
    if floor is None or entity is None or not (entity.is_a("IfcDoor") or entity.is_a("IfcWindow")):
        return True
    if z >= floor.level - REACH:
        return True
    if entity.is_a("IfcWindow") and z + (entity.OverallHeight or 0) * floor.unit > floor.cut:
        return True  # a tall window that the plan cuts
    if ifcopenshell.util.element.get_container(entity, ifc_class="IfcBuildingStorey") != floor.storey:
        return False
    return floor.under is None or z > floor.under + REACH


def without_those_below(camera, elements: set) -> set:
    """The elements of a plan without the doors and windows of the storeys below that would be shown as flat symbols."""
    if (floor := of(camera)) is None:
        return elements
    out = set()
    for element in elements:
        if element.is_a("IfcDoor") or element.is_a("IfcWindow"):
            obj = tool.Ifc.get_object(element)
            if obj is not None and not shows(floor, element, obj.matrix_world.translation.z) and _has_symbol(element):
                continue
        out.add(element)
    return out


def _has_symbol(element) -> bool:
    import ifcopenshell.util.representation

    return any(ifcopenshell.util.representation.get_representation(element, "Plan", name) for name in ("Body", "Facetation"))  # fmt: skip
