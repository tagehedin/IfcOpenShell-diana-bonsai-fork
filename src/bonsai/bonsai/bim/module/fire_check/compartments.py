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
"""A first proposal of fire compartments (brandceller) from the rooms. No Blender and no IFC here.

BFS 2024:7 5 kap. 25-26 §§: a dwelling, an activity, a stairwell and other escape routes, and a closed garage are each a compartment of their own.
What somebody has already said in the model (a zone called Brandcell, or a spatial zone FIRESAFETY) goes before the proposal."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

HOME, ACTIVITY, ESCAPE, GARAGE, SHAFT, OTHER = "HOME", "ACTIVITY", "ESCAPE", "GARAGE", "SHAFT", "OTHER"
WORDS = {HOME: "Bostad", ACTIVITY: "Verksamhet", ESCAPE: "Utrymningsväg", GARAGE: "Garage", SHAFT: "Schakt", OTHER: "Gemensamt"}  # fmt: skip
HOMES = ("3A", "3B", "3C")
ROUTES = ("KORRIDOR", "TRAPPHUS", "TRAPPA", "ENTRE", "PASSAGE", "LOFTGANG", "KOMMUNIKATION", "HISS", "SLUSS")
UNSTAYED = ("Förråd", "Teknik", "Fläktrum", "Elcentral", "Schakt")  # 7 kap. 11 § 7: personer vistas inte varaktigt
_ROK = re.compile(r"\b\d\s*(ROK|RK|RUM OCH KOK)\b")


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
    text = plain(room.name)
    return room.function == "Trapphus" or "TRAPP" in text


def is_garage(room: Info) -> bool:
    text = plain(room.name)
    return room.function == "Garage" or "GARAGE" in text or "PARKERING" in text


def kind_of(room: Info, use: str, house: bool) -> str:
    text = plain(room.name)
    if is_garage(room) and room.home is None or room.function == "Garage":
        return GARAGE
    if room.home is not None:
        return ACTIVITY if room.premises else HOME
    if _ROK.search(text):  # one room for the whole apartment, as in an early volume model
        return HOME
    if house:
        return HOME
    if room.function == "Schakt" or "SCHAKT" in text:
        return SHAFT if "HISS" not in text else ESCAPE
    if is_stair(room) or "HISS" in text:
        return ESCAPE
    if use in (*HOMES, "4", "5B") and (room.function in ("Korridor", "Passage", "Entré", "Vindfång") or any(w in text for w in ROUTES)):  # fmt: skip
        return ESCAPE
    if use in HOMES:
        return OTHER
    return ACTIVITY


def propose(rooms: list[Info], joined=(), touching=(), stacked=(), use: str = "3A", house: bool = False) -> list[Cell]:
    """joined: pairs of rooms with a door or an opening between them, touching: pairs without a wall between them,
    stacked: pairs that lie above each other."""
    kinds = {r.key: kind_of(r, use, house) for r in rooms}
    info = {r.key: r for r in rooms}
    parent = {r.key: r.key for r in rooms}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def join(a, b):
        parent[find(a)] = find(b)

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
    for pairs, which in ((joined, (ESCAPE, GARAGE, OTHER)), (touching, (ESCAPE, GARAGE, OTHER, SHAFT)), (stacked, (ESCAPE, SHAFT))):  # fmt: skip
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
    order = [HOME, ACTIVITY, OTHER, GARAGE, ESCAPE, SHAFT]
    for members in sorted(groups.values(), key=lambda m: (order.index(kinds[m[0].key]), min(r.level for r in m), m[0].home_name, m[0].name)):  # fmt: skip
        kind = max((kinds[r.key] for r in members), key=lambda k: sum(r.area or 1.0 for r in members if kinds[r.key] == k))  # fmt: skip
        count[kind] = count.get(kind, 0) + 1
        lead = members[0]
        if lead.given is not None:
            name = lead.given_name or f"Brandcell {len(cells) + 1}"
        elif kind == HOME:
            name = "Bostad" if house and lead.home is None else f"Lägenhet {lead.home_name or lead.name or count[kind]}"
        elif kind == ACTIVITY and lead.home is not None:
            name = f"Lokal {lead.home_name or count[kind]}"
        elif kind == ESCAPE:
            name = f"{'Trapphus' if any(is_stair(r) for r in members) else 'Utrymningsväg'} {count[kind]}"
        else:
            name = f"{WORDS[kind]} {count[kind]}"
        if kind == HOME:
            its = use if use in (*HOMES, "5B") else "3A"
        elif kind == ACTIVITY:
            its = "2A" if lead.premises else use if use not in HOMES else "1"
        else:
            its = "1"
        cells.append(Cell(len(cells), kind, name, its, [r.key for r in members], lead.given is not None, {r.level for r in members}, sum(r.area for r in members)))  # fmt: skip
    return cells
