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
"""A first proposal of fire compartments from the rooms. No Blender and no IFC here.

A dwelling, an activity, a stairwell and other escape routes, and a closed garage are each a compartment of their own (in Sweden BFS 2024:7
5 kap. 25-26 §§). What somebody has already said in the model (a zone called Brandcell or Fire compartment, or a spatial zone FIRESAFETY)
goes before the proposal. The words are Swedish and English: our models are Swedish."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

HOME, GUEST, ACTIVITY, ESCAPE = "HOME", "GUEST", "ACTIVITY", "ESCAPE"
GARAGE, SHAFT, OTHER = "GARAGE", "SHAFT", "OTHER"
WORDS = {  # one, many
    HOME: ("dwelling", "dwellings"),
    GUEST: ("guest room", "guest rooms"),
    ACTIVITY: ("activity", "activities"),
    ESCAPE: ("escape route", "escape routes"),
    GARAGE: ("garage", "garages"),
    SHAFT: ("shaft", "shafts"),
    OTHER: ("common room", "common rooms"),
}

# Words in the names of rooms, Swedish and English, as plain() leaves them: capitals without rings and dots. The Swedish ones are found inside
# compounds (HUVUDENTRE, TVATTSTUGA); the English ones stand by themselves
STAIR_WORDS = re.compile(r"TRAPP|\bSTAIR")
LIFT_WORDS = re.compile(r"HISS|\b(LIFT|ELEVATOR)")
SHAFT_WORDS = re.compile(r"SCHAKT|\bSHAFT")
GARAGE_WORDS = re.compile(r"GARAGE|PARKERING|\b(CAR ?PARK|PARKING)\b")
ROUTE_WORDS = re.compile(r"KORRIDOR|TRAPP|(?<!C)ENTRE(?!SOL)|PASSAGE|LOFTGANG|KOMMUNIKATION|HISS|SLUSS|\b(CORRIDOR|STAIR|ENTRANCE|LOBBY|ACCESS BALCONY|CIRCULATION|LIFT|ELEVATOR)")  # fmt: skip
KITCHEN_WORDS = re.compile(r"\b(KOK|KOKSDEL|KITCHEN|KITCHENETTE|PENTRY)\b")
STAIRWELL_WORDS = re.compile(r"TRAPPHUS|\bSTAIR ?WELL")
CORRIDOR_WORDS = re.compile(r"KORRIDOR|LOFTGANG|\b(CORRIDOR|ACCESS BALCONY)\b")
GUEST_WORDS = re.compile(r"HOTELLRUM|GASTRUM|SOVSAL|SOVRUM|SVIT\b|(ENKEL|DUBBEL|FAMILJE)RUM|\b(RUM|ROOM) ?\d+|\b(GUEST ?ROOM|HOTEL ROOM|BEDROOM|DORMITORY|SUITE)")  # fmt: skip
BATH_WORDS = re.compile(r"BADRUM|DUSCH|TOALETT|HYGIEN|\b(BAD|WC|RWC|BATH|BATHROOM|SHOWER|TOILET|EN ?SUITE)\b")
LOBBY_WORDS = re.compile(r"SLUSS|\b(FIRE LOBBY|AIR ?LOCK)\b")
GALLERY_WORDS = re.compile(r"LOFTGANG|\bACCESS BALCONY")
ONE_ROOM_HOMES = re.compile(r"\b\d\s*(ROK|RK|RUM OCH KOK)\b|\b\d[\s-]*BED(ROOM)?S?[\s-]+(FLAT|APARTMENT|HOME)\b")
"""One room for the whole apartment, as in an early volume model: "3 ROK", "2-bedroom flat"."""

# What a room is used for, as rooms/rooms_core.py writes it, and its English word there
STAIRWELL_USE = ("Trapphus", "Stairwell")
GARAGE_USE = ("Garage",)
SHAFT_USE = ("Schakt", "Shaft")
ROUTE_USE = ("Korridor", "Passage", "Entré", "Vindfång", "Corridor", "Entrance", "Vestibule")
BATH_USE = ("WC", "Bad", "Badrum", "Dusch", "Bathroom", "Shower")
GUEST_USE = ("Sovrum", "Bedroom")
KITCHEN_USE = ("Kök", "Kitchen")
UNSTAYED = ("Förråd", "Teknik", "Fläktrum", "Elcentral", "Schakt", "Storage", "Technical Room", "Fan Room", "Electrical Room", "Shaft")  # fmt: skip
"""Rooms where nobody stays (in Sweden 7 kap. 11 § 7: personer vistas inte varaktigt)."""


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").upper())
    return "".join(c for c in text if not unicodedata.combining(c))


@dataclass
class Info:
    """What is known of a room."""

    key: object
    name: str = ""
    function: str = ""
    level: int = 0
    area: float = 0.0
    home: object = None
    """The apartment it belongs to."""
    home_name: str = ""
    premises: bool = False
    """That apartment is a shop or an office."""
    given: object = None
    given_name: str = ""
    """The compartment somebody has already put it in."""


@dataclass
class Cell:
    """A compartment."""

    no: int
    kind: str
    name: str
    use: str
    rooms: list = field(default_factory=list)
    given: bool = False
    levels: set = field(default_factory=set)
    area: float = 0.0


def is_stair(room: Info) -> bool:
    return room.function in STAIRWELL_USE or bool(STAIR_WORDS.search(plain(room.name)))


def is_lobby(room: Info) -> bool:
    """A room that is there to keep fire apart, such as the one between a garage and a stairwell."""
    return bool(LOBBY_WORDS.search(plain(room.name)))


def is_gallery(room: Info) -> bool:
    return bool(GALLERY_WORDS.search(plain(room.name)))


def is_bath(room: Info) -> bool:
    return room.function in BATH_USE or bool(BATH_WORDS.search(plain(room.name)))


def is_garage(room: Info) -> bool:
    return room.function in GARAGE_USE or bool(GARAGE_WORDS.search(plain(room.name)))


def looks_like_a_house(rooms: list[Info]) -> bool:
    """A one- or two-family house, as well as the rooms can say: no apartments, no stairwell or corridor, and at most two kitchens."""
    names = [(r, plain(r.name)) for r in rooms]
    if not rooms or any(r.home is not None or ONE_ROOM_HOMES.search(text) for r, text in names):
        return False
    if any(r.function in (*STAIRWELL_USE, "Korridor", "Corridor") or STAIRWELL_WORDS.search(text) or CORRIDOR_WORDS.search(text) for r, text in names):  # fmt: skip
        return False
    return sum(r.function in KITCHEN_USE or bool(KITCHEN_WORDS.search(text)) for r, text in names) <= 2


def kind_of(room: Info, use, house: bool) -> str:
    """use: the Use of the building (rules/__init__.py)."""
    text = plain(room.name)
    if is_garage(room) and room.home is None or room.function in GARAGE_USE:
        return GARAGE
    if room.home is not None:
        return ACTIVITY if room.premises else HOME
    if ONE_ROOM_HOMES.search(text):
        return HOME
    if house:
        return HOME
    if room.function in SHAFT_USE or SHAFT_WORDS.search(text):
        return ESCAPE if LIFT_WORDS.search(text) else SHAFT
    if is_stair(room) or LIFT_WORDS.search(text):
        return ESCAPE
    if use.guests and (room.function in GUEST_USE or GUEST_WORDS.search(text)):
        return GUEST
    if use.routes and (room.function in ROUTE_USE or ROUTE_WORDS.search(text)):
        return ESCAPE
    if use.home:
        return OTHER
    return ACTIVITY


def propose(rooms: list[Info], joined=(), touching=(), stacked=(), rules=None, use: str = "", house: bool = False) -> list[Cell]:  # fmt: skip
    """joined: pairs of rooms with a door or an opening between them, touching: pairs without a wall between them,
    stacked: pairs that lie above each other. rules: a RuleSet, use: one of its uses."""
    whole = rules.uses[use]
    kinds = {r.key: kind_of(r, whole, house) for r in rooms}
    info = {r.key: r for r in rooms}
    parent = {r.key: r.key for r in rooms}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def join(a, b):
        parent[find(a)] = find(b)

    if GUEST in kinds.values():  # a bathroom one can only reach from one guest room is a part of it
        beside: dict = {}
        for a, b in (*joined, *touching):
            if a in info and b in info:
                beside.setdefault(a, set()).add(b)
                beside.setdefault(b, set()).add(a)
        for r in rooms:
            near = beside.get(r.key, ())
            if kinds[r.key] == ACTIVITY and is_bath(r) and len(near) == 1 and kinds[next(iter(near))] == GUEST:
                kinds[r.key] = GUEST
                join(r.key, next(iter(near)))
    first: dict = {}
    for r in rooms:
        if r.given is not None:
            group = ("given", r.given)
        elif kinds[r.key] in (HOME, ACTIVITY) and r.home is not None:
            group = ("home", r.home)
        elif kinds[r.key] == HOME and house:
            group = ("house",)
        elif kinds[r.key] == ACTIVITY:  # nobody has said who has what: every storey is one activity
            group = ("storey", r.level)
        else:
            continue
        join(r.key, first.setdefault(group, r.key))
    for pairs, which in ((joined, (ESCAPE, GARAGE, OTHER)), (touching, (ESCAPE, GARAGE, OTHER, SHAFT, GUEST)), (stacked, (ESCAPE, SHAFT))):  # fmt: skip
        for a, b in pairs:
            if a not in info or b not in info or info[a].given is not None or info[b].given is not None:
                continue
            if kinds[a] == kinds[b] and kinds[a] in which:
                if pairs is stacked and kinds[a] == ESCAPE and not (is_stair(info[a]) and is_stair(info[b])):
                    continue
                join(a, b)
    groups: dict = {}
    for r in rooms:
        groups.setdefault(find(r.key), []).append(r)
    cells, count = [], {}
    order = [HOME, GUEST, ACTIVITY, OTHER, GARAGE, ESCAPE, SHAFT]
    for members in sorted(groups.values(), key=lambda m: (order.index(kinds[m[0].key]), min(r.level for r in m), m[0].home_name, m[0].name)):  # fmt: skip
        kind = max((kinds[r.key] for r in members), key=lambda k: sum(r.area or 1.0 for r in members if kinds[r.key] == k))  # fmt: skip
        count[kind] = count.get(kind, 0) + 1
        lead = members[0]
        if lead.given is not None:
            name = lead.given_name or f"Fire compartment {len(cells) + 1}"
        elif kind == HOME:
            name = "House" if house and lead.home is None else f"Dwelling {lead.home_name or lead.name or count[kind]}"
        elif kind == GUEST:
            main = next((r for r in members if not is_bath(r)), lead)
            name = f"Guest room {main.name or count[kind]}"
        elif kind == ACTIVITY and lead.home is not None:
            name = f"Premises {lead.home_name or count[kind]}"
        elif kind == ESCAPE:
            name = f"{'Stairwell' if any(is_stair(r) for r in members) else 'Escape route'} {count[kind]}"
        else:
            name = f"{WORDS[kind][0].capitalize()} {count[kind]}"
        if kind == HOME:
            its = use if whole.home or whole.care_home else rules.dwelling
        elif kind == GUEST:
            its = use
        elif kind == ACTIVITY:
            its = rules.premises if lead.premises else use if not whole.home else rules.elsewhere
        else:
            its = rules.elsewhere
        cells.append(Cell(len(cells), kind, name, its, [r.key for r in members], lead.given is not None, {r.level for r in members}, sum(r.area for r in members)))  # fmt: skip
    return cells
