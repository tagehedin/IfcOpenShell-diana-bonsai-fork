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
"""Rule sets: what a country asks of daylight, as data. One file per country with RULES, a list of Rules.

Another country: write norway.py beside sweden.py, and add it in every(). The arithmetic knows nothing of it."""

from __future__ import annotations

from dataclasses import dataclass, field

MEASURES = {
    "SHARE": "part of the home's floor with enough daylight",
    "MEDIAN": "median daylight factor",
    "POINT": "daylight factor halfway in, 1 m from the darkest side wall",
    "GLASS": "glass as a part of the floor",
}


@dataclass(frozen=True)
class Limit:
    measure: str
    least: float  # in parts of one: 0.01 = 1 %
    source: str
    decides: bool = True  # False: told, but no verdict rests on it
    part: float = 0.0  # SHARE: this part of the home's floor must have `least`


@dataclass(frozen=True)
class Rules:
    key: str  # kept in the IFC
    name: str
    about: str
    limits: tuple[Limit, ...]  # one decides
    rooms: tuple[str, ...]  # AS_Rum.Rumsfunktion that are judged
    free: tuple[str, ...] = ()  # those that need daylight, but without a number to measure against
    why_free: str = ""
    notes: tuple[str, ...] = ()  # said under "What it rests on"
    setup: dict = field(default_factory=dict)  # factor.Setup fields that the rules decide

    def __post_init__(self):
        assert all(limit.measure in MEASURES for limit in self.limits), self.key
        assert not self.limits or sum(limit.decides for limit in self.limits) == 1, self.key

    @property
    def deciding(self) -> Limit | None:
        return next((limit for limit in self.limits if limit.decides), None)

    @property
    def by_home(self) -> bool:
        return self.deciding is not None and self.deciding.measure == "SHARE"


NONE = Rules("NONE", "No rules, only numbers", "Every room is worked out, and none is judged", (), ())


def every() -> list[Rules]:
    from . import sweden

    return [*sweden.RULES, NONE]


def by_key(key: str) -> Rules:
    found = every()
    return next((r for r in found if r.key == key), found[0])
