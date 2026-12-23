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

# This file was generated with the assistance of an AI coding tool.

"""Is a door/window littera a real BIP code? (diana-bonsai-fork, batch 6, 2026-12-17)

Martin 2026-12-16/17: the littera check stays strict. A Troax mesh door is DS9-1 (BIP DSxx Dörr, stål, NSC.221);
BIP has no 'DSN', so an invented prefix like DSN9-X is reported, with the valid code to use instead. The mesh
marking belongs in the type name after the littera, not in the littera. Nothing is ever renamed automatically.

Littera = <BIP prefix><module width or running number>[letter][-<variant>[-<sub-variant>]], e.g. DS9-1, YGPA10-1,
D9-1-2, F7, FO05. The prefixes below are the BIP 3.0 codes (bipkoder.se, copy in BIM/Library/build/
bip_typbeteckningar.json, Bygg) that a door, window, glazed partition, hatch, gate or port type can carry.
Pure Python, no bpy and no ifcopenshell: health/checks.py calls it and headless tests can too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

# BIP 3.0 code prefix -> Swedish name (the 'underkategori' in BIP). Bygg: Öppningskomplettering, Dörrar/dörrpartier/
# portar/väggluckor, and the machine-driven ports and lift fronts from Transportsystem.
BIP_OPENING_CODES: dict[str, str] = {
    "D": "Dörr",
    "DA": "Dörr, aluminium",
    "DS": "Dörr, stål",
    "DT": "Dörr, trä",
    "YD": "Dörr, utvändig",
    "YDA": "Dörr, aluminium, utvändig",
    "YDS": "Dörr, stål, utvändig",
    "YDT": "Dörr, trä, utvändig",
    "F": "Fönster",
    "FD": "Fönsterdörr",
    "FF": "Fönster, fast, ej öppningsbart",
    "FL": "Fönster, funktion röklucka",
    "FO": "Fönster, öppningsbart",
    "TF": "Takfönster",
    "GP": "Glasparti",
    "GPA": "Glasparti, aluminium",
    "GPS": "Glasparti, stål",
    "GPT": "Glasparti, trä",
    "YGP": "Glasparti, utvändigt",
    "YGPA": "Glasparti, aluminium, utvändig",
    "YGPS": "Glasparti, stål, utvändig",
    "YGPT": "Glasparti, trä, utvändig",
    "GF": "Fasadgaller",
    "GR": "Grind, invändig",
    "YGR": "Grind, utvändig",
    "LU": "Lucka",
    "LUB": "Lucka, bjälklag",
    "LUI": "Inspektionslucka",
    "LUR": "Röklucka",
    "LURT": "Rök- och taklucka",
    "LUT": "Taklucka",
    "YLU": "Lucka, utvändig",
    "YLUI": "Inspektionslucka, utvändig",
    "PO": "Port, invändig",
    "YPO": "Port, ytter",
    "POM": "Port, maskindriven",
    "YPOM": "Port, maskindriven, ytter",
    "J": "Jalusi, invändig",
    "YJ": "Jalusi, utvändig",
    "JR": "Jalusi för speciell användning, invändig",
    "YJR": "Jalusi för speciell användning, utvändig",
    "HF": "Hissfront",
    "HFV": "Hissfrontsvägg",
}

# Invented prefixes we know the answer for: prefix -> (valid BIP prefix, what the architect meant).
# Martin 2026-12-16: Troax mesh door = DS (Dörr, stål); 'nätdörr' goes in the type name.
KNOWN_MISTAKES: dict[str, tuple[str, str]] = {
    "DSN": ("DS", "Troax/mesh door"),
    "DN": ("DS", "Troax/mesh door"),
    "YDSN": ("YDS", "Troax/mesh door, exterior"),
}

# words in a type name that mean a mesh door (Troax and similar): always DS
MESH_WORDS = ("troax", "nätdörr", "nätvägg", "nät-dörr", "mesh")

# a word that tries to be a littera: letters, a number of at most 3 digits (module width or running number),
# then variants (DSN9-X, ÖK10-1, D9-1-2). Longer numbers are ids other programs write into the Tag, not litteras.
_SHAPE = re.compile(r"^([A-ZÅÄÖ]{1,6})(\d{1,3})([A-Za-z]?)((?:-[^-\s]+)*)$")


@dataclass
class Verdict:
    ok: bool
    littera: str  # what was checked
    prefix: str = ""  # its letter part ('' when it does not look like a littera at all)
    suggestion: str = ""  # the valid littera to use instead, e.g. 'DS9-1'
    meaning: str = ""  # BIP name of the suggested prefix, e.g. 'Dörr, stål'
    reason: str = ""  # one sentence: why it is not valid and what to use


def first_word(name: Optional[str]) -> str:
    """The word a littera is read from: first word of a type name (Revit 'Family:Type' -> the Type part)."""
    if not name:
        return ""
    text = str(name).split(":", 1)[-1].strip()
    return text.split(" ", 1)[0] if text else ""


def looks_like_littera(word: str) -> bool:
    """Letters + a number (+ anything): an attempt at a littera, valid or not (DSN9-X yes, 'Innerdörr' no)."""
    return bool(word) and bool(_SHAPE.match(word))


def _fix_variants(rest: str) -> str:
    """'-X' -> '-1', '-2-X' -> '-2-1', '-2' stays: a variant is a number (Martin's -1, -2, -3)."""
    if not rest:
        return ""
    parts = rest.split("-")[1:]
    return "".join("-" + (p if p.isdigit() else "1") for p in parts)


def _closest_prefix(prefix: str, ifc_class: str, type_name: str) -> tuple[str, str]:
    """(valid prefix, what it is) for an invalid one: known mistakes, mesh words, longest valid start, class."""
    lowered = (type_name or "").lower()
    if prefix in KNOWN_MISTAKES:
        return KNOWN_MISTAKES[prefix]
    if any(word in lowered for word in MESH_WORDS) and "Door" in ifc_class:
        return ("YDS" if prefix.startswith("Y") else "DS"), "Troax/mesh door"
    for length in range(len(prefix) - 1, 0, -1):  # DTX -> DT, YGPAL -> YGPA
        if prefix[:length] in BIP_OPENING_CODES:
            return prefix[:length], ""
    if "Window" in ifc_class:
        return "F", ""
    return "D", ""


def check(littera: Optional[str], ifc_class: str = "IfcDoorType", type_name: str = "") -> Verdict:
    """Is this littera a valid BIP code for a door/window type? Never changes anything, only says what to use."""
    word = (littera or "").strip()
    match = _SHAPE.match(word)
    if not match:
        prefix, number, letter, rest = "", "", "", ""
    else:
        prefix, number, letter, rest = match.groups()
    variants = _fix_variants(rest)
    if match and prefix in BIP_OPENING_CODES and variants == rest:
        return Verdict(True, word, prefix)
    if match and prefix in BIP_OPENING_CODES:  # right code, but a variant is not a number (D9-X)
        suggestion = f"{prefix}{number}{letter}{variants}"
        meaning = BIP_OPENING_CODES[prefix]
        return Verdict(
            False,
            word,
            prefix,
            suggestion,
            meaning,
            f"the variant in '{word}' must be a number: use {suggestion} ({meaning}).",
        )
    good, what = _closest_prefix(prefix, ifc_class, type_name)
    meaning = BIP_OPENING_CODES[good]
    width = number or ("<no>" if "Window" in ifc_class else "<module width>")
    suggestion = f"{good}{width}{letter}{variants or ('-1' if 'Door' in ifc_class else '')}"
    if not match:
        reason = f"'{word}' is not a type mark (BIP code + module width): use e.g. {suggestion} ({meaning})."
    else:
        # the action first: a panel line is cut off at the right edge
        lead = f"{what}: use" if what else "use"
        reason = f"{lead} {suggestion} ({meaning}); '{prefix}' is not in BIP."
        if what.startswith("Troax"):
            reason += " Write 'mesh' in the type name."
    return Verdict(False, word, prefix, suggestion, meaning, reason)
