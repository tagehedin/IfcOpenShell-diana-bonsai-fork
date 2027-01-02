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
    """ ":H" or ":V" after a door's mark, by the project's rule for which side it is read from."""
    from bonsai.bim.module.rooms import door_core

    if not element.is_a("IfcDoor"):
        return ""
    hand = door_core.door_hand(element)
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


WORDS = {
    "hinge": _hinge,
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
