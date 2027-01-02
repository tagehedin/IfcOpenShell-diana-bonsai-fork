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

import json

DIGIT = 1.3  # mm: a figure of the 1.8 mm text, with its space, in the old narrow font
SPACE = 0.2  # mm round a text, in the font of today
AIR = 0.4  # mm between a text and the next, or the ends of its stretch
FULL = 0.1  # mm that a text may be longer than its stretch in the font of today: 300 in 1:50. The ticks are lower
ROW = 2.6  # mm from one row of texts to the next
BESIDE = 1.2  # mm from a stretch's end to a text beside it: the line runs on 1 mm there


# figures of 2.5 mm: a text that has no room stands beside the line, underlined, with a bent line to its stretch
DIGIT_LARGE = 1.75
DROP = 4.9  # mm from the dimension line to the line under such a text
STEP = 3.9  # mm between two of them
SLANT = 0.62  # how far the bent line goes to the side for each mm it goes out


def width(text: str, large: bool = False) -> float:
    """Of a text in mm on paper, its longest line."""
    from bonsai.bim.module.drawing import drawing_font

    if not drawing_font.is_old():
        return drawing_font.text_width(text, 2.5 if large else 1.8) + SPACE
    return (DIGIT_LARGE if large else DIGIT) * max(
        (len(line) for line in text.replace("\\n", "\n").split("\n")), default=0
    )


def _fits(width_: float, length: float) -> bool:
    from bonsai.bim.module.drawing import drawing_font

    return width_ + AIR <= length if drawing_font.is_old() else width_ - SPACE - FULL <= length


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
        if _fits(widths[i], length):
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


def moved(name: list, length: float, width_: float) -> tuple[float, float, list | None] | None:
    """A figure that has got another place, so that it stands on nothing (readable/): [mm from the middle of its
    stretch], or [mm across the line, mm to where the text begins]. None when that is no place any more."""
    middle = length / 2
    if len(name) == 1:
        slack = (length - width_) / 2
        return (middle + max(-slack, min(slack, name[0])), 0.0, None) if _fits(width_, length) and slack >= 0 else None
    across, side = name
    near, far = middle + side, middle + side + (width_ if side > 0 else -width_)
    return (near + far) / 2, across, [(middle, 0.0), (near, across), (far, across)]


def spots(
    lengths: list[float], widths: list[float], large: bool = False, names: list | None = None
) -> list[tuple[float, float, list | None]]:
    """For every stretch where its text goes. names: of those that have another place than the usual, see moved()."""
    out = _usual(lengths, widths, large)
    if names and len(names) == len(out):
        for i, name in enumerate(names):
            if name and (place := moved(name, lengths[i], widths[i])):
                out[i] = place
    return out


def _usual(lengths: list[float], widths: list[float], large: bool) -> list[tuple[float, float, list | None]]:
    """For every stretch, in mm on paper: the text's middle from the stretch's start, how far across the line, and the
    bent line that leads to it (points from the stretch's start), if it has one."""
    if not large:
        return [(along, row * ROW, None) for along, row in places(lengths, widths)]
    ends = [0.0]
    for length in lengths:
        ends.append(ends[-1] + length)
    out, taken = [], []  # taken: from, to, level
    for i, length in enumerate(lengths):
        if _fits(widths[i], length):
            middle = (ends[i] + ends[i + 1]) / 2
            taken.append((middle - widths[i] / 2, middle + widths[i] / 2, 0))
    for i, length in enumerate(lengths):
        if _fits(widths[i], length):
            out.append((length / 2, 0.0, None))
            continue
        middle, level = length / 2, 0
        while True:
            level += 1
            away = DROP + (level - 1) * STEP
            side = away * SLANT
            # first under the line and back towards the start, then the other way, then over the line
            for across, way in ((-away, -1), (-away, 1), (away, -1), (away, 1)):
                near, far = middle + way * side, middle + way * (side + widths[i])
                low, high = sorted((near + ends[i], far + ends[i]))
                row = level if across > 0 else -level
                if not any(r == row and low < b + AIR and high > a - AIR for a, b, r in taken):
                    taken.append((low, high, row))
                    out.append(((near + far) / 2, across, [(middle, 0.0), (near, across), (far, across)]))
                    break
            else:
                continue
            break
    return out


NAMES = "Figures"  # in BBIM_Dimension: the places of its figures, null where it is the usual one


def names_in(pset: dict) -> list | None:
    try:
        names = json.loads(pset.get(NAMES) or "null")
        return names if isinstance(names, list) and all(n is None or len(n) in (1, 2) for n in names) else None
    except (ValueError, TypeError):
        return None
