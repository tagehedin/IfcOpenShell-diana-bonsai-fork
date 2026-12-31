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
"""Fire classes as they are written (EN 13501-2), the same in every country that uses them: "EI 60", "EI2 30-S200", "REI 60-M", "EI2 15/EW 30".
One reader for the fire check and the drawings (cad2/fire_lines.py). No Blender and no IFC here.

The trouble is the small 1 or 2 of EI₁ and EI₂, which often loses its place: "EI230" is EI₂ 30, but "EI240" is 240 minutes. A number that is one of
the standard's periods is taken as it stands. Only when it is none, and only after EI, a leading 1 or 2 is taken off."""

from __future__ import annotations

import re
from typing import NamedTuple

PERIODS = (10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 360)


class FireClass(NamedTuple):
    letters: str
    """R, E, EI, EW, RE, REI, REW"""
    minutes: int
    impact: bool = False
    """-M: stands a blow (fire walls)."""


_FOUND = re.compile(r"(?<![A-Z0-9])(REI|REW|EI|EW|RE|E|R)[\s\-]*(?:([12₁₂])[\s\-]+(?=\d))?([₁₂]?)\s*(\d{2,4})(?![0-9])(\s*-?\s*M\b)?", re.IGNORECASE)  # fmt: skip


def classes(text) -> list[FireClass]:
    """All the classes a text gives, in its order. Empty when it gives none."""
    out = []
    for letters, _apart, _small, digits, impact in _FOUND.findall(str(text or "")):
        letters, minutes = letters.upper(), int(digits)
        if minutes not in PERIODS and letters == "EI" and digits[0] in "12" and int(digits[1:]) in PERIODS:
            minutes = int(digits[1:])
        if minutes in PERIODS:
            out.append(FireClass(letters, minutes, bool(impact)))
    return out


def parse_class(text) -> tuple[str, int] | None:
    """("EI", 60): the first class in the text. None when it gives none."""
    found = classes(text)
    return found[0][:2] if found else None


def ei_minutes(text) -> int | None:
    """The longest time the text says that both flames and heat are kept back."""
    return max((c.minutes for c in classes(text) if "EI" in c.letters), default=None)


def manages(stated, minutes: int, insulated: bool = True) -> bool | None:
    """Does a stated class reach EI (or E) this many minutes? None when no class is stated."""
    found = classes(stated)
    if not found:
        return None
    return any(c.minutes >= minutes and "E" in c.letters and ("I" in c.letters or not insulated) for c in found)


def smoke_rank(text) -> int:
    """How tight against smoke a stated class is: 0 not said, 1 Sa or Sa3, 2 S200. Sa and Sa3 are taken as the same."""
    text = re.sub(r"\s", "", str(text or "")).upper()
    return 2 if re.search(r"S(?:200|M)", text) else 1 if "SA" in text else 0
