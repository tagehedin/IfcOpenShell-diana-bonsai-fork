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
"""The apartments of a storey, found by going from room to room (fork): through doors, and over lines between rooms that
have no wall between them. Nobody has to pick seven rooms to say what a flat is.

Rooms that belong to all - a stairwell, a corridor, a glazed walkway with a room in it - join flats that have nothing to
do with each other. They are known by what they do and not by their name: take one away, and what was together falls
apart into several parts that each have a kitchen."""

from collections import defaultdict

from shapely.strtree import STRtree

from bonsai.bim.module.apartment import core
from bonsai.bim.module.rooms import door_operator
from bonsai.bim.module.rooms import rooms_core as rc

KITCHEN = ("Kök",)
WASHING = ("Bad", "WC", "Dusch")
TOUCH = 0.03  # m: rooms closer than this have no wall between them
WIDE = 0.3  # m: of the border they share


def _through_doors(ifc_file, storey) -> set:
    """Pairs of rooms with a door between them."""
    found, _homeless = door_operator.analyse_project(ifc_file, "NOT_COMMUNICATION")
    return {
        (d.from_room.space, d.to_room.space)
        for d in found
        if d.kind == "door" and d.from_room and d.to_room and rc.get_storey(d.element) == storey
    }


def _without_wall(outlines: dict) -> set:
    """Pairs of rooms with nothing between them."""
    spaces, shapes = list(outlines), list(outlines.values())
    tree, out = STRtree(shapes), set()
    for i, shape in enumerate(shapes):
        near = shape.buffer(TOUCH)
        for j in tree.query(near):
            if j <= i:
                continue
            shared = near.intersection(shapes[j].exterior).length
            if shared >= WIDE + 2 * TOUCH:
                out.add((spaces[i], spaces[j]))
    return out


def _parts(rooms: set, doors: dict) -> list[set]:
    left, out = set(rooms), []
    while left:
        part, next_ones = set(), [left.pop()]
        while next_ones:
            room = next_ones.pop()
            part.add(room)
            for other in doors[room] & left:
                left.discard(other)
                next_ones.append(other)
        out.append(part)
    return out


def _kitchens(part: set) -> int:
    return sum(core.room_function(r) in KITCHEN for r in part)


def split(rooms: set, doors: dict) -> list[set]:
    """The flats among rooms. doors: room -> the rooms one comes to from it."""
    out, waiting = [], _parts(rooms, doors)
    while waiting:
        part = waiting.pop()
        if _kitchens(part) > 1:
            best = None
            for room in part:
                if core.room_function(room) in KITCHEN + WASHING:
                    continue
                pieces = _parts(part - {room}, doors)
                count = sum(_kitchens(p) > 0 for p in pieces)
                if count > 1 and (best is None or count > best[0]):
                    best = count, pieces
            if best:
                waiting += best[1]
                continue
        if _kitchens(part) and any(core.room_function(r) in WASHING for r in part):
            out.append(part)
    return out


def find(ifc_file, storey) -> tuple[int, int, int]:
    """Make them. Returns how many are new, how many got more rooms, and how many rooms are in none."""
    spaces = [s for s in rc.storey_spaces(storey) if not core.is_stair(s)]
    shapes = rc.build_shapes(ifc_file, spaces)
    outlines = {s: o for s in spaces if s.id() in shapes and (o := rc.footprint(shapes[s.id()])[0]) is not None}
    doors = defaultdict(set)
    for a, b in _through_doors(ifc_file, storey) | _without_wall(outlines):
        doors[a].add(b)
        doors[b].add(a)
    new = more = 0
    for flat in sorted(split(set(outlines), doors), key=lambda f: min(r.id() for r in f)):
        zones = {z for r in flat if (z := core.apartment_of(r))}
        loose = [r for r in flat if core.apartment_of(r) is None]
        if not zones:
            core.create(ifc_file, sorted(flat, key=lambda r: r.id()), f"Lägenhet {len(core.apartments(ifc_file)) + 1}")
            new += 1
        elif len(zones) == 1 and loose:  # somebody has made it, and a room came later
            core.add(ifc_file, loose, zones.pop())
            more += 1
    return new, more, sum(core.apartment_of(s) is None for s in spaces)
