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

"""A wall that is deleted takes its doors and windows along (fork, 2027-01-02).

Deleting a wall took away its holes and left the doors standing where they were. A new wall drawn in the same place
then had doors inside it that nobody saw in 3D, while they were still drawn on the plan, marked and counted in the
schedules. A door that is to be kept is moved into another wall first.
"""

import bpy
import ifcopenshell.util.element

import bonsai.tool as tool

WORDS = {"IfcDoor": ("door", "doors"), "IfcWindow": ("window", "windows")}


def _fillings(element) -> list:
    return [
        filling.RelatedBuildingElement
        for voids in getattr(element, "HasOpenings", None) or ()
        for filling in getattr(voids.RelatedOpeningElement, "HasFillings", None) or ()
    ]


def with_fillings(operator: bpy.types.Operator, objects: list[bpy.types.Object]) -> list[bpy.types.Object]:
    """The objects to delete, and the doors and windows that stand in them."""
    objects = list(objects)
    chosen = {o.as_pointer() for o in objects}
    followed: dict[str, int] = {}
    for obj in list(objects):
        element = tool.Ifc.get_entity(obj)
        if element is None or not element.is_a("IfcElement") or element.is_a("IfcFeatureElement"):
            continue
        if tool.Geometry.is_locked(element) or ifcopenshell.util.element.get_pset(element, "BBIM_Array"):
            continue  # it is not going to be deleted
        for filling in _fillings(element):
            other = tool.Ifc.get_object(filling)
            if other is None or other.as_pointer() in chosen:
                continue
            chosen.add(other.as_pointer())
            objects.append(other)
            word = filling.is_a() if filling.is_a() in WORDS else ""
            followed[word] = followed.get(word, 0) + 1
    if followed:
        told = [f"{n} {WORDS.get(c, ('thing', 'things'))[n > 1]}" for c, n in sorted(followed.items(), reverse=True)]
        told = " and ".join([", ".join(told[:-1]), told[-1]] if len(told) > 1 else told)
        many = sum(followed.values()) > 1
        operator.report({"INFO"}, f"{told} that stood in it {'were' if many else 'was'} deleted too")
    return objects
