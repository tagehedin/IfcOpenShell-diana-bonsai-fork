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
"""A stair can be several objects: flights and landings. For a railing they are one (fork, 2027-01-02)."""

from __future__ import annotations

import bpy
import ifcopenshell.util.element
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.railing import edges
from bonsai.bim.module.turning_stair import builder as stairs


def _is_solid(obj) -> bool:
    return isinstance(obj, bpy.types.Object) and obj.type == "MESH" and bool(obj.data.polygons)


def _stair_of(obj):
    element = tool.Ifc.get_entity(obj)
    if element is None or not element.is_a("IfcElement"):
        return None
    stair = ifcopenshell.util.element.get_aggregate(element)
    return stair if stair is not None and stair.is_a("IfcStair") else None


def parts(obj) -> list:
    """The flights and landings of the stair that this object is a part of, or only the object itself."""
    if (stair := _stair_of(obj)) is None:
        return [obj]
    elements = [e for e in ifcopenshell.util.element.get_parts(stair) if e.is_a("IfcStairFlight") or e.is_a("IfcSlab")]
    found = [o for e in sorted(elements, key=lambda e: e.id()) if _is_solid(o := tool.Ifc.get_object(e))]
    return found if len(found) > 1 else [obj]


def rests_of(obj) -> tuple:
    """The heights where a flight has arrived, in metres: landings, and for a stair of the stair tool the floor too."""
    if (stair := _stair_of(obj)) is None:
        return ()
    out = []
    for part in parts(obj):
        if tool.Ifc.get_entity(part).is_a("IfcSlab"):
            out.append(max((part.matrix_world @ Vector(c)).z for c in part.bound_box))
    data, place = stairs.data_of(stair), tool.Ifc.get_object(stair)
    if data is not None and place is not None:
        out.append(place.matrix_world.translation.z + data["rise"] / 1000)
    return tuple(out)


def edges_of(obj, depsgraph) -> edges.Edges:
    first, *more = parts(obj)
    return edges.Edges(first, depsgraph, more, rests_of(obj))
