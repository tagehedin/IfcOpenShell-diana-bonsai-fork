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
"""Office pens: how each ACI colour prints (colour, screening, line weight), built in.

Martin 2026-12-09: no CTB files - "these files never change"; hardcode the office values, so nothing
depends on a .ctb. The values are A-Sidan's "A-sidan Helskala A1.ctb" (read with ezdxf 2026-12-09).
Its sibling "A-sidan Halvskala.ctb" is the same table at about half the weights, for plotting A1
sheets on A3 from AutoCAD (which does not scale line weights); a PDF scales its lines with the paper,
so one table is enough.

The layer decides the ACI colour (and DXF layer name, linetype); the pen of that colour decides
the printed colour and weight. A pen without its own weight uses the layer's weight, a pen without
its own colour prints in the ACI colour itself (both as in AutoCAD). The viewport shows ACI colours
(like model space) with the pen weights.
"""

from __future__ import annotations

# ACI: (printed colour or None = the ACI colour itself, screening %, weight mm or None = layer weight)
OFFICE_PENS: dict[int, tuple[str | None, int, float | None]] = {
    1: ("#000000", 100, 0.25),
    2: ("#000000", 100, 0.53),
    3: ("#000000", 100, 0.35),
    4: ("#000000", 100, 0.13),
    5: ("#000000", 100, 0.53),
    6: ("#000000", 100, 0.80),
    7: ("#000000", 100, 0.53),
    8: ("#808080", 100, 0.13),
    9: ("#dcdcdc", 80, 0.13),
    10: (None, 100, 0.30),
    13: ("#000000", 100, 0.25),
    14: ("#000000", 100, 0.13),
    15: ("#000000", 100, 0.13),
    24: ("#000000", 100, 0.30),
    30: ("#000000", 100, 0.25),
    34: ("#000000", 100, 0.30),
    40: ("#000000", 100, 0.80),
    41: ("#000000", 100, 0.25),
    48: ("#000000", 100, 0.30),
    52: ("#000000", 100, 0.30),
    61: ("#000000", 100, 0.30),
    90: ("#000000", 100, 0.30),
    96: ("#000000", 100, 0.30),
    109: ("#000000", 100, 0.30),
    141: ("#000000", 100, 0.18),
    168: ("#000000", 100, 0.30),
    192: ("#000000", 100, 0.40),
    227: ("#000000", 100, 0.30),
    252: (None, 100, 0.20),
}


# Annotations: the pen as heavy as the drawing's stylesheet draws them. Text in 3, as in Martin's Revit DXF.
ANNOTATION_ACI = {"TEXT": 3, "DIMENSION": 141, "GRID": 4, "VOID": 4, "FLOORPATTERN": 8}
ANNOTATION_LINE_ACI = 1


def black_pen(width: float) -> int:
    """The ACI whose office pen prints black closest to this width: with a CTB the colour decides, not the weight."""
    return min((4, 141, 1, 3, 7, 6), key=lambda aci: abs(OFFICE_PENS[aci][2] - width))  # the ones the office uses


def _screened(hex_color: str, screen: int) -> str:
    """Screening like AutoCAD: 100 = full colour, lower = mixed towards white paper."""
    if screen >= 100:
        return hex_color
    f = max(0, screen) / 100
    rgb = [int(hex_color[i : i + 2], 16) for i in (1, 3, 5)]
    return "#{:02x}{:02x}{:02x}".format(*(round(255 - (255 - c) * f) for c in rgb))


def aci_hex(aci: int) -> str:
    """The ACI colour itself, as printed on white paper (7 prints black)."""
    if aci in (0, 7, 256) or not 1 <= aci <= 255:
        return "#000000"
    from ezdxf.colors import aci2rgb

    return "#{:02x}{:02x}{:02x}".format(*aci2rgb(aci))


def resolve(aci: int, layer_weight: float) -> tuple[str, float]:
    """(printed colour, line weight mm) for a layer with this ACI colour and weight."""
    if aci in (0, 256):
        aci = 7  # ByBlock/ByLayer without a colour of its own behave as 7, like the DXF
    color, screen, weight = OFFICE_PENS.get(aci, (None, 100, None))
    return _screened(color or aci_hex(aci), screen), (weight if weight else layer_weight)


def describe(aci: int, layer_weight: float) -> str:
    color, weight = resolve(aci, layer_weight)
    names = {"#000000": "black", "#808080": "grey", "#e3e3e3": "light grey"}
    return f"{names.get(color, color)} {weight:.2f} mm"
