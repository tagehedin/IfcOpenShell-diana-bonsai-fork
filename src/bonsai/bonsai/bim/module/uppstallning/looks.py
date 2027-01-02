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
"""What each kind of type sheet looks like: its table, its text sizes, and what the figures show (fork, 2027-01-02).

An outer door, an inner door, a window, a hatch and a grille are drawn in much the same way but not quite. The look of a
type comes from its BIP code, so nobody has to choose it. Pure data and rules, no bpy and no IFC."""

from __future__ import annotations

import re
from dataclasses import dataclass

# heading, width in mm, property names to look for in any property set (the first that has a value)
SORT = ("Sort/typ", "Sort", "Typbeteckning")
TELL = ("Beskrivning",)
FIRE = ("Brandklass", "FireRating")
SOUND = ("Ljudreduktion", "Ljudklass", "AcousticRating")
COLOUR = ("Kulör", "Kulör dörrblad", "Utvändig kulör")
FITTINGS = ("Beslagningskod", "Beslagskod", "Beslagning")
HEAT = ("U-värde", "ThermalTransmittance")
REMARK = ("Övrigt",)
HANDLE = ("Handtag/uppställningsbeslag", "Handtag")
SHADE = ("Invändig solavskärmning / G-syst", "Solavskärmning")
LIGHT = ("Lt-värde", "VisibleLightTransmittance", "Translucency")
SUN = ("G-värde", "SolarHeatGainTransmittance")
# what a figure shows besides the type's own shape, when its type says so
GAP = ("Drevmån",)  # mm round the frame: "15", or at the sides and over it: "12,5/25"
KICK = ("Sparkplåt",)  # its upper edge over the floor in mm, or yes
LOCK = ("Lås",)
HUNG = ("Hängning",)  # of a hatch: "underkant" or "överkant", when it has its hinges there

_START = (("Littera", 22.4, ()), ("Sort/typ", 70.2, SORT), ("Beskrivning", 68.3, TELL))
_SIZE = (("Bredd", 11.6, ()), ("Höjd", 10.6, ()), ("Väggtjocklek", 23.7, ("Väggtjocklek",)), ("Karmdjup", 18.2, ("Karmdjup",)))  # fmt: skip
_DRIVE = (
    ("U-värde", 14.7, HEAT),
    ("Dörrautomatik", 36.0, ("Dörrautomatik", "HasDrive")),
    ("Dörrstängare", 35.0, ("Dörrstängare", "SelfClosing")),
    ("DA/DS/M", 16.7, ("DA/DS/M",)),
)
INNER_DOORS = (
    *_START,
    ("Antal H/V", 18.8, ()),
    *_SIZE,
    ("Brandklass", 26.7, FIRE),
    ("Ljudreduktion", 25.1, SOUND),
    ("Kulör", 55.0, COLOUR),
    ("Tröskel", 50.0, ("Tröskel",)),
    *_DRIVE,
    ("Övrigt", 177.1, REMARK),
)
OUTER_DOORS = (
    ("Littera", 16.0, ()),
    ("Sort/typ", 63.1, SORT),
    ("Beskrivning", 62.7, TELL),
    ("Antal H/V", 18.8, ()),
    *_SIZE,
    ("Tröskel", 35.0, ("Tröskel",)),
    ("Ljudreduktion", 25.0, SOUND),
    ("Kulör", 59.7, COLOUR),
    ("Beslagningskod", 28.7, FITTINGS),
    *_DRIVE,
    ("Övrigt", 202.5, REMARK),
)
WINDOWS = (
    ("Littera", 20.6, ()),
    ("Sort/typ", 91.4, SORT),
    ("Antal H/V", 25.4, ()),
    ("Höjd", 16.2, ()),
    ("Bredd", 20.3, ()),
    ("Bröstning", 25.4, ()),
    ("Brandklass", 30.7, FIRE),
    ("Lt-värde", 25.4, LIGHT),
    ("G-värde", 22.0, SUN),
    ("Ljudreduktion", 41.1, SOUND),
    ("Utvändig kulör", 50.7, COLOUR),
    ("Handtag/uppställningsbeslag", 139.7, HANDLE),
    ("Invändig solavskärmning / G-syst", 89.5, SHADE),
    ("Övrigt", 59.6, REMARK),
)
ROOF_WINDOWS = (
    ("Littera", 17.4, ()),
    ("Sort/typ", 77.2, SORT),
    ("Antal", 15.1, ()),
    ("Bredd", 16.5, ()),
    ("Höjd", 15.3, ()),
    ("Lt-värde", 21.5, LIGHT),
    ("G-värde", 20.7, SUN),
    ("Ljudreduktion", 35.3, SOUND),
    ("Utvändig kulör", 78.1, COLOUR),
    ("Handtag/uppställningsbeslag", 160.6, HANDLE),
    ("Invändig solavskärmning / G-syst", 78.1, SHADE),
    ("Övrigt", 62.4, REMARK),
)
HATCHES = (
    ("Littera", 34.0, ()),
    ("Sort/typ", 100.0, SORT),
    ("Bröstning", 36.7, ()),
    ("Antal H/V", 30.0, ()),
    ("Bredd", 25.4, ()),
    ("Höjd", 25.4, ()),
    ("Brandklass", 30.0, FIRE),
    ("Kulör", 56.2, COLOUR),
    ("Beslagning", 60.9, FITTINGS),
    ("Övrigt", 98.2, REMARK),
)
GATES = (
    ("Littera", 22.0, ()),
    ("Sort/typ", 62.0, SORT),
    ("Beskrivning", 76.0, TELL),
    ("Antal", 20.0, ()),
    ("Bredd", 20.0, ()),
    ("Höjd", 18.0, ()),
    ("Brandklass", 30.0, FIRE),
    ("Ljudreduktion", 40.0, SOUND),
    ("Kulör", 84.0, COLOUR),
    ("Beslagningskod", 42.0, FITTINGS),
    ("U-värde", 24.0, HEAT),
    ("Dörrautomatik", 52.0, ("Dörrautomatik", "HasDrive")),
    ("Övrigt", 190.0, REMARK),
)
GRILLES = (
    ("Littera", 37.3, ()),
    ("Höjd", 32.8, ()),
    ("Bredd", 31.9, ()),
    ("Kulör", 178.0, COLOUR),
    ("Antal", 25.4, ()),
)
# What an office may want besides: offered in Table Columns, not shown until chosen
MORE = (
    ("Type", 60.0, ()),
    ("Antal", 14.0, ()),
    ("H/V", 16.0, ()),
    ("Bröstning", 20.0, ()),
    ("Ljudklass", 25.0, ("Ljudklass", "AcousticRating")),
    ("Dörrbladstyp", 26.0, ("Dörrbladstyp",)),
    ("Frångänglighet", 28.0, ("Frångänglighet", "FireExit")),
    ("Kortläsare", 22.0, ("Kortläsare",)),
    ("Skyddsklass", 24.0, ("Skyddsklass", "SecurityRating")),
    ("Beslagskod", 24.0, ("Beslagskod",)),
    ("Kulör dörrblad", 30.0, ("Kulör dörrblad",)),
    ("Kulör foder", 26.0, ("Kulör foder", "Kulör karm")),
    ("Utförande", 70.0, ("Utförande",)),
    ("Glas", 50.0, ("Glas", "GlazingType")),
)


