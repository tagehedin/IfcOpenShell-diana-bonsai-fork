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
"""The apartments of rooms that were copied: a copy is never part of the apartment of its source. When every room of an
apartment was copied the copies are an apartment of their own with a number of its own; some rooms of one are none. Used
for copies of blocks and for copies to another storey. No Blender in here."""

from __future__ import annotations

import re
from collections.abc import Callable

import ifcopenshell.util.element

from . import core, gaps

NUMBER = "Lägenhetsnummer"


def next_free(text: str, used: set[str]) -> str:
    """The number after text that nobody has: 1101 -> 1104 when 1102 and 1103 are taken. Past the last one it looks
    before it. What has no number at the end gets one: Flat -> Flat 2."""
    if not text:
        return text
    found = re.match(r"^(.*?)(\d+)$", text, re.DOTALL)
    if found is None:
        return next(name for n in range(2, len(used) + 3) if (name := f"{text} {n}") not in used)
    head, digits = found.groups()
    if len(digits) >= 4:  # two figures for the place on the storey, those before them are the storey's
        head, digits = head + digits[:-2], digits[-2:]
    now, width, end = int(digits), len(digits), 10 ** len(digits)
    for n in (*range(now + 1, end), *range(1, now)):
        if (one := f"{head}{n:0{width}d}") not in used:
            return one
    return next(one for n in range(end, end + len(used) + 1) if (one := f"{head}{n}") not in used)


def _new_name(text: str, renumber: Callable[[str], str], used: set[str], may_repeat: bool) -> str:
    wanted = renumber(text)
    if wanted != text and (may_repeat or wanted not in used):
        return wanted
    return next_free(wanted, used | {text})


def _used(ifc_file) -> set[str]:
    zones = core.apartments(ifc_file)
    return {t for z in zones for t in (z.Name, core.number_of(z)) if t}


def _own(ifc_file, zone, rooms: list, renumber, used: set[str], may_repeat: bool) -> tuple:
    """An apartment like zone of these rooms. Returns (it, {old number: new number})."""
    data = ifcopenshell.util.element.get_pset(zone, core.PSET) or {}
    data = {k: v for k, v in data.items() if k != "id" and v is not None}
    old, name = data.get(NUMBER) or "", zone.Name or ""
    number = _new_name(old, renumber, used, may_repeat) if old else ""
    new_name = number if old and name == old else _new_name(name, renumber, used, may_repeat)
    new_zone = core.create(ifc_file, rooms, new_name)
    if old:
        data[NUMBER] = number
        if renumber(old) != number:
            data.pop(core.LOCK, None)  # nobody typed this one
        for room in rooms:
            core._edit_pset(ifc_file, room, core.ROOM_PSET, {NUMBER: number})
    if data:
        core._edit_pset(ifc_file, new_zone, core.PSET, data)
    used |= {t for t in (new_name, number) if t}
    return new_zone, {old: number} if old else {}


def _follow(things, new: dict[str, str]) -> list:
    """Rooms and doors whose number begins with that of the apartment: 1101-2 in 1104 is 1104-2. Returns those renamed."""
    renamed = []
    for one in things if new else ():
        if one.is_a("IfcSpace"):
            name = gaps.follow(one.Name or "", new)
            if name != (one.Name or ""):
                one.Name = name
                renamed.append(one)
        elif (one.is_a("IfcDoor") or one.is_a("IfcWindow")) and one.Tag:
            one.Tag = gaps.follow(one.Tag, new)
    return renamed


def settle(
    ifc_file,
    made: dict,
    renumber: Callable[[str], str] = lambda text: text,
    there: Callable[[object], object] | None = None,
    may_repeat: bool = False,
) -> list:
    """Give copied rooms their apartments. made: element -> its copy, of everything that was copied at once.

    renumber(text): the number for the storey the copies stand on. When it is the same, or taken, the next free one is used.
    may_repeat: a number that is taken is right, as when a whole storey with two stairs is copied.
    there(room): what corresponds to a room that was not copied, where the copies are: a room that was added to a block
    belongs to the apartment that the other rooms of each copy are in.
    Returns the rooms that got another name (their objects in Blender are named after them)."""
    new_rooms = {one for one in made.values() if one.is_a("IfcSpace")}
    renamed = []
    if not new_rooms:
        return renamed
    used = _used(ifc_file)
    for zone in core.apartments(ifc_file):
        # Copied, a room is in the apartment of its source
        rooms = [r for r in core.rooms_of(zone) if r not in new_rooms]
        copied = [made[r] for r in rooms if r in made]
        if not copied:
            continue
        if len(copied) == len(rooms):
            _zone, new = _own(ifc_file, zone, copied, renumber, used, may_repeat)
            # The doors of this apartment only: another one may have the same number at another stair
            doors = [one for one in made.values() if not one.is_a("IfcSpace")] if _alone(ifc_file, zone) else []
            if not may_repeat:
                renamed += _follow([*copied, *doors], new)
            continue
        others = [there(r) if there else None for r in rooms if r not in made]
        homes = {core.apartment_of(o) if o is not None else None for o in others}
        home = homes.pop() if len(homes) == 1 else None
        if home is not None and home != zone:
            core.add(ifc_file, copied, home)
            continue
        core._unassign(ifc_file, copied)
    return renamed


def _alone(ifc_file, zone) -> bool:
    """Nobody else has the number of this apartment."""
    number = core.number_of(zone)
    return bool(number) and sum(1 for z in core.apartments(ifc_file) if core.number_of(z) == number) == 1


def split(ifc_file, zone, rooms: list) -> tuple:
    """Take rooms that are a copy of the others out of an apartment, as one of their own. Returns (it, renamed rooms)."""
    new_zone, new = _own(ifc_file, zone, rooms, lambda text: text, _used(ifc_file), False)
    return new_zone, _follow(rooms, new)
