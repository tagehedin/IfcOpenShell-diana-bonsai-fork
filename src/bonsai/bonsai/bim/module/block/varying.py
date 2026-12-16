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

"""Values that belong to one block copy, not to the block (fork, 2026-12-16).

Sync makes every copy of a block equal to the edited one. Some values must stay different in
each copy, as Revit's "values can vary by group instance": an apartment block placed on six
storeys has six sets of room numbers and door numbers. Sync never copies these values; each copy
keeps its own. A newly added element starts with the value of the element it was copied from.

The list is fixed here on purpose, so every copy behaves the same and nobody has to configure it:

- the Tag attribute of every element (Revit's Mark: door numbers, window numbers, other marks;
  Revit exports also put their element id here);
- a room's number and name (IfcSpace Name and LongName);
- these properties, in any property set: LGH nr., Lägenhetsnummer (apartment number),
  Rumsnummer (room number);
- these property sets, which hold data of one element only and are never copied or removed:
  the block's own records (BBIM_Block*), Bonsai's boolean and array records (they point at the
  element's own cuts and copies), BIP (recomputed from each element on every save) and
  AS_Rumsdata (measured from each room).
"""

from __future__ import annotations

import ifcopenshell

# Attributes that each copy keeps, per IFC class (the first matching class in the element's
# inheritance counts, so IfcSpace adds to nothing and IfcElement covers walls, doors, furniture).
VARYING_ATTRIBUTES: dict[str, tuple[str, ...]] = {
    "IfcElement": ("Tag",),
    "IfcSpace": ("Name", "LongName"),
}

# Properties that each copy keeps, in any property set. Compared without case, spaces and dots.
VARYING_PROPERTIES: tuple[str, ...] = (
    "LGH nr.",
    "Lägenhetsnummer",
    "Lagenhetsnummer",
    "Rumsnummer",
    "ApartmentNumber",
)

# Property sets that belong to one element and are never synced or removed by Sync.
OWN_PSETS: tuple[str, ...] = (
    "BBIM_BlockDefinition",
    "BBIM_BlockInstance",
    "BBIM_BlockMember",
    "BBIM_Boolean",
    "BBIM_Array",
    "BIP",
    "AS_Rumsdata",
)


def _norm(name: str | None) -> str:
    return "".join(ch for ch in (name or "").lower() if ch.isalnum())


_VARYING_PROPERTY_KEYS = {_norm(n) for n in VARYING_PROPERTIES}


def varying_attributes(element: ifcopenshell.entity_instance) -> set[str]:
    result: set[str] = set()
    for ifc_class, attributes in VARYING_ATTRIBUTES.items():
        if element.is_a(ifc_class):
            result.update(attributes)
    return result


def is_varying_property(name: str | None) -> bool:
    return _norm(name) in _VARYING_PROPERTY_KEYS


def is_own_pset(name: str | None) -> bool:
    return name in OWN_PSETS


def describe() -> str:
    """One line for the UI: what each copy keeps."""
    return "Each copy keeps its own: element Tag (door and window numbers), room number and name, " + ", ".join(
        VARYING_PROPERTIES[:3]
    )
