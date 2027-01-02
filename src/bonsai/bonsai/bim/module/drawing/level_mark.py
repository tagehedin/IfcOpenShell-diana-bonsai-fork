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
"""The mark of a level in sections and elevations, for projects with the standard look (fork, Martin 2027-01-02): a
black triangle on a short dash-dotted line, the height over it in 2.5 mm and the storey's name beside it in 3.5 mm.

Millimetres on paper, y down. The mark stands at the outer end of the level's line. Of a line that is longer than the
mark the rest is drawn as well: somebody wanted it across the building."""

from __future__ import annotations

from dataclasses import dataclass

LINE = 16.7  # from where the mark's own line begins to where it ends
TIP = 10.4  # from there to the tip of the triangle
WIDE, HIGH = 5.0, 2.5  # of the triangle
NAME = 22.8  # from the beginning to the storey's name
DASH, GAP, DOT = 7.1, 1.0, 0.5
OVER = 1.0  # from the line up to the name, and from the triangle up to the height


@dataclass
class Mark:
    dashes: list[tuple]  # [((x0, y0), (x1, y1))]
    triangle: list[tuple]
    height_at: tuple[float, float]  # the middle of its lower edge
    name_at: tuple[float, float]  # its lower corner nearest the triangle
    to_left: bool  # the name stands to the left of it


def is_used() -> bool:
    import bonsai.tool as tool
    from bonsai.bim.module.cad2 import drawing_standard

    return tool.Ifc.get() is not None and drawing_standard.is_on(tool.Ifc.get())


def width(name: str) -> float:
    """How long a level's line has to be for the whole mark to stand on it."""
    from bonsai.bim.module.drawing import drawing_font

    lines = name.replace("\\n", "\n").split("\n")
    return NAME + max(drawing_font.text_width(t, 3.5) for t in lines) + 0.5 if name else LINE


def _dashes(length: float) -> list[tuple[float, float]]:
    out, at = [], 0.0
    while at < length - 1e-6:
        out.append((at, min(at + DASH, length)))
        at += DASH + GAP
        if at < length:
            out.append((at, min(at + DOT, length)))
        at += DOT + GAP
    return out


def layout(points: list, name: str, border: float) -> Mark | None:
    """points: of the level's line, its outer end first. border: how wide the drawing is; a line that ends there and is
    too short has its mark further in, so that the name isn't cut off. None when the line isn't level: then it is drawn
    as before."""
    (x0, y0), (x1, y1) = (tuple(points[i][:2]) for i in (0, -1))
    if abs(y1 - y0) > 0.01 or abs(x1 - x0) < 0.01:
        return None
    way = 1.0 if x0 > x1 else -1.0  # outwards
    length, whole = abs(x1 - x0), width(name)
    beyond = border - x0 if way > 0 else x0  # from the outer end to the border
    start = min(max(0.0, length - whole), length + beyond - whole)  # from the inner end to where the mark begins
    at = lambda u: x1 + way * u
    first = min(start, 0.0)
    dashes = [((at(first + a), y0), (at(first + b), y0)) for a, b in _dashes(start + LINE - first)]
    tip = at(start + TIP)
    triangle = [(tip - WIDE / 2, y0 - HIGH), (tip + WIDE / 2, y0 - HIGH), (tip, y0)]
    return Mark(dashes, triangle, (tip, y0 - HIGH - OVER), (at(start + NAME), y0 - OVER), way < 0)