@dataclass(frozen=True)
class Look:
    table: str  # which columns: a key of TABLES
    text: float = 2.5  # mm, the height of a capital in the table
    mark: float = 2.5  # the same of the type mark over the figure; 0: it only stands beside the plan
    tell: bool = False  # the description in italics under the figure
    floor: bool = True  # the thick line it stands on
    fills: bool = True  # leaves and glass in their colours
    outside: bool = False  # seen from outside, else from the side it opens towards
    ways: bool = False  # dashed lines show how it opens, with the point at the handle
    wall: bool = False  # the plan shows the wall around it


TABLES = {
    "DOORS": INNER_DOORS,
    "OUTER_DOORS": OUTER_DOORS,
    "WINDOWS": WINDOWS,
    "ROOF_WINDOWS": ROOF_WINDOWS,
    "HATCHES": HATCHES,
    "GATES": GATES,
    "GRILLES": GRILLES,
}
TABLE_NAMES = {
    "DOORS": "Inner Doors",
    "OUTER_DOORS": "Outer Doors",
    "WINDOWS": "Windows",
    "ROOF_WINDOWS": "Roof Windows",
    "HATCHES": "Hatches",
    "GATES": "Gates",
    "GRILLES": "Grilles",
}
LOOKS = {
    "DOORS": Look("DOORS", tell=True),
    "OUTER_DOORS": Look("OUTER_DOORS", mark=0.0, floor=False),
    "WINDOWS": Look("WINDOWS", 3.5, 3.5, fills=False, outside=True, ways=True, wall=True),
    "ROOF_WINDOWS": Look("ROOF_WINDOWS", 3.5, 3.5, floor=False, fills=False, outside=True, ways=True),
    "HATCHES": Look("HATCHES", 3.5, 3.5, fills=False, ways=True, wall=True),
    "GATES": Look("GATES", 3.5, 3.5, wall=True),
    "GRILLES": Look("GRILLES", 3.5, 3.5, outside=True),
}
_BY_CODE = {
    "ROOF_WINDOWS": {"TF"},
    "HATCHES": {"LU", "LUB", "LUI", "LUR", "LURT", "LUT", "YLU", "YLUI", "IL", "TL"},
    "GATES": {"PO", "POM", "YPO", "YPOM", "YP", "GR", "YGR"},
    "GRILLES": {"GF", "VG", "J", "YJ", "JR", "YJR"},
}
ROOF = {"TF", "TL", "LUR", "LURT", "LUT"}  # in a roof: they stand over no floor
BALCONY_DOORS = {"FD"}  # a door, but on the windows' sheets and drawn as they are


def table_of(kind: str, group: str) -> str:
    """kind: DOORS or WINDOWS, as the sheets are made; group: the BIP code."""
    for table, codes in _BY_CODE.items():
        if group in codes:
            return table
    return "OUTER_DOORS" if kind == "DOORS" and group.startswith("Y") else kind


def look_of(kind: str, group: str) -> Look:
    return LOOKS[table_of(kind, group)]


def family(mark: str) -> tuple[str, bool]:
    """(what the variants of a type have in common, whether that alone may stand over their figure): F1a, F1b -> F1, and
    DS10-1-1, DS10-1-2 -> DS10-1, where both marks are written out."""
    if found := re.fullmatch(r"(.*\d)[a-zåäö]{1,2}", mark):
        return found.group(1), True
    if found := re.fullmatch(r"([^\W\d_]+\d+-\d+)-\d+", mark):
        return found.group(1), False
    return mark, False


def tag_lines(mark: str, codes: list[str], fire: str) -> list[str]:
    """What stands beside the plan, as the door tags on the drawings: a short fire class goes on the line before it."""
    lines = [mark] if mark else []
    if codes:
        lines.append(" ".join([*codes, fire] if fire else codes))
    elif fire:
        if lines and len(fire) <= 6:
            lines[-1] += f" {fire}"
        else:
            lines.append(fire)
    return lines
