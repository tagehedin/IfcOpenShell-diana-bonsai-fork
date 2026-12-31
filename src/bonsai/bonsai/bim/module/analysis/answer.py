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
"""What a calculation tells the architect: the number, what it rests on, and what is missing. The same shape for daylight, energy, fire and cost,
so that one window can show them all. No Blender here.

A calculation keeps its answer with keep(); the tabs Analysis and Cost Estimation read it with current() for every picture. It is never worked out
while drawing. forget() is called when a file is opened."""

from __future__ import annotations

from dataclasses import dataclass, field

KINDS = ("DAYLIGHT", "ENERGY", "FIRE", "FRAME", "COST")
STATES = ("OK", "CLOSE", "BAD", "MISSING", "FACT")
"""OK holds. CLOSE holds, but with little to spare or on a guess. BAD does not hold. MISSING could not be worked out. FACT is only a number."""


@dataclass
class Row:
    """One line in the window. A click on it selects `ids` in the model."""

    name: str
    value: str = ""
    state: str = "FACT"
    note: str = ""
    """What to do about it, or which rule it is measured against, in one plain sentence."""
    ids: list[str] = field(default_factory=list)
    """GlobalIds. Also of elements in linked files."""
    group: str = ""
    """Rows with the same group stand together under it."""


@dataclass
class Answer:
    kind: str
    headline: str
    """The answer in one line: "3 of 14 rooms get too little daylight"."""
    state: str = "FACT"
    rows: list[Row] = field(default_factory=list)
    rests_on: list[str] = field(default_factory=list)
    """What was assumed: "The glass lets 70 % of the light through (guess)"."""
    left_out: list[Row] = field(default_factory=list)
    """What is in the model but not in the answer, and why."""
    files: list[str] = field(default_factory=list)
    """The files that were counted: the open one first, then the links."""
    rooms: dict[str, tuple[str, str]] = field(default_factory=dict)
    """GlobalId of a room -> (short text to write in it, state). Shown on the storey seen from above."""
    stamp: object = None
    """What the model looked like then. See stale()."""


_kept: dict[str, Answer] = {}


def keep(answer: Answer) -> None:
    assert answer.kind in KINDS and all(r.state in STATES for r in answer.rows + answer.left_out), answer.kind
    _kept[answer.kind] = answer


def current(kind: str) -> Answer | None:
    return _kept.get(kind)


def stale(kind: str, stamp: object) -> bool:
    """True when the model has changed since the answer was worked out."""
    return kind in _kept and _kept[kind].stamp != stamp


def drop(kind: str) -> None:
    _kept.pop(kind, None)


def forget() -> None:
    _kept.clear()
