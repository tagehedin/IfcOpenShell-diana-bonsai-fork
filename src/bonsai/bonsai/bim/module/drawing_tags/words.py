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

"""Words a tag can use besides what stands in the IFC as it is: {{fork.hinge}}, {{fork.area}} and the apartment's.

They are filled in by tool.Drawing.replace_text_literal_variables, so the view, the paper and the DXF say the same."""

from __future__ import annotations

import re

import ifcopenshell.util.element

WORD = re.compile(r"\{\{fork\.(\w+)\}\}")


def _hinge(element) -> str:
    """ ":H" or ":V" after the mark of a door, or of a window where one light opens, by the project's rule for which side
    it is read from."""
    from bonsai.bim.module.model import window_leaves
    from bonsai.bim.module.rooms import door_core

    if element.is_a("IfcWindow"):
        hand = window_leaves.hand(element)
    elif element.is_a("IfcDoor"):
        hand = door_core.door_hand(element)
    else:
        return ""
    return f":{hand}" if hand else ""


def square_metres(value, decimals: int = 1) -> str:
    return f"{float(value):.{decimals}f} m²".replace(".", ",") if value else ""


def _area(space) -> str:
    from . import autotag

    name = autotag.room_area_quantity(space)
    return square_metres(ifcopenshell.util.element.get_pset(space, "Qto_SpaceBaseQuantities", name)) if name else ""


def _zone(space, name: str):
    from bonsai.bim.module.apartment import core

    zone = core.apartment_of(space)
    return ifcopenshell.util.element.get_pset(zone, core.PSET, name) if zone is not None else None


def _apartment(space) -> str:
    return _zone(space, "Lägenhetsnummer") or ""


def has_drive(door) -> bool:
    """A door that opens by a motor (dörrautomatik), as Pset_DoorCommon says it."""
    return door.is_a("IfcDoor") and ifcopenshell.util.element.get_pset(door, "Pset_DoorCommon", "HasDrive") is True


def _linked(name: str):
    """Of a tag that is about something in a linked model."""

    def word(about) -> str:
        from . import linked

        return getattr(linked, name)(about)

    return word


WORDS = {
    "linked_mark": _linked("mark_in"),
    "linked_own": _linked("own_in"),
    "linked_fire": _linked("fire_in"),
    "hinge": _hinge,
    "drive": lambda door: "DA " if has_drive(door) else "",  # in front of the fire class
    "area": _area,
    "apartment": _apartment,
    "apartment_type": lambda space: (_zone(space, "Typ") or "").upper(),
    "apartment_area": lambda space: square_metres(_zone(space, "BOA")),
}


def fill(text: str, element) -> str:
    def word(found) -> str:
        try:
            return WORDS[found[1]](element)
        except (KeyError, AttributeError, TypeError, ValueError):
            return ""

    return WORD.sub(word, text)
