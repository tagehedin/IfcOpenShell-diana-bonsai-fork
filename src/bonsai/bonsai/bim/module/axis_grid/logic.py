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
"""Places and names of grid axes. Points are (x, y) in metres in the grid's own frame. No Blender in here."""

import math
import re

BEYOND = 2.0  # metres an axis goes on past the outermost one it crosses
SAME = 1e-4


class GridError(Exception):
    pass


def letters(index: int) -> str:
    tag = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        tag = chr(ord("A") + rest) + tag
    return tag


def number_of(tag: str) -> int:
    """Of letters: A is 0, AA is 26."""
    number = 0
    for letter in tag:
        number = number * 26 + ord(letter) - ord("A") + 1
    return number - 1


def names(first: str, count: int) -> list[str]:
    """The first and those after it: 01, 02 …; A, B …; B1, B2 …. Or the first ones, with commas: B1, E1, B2."""
    out = [name.strip() for name in first.split(",") if name.strip()][:count]
    if not out:
        raise GridError("The first axis needs a name")
    if len(set(out)) < len(out):
        raise GridError("Two axes would have the same name")
    while len(out) < count:
        out.append(next_name(out[-1], set(out), False))
    return out


def layout(along: list[float], across: list[float], first: tuple[str, str] = ("01", "A")) -> tuple[list, list]:
    """(numbered, lettered) axes, each [(name, start, end)]. along: where the numbered ones stand, across: the lettered.
    first: what the first of each is called."""
    numbered, lettered = names(first[0], len(along)), names(first[1], len(across))
    if same := set(numbered) & set(lettered):
        raise GridError(f"Two axes would be called {min(same)}. Give the first ones other names")
    return (
        [(n, (x, across[0] - BEYOND), (x, across[-1] + BEYOND)) for n, x in zip(numbered, along)],
        [(n, (along[0] - BEYOND, y), (along[-1] + BEYOND, y)) for n, y in zip(lettered, across)],
    )


def direction(line) -> tuple[float, float]:
    (x0, y0), (x1, y1) = line
    length = math.hypot(x1 - x0, y1 - y0)
    if length < SAME:
        raise GridError("The axis has no length")
    return (x1 - x0) / length, (y1 - y0) / length


def places(lines: list, at: int) -> tuple[dict[int, float], tuple[float, float]]:
    """({index: metres}, across) of the axes that are parallel to this one, seen across them. They count in the order
    they are named in: the first one of the list has the lowest place."""
    dx, dy = direction(lines[at])
    found = {}
    for i, line in enumerate(lines):
        ex, ey = direction(line)
        if abs(dx * ey - dy * ex) < 1e-3:
            found[i] = line[0][0] * -dy + line[0][1] * dx
    keys = list(found)
    if found[keys[0]] > found[keys[-1]]:
        return {i: -p for i, p in found.items()}, (dy, -dx)
    return found, (-dy, dx)


def neighbour(found: dict[int, float], at: int, way: int = 1) -> int | None:
    others = [i for i, p in found.items() if (p - found[at]) * way > SAME]
    return min(others, key=lambda i: abs(found[i] - found[at]), default=None)


def move(line, across: tuple[float, float], by: float) -> tuple:
    return tuple((x + across[0] * by, y + across[1] * by) for x, y in line)


def stretch(line, across: tuple[float, float], before: tuple[float, float], after: tuple[float, float]) -> tuple:
    """A crossing axis goes on as far past the outermost ones as it did. before, after: (lowest, highest) place."""
    dx, dy = direction(line)
    along = dx * across[0] + dy * across[1]
    if abs(along) < 0.999:  # it crosses them askew, or not at all
        return line
    start, end = line
    low, high = after[0] - before[0], after[1] - before[1]
    if along < 0:
        low, high = high, low
    return (
        (start[0] + across[0] * low, start[1] + across[1] * low),
        (end[0] + across[0] * high, end[1] + across[1] * high),
    )


def next_name(tag: str, taken: set[str], between: bool) -> str:
    """After B comes C, after 02 comes 03. Between 02 and 03: 02A; between B and C: B1."""
    if match := re.fullmatch(r"(.*?)(\d+)", tag):
        front, digits = match.groups()
        if between:
            options = (f"{tag}{letters(i)}" for i in range(700))
        else:
            options = (f"{front}{str(int(digits) + i).zfill(len(digits))}" for i in range(1, 700))
    elif re.fullmatch(r"[A-Z]+", tag) and not between:
        options = (letters(number_of(tag) + i) for i in range(1, 700))
    else:
        options = (f"{tag}{i}" for i in range(1, 700))
    return next(o for o in options if o not in taken)


def past(line, others: list) -> tuple[tuple[int, float] | None, tuple[int, float] | None]:
    """How far the line goes on past the outermost of the lines it crosses: (which, metres) at its start and end.
    One that reaches none of them: from where it would cross the nearest."""
    dx, dy = direction(line)
    found = []
    for i, other in enumerate(others):
        ex, ey = direction(other)
        if abs(d := dx * ey - dy * ex) > 0.02:
            (x0, y0), (x1, y1) = line[0], other[0]
            found.append((((x1 - x0) * ey - (y1 - y0) * ex) / d, i))
    if not found:
        return None, None
    length = math.dist(*line)
    if reached := [f for f in found if -0.001 <= f[0] <= length + 0.001]:
        found = reached
    (low, first), (high, last) = min(found), max(found)
    return (first, low), (last, length - high)


def longer(line, at_end: bool, by: float) -> tuple:
    dx, dy = direction(line)
    start, end = line
    if at_end:
        return start, (end[0] + dx * by, end[1] + dy * by)
    return (start[0] - dx * by, start[1] - dy * by), end


def crossing(a, b) -> tuple[float, float] | None:
    """Where two axes cross, None when they do not reach each other."""
    (x0, y0), (x1, y1) = a
    (x2, y2), (x3, y3) = b
    d = (x1 - x0) * (y3 - y2) - (y1 - y0) * (x3 - x2)
    if abs(d) < 1e-9:
        return None
    t = ((x2 - x0) * (y3 - y2) - (y2 - y0) * (x3 - x2)) / d
    u = ((x2 - x0) * (y1 - y0) - (y2 - y0) * (x1 - x0)) / d
    if not (-1e-6 <= t <= 1 + 1e-6 and -1e-6 <= u <= 1 + 1e-6):
        return None
    return x0 + t * (x1 - x0), y0 + t * (y1 - y0)
