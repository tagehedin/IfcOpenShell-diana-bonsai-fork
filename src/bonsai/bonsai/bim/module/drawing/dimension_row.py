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
"""Where the texts of a dimension chain go when a stretch is too short for its figures. No bpy.

On paper and in the view by the same rule: in the middle if there is room, otherwise beside the stretch where nothing
else is written, the first one of a chain outside it. If that is taken too, one row up. Before 2027-01-01 every text
of a stretch under 5 mm was written after it, on top of the next one.
"""

from __future__ import annotations

DIGIT = 1.3  # mm: a figure of the 1.8 mm text, with its space
AIR = 0.4  # mm between a text and the next, or the ends of its stretch
ROW = 2.6  # mm from one row of texts to the next
BESIDE = 1.2  # mm from a stretch's end to a text beside it: the line runs on 1 mm there


def width(text: str) -> float:
    """Of a text in mm on paper, its longest line."""
    return DIGIT * max((len(line) for line in text.replace("\\n", "\n").split("\n")), default=0)


def places(lengths: list[float], widths: list[float]) -> list[tuple[float, int]]:
    """For every stretch, in mm on paper: the text's middle from the stretch's start, and how many rows up."""
    ends = [0.0]
    for length in lengths:
        ends.append(ends[-1] + length)
    out: list[tuple[float, int] | None] = [None] * len(lengths)
    taken: list[tuple[float, float, int]] = []  # from, to, row

    def put(i: int, middle: float, row: int) -> None:
        out[i] = (middle - ends[i], row)
        taken.append((middle - widths[i] / 2, middle + widths[i] / 2, row))

    def is_free(i: int, middle: float, row: int) -> bool:
        low, high = middle - widths[i] / 2, middle + widths[i] / 2
        if row == 0 and any(low < end < high for end in ends):
            return False  # a witness stroke would go through it
        return not any(r == row and low < b + AIR and high > a - AIR for a, b, r in taken)

    for i, length in enumerate(lengths):
        if widths[i] + AIR <= length:
            put(i, (ends[i] + ends[i + 1]) / 2, 0)
    for i in range(len(lengths)):
        if out[i] is not None:
            continue
        after = ends[i + 1] + BESIDE + widths[i] / 2
        before = ends[i] - BESIDE - widths[i] / 2
        choices = [before, after] if i == 0 and len(lengths) > 1 else [after, before]
        middle = next((m for m in choices if is_free(i, m, 0)), None)
        if middle is not None:
            put(i, middle, 0)
            continue
        middle, row = (ends[i] + ends[i + 1]) / 2, 1
        while not is_free(i, middle, row):
            row += 1
        put(i, middle, row)
    return out
