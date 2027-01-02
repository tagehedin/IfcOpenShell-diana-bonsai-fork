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

# This file was generated with the assistance of an AI coding tool.
"""How strong a material is where two parts of a building meet in a drawing (fork, 2027-01-02).

Each material has a number from 0 to 999, as the building materials in Archicad have. Where a wall runs into another
wall, a floor or a column, the stronger material goes on and the weaker stops; the same material on both sides grows
together without a line (cad2/cut_joints.py). A material that nobody has given a number gets the usual one for what its
name says it is made of.

The number is kept on the material, next to its colour (set AS_Styrka). IFC has a place for the same thing on every layer
(IfcMaterialLayer.Priority, 0-100), so it is written there too, and read from there in a file from another program."""

from __future__ import annotations

import re

import ifcopenshell.util.element

from bonsai.bim.module.surface_pattern import core as stored

PSET, PROP = "AS_Styrka", "Styrka"
MOST = 999
POSTS = 950  # a column or a beam is never hidden by the wall it stands in
UNKNOWN = 400
# The first line with a word that is in the name decides, so what could be mistaken comes first: studs of steel are
# studs, and light concrete is not concrete.
USUAL = (
    (700, ("regel", "stud", "reglar")),
    (500, ("isoler", "mineralull", "stenull", "glasull", "insul", "wool", "cellplast", "eps", "xps")),
    (800, ("lättbetong", "lättklinker", "leca", "tegel", "murblock", "brick", "masonry", "aerated")),
    (900, ("betong", "concrete")),
    (200, ("puts", "plaster", "render", "spackel", "bruk", "mortar")),
    (300, ("gips", "gypsum", "våtrumsskiva")),
    (
        400,
        ("plywood", "osb", "vindskydd", "spånskiva", "board", "träfiber", "masonit", "cembrit", "fibercement", "skiva"),
    ),
    (
        100,
        ("kakel", "klinker", "tile", "parkett", "parquet", "matta", "carpet", "linoleum", "laminat", "färg", "paint"),
    ),
    (50, ("luft", "air", "spalt", "cavity", "folie", "membran", "plastfilm", "duk")),
    (750, ("kl-trä", "clt", "massivträ", "limträ", "glulam")),
    (600, ("trä", "wood", "timber", "virke", "panel")),
    (950, ("stål", "steel", "s235", "s275", "s355", "s420", "s460")),
)


def usual(name: str | None) -> int:
    name = (name or "").casefold()
    return next((number for number, words in USUAL if any(_says(name, w) for w in words)), UNKNOWN)


def _says(name: str, word: str) -> bool:
    """A short word must stand at the beginning of a word: "air" is not in "stair"."""
    return word in name if len(word) > 3 else re.search(rf"\b{word}", name) is not None


def said(material) -> int | None:
    """What somebody has decided for this material, here or in the program that the file came from."""
    value = ifcopenshell.util.element.get_pset(material, PSET, PROP)
    if value is not None:
        return max(0, min(MOST, round(float(value))))
    for layer in material.file.get_inverse(material):
        if layer.is_a("IfcMaterialLayer") and (priority := getattr(layer, "Priority", None)) is not None:
            return max(0, min(MOST, round(priority * 10)))
    return None


def of(material) -> int:
    number = said(material)
    return usual(material.Name) if number is None else number


def write(file, material, number: int | None) -> None:
    """None: the usual number again."""
    stored._edit(file, material, PSET, None if number is None else {PROP: int(number)})
    for layer in file.get_inverse(material):
        if layer.is_a("IfcMaterialLayer") and hasattr(layer, "Priority"):
            layer.Priority = None if number is None else round(number / 10)
