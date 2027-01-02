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
"""Apartment numbers without gaps: when two flats have become one, those after it move up. Their order, their rooms'
numbers and their doors' marks go along. No Blender in here."""

from __future__ import annotations

import re

NUMBER = re.compile(r"^(\d+)(\d\d)$")


def split(number: str) -> tuple[str, int] | None:
    """1304: storey 13, number 4."""
    found = NUMBER.match(number or "")
    return (found.group(1), int(found.group(2))) if found else None


def without_gaps(numbers: dict, first: int | None = None) -> dict:
    """What is numbered -> its new number. numbers: what -> number such as 1304. Each storey's numbers keep their order and
    go on without gaps from `first`, or from the lowest there is. Two with the same number become two numbers."""
    groups: dict[str, list] = {}
    for thing, number in numbers.items():
        if said := split(number):
            groups.setdefault(said[0], []).append((said[1], thing))
    out = {}
    for storey, rows in groups.items():
        rows.sort(key=lambda r: r[0])  # stable: twins stay as they were given
        start = rows[0][0] if first is None else first
        if start + len(rows) - 1 > 99:
            continue
        for i, (_old, thing) in enumerate(rows):
            out[thing] = f"{storey}{start + i:02d}"
    return out


def follow(text: str, new: dict[str, str]) -> str:
    """1305-2, 1305F or 1305 when 1305 has become 1304. 13051 is another number."""
    found = re.match(r"\d+", text or "")
    return new[found.group()] + text[found.end() :] if found and found.group() in new else text
