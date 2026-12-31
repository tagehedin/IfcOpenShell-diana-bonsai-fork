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
"""What a country asks for, as data: limits, classes, uses, and the paragraph each demand stands in. The arithmetic (arithmetic.py) and
the check (check.py) know none of it: they ask for a number or a paragraph by its subject, and where the rules say nothing the
answer is a figure without a verdict.

To add a country: a file beside sweden.py that makes a RuleSet, its numbers and paragraphs in two csv files, and a line in _shipped().
No Blender here."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

INF = float("inf")


@dataclass(frozen=True)
class Number:
    value: float
    unit: str
    about: str
    source: str


@dataclass(frozen=True)
class Use:
    """An occupancy class. None: the rules set no such limit."""

    name: str
    about: str = ""
    home: bool = False
    """People live there: the rooms gather by apartment, and what is not an apartment is shared."""
    care_home: bool = False
    """Homes too, but the rooms are not gathered as dwellings unless the model says so."""
    own_rooms: bool = False
    """Every dwelling or guest room is a compartment with the higher class (the number ei_sleeping)."""
    routes: bool = False
    """Its corridors are escape routes of their own."""
    way: float | None = None
    """The longest way to a door out, m, and the longest part of it with one way only."""
    shared: float | None = None
    clear_garage: tuple[float, float] | None = None
    """The two in a garage that is easy to overlook."""
    sprinkled: float = 1.0
    """So many times longer ways with sprinklers."""
    one_door: int = 0
    """So many persons may have a single door to the open; 0: never."""
    windows: bool = False
    """A window may stand in for the second door."""
    high_windows: bool = False
    """Also one higher up, in the building classes that allow it (the number ground_house)."""
    one_stair: dict = field(default_factory=dict)
    """Kind of stairwell -> storeys in which it may be the only way out."""
    bearing: tuple[int, int] = (0, 0)
    """The least R minutes of the structure on the ground floor and on other storeys (also of what carries them)."""
    bearing_wet: tuple[int, int] = ()
    """The same with full sprinklers, where they lower it."""
    roof_free: bool = False
    """Parts that mainly carry the roof may do with less."""
    guests: bool = False
    """Every guest room is a compartment of its own; the other rooms of a storey are one activity."""
    sprinklers: str = ""
    """What must have sprinklers because of this use: "the building"."""
    sprinklers_full: bool = False
    """Residential ones are not enough."""
    alarms: bool = False
    """Smoke alarms in every dwelling."""


@dataclass(frozen=True)
class BuildingClass:
    key: str
    designed: bool = False
    """The simple rules do not hold: a fire engineer has to design it."""
    boundary: tuple[tuple[float, int, int], ...] = ()
    """(fire load up to, EI, EI with full sprinklers) of the walls round a compartment."""
    bearing: tuple[tuple[float, int, int, int], ...] = ()
    """(storeys up to, R, R of floors where it is lower or 0, R with full sprinklers or 0) of the main structure."""
    load_counts: bool = False
    """A higher fire load raises that R (RuleSet.bearing_steps)."""
    section: tuple[tuple[float, str], ...] = ()
    """(fire load up to, class) of the walls round a fire section."""
    garage_apart: bool = False
    """The lower class (ei_house_garage) between a house and its own garage."""
    high_windows: bool = False
    rescue: bool = False
    """The fire brigade may help people out through windows."""
    split: bool = False
    """Two facing buildings may share the protection between them."""
    fire_wall: tuple[tuple[float, str], ...] = ()
    """(fire load up to, class) of what stands between buildings that are built together."""
    surfaces: tuple[tuple[str, str, str], ...] = ()
    """(part, demand, subject in the table of paragraphs)."""


@dataclass(frozen=True)
class Pick:
    """One line of the table that gives the building class. The first line that fits is the answer."""

    key: str
    why: str
    """May use {above}, {below}, {footprint}."""
    above: tuple[int, float] = (0, INF)
    below: tuple[int, float] = (0, INF)
    footprint_over: float = -1.0
    house: bool | None = None


@dataclass(frozen=True)
class Stairwell:
    key: str
    about: str
    above: float
    """Storeys higher up than this must reach one."""


@dataclass(frozen=True)
class Load:
    """A choice of design fire load."""

    key: str
    name: str
    about: str
    value: float
    """MJ/m²"""


@dataclass(frozen=True)
class RuleSet:
    """Everything the check asks a country. As it stands here it is no country: figures, and no verdict."""

    key: str = "NONE"
    name: str = "None (figures only)"
    link: str = ""
    law: str = ""
    """The first line under "What it rests on": which rules, and for what work they hold."""
    read: str = ""
    """Up to which day the rules were read, and what may change them."""
    numbers: dict[str, Number] = field(default_factory=dict)
    paragraphs: dict[str, str] = field(default_factory=dict)
    """Subject -> where it stands. An empty table only leaves the brackets out."""
    uses: dict[str, Use] = field(default_factory=lambda: {"HOME": Use("Dwellings", home=True, routes=True), "OTHER": Use("Something else")})  # fmt: skip
    use_prefix: str = ""
    """What stands before the key of a use: "Vk" makes Vk3A."""
    dwelling: str = "HOME"
    """The use of an apartment when the building's own use is not a home, of a shop or office among apartments, and of the rest."""
    premises: str = "OTHER"
    elsewhere: str = "OTHER"
    classes: dict[str, BuildingClass] = field(default_factory=dict)
    picks: tuple[Pick, ...] = ()
    stairwells: tuple[Stairwell, ...] = ()
    """The safest first."""
    smoke_route: str = ""
    """The smoke class of a door to an escape route, and to a stairwell."""
    smoke_stair: str = ""
    densities: dict[str, float] = field(default_factory=dict)
    """Persons for each m² when the number is not known."""
    facing: tuple[tuple[float, float], ...] = ()
    """(from this distance between two buildings, m² without a fire class in each facing wall), nearest first. Each line has its own sum."""
    loads: tuple[Load, ...] = ()
    """The ordinary one first."""
    areas: tuple[tuple[float, float], ...] = ()
    """(fire load up to, m²) of the largest compartment."""
    bearing_steps: tuple[tuple[float, int], ...] = ()
    """(fire load up to, classification periods to add to R)."""
    assumed: tuple[str, ...] = ()
    """What the check takes for granted under these rules."""
    engineer: tuple[tuple[str, str, str], ...] = (("Whether this is enough", "No rules were chosen: these are figures from the drawing, not a judgement", ""),)  # fmt: skip
    """(what, why, subject): what only a fire engineer can decide."""
    unchecked: tuple[tuple[str, str, str], ...] = ()
    """(what, why, subject): what these rules ask for and this check does not look at. Said in one place in the answer."""

    def n(self, code: str, otherwise: float | None = None) -> float | None:
        found = self.numbers.get(code)
        return found.value if found else otherwise

    def called(self, use: str) -> str:
        """The use as it is written: "dwellings (Vk3A)"."""
        name = self.uses[use].name
        name = name[0].lower() + name[1:]
        return f"{name} ({self.use_prefix}{use})" if self.use_prefix else name

    def cite(self, *subjects: str) -> str:
        """The paragraphs of these subjects, each once."""
        return ", ".join(dict.fromkeys(p for s in subjects if (p := self.paragraphs.get(s))))

    def cited(self, text: str, *subjects: str) -> str:
        where = self.cite(*subjects)
        return f"{text} ({where})" if where and text else text or where


def read_numbers(path: Path) -> dict[str, Number]:
    """Code;Value;Unit;AppliesTo;Source"""
    with open(path, encoding="utf-8", newline="") as f:
        return {r["Code"]: Number(float(r["Value"]), r["Unit"], r["AppliesTo"], r["Source"]) for r in csv.DictReader(f, delimiter=";")}  # fmt: skip


def read_paragraphs(path: Path) -> dict[str, str]:
    """Subject;Paragraph;About"""
    with open(path, encoding="utf-8", newline="") as f:
        return {r["Subject"]: r["Paragraph"] for r in csv.DictReader(f, delimiter=";")}


DEFAULT = "SE_BFS2024"
_sets: dict[str, RuleSet] = {}


def _shipped() -> tuple[RuleSet, ...]:
    from . import sweden

    return sweden.BFS2024, RuleSet()


def every() -> dict[str, RuleSet]:
    if not _sets:
        _sets.update({r.key: r for r in _shipped()})
    return _sets


def add(rule_set: RuleSet) -> None:
    """For another add-on, or a test, that brings its own."""
    every()[rule_set.key] = rule_set


def get(key: str) -> RuleSet:
    return every().get(key) or every()[DEFAULT]
